"""
CloudPrint SaaS — Free-Tier Pure-Geometric 3D Quote Estimator
-------------------------------------------------------------
專為免費版（`free`）設計的超輕量純數學報價引擎（純 Python stdlib，0 OrcaSlicer CPU 消耗）：
1. 安全解析 Binary STL、ASCII STL 與 3MF (.model) 三角面片（內建 Zip Slip / 解壓上限 / 面片上限保護）。
2. 以有號四面體公式精算封閉網格體積 (cm³)、表面積 (cm²)、尺寸包圍盒與懸空面比例。
3. 結合線材密度、強度預設檔（牆數與填充率）、層高與懸空支撐係數，於 < 50ms 內產出克重與預估工時。
"""

from __future__ import annotations

from dataclasses import dataclass
import io
import math
from pathlib import PurePosixPath
import stat
import struct
import xml.etree.ElementTree as ET
import zipfile

MAX_TRIANGLES = 2_000_000
MAX_UNCOMPRESSED_3MF_BYTES = 100 * 1024 * 1024
MAX_ZIP_ENTRIES = 500

FILAMENT_DENSITY_G_CM3: dict[str, float] = {
    "PLA": 1.24,
    "PETG": 1.27,
    "ABS": 1.04,
    "ASA": 1.07,
    "TPU": 1.21,
    "PA": 1.14,
    "NYLON": 1.14,
    "PC": 1.20,
}

STRENGTH_GEOMETRY_PARAMS: dict[str, tuple[int, float]] = {
    # (wall_loops, infill_ratio)
    "standard": (2, 0.15),
    "durable": (3, 0.25),
    "strong": (4, 0.40),
}


@dataclass(frozen=True)
class GeometricEstimateResult:
    weight_g: float
    print_time_sec: int
    print_time_human: str
    volume_cm3: float
    surface_area_cm2: float
    dimensions_mm: dict[str, float]
    triangle_count: int
    overhang_ratio: float


def format_duration_human(seconds: int) -> str:
    if seconds <= 0:
        return "少於 1 分鐘"
    days = seconds // 86400
    hours = (seconds % 86400) // 3600
    minutes = (seconds % 3600) // 60
    parts: list[str] = []
    if days > 0:
        parts.append(f"{days} 天")
    if hours > 0:
        parts.append(f"{hours} 小時")
    if minutes > 0:
        parts.append(f"{minutes} 分鐘")
    return " ".join(parts) if parts else "少於 1 分鐘"


def _iter_binary_stl_triangles(data: bytes):
    if len(data) < 84:
        raise ValueError("STL 檔案過小或格式毀損")
    tri_count = struct.unpack_from("<I", data, 80)[0]
    expected_len = 84 + tri_count * 50
    if tri_count == 0 or expected_len != len(data):
        raise ValueError("非標準 Binary STL 長度")
    if tri_count > MAX_TRIANGLES:
        raise ValueError(f"模型三角面數超過上限 ({tri_count} > {MAX_TRIANGLES})")

    unpack_tri = struct.Struct("<12fH").unpack_from
    offset = 84
    for _ in range(tri_count):
        vals = unpack_tri(data, offset)
        offset += 50
        yield (
            (vals[3], vals[4], vals[5]),
            (vals[6], vals[7], vals[8]),
            (vals[9], vals[10], vals[11]),
        )


def _iter_ascii_stl_triangles(data: bytes):
    text = data.decode("utf-8", errors="ignore")
    verts: list[tuple[float, float, float]] = []
    tri_count = 0
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line.lower().startswith("vertex "):
            continue
        parts = line.split()
        if len(parts) < 4:
            continue
        try:
            verts.append((float(parts[1]), float(parts[2]), float(parts[3])))
        except ValueError:
            continue
        if len(verts) == 3:
            tri_count += 1
            if tri_count > MAX_TRIANGLES:
                raise ValueError(f"模型三角面數超過上限 ({MAX_TRIANGLES})")
            yield (verts[0], verts[1], verts[2])
            verts.clear()
    if tri_count == 0:
        raise ValueError("ASCII STL 未包含有效三角面片")


def _iter_stl_triangles(data: bytes):
    if len(data) >= 84:
        tri_count = struct.unpack_from("<I", data, 80)[0]
        if tri_count > 0 and 84 + tri_count * 50 == len(data):
            yield from _iter_binary_stl_triangles(data)
            return
    yield from _iter_ascii_stl_triangles(data)


def _iter_3mf_triangles(data: bytes):
    if not data.startswith((b"PK\x03\x04", b"PK\x05\x06")):
        raise ValueError("無效的 3MF ZIP 封裝檔")
    try:
        z = zipfile.ZipFile(io.BytesIO(data), "r")
    except zipfile.BadZipFile as e:
        raise ValueError(f"3MF 壓縮結構毀損: {e}") from e

    with z:
        infos = z.infolist()
        if len(infos) > MAX_ZIP_ENTRIES:
            raise ValueError("3MF 條目數量過多")
        total_header_size = 0
        model_infos: list[zipfile.ZipInfo] = []
        for info in infos:
            if stat.S_ISLNK(info.external_attr >> 16):
                raise ValueError("3MF 包含不安全的符號連結")
            p = PurePosixPath(info.filename)
            if info.filename.startswith("/") or ".." in p.parts or "\\" in info.filename:
                raise ValueError("3MF 包含非法路徑條目")
            total_header_size += info.file_size
            if info.file_size > MAX_UNCOMPRESSED_3MF_BYTES or total_header_size > MAX_UNCOMPRESSED_3MF_BYTES:
                raise ValueError("3MF 解壓縮總容量超過 100MB 安全上限")
            if info.filename.lower().endswith(".model"):
                model_infos.append(info)

        if not model_infos:
            raise ValueError("3MF 未包含 .model 幾何檔")

        remaining = MAX_UNCOMPRESSED_3MF_BYTES
        tri_count = 0
        for info in model_infos:
            with z.open(info, "r") as fp:
                raw_xml = fp.read(remaining + 1)
            if len(raw_xml) > remaining:
                raise ValueError("3MF 實際解壓縮總容量超過 100MB 上限")
            remaining -= len(raw_xml)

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
                                    tri_count += 1
                                    if tri_count > MAX_TRIANGLES:
                                        raise ValueError(f"模型三角面數超過上限 ({MAX_TRIANGLES})")
                                    yield (vertices[v1], vertices[v2], vertices[v3])

        if tri_count == 0:
            raise ValueError("3MF 未找到有效三角面片")


def estimate_mesh_geometry(
    files: list[tuple[str, bytes]],
    *,
    scale: float = 100.0,
    strength: str = "standard",
    filament_type: str = "PLA",
    layer_height: float = 0.2,
    nozzle_diameter: float = 0.4,
    enable_support: bool = True,
) -> GeometricEstimateResult:
    """
    針對一個或多個 STL / 3MF 模型執行純幾何演算法報價估算（免費版預設引擎）。
    """
    if not files:
        raise ValueError("至少需要提供一個 3D 模型檔案")

    scale_factor = max(0.01, min(10.0, float(scale) / 100.0))
    total_signed_vol_mm3 = 0.0
    total_area_mm2 = 0.0
    overhang_area_mm2 = 0.0
    total_triangles = 0

    min_x = min_y = min_z = math.inf
    max_x = max_y = max_z = -math.inf

    for filename, raw_bytes in files:
        ext = PurePosixPath(filename or "model.stl").suffix.lower()
        iterator = _iter_3mf_triangles(raw_bytes) if ext == ".3mf" else _iter_stl_triangles(raw_bytes)

        part_signed_vol = 0.0
        part_min_z = math.inf
        part_tris: list[tuple[tuple[float, float, float], tuple[float, float, float], tuple[float, float, float]]] = []

        for p0, p1, p2 in iterator:
            total_triangles += 1
            x0, y0, z0 = p0[0] * scale_factor, p0[1] * scale_factor, p0[2] * scale_factor
            x1, y1, z1 = p1[0] * scale_factor, p1[1] * scale_factor, p1[2] * scale_factor
            x2, y2, z2 = p2[0] * scale_factor, p2[1] * scale_factor, p2[2] * scale_factor

            # Bounding box
            if x0 < min_x: min_x = x0
            if x1 < min_x: min_x = x1
            if x2 < min_x: min_x = x2
            if x0 > max_x: max_x = x0
            if x1 > max_x: max_x = x1
            if x2 > max_x: max_x = x2

            if y0 < min_y: min_y = y0
            if y1 < min_y: min_y = y1
            if y2 < min_y: min_y = y2
            if y0 > max_y: max_y = y0
            if y1 > max_y: max_y = y1
            if y2 > max_y: max_y = y2

            tri_min_z = min(z0, z1, z2)
            tri_max_z = max(z0, z1, z2)
            if tri_min_z < min_z: min_z = tri_min_z
            if tri_max_z > max_z: max_z = tri_max_z
            if tri_min_z < part_min_z: part_min_z = tri_min_z

            # Signed volume of tetrahedron (0, p0, p1, p2) = p0 · (p1 × p2) / 6
            cx = y1 * z2 - z1 * y2
            cy = z1 * x2 - x1 * z2
            cz = x1 * y2 - y1 * x2
            part_signed_vol += (x0 * cx + y0 * cy + z0 * cz) / 6.0

            # Surface area & normal z-component
            ex1, ey1, ez1 = x1 - x0, y1 - y0, z1 - z0
            ex2, ey2, ez2 = x2 - x0, y2 - y0, z2 - z0
            nx = ey1 * ez2 - ez1 * ey2
            ny = ez1 * ex2 - ex1 * ez2
            nz = ex1 * ey2 - ey1 * ex2
            norm_len = math.sqrt(nx * nx + ny * ny + nz * nz)
            if norm_len > 1e-12:
                area = 0.5 * norm_len
                total_area_mm2 += area
                if enable_support:
                    part_tris.append(((nz / norm_len, area, tri_min_z), (0.0, 0.0, 0.0), (0.0, 0.0, 0.0)))

        total_signed_vol_mm3 += abs(part_signed_vol)
        if enable_support and math.isfinite(part_min_z):
            for (nz_unit, area, tri_min_z), _, _ in part_tris:
                # 懸空角度 > 60 度且不貼底面的面片計入支撐估算
                if nz_unit < -0.5 and tri_min_z > part_min_z + 1.2:
                    overhang_area_mm2 += area

    if total_triangles == 0 or not math.isfinite(min_x):
        raise ValueError("模型未包含有效的幾何資料")

    size_x = max(0.0, max_x - min_x)
    size_y = max(0.0, max_y - min_y)
    size_z = max(0.0, max_z - min_z)

    # 若遇到非封閉殼體導致 signed volume 極小，以表面積 × 單層壁厚作為安全下限估算
    volume_mm3 = total_signed_vol_mm3
    if volume_mm3 < 1.0 and total_area_mm2 > 0.0:
        volume_mm3 = total_area_mm2 * max(0.4, nozzle_diameter)

    strength_key = (strength or "standard").strip().lower()
    walls, infill_ratio = STRENGTH_GEOMETRY_PARAMS.get(strength_key, STRENGTH_GEOMETRY_PARAMS["standard"])
    nozzle = max(0.2, min(1.2, float(nozzle_diameter or 0.4)))
    lh = max(0.06, min(0.6, float(layer_height or 0.2)))

    # 外殼體積（牆壁＋上下頂底層）+ 內部稀疏填充體積
    shell_thickness_mm = walls * nozzle
    shell_vol_mm3 = min(volume_mm3, total_area_mm2 * shell_thickness_mm * 0.85)
    interior_vol_mm3 = max(0.0, volume_mm3 - shell_vol_mm3)
    infill_vol_mm3 = interior_vol_mm3 * infill_ratio

    overhang_ratio = (overhang_area_mm2 / total_area_mm2) if total_area_mm2 > 0 else 0.0
    support_factor = min(0.22, overhang_ratio * 0.45) if enable_support else 0.0
    support_vol_mm3 = (shell_vol_mm3 + infill_vol_mm3) * support_factor

    plastic_vol_mm3 = shell_vol_mm3 + infill_vol_mm3 + support_vol_mm3
    plastic_vol_cm3 = plastic_vol_mm3 / 1000.0

    density = FILAMENT_DENSITY_G_CM3.get((filament_type or "PLA").strip().upper(), 1.24)
    weight_g = round(max(0.5, plastic_vol_cm3 * density), 2)

    # 預估列印時間：依層高調整有效體積流量 (mm³/s) + 換層空跑開銷 + 預熱時間
    effective_flow_mm3_s = max(2.8, min(11.0, 7.2 * (lh / 0.2) * (nozzle / 0.4)))
    extrusion_sec = plastic_vol_mm3 / effective_flow_mm3_s
    layer_count = size_z / lh if size_z > 0 else 10.0
    travel_and_layer_sec = layer_count * 1.35 + 180.0
    print_time_sec = max(180, int(round(extrusion_sec + travel_and_layer_sec)))

    return GeometricEstimateResult(
        weight_g=weight_g,
        print_time_sec=print_time_sec,
        print_time_human=format_duration_human(print_time_sec),
        volume_cm3=round(volume_mm3 / 1000.0, 2),
        surface_area_cm2=round(total_area_mm2 / 100.0, 2),
        dimensions_mm={
            "x": round(size_x, 1),
            "y": round(size_y, 1),
            "z": round(size_z, 1),
        },
        triangle_count=total_triangles,
        overhang_ratio=round(overhang_ratio, 4),
    )
