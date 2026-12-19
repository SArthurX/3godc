"""
CloudPrint Backend — 3MF 切片設定檔解析與管理 (ProfileManager)

職責：
1. 嚴格驗證並從 OrcaSlicer 匯出的 `.3mf` 專案檔 (`Metadata/project_settings.config`) 解析機台、工藝、線材與成型範圍
2. 防護惡意 3MF 上傳（ZIP 炸彈、路徑穿越、符號連結、post_process 腳本注入、缺少關鍵安全參數）
3. 統一管理管理員於 /admin 網頁上傳之 .3mf 設定檔（持久化於 `data/profiles/`），全面支援新增、切換與刪除
"""

from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import io
import json
import logging
import math
import os
from pathlib import Path
import re
import stat
from typing import Any
import zipfile

from app.config import settings
from app.services.core.runtime_config import runtime_config

logger = logging.getLogger(__name__)

_PROFILE_ID_RE = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")
_COORD_PAIR_RE = re.compile(r"^\s*-?\d+(?:\.\d+)?x-?\d+(?:\.\d+)?\s*$", re.IGNORECASE)
MAX_PROFILE_UPLOAD_BYTES = 25 * 1024 * 1024
MAX_PROFILE_UNCOMPRESSED_BYTES = 64 * 1024 * 1024
MAX_PROJECT_CONFIG_BYTES = 2 * 1024 * 1024
MAX_ZIP_ENTRIES = 500

# 絕不可隨多槽位拆解縮減的機台／幾何／矩陣陣列鍵名
_NON_FILAMENT_LIST_KEYS = frozenset({
    "printable_area",
    "head_wrap_detect_zone",
    "bed_exclude_area",
    "extruder_printable_area",
    "wrapping_exclude_area",
    "start_end_points",
    "flush_volumes_matrix",
    "flush_volumes_vector",
    "wiping_volumes_extruders",
    "different_settings_to_system",
    "inherits_group",
    "upward_compatible_machine",
    "print_compatible_printers",
    "small_area_infill_flow_compensation_model",
    "filament_dev_ams_drying_ams_limitations",
    "filament_dev_ams_drying_temperature",
    "filament_dev_ams_drying_time",
    "filament_dev_value_count",
})
_NON_FILAMENT_LIST_PREFIXES = (
    "machine_",
    "extruder_",
    "bed_exclude",
    "printable_",
    "head_wrap_",
    "wipe_tower_",
    "wiping_",
    "flush_",
    "imex_",
    "parallel_printheads_",
    "overhang_1_",
    "overhang_2_",
    "overhang_3_",
    "overhang_4_",
)


class SlicerError(Exception):
    """切片引擎基礎例外。"""

    pass


class SlicerProfileError(SlicerError):
    """3MF 設定檔未指定、不存在或解析/安全驗證失敗。"""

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
    filament_slots: list[dict[str, Any]] = field(default_factory=list)
    source: str = "uploaded"
    deletable: bool = True

    def get_slot(self, slot: int | None = None) -> dict[str, Any]:
        """取得指定槽位（0-based）的耗材規格；未指定時回傳第 0 槽。"""
        if not self.filament_slots:
            return {
                "slot": 0,
                "label": "A1",
                "filament_name": self.filament_name,
                "filament_type": self.filament_type,
                "filament_color": self.filament_color,
                "filament_vendor": self.filament_vendor,
                "filament_density": self.filament_density,
                "nozzle_target": self.nozzle_target,
                "bed_target": self.bed_target,
            }
        idx = 0 if slot is None else int(slot)
        if idx < 0 or idx >= len(self.filament_slots):
            raise SlicerProfileError(
                f"無效的耗材槽位編號 {idx}（設定檔 '{self.profile_id}.3mf' 共有 {len(self.filament_slots)} 槽）",
                code="INVALID_FILAMENT_SLOT",
            )
        return self.filament_slots[idx]

    def to_dict(self, active_id: str | None = None) -> dict:
        return {
            "profile_id": self.profile_id,
            "filename": self.path.name,
            "is_active": self.profile_id == active_id if active_id is not None else False,
            "source": self.source,
            "deletable": self.deletable,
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
            "filament_slots": list(self.filament_slots),
            "build_volume": {
                "x": self.build_volume[0],
                "y": self.build_volume[1],
                "z": self.build_volume[2],
            },
        }


def normalize_color_hex(raw: object) -> str:
    """正規化線材色票為標準 #RRGGBB（自動裁切 Bambu/Orca 8 碼 RGBA 色票的 alpha 尾碼）。"""
    text = str(raw or "").strip()
    if not text:
        return ""
    s = text.lstrip("#").upper()
    if len(s) == 8 and all(ch in "0123456789ABCDEF" for ch in s):
        return f"#{s[:6]}"
    if len(s) == 6 and all(ch in "0123456789ABCDEF" for ch in s):
        return f"#{s}"
    if len(s) == 3 and all(ch in "0123456789ABCDEF" for ch in s):
        return f"#{s}"
    return text


def _first_str(val: object) -> str:
    if isinstance(val, list):
        for item in val:
            s = str(item or "").strip()
            if s:
                return s
        return ""
    if val is not None:
        return str(val).strip()
    return ""


def _at_str(val: object, idx: int, fallback: str = "") -> str:
    if isinstance(val, list):
        if 0 <= idx < len(val):
            s = str(val[idx] or "").strip()
            if s:
                return s
        return _first_str(val) or fallback
    if val is not None:
        s = str(val).strip()
        if s:
            return s
    return fallback


def _at_float(val: object, idx: int, *, min_val: float, max_val: float, fallback: float) -> float:
    raw: object = None
    if isinstance(val, list):
        if 0 <= idx < len(val):
            raw = val[idx]
        elif val:
            raw = val[0]
    else:
        raw = val
    if raw is None or raw == "":
        return fallback
    try:
        num = float(raw)  # type: ignore[arg-type]
    except (ValueError, TypeError):
        return fallback
    if not math.isfinite(num) or num < min_val or num > max_val:
        return fallback
    return num


def _bed_temp_keys_for_plate(curr_bed_type: str) -> tuple[str, ...]:
    low = (curr_bed_type or "").strip().lower()
    if "textured" in low and "cool" in low:
        return ("textured_cool_plate_temp_initial_layer", "textured_cool_plate_temp", "hot_plate_temp_initial_layer", "hot_plate_temp")
    if "textured" in low:
        return ("textured_plate_temp_initial_layer", "textured_plate_temp", "hot_plate_temp_initial_layer", "hot_plate_temp")
    if "supertack" in low:
        return ("supertack_plate_temp_initial_layer", "supertack_plate_temp", "hot_plate_temp_initial_layer", "hot_plate_temp")
    if "cool" in low:
        return ("cool_plate_temp_initial_layer", "cool_plate_temp", "hot_plate_temp_initial_layer", "hot_plate_temp")
    if "engineering" in low:
        return ("eng_plate_temp_initial_layer", "eng_plate_temp", "hot_plate_temp_initial_layer", "hot_plate_temp")
    return ("hot_plate_temp_initial_layer", "hot_plate_temp")


def _resolve_bed_temp_at(proj: dict, curr_bed_type: str, idx: int, fallback: float) -> float:
    for key in _bed_temp_keys_for_plate(curr_bed_type):
        val = proj.get(key)
        if val is None:
            continue
        parsed = _at_float(val, idx, min_val=0.0, max_val=160.0, fallback=-1.0)
        if parsed > 0.0:
            return parsed
    return fallback


def _extract_filament_slots(
    proj: dict,
    *,
    curr_bed_type: str,
    default_name: str,
    default_type: str,
    default_color: str,
    default_vendor: str,
    default_density: float,
    default_nozzle: float,
    default_bed: float,
) -> list[dict[str, Any]]:
    raw_names = proj.get("filament_settings_id")
    raw_types = proj.get("filament_type")
    slot_count = max(
        len(raw_names) if isinstance(raw_names, list) else 1,
        len(raw_types) if isinstance(raw_types, list) else 1,
        1,
    )
    slot_count = min(slot_count, 16)

    slots: list[dict[str, Any]] = []
    for idx in range(slot_count):
        unit_char = chr(65 + (idx // 4))
        label = f"{unit_char}{(idx % 4) + 1}"
        nozzle_t = _at_float(
            proj.get("nozzle_temperature_initial_layer"),
            idx,
            min_val=0.0,
            max_val=450.0,
            fallback=_at_float(
                proj.get("nozzle_temperature"),
                idx,
                min_val=0.0,
                max_val=450.0,
                fallback=default_nozzle,
            ),
        )
        bed_t = _resolve_bed_temp_at(proj, curr_bed_type, idx, default_bed)
        slots.append(
            {
                "slot": idx,
                "label": label,
                "filament_name": _at_str(raw_names, idx, default_name),
                "filament_type": _at_str(raw_types, idx, default_type),
                "filament_color": normalize_color_hex(
                    _at_str(proj.get("filament_colour") or proj.get("filament_color"), idx, default_color)
                ),
                "filament_vendor": _at_str(proj.get("filament_vendor"), idx, default_vendor),
                "filament_density": _at_float(
                    proj.get("filament_density"),
                    idx,
                    min_val=0.3,
                    max_val=10.0,
                    fallback=default_density,
                ),
                "nozzle_target": nozzle_t,
                "bed_target": bed_t,
            }
        )
    return slots


def select_filament_slot_in_cfg(cli_settings_json: bytes, filament_slot: int | None) -> bytes:
    """從多槽 3MF `cli_settings_json` 中精準抽出指定槽位（0-based）的單色耗材設定。
    嚴格保留機台熱床座標、速度上限與幾何陣列，僅對多槽耗材陣列取 `[val[slot]]`。
    """
    if filament_slot is None:
        return cli_settings_json

    cfg = json.loads(cli_settings_json.decode("utf-8"))
    raw_ids = cfg.get("filament_settings_id")
    raw_types = cfg.get("filament_type")
    slot_count = max(
        len(raw_ids) if isinstance(raw_ids, list) else 1,
        len(raw_types) if isinstance(raw_types, list) else 1,
        1,
    )
    idx = int(filament_slot)
    if idx < 0 or idx >= slot_count:
        raise SlicerProfileError(
            f"無效的耗材槽位編號 {idx}（該設定檔僅包含 {slot_count} 個槽位）",
            code="INVALID_FILAMENT_SLOT",
        )
    if slot_count <= 1:
        return cli_settings_json

    for key, val in list(cfg.items()):
        if not isinstance(val, list) or len(val) != slot_count:
            continue
        if key in _NON_FILAMENT_LIST_KEYS or key.startswith(_NON_FILAMENT_LIST_PREFIXES):
            continue
        if any(isinstance(item, str) and _COORD_PAIR_RE.match(item) for item in val):
            continue
        cfg[key] = [val[idx]]

    if "filament_self_index" in cfg:
        cfg["filament_self_index"] = ["1"]
    if "flush_volumes_matrix" in cfg:
        cfg["flush_volumes_matrix"] = ["0"]
    if "flush_volumes_vector" in cfg:
        cfg["flush_volumes_vector"] = ["140", "140"]
    cfg.pop("different_settings_to_system", None)
    cfg.pop("inherits_group", None)
    cfg["enable_prime_tower"] = "0"
    return json.dumps(cfg, ensure_ascii=False).encode("utf-8")


def _require_str(val: object, field_name: str, filename: str) -> str:
    parsed = _first_str(val)
    if not parsed:
        raise SlicerProfileError(
            f"3MF 設定檔 '{filename}' 缺少必要欄位 '{field_name}'",
            code="INVALID_3MF_PROFILE",
        )
    return parsed


def _require_float(
    val: object,
    field_name: str,
    filename: str,
    *,
    min_val: float,
    max_val: float,
) -> float:
    raw = val[0] if isinstance(val, list) and val else val
    if raw is None or raw == "":
        raise SlicerProfileError(
            f"3MF 設定檔 '{filename}' 缺少必要數值欄位 '{field_name}'",
            code="INVALID_3MF_PROFILE",
        )
    try:
        num = float(raw)  # type: ignore[arg-type]
    except (ValueError, TypeError):
        raise SlicerProfileError(
            f"3MF 設定檔 '{filename}' 的 '{field_name}' 數值格式錯誤: {raw!r}",
            code="INVALID_3MF_PROFILE",
        )
    if not math.isfinite(num) or num < min_val or num > max_val:
        raise SlicerProfileError(
            f"3MF 設定檔 '{filename}' 的 '{field_name}' 超出合理安全範圍 ({min_val} ~ {max_val}): {num}",
            code="INVALID_3MF_PROFILE",
        )
    return num


def _parse_build_volume(proj: dict, filename: str = "profile.3mf") -> tuple[float, float, float]:
    """從 3MF project_settings.config 的 printable_area 與 printable_height 嚴格解析成型範圍 (X, Y, Z)。"""
    area = proj.get("printable_area")
    if not isinstance(area, list) or len(area) < 2:
        raise SlicerProfileError(
            f"3MF 設定檔 '{filename}' 缺少有效的 printable_area 熱床尺寸定義",
            code="INVALID_3MF_PROFILE",
        )

    xs: list[float] = []
    ys: list[float] = []
    for pt in area:
        if isinstance(pt, str) and "x" in pt.lower():
            parts = pt.lower().split("x")
            if len(parts) == 2:
                try:
                    x = float(parts[0])
                    y = float(parts[1])
                    if math.isfinite(x) and math.isfinite(y):
                        xs.append(x)
                        ys.append(y)
                except ValueError:
                    continue

    if not xs or not ys:
        raise SlicerProfileError(
            f"3MF 設定檔 '{filename}' 的 printable_area 座標無法解析",
            code="INVALID_3MF_PROFILE",
        )

    x_span = max(xs) - min(xs)
    y_span = max(ys) - min(ys)
    z_height = _require_float(proj.get("printable_height"), "printable_height", filename, min_val=10.0, max_val=2000.0)

    if x_span <= 0 or x_span > 2000 or y_span <= 0 or y_span > 2000:
        raise SlicerProfileError(
            f"3MF 設定檔 '{filename}' 的熱床面積尺寸不合法 ({x_span}×{y_span}mm)",
            code="INVALID_3MF_PROFILE",
        )

    return (x_span, y_span, z_height)


def _validate_zip_archive(raw_3mf: bytes, filename: str) -> dict:
    """驗證 .3mf ZIP 結構安全性（Magic Header、防 Zip Bomb、防 Path Traversal、防 Symlink）並讀取 project_settings.config。"""
    if not raw_3mf:
        raise SlicerProfileError("上傳的 3MF 檔案為空", code="EMPTY_PROFILE_FILE")
    if len(raw_3mf) > MAX_PROFILE_UPLOAD_BYTES:
        raise SlicerProfileError(
            f"3MF 設定檔超過大小上限 ({MAX_PROFILE_UPLOAD_BYTES // 1024 // 1024} MB)",
            code="PROFILE_TOO_LARGE",
        )
    if not raw_3mf.startswith(b"PK\x03\x04"):
        raise SlicerProfileError(
            f"檔案 '{filename}' 不是有效的 ZIP / 3MF 格式（檔頭不符）",
            code="INVALID_3MF_PROFILE",
        )

    try:
        with zipfile.ZipFile(io.BytesIO(raw_3mf), "r") as z:
            infos = z.infolist()
            if len(infos) > MAX_ZIP_ENTRIES:
                raise SlicerProfileError(
                    f"3MF 壓縮包內含過多條目 ({len(infos)} > {MAX_ZIP_ENTRIES})",
                    code="UNSAFE_3MF_PROFILE",
                )

            total_uncompressed = 0
            cfg_info: zipfile.ZipInfo | None = None
            for info in infos:
                name = info.filename
                if name.startswith(("/", "\\")) or ".." in Path(name).parts:
                    raise SlicerProfileError(
                        f"3MF 壓縮包內含不安全的路徑穿越條目: '{name}'",
                        code="UNSAFE_3MF_PROFILE",
                    )
                mode = info.external_attr >> 16
                if stat.S_ISLNK(mode):
                    raise SlicerProfileError(
                        f"3MF 壓縮包內含不允許的符號連結 (Symlink): '{name}'",
                        code="UNSAFE_3MF_PROFILE",
                    )
                if info.file_size < 0:
                    raise SlicerProfileError("3MF 條目大小異常", code="UNSAFE_3MF_PROFILE")
                total_uncompressed += info.file_size
                if total_uncompressed > MAX_PROFILE_UNCOMPRESSED_BYTES:
                    raise SlicerProfileError(
                        f"3MF 解壓縮容量超過安全上限 ({MAX_PROFILE_UNCOMPRESSED_BYTES // 1024 // 1024} MB)",
                        code="UNSAFE_3MF_PROFILE",
                    )
                if name == "Metadata/project_settings.config":
                    cfg_info = info

            if cfg_info is None:
                raise SlicerProfileError(
                    f"3MF 檔案 '{filename}' 缺少 Metadata/project_settings.config（請由 OrcaSlicer 匯出專案檔產生）",
                    code="INVALID_3MF_PROFILE",
                )
            if cfg_info.file_size > MAX_PROJECT_CONFIG_BYTES:
                raise SlicerProfileError(
                    f"Metadata/project_settings.config 超過 {MAX_PROJECT_CONFIG_BYTES // 1024 // 1024} MB 安全上限",
                    code="UNSAFE_3MF_PROFILE",
                )

            raw_cfg = z.read(cfg_info)
            if len(raw_cfg) > MAX_PROJECT_CONFIG_BYTES:
                raise SlicerProfileError(
                    "Metadata/project_settings.config 實際解壓後超過安全上限",
                    code="UNSAFE_3MF_PROFILE",
                )
    except SlicerProfileError:
        raise
    except Exception as e:
        logger.warning(f"驗證 3MF 壓縮包 '{filename}' 失敗: {e}")
        raise SlicerProfileError(
            f"無法讀取 3MF 設定檔 '{filename}'（檔案損毀或格式錯誤）",
            code="INVALID_3MF_PROFILE",
        )

    try:
        proj = json.loads(raw_cfg.decode("utf-8"))
    except Exception as e:
        raise SlicerProfileError(
            f"3MF 內的 Metadata/project_settings.config 不是合法 JSON ({e})",
            code="INVALID_3MF_PROFILE",
        )

    if not isinstance(proj, dict):
        raise SlicerProfileError(
            "3MF Metadata/project_settings.config 必須為 JSON 物件",
            code="INVALID_3MF_PROFILE",
        )

    return proj


def _parse_3mf_bytes(
    raw_3mf: bytes,
    profile_id: str,
    path: Path,
    *,
    source: str = "uploaded",
    deletable: bool = True,
) -> ThreeMFProfile:
    """驗證並解析 .3mf 二進位內容中的 Metadata/project_settings.config。"""
    filename = path.name
    proj = _validate_zip_archive(raw_3mf, filename)

    # 安全阻斷：拒絕內含 post_process 外部執行腳本指令的 3MF（防範 OrcaSlicer 執行系統指令 RCE）
    post_proc = proj.get("post_process")
    has_post_proc = (
        any(str(item).strip() for item in post_proc)
        if isinstance(post_proc, list)
        else bool(str(post_proc or "").strip())
    )
    if has_post_proc:
        raise SlicerProfileError(
            f"3MF 設定檔 '{filename}' 包含 post_process 外部腳本指令，基於安全考量拒絕載入。",
            code="UNSAFE_3MF_PROFILE",
        )

    canonical = json.dumps(proj, sort_keys=True, separators=(",", ":")).encode("utf-8")
    config_hash = hashlib.sha256(canonical).hexdigest()[:8]

    machine_name = _first_str(proj.get("printer_settings_id")) or _require_str(
        proj.get("printer_model"), "printer_settings_id / printer_model", filename
    )
    process_name = _require_str(proj.get("print_settings_id"), "print_settings_id", filename)
    filament_name = _require_str(proj.get("filament_settings_id"), "filament_settings_id", filename)
    filament_type = _require_str(proj.get("filament_type"), "filament_type", filename)
    filament_color = normalize_color_hex(_first_str(proj.get("filament_colour") or proj.get("filament_color")))
    filament_vendor = _first_str(proj.get("filament_vendor"))
    filament_density = _require_float(proj.get("filament_density"), "filament_density", filename, min_val=0.3, max_val=10.0)
    layer_height = _require_float(proj.get("layer_height"), "layer_height", filename, min_val=0.04, max_val=1.5)

    infill_raw = _first_str(proj.get("sparse_infill_density"))
    if not infill_raw:
        raise SlicerProfileError(f"3MF 設定檔 '{filename}' 缺少 sparse_infill_density", code="INVALID_3MF_PROFILE")
    infill_density = infill_raw if infill_raw.endswith("%") else f"{infill_raw}%"

    nozzle_diameter = _require_float(proj.get("nozzle_diameter"), "nozzle_diameter", filename, min_val=0.1, max_val=2.0)
    curr_bed_type = _require_str(proj.get("curr_bed_type"), "curr_bed_type", filename)
    nozzle_target = _require_float(
        proj.get("nozzle_temperature_initial_layer") or proj.get("nozzle_temperature"),
        "nozzle_temperature",
        filename,
        min_val=0.0,
        max_val=450.0,
    )
    bed_target = _require_float(
        proj.get("hot_plate_temp_initial_layer") or proj.get("hot_plate_temp"),
        "hot_plate_temp",
        filename,
        min_val=0.0,
        max_val=160.0,
    )
    bed_target = _resolve_bed_temp_at(proj, curr_bed_type, 0, bed_target)
    build_volume = _parse_build_volume(proj, filename=filename)
    filament_slots = _extract_filament_slots(
        proj,
        curr_bed_type=curr_bed_type,
        default_name=filament_name,
        default_type=filament_type,
        default_color=filament_color,
        default_vendor=filament_vendor,
        default_density=filament_density,
        default_nozzle=nozzle_target,
        default_bed=bed_target,
    )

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
        filament_slots=filament_slots,
        source=source,
        deletable=deletable,
    )


class ProfileManager:
    """管理多個 .3mf 切片設定檔（支援網頁上傳至持久化目錄、切換與刪除）。
    嚴格遵守不猜測原則：若未指定 profile_id 且系統未設定 active profile，直接拋出 SlicerProfileError。
    """

    def __init__(self) -> None:
        self._cache: dict[str, tuple[tuple[str, int, int], ThreeMFProfile]] = {}

    @property
    def custom_profiles_dir(self) -> Path:
        configured = Path(settings.custom_profiles_dir)
        if configured.is_absolute():
            return configured
        backend_root = Path(__file__).resolve().parents[3]
        return (backend_root / configured).resolve()

    @property
    def active_config_path(self) -> Path:
        return self.custom_profiles_dir / "active.json"

    def validate_profile_id(self, profile_id: str) -> str:
        clean = (profile_id or "").strip()
        if clean.lower().endswith(".3mf"):
            clean = clean[:-4]
        if clean.lower() == "active" or not _PROFILE_ID_RE.fullmatch(clean):
            raise SlicerProfileError(
                f"無效的 3MF 設定檔代號 '{profile_id}'（僅允許 1~64 碼英數字、底線與連字號）",
                code="INVALID_PROFILE_ID",
            )
        return clean

    def _find_profile_file(self, profile_id: str) -> tuple[Path, str, bool] | None:
        custom_path = self.custom_profiles_dir / f"{profile_id}.3mf"
        if custom_path.is_file():
            return custom_path, "uploaded", True

        return None

    def get_active_profile_id(self) -> str | None:
        """讀取當前明確指定的預設 profile_id（優先讀 data/runtime_config.json，次讀 data/profiles/active.json，再讀 ORCA_ACTIVE_PROFILE）。
        絕不自動猜測或隨便抓取目錄下的檔案。
        """
        runtime_active = runtime_config.get_active_profile_id()
        if runtime_active:
            try:
                clean = self.validate_profile_id(runtime_active)
                if self._find_profile_file(clean):
                    return clean
            except SlicerProfileError:
                pass

        active_file = self.custom_profiles_dir / "active.json"
        if active_file.is_file():
            try:
                data = json.loads(active_file.read_text(encoding="utf-8"))
                active_id = str(data.get("active_profile_id") or "").strip()
                if active_id:
                    clean = self.validate_profile_id(active_id)
                    if self._find_profile_file(clean):
                        return clean
            except Exception as e:
                logger.warning(f"讀取 {active_file} 失敗: {e}")

        env_active = (settings.orca_active_profile or "").strip()
        if env_active:
            clean = self.validate_profile_id(env_active)
            if self._find_profile_file(clean):
                return clean

        return None

    def set_active_profile_id(self, profile_id: str) -> ThreeMFProfile:
        """設定預設啟用的 3MF 設定檔（先確認檔案存在且合法，寫入 runtime_config.json 與 data/profiles/active.json）。"""
        prof = self.get_profile(profile_id)
        runtime_config.set_active_profile_id(prof.profile_id)
        payload = json.dumps({"active_profile_id": prof.profile_id}, indent=2, ensure_ascii=False) + "\n"
        try:
            self.custom_profiles_dir.mkdir(parents=True, exist_ok=True)
            (self.custom_profiles_dir / "active.json").write_text(payload, encoding="utf-8")
        except OSError as e:
            logger.debug(f"無法寫入 {self.custom_profiles_dir / 'active.json'}: {e}")
        return prof

    def get_profile(self, profile_id: str | None = None) -> ThreeMFProfile:
        """取得指定的 3MF 設定檔；若未傳入則讀取明確設定的 active profile。"""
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

        found = self._find_profile_file(target_id)
        if not found:
            raise SlicerProfileError(
                f"找不到指定的 3MF 切片設定檔: '{target_id}.3mf'",
                code="PROFILE_NOT_FOUND",
            )
        path, source, deletable = found

        st = path.stat()
        cache_key = (str(path.resolve()), st.st_mtime_ns, st.st_size)
        cached = self._cache.get(target_id)
        if cached and cached[0] == cache_key:
            return cached[1]

        prof = _parse_3mf_bytes(
            path.read_bytes(),
            target_id,
            path.resolve(),
            source=source,
            deletable=deletable,
        )
        self._cache[target_id] = (cache_key, prof)
        return prof

    def get_profile_raw_bytes(self, profile_id: str) -> bytes:
        prof = self.get_profile(profile_id)
        return prof.path.read_bytes()

    def list_profiles(self) -> tuple[str | None, list[ThreeMFProfile]]:
        """列出後台上傳目錄 (data/profiles/) 中所有合法的 .3mf 設定檔。"""
        active_id = self.get_active_profile_id()
        seen_ids: set[str] = set()

        if self.custom_profiles_dir.is_dir():
            for p in sorted(self.custom_profiles_dir.glob("*.3mf")):
                try:
                    pid = self.validate_profile_id(p.stem)
                    seen_ids.add(pid)
                except SlicerProfileError:
                    continue

        result: list[ThreeMFProfile] = []
        for pid in sorted(seen_ids):
            try:
                result.append(self.get_profile(pid))
            except Exception as e:
                logger.warning(f"略過無效的 3MF 設定檔 {pid}.3mf: {e}")

        return active_id, result

    def save_profile(self, raw_bytes: bytes, profile_id: str, set_active: bool = False) -> ThreeMFProfile:
        """嚴格驗證並原子寫入上傳的 .3mf 設定檔至持久化目錄 (data/profiles/)。"""
        clean_id = self.validate_profile_id(profile_id)
        dest_dir = self.custom_profiles_dir.resolve()
        dest_dir.mkdir(parents=True, exist_ok=True)

        target_path = (dest_dir / f"{clean_id}.3mf").resolve()
        if target_path.parent != dest_dir:
            raise SlicerProfileError("非法的目標檔案路徑", code="INVALID_PROFILE_ID")

        # 先於記憶體中完成全套安全檢查與欄位驗證，未通過絕不寫入磁碟
        prof = _parse_3mf_bytes(
            raw_bytes,
            clean_id,
            target_path,
            source="uploaded",
            deletable=True,
        )

        tmp_path = dest_dir / f".{clean_id}.{os.getpid()}.tmp"
        try:
            tmp_path.write_bytes(raw_bytes)
            os.replace(tmp_path, target_path)
        finally:
            if tmp_path.exists():
                tmp_path.unlink(missing_ok=True)

        st = target_path.stat()
        self._cache[clean_id] = ((str(target_path), st.st_mtime_ns, st.st_size), prof)
        if set_active:
            self.set_active_profile_id(clean_id)
        return prof

    def delete_profile(self, profile_id: str) -> None:
        """刪除後台上傳的 .3mf 設定檔（禁止刪除當前啟用中的預設設定檔）。"""
        clean_id = self.validate_profile_id(profile_id)
        active_id = self.get_active_profile_id()
        if clean_id == active_id:
            raise SlicerProfileError(
                f"設定檔 '{clean_id}' 目前為啟用中的預設設定檔，請先切換至其他設定檔後再刪除。",
                code="PROFILE_IN_USE",
            )

        custom_path = self.custom_profiles_dir / f"{clean_id}.3mf"
        if custom_path.is_file():
            custom_path.unlink()
            self._cache.pop(clean_id, None)
            return

        raise SlicerProfileError(f"找不到要刪除的 3MF 設定檔: '{clean_id}.3mf'", code="PROFILE_NOT_FOUND")


profile_manager = ProfileManager()


def load_3mf_profile(profile_id: str | None = None) -> ThreeMFProfile:
    """取得指定或當前啟用的 3MF 設定檔（未指定或不存在時直接拋出 SlicerProfileError）。"""
    return profile_manager.get_profile(profile_id)


def compute_slicer_config_hash(profile_id: str | None = None) -> str:
    """計算指定（或當前啟用）的 3MF 設定檔指紋 (8 碼)。"""
    return profile_manager.get_profile(profile_id).config_hash


def _has_valid_build_volume(bv: object) -> bool:
    if not isinstance(bv, dict):
        return False
    try:
        return float(bv.get("x") or 0) > 0 and float(bv.get("y") or 0) > 0 and float(bv.get("z") or 0) > 0
    except (TypeError, ValueError):
        return False


def resolve_order_filament_meta(order: dict[str, Any], driver: Any = None) -> dict[str, Any]:
    """為訂單解析或補齊線材色票、材質名稱與熱床尺寸（相容未持久化 filament_color 之舊訂單）。"""
    resolved_color = normalize_color_hex(order.get("filament_color"))
    resolved_type = str(order.get("filament_type") or "").strip()
    resolved_display_name = str(order.get("filament_display_name") or "").strip()
    raw_bv = order.get("build_volume")
    resolved_bv: dict[str, float] | None = raw_bv if _has_valid_build_volume(raw_bv) else None

    if not (resolved_color and resolved_bv and resolved_type and resolved_display_name):
        prof: ThreeMFProfile | None = None
        cand_ids: list[str | None] = []
        order_pid = str(order.get("profile_id") or "").strip()
        if order_pid:
            cand_ids.append(order_pid)
        if driver is not None and getattr(driver, "config", None) is not None:
            for pid in getattr(driver.config, "profile_ids", None) or []:
                clean_pid = str(pid or "").strip()
                if clean_pid and clean_pid not in cand_ids:
                    cand_ids.append(clean_pid)
        cand_ids.append(None)

        for cand_pid in cand_ids:
            try:
                prof = load_3mf_profile(cand_pid)
                break
            except SlicerProfileError:
                continue

        if prof is not None:
            raw_slot = order.get("ams_slot") if order.get("ams_slot") is not None else order.get("filament_slot")
            slot_idx: int | None = None
            slot_meta: dict[str, Any] | None = None
            if raw_slot is not None and raw_slot != "":
                try:
                    slot_idx = int(raw_slot)
                    slot_meta = prof.get_slot(slot_idx)
                except (ValueError, TypeError, SlicerProfileError):
                    slot_idx = None
                    slot_meta = None

            if not resolved_color:
                resolved_color = normalize_color_hex(
                    (slot_meta or {}).get("filament_color") or prof.filament_color
                )
            if not resolved_type:
                resolved_type = str((slot_meta or {}).get("filament_type") or prof.filament_type or "").strip()
            if not resolved_display_name:
                if slot_idx is not None and driver is not None and getattr(driver, "config", None) is not None:
                    opts = getattr(driver.config, "driver_options", None) or {}
                    resolved_display_name = str(opts.get(f"slot_label_{slot_idx}", "")).strip()
                elif slot_idx is None and driver is not None and getattr(driver, "config", None) is not None:
                    resolved_display_name = str(getattr(driver.config, "material_label", "") or "").strip()
                if not resolved_display_name:
                    raw_name = str((slot_meta or {}).get("filament_name") or prof.filament_name or "").strip()
                    resolved_display_name = re.sub(r"\s*@.*$", "", raw_name).strip() or resolved_type
            if resolved_bv is None:
                resolved_bv = {
                    "x": prof.build_volume[0],
                    "y": prof.build_volume[1],
                    "z": prof.build_volume[2],
                }

    out: dict[str, Any] = {}
    if resolved_color:
        out["filament_color"] = resolved_color
    if resolved_type:
        out["filament_type"] = resolved_type
    if resolved_display_name:
        out["filament_display_name"] = resolved_display_name
    if resolved_bv is not None:
        out["build_volume"] = resolved_bv
    return out
