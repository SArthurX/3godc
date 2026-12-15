"""
3MF Slicer Profile Management (Parse, Cache, Sync & CRUD)
"""

from __future__ import annotations

import hashlib
import io
import json
import math
import os
from pathlib import Path
import re
import uuid
import zipfile

from .config import (
    MAX_PROFILE_UNCOMPRESSED_BYTES,
    MAX_PROFILE_UPLOAD_BYTES,
    MAX_PROJECT_CONFIG_BYTES,
    PROFILE_ID_RE,
    config,
    logger,
)
from .threemf import has_post_process_script, validate_zip_entries

profile_cache: dict[str, tuple[tuple[str, int, int], dict]] = {}

_COORD_PAIR_RE = re.compile(r"^\s*-?\d+(?:\.\d+)?x-?\d+(?:\.\d+)?\s*$", re.IGNORECASE)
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


def select_filament_slot_in_cfg(cli_settings_json: bytes, filament_slot: int | None) -> bytes:
    """從多槽 3MF `cli_settings_json` 中抽出指定槽位（0-based）的單色耗材設定。"""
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
        raise ValueError(f"無效的耗材槽位編號 {idx}（該設定檔僅包含 {slot_count} 個槽位）")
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


def _require_str(val: object, field_name: str, filename: str) -> str:
    parsed = _first_str(val)
    if not parsed:
        raise ValueError(f"3MF 設定檔 '{filename}' 缺少必要欄位 '{field_name}'")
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
        raise ValueError(f"3MF 設定檔 '{filename}' 缺少必要數值欄位 '{field_name}'")
    try:
        num = float(raw)  # type: ignore[arg-type]
    except (ValueError, TypeError) as e:
        raise ValueError(f"3MF 設定檔 '{filename}' 的 '{field_name}' 數值格式錯誤: {raw!r}") from e
    if not math.isfinite(num) or num < min_val or num > max_val:
        raise ValueError(
            f"3MF 設定檔 '{filename}' 的 '{field_name}' 超出安全範圍 ({min_val} ~ {max_val}): {num}"
        )
    return num


def validate_profile_id(profile_id: str) -> str:
    clean = (profile_id or "").strip()
    if clean.lower().endswith(".3mf"):
        clean = clean[:-4]
    if clean.lower() == "active" or not PROFILE_ID_RE.fullmatch(clean):
        raise ValueError(f"無效的 3MF 設定檔代號: '{profile_id}'")
    return clean


def find_profile_file(profile_id: str) -> tuple[Path, str, bool] | None:
    for directory in (config.custom_profiles_dir, config.synced_profiles_dir):
        target = directory / f"{profile_id}.3mf"
        if target.is_file():
            return target, "uploaded", True
    return None


def get_active_profile_id() -> str | None:
    """讀取當前明確指定的 active_profile_id（依序讀 custom active.json、synced active.json、ORCA_ACTIVE_PROFILE）。
    絕不自動猜測或隨便抓取目錄下的檔案。
    """
    for cfg_path in (config.custom_active_config_file, config.synced_active_config_file):
        if cfg_path.is_file():
            try:
                data = json.loads(cfg_path.read_text(encoding="utf-8"))
                aid = str(data.get("active_profile_id") or "").strip()
                if aid:
                    clean = validate_profile_id(aid)
                    if find_profile_file(clean):
                        return clean
            except Exception as e:
                logger.warning(f"讀取 {cfg_path} 失敗: {e}")

    if config.active_profile:
        clean = validate_profile_id(config.active_profile)
        if find_profile_file(clean):
            return clean

    return None


def _extract_profile_meta_from_proj(
    proj: dict,
    profile_id: str,
    filename: str,
    *,
    source: str = "uploaded",
    deletable: bool = True,
) -> dict:
    if not isinstance(proj, dict):
        raise ValueError(f"3MF 設定檔 '{filename}' 的 project_settings.config 必須為 JSON 物件")

    if has_post_process_script(proj):
        raise ValueError(f"3MF 設定檔 '{filename}' 包含 post_process 外部腳本指令，已因安全政策拒絕載入")

    canonical = json.dumps(proj, sort_keys=True, separators=(",", ":")).encode("utf-8")
    config_hash = hashlib.sha256(canonical).hexdigest()[:8]

    machine_name = _first_str(proj.get("printer_settings_id")) or _require_str(
        proj.get("printer_model"), "printer_settings_id / printer_model", filename
    )
    process_name = _require_str(proj.get("print_settings_id"), "print_settings_id", filename)
    filament_name = _require_str(proj.get("filament_settings_id"), "filament_settings_id", filename)
    filament_type = _require_str(proj.get("filament_type"), "filament_type", filename)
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

    raw_names = proj.get("filament_settings_id")
    raw_types = proj.get("filament_type")
    slot_count = min(
        max(
            len(raw_names) if isinstance(raw_names, list) else 1,
            len(raw_types) if isinstance(raw_types, list) else 1,
            1,
        ),
        16,
    )
    filament_slots: list[dict] = []
    for idx in range(slot_count):
        slot_nozzle = _at_float(
            proj.get("nozzle_temperature_initial_layer"),
            idx,
            min_val=0.0,
            max_val=450.0,
            fallback=_at_float(
                proj.get("nozzle_temperature"),
                idx,
                min_val=0.0,
                max_val=450.0,
                fallback=nozzle_target,
            ),
        )
        slot_bed = _resolve_bed_temp_at(proj, curr_bed_type, idx, bed_target)
        filament_slots.append(
            {
                "slot": idx,
                "label": f"{chr(65 + (idx // 4))}{(idx % 4) + 1}",
                "filament_name": _at_str(raw_names, idx, filament_name),
                "filament_type": _at_str(raw_types, idx, filament_type),
                "filament_color": _at_str(proj.get("filament_colour") or proj.get("filament_color"), idx, ""),
                "nozzle_target": slot_nozzle,
                "bed_target": slot_bed,
            }
        )

    cli_cfg = dict(proj)
    cli_cfg["from"] = "User"
    cli_cfg["type"] = "process"
    cli_cfg["name"] = process_name
    cli_cfg.pop("inherits", None)
    cli_cfg["post_process"] = []
    cli_cfg.pop("filename_format", None)
    cli_settings_json = json.dumps(cli_cfg, ensure_ascii=False).encode("utf-8")

    return {
        "profile_id": profile_id,
        "filename": filename,
        "config_hash": config_hash,
        "machine": machine_name,
        "process": process_name,
        "filament": filament_name,
        "filament_type": filament_type,
        "curr_bed_type": curr_bed_type,
        "nozzle_target": nozzle_target,
        "bed_target": bed_target,
        "filament_slots": filament_slots,
        "source": source,
        "deletable": deletable,
        "cli_settings_json": cli_settings_json,
    }


def parse_3mf_profile_bytes(
    raw_bytes: bytes,
    profile_id: str,
    filename: str,
    *,
    source: str,
    deletable: bool,
) -> dict:
    if not raw_bytes:
        raise ValueError(f"3MF 檔案 '{filename}' 內容為空")
    if len(raw_bytes) > MAX_PROFILE_UPLOAD_BYTES:
        raise ValueError(f"3MF 檔案 '{filename}' 超過 25MB 大小上限")
    if not raw_bytes.startswith((b"PK\x03\x04", b"PK\x05\x06")):
        raise ValueError(f"'{filename}' 不是有效的 ZIP/3MF 封裝檔")

    try:
        z = zipfile.ZipFile(io.BytesIO(raw_bytes), "r")
    except zipfile.BadZipFile as e:
        raise ValueError(f"3MF 檔案 '{filename}' 壓縮結構損毀: {e}") from e

    with z:
        infos = validate_zip_entries(z, filename, max_uncompressed_bytes=MAX_PROFILE_UNCOMPRESSED_BYTES)
        project_info = next((info for info in infos if info.filename == "Metadata/project_settings.config"), None)
        if project_info is None:
            raise ValueError(f"3MF 檔案 '{filename}' 缺少 Metadata/project_settings.config")
        if project_info.file_size > MAX_PROJECT_CONFIG_BYTES:
            raise ValueError(f"3MF 檔案 '{filename}' 的 project_settings.config 超過 2MB 限制")

        with z.open(project_info, "r") as cfg_fp:
            raw_cfg = cfg_fp.read(MAX_PROJECT_CONFIG_BYTES + 1)
        if len(raw_cfg) > MAX_PROJECT_CONFIG_BYTES:
            raise ValueError(f"3MF 檔案 '{filename}' 的 project_settings.config 實際大小超過 2MB 限制")

    try:
        proj = json.loads(raw_cfg.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as e:
        raise ValueError(f"3MF 檔案 '{filename}' 的 project_settings.config JSON 解析失敗: {e}") from e

    return _extract_profile_meta_from_proj(
        proj, profile_id, filename, source=source, deletable=deletable
    )


def load_3mf_profile(profile_id: str | None = None) -> dict:
    """從管理後台上傳/同步目錄讀取 {profile_id}.3mf 內嵌設定。
    嚴格遵守不盲猜原則：若未傳入 profile_id 且未設定 active_profile_id，直接拋出 ValueError。
    """
    target_id = (profile_id or "").strip()
    if target_id:
        target_id = validate_profile_id(target_id)
    else:
        active_id = get_active_profile_id()
        if not active_id:
            raise ValueError("未指定 3MF 切片設定檔，且未設定預設啟用的 active profile")
        target_id = active_id

    found = find_profile_file(target_id)
    if not found:
        raise FileNotFoundError(f"找不到指定的 3MF 切片設定檔: {target_id}.3mf")
    target, source, deletable = found

    st = target.stat()
    mtime_key = (str(target), st.st_mtime_ns, st.st_size)
    cached = profile_cache.get(target_id)
    if cached and cached[0] == mtime_key:
        return cached[1]

    info = parse_3mf_profile_bytes(
        target.read_bytes(),
        target_id,
        target.name,
        source=source,
        deletable=deletable,
    )
    info["path"] = target.resolve()
    profile_cache[target_id] = (mtime_key, info)
    return info


def list_profiles_summary() -> dict:
    active_id = get_active_profile_id()
    seen_ids: dict[str, Path] = {}
    for directory in (config.synced_profiles_dir, config.custom_profiles_dir):
        if directory.is_dir():
            for p in sorted(directory.glob("*.3mf")):
                seen_ids[p.stem] = p

    items = []
    for pid in sorted(seen_ids.keys()):
        try:
            prof = load_3mf_profile(pid)
            items.append({
                "profile_id": prof["profile_id"],
                "filename": prof["filename"],
                "is_active": prof["profile_id"] == active_id,
                "source": prof["source"],
                "deletable": prof["deletable"],
                "config_hash": prof["config_hash"],
                "machine": prof["machine"],
                "process": prof["process"],
                "filament": prof["filament"],
                "filament_type": prof["filament_type"],
                "nozzle_target": prof["nozzle_target"],
                "bed_target": prof["bed_target"],
            })
        except Exception as e:
            logger.warning(f"略過無效的 3MF 設定檔 {pid}.3mf: {e}")

    return {
        "active_profile_id": active_id,
        "profiles": items,
    }


def _atomic_write_profile(directory: Path, clean_id: str, raw_bytes: bytes) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / f"{clean_id}.3mf"
    tmp_path = directory / f".{clean_id}.{uuid.uuid4().hex[:8]}.tmp"
    try:
        tmp_path.write_bytes(raw_bytes)
        os.replace(tmp_path, target)
    except OSError:
        try:
            if tmp_path.exists():
                tmp_path.unlink()
        except OSError:
            pass
        raise
    return target


def save_uploaded_profile(clean_id: str, raw_bytes: bytes) -> dict:
    """驗證並寫入上傳的 3MF 設定檔；若 custom_profiles_dir 為唯讀共享磁碟則自動退回 synced_profiles_dir。"""
    parsed = parse_3mf_profile_bytes(
        raw_bytes,
        clean_id,
        f"{clean_id}.3mf",
        source="uploaded",
        deletable=True,
    )

    target = config.custom_profiles_dir / f"{clean_id}.3mf"
    synced_target = config.synced_profiles_dir / f"{clean_id}.3mf"
    incoming_sha = hashlib.sha256(raw_bytes).hexdigest()
    if target.is_file():
        existing_sha = hashlib.sha256(target.read_bytes()).hexdigest()
        if existing_sha == incoming_sha:
            try:
                if synced_target.is_file():
                    synced_target.unlink()
            except OSError:
                pass
            profile_cache.pop(clean_id, None)
            return {
                "success": True,
                "synced": "shared_volume",
                "profile_id": clean_id,
                "config_hash": parsed["config_hash"],
            }

    synced_mode = "uploaded"
    try:
        _atomic_write_profile(config.custom_profiles_dir, clean_id, raw_bytes)
    except OSError as custom_err:
        try:
            _atomic_write_profile(config.synced_profiles_dir, clean_id, raw_bytes)
            synced_mode = "synced_dir"
        except OSError as synced_err:
            raise OSError(f"儲存 3MF 設定檔失敗: {custom_err} / {synced_err}") from synced_err

    profile_cache.pop(clean_id, None)
    return {
        "success": True,
        "synced": synced_mode,
        "profile_id": clean_id,
        "config_hash": parsed["config_hash"],
    }


def delete_profile_files(clean_id: str) -> bool:
    deleted = False
    last_err: OSError | None = None
    for directory in (config.synced_profiles_dir, config.custom_profiles_dir):
        target = directory / f"{clean_id}.3mf"
        if target.is_file():
            try:
                target.unlink()
                deleted = True
            except OSError as e:
                last_err = e
    if not deleted and last_err is not None:
        raise OSError(f"無法刪除 3MF 設定檔（可能為唯讀共用磁碟）: {last_err}") from last_err
    profile_cache.pop(clean_id, None)
    return deleted
