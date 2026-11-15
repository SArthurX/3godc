"""
CloudPrint Backend — 3MF 切片設定檔解析與管理 (ProfileManager)

職責：
1. 從 OrcaSlicer 匯出的 `.3mf` 專案檔 (`Metadata/project_settings.config`) 解析機台、工藝、線材與成型範圍
2. 計算不可偽造的設定檔指紋 (`config_hash`)
3. 管理 `profiles/` 目錄下的多個 `.3mf` 設定檔與預設啟用項目（優先持久化於 `data/runtime_config.json`）
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import io
import json
import logging
from pathlib import Path
import re
import zipfile

from app.config import settings
from app.services.core.runtime_config import runtime_config

logger = logging.getLogger(__name__)

_PROFILE_ID_RE = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")


class SlicerError(Exception):
    """切片引擎基礎例外。"""

    pass


class SlicerProfileError(SlicerError):
    """3MF 設定檔未指定、不存在或解析失敗。"""

    def __init__(self, message: str, code: str = "PROFILE_ERROR"):
        super().__init__(message)
        self.code = code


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
    """管理多個 .3mf 切片設定檔（支援後台動態切換、上傳、刪除）。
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

