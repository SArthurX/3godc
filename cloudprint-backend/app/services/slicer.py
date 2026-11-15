"""
CloudPrint Backend — OrcaSlicer CLI 切片引擎服務

此模組負責：
1. 呼叫 OrcaSlicer CLI 執行切片
2. 解析 .gcode 尾部註解提取克重與列印時間
3. 根據計價公式計算報價
4. Mock Mode 用於開發/測試環境

OrcaSlicer CLI 指令格式：
    /path/to/OrcaSlicer \\
        --datadir "/path/to/orca/data" \\
        --slice 0 \\
        --load-settings "machine.json;process.json" \\
        --load-filaments "filament.json" \\
        --outputdir "/path/to/output" \\
        input.stl
"""

import asyncio
import logging
import math
import re
import secrets
import shutil
from dataclasses import dataclass
from pathlib import Path

import httpx

from app.config import settings
from app.services.runtime_config import calculate_order_pricing, runtime_config

logger = logging.getLogger(__name__)

import hashlib
import io
import json
import zipfile


# ── 自訂例外 ──────────────────────────────────────


class SlicerError(Exception):
    """切片引擎基礎例外。"""

    pass


class SlicerProfileError(SlicerError):
    """3MF 設定檔未指定、不存在或解析失敗。"""

    def __init__(self, message: str, code: str = "PROFILE_ERROR"):
        super().__init__(message)
        self.code = code


class SliceTimeoutError(SlicerError):
    """切片超時（超過 SLICE_TIMEOUT_SEC 秒）。"""

    pass


class SliceFailedError(SlicerError):
    """OrcaSlicer 回傳非零結束碼。"""

    def __init__(self, message: str, stderr: str = ""):
        super().__init__(message)
        self.stderr = stderr


class GcodeParseError(SlicerError):
    """無法從 .gcode 檔解析必要資訊。"""

    pass


# ── 3MF 多設定檔管理 (ProfileManager) ──────────────

_PROFILE_ID_RE = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")


@dataclass
class ThreeMFProfile:
    """從 .3mf 專案檔讀取出的扁平化完整切片設定（機台 + 工藝 + 線材）。"""

    profile_id: str
    path: Path
    config_hash: str
    machine_name: str
    process_name: str
    filament_name: str
    filament_type: str
    filament_color: str
    filament_vendor: str
    filament_density: float
    layer_height: float
    infill_density: str
    nozzle_diameter: float
    curr_bed_type: str
    nozzle_target: float
    bed_target: float
    build_volume: tuple[float, float, float]
    cli_settings_json: bytes

    def to_dict(self, active_id: str | None = None) -> dict:
        return {
            "profile_id": self.profile_id,
            "filename": self.path.name,
            "is_active": self.profile_id == active_id if active_id is not None else False,
            "config_hash": self.config_hash,
            "machine_name": self.machine_name,
            "process_name": self.process_name,
            "filament_name": self.filament_name,
            "filament_type": self.filament_type,
            "filament_color": self.filament_color,
            "filament_vendor": self.filament_vendor,
            "filament_density": self.filament_density,
            "layer_height": self.layer_height,
            "infill_density": self.infill_density,
            "nozzle_diameter": self.nozzle_diameter,
            "curr_bed_type": self.curr_bed_type,
            "nozzle_target": self.nozzle_target,
            "bed_target": self.bed_target,
            "build_volume": {
                "x": self.build_volume[0],
                "y": self.build_volume[1],
                "z": self.build_volume[2],
            },
        }


def _first_str(val: object, default: str = "") -> str:
    if isinstance(val, list):
        for item in val:
            s = str(item or "").strip()
            if s:
                return s
        return default
    if val is not None:
        s = str(val).strip()
        if s:
            return s
    return default


def _first_float(val: object, default: float) -> float:
    try:
        if isinstance(val, list) and val:
            return float(val[0])
        if val is not None:
            return float(val)  # type: ignore[arg-type]
    except (ValueError, TypeError):
        pass
    return default


def _parse_build_volume(proj: dict) -> tuple[float, float, float]:
    """從 3MF project_settings.config 的 printable_area 與 printable_height 解析成型範圍 (X, Y, Z)。"""
    x_span, y_span, z_height = 220.0, 220.0, 240.0
    try:
        area = proj.get("printable_area")
        if isinstance(area, list) and area:
            xs, ys = [], []
            for pt in area:
                if isinstance(pt, str) and "x" in pt.lower():
                    parts = pt.lower().split("x")
                    if len(parts) == 2:
                        xs.append(float(parts[0]))
                        ys.append(float(parts[1]))
            if xs and ys:
                x_span = max(xs) - min(xs)
                y_span = max(ys) - min(ys)
        h_val = proj.get("printable_height")
        if h_val is not None:
            z_height = float(h_val)
    except Exception:
        pass
    return (
        x_span if x_span > 0 else 220.0,
        y_span if y_span > 0 else 220.0,
        z_height if z_height > 0 else 240.0,
    )


def _parse_3mf_bytes(raw_3mf: bytes, profile_id: str, path: Path) -> ThreeMFProfile:
    """驗證並解析 .3mf 二進位內容中的 Metadata/project_settings.config。"""
    try:
        with zipfile.ZipFile(io.BytesIO(raw_3mf), "r") as z:
            if "Metadata/project_settings.config" not in z.namelist():
                raise SlicerProfileError(
                    f"3MF 檔案 '{path.name}' 缺少 Metadata/project_settings.config（請由 OrcaSlicer 另存專案產生）",
                    code="INVALID_3MF_PROFILE",
                )
            raw_cfg = z.read("Metadata/project_settings.config")
            proj: dict = json.loads(raw_cfg)
    except SlicerProfileError:
        raise
    except Exception as e:
        logger.warning(f"解析 3MF 設定檔 '{path.name}' 失敗: {e}")
        raise SlicerProfileError(
            f"無法解析 3MF 設定檔 '{path.name}'",
            code="INVALID_3MF_PROFILE",
        )

    canonical = json.dumps(proj, sort_keys=True, separators=(",", ":")).encode("utf-8")
    config_hash = hashlib.sha256(canonical).hexdigest()[:8]

    machine_name = str(proj.get("printer_settings_id") or proj.get("printer_model") or "Unknown Machine")
    process_name = str(proj.get("print_settings_id") or "Unknown Process")
    filament_name = _first_str(proj.get("filament_settings_id"), "Unknown Filament")
    filament_type = _first_str(proj.get("filament_type"), "PLA")
    filament_color = _first_str(proj.get("filament_colour") or proj.get("filament_color"), "")
    filament_vendor = _first_str(proj.get("filament_vendor"), "")
    filament_density = _first_float(proj.get("filament_density"), 1.24)
    layer_height = _first_float(proj.get("layer_height"), 0.2)
    infill_raw = _first_str(proj.get("sparse_infill_density"), "15%")
    infill_density = infill_raw if infill_raw.endswith("%") else f"{infill_raw}%"
    nozzle_diameter = _first_float(proj.get("nozzle_diameter"), 0.4)
    curr_bed_type = str(proj.get("curr_bed_type") or "High Temp Plate")
    nozzle_target = _first_float(
        proj.get("nozzle_temperature_initial_layer") or proj.get("nozzle_temperature"),
        215.0,
    )
    bed_target = _first_float(
        proj.get("hot_plate_temp_initial_layer") or proj.get("hot_plate_temp"),
        60.0,
    )
    build_volume = _parse_build_volume(proj)

    cli_cfg = dict(proj)
    cli_cfg["from"] = "User"
    cli_cfg["type"] = "process"
    cli_cfg["name"] = process_name
    cli_cfg.pop("inherits", None)
    cli_cfg["post_process"] = []
    cli_cfg.pop("filename_format", None)
    cli_settings_json = json.dumps(cli_cfg, ensure_ascii=False).encode("utf-8")

    return ThreeMFProfile(
        profile_id=profile_id,
        path=path,
        config_hash=config_hash,
        machine_name=machine_name,
        process_name=process_name,
        filament_name=filament_name,
        filament_type=filament_type,
        filament_color=filament_color,
        filament_vendor=filament_vendor,
        filament_density=filament_density,
        layer_height=layer_height,
        infill_density=infill_density,
        nozzle_diameter=nozzle_diameter,
        curr_bed_type=curr_bed_type,
        nozzle_target=nozzle_target,
        bed_target=bed_target,
        build_volume=build_volume,
        cli_settings_json=cli_settings_json,
    )


class ProfileManager:
    """管理多個 .3mf 切片設定檔（支援小後台動態切換、上傳、刪除）。
    嚴格遵守不猜測原則：若呼叫端未指定 profile_id 且系統未設定 active profile，直接拋出 SlicerProfileError。
    """

    def __init__(self) -> None:
        self._cache: dict[str, tuple[tuple[int, int], ThreeMFProfile]] = {}

    @property
    def profiles_dir(self) -> Path:
        configured = Path(settings.orca_profiles_dir)
        if configured.is_absolute():
            return configured
        backend_root = Path(__file__).parent.parent.parent
        cand = backend_root / configured
        if cand.exists():
            return cand.resolve()
        return (backend_root / "orca" / "profiles").resolve()

    @property
    def active_config_path(self) -> Path:
        return self.profiles_dir / "active.json"

    def validate_profile_id(self, profile_id: str) -> str:
        clean = (profile_id or "").strip()
        if clean.lower().endswith(".3mf"):
            clean = clean[:-4]
        if not _PROFILE_ID_RE.fullmatch(clean):
            raise SlicerProfileError(
                f"無效的 3MF 設定檔代號 '{profile_id}'（僅允許英數字、底線與連字號）",
                code="INVALID_PROFILE_ID",
            )
        return clean

    def get_active_profile_id(self) -> str | None:
        """讀取當前明確指定的預設 profile_id（優先讀 data/runtime_config.json，次讀 active.json，再讀 ORCA_ACTIVE_PROFILE）。
        絕不自動猜測或隨便抓取目錄下的檔案。
        """
        runtime_active = runtime_config.get_active_profile_id()
        if runtime_active:
            try:
                clean = self.validate_profile_id(runtime_active)
                if (self.profiles_dir / f"{clean}.3mf").is_file():
                    return clean
            except SlicerProfileError:
                pass

        if self.active_config_path.is_file():
            try:
                data = json.loads(self.active_config_path.read_text(encoding="utf-8"))
                active_id = str(data.get("active_profile_id") or "").strip()
                if active_id:
                    return self.validate_profile_id(active_id)
            except Exception as e:
                logger.warning(f"讀取 {self.active_config_path} 失敗: {e}")

        env_active = (settings.orca_active_profile or "").strip()
        if env_active:
            return self.validate_profile_id(env_active)

        return None

    def set_active_profile_id(self, profile_id: str) -> ThreeMFProfile:
        """設定預設啟用的 3MF 設定檔（先確認檔案存在且合法，寫入 runtime_config.json 並嘗試同步 active.json）。"""
        prof = self.get_profile(profile_id)
        runtime_config.set_active_profile_id(prof.profile_id)
        try:
            self.profiles_dir.mkdir(parents=True, exist_ok=True)
            self.active_config_path.write_text(
                json.dumps({"active_profile_id": prof.profile_id}, indent=2, ensure_ascii=False) + "\n",
                encoding="utf-8",
            )
        except OSError as e:
            # 容器部署常將 ./orca/profiles 唯讀掛載 (:ro)，已持久化於 data/runtime_config.json 不影響運行
            logger.debug(f"無法寫入 {self.active_config_path}（唯讀掛載屬正常現象）: {e}")
        return prof

    def get_profile(self, profile_id: str | None = None) -> ThreeMFProfile:
        """取得指定的 3MF 設定檔；若未傳入則讀取明確設定的 active profile。
        若未設定任何 profile 或找不到該 .3mf 檔案，立即拋出 SlicerProfileError（絕不盲猜）。
        """
        target_id = (profile_id or "").strip()
        if target_id:
            target_id = self.validate_profile_id(target_id)
        else:
            active_id = self.get_active_profile_id()
            if not active_id:
                raise SlicerProfileError(
                    "未指定 3MF 切片設定檔，且後台尚未設定預設啟用的 active profile。",
                    code="PROFILE_NOT_SPECIFIED",
                )
            target_id = active_id

        path = self.profiles_dir / f"{target_id}.3mf"
        if not path.is_file():
            raise SlicerProfileError(
                f"找不到指定的 3MF 切片設定檔: '{target_id}.3mf'",
                code="PROFILE_NOT_FOUND",
            )

        st = path.stat()
        mtime_key = (st.st_mtime_ns, st.st_size)
        cached = self._cache.get(target_id)
        if cached and cached[0] == mtime_key:
            return cached[1]

        prof = _parse_3mf_bytes(path.read_bytes(), target_id, path.resolve())
        self._cache[target_id] = (mtime_key, prof)
        return prof

    def list_profiles(self) -> tuple[str | None, list[ThreeMFProfile]]:
        """列出 profiles/ 目錄下所有合法的 .3mf 設定檔與當前啟用之 profile_id。"""
        active_id = self.get_active_profile_id()
        result: list[ThreeMFProfile] = []
        if not self.profiles_dir.is_dir():
            return active_id, result

        for p in sorted(self.profiles_dir.glob("*.3mf")):
            try:
                pid = self.validate_profile_id(p.stem)
                result.append(self.get_profile(pid))
            except Exception as e:
                logger.warning(f"略過無效的 3MF 設定檔 {p.name}: {e}")
        return active_id, result

    def save_profile(self, raw_bytes: bytes, profile_id: str, set_active: bool = False) -> ThreeMFProfile:
        """驗證並儲存上傳的 .3mf 設定檔至 profiles/ 目錄。"""
        clean_id = self.validate_profile_id(profile_id)
        self.profiles_dir.mkdir(parents=True, exist_ok=True)
        target_path = (self.profiles_dir / f"{clean_id}.3mf").resolve()
        # 先在記憶體中驗證 3MF 包含合法的 Metadata/project_settings.config
        prof = _parse_3mf_bytes(raw_bytes, clean_id, target_path)
        target_path.write_bytes(raw_bytes)
        st = target_path.stat()
        self._cache[clean_id] = ((st.st_mtime_ns, st.st_size), prof)
        if set_active:
            self.set_active_profile_id(clean_id)
        return prof

    def delete_profile(self, profile_id: str) -> None:
        """刪除指定的 .3mf 設定檔（禁止刪除當前正在啟用中的預設設定檔）。"""
        clean_id = self.validate_profile_id(profile_id)
        active_id = self.get_active_profile_id()
        if clean_id == active_id:
            raise SlicerProfileError(
                f"設定檔 '{clean_id}' 目前為啟用中的預設設定檔，請先切換至其他設定檔後再刪除。",
                code="PROFILE_IN_USE",
            )
        target_path = self.profiles_dir / f"{clean_id}.3mf"
        if not target_path.is_file():
            raise SlicerProfileError(f"找不到要刪除的 3MF 設定檔: '{clean_id}.3mf'", code="PROFILE_NOT_FOUND")
        target_path.unlink()
        self._cache.pop(clean_id, None)


profile_manager = ProfileManager()


def load_3mf_profile(profile_id: str | None = None) -> ThreeMFProfile:
    """取得指定或當前啟用的 3MF 設定檔（未指定或不存在時直接拋出 SlicerProfileError）。"""
    return profile_manager.get_profile(profile_id)


def compute_slicer_config_hash(profile_id: str | None = None) -> str:
    """計算指定（或當前啟用）的 3MF 設定檔指紋 (8 碼)。
    若未指定且未設定 active profile，直接拋出 SlicerProfileError，絕不回傳假雜湊。
    """
    return profile_manager.get_profile(profile_id).config_hash


# ── 切片結果資料結構 ──────────────────────────────


@dataclass
class SliceResult:
    """OrcaSlicer 切片結果。"""

    weight_g: float  # 耗材克重
    print_time_sec: int  # 預估列印秒數
    print_time_human: str  # 人類可讀時間
    gcode_path: Path | None  # 生成的 gcode 路徑
    remote_job_id: str | None = None  # 遠端切片伺服器 job_id（供雲端邊緣同步）
    nozzle_target: float = 205.0  # 噴嘴準備/目標溫度（°C）
    bed_target: float = 60.0  # 熱床準備/目標溫度（°C）


# ── Gcode 解析 ────────────────────────────────────

# OrcaSlicer 在 gcode 尾部寫入的註解格式：
#   ; filament used [g] = 23.45
#   ; estimated printing time (normal mode) = 1h 30m 15s
WEIGHT_PATTERN = re.compile(
    r";\s*filament used \[g\]\s*=\s*(?P<weight>\d+(\.\d+)?)"
)
TIME_PATTERN = re.compile(
    r";\s*estimated printing time \(normal mode\)\s*=\s*(?P<time>.+)"
)


def parse_time_string(time_str: str) -> int:
    """將 OrcaSlicer 的時間字串轉為秒數。

    支援格式：
        "1h 30m 15s"  → 5415
        "45m 30s"     → 2730
        "30s"         → 30
        "2h 15m"      → 8100
        "1d 2h 30m"   → 95400

    Args:
        time_str: OrcaSlicer 輸出的時間字串。

    Returns:
        總秒數。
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
    """從 gcode 檔案尾部解析克重與列印時間。

    OrcaSlicer 將 metadata 寫在 gcode 檔案的最後幾行，
    因此只需讀取尾部即可。

    Args:
        gcode_path: .gcode 檔案路徑。

    Returns:
        (weight_g, print_time_sec) 元組。

    Raises:
        GcodeParseError: 無法解析必要欄位時。
    """
    try:
        # 只讀取最後 5KB，metadata 通常在這範圍內
        file_size = gcode_path.stat().st_size
        read_size = min(file_size, 5 * 1024)

        with open(gcode_path, "r", encoding="utf-8", errors="ignore") as f:
            if file_size > read_size:
                f.seek(file_size - read_size)
            tail = f.read()
    except OSError as e:
        raise GcodeParseError(f"無法讀取 gcode 檔案: {e}")

    # 提取克重
    weight_match = WEIGHT_PATTERN.search(tail)
    if not weight_match:
        raise GcodeParseError(
            "無法從 gcode 解析耗材克重 (filament used [g])。"
            "可能 OrcaSlicer 輸出格式已變更。"
        )
    weight_g = float(weight_match.group("weight"))

    # 提取列印時間
    time_match = TIME_PATTERN.search(tail)
    if not time_match:
        raise GcodeParseError(
            "無法從 gcode 解析預估列印時間 (estimated printing time)。"
            "可能 OrcaSlicer 輸出格式已變更。"
        )
    time_str = time_match.group("time").strip()
    print_time_sec = parse_time_string(time_str)

    if print_time_sec == 0:
        raise GcodeParseError(
            f"解析的列印時間為 0 秒，原始字串: '{time_str}'。"
            "時間格式可能不符合預期。"
        )

    return weight_g, print_time_sec


# ── 計價引擎 ──────────────────────────────────────


def calculate_price(weight_g: float) -> tuple[int, int, int]:
    """根據克重與執行期計價公式計算超商標準報價。

    Returns:
        (material_cost, shipping_cost, total_price) 元組，皆為新台幣整數。
    """
    res = calculate_order_pricing(weight_g, shipping_method="cvs")
    return res["material_cost"], res["shipping_cost"], res["subtotal"]


# ── 切片服務主體 ──────────────────────────────────


class SlicerService:
    """OrcaSlicer CLI 切片服務。

    使用方式：
        service = SlicerService()
        result = await service.estimate(stl_path)
    """

    def __init__(self) -> None:
        self._cache: dict[str, SliceResult] = {}
        # 限制本機同時並行執行的 OrcaSlicer 密集計算上限為 2 個行程
        # 避免 CPU/RAM 100% 導致樹莓派 Klipper 步進計時器斷訊 ("Timer too close")
        self._real_slice_semaphore = asyncio.Semaphore(2)
        # 限制遠端 Cloud Run 同時呼叫並行上限為 5（保護遠端帳單與防護請求風暴）
        self._remote_slice_semaphore = asyncio.Semaphore(5)

    def get_cached(self, job_id: str, profile_id: str | None = None) -> SliceResult | None:
        """檢查記憶體或本地磁碟是否已有切片結果。"""
        # 1. 記憶體快取
        if job_id in self._cache:
            res = self._cache[job_id]
            if res.gcode_path and res.gcode_path.is_file():
                return res

        # 2. 磁碟快取
        local_gcode = settings.gcode_path / f"{job_id}.gcode"
        if local_gcode.is_file() and local_gcode.stat().st_size > 0:
            try:
                weight_g, time_sec = parse_gcode_metadata(local_gcode)
                if weight_g > 0 and time_sec > 0:
                    nozzle_t, bed_t = 205.0, 60.0
                    try:
                        prof = load_3mf_profile(profile_id)
                        nozzle_t, bed_t = prof.nozzle_target, prof.bed_target
                    except SlicerProfileError:
                        pass
                    logger.info(f"⚡ 切片磁碟快取命中: {local_gcode.name} ({weight_g}g, {time_sec}s)")
                    result = SliceResult(
                        weight_g=weight_g,
                        print_time_sec=time_sec,
                        print_time_human=format_time_human(time_sec),
                        gcode_path=local_gcode,
                        nozzle_target=nozzle_t,
                        bed_target=bed_t,
                    )
                    self._cache[job_id] = result
                    return result
            except Exception as e:
                logger.warning(f"解析既有 G-code 快取失敗: {e}")

        return None

    async def estimate(
        self,
        stl_path: Path,
        orientation: str = "original",
        profile_id: str | None = None,
    ) -> SliceResult:
        """執行切片並回傳結果。

        嚴格校驗 3MF 設定檔（若未指定 profile_id 且未設定 active profile，直接拋出 SlicerProfileError）。
        支援記憶體快取、磁碟快取與 R2 雲端邊緣快取，避免重複切片。
        """
        # 0. 嚴格取得並驗證 3MF 設定檔（未指定或不存在立即報錯，絕不盲猜）
        profile = load_3mf_profile(profile_id)
        job_id = stl_path.stem

        # 1 & 2. 檢查記憶體與本地磁碟快取
        cached = self.get_cached(job_id, profile_id=profile.profile_id)
        if cached:
            return cached

        # 3. 檢查 Cloudflare R2 雲端儲存是否已有此 job_id 的 G-code
        if settings.r2_public_domain:
            try:
                r2_url = f"{settings.r2_public_domain.rstrip('/')}/gcodes/{job_id}.gcode"
                async with httpx.AsyncClient(timeout=5.0) as client:
                    r2_resp = await client.get(r2_url)
                    if r2_resp.status_code == 200 and len(r2_resp.content) > 0:
                        local_gcode = settings.gcode_path / f"{job_id}.gcode"
                        settings.gcode_path.mkdir(parents=True, exist_ok=True)
                        local_gcode.write_bytes(r2_resp.content)
                        weight_g, time_sec = parse_gcode_metadata(local_gcode)
                        if weight_g > 0 and time_sec > 0:
                            logger.info(f"⚡ 切片 R2 快取命中: {local_gcode.name} ({weight_g}g, {time_sec}s)")
                            result = SliceResult(
                                weight_g=weight_g,
                                print_time_sec=time_sec,
                                print_time_human=format_time_human(time_sec),
                                gcode_path=local_gcode,
                                nozzle_target=profile.nozzle_target,
                                bed_target=profile.bed_target,
                            )
                            self._cache[job_id] = result
                            return result
            except Exception as e:
                logger.debug(f"R2 快取檢查略過: {e}")

        if settings.mock_slicer:
            result = self._mock_result(job_id=job_id, profile=profile)
        elif settings.remote_slicer_url:
            result = await self._run_remote_slice(stl_path, profile=profile, orientation=orientation)
        else:
            result = await self._run_real_slice(stl_path, profile=profile, orientation=orientation)

        self._cache[job_id] = result
        return result

    def _mock_result(
        self,
        job_id: str | None = None,
        profile: ThreeMFProfile | None = None,
    ) -> SliceResult:
        """Mock Mode — 回傳模擬切片結果，供開發測試。"""
        logger.info("🔧 Mock Mode: 回傳模擬切片數據")
        filename = f"{job_id}.gcode" if job_id else "mock_model.gcode"
        mock_gcode = settings.gcode_path / filename
        nozzle_t = profile.nozzle_target if profile else 205.0
        bed_t = profile.bed_target if profile else 60.0
        try:
            mock_gcode.parent.mkdir(parents=True, exist_ok=True)
            mock_gcode.write_text(
                "; Mock G-code for CloudPrint local testing (No-op: no movement, no heating)\n"
                "; filament used [g] = 42.5\n"
                "; estimated printing time (normal mode) = 2h 0m 0s\n"
                "M117 CloudPrint Mock Test\n"
                "M400\n"
                "M84\n"
            )
        except Exception as e:
            logger.warning(f"建立 mock gcode 失敗: {e}")

        return SliceResult(
            weight_g=42.5,
            print_time_sec=7200,
            print_time_human=format_time_human(7200),
            gcode_path=mock_gcode if mock_gcode.exists() else None,
            nozzle_target=nozzle_t,
            bed_target=bed_t,
        )

    async def _run_remote_slice(
        self,
        stl_path: Path,
        profile: ThreeMFProfile,
        orientation: str = "original",
    ) -> SliceResult:
        """呼叫遠端 OrcaSlicer 雲端微服務執行切片（透過 Semaphore 限制並行防刷）。
        僅傳遞 profile_id，由遠端服務載入容器內建的受信任 .3mf 設定檔。
        """
        async with self._remote_slice_semaphore:
            logger.info(
                f"🌐 呼叫遠端切片伺服器: {settings.remote_slicer_url} "
                f"(設定檔: {profile.profile_id}, 擺放策略: {orientation})"
            )
            auth_headers = {}
            if settings.orca_api_key:
                auth_headers["Authorization"] = f"Bearer {settings.orca_api_key}"

            timeout_sec = float(runtime_config.get_operations()["slice_timeout_sec"])
            try:
                async with httpx.AsyncClient(timeout=timeout_sec) as client:
                    with open(stl_path, "rb") as f:
                        files = {"file": (stl_path.name, f, "application/octet-stream")}
                        data = {
                            "orientation": orientation,
                            "profile_id": profile.profile_id,
                        }
                        resp = await client.post(
                            settings.remote_slicer_url,
                            files=files,
                            data=data,
                            headers=auth_headers,
                        )

                    if resp.status_code == 504:
                        raise SliceTimeoutError(f"遠端切片逾時（超過 {int(timeout_sec)} 秒）")

                    if resp.status_code != 200:
                        err_detail = resp.text
                        try:
                            err_detail = resp.json().get("detail", err_detail)
                        except Exception:
                            pass
                        raise SliceFailedError(f"遠端切片失敗: {err_detail}", stderr=err_detail)

                    data = resp.json()
                    weight_g = float(data.get("model_weight_g", 0.0))
                    time_sec = int(data.get("estimated_print_time_sec", 0))
                    time_human = data.get("estimated_print_time_human") or format_time_human(time_sec)
                    nozzle_target = float(data.get("nozzle_target", profile.nozzle_target))
                    bed_target = float(data.get("bed_target", profile.bed_target))

                    # 下載遠端切片產出的 G-code 到本地 gcodes/ 目錄（供「切片預覽」與「Moonraker 列印」使用）
                    local_gcode = settings.gcode_path / f"{stl_path.stem}.gcode"
                    remote_job_id = data.get("job_id")
                    if remote_job_id:
                        try:
                            base_url = settings.remote_slicer_url.rstrip("/")
                            if base_url.endswith("/slice"):
                                base_url = base_url[:-6]
                            download_url = f"{base_url}/download/{remote_job_id}"
                            gcode_resp = await client.get(download_url, headers=auth_headers)
                            if gcode_resp.status_code == 200:
                                settings.gcode_path.mkdir(parents=True, exist_ok=True)
                                local_gcode.write_bytes(gcode_resp.content)
                                logger.info(f"💾 已從雲端下載 G-code: {local_gcode.name} ({len(gcode_resp.content)/1024:.1f} KB)")
                            else:
                                logger.warning(f"⚠️ 下載遠端 G-code 失敗: HTTP {gcode_resp.status_code}")
                        except Exception as e:
                            logger.warning(f"⚠️ 下載遠端 G-code 失敗（不影響估價）: {e}")

                    return SliceResult(
                        weight_g=weight_g,
                        print_time_sec=time_sec,
                        print_time_human=time_human,
                        gcode_path=local_gcode if local_gcode.exists() else None,
                        remote_job_id=remote_job_id,
                        nozzle_target=nozzle_target,
                        bed_target=bed_target,
                    )
            except httpx.TimeoutException:
                raise SliceTimeoutError(f"遠端切片逾時（超過 {int(timeout_sec)} 秒）")
            except httpx.RequestError as e:
                raise SliceFailedError(f"無法連線至遠端切片伺服器: {e}")

    async def _run_real_slice(
        self,
        stl_path: Path,
        profile: ThreeMFProfile,
        orientation: str = "original",
    ) -> SliceResult:
        """呼叫真實 OrcaSlicer CLI 執行切片（透過 Semaphore 限制並行上限以防止 CPU 耗盡）。"""
        async with self._real_slice_semaphore:
            # 確保正式 gcode 儲存目錄存在
            settings.gcode_path.mkdir(parents=True, exist_ok=True)

            # 建立每個切片任務獨立專屬的臨時輸出目錄，杜絕並發切片時 plate_1.gcode 覆寫或互換
            job_temp_dir = settings.gcode_path / f"tmp_{stl_path.stem}_{secrets.token_hex(4)}"
            job_temp_dir.mkdir(parents=True, exist_ok=True)

            # 組裝 CLI 指令
            cmd = self._build_command(stl_path, job_temp_dir, profile=profile, orientation=orientation)
            logger.info(f"🔧 執行 OrcaSlicer (profile={profile.profile_id}): {' '.join(cmd)}")

            timeout_sec = float(runtime_config.get_operations()["slice_timeout_sec"])
            try:
                process = await asyncio.create_subprocess_exec(
                    *cmd,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                    cwd=str(job_temp_dir.resolve()),
                )

                stdout, stderr = await asyncio.wait_for(
                    process.communicate(),
                    timeout=timeout_sec,
                )

            except asyncio.TimeoutError:
                # 超時時強制終止子程序
                try:
                    process.kill()
                    await process.wait()
                except ProcessLookupError:
                    pass
                shutil.rmtree(job_temp_dir, ignore_errors=True)
                raise SliceTimeoutError(
                    f"切片超時：超過 {int(timeout_sec)} 秒。"
                    "模型可能過於複雜，請嘗試簡化後重新上傳。"
                )
            except FileNotFoundError:
                shutil.rmtree(job_temp_dir, ignore_errors=True)
                raise SliceFailedError(
                    f"找不到 OrcaSlicer 執行檔: {settings.orca_slicer_path}。"
                    "請確認 ORCA_SLICER_PATH 環境變數設定正確。"
                )

            # 檢查結束碼
            if process.returncode != 0:
                stderr_text = (
                    stderr.decode("utf-8", errors="replace").strip()
                    + "\n"
                    + stdout.decode("utf-8", errors="replace").strip()
                ).strip()
                logger.error(f"OrcaSlicer 錯誤 (exit={process.returncode}): {stderr_text}")
                shutil.rmtree(job_temp_dir, ignore_errors=True)
                raise SliceFailedError(
                    f"OrcaSlicer 切片失敗 (exit code: {process.returncode})。"
                    "STL 檔案可能損毀或包含不支援的幾何結構。",
                    stderr=stderr_text,
                )

            # 在該任務的專屬目錄中找到產出的 gcode 檔案
            raw_gcode = self._find_gcode(job_temp_dir, stl_path)

            # 移動並命名為正式的 {stem}.gcode，放置於正式目錄中
            final_gcode = settings.gcode_path / f"{stl_path.stem}.gcode"
            shutil.move(str(raw_gcode), str(final_gcode))

            # 清理該任務的臨時切片目錄
            shutil.rmtree(job_temp_dir, ignore_errors=True)

            # 解析 gcode metadata
            weight_g, print_time_sec = parse_gcode_metadata(final_gcode)

            logger.info(
                f"✅ 切片完成: {weight_g}g, {format_time_human(print_time_sec)}, 檔案: {final_gcode.name}"
            )

            return SliceResult(
                weight_g=weight_g,
                print_time_sec=print_time_sec,
                print_time_human=format_time_human(print_time_sec),
                gcode_path=final_gcode,
                nozzle_target=profile.nozzle_target,
                bed_target=profile.bed_target,
            )

    def _build_command(
        self,
        stl_path: Path,
        output_dir: Path,
        profile: ThreeMFProfile,
        orientation: str = "original",
    ) -> list[str]:
        """組裝 OrcaSlicer CLI 指令（直接使用明確指定的 3MF 內嵌完整設定檔）。"""
        cmd = [settings.orca_slicer_path]

        isolated_datadir = output_dir / "datadir"
        isolated_datadir.mkdir(parents=True, exist_ok=True)
        cmd.extend(["--datadir", str(isolated_datadir.resolve())])

        # --slice 0（切第一個物件）
        cmd.extend(["--slice", "0"])
        cmd.extend(["--curr-bed-type", profile.curr_bed_type])
        cmd.append("--enable-support")

        # 擺放策略：
        # - algorithm_best: --orient 1 (OrcaSlicer 自動演算法)
        # - ground_largest: --ground-largest-face (最大平整面貼床)
        # - original: --orient 0 (保留模型原始設計方向)
        if orientation == "algorithm_best":
            cmd.extend(["--orient", "1"])
        elif orientation == "ground_largest":
            cmd.append("--ground-largest-face")
        else:
            cmd.extend(["--orient", "0"])

        cmd.append("--ensure-on-bed")

        # 將 3MF 內嵌之完整扁平化設定寫入臨時任務目錄並載入
        extracted_cfg_path = output_dir / "profile_settings.json"
        extracted_cfg_path.write_bytes(profile.cli_settings_json)
        cmd.extend(["--load-settings", str(extracted_cfg_path.resolve())])

        # --outputdir
        cmd.extend(["--outputdir", str(output_dir.resolve())])

        # 輸入 STL 檔案（放最後）
        cmd.append(str(stl_path.resolve()))

        return cmd

    def _find_gcode(self, output_dir: Path, stl_path: Path) -> Path:
        """在輸出目錄中找到切片生成的 gcode 檔案。

        OrcaSlicer 會根據輸入檔名自動產生 .gcode，
        檔名可能與 STL 檔名相同但副檔名不同。
        """
        stem = stl_path.stem

        # 優先尋找完全匹配的檔名
        exact_match = output_dir / f"{stem}.gcode"
        if exact_match.exists():
            return exact_match

        # OrcaSlicer CLI 的預設輸出檔名
        plate_default = output_dir / "plate_1.gcode"
        if plate_default.exists():
            return plate_default

        # 不再「猜測」：不做模糊比對、也不退而求其次取目錄中最新檔，
        # 否則併發切片時可能拿到他人的 G-code，算出別人的價格。
        raise GcodeParseError(
            f"切片完成但找不到 gcode 檔案。"
            f"已搜尋目錄: {output_dir}"
        )


# 全域 singleton
slicer_service = SlicerService()
