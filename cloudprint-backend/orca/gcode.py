"""
G-code Metadata Parsing & Duration Formatting
"""

from __future__ import annotations

import math
from pathlib import Path
import re


def parse_time_to_seconds(time_str: str) -> int:
    """解析如 '1h 30m 15s' 為總秒數。"""
    total = 0
    unit_seconds = {"d": 86400, "h": 3600, "m": 60, "s": 1}
    for unit, mult in unit_seconds.items():
        m = re.search(rf"(\d+)\s*{unit}", time_str)
        if m:
            total += int(m.group(1)) * mult
    return total


def format_time_human(seconds: int) -> str:
    """將秒數轉為人類可讀中文。"""
    if seconds <= 0:
        return "少於 1 分鐘"
    days = seconds // 86400
    hours = (seconds % 86400) // 3600
    minutes = (seconds % 3600) // 60
    parts: list[str] = []
    if days > 0:
        parts.append(f"{days} 天")
    if hours > 0:
        parts.append(f"{hours} 小時")
    if minutes > 0:
        parts.append(f"{minutes} 分鐘")
    return " ".join(parts) if parts else "少於 1 分鐘"


def parse_gcode_weights_from_tail(tail: str) -> tuple[float, list[float]]:
    """從 G-code 尾部註解解析多槽耗材克重清單與總克重。"""
    per_slot: list[float] = []
    slot_match = re.search(r"^;\s*filament used \[g\]\s*=\s*([^\n\r]+)", tail, flags=re.MULTILINE)
    if slot_match:
        for part in slot_match.group(1).split(","):
            token = part.strip()
            if not token:
                continue
            try:
                val = float(token)
                if math.isfinite(val) and val >= 0:
                    per_slot.append(round(val, 2))
            except ValueError:
                continue

    total_match = re.search(r"^;\s*total filament used \[g\]\s*=\s*([\d.]+)", tail, flags=re.MULTILINE)
    if total_match:
        return round(float(total_match.group(1)), 1), per_slot

    if per_slot:
        return round(sum(per_slot), 1), per_slot

    raise ValueError("G-code 尾部未找到 filament used [g]")


_TIME_PATTERNS = (
    # 標準 OrcaSlicer / Klipper / Marlin 尾部註解（嚴格行首，避免誤匹配 first layer printing time）
    re.compile(r"^;\s*estimated printing time \(normal mode\)\s*=\s*([^\n\r]+)", flags=re.MULTILINE | re.IGNORECASE),
    # Bambu Lab 標頭註解：; model printing time: 7m 47s; total estimated time: 13m 27s
    re.compile(r"^;[^\n\r]*\btotal estimated time\s*[:=]\s*([^;\n\r]+)", flags=re.MULTILINE | re.IGNORECASE),
    # 其他變體備援
    re.compile(r"^;\s*estimated printing time\s*[:=]\s*([^\n\r]+)", flags=re.MULTILINE | re.IGNORECASE),
    re.compile(r"^;\s*model printing time\s*[:=]\s*([^;\n\r]+)", flags=re.MULTILINE | re.IGNORECASE),
)


def parse_gcode_time_from_text(*sections: str) -> int:
    """依優先序從 G-code 尾部與標頭註解解析預估列印總秒數（相容 Klipper/Marlin 與 Bambu Lab 格式）。"""
    for pat in _TIME_PATTERNS:
        for text in sections:
            if not text:
                continue
            m = pat.search(text)
            if m:
                sec = parse_time_to_seconds(m.group(1).strip())
                if sec > 0:
                    return sec
    raise ValueError("G-code 標頭與尾部皆未找到預估列印時間 (estimated printing time / total estimated time)")


def parse_gcode_metadata(gcode_path: Path) -> tuple[float, int, list[float]]:
    """從 G-code 標頭與尾部解析總耗材重量 (g)、列印時間 (秒) 與各槽耗材克重清單。"""
    with open(gcode_path, "rb") as f:
        f.seek(0, 2)
        size = f.tell()

        head_size = min(size, 16384)
        f.seek(0)
        head = f.read(head_size).decode("utf-8", errors="ignore")

        tail_size = min(size, 65536)
        if size <= tail_size:
            tail = head if head_size == size else f.seek(0) or f.read().decode("utf-8", errors="ignore")
        else:
            f.seek(size - tail_size)
            tail = f.read(tail_size).decode("utf-8", errors="ignore")

    weight_g, per_slot = parse_gcode_weights_from_tail(tail)
    time_sec = parse_gcode_time_from_text(tail, head)
    return weight_g, time_sec, per_slot
