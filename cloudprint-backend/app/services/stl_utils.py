"""
STL 工具：解析外框尺寸、等比例縮放（僅用標準函式庫）。

支援 binary 與 ASCII STL；縮放結果一律輸出為 binary STL。
"""

import re
import struct

_TRI = struct.Struct("<12fH")
_FLOAT_RE = re.compile(rb"vertex\s+(\S+)\s+(\S+)\s+(\S+)")


class StlParseError(Exception):
    pass


def _is_binary(data: bytes) -> bool:
    if len(data) < 84:
        return False
    count = struct.unpack_from("<I", data, 80)[0]
    return 84 + 50 * count == len(data)


def _vertices(data: bytes):
    """回傳所有頂點 (x, y, z) 的 list。"""
    if _is_binary(data):
        count = struct.unpack_from("<I", data, 80)[0]
        verts = []
        for t in _TRI.iter_unpack(data[84:84 + 50 * count]):
            verts.append((t[3], t[4], t[5]))
            verts.append((t[6], t[7], t[8]))
            verts.append((t[9], t[10], t[11]))
        return verts
    if data.lstrip()[:5].lower() != b"solid":
        raise StlParseError("不是有效的 STL 檔案")
    try:
        verts = [(float(a), float(b), float(c)) for a, b, c in _FLOAT_RE.findall(data)]
    except ValueError:
        raise StlParseError("STL 內容格式錯誤")
    if not verts:
        raise StlParseError("STL 中沒有任何三角形")
    return verts


def stl_dimensions(data: bytes) -> tuple[float, float, float]:
    """回傳模型外框尺寸 (X, Y, Z)，單位與檔案相同（通常為 mm）。"""
    verts = _vertices(data)
    if not verts:
        raise StlParseError("STL 中沒有任何三角形")
    xs, ys, zs = zip(*verts)
    return (max(xs) - min(xs), max(ys) - min(ys), max(zs) - min(zs))


def scale_stl(data: bytes, factor: float) -> bytes:
    """等比例縮放並輸出 binary STL。"""
    verts = _vertices(data)
    n = len(verts) // 3
    out = bytearray(b"CloudPrint scaled".ljust(80, b"\0"))
    out += struct.pack("<I", n)
    for i in range(n):
        a, b, c = verts[3 * i], verts[3 * i + 1], verts[3 * i + 2]
        out += _TRI.pack(
            0.0, 0.0, 0.0,
            a[0] * factor, a[1] * factor, a[2] * factor,
            b[0] * factor, b[1] * factor, b[2] * factor,
            c[0] * factor, c[1] * factor, c[2] * factor,
            0,
        )
    return bytes(out)
