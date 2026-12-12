"""
Pure-stdlib unit tests for the modular orca.* package
(orca.config, orca.threemf, orca.gcode, orca.profiles).
"""

from __future__ import annotations

import io
import json
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest import mock
import zipfile

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from orca import config as orca_config, gcode as orca_gcode, profiles as orca_profiles, threemf as orca_threemf


def _make_model_3mf(extra_entries: dict[str, bytes] | None = None) -> bytes:
    model_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<model unit="millimeter" xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">'
        '<resources><object id="1" type="model"><mesh>'
        "<vertices>"
        '<vertex x="0" y="0" z="0"/>'
        '<vertex x="10" y="0" z="0"/>'
        '<vertex x="0" y="10" z="0"/>'
        "</vertices>"
        '<triangles><triangle v1="0" v2="1" v3="2"/></triangles>'
        "</mesh></object></resources></model>"
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("3D/3dmodel.model", model_xml)
        for name, data in (extra_entries or {}).items():
            z.writestr(name, data)
    return buf.getvalue()


def _make_profile_3mf(overrides: dict | None = None) -> bytes:
    proj = {
        "printer_settings_id": "Ender 3 V3 KE 0.4 nozzle",
        "print_settings_id": "0.20mm Standard",
        "filament_settings_id": "Generic PLA",
        "filament_type": ["PLA"],
        "curr_bed_type": "Textured PEI Plate",
        "nozzle_temperature_initial_layer": ["210"],
        "hot_plate_temp_initial_layer": ["60"],
        "wall_loops": "2",
        "sparse_infill_density": "15%",
    }
    if overrides:
        proj.update(overrides)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("Metadata/project_settings.config", json.dumps(proj))
    return buf.getvalue()


class TestOrcaModularUnits(unittest.TestCase):
    def test_strength_presets_override(self) -> None:
        base = json.dumps({"wall_loops": "2", "sparse_infill_density": "15%"}).encode("utf-8")
        self.assertEqual(orca_config.apply_strength_overrides(base, "standard"), base)
        strong = json.loads(orca_config.apply_strength_overrides(base, "STRONG").decode("utf-8"))
        self.assertEqual(strong["wall_loops"], "4")
        self.assertEqual(strong["sparse_infill_density"], "40%")
        self.assertEqual(orca_config.normalize_strength("unknown"), "standard")

    def test_3mf_extract_stl_and_security_guards(self) -> None:
        stl = orca_threemf.extract_stl_from_3mf(_make_model_3mf())
        self.assertEqual(len(stl), 80 + 4 + 50)
        tri_count = struct.unpack("<I", stl[80:84])[0]
        self.assertEqual(tri_count, 1)

        # Zip Slip rejection
        bad_zip_buf = io.BytesIO()
        with zipfile.ZipFile(bad_zip_buf, "w") as z:
            z.writestr("../escape.model", "<model/>")
        with self.assertRaises(ValueError):
            orca_threemf.extract_stl_from_3mf(bad_zip_buf.getvalue())

        # post_process rejection in preserved 3MF
        evil_3mf = _make_model_3mf(
            {"Metadata/project_settings.config": json.dumps({"post_process": ["id"]}).encode("utf-8")}
        )
        with self.assertRaises(ValueError):
            orca_threemf.validate_safe_3mf_zip(evil_3mf, "evil.3mf")

    def test_gcode_metadata_and_time_formatting(self) -> None:
        self.assertEqual(orca_gcode.parse_time_to_seconds("1d 2h 3m 4s"), 93784)
        self.assertEqual(orca_gcode.format_time_human(3660), "1 小時 1 分鐘")
        self.assertEqual(orca_gcode.format_time_human(30), "少於 1 分鐘")

        with tempfile.TemporaryDirectory() as tmpdir:
            gc = Path(tmpdir) / "test.gcode"
            gc.write_text(
                "G28\n"
                "; filament used [g] = 12.5, 7.5\n"
                "; total filament used [g] = 20.0\n"
                "; estimated printing time (normal mode) = 1h 20m 15s\n",
                encoding="utf-8",
            )
            weight_g, time_sec, per_slot = orca_gcode.parse_gcode_metadata(gc)
            self.assertAlmostEqual(weight_g, 20.0)
            self.assertEqual(time_sec, 4815)
            self.assertEqual(per_slot, [12.5, 7.5])

    def test_profile_lifecycle_active_and_readonly_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            custom_dir = root / "custom"
            synced_dir = root / "synced"
            custom_dir.mkdir()
            synced_dir.mkdir()

            raw_3mf = _make_profile_3mf()
            with (
                mock.patch.object(orca_config.config, "custom_profiles_dir", custom_dir),
                mock.patch.object(orca_config.config, "synced_profiles_dir", synced_dir),
                mock.patch.object(orca_config.config, "active_profile", ""),
                mock.patch.object(orca_profiles, "profile_cache", {}),
            ):
                # Unconfigured must raise ValueError (no blind guessing)
                with self.assertRaises(ValueError):
                    orca_profiles.load_3mf_profile()

                res = orca_profiles.save_uploaded_profile("lab_pla", raw_3mf)
                self.assertTrue(res["success"])
                self.assertEqual(res["synced"], "uploaded")

                # Second identical upload deduplicates as shared_volume
                res2 = orca_profiles.save_uploaded_profile("lab_pla", raw_3mf)
                self.assertEqual(res2["synced"], "shared_volume")

                # Active profile lookup follows dynamic config.custom_active_config_file
                (custom_dir / "active.json").write_text(
                    json.dumps({"active_profile_id": "lab_pla"}), encoding="utf-8"
                )
                prof = orca_profiles.load_3mf_profile()
                self.assertEqual(prof["profile_id"], "lab_pla")
                self.assertEqual(prof["nozzle_target"], 210.0)
                self.assertEqual(prof["bed_target"], 60.0)

                summary = orca_profiles.list_profiles_summary()
                self.assertEqual(summary["active_profile_id"], "lab_pla")
                self.assertEqual(len(summary["profiles"]), 1)
                self.assertTrue(summary["profiles"][0]["is_active"])

                self.assertTrue(orca_profiles.delete_profile_files("lab_pla"))
                self.assertFalse((custom_dir / "lab_pla.3mf").exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
