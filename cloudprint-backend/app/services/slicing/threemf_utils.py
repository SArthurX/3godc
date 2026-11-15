"""
3MF 幾何萃取工具：
純使用 Python 內建 zipfile 與 xml.etree.ElementTree，
忽略 3MF 中夾帶的任何印表機/切片硬體設定與配置，
只解析純粹的 3D 幾何頂點與面片，並輸出為標準 Binary STL。

支援單一 3dmodel.model 定義，以及現代切片軟體（Bambu/Orca/Flsun 等）
將各個零件網格拆分在 3D/Objects/*.model 的多檔案架構。
"""

import io
import struct
import xml.etree.ElementTree as ET
import zipfile


class ThreeMFParseError(Exception):
    pass


MAX_UNCOMPRESSED_3MF_SIZE = 20 * 1024 * 1024  # 20MB（保護樹莓派 512MB RAM）
MAX_TRIANGLES = 500_000


def extract_stl_from_3mf(data: bytes) -> bytes:
    """從 3MF 壓縮檔案中萃取所有三角網格並封裝為 Binary STL 格式。"""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            total_uncompressed = sum(info.file_size for info in z.infolist())
            if total_uncompressed > MAX_UNCOMPRESSED_3MF_SIZE:
                raise ThreeMFParseError(f"3MF 解壓總容量超過安全上限 ({total_uncompressed // 1024 // 1024}MB > 20MB)")

            model_names = [n for n in z.namelist() if n.endswith(".model")]
            if not model_names:
                raise ThreeMFParseError("3MF 檔案中未包含 3D 模型定義（.model）")

            all_triangles = []

            # 遍歷 3MF 中所有 .model 檔案（支援多物件拆分儲存架構）
            for model_file in model_names:
                info = z.getinfo(model_file)
                if info.file_size > MAX_UNCOMPRESSED_3MF_SIZE:
                    raise ThreeMFParseError(f"單一 3D 模型面片檔案超過大小上限: {model_file}")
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
                                                if len(all_triangles) >= MAX_TRIANGLES:
                                                    raise ThreeMFParseError(f"模型面數過多（超過上限 {MAX_TRIANGLES}），請簡化網格後再試")
                                                all_triangles.append((vertices[v1], vertices[v2], vertices[v3]))

            if not all_triangles:
                raise ThreeMFParseError("3MF 檔案中未找到有效的 3D 幾何面片")

            # 輸出標準 Binary STL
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

    except zipfile.BadZipFile:
        raise ThreeMFParseError("3MF 檔案損毀或不是有效的 zip 壓縮格式")
    except ThreeMFParseError:
        raise
    except Exception as e:
        raise ThreeMFParseError(f"處理 3MF 時發生未預期錯誤: {e}")
