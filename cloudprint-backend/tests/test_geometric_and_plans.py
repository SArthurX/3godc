"""
Pure-stdlib unit tests for SaaS 3-tier plans, multi-tenant pricing, and the
Free-tier pure-geometric 3D mesh quote estimator (Binary STL, ASCII STL, 3MF).
"""

from __future__ import annotations

import io
from pathlib import Path
import struct
import sys
import unittest
import zipfile

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.services.billing.plans import (
    calculate_tenant_pricing,
    get_plan_entitlements,
    normalize_plan,
)
from app.services.slicing.geometric_estimator import estimate_mesh_geometry


def _cube_triangles(size: float = 20.0) -> list[tuple[tuple[float, float, float], tuple[float, float, float], tuple[float, float, float]]]:
    """Return 12 outward-facing triangles of an axis-aligned [0, size]^3 cube."""
    s = float(size)
    v = [
        (0.0, 0.0, 0.0),  # 0
        (s, 0.0, 0.0),    # 1
        (s, s, 0.0),      # 2
        (0.0, s, 0.0),    # 3
        (0.0, 0.0, s),    # 4
        (s, 0.0, s),      # 5
        (s, s, s),        # 6
        (0.0, s, s),      # 7
    ]
    faces = [
        # bottom (z=0, normal -z)
        (0, 2, 1), (0, 3, 2),
        # top (z=s, normal +z)
        (4, 5, 6), (4, 6, 7),
        # front (y=0, normal -y)
        (0, 1, 5), (0, 5, 4),
        # back (y=s, normal +y)
        (2, 3, 7), (2, 7, 6),
        # left (x=0, normal -x)
        (0, 4, 7), (0, 7, 3),
        # right (x=s, normal +x)
        (1, 2, 6), (1, 6, 5),
    ]
    return [(v[a], v[b], v[c]) for a, b, c in faces]


def _make_binary_stl(tris) -> bytes:
    buf = bytearray(b"test cube".ljust(80, b"\0"))
    buf += struct.pack("<I", len(tris))
    tri_struct = struct.Struct("<12fH")
    for p0, p1, p2 in tris:
        buf += tri_struct.pack(0.0, 0.0, 0.0, *p0, *p1, *p2, 0)
    return bytes(buf)


def _make_ascii_stl(tris) -> bytes:
    lines = ["solid cube"]
    for p0, p1, p2 in tris:
        lines.append("facet normal 0 0 0")
        lines.append("  outer loop")
        lines.append(f"    vertex {p0[0]} {p0[1]} {p0[2]}")
        lines.append(f"    vertex {p1[0]} {p1[1]} {p1[2]}")
        lines.append(f"    vertex {p2[0]} {p2[1]} {p2[2]}")
        lines.append("  endloop")
        lines.append("endfacet")
    lines.append("endsolid cube")
    return "\n".join(lines).encode("utf-8")


def _make_3mf_cube(size: float = 20.0) -> bytes:
    s = float(size)
    verts = [
        (0, 0, 0), (s, 0, 0), (s, s, 0), (0, s, 0),
        (0, 0, s), (s, 0, s), (s, s, s), (0, s, s),
    ]
    faces = [
        (0, 2, 1), (0, 3, 2),
        (4, 5, 6), (4, 6, 7),
        (0, 1, 5), (0, 5, 4),
        (2, 3, 7), (2, 7, 6),
        (0, 4, 7), (0, 7, 3),
        (1, 2, 6), (1, 6, 5),
    ]
    v_xml = "".join(f'<vertex x="{x}" y="{y}" z="{z}"/>' for x, y, z in verts)
    t_xml = "".join(f'<triangle v1="{a}" v2="{b}" v3="{c}"/>' for a, b, c in faces)
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<model unit="millimeter" xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">'
        f'<resources><object id="1" type="model"><mesh><vertices>{v_xml}</vertices><triangles>{t_xml}</triangles></mesh></object></resources></model>'
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("3D/3dmodel.model", xml)
    return buf.getvalue()


class TestSaaSPlansAndGeometricEstimator(unittest.TestCase):
    def test_three_tier_plan_entitlements(self) -> None:
        free = get_plan_entitlements("free")
        pro = get_plan_entitlements("pro")
        studio = get_plan_entitlements("studio")

        self.assertEqual(free["quote_engine"], "geometric")
        self.assertFalse(free["gcode_preview"])
        self.assertFalse(free["printer_agent"])

        self.assertEqual(pro["quote_engine"], "orca")
        self.assertTrue(pro["gcode_preview"])
        self.assertFalse(pro["printer_agent"])

        self.assertEqual(studio["quote_engine"], "orca")
        self.assertTrue(studio["gcode_preview"])
        self.assertTrue(studio["printer_agent"])
        self.assertTrue(studio["live_camera_timelapse"])
        self.assertEqual(normalize_plan("unknown"), "free")

    def test_tenant_pricing_with_overrides_and_free_shipping(self) -> None:
        defaults = {
            "price_per_gram": 3,
            "price_per_hour": 30,  # NT$ 0.5/min
            "min_print_fee": 80,
            "cvs_shipping_fee": 60,
            "free_shipping_threshold": 300,
        }
        # 25g * 3 + 1h * 30 = 105, ship 60 => 165
        p1 = calculate_tenant_pricing(weight_g=25.0, print_time_sec=3600, pricing_defaults=defaults)
        self.assertEqual(p1["material_cost"], 105)
        self.assertEqual(p1["shipping_cost"], 60)
        self.assertEqual(p1["subtotal"], 165)

        # Profile override (PETG NT$ 5/g) on 60g + 2h => 300 + 60 = 360 >= 300 => free shipping!
        p2 = calculate_tenant_pricing(
            weight_g=60.0,
            print_time_sec=7200,
            pricing_defaults=defaults,
            price_per_gram_override=5,
        )
        self.assertEqual(p2["material_cost"], 360)
        self.assertEqual(p2["shipping_cost"], 0)
        self.assertTrue(p2["free_shipping_applied"])
        self.assertEqual(p2["subtotal"], 360)

    def test_geometric_estimator_binary_ascii_3mf_consistency(self) -> None:
        tris = _cube_triangles(40.0)  # 4cm x 4cm x 4cm => V = 64 cm³, A = 96 cm²
        r_bin = estimate_mesh_geometry([("cube.stl", _make_binary_stl(tris))])
        r_asc = estimate_mesh_geometry([("cube_ascii.stl", _make_ascii_stl(tris))])
        r_3mf = estimate_mesh_geometry([("cube.3mf", _make_3mf_cube(40.0))])

        for res in (r_bin, r_asc, r_3mf):
            self.assertAlmostEqual(res.volume_cm3, 64.0, places=1)
            self.assertAlmostEqual(res.surface_area_cm2, 96.0, places=1)
            self.assertEqual(res.dimensions_mm, {"x": 40.0, "y": 40.0, "z": 40.0})
            self.assertGreater(res.weight_g, 10.0)
            self.assertGreater(res.print_time_sec, 600)

        self.assertAlmostEqual(r_bin.weight_g, r_asc.weight_g, places=2)
        self.assertAlmostEqual(r_bin.weight_g, r_3mf.weight_g, places=2)

        # Higher strength must strictly increase weight and print time
        r_strong = estimate_mesh_geometry([("cube.stl", _make_binary_stl(tris))], strength="strong")
        self.assertGreater(r_strong.weight_g, r_bin.weight_g)
        self.assertGreater(r_strong.print_time_sec, r_bin.print_time_sec)

        # 200% scale => 8x volume (512 cm³)
        r_200 = estimate_mesh_geometry([("cube.stl", _make_binary_stl(tris))], scale=200.0)
        self.assertAlmostEqual(r_200.volume_cm3, 512.0, places=1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
