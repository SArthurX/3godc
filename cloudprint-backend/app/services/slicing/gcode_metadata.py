"""
CloudPrint Backend — G-code 尾部 Metadata 解析與計價輔助

職責：
1. 定義 `SliceResult` 切片結果結構與 `GcodeParseError`
2. 從 OrcaSlicer 輸出的 `.gcode` 尾部最後 5KB 解析耗材克重 (`filament used [g]`) 與預估列印時間
3. 將秒數格式化為中文可讀時間，並銜接 `calculate_order_pricing` 計算基礎報價
"""

from __future__ import annotations

from dataclasses import dataclass
import math
from pathlib import Path
import re

from app.services.core.runtime_config import calculate_order_pricing
from app.services.slicing.profiles import SlicerError


class GcodeParseError(SlicerError):
    """無法從 .gcode 檔解析必要資訊。"""

    pass


@dataclass
class SliceResult:
    """OrcaSlicer 切片結果。"""

    weight_g: float  # 耗材克重
    print_time_sec: int  # 預估列印秒數
    print_time_human: str  # 人類可讀時間
    gcode_path: Path | None  # 生成的 gcode 路徑
    remote_job_id: str | None = None  # 遠端切片伺服器 job_id（供雲端邊緣同步）
    nozzle_target: float | None = None  # 噴嘴準備/目標溫度（°C）
    bed_target: float | None = None  # 熱床準備/目標溫度（°C）


# OrcaSlicer 在 gcode 寫入的註解格式（支援單槽／多色與 Klipper / Bambu Lab 格式）：
#   ; filament used [g] = 23.45
#   ; filament used [g] = 18.2, 42.5, 15.1, 6.4
#   ; total filament used [g] = 82.2
#   ; estimated printing time (normal mode) = 1h 30m 15s          (Klipper / Marlin 尾部)
#   ; model printing time: 7m 47s; total estimated time: 13m 27s  (Bambu Lab 標頭)
TOTAL_WEIGHT_PATTERN = re.compile(
    r"^;\s*total filament used \[g\]\s*=\s*(?P<weight>\d+(?:\.\d+)?)",
    re.MULTILINE,
)
WEIGHT_PATTERN = re.compile(
    r"^;\s*filament used \[g\]\s*=\s*(?P<weights>[^\n\r]+)",
    re.MULTILINE,
)
TIME_PATTERN = re.compile(
    r"^;\s*estimated printing time \(normal mode\)\s*=\s*(?P<time>[^\n\r]+)",
    re.MULTILINE | re.IGNORECASE,
)
BAMBU_TOTAL_TIME_PATTERN = re.compile(
    r"^;[^\n\r]*\btotal estimated time\s*[:=]\s*(?P<time>[^;\n\r]+)",
    re.MULTILINE | re.IGNORECASE,
)
FALLBACK_TIME_PATTERNS = (
    re.compile(r"^;\s*estimated printing time\s*[:=]\s*(?P<time>[^\n\r]+)", re.MULTILINE | re.IGNORECASE),
    re.compile(r"^;\s*model printing time\s*[:=]\s*(?P<time>[^;\n\r]+)", re.MULTILINE | re.IGNORECASE),
)


def parse_time_string(time_str: str) -> int:
    """將 OrcaSlicer 的時間字串轉為秒數。

    支援格式：
        "1h 30m 15s"  → 5415
        "45m 30s"     → 2730
        "30s"         → 30
        "2h 15m"      → 8100
        "1d 2h 30m"   → 95400
    """
    total_seconds = 0
    parts = {
        "d": r"(\d+)\s*d",
        "h": r"(\d+)\s*h",
        "m": r"(\d+)\s*m",
        "s": r"(\d+)\s*s",
    }
    for unit, pattern in parts.items():
        match = re.search(pattern, time_str)
        if match:
            value = int(match.group(1))
            if unit == "d":
                total_seconds += value * 86400
            elif unit == "h":
                total_seconds += value * 3600
            elif unit == "m":
                total_seconds += value * 60
            elif unit == "s":
                total_seconds += value

    return total_seconds


def format_time_human(seconds: int) -> str:
    """將秒數轉為人類可讀的中文格式。

    Examples:
        5415  → "1 小時 30 分鐘"
        120   → "2 分鐘"
        95400 → "1 天 2 小時 30 分鐘"
    """
    if seconds <= 0:
        return "少於 1 分鐘"

    days = seconds // 86400
    hours = (seconds % 86400) // 3600
    minutes = (seconds % 3600) // 60

    parts = []
    if days > 0:
        parts.append(f"{days} 天")
    if hours > 0:
        parts.append(f"{hours} 小時")
    if minutes > 0:
        parts.append(f"{minutes} 分鐘")

    return " ".join(parts) if parts else "少於 1 分鐘"


def parse_gcode_metadata(gcode_path: Path) -> tuple[float, int]:
    """從 gcode 檔案標頭與尾部解析克重與列印時間（相容 Klipper/Marlin 尾部與 Bambu Lab 標頭格式）。"""
    try:
        file_size = gcode_path.stat().st_size
        head_size = min(file_size, 16 * 1024)
        tail_size = min(file_size, 64 * 1024)

        with open(gcode_path, "rb") as f:
            head = f.read(head_size).decode("utf-8", errors="ignore")
            if file_size <= tail_size:
                if file_size == head_size:
                    tail = head
                else:
                    f.seek(0)
                    tail = f.read().decode("utf-8", errors="ignore")
            else:
                f.seek(file_size - tail_size)
                tail = f.read(tail_size).decode("utf-8", errors="ignore")
    except OSError as e:
        raise GcodeParseError(f"無法讀取 gcode 檔案: {e}")

    weight_g: float | None = None
    total_match = TOTAL_WEIGHT_PATTERN.search(tail)
    if total_match:
        weight_g = float(total_match.group("weight"))
    else:
        weight_match = WEIGHT_PATTERN.search(tail)
        if weight_match:
            slot_vals: list[float] = []
            for part in weight_match.group("weights").split(","):
                token = part.strip()
                if not token:
                    continue
                try:
                    val = float(token)
                    if math.isfinite(val) and val >= 0:
                        slot_vals.append(val)
                except ValueError:
                    continue
            if slot_vals:
                weight_g = round(sum(slot_vals), 2)

    if weight_g is None:
        raise GcodeParseError(
            "無法從 gcode 解析耗材克重 (filament used [g])。"
            "可能 OrcaSlicer 輸出格式已變更。"
        )

    time_str = ""
    print_time_sec = 0
    for pattern in (TIME_PATTERN, BAMBU_TOTAL_TIME_PATTERN, *FALLBACK_TIME_PATTERNS):
        for section in (tail, head):
            match = pattern.search(section)
            if match:
                candidate_str = match.group("time").strip()
                candidate_sec = parse_time_string(candidate_str)
                time_str = candidate_str
                if candidate_sec > 0:
                    print_time_sec = candidate_sec
                    break
        if print_time_sec > 0:
            break

    if not time_str:
        raise GcodeParseError(
            "無法從 gcode 解析預估列印時間 (estimated printing time / total estimated time)。"
            "可能 OrcaSlicer 輸出格式已變更。"
        )

    if print_time_sec == 0:
        raise GcodeParseError(
            f"解析的列印時間為 0 秒，原始字串: '{time_str}'。"
            "時間格式可能不符合預期。"
        )

    return weight_g, print_time_sec


def calculate_price(weight_g: float, print_time_sec: int = 0) -> tuple[int, int, int]:
    """根據克重、預估列印秒數與執行期計價公式計算超商標準報價。

    Returns:
        (material_cost, shipping_cost, total_price) 元組，皆為新台幣整數。
    """
    res = calculate_order_pricing(weight_g, shipping_method="cvs", print_time_sec=print_time_sec)
    return res["material_cost"], res["shipping_cost"], res["subtotal"]

