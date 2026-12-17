"""
bambu-bridge — 純標準庫 G-code → Bambu .gcode.3mf 打包工具

Bambu Lab 韌體（A1 / A1 Mini / P1 / X1）透過 LAN MQTT `project_file` 指令開印時，
需要 SD 卡上的 `.gcode.3mf`（ZIP 容器）內含 `Metadata/plate_1.gcode` 與對應 MD5 校驗檔。
若傳入檔案已為 `.3mf`（PK\\x03\\x04 ZIP 檔頭），則原封不動直接透傳。
"""

from __future__ import annotations

import hashlib
import io
from pathlib import Path
import re
import zipfile

ZIP_MAGIC = b"PK\x03\x04"

_PLATE_NAME_RE = re.compile(r"^[a-zA-Z0-9_-]{1,32}$")

CONTENT_TYPES_XML = (
    '<?xml version="1.0" encoding="UTF-8"?>\n'
    '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">\n'
    '  <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>\n'
    '  <Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/>\n'
    '  <Default Extension="gcode" ContentType="text/x.gcode"/>\n'
    '  <Default Extension="md5" ContentType="text/plain"/>\n'
    "</Types>\n"
)

ROOT_RELS_XML = (
    '<?xml version="1.0" encoding="UTF-8"?>\n'
    '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">\n'
    '  <Relationship Target="/3D/3dmodel.model" Id="rel-1" '
    'Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/>\n'
    "</Relationships>\n"
)


def compute_md5_hex(data: bytes) -> str:
    """回傳小寫十六進位 MD5 摘要。"""
    return hashlib.md5(data).hexdigest().lower()


def compute_file_md5_hex(path: Path, chunk_size: int = 256 * 1024) -> str:
    """串流計算磁碟檔案之小寫十六進位 MD5 摘要（低記憶體佔用）。"""
    hasher = hashlib.md5()
    with path.open("rb") as fp:
        while chunk := fp.read(chunk_size):
            hasher.update(chunk)
    return hasher.hexdigest().lower()


def pack_file_to_bambu_3mf(
    src_path: Path,
    dst_path: Path,
    plate_name: str = "plate_1",
) -> tuple[Path, str, int]:
    """
    以磁碟串流方式將 `.gcode` 打包為 `.gcode.3mf`（若輸入已是 `.3mf` 則原樣透傳）。

    回傳 `(output_path, md5_hex, size_bytes)`，避免在 RPi Zero 2 W 上將整份檔案讀入記憶體。
    """
    size_bytes = src_path.stat().st_size
    if size_bytes <= 0:
        raise ValueError("gcode_bytes 不可為空")

    with src_path.open("rb") as fp:
        head = fp.read(len(ZIP_MAGIC))
    if head == ZIP_MAGIC:
        return src_path, compute_file_md5_hex(src_path), size_bytes

    clean_plate = (plate_name or "plate_1").strip()
    if not _PLATE_NAME_RE.fullmatch(clean_plate):
        raise ValueError(f"無效的 plate_name: {plate_name!r}")

    gcode_md5 = compute_file_md5_hex(src_path)

    with zipfile.ZipFile(dst_path, mode="w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        zf.writestr("[Content_Types].xml", CONTENT_TYPES_XML.encode("utf-8"))
        zf.writestr("_rels/.rels", ROOT_RELS_XML.encode("utf-8"))
        zf.write(src_path, arcname=f"Metadata/{clean_plate}.gcode")
        zf.writestr(f"Metadata/{clean_plate}.gcode.md5", gcode_md5.encode("ascii"))

    return dst_path, compute_file_md5_hex(dst_path), dst_path.stat().st_size


def pack_gcode_to_bambu_3mf(gcode_bytes: bytes, plate_name: str = "plate_1") -> bytes:
    """
    將原始 `.gcode` 位元組打包為 Bambu Lab 可識別的 `.gcode.3mf` ZIP 容器。

    - 若 `gcode_bytes` 已以 `PK\\x03\\x04` 開頭（已是 `.3mf`），直接原樣回傳。
    - 否則產生包含以下項目的壓縮 `.3mf`：
      - `Metadata/{plate_name}.gcode`
      - `Metadata/{plate_name}.gcode.md5`（小寫十六進位 MD5）
      - `[Content_Types].xml`
      - `_rels/.rels`
    """
    if not gcode_bytes:
        raise ValueError("gcode_bytes 不可為空")

    if gcode_bytes.startswith(ZIP_MAGIC):
        return gcode_bytes

    clean_plate = (plate_name or "plate_1").strip()
    if not _PLATE_NAME_RE.fullmatch(clean_plate):
        raise ValueError(f"無效的 plate_name: {plate_name!r}")

    gcode_md5 = compute_md5_hex(gcode_bytes)

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, mode="w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        zf.writestr("[Content_Types].xml", CONTENT_TYPES_XML.encode("utf-8"))
        zf.writestr("_rels/.rels", ROOT_RELS_XML.encode("utf-8"))
        zf.writestr(f"Metadata/{clean_plate}.gcode", gcode_bytes)
        zf.writestr(f"Metadata/{clean_plate}.gcode.md5", gcode_md5.encode("ascii"))
    return buf.getvalue()
