"""
3MF Security Validation & Geometry Extraction (3MF -> Binary STL)
"""

from __future__ import annotations

import io
import json
from pathlib import PurePosixPath
import stat
import struct
import xml.etree.ElementTree as ET
import zipfile

from .config import (
    MAX_PROFILE_ZIP_ENTRIES,
    MAX_PROJECT_CONFIG_BYTES,
    MAX_UNCOMPRESSED_3MF_SIZE,
)


def has_post_process_script(proj: dict) -> bool:
    """檢查 project_settings.config 是否包含外部後處理腳本指令 (post_process)。"""
    raw = proj.get("post_process")
    if isinstance(raw, list):
        return any(str(item or "").strip() for item in raw)
    if isinstance(raw, str):
        return bool(raw.strip())
    return bool(raw)


def validate_zip_entries(
    z: zipfile.ZipFile,
    filename: str,
    *,
    max_uncompressed_bytes: int,
) -> list[zipfile.ZipInfo]:
    """統一檢查 ZIP/3MF 條目數量、symlink、Zip Slip 路徑穿越與解壓容量上限。"""
    infos = z.infolist()
    if len(infos) > MAX_PROFILE_ZIP_ENTRIES:
        raise ValueError(f"3MF 檔案 '{filename}' 壓縮條目數量過多 ({len(infos)})")

    total_uncompressed = 0
    for info in infos:
        if stat.S_ISLNK(info.external_attr >> 16):
            raise ValueError(f"3MF 檔案 '{filename}' 包含不安全的符號連結條目")
        posix_p = PurePosixPath(info.filename)
        if info.filename.startswith("/") or ".." in posix_p.parts or "\\" in info.filename:
            raise ValueError(f"3MF 檔案 '{filename}' 包含非法路徑條目: {info.filename}")
        if info.file_size > max_uncompressed_bytes:
            raise ValueError(f"3MF 檔案 '{filename}' 單一條目解壓大小超過安全限制: {info.filename}")
        total_uncompressed += info.file_size
        if total_uncompressed > max_uncompressed_bytes:
            limit_mb = max_uncompressed_bytes // 1024 // 1024
            raise ValueError(f"3MF 檔案 '{filename}' 總解壓大小超過 {limit_mb}MB 安全限制")
    return infos


def validate_safe_3mf_zip(data: bytes, filename: str = "model.3mf") -> None:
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
        infos = validate_zip_entries(z, filename, max_uncompressed_bytes=MAX_UNCOMPRESSED_3MF_SIZE)
        has_model = False
        for info in infos:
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
                if isinstance(proj, dict) and has_post_process_script(proj):
                    raise ValueError(f"3MF 檔案 '{filename}' 包含 post_process 外部腳本指令，已因安全政策拒絕載入")

        if not has_model:
            raise ValueError("3MF 檔案中未包含 3D 模型定義 (.model)")


def extract_stl_from_3mf(data: bytes) -> bytes:
    """
    從 3MF 檔案中純粹萃取 3D 幾何頂點與面片轉換為 Binary STL，
    嚴格丟棄 3MF 壓縮包內夾帶的任何印表機參數、G-code 巨集與自訂設定，
    杜絕惡意 3MF 注入漏洞與解壓炸彈。
    """
    if not data or not data.startswith((b"PK\x03\x04", b"PK\x05\x06")):
        raise ValueError("解析 3MF 幾何失敗: 不是有效的 ZIP/3MF 封裝檔")
    try:
        with zipfile.ZipFile(io.BytesIO(data), "r") as z:
            infos = validate_zip_entries(z, "model.3mf", max_uncompressed_bytes=MAX_UNCOMPRESSED_3MF_SIZE)
            model_infos = [info for info in infos if info.filename.lower().endswith(".model")]
            if not model_infos:
                raise ValueError("3MF 檔案中未包含 3D 模型定義 (.model)")

            all_triangles: list[tuple[tuple[float, float, float], tuple[float, float, float], tuple[float, float, float]]] = []
            remaining_budget = MAX_UNCOMPRESSED_3MF_SIZE

            for info in model_infos:
                with z.open(info, "r") as model_fp:
                    raw_xml = model_fp.read(remaining_budget + 1)
                if len(raw_xml) > remaining_budget:
                    raise ValueError("3MF 實際解壓縮總容量超過安全上限 (100MB)")
                remaining_budget -= len(raw_xml)

                try:
                    root = ET.fromstring(raw_xml)
                except Exception:
                    continue

                for obj in root.iter():
                    if not obj.tag.endswith("object"):
                        continue
                    for mesh in obj:
                        if not mesh.tag.endswith("mesh"):
                            continue
                        vertices: list[tuple[float, float, float]] = []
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
                                num_v = len(vertices)
                                for t in child:
                                    try:
                                        v1 = int(t.attrib.get("v1", -1))
                                        v2 = int(t.attrib.get("v2", -1))
                                        v3 = int(t.attrib.get("v3", -1))
                                    except (ValueError, TypeError):
                                        continue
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
    except ValueError:
        raise
    except Exception as e:
        raise ValueError(f"解析 3MF 幾何失敗: {e}") from e
