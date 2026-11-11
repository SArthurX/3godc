"""
STL 工具：解析外框尺寸、等比例縮放（僅用標準函式庫）。

支援 binary 與 ASCII STL；縮放結果一律輸出為 binary STL。
"""

import math
import re
import struct

_TRI = struct.Struct("<12fH")
_FLOAT_RE = re.compile(rb"vertex\s+(\S+)\s+(\S+)\s+(\S+)")
MAX_TRIANGLES = 500_000


class StlParseError(Exception):
    pass


def _is_binary(data: bytes) -> bool:
    if len(data) < 84:
        return False
    count = struct.unpack_from("<I", data, 80)[0]
    return 84 + 50 * count == len(data)


def stl_dimensions(data: bytes) -> tuple[float, float, float]:
    """回傳模型外框尺寸 (X, Y, Z)，邊讀邊計算 min/max 以避免大型頂點列表耗盡記憶體。"""
    if _is_binary(data):
        count = struct.unpack_from("<I", data, 80)[0]
        if count == 0:
            raise StlParseError("STL 中沒有任何三角形")
        if count > MAX_TRIANGLES:
            raise StlParseError(f"模型面數過多（{count} > 上限 {MAX_TRIANGLES}），請簡化網格後再試")
        lo = [math.inf, math.inf, math.inf]
        hi = [-math.inf, -math.inf, -math.inf]
        mv = memoryview(data)[84 : 84 + 50 * count]
        for t in _TRI.iter_unpack(mv):
            for i in (3, 6, 9):
                for a in range(3):
                    v = t[i + a]
                    if v < lo[a]:
                        lo[a] = v
                    if v > hi[a]:
                        hi[a] = v
        return (hi[0] - lo[0], hi[1] - lo[1], hi[2] - lo[2])

    if data.lstrip()[:5].lower() != b"solid":
        raise StlParseError("不是有效的 STL 檔案")

    lo = [math.inf, math.inf, math.inf]
    hi = [-math.inf, -math.inf, -math.inf]
    v_count = 0
    try:
        for m in _FLOAT_RE.finditer(data):
            x, y, z = float(m.group(1)), float(m.group(2)), float(m.group(3))
            v_count += 1
            if v_count > MAX_TRIANGLES * 3:
                raise StlParseError(f"模型面數過多（超過上限 {MAX_TRIANGLES}），請簡化網格後再試")
            for a, v in enumerate((x, y, z)):
                if v < lo[a]:
                    lo[a] = v
                if v > hi[a]:
                    hi[a] = v
    except ValueError:
        raise StlParseError("STL 內容格式錯誤")

    if v_count < 3:
        raise StlParseError("STL 中沒有任何三角形")
    return (hi[0] - lo[0], hi[1] - lo[1], hi[2] - lo[2])


def scale_stl(data: bytes, factor: float) -> bytes:
    """等比例縮放並輸出 binary STL，邊讀邊寫入 bytearray 以節省記憶體。"""
    if _is_binary(data):
        count = struct.unpack_from("<I", data, 80)[0]
        if count == 0:
            raise StlParseError("STL 中沒有任何三角形")
        if count > MAX_TRIANGLES:
            raise StlParseError(f"模型面數過多（{count} > 上限 {MAX_TRIANGLES}），請簡化網格後再試")
        out = bytearray(b"CloudPrint scaled".ljust(80, b"\0"))
        out += struct.pack("<I", count)
        mv = memoryview(data)[84 : 84 + 50 * count]
        for t in _TRI.iter_unpack(mv):
            out += _TRI.pack(
                0.0, 0.0, 0.0,
                t[3] * factor, t[4] * factor, t[5] * factor,
                t[6] * factor, t[7] * factor, t[8] * factor,
                t[9] * factor, t[10] * factor, t[11] * factor,
                0,
            )
        return bytes(out)

    if data.lstrip()[:5].lower() != b"solid":
        raise StlParseError("不是有效的 STL 檔案")

    out = bytearray(b"CloudPrint scaled".ljust(80, b"\0"))
    out += b"\x00\x00\x00\x00"  # 預留 count 欄位
    tri_count = 0
    tri_verts: list[tuple[float, float, float]] = []
    try:
        for m in _FLOAT_RE.finditer(data):
            tri_verts.append((
                float(m.group(1)) * factor,
                float(m.group(2)) * factor,
                float(m.group(3)) * factor,
            ))
            if len(tri_verts) == 3:
                tri_count += 1
                if tri_count > MAX_TRIANGLES:
                    raise StlParseError(f"模型面數過多（超過上限 {MAX_TRIANGLES}），請簡化網格後再試")
                a, b, c = tri_verts
                out += _TRI.pack(
                    0.0, 0.0, 0.0,
                    a[0], a[1], a[2],
                    b[0], b[1], b[2],
                    c[0], c[1], c[2],
                    0,
                )
                tri_verts.clear()
    except ValueError:
        raise StlParseError("STL 內容格式錯誤")

    if tri_count == 0:
        raise StlParseError("STL 中沒有任何三角形")
    struct.pack_into("<I", out, 80, tri_count)
    return bytes(out)
