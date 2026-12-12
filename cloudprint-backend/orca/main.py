"""
OrcaSlicer Cloud Slicing Microservice
-------------------------------------
獨立的無頭 OrcaSlicer 切片 API，專門部署在 Render / Hugging Face 等雲端容器環境。
主後端（如運作在樹莓派 Raspberry Pi Zero 2W）只需發送 STL 檔案至此服務即可獲得切片克重與時間數據。
"""

import asyncio
import io
import logging
import math
import os
from pathlib import Path
import re
import secrets
import shutil
import struct
import time
import uuid
import zipfile
import xml.etree.ElementTree as ET

from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, UploadFile, status
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel

logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)-7s | %(message)s")
logger = logging.getLogger("orca-service")

_ENABLE_DOCS = os.getenv("ENABLE_DOCS", "").lower() == "true"
app = FastAPI(
    title="OrcaSlicer Cloud Service",
    version="1.0.0",
    docs_url="/docs" if _ENABLE_DOCS else None,
    redoc_url=None,
    openapi_url="/openapi.json" if _ENABLE_DOCS else None,
)

CUSTOM_PROFILES_DIR = Path(os.getenv("ORCA_CUSTOM_PROFILES_DIR", "/app/data/profiles"))
SYNCED_PROFILES_DIR = Path(os.getenv("ORCA_SYNCED_PROFILES_DIR", "/app/synced_profiles"))
CUSTOM_ACTIVE_CONFIG_FILE = CUSTOM_PROFILES_DIR / "active.json"
SYNCED_ACTIVE_CONFIG_FILE = SYNCED_PROFILES_DIR / "active.json"
DEFAULT_ACTIVE_PROFILE = os.getenv("ORCA_ACTIVE_PROFILE", "").strip()

ORCA_BIN = os.getenv("ORCA_BIN", "/usr/local/bin/orca-slicer")
JOBS_DIR = Path(os.getenv("JOBS_DIR", "/tmp/orca_jobs"))
JOBS_DIR.mkdir(parents=True, exist_ok=True)

ORCA_API_KEY = os.getenv("ORCA_API_KEY", "").strip()
_JOB_ID_RE = re.compile(r"^[0-9a-f]{12}$")

_slice_semaphore = asyncio.Semaphore(max(1, int(os.getenv("MAX_CONCURRENT_SLICES", "1"))))

# 受控強度預設檔白名單（僅允許安全覆寫外牆層數與稀疏填充密度，絕不接受任意 JSON 注入）
STRENGTH_PRESETS: dict[str, dict[str, str]] = {
    "standard": {},  # 日常擺飾：沿用 3MF 設定檔預設值
    "durable": {"wall_loops": "3", "sparse_infill_density": "25%"},  # 加強耐用
    "strong": {"wall_loops": "4", "sparse_infill_density": "40%"},  # 高強度結構
}


def normalize_strength(strength: str | None) -> str:
    key = (strength or "standard").strip().lower()
    return key if key in STRENGTH_PRESETS else "standard"


def apply_strength_overrides(cli_settings_json: bytes, strength: str) -> bytes:
    overrides = STRENGTH_PRESETS.get(normalize_strength(strength))
    if not overrides:
        return cli_settings_json
    cfg = json.loads(cli_settings_json.decode("utf-8"))
    cfg.update(overrides)
    return json.dumps(cfg, ensure_ascii=False).encode("utf-8")


def verify_orca_auth(authorization: str | None = Header(None)):
    """強制要求設定並驗證 ORCA_API_KEY Bearer Token，防止未授權公網呼叫。"""
    if not ORCA_API_KEY:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="服務尚未設定 ORCA_API_KEY，拒絕未保護存取",
        )
    if not authorization:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="缺少授權憑證 (Authorization: Bearer <key>)",
        )
    parts = authorization.strip().split()
    if len(parts) != 2 or parts[0].lower() != "bearer":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="授權格式錯誤，必須為 Bearer <token>",
        )
    if not secrets.compare_digest(
        parts[1].encode("utf-8"), ORCA_API_KEY.encode("utf-8")
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="無效的 API 密鑰",
        )


def cleanup_old_jobs(max_age_sec: int = 1800):
    """清理超過 30 分鐘的臨時切片工作目錄，防止 /tmp 磁碟耗盡。"""
    now = time.time()
    try:
        for item in JOBS_DIR.iterdir():
            if item.is_dir():
                try:
                    if now - item.stat().st_mtime > max_age_sec:
                        shutil.rmtree(item, ignore_errors=True)
                except Exception:
                    pass
    except Exception as e:
        logger.warning(f"清理過期工作目錄時發生錯誤: {e}")


MAX_UNCOMPRESSED_3MF_SIZE = 100 * 1024 * 1024  # 100MB


def extract_stl_from_3mf(data: bytes) -> bytes:
    """
    從 3MF 檔案中純粹萃取 3D 幾何頂點與面片轉換為 Binary STL，
    嚴格丟棄 3MF 壓縮包內夾帶的任何印表機參數、G-code 巨集與自訂設定，
    杜絕惡意 3MF 注入漏洞與解壓炸彈。
    """
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            total_uncompressed = sum(info.file_size for info in z.infolist())
            if total_uncompressed > MAX_UNCOMPRESSED_3MF_SIZE:
                raise ValueError(f"3MF 解壓縮總容量超過安全上限 ({total_uncompressed // 1024 // 1024}MB > 100MB)")

            model_names = [n for n in z.namelist() if n.endswith(".model")]
            if not model_names:
                raise ValueError("3MF 檔案中未包含 3D 模型定義 (.model)")

            all_triangles = []
            for model_file in model_names:
                info = z.getinfo(model_file)
                if info.file_size > MAX_UNCOMPRESSED_3MF_SIZE:
                    raise ValueError(f"單一 3MF 成員檔案大小超過上限: {model_file}")
                try:
                    root = ET.fromstring(z.read(model_file))
                except Exception:
                    continue

                for obj in root.iter():
                    if obj.tag.endswith("object"):
                        for mesh in obj:
                            if mesh.tag.endswith("mesh"):
                                vertices = []
                                for child in mesh:
                                    if child.tag.endswith("vertices"):
                                        for v in child:
                                            try:
                                                vertices.append((
                                                    float(v.attrib.get("x", 0.0)),
                                                    float(v.attrib.get("y", 0.0)),
                                                    float(v.attrib.get("z", 0.0)),
                                                ))
                                            except (ValueError, TypeError):
                                                continue
                                    elif child.tag.endswith("triangles"):
                                        for t in child:
                                            try:
                                                v1 = int(t.attrib.get("v1", -1))
                                                v2 = int(t.attrib.get("v2", -1))
                                                v3 = int(t.attrib.get("v3", -1))
                                            except (ValueError, TypeError):
                                                continue
                                            num_v = len(vertices)
                                            if 0 <= v1 < num_v and 0 <= v2 < num_v and 0 <= v3 < num_v:
                                                all_triangles.append((vertices[v1], vertices[v2], vertices[v3]))

            if not all_triangles:
                raise ValueError("3MF 檔案中未找到有效的 3D 幾何面片")

            header = b"CloudPrint 3MF->STL converter".ljust(80, b"\0")
            out = bytearray(header)
            out += struct.pack("<I", len(all_triangles))
            tri_struct = struct.Struct("<12fH")
            for p1, p2, p3 in all_triangles:
                out += tri_struct.pack(
                    0.0, 0.0, 0.0,
                    p1[0], p1[1], p1[2],
                    p2[0], p2[1], p2[2],
                    p3[0], p3[1], p3[2],
                    0,
                )
            return bytes(out)
    except Exception as e:
        raise ValueError(f"解析 3MF 幾何失敗: {e}")


def parse_time_to_seconds(time_str: str) -> int:
    """解析如 '1h 30m 15s' 為總秒數。"""
    total = 0
    patterns = {"d": r"(\d+)\s*d", "h": r"(\d+)\s*h", "m": r"(\d+)\s*m", "s": r"(\d+)\s*s"}
    for unit, pat in patterns.items():
        m = re.search(pat, time_str)
        if m:
            val = int(m.group(1))
            total += val * {"d": 86400, "h": 3600, "m": 60, "s": 1}[unit]
    return total


def format_time_human(seconds: int) -> str:
    """將秒數轉為人類可讀中文。"""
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


def _validate_safe_3mf_zip(data: bytes, filename: str = "model.3mf") -> None:
    """
    對受信任內部呼叫之多色 .3mf 進行 ZIP 結構與安全檢查：
    - 驗證魔術位元組與 ZIP 結構完整
    - 阻擋 symlink、路徑穿越 (Zip Slip) 與解壓炸彈 (<= 100MB)
    - 驗證至少含一個 .model 3D 幾何檔，且若含 project_settings.config 不可夾帶 post_process 外部腳本
    """
    if not data or not data.startswith((b"PK\x03\x04", b"PK\x05\x06")):
        raise ValueError(f"'{filename}' 不是有效的 ZIP/3MF 封裝檔")
    try:
        z = zipfile.ZipFile(io.BytesIO(data), "r")
    except zipfile.BadZipFile as e:
        raise ValueError(f"3MF 檔案 '{filename}' 壓縮結構損毀: {e}") from e

    with z:
        infos = z.infolist()
        if len(infos) > MAX_PROFILE_ZIP_ENTRIES:
            raise ValueError(f"3MF 檔案 '{filename}' 壓縮條目數量過多 ({len(infos)})")

        total_uncompressed = 0
        has_model = False
        for info in infos:
            if stat.S_ISLNK(info.external_attr >> 16):
                raise ValueError(f"3MF 檔案 '{filename}' 包含不安全的符號連結條目")
            posix_p = PurePosixPath(info.filename)
            if info.filename.startswith("/") or ".." in posix_p.parts or "\\" in info.filename:
                raise ValueError(f"3MF 檔案 '{filename}' 包含非法路徑條目: {info.filename}")
            if info.file_size > MAX_UNCOMPRESSED_3MF_SIZE:
                raise ValueError(f"單一 3MF 成員檔案大小超過上限: {info.filename}")
            total_uncompressed += info.file_size
            if total_uncompressed > MAX_UNCOMPRESSED_3MF_SIZE:
                raise ValueError(
                    f"3MF 解壓縮總容量超過安全上限 ({total_uncompressed // 1024 // 1024}MB > 100MB)"
                )
            if info.filename.lower().endswith(".model"):
                has_model = True
            elif info.filename == "Metadata/project_settings.config":
                if info.file_size > MAX_PROJECT_CONFIG_BYTES:
                    raise ValueError(f"3MF 檔案 '{filename}' 的 project_settings.config 超過 2MB 限制")
                with z.open(info, "r") as cfg_fp:
                    raw_cfg = cfg_fp.read(MAX_PROJECT_CONFIG_BYTES + 1)
                if len(raw_cfg) > MAX_PROJECT_CONFIG_BYTES:
                    raise ValueError(f"3MF 檔案 '{filename}' 的 project_settings.config 實際大小超過 2MB 限制")
                try:
                    proj = json.loads(raw_cfg.decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError):
                    proj = None
                if isinstance(proj, dict):
                    raw_pp = proj.get("post_process")
                    has_pp = (
                        any(str(item or "").strip() for item in raw_pp)
                        if isinstance(raw_pp, list)
                        else bool(str(raw_pp or "").strip())
                    )
                    if has_pp:
                        raise ValueError(f"3MF 檔案 '{filename}' 包含 post_process 外部腳本指令，已因安全政策拒絕載入")

        if not has_model:
            raise ValueError("3MF 檔案中未包含 3D 模型定義 (.model)")


def _parse_gcode_weights_from_tail(tail: str) -> tuple[float, list[float]]:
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
        total_g = round(float(total_match.group(1)), 1)
        return total_g, per_slot

    if per_slot:
        return round(sum(per_slot), 1), per_slot

    raise ValueError("G-code 尾部未找到 filament used [g]")


def parse_gcode_metadata_full(gcode_path: Path) -> tuple[float, int, list[float]]:
    """從 G-code 尾部解析總耗材重量 (g)、列印時間 (秒) 與各槽耗材克重清單。"""
    with open(gcode_path, "rb") as f:
        f.seek(0, 2)
        size = f.tell()
        read_size = min(size, 65536)
        f.seek(size - read_size)
        tail = f.read().decode("utf-8", errors="ignore")

    weight_g, per_slot = _parse_gcode_weights_from_tail(tail)
    time_match = re.search(r";\s*estimated printing time \(normal mode\)\s*=\s*([^\n\r]+)", tail)
    if not time_match:
        raise ValueError("G-code 尾部未找到 estimated printing time")

    time_sec = parse_time_to_seconds(time_match.group(1).strip())
    return weight_g, time_sec, per_slot


def parse_gcode_metadata(gcode_path: Path) -> tuple[float, int]:
    """向下相容介面：從 G-code 尾部解析耗材總重量 (g) 與列印時間 (秒)。"""
    weight_g, time_sec, _ = parse_gcode_metadata_full(gcode_path)
    return weight_g, time_sec


import hashlib
import json
from pathlib import PurePosixPath
import stat

_PROFILE_ID_RE = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")
MAX_PROFILE_UPLOAD_BYTES = 25 * 1024 * 1024
MAX_PROFILE_UNCOMPRESSED_BYTES = 64 * 1024 * 1024
MAX_PROJECT_CONFIG_BYTES = 2 * 1024 * 1024
MAX_PROFILE_ZIP_ENTRIES = 500
_profile_cache: dict[str, tuple[tuple[str, int, int], dict]] = {}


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
    except (ValueError, TypeError):
        raise ValueError(f"3MF 設定檔 '{filename}' 的 '{field_name}' 數值格式錯誤: {raw!r}")
    if not math.isfinite(num) or num < min_val or num > max_val:
        raise ValueError(
            f"3MF 設定檔 '{filename}' 的 '{field_name}' 超出安全範圍 ({min_val} ~ {max_val}): {num}"
        )
    return num


def _validate_profile_id(profile_id: str) -> str:
    clean = (profile_id or "").strip()
    if clean.lower().endswith(".3mf"):
        clean = clean[:-4]
    if clean.lower() == "active" or not _PROFILE_ID_RE.fullmatch(clean):
        raise ValueError(f"無效的 3MF 設定檔代號: '{profile_id}'")
    return clean


def _find_profile_file(profile_id: str) -> tuple[Path, str, bool] | None:
    for directory in (CUSTOM_PROFILES_DIR, SYNCED_PROFILES_DIR):
        target = directory / f"{profile_id}.3mf"
        if target.is_file():
            return target, "uploaded", True
    return None


def get_active_profile_id() -> str | None:
    """讀取當前明確指定的 active_profile_id（依序讀 custom active.json、synced active.json、ORCA_ACTIVE_PROFILE）。
    絕不自動猜測或隨便抓取目錄下的檔案。
    """
    for cfg_path in (CUSTOM_ACTIVE_CONFIG_FILE, SYNCED_ACTIVE_CONFIG_FILE):
        if cfg_path.is_file():
            try:
                data = json.loads(cfg_path.read_text(encoding="utf-8"))
                aid = str(data.get("active_profile_id") or "").strip()
                if aid:
                    clean = _validate_profile_id(aid)
                    if _find_profile_file(clean):
                        return clean
            except Exception as e:
                logger.warning(f"讀取 {cfg_path} 失敗: {e}")

    if DEFAULT_ACTIVE_PROFILE:
        clean = _validate_profile_id(DEFAULT_ACTIVE_PROFILE)
        if _find_profile_file(clean):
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

    raw_post_process = proj.get("post_process")
    if isinstance(raw_post_process, list):
        has_pp = any(str(item or "").strip() for item in raw_post_process)
    elif isinstance(raw_post_process, str):
        has_pp = bool(raw_post_process.strip())
    else:
        has_pp = bool(raw_post_process)
    if has_pp:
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
        "source": source,
        "deletable": deletable,
        "cli_settings_json": cli_settings_json,
    }


def _parse_3mf_profile_bytes(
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
        infos = z.infolist()
        if len(infos) > MAX_PROFILE_ZIP_ENTRIES:
            raise ValueError(f"3MF 檔案 '{filename}' 壓縮條目數量過多 ({len(infos)})")

        total_uncompressed = 0
        project_info: zipfile.ZipInfo | None = None
        for info in infos:
            if stat.S_ISLNK(info.external_attr >> 16):
                raise ValueError(f"3MF 檔案 '{filename}' 包含不安全的符號連結條目")
            posix_p = PurePosixPath(info.filename)
            if info.filename.startswith("/") or ".." in posix_p.parts or "\\" in info.filename:
                raise ValueError(f"3MF 檔案 '{filename}' 包含非法路徑條目: {info.filename}")
            if info.file_size > MAX_PROFILE_UNCOMPRESSED_BYTES:
                raise ValueError(f"3MF 檔案 '{filename}' 單一條目解壓大小超過安全限制")
            total_uncompressed += info.file_size
            if total_uncompressed > MAX_PROFILE_UNCOMPRESSED_BYTES:
                raise ValueError(f"3MF 檔案 '{filename}' 總解壓大小超過 64MB 安全限制")
            if info.filename == "Metadata/project_settings.config":
                project_info = info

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
        target_id = _validate_profile_id(target_id)
    else:
        active_id = get_active_profile_id()
        if not active_id:
            raise ValueError("未指定 3MF 切片設定檔，且未設定預設啟用的 active profile")
        target_id = active_id

    found = _find_profile_file(target_id)
    if not found:
        raise FileNotFoundError(f"找不到指定的 3MF 切片設定檔: {target_id}.3mf")
    target, source, deletable = found

    st = target.stat()
    mtime_key = (str(target), st.st_mtime_ns, st.st_size)
    cached = _profile_cache.get(target_id)
    if cached and cached[0] == mtime_key:
        return cached[1]

    info = _parse_3mf_profile_bytes(
        target.read_bytes(),
        target_id,
        target.name,
        source=source,
        deletable=deletable,
    )
    info["path"] = target.resolve()
    _profile_cache[target_id] = (mtime_key, info)
    return info


class SliceResponse(BaseModel):
    job_id: str
    model_weight_g: float
    per_slot_weights_g: list[float] = []
    estimated_print_time_sec: int
    estimated_print_time_human: str
    gcode_filename: str
    profile_id: str = ""
    config_hash: str = "default"
    nozzle_target: float = 205.0
    bed_target: float = 60.0


@app.get("/")
def root():
    return {
        "status": "ok",
        "service": "OrcaSlicer Cloud Microservice",
        "health": "/health",
    }


@app.get("/health")
def health():
    orca_bin_exists = Path(ORCA_BIN).exists()
    try:
        prof = load_3mf_profile()
        return {
            "status": "ok",
            "configured": True,
            "active_profile_id": prof["profile_id"],
            "config_hash": prof["config_hash"],
            "profile_3mf": prof["filename"],
            "filament": prof["filament"],
            "machine": prof["machine"],
            "process": prof["process"],
            "orca_bin_exists": orca_bin_exists,
            "profiles": {
                "profile_3mf": True,
                "machine": True,
                "process": True,
                "filament": True,
            },
        }
    except (ValueError, FileNotFoundError):
        # 尚未透過 /admin 上傳並啟用 3MF 設定檔屬全新安裝之正常狀態，服務本身仍可接受 /profiles 上傳同步
        return {
            "status": "ok",
            "configured": False,
            "active_profile_id": None,
            "config_hash": None,
            "profile_3mf": None,
            "filament": None,
            "machine": None,
            "process": None,
            "orca_bin_exists": orca_bin_exists,
            "profiles": {
                "profile_3mf": False,
                "machine": False,
                "process": False,
                "filament": False,
            },
        }
    except Exception as e:
        logger.warning(f"健康檢查讀取 3MF 設定檔失敗: {e}")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="切片設定檔格式異常",
        )


@app.get("/config-hash", dependencies=[Depends(verify_orca_auth)])
def get_config_hash(profile_id: str | None = None):
    try:
        prof = load_3mf_profile(profile_id)
    except Exception as e:
        logger.warning(f"讀取 3MF 設定檔雜湊失敗: {e}")
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="找不到或無法解析指定的切片設定檔")
    return {
        "profile_id": prof["profile_id"],
        "config_hash": prof["config_hash"],
        "profile_3mf": prof["filename"],
        "filament": prof["filament"],
        "machine": prof["machine"],
        "process": prof["process"],
    }


@app.get("/profiles", dependencies=[Depends(verify_orca_auth)])
def list_profiles():
    active_id = get_active_profile_id()
    seen_ids: dict[str, Path] = {}
    for directory in (SYNCED_PROFILES_DIR, CUSTOM_PROFILES_DIR):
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


def _write_profile_bytes(directory: Path, clean_id: str, raw_bytes: bytes) -> Path:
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


@app.post("/profiles", dependencies=[Depends(verify_orca_auth)])
async def upload_profile(
    file: UploadFile = File(..., description="欲同步儲存的 .3mf 設定檔"),
    profile_id: str | None = Form(None, description="指定設定檔代號"),
):
    raw_name = file.filename or "profile.3mf"
    candidate_id = (profile_id or "").strip() or Path(raw_name).stem
    try:
        clean_id = _validate_profile_id(candidate_id)
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(e))

    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = await file.read(1024 * 1024)
        if not chunk:
            break
        total += len(chunk)
        if total > MAX_PROFILE_UPLOAD_BYTES:
            chunks.clear()
            raise HTTPException(
                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                detail="3MF 設定檔超過 25MB 大小上限",
            )
        chunks.append(chunk)
    raw_bytes = b"".join(chunks)
    chunks.clear()

    try:
        parsed = _parse_3mf_profile_bytes(
            raw_bytes,
            clean_id,
            f"{clean_id}.3mf",
            source="uploaded",
            deletable=True,
        )
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(e))

    target = CUSTOM_PROFILES_DIR / f"{clean_id}.3mf"
    synced_target = SYNCED_PROFILES_DIR / f"{clean_id}.3mf"
    incoming_sha = hashlib.sha256(raw_bytes).hexdigest()
    if target.is_file():
        existing_sha = hashlib.sha256(target.read_bytes()).hexdigest()
        if existing_sha == incoming_sha:
            try:
                if synced_target.is_file():
                    synced_target.unlink()
            except OSError:
                pass
            _profile_cache.pop(clean_id, None)
            return {
                "success": True,
                "synced": "shared_volume",
                "profile_id": clean_id,
                "config_hash": parsed["config_hash"],
            }

    synced_mode = "uploaded"
    try:
        _write_profile_bytes(CUSTOM_PROFILES_DIR, clean_id, raw_bytes)
    except OSError as custom_err:
        try:
            _write_profile_bytes(SYNCED_PROFILES_DIR, clean_id, raw_bytes)
            synced_mode = "synced_dir"
        except OSError as synced_err:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"儲存 3MF 設定檔失敗: {custom_err} / {synced_err}",
            )
    _profile_cache.pop(clean_id, None)
    return {
        "success": True,
        "synced": synced_mode,
        "profile_id": clean_id,
        "config_hash": parsed["config_hash"],
    }


@app.delete("/profiles/{profile_id}", dependencies=[Depends(verify_orca_auth)])
def delete_profile(profile_id: str):
    try:
        clean_id = _validate_profile_id(profile_id)
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(e))

    deleted = False
    last_err: OSError | None = None
    for directory in (SYNCED_PROFILES_DIR, CUSTOM_PROFILES_DIR):
        target = directory / f"{clean_id}.3mf"
        if target.is_file():
            try:
                target.unlink()
                deleted = True
            except OSError as e:
                last_err = e
    if not deleted and last_err is not None:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"無法刪除 3MF 設定檔（可能為唯讀共用磁碟）: {last_err}",
        )
    _profile_cache.pop(clean_id, None)
    return {"success": True, "profile_id": clean_id, "deleted": deleted}


@app.post("/slice", response_model=SliceResponse, dependencies=[Depends(verify_orca_auth)])
async def slice_model(
    file: list[UploadFile] | None = File(None, description="STL 或 3MF 模型檔案（相容單檔或多檔 ≤ 50MB）"),
    files: list[UploadFile] | None = File(None, description="多模型同盤列印 STL 或 3MF 檔案清單（≤ 50MB）"),
    scale: float = Form(100.0, description="縮放百分比 (1.0 - 1000.0)"),
    orientation: str = Form("original", description="擺放策略: original | ground_largest | algorithm_best"),
    strength: str = Form("standard", description="強度預設檔: standard | durable | strong"),
    ground_largest_face: bool = Form(False, description="相容舊版: 是否以最大平整面貼床"),
    ensure_on_bed: bool = Form(True, description="確保模型底部貼齊熱床 Z=0"),
    enable_support: bool = Form(True, description="啟用自動支撐"),
    profile_id: str | None = Form(None, description="指定使用的 3MF 設定檔 ID（未傳則讀取 active profile；未設定則報錯）"),
    preserve_3mf: bool = Form(
        False,
        description="受信任內部呼叫專用：為 True 且上傳 .3mf 時跳過 STL 展平以保留多色分件與 Extruder 槽位對應",
    ),
):
    cleanup_old_jobs(1800)

    upload_list = [u for u in ((file or []) + (files or [])) if u is not None]
    if not upload_list:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="請至少上傳一個 STL 或 3MF 模型檔案",
        )
    if len(upload_list) > 20:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="單次同盤列印最多支援 20 件模型",
        )

    # 0. 嚴格解析後台管理的 3MF 切片設定（絕不盲猜，且不接受呼叫端直接傳入任意設定 JSON）
    try:
        prof = load_3mf_profile(profile_id)
    except Exception as e:
        logger.warning(f"3MF 切片設定檔錯誤: {e}")
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="找不到或無法解析指定的 3MF 切片設定檔",
        )

    # 1. 驗證縮放範圍 (1% - 1000%，並阻擋 NaN / Inf)
    if not math.isfinite(scale) or scale < 1.0 or scale > 1000.0:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="縮放比例 scale 必須為介於 1.0% 至 1000.0% 之間的有效數值",
        )

    job_id = uuid.uuid4().hex[:12]
    work_dir = JOBS_DIR / job_id
    work_dir.mkdir(parents=True, exist_ok=True)

    output_dir = work_dir / "output"
    output_dir.mkdir(parents=True, exist_ok=True)

    max_bytes = 50 * 1024 * 1024
    total_bytes = 0
    input_paths: list[Path] = []

    try:
        # 2. 分塊讀取所有上傳檔案並強制檢查總計 50MB 上限
        for idx, up_file in enumerate(upload_list):
            filename = up_file.filename or f"model_{idx}.stl"
            ext = Path(filename).suffix.lower()
            if ext not in [".stl", ".3mf"]:
                ext = ".stl"

            content_chunks: list[bytes] = []
            file_bytes = 0
            while True:
                chunk = await up_file.read(1024 * 1024)
                if not chunk:
                    break
                file_bytes += len(chunk)
                total_bytes += len(chunk)
                if total_bytes > max_bytes:
                    content_chunks.clear()
                    raise HTTPException(
                        status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                        detail="模型檔案總大小超過上限 50MB",
                    )
                content_chunks.append(chunk)

            if file_bytes == 0:
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"上傳檔案 '{filename}' 為空")

            raw_bytes = b"".join(content_chunks)
            content_chunks.clear()

            # 3. 預設對 .3mf 純粹萃取幾何網格為 Binary STL，嚴格丟棄所有內嵌設定；
            #    僅當受信任內部呼叫明確指定 preserve_3mf=True 時，通過安全驗證後保留原多色 .3mf 分件
            if ext == ".3mf":
                if preserve_3mf:
                    try:
                        _validate_safe_3mf_zip(raw_bytes, filename)
                    except Exception as e:
                        logger.warning(f"[{job_id}] 多色 3MF 安全檢驗失敗 ({filename}): {e}")
                        raise HTTPException(
                            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                            detail=f"3MF 檔案 '{filename}' 安全驗證未通過: {e}",
                        )
                else:
                    try:
                        raw_bytes = extract_stl_from_3mf(raw_bytes)
                        ext = ".stl"
                    except Exception as e:
                        logger.warning(f"[{job_id}] 3MF 解析失敗 ({filename}): {e}")
                        raise HTTPException(
                            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                            detail=f"3MF 檔案 '{filename}' 解析失敗或格式不合法，請確認檔案包含有效 3D 幾何網格。",
                        )

            part_path = work_dir / (f"model{ext}" if len(upload_list) == 1 else f"model_{idx}{ext}")
            part_path.write_bytes(raw_bytes)
            input_paths.append(part_path)
            del raw_bytes

        # 組裝 OrcaSlicer 指令（直接由 3MF 內嵌設定生成獨立設定檔，免依賴外部 datadir）
        effective_strength = normalize_strength(strength)
        isolated_datadir = work_dir / "datadir"
        isolated_datadir.mkdir(parents=True, exist_ok=True)
        extracted_cfg_path = work_dir / "profile_settings.json"
        extracted_cfg_path.write_bytes(
            apply_strength_overrides(prof["cli_settings_json"], effective_strength)
        )

        has_preserved_3mf = preserve_3mf and any(p.suffix.lower() == ".3mf" for p in input_paths)

        cmd = ["xvfb-run", "-a", ORCA_BIN]
        cmd.extend(["--datadir", str(isolated_datadir.resolve())])
        cmd.extend(["--slice", "0"])
        cmd.extend(["--curr-bed-type", prof["curr_bed_type"]])

        if has_preserved_3mf:
            cmd.append("--allow-newer-file")

        if enable_support:
            cmd.append("--enable-support")

        if scale != 100.0:
            cmd.extend(["--scale", str(scale / 100.0)])

        # 擺放策略：
        # - algorithm_best: --orient 1 (OrcaSlicer 演算法自動計算最小支撐/最佳角度)
        # - ground_largest: --ground-largest-face (最大平整面貼床)
        # - original: --orient 0 (保留模型原始設計方向，不破壞原構想)
        if orientation == "algorithm_best":
            cmd.extend(["--orient", "1"])
        elif orientation == "ground_largest":
            cmd.append("--ground-largest-face")
        elif orientation == "original":
            cmd.extend(["--orient", "0"])
        elif ground_largest_face:
            cmd.append("--ground-largest-face")
        else:
            cmd.extend(["--orient", "0"])

        if ensure_on_bed:
            cmd.append("--ensure-on-bed")

        # 多色保留 .3mf 時不可自動排盤 (--arrange 1)，避免破壞組合件 Assembly 相對座標與擦料塔位置
        if not has_preserved_3mf:
            cmd.extend(["--arrange", "1"])

        cmd.extend(["--load-settings", str(extracted_cfg_path.resolve())])
        cmd.extend(["--outputdir", str(output_dir.resolve())])
        for p in input_paths:
            cmd.append(str(p.resolve()))

        logger.info(
            f"[{job_id}] 執行切片 ({len(input_paths)} 件模型, strength={effective_strength}): {' '.join(cmd)}"
        )

        async with _slice_semaphore:
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=str(work_dir.resolve()),
            )

            try:
                stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=180.0)
            except asyncio.TimeoutError:
                proc.kill()
                await proc.wait()
                raise HTTPException(status_code=status.HTTP_504_GATEWAY_TIMEOUT, detail="切片逾時（超過 180 秒）")

        stdout_str = stdout.decode("utf-8", errors="ignore").strip()
        stderr_str = stderr.decode("utf-8", errors="ignore").strip()

        if proc.returncode != 0:
            err_msg = stderr_str or stdout_str or f"Process exited with code {proc.returncode}"
            logger.error(f"[{job_id}] 切片失敗 (code {proc.returncode}):\nSTDOUT: {stdout_str}\nSTDERR: {stderr_str}")
            # 過濾系統本機路徑與除錯堆疊，回傳使用者友善的安全錯誤訊息
            safe_detail = "切片處理失敗，請確認 3D 模型網格是否合法且完整。"
            combined = (stderr_str + " " + stdout_str).lower()
            if "no object is fully inside the print volume" in combined:
                safe_detail = "模型或同盤排列超出熱床成型範圍，請縮小比例或減少同盤模型數量。"
            elif "empty" in combined:
                safe_detail = "模型網格為空或無效幾何體。"
            elif "support" in combined:
                safe_detail = "支撐結構生成失敗，請調整模型擺放角度或尺寸。"
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=safe_detail)

        # 尋找產生的 gcode
        gcode_files = sorted(output_dir.glob("*.gcode"))
        if not gcode_files:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="切片完成但未產生 G-code 檔案")
        if len(gcode_files) > 1:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="多個模型自動排盤後超出單一熱床範圍，無法於單盤內完成列印，請縮小比例或減少模型數量。",
            )

        target_gcode = gcode_files[0]
        weight_g, time_sec, per_slot_weights_g = parse_gcode_metadata_full(target_gcode)

        return SliceResponse(
            job_id=job_id,
            model_weight_g=weight_g,
            per_slot_weights_g=per_slot_weights_g,
            estimated_print_time_sec=time_sec,
            estimated_print_time_human=format_time_human(time_sec),
            gcode_filename=target_gcode.name,
            profile_id=prof["profile_id"],
            config_hash=prof["config_hash"],
            nozzle_target=prof["nozzle_target"],
            bed_target=prof["bed_target"],
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"[{job_id}] 未預期錯誤: {e}")
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="切片微服務發生內部錯誤，請稍後再試。")
    finally:
        # 清除臨時工作區輸入檔，保留輸出（或可依需求定期排程清理）
        for p in input_paths:
            if p.exists():
                p.unlink(missing_ok=True)


@app.get("/download/{job_id}")
def download_gcode(job_id: str, auth: None = Depends(verify_orca_auth)):
    if not _JOB_ID_RE.fullmatch(job_id):
        raise HTTPException(status_code=400, detail="無效的任務編號格式")
    gcode_dir = (JOBS_DIR / job_id / "output").resolve()
    if not str(gcode_dir).startswith(str(JOBS_DIR.resolve()) + os.sep) or not gcode_dir.exists():
        raise HTTPException(status_code=404, detail="找不到該切片任務的輸出檔案")
    gcode_files = list(gcode_dir.glob("*.gcode"))
    if not gcode_files:
        raise HTTPException(status_code=404, detail="該任務未找到 G-code")
    target = gcode_files[0]
    return FileResponse(target, filename=target.name, media_type="text/plain")
