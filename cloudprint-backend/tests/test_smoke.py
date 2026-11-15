"""
CloudPrint Backend — 模組拆分與核心功能自動化測試 (零額外依賴，內建 unittest 即可執行)

執行方式（於 cloudprint-backend 目錄下）：
    python3 -m unittest discover -s tests -v
或直接執行：
    python3 tests/test_smoke.py
"""

from __future__ import annotations

import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
import zipfile

# 確保直接執行 `python3 tests/test_smoke.py` 時可找到 `app` 套件
BACKEND_ROOT = Path(__file__).resolve().parent.parent
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from fastapi.testclient import TestClient

from app.api.v1 import admin as admin_router_mod
from app.api.v1 import printer as printer_router_mod
from app.main import app
from app.services.printer import camera_auth, dispatcher as print_dispatcher
from app.services.printer.moonraker import PrinterState, PrinterTelemetry
from app.services.slicing import gcode_metadata, profiles as slicer_profiles, slicer
from app.services.core.runtime_config import RuntimeConfigStore


def _make_sample_3mf_bytes() -> bytes:
    """建立記憶體內的最小合法 .3mf 測試設定檔。"""
    buf = io.BytesIO()
    project_cfg = {
        "printer_settings_id": "Creality Ender-3 V3 KE 0.4 nozzle",
        "print_settings_id": "0.20mm Standard @Creality Ender3V3KE",
        "filament_settings_id": ["Creality Generic PLA"],
        "filament_type": ["PLA"],
        "filament_colour": ["#DF6B4E"],
        "filament_vendor": ["Creality"],
        "filament_density": ["1.24"],
        "layer_height": "0.2",
        "sparse_infill_density": "15%",
        "nozzle_diameter": ["0.4"],
        "curr_bed_type": "Textured PEI Plate",
        "nozzle_temperature": ["215"],
        "hot_plate_temp": ["60"],
        "printable_area": ["0x0", "220x0", "220x220", "0x220"],
        "printable_height": "240",
    }
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("Metadata/project_settings.config", json.dumps(project_cfg))
    return buf.getvalue()


class TestSlicerModulesSplit(unittest.TestCase):
    """驗證 slicer.py 拆分後的 slicer_profiles 與 gcode_metadata 模組及向下相容匯出。"""

    def test_backward_compatible_reexports(self) -> None:
        self.assertIs(slicer.ThreeMFProfile, slicer_profiles.ThreeMFProfile)
        self.assertIs(slicer.ProfileManager, slicer_profiles.ProfileManager)
        self.assertIs(slicer.profile_manager, slicer_profiles.profile_manager)
        self.assertIs(slicer.load_3mf_profile, slicer_profiles.load_3mf_profile)
        self.assertIs(slicer.SliceResult, gcode_metadata.SliceResult)
        self.assertIs(slicer.parse_gcode_metadata, gcode_metadata.parse_gcode_metadata)
        self.assertIs(slicer.calculate_price, gcode_metadata.calculate_price)

    def test_parse_3mf_bytes_extracts_material_and_specs(self) -> None:
        raw_3mf = _make_sample_3mf_bytes()
        prof = slicer_profiles._parse_3mf_bytes(raw_3mf, "ender3_pla_test", Path("/tmp/ender3_pla_test.3mf"))
        self.assertEqual(prof.profile_id, "ender3_pla_test")
        self.assertEqual(prof.filament_type, "PLA")
        self.assertEqual(prof.filament_name, "Creality Generic PLA")
        self.assertEqual(prof.filament_color, "#DF6B4E")
        self.assertEqual(prof.filament_vendor, "Creality")
        self.assertAlmostEqual(prof.filament_density, 1.24)
        self.assertAlmostEqual(prof.layer_height, 0.2)
        self.assertEqual(prof.infill_density, "15%")
        self.assertAlmostEqual(prof.nozzle_diameter, 0.4)
        self.assertEqual(prof.build_volume, (220.0, 220.0, 240.0))
        self.assertEqual(len(prof.config_hash), 8)

    def test_parse_gcode_metadata_and_time_formatting(self) -> None:
        self.assertEqual(gcode_metadata.parse_time_string("1h 30m 15s"), 5415)
        self.assertEqual(gcode_metadata.format_time_human(5415), "1 小時 30 分鐘")

        with tempfile.NamedTemporaryFile("w", suffix=".gcode", encoding="utf-8", delete=False) as tf:
            tf.write("G28\nG1 X10 Y10\n; filament used [g] = 34.8\n; estimated printing time (normal mode) = 1h 12m 5s\n")
            gcode_path = Path(tf.name)

        try:
            weight_g, time_sec = gcode_metadata.parse_gcode_metadata(gcode_path)
            self.assertAlmostEqual(weight_g, 34.8)
            self.assertEqual(time_sec, 4325)
        finally:
            gcode_path.unlink(missing_ok=True)

    def test_multi_stl_build_command_and_plate_overflow_guard(self) -> None:
        raw_3mf = _make_sample_3mf_bytes()
        prof = slicer_profiles._parse_3mf_bytes(raw_3mf, "ender3_pla_test", Path("/tmp/ender3_pla_test.3mf"))
        with tempfile.TemporaryDirectory() as tmpdir:
            out_dir = Path(tmpdir)
            stl_a = out_dir / "part_a.stl"
            stl_b = out_dir / "part_b.stl"
            stl_a.write_bytes(b"solid a\nendsolid a\n")
            stl_b.write_bytes(b"solid b\nendsolid b\n")

            cmd = slicer.slicer_service._build_command(
                [stl_a, stl_b],
                out_dir,
                profile=prof,
                orientation="ground_largest",
            )
            self.assertIn("--arrange", cmd)
            arrange_idx = cmd.index("--arrange")
            self.assertEqual(cmd[arrange_idx + 1], "1")
            self.assertIn("--ground-largest-face", cmd)
            self.assertEqual(cmd[-2], str(stl_a.resolve()))
            self.assertEqual(cmd[-1], str(stl_b.resolve()))

            # 若自動排盤溢出至第 2 盤 (產生 plate_1.gcode 與 plate_2.gcode)，應拋出 SliceFailedError
            (out_dir / "plate_1.gcode").write_text("G28\n", encoding="utf-8")
            (out_dir / "plate_2.gcode").write_text("G28\n", encoding="utf-8")
            with self.assertRaises(slicer.SliceFailedError) as ctx:
                slicer.slicer_service._find_gcode(out_dir, stl_a)
            self.assertIn("plate overflow", (ctx.exception.stderr or "").lower())


class TestRuntimeConfigStore(unittest.TestCase):
    """驗證 RuntimeConfigStore 的持久化、欄位邊界保護與動態計價。"""

    def test_store_persistence_and_update(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            cfg_file = Path(tmpdir) / "runtime_config.json"
            store = RuntimeConfigStore(file_path=cfg_file)

            store.set_active_profile_id("petg_pro")
            self.assertEqual(store.get_active_profile_id(), "petg_pro")

            store.update(
                {
                    "pricing": {
                        "price_per_gram": 4,
                        "min_print_fee": 100,
                        "cvs_shipping_fee": 60,
                        "myship_shipping_fee": 38,
                        "myship_craft_fee": 20,
                        "free_shipping_threshold": 300,
                    },
                    "coupons": [
                        {"code": "test50", "discount": 50, "description": "測試折 50", "enabled": True},
                    ],
                }
            )

            reloaded = RuntimeConfigStore(file_path=cfg_file)
            self.assertEqual(reloaded.get_active_profile_id(), "petg_pro")
            self.assertEqual(reloaded.get_pricing()["price_per_gram"], 4)
            self.assertEqual(reloaded.get_pricing()["free_shipping_threshold"], 300)
            coupons = reloaded.get_coupons()
            self.assertEqual(len(coupons), 1)
            self.assertEqual(coupons[0]["code"], "TEST50")


class TestPrinterAndCameraSplit(unittest.TestCase):
    """驗證 printer.py 拆分後的 camera_auth 與 print_dispatcher 模組。"""

    def test_camera_ticket_single_use_lifecycle(self) -> None:
        ticket = camera_auth.issue_camera_ticket()
        self.assertTrue(camera_auth.consume_camera_ticket(ticket))
        # 單次票券不可重複核銷
        self.assertFalse(camera_auth.consume_camera_ticket(ticket))

    def test_telemetry_masking_and_serialization(self) -> None:
        raw = PrinterTelemetry(
            nozzle_temp=210.0,
            nozzle_target=215.0,
            bed_temp=60.0,
            bed_target=60.0,
            state=PrinterState.PRINTING,
            filename="a1b2c3d4e5f6.gcode",
            progress=0.425,
            print_duration=300.0,
            is_connected=True,
            error_message="Failed on 192.168.1.88:7125 at /Users/admin/secret/path",
        )
        serialized = print_dispatcher.telemetry_to_dict(raw)
        self.assertEqual(serialized["filename"], "model_print.gcode")
        self.assertEqual(serialized["progress"], 42.5)
        self.assertNotIn("192.168.1.88", serialized["error_message"])
        self.assertNotIn("/Users/admin", serialized["error_message"])
        self.assertIn("[LAN_DEVICE]", serialized["error_message"])
        self.assertIn("[INTERNAL_PATH]", serialized["error_message"])

    def test_printer_and_admin_imports_decoupled(self) -> None:
        self.assertIs(printer_router_mod.execute_dispatch_next, print_dispatcher.execute_dispatch_next)
        self.assertIs(admin_router_mod.execute_dispatch_next, print_dispatcher.execute_dispatch_next)
        self.assertIs(printer_router_mod.issue_camera_ticket, camera_auth.issue_camera_ticket)


class TestFastAPIRoutesIntegration(unittest.TestCase):
    """透過 FastAPI TestClient 驗證核心 API 路由回應。"""

    @classmethod
    def setUpClass(cls) -> None:
        cls.client = TestClient(app)

    def test_health_endpoint(self) -> None:
        resp = self.client.get("/health")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json().get("status"), "ok")

    def test_public_site_config_endpoint(self) -> None:
        resp = self.client.get("/api/v1/site-config")
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertIn("pricing", body)
        self.assertIn("commerce", body)
        self.assertIn("slicer", body)
        self.assertIn("camera", body)
        self.assertIn("operations", body)

    def test_validate_coupon_endpoint(self) -> None:
        headers = {"X-CloudPrint-Client": "1"}
        ok_resp = self.client.post("/api/v1/commerce/validate-coupon", json={"code": "welcome20"}, headers=headers)
        self.assertEqual(ok_resp.status_code, 200)
        self.assertTrue(ok_resp.json().get("valid"))
        self.assertEqual(ok_resp.json().get("code"), "WELCOME20")

        bad_resp = self.client.post("/api/v1/commerce/validate-coupon", json={"code": "NOT_EXIST_99"}, headers=headers)
        self.assertEqual(bad_resp.status_code, 200)
        self.assertFalse(bad_resp.json().get("valid"))


if __name__ == "__main__":
    unittest.main(verbosity=2)

