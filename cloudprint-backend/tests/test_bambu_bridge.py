"""
CloudPrint Backend — Bambu Bridge 驅動、3MF 打包、公開材質標籤與多機台切片測試

涵蓋：
1. BambuBridgePrinterDriver 能力宣告、遙測映射、開印派工、暫停／繼續／取消／急停、縮時清單與下載、鏡頭預設 URL
2. bambu-bridge/threemf_pack.py 將 .gcode 打包為含 Metadata/plate_1.gcode 與 MD5 的 .gcode.3mf，及既有 .3mf 透傳
3. GET /api/v1/site-config 回傳 printers[] 與 material_display_name，且絕不洩漏內網 host 或憑證
4. POST /api/v1/slice-estimate 與 POST /api/v1/commerce/checkout 支援 printer_id / profile_id 並安全攔截停用／未綁定設定檔
"""

from __future__ import annotations

import asyncio
from contextlib import ExitStack
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest import mock
import zipfile

from fastapi.testclient import TestClient
import httpx

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.api.v1 import admin as admin_router_mod
from app.api.v1 import router as v1_router_mod
from app.api.v1 import slice as slice_router_mod
from app.commerce import router as commerce_router_mod
from app.config import settings
from app.main import app as backend_app
from app.services.core.runtime_config import RuntimeConfigStore
from app.services.orders.store import LocalOrderStore
from app.services.printer.bambu_bridge import BambuBridgePrinterDriver
from app.services.printer.base import PrinterConfig
from app.services.printer.drivers import build_printer_driver
from app.services.printer.moonraker import PrinterState
from app.services.printer.registry import printer_registry
from app.services.slicing.profiles import ProfileManager


def _load_threemf_pack_module():
    mod_path = REPO_ROOT / "bambu-bridge" / "threemf_pack.py"
    spec = importlib.util.spec_from_file_location("bambu_bridge_threemf_pack", mod_path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _load_bambu_ftp_module():
    mod_path = REPO_ROOT / "bambu-bridge" / "bambu_ftp.py"
    spec = importlib.util.spec_from_file_location("bambu_bridge_bambu_ftp", mod_path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _make_minimal_binary_stl(size_mm: float = 20.0) -> bytes:
    """建立 1 個合法三角形的最小 Binary STL（位於 0..size_mm）。"""
    header = b"CloudPrintTestSTL".ljust(80, b"\x00")
    tri_count = struct.pack("<I", 1)
    normal = struct.pack("<3f", 0.0, 0.0, 1.0)
    v1 = struct.pack("<3f", 0.0, 0.0, 0.0)
    v2 = struct.pack("<3f", size_mm, 0.0, 0.0)
    v3 = struct.pack("<3f", 0.0, size_mm, size_mm)
    attr = struct.pack("<H", 0)
    return header + tri_count + normal + v1 + v2 + v3 + attr


def _make_valid_profile_3mf(
    *,
    machine_name: str,
    filament_name: str,
    filament_type: str = "PLA",
    filament_color: str = "#111111",
    bed_x: int = 220,
    bed_y: int = 220,
    bed_z: int = 240,
    nozzle_temp: int = 215,
    bed_temp: int = 60,
) -> bytes:
    proj_cfg = {
        "printer_settings_id": machine_name,
        "print_settings_id": "0.20mm Standard",
        "filament_settings_id": [filament_name],
        "filament_type": [filament_type],
        "filament_colour": [filament_color],
        "filament_vendor": ["Bambu"],
        "filament_density": ["1.24"],
        "layer_height": "0.2",
        "sparse_infill_density": "15%",
        "nozzle_diameter": ["0.4"],
        "curr_bed_type": "Textured PEI Plate",
        "nozzle_temperature": [str(nozzle_temp)],
        "hot_plate_temp": [str(bed_temp)],
        "printable_area": [f"0x0", f"{bed_x}x0", f"{bed_x}x{bed_y}", f"0x{bed_y}"],
        "printable_height": str(bed_z),
    }
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("Metadata/project_settings.config", json.dumps(proj_cfg).encode("utf-8"))
    return buf.getvalue()


class TestThreemfPack(unittest.TestCase):
    """驗證 bambu-bridge/threemf_pack.py 的 G-code 打包與 .3mf 透傳。"""

    def test_pack_gcode_creates_valid_bambu_3mf(self) -> None:
        mod = _load_threemf_pack_module()
        raw_gcode = b"; Bambu A1 Mini test\nG28\nG1 X10 Y10 E1.2\n"
        packed = mod.pack_gcode_to_bambu_3mf(raw_gcode)

        self.assertTrue(packed.startswith(b"PK\x03\x04"))
        with zipfile.ZipFile(io.BytesIO(packed), "r") as zf:
            names = set(zf.namelist())
            self.assertIn("[Content_Types].xml", names)
            self.assertIn("_rels/.rels", names)
            self.assertIn("Metadata/plate_1.gcode", names)
            self.assertIn("Metadata/plate_1.gcode.md5", names)
            self.assertEqual(zf.read("Metadata/plate_1.gcode"), raw_gcode)
            expected_md5 = hashlib.md5(raw_gcode).hexdigest().lower()
            self.assertEqual(zf.read("Metadata/plate_1.gcode.md5").decode("ascii"), expected_md5)

    def test_passthrough_existing_3mf(self) -> None:
        mod = _load_threemf_pack_module()
        existing_3mf = _make_valid_profile_3mf(machine_name="A1 Mini", filament_name="PLA Matte")
        self.assertIs(mod.pack_gcode_to_bambu_3mf(existing_3mf), existing_3mf)

    def test_rejects_empty_or_invalid_plate(self) -> None:
        mod = _load_threemf_pack_module()
        with self.assertRaises(ValueError):
            mod.pack_gcode_to_bambu_3mf(b"")
        with self.assertRaises(ValueError):
            mod.pack_gcode_to_bambu_3mf(b"G28\n", plate_name="../evil")

    def test_pack_file_streams_gcode_and_passthrough_3mf(self) -> None:
        mod = _load_threemf_pack_module()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            raw_gcode = b"; Bambu A1 Mini streaming test\nG28\nG1 X5 Y5 E0.5\n"
            src_gcode = root / "model.gcode"
            dst_3mf = root / "packed.gcode.3mf"
            src_gcode.write_bytes(raw_gcode)

            out_path, md5_hex, size_bytes = mod.pack_file_to_bambu_3mf(src_gcode, dst_3mf)
            self.assertEqual(out_path, dst_3mf)
            self.assertEqual(size_bytes, dst_3mf.stat().st_size)
            self.assertEqual(md5_hex, hashlib.md5(dst_3mf.read_bytes()).hexdigest().lower())
            with zipfile.ZipFile(dst_3mf, "r") as zf:
                self.assertEqual(zf.read("Metadata/plate_1.gcode"), raw_gcode)
                self.assertEqual(
                    zf.read("Metadata/plate_1.gcode.md5").decode("ascii"),
                    hashlib.md5(raw_gcode).hexdigest().lower(),
                )

            # 既有 3MF 直接原樣透傳
            existing_3mf = _make_valid_profile_3mf(machine_name="A1 Mini", filament_name="PLA Matte")
            src_3mf = root / "already.3mf"
            src_3mf.write_bytes(existing_3mf)
            pass_path, pass_md5, pass_size = mod.pack_file_to_bambu_3mf(src_3mf, root / "unused.3mf")
            self.assertEqual(pass_path, src_3mf)
            self.assertEqual(pass_size, len(existing_3mf))
            self.assertEqual(pass_md5, hashlib.md5(existing_3mf).hexdigest().lower())


class TestBambuImplicitFTPS(unittest.TestCase):
    """驗證 ImplicitFTP_TLS 在 STOR / RETR / LIST 跳過 conn.unwrap()，避免 Bambu vsftpd 30s 逾時。"""

    def test_stor_retr_and_list_skip_ssl_unwrap(self) -> None:
        ftp_mod = _load_bambu_ftp_module()

        class _FakeTLSDataConn:
            def __init__(self, read_chunks: list[bytes] | None = None, text_lines: str = "") -> None:
                self.sent = bytearray()
                self._chunks = list(read_chunks or [])
                self._text = text_lines
                self.closed = False
                self.unwrap_called = False

            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc, tb):
                self.closed = True
                return False

            def sendall(self, data: bytes) -> None:
                self.sent.extend(data)

            def recv(self, _size: int) -> bytes:
                return self._chunks.pop(0) if self._chunks else b""

            def makefile(self, _mode: str, encoding: str = "utf-8"):
                return io.StringIO(self._text)

            def unwrap(self):
                self.unwrap_called = True
                raise TimeoutError("The read operation timed out")

        ftp = ftp_mod.ImplicitFTP_TLS()
        ftp.voidcmd = mock.MagicMock(return_value="200 OK")
        ftp.sendcmd = mock.MagicMock(return_value="200 OK")
        ftp.voidresp = mock.MagicMock(return_value="226 Transfer complete")

        # 1. storbinary
        stor_conn = _FakeTLSDataConn()
        ftp.transfercmd = mock.MagicMock(return_value=stor_conn)
        resp = ftp.storbinary("STOR /job.gcode.3mf", io.BytesIO(b"hello-bambu"), blocksize=4)
        self.assertEqual(resp, "226 Transfer complete")
        self.assertEqual(bytes(stor_conn.sent), b"hello-bambu")
        self.assertTrue(stor_conn.closed)
        self.assertFalse(stor_conn.unwrap_called)

        # 2. retrbinary
        retr_conn = _FakeTLSDataConn(read_chunks=[b"abc", b"def"])
        ftp.transfercmd = mock.MagicMock(return_value=retr_conn)
        received = bytearray()
        resp = ftp.retrbinary("RETR /timelapse/a.mp4", received.extend, blocksize=4)
        self.assertEqual(resp, "226 Transfer complete")
        self.assertEqual(bytes(received), b"abcdef")
        self.assertTrue(retr_conn.closed)
        self.assertFalse(retr_conn.unwrap_called)

        # 3. retrlines
        list_conn = _FakeTLSDataConn(text_lines="line1\r\nline2\n")
        ftp.transfercmd = mock.MagicMock(return_value=list_conn)
        lines: list[str] = []
        resp = ftp.retrlines("LIST", lines.append)
        self.assertEqual(resp, "226 Transfer complete")
        self.assertEqual(lines, ["line1", "line2"])
        self.assertTrue(list_conn.closed)
        self.assertFalse(list_conn.unwrap_called)


class TestBambuBridgePrinterDriver(unittest.TestCase):
    """驗證 BambuBridgePrinterDriver 的能力、遙測、派工、控制、縮時與鏡頭預設 URL。"""

    def _make_config(self, **overrides) -> PrinterConfig:
        base = {
            "id": "bambu_a1m",
            "name": "Bambu Lab A1 Mini",
            "driver": "bambu_bridge",
            "host": "https://bambu.quantumiceball.com",
            "use_global_auth": False,
            "api_key": "bridge-secret-123",
            "timelapse_enabled": True,
            "material_label": "Bambu PLA Matte 炭黑",
            "profile_ids": ["a1m_pla"],
        }
        base.update(overrides)
        return PrinterConfig.from_dict(base)

    def test_factory_and_capabilities_and_camera_defaults(self) -> None:
        cfg = self._make_config()
        drv = build_printer_driver(cfg)
        self.assertIsInstance(drv, BambuBridgePrinterDriver)

        caps = drv.capabilities
        self.assertTrue(caps.supports_remote_dispatch)
        self.assertTrue(caps.supports_telemetry)
        self.assertTrue(caps.supports_camera)
        self.assertTrue(caps.supports_pause_resume)
        self.assertTrue(caps.supports_cancel)
        self.assertTrue(caps.supports_emergency_stop)
        self.assertFalse(caps.supports_firmware_restart)
        self.assertFalse(caps.supports_manual_status)
        self.assertEqual(caps.artifact_format, "gcode")

        # 預設鏡頭串流 URL 應自動指向 {host}/camera/stream 並帶入 X-Api-Key 與動態 Bambu 機台標頭
        cfg_dyn = self._make_config(
            driver_options={
                "bambu_ip": "192.168.0.180",
                "bambu_serial": "0309DA4B1234567",
                "access_code": "12345678",
            }
        )
        drv_dyn = build_printer_driver(cfg_dyn)
        cam_cfg = drv_dyn.get_camera_stream_config()
        self.assertIsNotNone(cam_cfg)
        assert cam_cfg is not None
        self.assertEqual(cam_cfg[0], "https://bambu.quantumiceball.com/camera/stream")
        self.assertEqual(cam_cfg[1].get("X-Api-Key"), "bridge-secret-123")
        self.assertEqual(cam_cfg[1].get("X-Bambu-Ip"), "192.168.0.180")
        self.assertEqual(cam_cfg[1].get("X-Bambu-Serial"), "0309DA4B1234567")
        self.assertEqual(cam_cfg[1].get("X-Bambu-Access-Code"), "12345678")

        # 管理後台序列化時必須遮罩 access_code，僅保留公開欄位與布林旗標
        admin_view = cfg_dyn.to_admin_dict(capabilities=drv_dyn.capabilities)
        self.assertTrue(admin_view["has_driver_secret"])
        self.assertEqual(admin_view["driver_options"].get("bambu_ip"), "192.168.0.180")
        self.assertEqual(admin_view["driver_options"].get("bambu_serial"), "0309DA4B1234567")
        self.assertNotIn("access_code", admin_view["driver_options"])

        # 若自訂 webcam_stream_url 應優先採用
        cfg_custom = self._make_config(webcam_stream_url="https://cam.example.com/mjpeg")
        drv_custom = BambuBridgePrinterDriver(cfg_custom)
        cam_custom = drv_custom.get_camera_stream_config()
        self.assertIsNotNone(cam_custom)
        assert cam_custom is not None
        self.assertEqual(cam_custom[0], "https://cam.example.com/mjpeg")

    def test_telemetry_dispatch_controls_and_timelapse(self) -> None:
        calls: list[tuple[str, str, str | None]] = []

        def handler(request: httpx.Request) -> httpx.Response:
            calls.append((request.method, request.url.path, request.headers.get("X-Api-Key")))
            if request.method == "GET" and request.url.path == "/telemetry":
                return httpx.Response(
                    200,
                    json={
                        "is_connected": True,
                        "state": "printing",
                        "nozzle_temp": 219.8,
                        "nozzle_target": 220.0,
                        "bed_temp": 65.1,
                        "bed_target": 65.0,
                        "mc_percent": 42,
                        "subtask_name": "abcdef123456.gcode",
                        "print_duration_sec": 630,
                        "error_message": "",
                    },
                )
            if request.method == "POST" and request.url.path == "/print":
                return httpx.Response(200, json={"success": True, "remote_filename": "abcdef123456.gcode.3mf"})
            if request.method == "DELETE" and request.url.path == "/files/abcdef123456.gcode":
                return httpx.Response(200, json={"success": True})
            if request.method == "POST" and request.url.path in ("/pause", "/resume", "/cancel"):
                return httpx.Response(200, json={"success": True})
            if request.method == "GET" and request.url.path == "/timelapses":
                return httpx.Response(
                    200,
                    json={
                        "files": [
                            {"filename": "video_abcdef123456.mp4", "size": 123456, "modified": 1700000100.0},
                        ]
                    },
                )
            if request.method == "GET" and request.url.path == "/timelapses/video_abcdef123456.mp4":
                return httpx.Response(200, content=b"\x00\x00\x00\x18ftypmp42FAKEVIDEO")
            if request.method == "DELETE" and request.url.path == "/timelapses/video_abcdef123456.mp4":
                return httpx.Response(200, json={"success": True})
            return httpx.Response(404)

        async def _run() -> None:
            cfg = self._make_config()
            drv = BambuBridgePrinterDriver(cfg)
            mock_client = httpx.AsyncClient(
                base_url=drv.base_url,
                headers=drv.effective_headers,
                transport=httpx.MockTransport(handler),
            )
            drv._client = mock_client
            drv._client_signature = (drv.base_url, drv._timeout, tuple(sorted(drv.effective_headers.items())))

            try:
                t = await drv.get_telemetry()
                self.assertTrue(t.is_connected)
                self.assertEqual(t.state, PrinterState.PRINTING)
                self.assertAlmostEqual(t.nozzle_temp, 219.8)
                self.assertAlmostEqual(t.bed_target, 65.0)
                self.assertAlmostEqual(t.progress, 0.42)
                self.assertEqual(t.filename, "abcdef123456.gcode")
                self.assertEqual(t.print_duration, 630.0)

                conn = await drv.test_connection()
                self.assertTrue(conn["connected"])
                self.assertEqual(conn["state"], "printing")

                with tempfile.TemporaryDirectory() as tmpdir:
                    gcode_file = Path(tmpdir) / "abcdef123456.gcode"
                    gcode_file.write_text("G28\nM104 S220\n", encoding="utf-8")

                    ok_dispatch = await drv.dispatch_artifact(
                        gcode_file,
                        order={"id": "CP-TEST", "gcode_filename": "abcdef123456.gcode"},
                    )
                    self.assertTrue(ok_dispatch)
                    self.assertTrue(await drv.delete_remote_artifact("abcdef123456.gcode"))
                    self.assertTrue(await drv.pause_print())
                    self.assertTrue(await drv.resume_print())
                    self.assertTrue(await drv.cancel_print())
                    self.assertTrue(await drv.emergency_stop())

                    with mock.patch.object(settings, "timelapse_enabled", True):
                        tl_files = await drv.list_timelapse_files()
                        self.assertIsNotNone(tl_files)
                        assert tl_files is not None
                        self.assertEqual(len(tl_files), 1)
                        self.assertEqual(tl_files[0]["path"], "video_abcdef123456.mp4")

                        dest_mp4 = Path(tmpdir) / "downloaded.mp4"
                        ok_dl = await drv.download_timelapse("video_abcdef123456.mp4", dest_mp4)
                        self.assertTrue(ok_dl)
                        self.assertTrue(dest_mp4.is_file())
                        self.assertIn(b"ftypmp42", dest_mp4.read_bytes())
                        self.assertTrue(await drv.delete_timelapse("video_abcdef123456.mp4"))
            finally:
                await drv.close()

        asyncio.run(_run())
        # 驗證 emergency_stop 與 cancel_print 皆呼叫 /cancel，且攜帶 X-Api-Key
        cancel_hits = [c for c in calls if c[0] == "POST" and c[1] == "/cancel"]
        self.assertEqual(len(cancel_hits), 2)
        self.assertTrue(all(c[2] == "bridge-secret-123" for c in calls))

    def test_ams_telemetry_and_slot_dispatch(self) -> None:
        captured_print_bodies: list[bytes] = []

        def handler(request: httpx.Request) -> httpx.Response:
            if request.method == "GET" and request.url.path == "/telemetry":
                return httpx.Response(
                    200,
                    json={
                        "is_connected": True,
                        "state": "standby",
                        "nozzle_temp": 32.0,
                        "bed_temp": 26.0,
                        "ams_tray_now": 2,
                        "ams_trays": [
                            {"slot": 0, "ams_id": 0, "tray_id": 0, "label": "A1", "material": "PLA", "sub_brand": "PLA Matte", "color": "#E0B8CD", "empty": False, "active": False, "remain": 80},
                            {"slot": 1, "ams_id": 0, "tray_id": 1, "label": "A2", "material": "", "sub_brand": "", "color": "", "empty": True, "active": False, "remain": None},
                            {"slot": 2, "ams_id": 0, "tray_id": 2, "label": "A3", "material": "PETG", "sub_brand": "PETG Basic", "color": "#111111", "empty": False, "active": True, "remain": 45},
                            {"slot": 3, "ams_id": 0, "tray_id": 3, "label": "A4", "material": "PLA", "sub_brand": "PLA Basic", "color": "#FFFFFF", "empty": False, "active": False, "remain": 100},
                        ],
                    },
                )
            if request.method == "POST" and request.url.path == "/print":
                captured_print_bodies.append(request.content)
                return httpx.Response(200, json={"success": True, "remote_filename": "job.gcode.3mf", "use_ams": True, "ams_mapping": [2]})
            return httpx.Response(404)

        async def _run() -> None:
            cfg = self._make_config(
                driver_options={
                    "bambu_ip": "192.168.0.100",
                    "bambu_serial": "0300CA5B2000084",
                    "access_code": "12345678",
                    "use_ams": "true",
                    "ams_slot": "2",
                }
            )
            drv = BambuBridgePrinterDriver(cfg)
            mock_client = httpx.AsyncClient(
                base_url=drv.base_url,
                headers=drv.effective_headers,
                transport=httpx.MockTransport(handler),
            )
            drv._client = mock_client
            drv._client_signature = (drv.base_url, drv._timeout, tuple(sorted(drv.effective_headers.items())))

            try:
                t = await drv.get_telemetry()
                self.assertEqual(len(t.ams_trays), 4)
                self.assertEqual(t.ams_tray_now, 2)
                self.assertEqual(t.ams_trays[0]["color"], "#E0B8CD")
                self.assertTrue(t.ams_trays[2]["active"])

                conn = await drv.test_connection()
                self.assertTrue(conn["connected"])
                self.assertEqual(len(conn["ams_trays"]), 4)
                self.assertIn("AMS 偵測 3/4 槽有線", conn["message"])

                with tempfile.TemporaryDirectory() as tmpdir:
                    gcode_file = Path(tmpdir) / "a1m_job.gcode"
                    gcode_file.write_text("G28\n", encoding="utf-8")

                    ok_default = await drv.dispatch_artifact(
                        gcode_file,
                        order={"id": "CP-AMS-1", "gcode_filename": "a1m_job.gcode"},
                    )
                    self.assertTrue(ok_default)

                    ok_override = await drv.dispatch_artifact(
                        gcode_file,
                        order={"id": "CP-AMS-2", "gcode_filename": "a1m_job.gcode", "ams_slot": 3},
                    )
                    self.assertTrue(ok_override)
            finally:
                await drv.close()

        asyncio.run(_run())
        self.assertEqual(len(captured_print_bodies), 2)
        body0 = captured_print_bodies[0].decode("utf-8", errors="ignore")
        body1 = captured_print_bodies[1].decode("utf-8", errors="ignore")
        self.assertIn('name="use_ams"\r\n\r\ntrue', body0)
        self.assertIn('name="ams_slot"\r\n\r\n2', body0)
        self.assertIn('name="ams_mapping"\r\n\r\n[2]', body0)
        self.assertIn('name="bed_leveling"\r\n\r\nfalse', body0)
        self.assertIn('name="flow_cali"\r\n\r\nfalse', body0)
        self.assertIn('name="ams_slot"\r\n\r\n3', body1)
        self.assertIn('name="ams_mapping"\r\n\r\n[3]', body1)

        # 驗證於 driver_options 明確開啟 bed_leveling 與 flow_cali 時會傳遞 true
        captured_cali_bodies: list[bytes] = []

        def cali_handler(request: httpx.Request) -> httpx.Response:
            if request.method == "POST" and request.url.path == "/print":
                captured_cali_bodies.append(request.content)
                return httpx.Response(200, json={"success": True})
            return httpx.Response(404)

        async def _run_cali() -> None:
            cfg = self._make_config(
                driver_options={
                    "bambu_ip": "192.168.0.100",
                    "bambu_serial": "0300CA5B2000084",
                    "access_code": "12345678",
                    "bed_leveling": "true",
                    "flow_cali": "true",
                }
            )
            drv = BambuBridgePrinterDriver(cfg)
            drv._client = httpx.AsyncClient(
                base_url=drv.base_url,
                headers=drv.effective_headers,
                transport=httpx.MockTransport(cali_handler),
            )
            drv._client_signature = (drv.base_url, drv._timeout, tuple(sorted(drv.effective_headers.items())))
            try:
                with tempfile.TemporaryDirectory() as tmpdir:
                    gcode_file = Path(tmpdir) / "cali.gcode"
                    gcode_file.write_text("G28\n", encoding="utf-8")
                    self.assertTrue(
                        await drv.dispatch_artifact(
                            gcode_file,
                            order={"id": "CP-CALI-1", "gcode_filename": "cali.gcode"},
                        )
                    )
            finally:
                await drv.close()

        asyncio.run(_run_cali())
        self.assertEqual(len(captured_cali_bodies), 1)
        cali_body = captured_cali_bodies[0].decode("utf-8", errors="ignore")
        self.assertIn('name="bed_leveling"\r\n\r\ntrue', cali_body)
        self.assertIn('name="flow_cali"\r\n\r\ntrue', cali_body)


class TestSiteConfigAndMultiPrinterSlicingAPI(unittest.TestCase):
    """驗證 /api/v1/site-config、/api/v1/slice-estimate 與 /api/v1/commerce/checkout 多機台支援。"""

    def test_site_config_and_multi_printer_slice_and_checkout(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            rc_file = tmp / "runtime_config.json"
            orders_file = tmp / "orders.json"
            profiles_dir = tmp / "profiles"
            gcodes_dir = tmp / "gcodes"
            uploads_dir = tmp / "uploads"
            source_models_dir = tmp / "source_models"
            for d in (profiles_dir, gcodes_dir, uploads_dir, source_models_dir):
                d.mkdir(parents=True, exist_ok=True)

            rc_store = RuntimeConfigStore(file_path=rc_file)
            with mock.patch("app.services.orders.store.ORDERS_FILE", orders_file):
                o_store = LocalOrderStore()

            # 建立 3 份 3MF 設定檔：ke_pla（預設）、a1m_pla（Bambu A1 Mini）、orphan_abs（未啟用/未綁定）
            (profiles_dir / "ke_pla.3mf").write_bytes(
                _make_valid_profile_3mf(
                    machine_name="Ender-3 V3 KE",
                    filament_name="Generic PLA",
                    filament_type="PLA",
                    filament_color="#FFFFFF",
                    bed_x=220,
                    bed_y=220,
                    bed_z=240,
                )
            )
            (profiles_dir / "a1m_pla.3mf").write_bytes(
                _make_valid_profile_3mf(
                    machine_name="Bambu Lab A1 mini",
                    filament_name="Bambu PLA Basic",
                    filament_type="PLA",
                    filament_color="#222222",
                    bed_x=180,
                    bed_y=180,
                    bed_z=180,
                    nozzle_temp=220,
                    bed_temp=65,
                )
            )
            (profiles_dir / "orphan_abs.3mf").write_bytes(
                _make_valid_profile_3mf(
                    machine_name="Unbound Machine",
                    filament_name="Generic ABS",
                    filament_type="ABS",
                    bed_x=250,
                    bed_y=250,
                    bed_z=250,
                )
            )

            rc_store.set_active_profile_id("ke_pla")
            rc_store.update({"site": {"material_display_name": "霧面質感 PLA（商店預設）"}})
            rc_store.upsert_printer(
                {
                    "id": "ender3_ke",
                    "name": "Ender-3 V3 KE",
                    "driver": "moonraker",
                    "host": "http://192.168.0.156:7125",
                    "api_key": "secret-ke-key",
                    "webcam_stream_url": "http://192.168.0.156/webcam/?action=stream",
                    "material_label": "高韌性 PLA 象牙白",
                    "profile_ids": ["ke_pla"],
                    "is_default": True,
                },
                is_create=True,
            )
            rc_store.upsert_printer(
                {
                    "id": "bambu_a1m",
                    "name": "Bambu Lab A1 Mini",
                    "driver": "bambu_bridge",
                    "host": "https://bambu.quantumiceball.com",
                    "use_global_auth": False,
                    "api_key": "secret-bambu-key",
                    "cf_access_client_id": "cf-id",
                    "cf_access_client_secret": "cf-secret",
                    "material_label": "Bambu PLA Matte 炭黑",
                    "profile_ids": ["a1m_pla"],
                },
                is_create=True,
            )
            rc_store.upsert_printer(
                {
                    "id": "disabled_unit",
                    "name": "維修中機台",
                    "driver": "manual",
                    "enabled": False,
                    "profile_ids": ["orphan_abs"],
                },
                is_create=True,
            )

            pm = ProfileManager()

            with ExitStack() as stack:
                for cm in (
                    mock.patch.object(settings, "custom_profiles_dir", str(profiles_dir)),
                    mock.patch("app.services.core.runtime_config.runtime_config", rc_store),
                    mock.patch("app.services.slicing.profiles.runtime_config", rc_store),
                    mock.patch.object(v1_router_mod, "runtime_config", rc_store),
                    mock.patch.object(slice_router_mod, "runtime_config", rc_store),
                    mock.patch.object(commerce_router_mod, "runtime_config", rc_store),
                    mock.patch.object(commerce_router_mod, "order_store", o_store),
                    mock.patch("app.services.slicing.profiles.profile_manager", pm),
                    mock.patch("app.services.slicing.slicer.profile_manager", pm),
                    mock.patch.object(v1_router_mod, "profile_manager", pm),
                    mock.patch.object(slice_router_mod, "profile_manager", pm),
                    mock.patch.object(commerce_router_mod, "profile_manager", pm),
                    mock.patch("app.services.slicing.slicer.load_3mf_profile", side_effect=pm.get_profile),
                    mock.patch.object(v1_router_mod, "load_3mf_profile", side_effect=pm.get_profile),
                    mock.patch.object(slice_router_mod, "load_3mf_profile", side_effect=pm.get_profile),
                    mock.patch.object(commerce_router_mod, "load_3mf_profile", side_effect=pm.get_profile),
                    mock.patch.object(settings, "mock_slicer", True),
                    mock.patch.object(settings, "gcode_dir", str(gcodes_dir)),
                    mock.patch.object(settings, "upload_dir", str(uploads_dir)),
                    mock.patch.object(slice_router_mod, "SOURCE_MODELS_DIR", source_models_dir),
                    mock.patch.object(admin_router_mod, "SOURCE_MODELS_DIR", source_models_dir),
                ):
                    stack.enter_context(cm)

                slice_router_mod._slice_ip_history.clear()
                printer_registry.reload()
                client = TestClient(backend_app)

                # ── 1. /api/v1/site-config 驗證 ──
                sc = client.get("/api/v1/site-config")
                self.assertEqual(sc.status_code, 200, sc.text)
                body = sc.json()
                self.assertEqual(body["slicer"]["material_display_name"], "霧面質感 PLA（商店預設）")
                self.assertIn("printers", body)
                printers_pub = body["printers"]
                # 回傳全部機台並附帶 enabled 狀態，不洩漏敏感連線資訊
                self.assertEqual([p["id"] for p in printers_pub], ["ender3_ke", "bambu_a1m", "disabled_unit"])
                self.assertEqual([p["enabled"] for p in printers_pub], [True, True, False])

                bambu_pub = next(p for p in printers_pub if p["id"] == "bambu_a1m")
                self.assertEqual(bambu_pub["driver"], "bambu_bridge")
                self.assertEqual(bambu_pub["profile_id"], "a1m_pla")
                self.assertEqual(bambu_pub["material_label"], "Bambu PLA Matte 炭黑")
                self.assertEqual(bambu_pub["build_volume"], {"x": 180.0, "y": 180.0, "z": 180.0})
                self.assertEqual(bambu_pub["nozzle_target"], 220.0)
                # 嚴格檢查不可洩漏任何敏感連線資訊
                for forbidden in ("host", "api_key", "webcam_stream_url", "cf_access_client_secret", "driver_options"):
                    self.assertNotIn(forbidden, bambu_pub)

                # ── 2. /api/v1/slice-estimate 多機台與安全校驗 ──
                stl_bytes = _make_minimal_binary_stl(20.0)
                web_headers = {"X-CloudPrint-Client": "1"}

                # 2a. 指定 printer_id=bambu_a1m -> 自動採用 a1m_pla
                r_bambu = client.post(
                    "/api/v1/slice-estimate",
                    headers=web_headers,
                    files={"file": ("cube.stl", stl_bytes, "application/octet-stream")},
                    data={"printer_id": "bambu_a1m"},
                )
                self.assertEqual(r_bambu.status_code, 200, r_bambu.text)
                d_bambu = r_bambu.json()
                self.assertEqual(d_bambu["printer_id"], "bambu_a1m")
                self.assertEqual(d_bambu["profile_id"], "a1m_pla")
                self.assertEqual(d_bambu["nozzle_target"], 220.0)

                # 2b. 僅指定 profile_id=a1m_pla（已綁定啟用機台）-> 放行並解析為 bambu_a1m
                r_prof = client.post(
                    "/api/v1/slice-estimate",
                    headers=web_headers,
                    files={"file": ("cube.stl", stl_bytes, "application/octet-stream")},
                    data={"profile_id": "a1m_pla"},
                )
                self.assertEqual(r_prof.status_code, 200, r_prof.text)
                self.assertEqual(r_prof.json()["profile_id"], "a1m_pla")
                self.assertEqual(r_prof.json()["printer_id"], "bambu_a1m")

                # 2c. 停用機台必須拒絕 (400)
                r_disabled = client.post(
                    "/api/v1/slice-estimate",
                    headers=web_headers,
                    files={"file": ("cube.stl", stl_bytes, "application/octet-stream")},
                    data={"printer_id": "disabled_unit"},
                )
                self.assertEqual(r_disabled.status_code, 400)
                self.assertEqual(r_disabled.json()["detail"]["error"], "PRINTER_DISABLED")

                # 2d. 不存在的機台必須回 404
                r_missing = client.post(
                    "/api/v1/slice-estimate",
                    headers=web_headers,
                    files={"file": ("cube.stl", stl_bytes, "application/octet-stream")},
                    data={"printer_id": "nonexistent_printer"},
                )
                self.assertEqual(r_missing.status_code, 404)

                # 2e. 未啟用且未綁定至任何啟用機台的 profile_id 必須拒絕 (400)
                r_unbound = client.post(
                    "/api/v1/slice-estimate",
                    headers=web_headers,
                    files={"file": ("cube.stl", stl_bytes, "application/octet-stream")},
                    data={"profile_id": "orphan_abs"},
                )
                self.assertEqual(r_unbound.status_code, 400)
                self.assertEqual(r_unbound.json()["detail"]["error"], "PROFILE_NOT_ALLOWED")

                # ── 3. /api/v1/commerce/checkout 帶入 printer_id / profile_id ──
                r_checkout = client.post(
                    "/api/v1/commerce/checkout",
                    headers=web_headers,
                    json={
                        "gcode_filename": d_bambu["gcode_filename"],
                        "customer_name": "Bambu 測試員",
                        "customer_phone": "0912345678",
                        "shipping_store_id": "123456",
                        "shipping_store_name": "7-ELEVEN 測試門市",
                        "printer_id": "bambu_a1m",
                        "profile_id": "a1m_pla",
                    },
                )
                self.assertEqual(r_checkout.status_code, 200, r_checkout.text)
                co = r_checkout.json()
                self.assertEqual(co["printer_id"], "bambu_a1m")
                saved_order = o_store.get(co["order_id"])
                self.assertIsNotNone(saved_order)
                assert saved_order is not None
                self.assertEqual(saved_order["printer_id"], "bambu_a1m")
                self.assertEqual(saved_order["profile_id"], "a1m_pla")

    def test_multislot_3mf_parsing_slot_extraction_and_checkout(self) -> None:
        from app.services.slicing.profiles import _parse_3mf_bytes, select_filament_slot_in_cfg
        from orca.profiles import parse_3mf_profile_bytes as orca_parse_3mf
        from orca.profiles import select_filament_slot_in_cfg as orca_select_slot

        proj_cfg = {
            "printer_settings_id": "Bambu A1 mini",
            "print_settings_id": "0.20mm Standard @Bambu A1 mini",
            "filament_settings_id": [
                "Wellshow PETG Matte @Bambu A1 mini",
                "Pancolour PLA-600 Matte @Bambu A1 mini",
                "Pancolour PETG @Bambu A1 mini",
                "Wellshow PLA Matte @Bambu A1 mini",
            ],
            "filament_type": ["PETG", "PLA", "PETG", "PLA"],
            "filament_colour": ["#E0B8CD", "#00C1AE", "#F4E2C1", "#ED1C24"],
            "filament_vendor": ["Wellshow", "Pancolour", "Pancolour", "Wellshow"],
            "filament_density": ["1.27", "1.24", "1.27", "1.32"],
            "filament_flow_ratio": ["0.93", "0.98", "0.98", "1.03"],
            "filament_self_index": ["1", "2", "3", "4"],
            "layer_height": "0.2",
            "sparse_infill_density": "15%",
            "nozzle_diameter": ["0.4"],
            "curr_bed_type": "Textured PEI Plate",
            "nozzle_temperature": ["240", "200", "250", "220"],
            "nozzle_temperature_initial_layer": ["245", "205", "255", "220"],
            "hot_plate_temp": ["75", "60", "70", "60"],
            "hot_plate_temp_initial_layer": ["80", "60", "70", "60"],
            "textured_plate_temp": ["80", "65", "70", "65"],
            "textured_plate_temp_initial_layer": ["80", "65", "70", "65"],
            "printable_area": ["0x0", "180x0", "180x180", "0x180"],
            "head_wrap_detect_zone": ["156x152", "180x152", "180x180", "156x180"],
            "printable_height": "180",
            "enable_prime_tower": "1",
        }
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("Metadata/project_settings.config", json.dumps(proj_cfg).encode("utf-8"))
        multi_3mf = buf.getvalue()

        # 1. 驗證後端與 Orca 解析出完整 4 槽且熱床溫度正確對應 Textured PEI Plate
        prof = _parse_3mf_bytes(multi_3mf, "a1m_4slot", Path("a1m_4slot.3mf"))
        self.assertEqual(len(prof.filament_slots), 4)
        self.assertEqual(prof.filament_slots[0]["filament_type"], "PETG")
        self.assertEqual(prof.filament_slots[0]["nozzle_target"], 245.0)
        self.assertEqual(prof.filament_slots[0]["bed_target"], 80.0)
        self.assertEqual(prof.filament_slots[1]["filament_type"], "PLA")
        self.assertEqual(prof.filament_slots[1]["nozzle_target"], 205.0)
        self.assertEqual(prof.filament_slots[1]["bed_target"], 65.0)
        self.assertEqual(prof.filament_slots[2]["nozzle_target"], 255.0)
        self.assertEqual(prof.filament_slots[3]["filament_color"], "#ED1C24")

        # 2. 驗證抽槽後僅耗材陣列縮為目標槽，機台 4 點座標陣列完好保留
        for fn in (select_filament_slot_in_cfg, orca_select_slot):
            slot1_cfg = json.loads(fn(prof.cli_settings_json, 1).decode("utf-8"))
            self.assertEqual(slot1_cfg["filament_type"], ["PLA"])
            self.assertEqual(slot1_cfg["nozzle_temperature_initial_layer"], ["205"])
            self.assertEqual(slot1_cfg["textured_plate_temp_initial_layer"], ["65"])
            self.assertEqual(slot1_cfg["filament_flow_ratio"], ["0.98"])
            self.assertEqual(slot1_cfg["filament_self_index"], ["1"])
            self.assertEqual(slot1_cfg["enable_prime_tower"], "0")
            self.assertEqual(len(slot1_cfg["printable_area"]), 4)
            self.assertEqual(len(slot1_cfg["head_wrap_detect_zone"]), 4)

        orca_prof = orca_parse_3mf(multi_3mf, "a1m_4slot", "a1m_4slot.3mf", source="uploaded", deletable=True)
        self.assertEqual(len(orca_prof["filament_slots"]), 4)
        self.assertEqual(orca_prof["filament_slots"][1]["bed_target"], 65.0)

        # 3. 端到端測試 /site-config（自訂名稱與隱藏槽）、/slice-estimate（分槽快取與溫度）、/checkout（落盤 ams_slot）
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            rc_file = tmp / "runtime_config.json"
            orders_file = tmp / "orders.json"
            profiles_dir = tmp / "profiles"
            gcodes_dir = tmp / "gcodes"
            uploads_dir = tmp / "uploads"
            source_models_dir = tmp / "source_models"
            for d in (profiles_dir, gcodes_dir, uploads_dir, source_models_dir):
                d.mkdir(parents=True, exist_ok=True)

            (profiles_dir / "a1m_4slot.3mf").write_bytes(multi_3mf)
            rc_store = RuntimeConfigStore(file_path=rc_file)
            rc_store.set_active_profile_id("a1m_4slot")
            rc_store.upsert_printer(
                {
                    "id": "bambu_a1m",
                    "name": "Bambu A1 Mini",
                    "driver": "bambu_bridge",
                    "host": "https://bambu.quantumiceball.com",
                    "enabled": True,
                    "is_default": True,
                    "profile_ids": ["a1m_4slot"],
                    "driver_options": {
                        "bambu_ip": "192.168.0.100",
                        "bambu_serial": "0300CA5B2000084",
                        "use_ams": "true",
                        "ams_slot": "0",
                        "slot_label_1": "薄荷綠 PLA",
                        "slot_hidden_2": "true",
                    },
                },
                is_create=True,
            )

            with mock.patch("app.services.orders.store.ORDERS_FILE", orders_file):
                o_store = LocalOrderStore()

            test_pm = ProfileManager()
            with ExitStack() as stack:
                stack.enter_context(mock.patch.object(settings, "custom_profiles_dir", str(profiles_dir)))
                stack.enter_context(mock.patch.object(settings, "upload_dir", str(uploads_dir)))
                stack.enter_context(mock.patch.object(settings, "gcode_dir", str(gcodes_dir)))
                stack.enter_context(mock.patch.object(slice_router_mod, "SOURCE_MODELS_DIR", source_models_dir))
                stack.enter_context(mock.patch.object(admin_router_mod, "SOURCE_MODELS_DIR", source_models_dir))
                stack.enter_context(mock.patch.object(settings, "mock_slicer", True))
                stack.enter_context(mock.patch.object(settings, "remote_slicer_url", ""))
                stack.enter_context(mock.patch.object(settings, "r2_public_domain", ""))
                stack.enter_context(mock.patch("app.services.core.runtime_config.runtime_config", rc_store))
                stack.enter_context(mock.patch("app.services.slicing.profiles.runtime_config", rc_store))
                stack.enter_context(mock.patch("app.services.slicing.slicer.runtime_config", rc_store))
                stack.enter_context(mock.patch("app.api.v1.router.runtime_config", rc_store))
                stack.enter_context(mock.patch("app.api.v1.slice.runtime_config", rc_store))
                stack.enter_context(mock.patch("app.commerce.router.runtime_config", rc_store))
                stack.enter_context(mock.patch("app.services.slicing.profiles.profile_manager", test_pm))
                stack.enter_context(mock.patch("app.services.slicing.slicer.profile_manager", test_pm))
                stack.enter_context(mock.patch("app.api.v1.slice.profile_manager", test_pm))
                stack.enter_context(mock.patch("app.commerce.router.profile_manager", test_pm))
                stack.enter_context(mock.patch("app.api.v1.router.load_3mf_profile", test_pm.get_profile))
                stack.enter_context(mock.patch("app.api.v1.slice.load_3mf_profile", test_pm.get_profile))
                stack.enter_context(mock.patch("app.services.slicing.slicer.load_3mf_profile", test_pm.get_profile))
                stack.enter_context(mock.patch("app.commerce.router.load_3mf_profile", test_pm.get_profile))
                stack.enter_context(mock.patch("app.commerce.router.order_store", o_store))
                stack.enter_context(mock.patch("app.api.v1.slice._slice_ip_history", {}))
                printer_registry.reload()

                client = TestClient(backend_app)
                web_headers = {"X-CloudPrint-Client": "1"}

                cfg_resp = client.get("/api/v1/site-config")
                self.assertEqual(cfg_resp.status_code, 200)
                p0 = cfg_resp.json()["printers"][0]
                visible_slots = p0["filament_slots"]
                self.assertEqual([s["slot"] for s in visible_slots], [0, 1, 3])
                self.assertEqual(visible_slots[1]["display_name"], "薄荷綠 PLA")

                stl_bytes = _make_minimal_binary_stl(20.0)
                r0 = client.post(
                    "/api/v1/slice-estimate",
                    headers=web_headers,
                    files={"file": ("cube.stl", stl_bytes, "application/octet-stream")},
                    data={"printer_id": "bambu_a1m", "filament_slot": "0"},
                )
                r1 = client.post(
                    "/api/v1/slice-estimate",
                    headers=web_headers,
                    files={"file": ("cube.stl", stl_bytes, "application/octet-stream")},
                    data={"printer_id": "bambu_a1m", "filament_slot": "1"},
                )
                r_bad = client.post(
                    "/api/v1/slice-estimate",
                    headers=web_headers,
                    files={"file": ("cube.stl", stl_bytes, "application/octet-stream")},
                    data={"printer_id": "bambu_a1m", "filament_slot": "9"},
                )
                self.assertEqual(r0.status_code, 200, r0.text)
                self.assertEqual(r1.status_code, 200, r1.text)
                self.assertEqual(r_bad.status_code, 422)
                d0, d1 = r0.json(), r1.json()
                self.assertNotEqual(d0["job_id"], d1["job_id"])
                self.assertEqual(d0["nozzle_target"], 245.0)
                self.assertEqual(d0["bed_target"], 80.0)
                self.assertEqual(d1["nozzle_target"], 205.0)
                self.assertEqual(d1["bed_target"], 65.0)
                self.assertEqual(d1["filament_slot"], 1)

                r_co = client.post(
                    "/api/v1/commerce/checkout",
                    headers=web_headers,
                    json={
                        "gcode_filename": d1["gcode_filename"],
                        "customer_name": "多槽測試員",
                        "customer_phone": "0912345678",
                        "shipping_store_id": "123456",
                        "shipping_store_name": "7-ELEVEN 測試門市",
                        "printer_id": "bambu_a1m",
                        "profile_id": "a1m_4slot",
                        "filament_slot": 1,
                    },
                )
                self.assertEqual(r_co.status_code, 200, r_co.text)
                saved = o_store.get(r_co.json()["order_id"])
                self.assertIsNotNone(saved)
                assert saved is not None
                self.assertEqual(saved["ams_slot"], 1)
                self.assertEqual(saved["filament_slot_label"], "A2")
                self.assertEqual(saved["filament_color"], "#00C1AE")
                self.assertEqual(saved["filament_display_name"], "薄荷綠 PLA")
                self.assertEqual(saved["nozzle_target"], 205.0)
                self.assertEqual(saved["bed_target"], 65.0)


class TestSourceModelArchiveAndAdminDownload(unittest.TestCase):
    """驗證原始上傳模型存檔、結帳落盤、停用機台攔截與管理員單檔/ZIP 下載。"""

    def test_slice_checkout_and_admin_source_model_download(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            rc_file = tmp / "runtime_config.json"
            orders_file = tmp / "orders.json"
            profiles_dir = tmp / "profiles"
            gcodes_dir = tmp / "gcodes"
            uploads_dir = tmp / "uploads"
            source_models_dir = tmp / "source_models"
            fulfillment_dir = tmp / "fulfillment"
            for d in (profiles_dir, gcodes_dir, uploads_dir, source_models_dir, fulfillment_dir):
                d.mkdir(parents=True, exist_ok=True)

            (profiles_dir / "ke_pla.3mf").write_bytes(
                _make_valid_profile_3mf(
                    machine_name="Ender-3 V3 KE",
                    filament_name="Generic PLA",
                )
            )
            rc_store = RuntimeConfigStore(file_path=rc_file)
            rc_store.set_active_profile_id("ke_pla")
            rc_store.upsert_printer(
                {
                    "id": "ender3_ke",
                    "name": "Ender-3 V3 KE",
                    "driver": "moonraker",
                    "host": "http://192.168.0.156:7125",
                    "enabled": True,
                    "is_default": True,
                    "profile_ids": ["ke_pla"],
                },
                is_create=True,
            )
            rc_store.upsert_printer(
                {
                    "id": "disabled_unit",
                    "name": "維修中機台",
                    "driver": "manual",
                    "enabled": False,
                    "profile_ids": ["ke_pla"],
                },
                is_create=True,
            )

            with mock.patch("app.services.orders.store.ORDERS_FILE", orders_file):
                o_store = LocalOrderStore()

            pm = ProfileManager()
            with ExitStack() as stack:
                for cm in (
                    mock.patch.object(settings, "custom_profiles_dir", str(profiles_dir)),
                    mock.patch.object(settings, "gcode_dir", str(gcodes_dir)),
                    mock.patch.object(settings, "upload_dir", str(uploads_dir)),
                    mock.patch.object(settings, "mock_slicer", True),
                    mock.patch.object(settings, "admin_token", "test-admin-secret"),
                    mock.patch.object(settings, "r2_public_domain", ""),
                    mock.patch.object(slice_router_mod, "SOURCE_MODELS_DIR", source_models_dir),
                    mock.patch.object(admin_router_mod, "SOURCE_MODELS_DIR", source_models_dir),
                    mock.patch.object(admin_router_mod, "FULFILLMENT_DIR", fulfillment_dir),
                    mock.patch("app.services.core.runtime_config.runtime_config", rc_store),
                    mock.patch("app.services.slicing.profiles.runtime_config", rc_store),
                    mock.patch.object(v1_router_mod, "runtime_config", rc_store),
                    mock.patch.object(slice_router_mod, "runtime_config", rc_store),
                    mock.patch.object(commerce_router_mod, "runtime_config", rc_store),
                    mock.patch("app.services.slicing.profiles.profile_manager", pm),
                    mock.patch("app.services.slicing.slicer.profile_manager", pm),
                    mock.patch.object(v1_router_mod, "profile_manager", pm),
                    mock.patch.object(slice_router_mod, "profile_manager", pm),
                    mock.patch.object(commerce_router_mod, "profile_manager", pm),
                    mock.patch("app.services.slicing.slicer.load_3mf_profile", side_effect=pm.get_profile),
                    mock.patch.object(v1_router_mod, "load_3mf_profile", side_effect=pm.get_profile),
                    mock.patch.object(slice_router_mod, "load_3mf_profile", side_effect=pm.get_profile),
                    mock.patch.object(commerce_router_mod, "load_3mf_profile", side_effect=pm.get_profile),
                    mock.patch.object(commerce_router_mod, "order_store", o_store),
                    mock.patch.object(admin_router_mod, "order_store", o_store),
                    mock.patch.object(slice_router_mod, "_slice_ip_history", {}),
                ):
                    stack.enter_context(cm)

                printer_registry.reload()
                client = TestClient(backend_app)
                web_headers = {"X-CloudPrint-Client": "1"}
                admin_headers = {"Authorization": "Bearer test-admin-secret"}

                # (a) /slice-estimate 保存原始未縮放 STL 到 SOURCE_MODELS_DIR 並回傳 source_models
                stl_a = _make_minimal_binary_stl(18.0)
                expected_hash_a = hashlib.sha256(stl_a).hexdigest()[:16]
                r_single = client.post(
                    "/api/v1/slice-estimate",
                    headers=web_headers,
                    files={"file": ("my_part.stl", stl_a, "application/octet-stream")},
                    data={"scale": "150", "printer_id": "ender3_ke"},
                )
                self.assertEqual(r_single.status_code, 200, r_single.text)
                d_single = r_single.json()
                self.assertEqual(
                    d_single["source_models"],
                    [
                        {
                            "key": f"{expected_hash_a}.stl",
                            "r2_key": f"models/{expected_hash_a}.stl",
                            "filename": "my_part.stl",
                        }
                    ],
                )
                archived_a = source_models_dir / f"{expected_hash_a}.stl"
                self.assertTrue(archived_a.is_file())
                self.assertEqual(archived_a.read_bytes(), stl_a)

                # (b) /commerce/checkout 拒絕停用列印機並寫入 source_models（含過濾惡意欄位）
                r_disabled_co = client.post(
                    "/api/v1/commerce/checkout",
                    headers=web_headers,
                    json={
                        "gcode_filename": d_single["gcode_filename"],
                        "customer_name": "停用測試",
                        "customer_phone": "0912345678",
                        "shipping_store_id": "123456",
                        "printer_id": "disabled_unit",
                    },
                )
                self.assertEqual(r_disabled_co.status_code, 400, r_disabled_co.text)

                r_co = client.post(
                    "/api/v1/commerce/checkout",
                    headers=web_headers,
                    json={
                        "gcode_filename": d_single["gcode_filename"],
                        "customer_name": "模型測試員",
                        "customer_phone": "0912345678",
                        "shipping_store_id": "123456",
                        "printer_id": "ender3_ke",
                        "source_models": d_single["source_models"] + [{"key": "../etc/passwd", "filename": "bad"}],
                    },
                )
                self.assertEqual(r_co.status_code, 200, r_co.text)
                oid_single = r_co.json()["order_id"]
                saved_single = o_store.get(oid_single)
                self.assertIsNotNone(saved_single)
                assert saved_single is not None
                self.assertEqual(saved_single["source_models"], d_single["source_models"])

                # (c) 管理員端點權限驗證 + 單檔下載 + 多檔（含重複檔名去重）ZIP 下載
                r_unauth = client.get(f"/api/v1/admin/orders/{oid_single}/source-model")
                self.assertEqual(r_unauth.status_code, 401)

                r_dl_single = client.get(
                    f"/api/v1/admin/orders/{oid_single}/source-model",
                    headers=admin_headers,
                )
                self.assertEqual(r_dl_single.status_code, 200, r_dl_single.text)
                self.assertEqual(r_dl_single.content, stl_a)
                self.assertIn("attachment;", r_dl_single.headers.get("content-disposition", ""))
                self.assertIn("my_part.stl", r_dl_single.headers.get("content-disposition", ""))

                # 多檔切片與 ZIP 下載（測試檔名碰撞自動加上 _2 後綴）
                stl_b = _make_minimal_binary_stl(24.0)
                r_multi = client.post(
                    "/api/v1/slice-estimate",
                    headers=web_headers,
                    files=[
                        ("files", ("same.stl", stl_a, "application/octet-stream")),
                        ("files", ("same.stl", stl_b, "application/octet-stream")),
                    ],
                    data={"printer_id": "ender3_ke"},
                )
                self.assertEqual(r_multi.status_code, 200, r_multi.text)
                d_multi = r_multi.json()
                self.assertEqual(len(d_multi["source_models"]), 2)

                r_co_multi = client.post(
                    "/api/v1/commerce/checkout",
                    headers=web_headers,
                    json={
                        "gcode_filename": d_multi["gcode_filename"],
                        "customer_name": "多檔測試員",
                        "customer_phone": "0912345678",
                        "shipping_store_id": "123456",
                        "printer_id": "ender3_ke",
                        "source_models": d_multi["source_models"],
                    },
                )
                self.assertEqual(r_co_multi.status_code, 200, r_co_multi.text)
                oid_multi = r_co_multi.json()["order_id"]

                r_dl_multi = client.get(
                    f"/api/v1/admin/orders/{oid_multi}/source-model",
                    headers=admin_headers,
                )
                self.assertEqual(r_dl_multi.status_code, 200, r_dl_multi.text)
                self.assertEqual(r_dl_multi.headers.get("content-type"), "application/zip")
                self.assertIn(f"{oid_multi}_models.zip", r_dl_multi.headers.get("content-disposition", ""))

                with zipfile.ZipFile(io.BytesIO(r_dl_multi.content), "r") as zf:
                    names = zf.namelist()
                    self.assertEqual(sorted(names), ["same.stl", "same_2.stl"])
                    self.assertEqual({zf.read(n) for n in names}, {stl_a, stl_b})


class TestMaterialFirstAutoDispatch(unittest.TestCase):
    """驗證公開材質目錄去重、即時機台閒置摘要與依尺寸／負載自動派工選機。"""

    def test_fleet_status_material_dedup_size_and_idle_dispatch(self) -> None:
        from app.services.printer import selector as selector_mod

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            profiles_dir = root / "profiles"
            gcodes_dir = root / "gcodes"
            uploads_dir = root / "uploads"
            source_models_dir = root / "source_models"
            profiles_dir.mkdir()
            gcodes_dir.mkdir()
            uploads_dir.mkdir()
            source_models_dir.mkdir()

            rc_store = RuntimeConfigStore(root / "runtime_config.json")
            o_store = LocalOrderStore()
            o_store._orders = {}
            o_store._tokens = {}
            o_store._save = lambda: None  # type: ignore[method-assign]

            # 兩台不同熱床尺寸的機台共用同一材質（PLA 霧面黑 #222222），另加一台停用機台
            (profiles_dir / "big_black.3mf").write_bytes(
                _make_valid_profile_3mf(
                    machine_name="Big Printer",
                    filament_name="Matte PLA Black",
                    filament_type="PLA",
                    filament_color="#222222",
                    bed_x=220,
                    bed_y=220,
                    bed_z=240,
                )
            )
            (profiles_dir / "small_black.3mf").write_bytes(
                _make_valid_profile_3mf(
                    machine_name="Small Printer",
                    filament_name="Matte PLA Black",
                    filament_type="PLA",
                    filament_color="#222222",
                    bed_x=180,
                    bed_y=180,
                    bed_z=180,
                )
            )
            (profiles_dir / "disabled_red.3mf").write_bytes(
                _make_valid_profile_3mf(
                    machine_name="Offline Printer",
                    filament_name="Red ABS",
                    filament_type="ABS",
                    filament_color="#FF0000",
                    bed_x=250,
                    bed_y=250,
                    bed_z=250,
                )
            )

            rc_store.set_active_profile_id("big_black")
            rc_store.upsert_printer(
                {
                    "id": "printer_big",
                    "name": "Big Brand X",
                    "driver": "moonraker",
                    "host": "http://192.168.0.156:7125",
                    "material_label": "霧面黑 PLA",
                    "profile_ids": ["big_black"],
                    "is_default": True,
                },
                is_create=True,
            )
            rc_store.upsert_printer(
                {
                    "id": "printer_small",
                    "name": "Small Brand Y",
                    "driver": "bambu_bridge",
                    "host": "https://bambu.example.com",
                    "material_label": "霧面黑 PLA",
                    "profile_ids": ["small_black"],
                    "camera_flip_vertical": False,
                    "camera_mirror_horizontal": True,
                },
                is_create=True,
            )
            rc_store.upsert_printer(
                {
                    "id": "printer_off",
                    "name": "Offline Brand Z",
                    "driver": "manual",
                    "enabled": False,
                    "material_label": "紅色 ABS",
                    "profile_ids": ["disabled_red"],
                },
                is_create=True,
            )

            pm = ProfileManager()

            with ExitStack() as stack:
                for cm in (
                    mock.patch.object(settings, "custom_profiles_dir", str(profiles_dir)),
                    mock.patch("app.services.core.runtime_config.runtime_config", rc_store),
                    mock.patch("app.services.slicing.profiles.runtime_config", rc_store),
                    mock.patch.object(v1_router_mod, "runtime_config", rc_store),
                    mock.patch.object(slice_router_mod, "runtime_config", rc_store),
                    mock.patch.object(selector_mod, "order_store", o_store),
                    mock.patch("app.services.slicing.profiles.profile_manager", pm),
                    mock.patch("app.services.slicing.slicer.profile_manager", pm),
                    mock.patch.object(v1_router_mod, "profile_manager", pm),
                    mock.patch.object(slice_router_mod, "profile_manager", pm),
                    mock.patch("app.services.slicing.slicer.load_3mf_profile", side_effect=pm.get_profile),
                    mock.patch.object(v1_router_mod, "load_3mf_profile", side_effect=pm.get_profile),
                    mock.patch.object(slice_router_mod, "load_3mf_profile", side_effect=pm.get_profile),
                    mock.patch.object(settings, "mock_slicer", True),
                    mock.patch.object(settings, "gcode_dir", str(gcodes_dir)),
                    mock.patch.object(settings, "upload_dir", str(uploads_dir)),
                    mock.patch.object(slice_router_mod, "SOURCE_MODELS_DIR", source_models_dir),
                ):
                    stack.enter_context(cm)

                slice_router_mod._slice_ip_history.clear()
                printer_registry.reload()
                client = TestClient(backend_app)
                web_headers = {"X-CloudPrint-Client": "1"}

                # 1. /api/v1/site-config：兩台相同材質合併為 1 筆 material、排除停用機台、不揭露機台名稱
                sc = client.get("/api/v1/site-config")
                self.assertEqual(sc.status_code, 200, sc.text)
                body = sc.json()
                self.assertEqual(
                    body["fleet_status"],
                    {"total_enabled": 2, "idle_count": 2, "busy_count": 0, "queued_orders": 0},
                )
                mats = body["materials"]
                self.assertEqual(len(mats), 1)
                mat = mats[0]
                self.assertEqual(mat["label"], "霧面黑 PLA")
                self.assertEqual(mat["printer_count"], 2)
                self.assertEqual(mat["idle_count"], 2)
                self.assertEqual(mat["max_build_volume"], {"x": 220.0, "y": 220.0, "z": 240.0})
                for cand in mat["candidates"]:
                    self.assertNotIn("name", cand)
                mat_key = mat["key"]

                # 2. 兩台皆閒置時：小模型 (20mm) 優先分配至貼合尺寸的 180mm 機台（保留 220mm 給大件）
                stl_small = _make_minimal_binary_stl(20.0)
                r1 = client.post(
                    "/api/v1/slice-estimate",
                    headers=web_headers,
                    files={"file": ("small.stl", stl_small, "application/octet-stream")},
                    data={"material_key": mat_key},
                )
                self.assertEqual(r1.status_code, 200, r1.text)
                self.assertEqual(r1.json()["printer_id"], "printer_small")

                # 3. 大模型 (200mm) 超出 180mm：自動分配至 220mm 機台
                stl_big = _make_minimal_binary_stl(200.0)
                r2 = client.post(
                    "/api/v1/slice-estimate",
                    headers=web_headers,
                    files={"file": ("big.stl", stl_big, "application/octet-stream")},
                    data={"material_key": mat_key},
                )
                self.assertEqual(r2.status_code, 200, r2.text)
                self.assertEqual(r2.json()["printer_id"], "printer_big")

                # 4. 當 180mm 機台開始忙碌（有 printing 訂單）：小模型自動改派給閒置的 220mm 機台
                o_store.create({
                    "id": "CP-BUSY-1",
                    "orderId": "CP-BUSY-1",
                    "status": "printing",
                    "printer_id": "printer_small",
                })
                sc2 = client.get("/api/v1/site-config").json()
                self.assertEqual(sc2["fleet_status"]["idle_count"], 1)
                self.assertEqual(sc2["fleet_status"]["busy_count"], 1)

                r3 = client.post(
                    "/api/v1/slice-estimate",
                    headers=web_headers,
                    files={"file": ("small2.stl", stl_small, "application/octet-stream")},
                    data={"material_key": mat_key},
                )
                self.assertEqual(r3.status_code, 200, r3.text)
                self.assertEqual(r3.json()["printer_id"], "printer_big")

                # 5. 超過該材質所有候選機台上限 (260mm > 220mm) -> 422 MODEL_OVERSIZE
                stl_huge = _make_minimal_binary_stl(260.0)
                r_over = client.post(
                    "/api/v1/slice-estimate",
                    headers=web_headers,
                    files={"file": ("huge.stl", stl_huge, "application/octet-stream")},
                    data={"material_key": mat_key},
                )
                self.assertEqual(r_over.status_code, 422, r_over.text)
                self.assertEqual(r_over.json()["detail"]["error"], "MODEL_OVERSIZE")

                # 6. 無效材質代號 -> 400 MATERIAL_NOT_AVAILABLE
                r_bad = client.post(
                    "/api/v1/slice-estimate",
                    headers=web_headers,
                    files={"file": ("small3.stl", stl_small, "application/octet-stream")},
                    data={"material_key": "mat_nonexistent"},
                )
                self.assertEqual(r_bad.status_code, 400, r_bad.text)
                self.assertEqual(r_bad.json()["detail"]["error"], "MATERIAL_NOT_AVAILABLE")

                # 7. 攝影機票券端點（顧客端與管理端）皆回傳該機台獨立的影像翻轉／鏡像設定
                from app.api.v1 import printer as printer_router_mod

                with mock.patch.object(
                    printer_router_mod,
                    "resolve_camera_access_with_order",
                    new=mock.AsyncMock(return_value=(True, "printer_small", "CP-BUSY-1")),
                ):
                    t_cust = client.post(
                        "/api/v1/printer/camera/ticket",
                        headers={"X-Order-Token": "tok-small", "X-CloudPrint-Client": "1"},
                    )
                self.assertEqual(t_cust.status_code, 200, t_cust.text)
                t_cust_body = t_cust.json()
                self.assertEqual(t_cust_body["printer_id"], "printer_small")
                self.assertFalse(t_cust_body["camera_flip_vertical"])
                self.assertTrue(t_cust_body["camera_mirror_horizontal"])

                with mock.patch.object(settings, "admin_token", "test-admin-secret"):
                    t_adm_big = client.post(
                        "/api/v1/admin/printer/camera/ticket?printer_id=printer_big",
                        headers={"Authorization": "Bearer test-admin-secret"},
                    )
                    t_adm_small = client.post(
                        "/api/v1/admin/printer/camera/ticket?printer_id=printer_small",
                        headers={"Authorization": "Bearer test-admin-secret"},
                    )
                self.assertEqual(t_adm_big.status_code, 200, t_adm_big.text)
                self.assertTrue(t_adm_big.json()["camera_flip_vertical"])
                self.assertFalse(t_adm_big.json()["camera_mirror_horizontal"])
                self.assertEqual(t_adm_small.status_code, 200, t_adm_small.text)
                self.assertFalse(t_adm_small.json()["camera_flip_vertical"])
                self.assertTrue(t_adm_small.json()["camera_mirror_horizontal"])


class TestAutoDispatchNext(unittest.TestCase):
    """驗證單機一次性「放行下一單自動開印」API、自動觸發開印、防撞自動解除與列印中防呆。"""

    def test_one_shot_arm_auto_dispatch_and_disarm_safety(self) -> None:
        from app.services.printer import dispatcher as dispatcher_mod
        from app.services.printer.moonraker import PrinterTelemetry

        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            rc_file = tmp / "runtime_config.json"
            orders_file = tmp / "orders.json"
            gcodes_dir = tmp / "gcodes"
            gcodes_dir.mkdir(parents=True, exist_ok=True)

            gcode_name1 = "aabbcc112233.gcode"
            gcode_name2 = "ddeeff445566.gcode"
            (gcodes_dir / gcode_name1).write_text("G28\nM104 S205\nG1 X10 Y10 E1.0\n", encoding="utf-8")
            (gcodes_dir / gcode_name2).write_text("G28\nM104 S205\nG1 X12 Y12 E1.2\n", encoding="utf-8")

            rc_store = RuntimeConfigStore(rc_file)
            o_store = LocalOrderStore()
            o_store._orders = {}
            o_store._tokens = {}
            o_store._save = lambda: None  # type: ignore[method-assign]
            rc_store.upsert_printer(
                {
                    "id": "bambu_auto",
                    "name": "Bambu Auto",
                    "driver": "bambu_bridge",
                    "host": "https://bambu.example.com",
                    "is_default": True,
                },
                is_create=True,
            )

            admin_headers = {
                "Authorization": "Bearer test-admin-secret",
                "X-CloudPrint-Client": "1",
            }
            fake_state = {"state": PrinterState.STANDBY}
            dispatched_orders: list[str] = []

            async def fake_telemetry():
                return PrinterTelemetry(state=fake_state["state"], is_connected=True)

            async def fake_dispatch_artifact(_path, *, order):
                dispatched_orders.append(order.get("id") or order.get("orderId"))
                return True

            with ExitStack() as stack:
                for cm in (
                    mock.patch.object(settings, "admin_token", "test-admin-secret"),
                    mock.patch.object(settings, "gcode_dir", str(gcodes_dir)),
                    mock.patch("app.services.core.runtime_config.runtime_config", rc_store),
                    mock.patch.object(admin_router_mod, "runtime_config", rc_store),
                    mock.patch.object(admin_router_mod, "order_store", o_store),
                    mock.patch.object(dispatcher_mod, "runtime_config", rc_store),
                    mock.patch.object(dispatcher_mod, "order_store", o_store),
                ):
                    stack.enter_context(cm)

                printer_registry.reload()
                drv = printer_registry.get("bambu_auto")
                assert drv is not None
                drv.get_telemetry = fake_telemetry  # type: ignore[method-assign]
                drv.dispatch_artifact = fake_dispatch_artifact  # type: ignore[method-assign]

                client = TestClient(backend_app)

                # 1. 列印中不可開啟放行 -> 409
                fake_state["state"] = PrinterState.PRINTING
                r_busy = client.post(
                    "/api/v1/admin/printers/bambu_auto/auto-dispatch-next",
                    headers=admin_headers,
                    json={"enabled": True},
                )
                self.assertEqual(r_busy.status_code, 409, r_busy.text)
                self.assertFalse(drv.config.auto_dispatch_next)

                # 2. 待機空床且佇列為空 -> 成功開啟待命放行並持久化
                fake_state["state"] = PrinterState.STANDBY
                r_arm = client.post(
                    "/api/v1/admin/printers/bambu_auto/auto-dispatch-next",
                    headers=admin_headers,
                    json={"enabled": True},
                )
                self.assertEqual(r_arm.status_code, 200, r_arm.text)
                self.assertTrue(r_arm.json()["auto_dispatch_next"])
                self.assertFalse(r_arm.json()["dispatched_immediately"])
                self.assertTrue(drv.config.auto_dispatch_next)
                self.assertTrue(rc_store.get_printer("bambu_auto")["auto_dispatch_next"])

                # 3. 第一筆新單入列 -> 自動開印並立即解除放行（一次性安全機制）
                o_store.create({
                    "id": "CP-AUTO-1",
                    "orderId": "CP-AUTO-1",
                    "status": "queued",
                    "printer_id": "bambu_auto",
                    "gcode_filename": gcode_name1,
                    "filename": gcode_name1,
                })
                triggered1 = asyncio.run(dispatcher_mod.try_auto_dispatch_order("CP-AUTO-1"))
                self.assertTrue(triggered1)
                self.assertEqual(dispatched_orders, ["CP-AUTO-1"])
                self.assertEqual(o_store.get("CP-AUTO-1")["status"], "printing")
                self.assertFalse(drv.config.auto_dispatch_next)
                self.assertFalse(rc_store.get_printer("bambu_auto")["auto_dispatch_next"])

                # 4. 第二筆新單入列 -> 因已自動解除，不會自動開印
                o_store.create({
                    "id": "CP-AUTO-2",
                    "orderId": "CP-AUTO-2",
                    "status": "queued",
                    "printer_id": "bambu_auto",
                    "gcode_filename": gcode_name2,
                    "filename": gcode_name2,
                })
                triggered2 = asyncio.run(dispatcher_mod.try_auto_dispatch_order("CP-AUTO-2"))
                self.assertFalse(triggered2)
                self.assertEqual(o_store.get("CP-AUTO-2")["status"], "queued")

                # 5. 再次點擊放行時因佇列已有 CP-AUTO-2 且機台空閒 -> 立即開印並自動解除
                r_arm_now = client.post(
                    "/api/v1/admin/printers/bambu_auto/auto-dispatch-next",
                    headers=admin_headers,
                    json={"enabled": True, "dispatch_if_queued": True},
                )
                self.assertEqual(r_arm_now.status_code, 200, r_arm_now.text)
                self.assertTrue(r_arm_now.json()["dispatched_immediately"])
                self.assertEqual(r_arm_now.json()["order_id"], "CP-AUTO-2")
                self.assertFalse(r_arm_now.json()["auto_dispatch_next"])
                self.assertEqual(o_store.get("CP-AUTO-2")["status"], "printing")
                self.assertEqual(dispatched_orders, ["CP-AUTO-1", "CP-AUTO-2"])

                # 6. 手動取消待命放行
                r_arm2 = client.post(
                    "/api/v1/admin/printers/bambu_auto/auto-dispatch-next",
                    headers=admin_headers,
                    json={"enabled": True},
                )
                self.assertTrue(r_arm2.json()["auto_dispatch_next"])
                r_disarm = client.post(
                    "/api/v1/admin/printers/bambu_auto/auto-dispatch-next",
                    headers=admin_headers,
                    json={"enabled": False},
                )
                self.assertEqual(r_disarm.status_code, 200, r_disarm.text)
                self.assertFalse(r_disarm.json()["auto_dispatch_next"])
                self.assertFalse(drv.config.auto_dispatch_next)


class TestBambuHeatingAndTimelineStatus(unittest.TestCase):
    """驗證 Bambu 預備／加熱階段不誤跳「正在列印」，同時維持機台忙碌保護與完工偵測安全。"""

    def _load_bambu_mqtt_module(self):
        mod_path = REPO_ROOT / "bambu-bridge" / "bambu_mqtt.py"
        spec = importlib.util.spec_from_file_location("bambu_bridge_bambu_mqtt", mod_path)
        assert spec is not None and spec.loader is not None
        mod = importlib.util.module_from_spec(spec)
        fake_paho = mock.MagicMock()
        fake_mqtt_mod = mock.MagicMock()
        fake_paho.mqtt = mock.MagicMock(client=fake_mqtt_mod)
        injected = {}
        if "paho" not in sys.modules:
            injected["paho"] = fake_paho
            injected["paho.mqtt"] = fake_paho.mqtt
            injected["paho.mqtt.client"] = fake_mqtt_mod
        with mock.patch.dict(sys.modules, injected):
            spec.loader.exec_module(mod)
        return mod

    def test_bambu_mqtt_prepare_idle_and_full_heating_to_layer1_lifecycle(self) -> None:
        mqtt_mod = self._load_bambu_mqtt_module()

        # 1. PREPARE + stg_cur=255 (Bambu 閒置代碼) 不得誤判為 printing
        self.assertEqual(mqtt_mod.map_gcode_state("PREPARE", mc_percent=0, stg_cur=255), "standby")
        self.assertEqual(mqtt_mod.map_gcode_state("PREPARE", mc_percent=0, stg_cur=-1), "standby")
        # 進入真正預備階段（歸位 13 / 熱床預熱 2 / 噴嘴加熱 7）時 state 維持 printing（鎖定機台防撞單）
        self.assertEqual(mqtt_mod.map_gcode_state("PREPARE", mc_percent=0, stg_cur=13), "printing")
        self.assertEqual(mqtt_mod.map_gcode_state("PREPARE", mc_percent=0, stg_cur=2), "printing")

        client = mqtt_mod.BambuMQTTClient(host="192.168.0.100", serial="0300CA5B2000084", access_code="12345678")
        client._connected = True

        # 模擬上一筆任務剛完工（殘留 layer_num=120 / mc_percent=100）
        client.apply_report_payload({
            "print": {
                "gcode_state": "FINISH",
                "stg_cur": 255,
                "mc_percent": 100,
                "layer_num": 120,
                "total_layer_num": 120,
                "subtask_name": "old_job.gcode",
            }
        })
        t_prev = client.get_telemetry()
        self.assertEqual(t_prev["state"], "complete")
        self.assertFalse(t_prev["is_preparing"])

        # 新任務剛下發：進入 PREPARE + 歸位 (stg_cur=13)，尚未開始升溫（目標皆 0）
        # 增量封包尚未帶 layer_num/mc_percent，應自動清除上筆殘留值並標記 is_preparing=True
        client.apply_report_payload({
            "print": {
                "gcode_state": "PREPARE",
                "stg_cur": 13,
                "subtask_name": "new_job.gcode",
                "nozzle_temper": 28.5,
                "nozzle_target_temper": 0,
                "bed_temper": 25.0,
                "bed_target_temper": 0,
            }
        })
        t_prep = client.get_telemetry()
        self.assertEqual(t_prep["state"], "printing")
        self.assertEqual(t_prep["stg_cur"], 13)
        self.assertEqual(t_prep["mc_percent"], 0)
        self.assertEqual(t_prep["layer_num"], 0)
        self.assertTrue(t_prep["is_preparing"])

        # Bambu 轉 RUNNING 並在 140°C 擦噴嘴／自動調平（stg_cur=14, layer_num=0, 即使 nozzle 已達 140/140）
        client.apply_report_payload({
            "print": {
                "gcode_state": "RUNNING",
                "stg_cur": 14,
                "mc_percent": 2,
                "layer_num": 0,
                "total_layer_num": 85,
                "nozzle_temper": 140.0,
                "nozzle_target_temper": 140.0,
                "bed_temper": 65.0,
                "bed_target_temper": 65.0,
            }
        })
        t_wipe = client.get_telemetry()
        self.assertEqual(t_wipe["state"], "printing")
        self.assertTrue(t_wipe["is_preparing"])

        # 噴嘴升溫階段 (stg_cur=7, 170°C / 220°C)
        client.apply_report_payload({
            "print": {
                "stg_cur": 7,
                "nozzle_temper": 170.0,
                "nozzle_target_temper": 220.0,
            }
        })
        t_heat = client.get_telemetry()
        self.assertEqual(t_heat["state"], "printing")
        self.assertTrue(t_heat["is_preparing"])

        # 正式進入第一層開印 (stg_cur=0, layer_num=1, 溫度達標)
        client.apply_report_payload({
            "print": {
                "stg_cur": 0,
                "layer_num": 1,
                "nozzle_temper": 219.8,
                "nozzle_target_temper": 220.0,
            }
        })
        t_layer1 = client.get_telemetry()
        self.assertEqual(t_layer1["state"], "printing")
        self.assertFalse(t_layer1["is_preparing"])

    def test_backend_bambu_driver_and_dispatcher_timeline_status(self) -> None:
        from app.services.printer.camera_auth import is_order_on_printer
        from app.services.printer.dispatcher import resolve_timeline_status, telemetry_to_dict
        from app.services.printer.moonraker import PrinterTelemetry

        cfg = PrinterConfig.from_dict({
            "id": "bambu_a1m",
            "name": "Bambu A1 Mini",
            "driver": "bambu_bridge",
            "host": "https://bambu.example.com",
        })
        drv = BambuBridgePrinterDriver(cfg)

        # (a) 舊版 bambu-bridge 未帶 is_preparing / stg_cur，但帶 gcode_state=PREPARE 或 layer_num=0
        t_old_prep = drv._map_telemetry_payload({
            "is_connected": True,
            "state": "printing",
            "gcode_state": "PREPARE",
            "nozzle_temp": 30.0,
            "nozzle_target": 0.0,
            "bed_temp": 26.0,
            "bed_target": 0.0,
            "mc_percent": 0,
            "layer_num": 0,
            "total_layer_num": 90,
            "subtask_name": "abcdef123456.gcode",
        })
        self.assertEqual(t_old_prep.state, PrinterState.PRINTING)
        self.assertTrue(t_old_prep.is_preparing)
        d_old_prep = telemetry_to_dict(t_old_prep, driver=drv)
        self.assertEqual(d_old_prep["timeline_status"], "heating")
        self.assertTrue(d_old_prep["is_preparing"])

        # 攝影機授權在預熱階段（訂單已派工且機台已載入該單檔案）維持通過，不破壞觀看權限
        order = {"status": "printing", "gcode_filename": "abcdef123456.gcode"}
        self.assertTrue(is_order_on_printer(order, t_old_prep))

        # (b) 新版 bambu-bridge 明確帶入 stg_cur=0, layer_num=1, is_preparing=False → 正式進入 printing
        t_active = drv._map_telemetry_payload({
            "is_connected": True,
            "state": "printing",
            "gcode_state": "RUNNING",
            "stg_cur": 0,
            "is_preparing": False,
            "nozzle_temp": 220.0,
            "nozzle_target": 220.0,
            "bed_temp": 65.0,
            "bed_target": 65.0,
            "mc_percent": 3,
            "layer_num": 1,
            "total_layer_num": 90,
            "subtask_name": "abcdef123456.gcode",
        })
        self.assertFalse(t_active.is_preparing)
        self.assertEqual(resolve_timeline_status(t_active), "printing")

        # (c) Klipper / Moonraker START_PRINT 升溫中 vs 溫度達標開始擠料
        t_klipper_heat = PrinterTelemetry(
            state=PrinterState.PRINTING,
            is_connected=True,
            nozzle_temp=140.0,
            nozzle_target=205.0,
            bed_temp=42.0,
            bed_target=60.0,
            progress=0.0,
            filament_used=0.0,
        )
        self.assertEqual(resolve_timeline_status(t_klipper_heat), "heating")

        t_klipper_print = PrinterTelemetry(
            state=PrinterState.PRINTING,
            is_connected=True,
            nozzle_temp=204.5,
            nozzle_target=205.0,
            bed_temp=59.8,
            bed_target=60.0,
            progress=0.02,
            filament_used=12.5,
        )
        self.assertEqual(resolve_timeline_status(t_klipper_print), "printing")

    def test_order_sync_ignores_stale_finish_on_same_filename_reprint_and_start_print_clears_cache(self) -> None:
        from datetime import datetime, timedelta, timezone
        from app.main import _decide_printing_order_action
        from app.services.printer.moonraker import PrinterTelemetry

        t0 = datetime(2026, 12, 19, 4, 7, 45, tzinfo=timezone.utc)
        order = {
            "id": "CP20261219-be39ce",
            "status": "printing",
            "gcode_filename": "9d021065618f.gcode",
            "started_at": t0.isoformat(),
            "seen_on_printer": False,
        }

        # 1. 重印同檔名剛開印 3 秒：機台仍殘留上一單 FINISH (COMPLETE) + 同檔名，絕不可誤判完工
        stale_complete = PrinterTelemetry(
            state=PrinterState.COMPLETE,
            is_connected=True,
            filename="9d021065618f.gcode",
            progress=1.0,
        )
        self.assertEqual(
            _decide_printing_order_action(order, stale_complete, now_dt=t0 + timedelta(seconds=3)),
            "keep",
        )
        # 即使過了 40 秒仍從未進入 PRINTING，依然不可誤判 completed
        self.assertEqual(
            _decide_printing_order_action(order, stale_complete, now_dt=t0 + timedelta(seconds=40)),
            "keep",
        )
        # 超過 120 秒始終未啟動 → 標記 fail_never_started（不誤發完工信）
        self.assertEqual(
            _decide_printing_order_action(order, stale_complete, now_dt=t0 + timedelta(seconds=125)),
            "fail_never_started",
        )

        # 2. 8 秒後機台進入 PREPARE/PRINTING（即使副檔名為 .gcode.3mf）→ 標記 seen_on_printer
        active_print = PrinterTelemetry(
            state=PrinterState.PRINTING,
            is_connected=True,
            filename="9d021065618f.gcode.3mf",
            progress=0.0,
            is_preparing=True,
        )
        self.assertEqual(
            _decide_printing_order_action(order, active_print, now_dt=t0 + timedelta(seconds=8)),
            "mark_seen",
        )

        # 3. 確認上機後，若 Bambu 階段切換短暫回傳同檔名 STANDBY，仍維持 keep 不誤判完工
        order["seen_on_printer"] = True
        brief_standby = PrinterTelemetry(
            state=PrinterState.STANDBY,
            is_connected=True,
            filename="9d021065618f.gcode",
        )
        self.assertEqual(
            _decide_printing_order_action(order, brief_standby, now_dt=t0 + timedelta(seconds=20)),
            "keep",
        )

        # 4. 實際印完回報 COMPLETE → 正常轉 completed
        self.assertEqual(
            _decide_printing_order_action(order, stale_complete, now_dt=t0 + timedelta(seconds=600)),
            "complete",
        )

        # 5. BambuMQTTClient.start_print() 發送成功後立即清除殘留 FINISH 狀態
        mqtt_mod = self._load_bambu_mqtt_module()
        client = mqtt_mod.BambuMQTTClient(host="192.168.0.100", serial="0300CA5B2000084", access_code="12345678")
        client._connected = True
        client._publish = mock.MagicMock(return_value=True)
        client.apply_report_payload({
            "print": {
                "gcode_state": "FINISH",
                "stg_cur": 255,
                "mc_percent": 100,
                "layer_num": 120,
                "total_layer_num": 120,
                "subtask_name": "9d021065618f.gcode",
            }
        })
        self.assertEqual(client.get_telemetry()["state"], "complete")
        self.assertTrue(client.start_print("9d021065618f.gcode.3mf", subtask_name="9d021065618f.gcode"))
        after_start = client.get_telemetry()
        self.assertEqual(after_start["state"], "standby")
        self.assertEqual(after_start["mc_percent"], 0)
        self.assertEqual(after_start["layer_num"], 0)

    def test_bambu_user_cancel_maps_failed_to_cancelled_and_keeps_hardware_error_protected(self) -> None:
        from app.services.printer.dispatcher import PRINT_READY_STATES

        mqtt_mod = self._load_bambu_mqtt_module()

        # 1. map_gcode_state：使用者取消（print_error=0 或低 16 位為 0x8001/0x400C）→ cancelled
        self.assertEqual(mqtt_mod.map_gcode_state("FAILED", print_error=0), "cancelled")
        self.assertEqual(mqtt_mod.map_gcode_state("FAILED", print_error=0x03008001), "cancelled")
        self.assertEqual(mqtt_mod.map_gcode_state("FAILED", print_error=0x05008001), "cancelled")
        self.assertEqual(mqtt_mod.map_gcode_state("FAILED", print_error=0x0500400C), "cancelled")
        # 真正的非零硬體故障代碼（非取消碼且非使用者剛按取消）→ 維持 error
        self.assertEqual(mqtt_mod.map_gcode_state("FAILED", print_error=0x03001001), "error")
        self.assertEqual(
            mqtt_mod.map_gcode_state("FAILED", print_error=0x03001001, cancelled_by_user=True),
            "cancelled",
        )

        # 2. BambuMQTTClient 完整溫和終止流程（含 stop 後路上的 RUNNING 封包與隨後啟動新任務）
        client = mqtt_mod.BambuMQTTClient(host="192.168.0.100", serial="0300CA5B2000084", access_code="12345678")
        client._connected = True
        client._publish = mock.MagicMock(return_value=True)
        client.apply_report_payload({
            "print": {
                "gcode_state": "RUNNING",
                "stg_cur": 0,
                "mc_percent": 35,
                "layer_num": 12,
                "total_layer_num": 80,
                "subtask_name": "cancel_me.gcode",
            }
        })
        self.assertEqual(client.get_telemetry()["state"], "printing")

        self.assertTrue(client.stop_print())
        # stop 指令送出後，機台切換前可能還會送來一包 RUNNING 心跳，不得過早洗掉取消標記
        client.apply_report_payload({"print": {"gcode_state": "RUNNING", "mc_percent": 35}})
        # 機台實際終止並回報 FAILED（即使帶入非標準 print_error）
        client.apply_report_payload({
            "print": {
                "gcode_state": "FAILED",
                "print_error": 0x05008001,
            }
        })
        t_cancelled = client.get_telemetry()
        self.assertEqual(t_cancelled["state"], "cancelled")
        self.assertEqual(t_cancelled["error_message"], "")
        self.assertEqual(t_cancelled["print_duration_sec"], 0)

        # 重新開印後應重置取消標記與舊 print_error，後續真正硬體故障仍能正確報 error
        self.assertTrue(client.start_print("next_job.gcode.3mf", subtask_name="next_job.gcode"))
        client.apply_report_payload({"print": {"gcode_state": "RUNNING", "stg_cur": 0, "layer_num": 2}})
        client.apply_report_payload({"print": {"gcode_state": "FAILED", "print_error": 0x03001001}})
        t_hw_err = client.get_telemetry()
        self.assertEqual(t_hw_err["state"], "error")
        self.assertEqual(t_hw_err["error_message"], "Bambu print_error: 0x03001001")

        # 3. OCI 後端 BambuBridgePrinterDriver：即使 RPi 仍是舊版 bridge 回傳 state="error"，也能正確處理
        cfg = PrinterConfig.from_dict({
            "id": "bambu_a1m",
            "name": "Bambu A1 Mini",
            "driver": "bambu_bridge",
            "host": "https://bambu.example.com",
        })
        drv = BambuBridgePrinterDriver(cfg)

        t_legacy_zero = drv._map_telemetry_payload({
            "is_connected": True,
            "state": "error",
            "gcode_state": "FAILED",
            "print_error": 0,
            "error_message": "",
        })
        self.assertEqual(t_legacy_zero.state, PrinterState.CANCELLED)
        self.assertIn(t_legacy_zero.state, PRINT_READY_STATES)

        t_legacy_cancel_code = drv._map_telemetry_payload({
            "is_connected": True,
            "state": "error",
            "gcode_state": "FAILED",
            "print_error": 0x05008001,
            "error_message": "Bambu print_error: 0x05008001",
        })
        self.assertEqual(t_legacy_cancel_code.state, PrinterState.CANCELLED)
        self.assertEqual(t_legacy_cancel_code.error_message, "")
        self.assertIn(t_legacy_cancel_code.state, PRINT_READY_STATES)

        # 未按取消且為真正硬體故障代碼 → 維持 ERROR 阻擋派工
        t_real_err = drv._map_telemetry_payload({
            "is_connected": True,
            "state": "error",
            "gcode_state": "FAILED",
            "print_error": 0x03001001,
            "error_message": "Bambu print_error: 0x03001001",
        })
        self.assertEqual(t_real_err.state, PrinterState.ERROR)
        self.assertNotIn(t_real_err.state, PRINT_READY_STATES)

        # 透過驅動執行 cancel_print() 後（即使中間收到一包 printing 與隨後非預期代碼的 FAILED）→ CANCELLED
        async def _run_cancel_flow() -> None:
            def handler(request: httpx.Request) -> httpx.Response:
                if request.method == "POST" and request.url.path == "/cancel":
                    return httpx.Response(200, json={"success": True})
                return httpx.Response(404)

            drv._client = httpx.AsyncClient(
                base_url=drv.base_url,
                headers=drv.effective_headers,
                transport=httpx.MockTransport(handler),
            )
            drv._client_signature = (drv.base_url, drv._timeout, tuple(sorted(drv.effective_headers.items())))
            try:
                self.assertTrue(await drv.cancel_print())
                # 中途路上的 printing 心跳
                t_mid = drv._map_telemetry_payload({"is_connected": True, "state": "printing", "gcode_state": "RUNNING"})
                self.assertEqual(t_mid.state, PrinterState.PRINTING)
                # 隨後落入 FAILED → 映射為 CANCELLED（可立刻派工）
                t_after = drv._map_telemetry_payload({
                    "is_connected": True,
                    "state": "error",
                    "gcode_state": "FAILED",
                    "print_error": 0x03001001,
                    "error_message": "Bambu print_error: 0x03001001",
                })
                self.assertEqual(t_after.state, PrinterState.CANCELLED)
                self.assertEqual(t_after.error_message, "")
                # 下一筆任務啟動進入 PRINTING 後，標記自動清除，未來若再發生硬體故障仍會回報 ERROR
                drv._map_telemetry_payload({"is_connected": True, "state": "printing", "gcode_state": "RUNNING"})
                t_future_err = drv._map_telemetry_payload({
                    "is_connected": True,
                    "state": "error",
                    "gcode_state": "FAILED",
                    "print_error": 0x03001001,
                    "error_message": "Bambu print_error: 0x03001001",
                })
                self.assertEqual(t_future_err.state, PrinterState.ERROR)
            finally:
                await drv.close()

        asyncio.run(_run_cancel_flow())


class TestOfflinePrinterDecoupling(unittest.TestCase):
    """驗證機台關機時不刷 ERROR 日誌、離線閒置自動降頻輪詢，且切片／下單完全不受影響。"""

    def test_moonraker_502_logs_once_at_info_and_recovers_cleanly(self) -> None:
        from app.services.printer.moonraker import MoonrakerClient

        phase = {"online": False}

        def handler(request: httpx.Request) -> httpx.Response:
            if not phase["online"]:
                return httpx.Response(502, text="Bad Gateway", request=request)
            return httpx.Response(
                200,
                json={
                    "result": {
                        "status": {
                            "extruder": {"temperature": 28.5, "target": 0.0},
                            "heater_bed": {"temperature": 25.0, "target": 0.0},
                            "print_stats": {"state": "standby", "filename": ""},
                            "display_status": {"progress": 0.0},
                        }
                    }
                },
                request=request,
            )

        async def _run() -> None:
            client = MoonrakerClient(base_url="https://moonraker.example.com")
            client._client = httpx.AsyncClient(
                base_url=client.base_url,
                headers=client.effective_headers,
                transport=httpx.MockTransport(handler),
            )
            client._client_signature = (client.base_url, client._timeout, tuple(sorted(client.effective_headers.items())))
            try:
                with self.assertLogs("app.services.printer.moonraker", level="INFO") as cm:
                    t1 = await client.get_telemetry()
                    t2 = await client.get_telemetry()
                    t3 = await client.get_telemetry()
                    self.assertFalse(t1.is_connected)
                    self.assertIn("未開機", t1.error_message)
                    self.assertFalse(t2.is_connected)
                    self.assertFalse(t3.is_connected)

                    # 連續 3 次 502 只應記 1 筆 INFO，且絕不出現 ERROR
                    self.assertEqual(len(cm.records), 1)
                    self.assertEqual(cm.records[0].levelname, "INFO")

                    # 開機恢復連線後記 1 筆恢復 INFO，之後再查不再重複記
                    phase["online"] = True
                    t4 = await client.get_telemetry()
                    t5 = await client.get_telemetry()
                    self.assertTrue(t4.is_connected)
                    self.assertEqual(t4.state, PrinterState.STANDBY)
                    self.assertTrue(t5.is_connected)
                    self.assertEqual(len(cm.records), 2)
                    self.assertEqual(cm.records[1].levelname, "INFO")
                    self.assertIn("恢復連線", cm.records[1].getMessage())
            finally:
                await client.close()

        asyncio.run(_run())

    def test_bambu_bridge_502_logs_once_and_recovers(self) -> None:
        phase = {"online": False}

        def handler(request: httpx.Request) -> httpx.Response:
            if not phase["online"]:
                return httpx.Response(502, text="Bad Gateway", request=request)
            return httpx.Response(
                200,
                json={"is_connected": True, "state": "standby", "nozzle_temp": 29.0, "bed_temp": 25.0},
                request=request,
            )

        async def _run() -> None:
            cfg = PrinterConfig.from_dict({
                "id": "bambu_a1m",
                "name": "Bambu A1 Mini",
                "driver": "bambu_bridge",
                "host": "https://bambu.example.com",
            })
            drv = BambuBridgePrinterDriver(cfg)
            drv._client = httpx.AsyncClient(
                base_url=drv.base_url,
                headers=drv.effective_headers,
                transport=httpx.MockTransport(handler),
            )
            drv._client_signature = (drv.base_url, drv._timeout, tuple(sorted(drv.effective_headers.items())))
            try:
                with self.assertLogs("app.services.printer.bambu_bridge", level="INFO") as cm:
                    t1 = await drv.get_telemetry()
                    t2 = await drv.get_telemetry()
                    self.assertFalse(t1.is_connected)
                    self.assertIn("未開機", t1.error_message)
                    self.assertFalse(t2.is_connected)
                    self.assertEqual(len(cm.records), 1)
                    self.assertEqual(cm.records[0].levelname, "INFO")

                    phase["online"] = True
                    t3 = await drv.get_telemetry()
                    t4 = await drv.get_telemetry()
                    self.assertTrue(t3.is_connected)
                    self.assertTrue(t4.is_connected)
                    self.assertEqual(len(cm.records), 2)
                    self.assertIn("恢復連線", cm.records[1].getMessage())
            finally:
                await drv.close()

        asyncio.run(_run())

    def test_background_poll_backs_off_only_when_offline_and_idle(self) -> None:
        from app.main import _should_poll_printer_now
        from app.services.printer.moonraker import PrinterTelemetry

        offline_t = PrinterTelemetry(is_connected=False)
        online_t = PrinterTelemetry(is_connected=True, state=PrinterState.STANDBY)

        # 尚未探測或在線：立刻輪詢
        self.assertTrue(
            _should_poll_printer_now(
                latest_telemetry=None,
                has_printing_order=False,
                has_sse_subscribers=False,
                now_mono=10.0,
                next_poll_mono=100.0,
            )
        )
        self.assertTrue(
            _should_poll_printer_now(
                latest_telemetry=online_t,
                has_printing_order=False,
                has_sse_subscribers=False,
                now_mono=10.0,
                next_poll_mono=100.0,
            )
        )

        # 關機且閒置（無列印單、無 SSE 觀眾）：在退避時間內略過，到期後才探測
        self.assertFalse(
            _should_poll_printer_now(
                latest_telemetry=offline_t,
                has_printing_order=False,
                has_sse_subscribers=False,
                now_mono=50.0,
                next_poll_mono=70.0,
            )
        )
        self.assertTrue(
            _should_poll_printer_now(
                latest_telemetry=offline_t,
                has_printing_order=False,
                has_sse_subscribers=False,
                now_mono=70.0,
                next_poll_mono=70.0,
            )
        )

        # 即使關機，只要有 SSE 觀眾（開後台看）或有列印中訂單，立即維持高頻偵測
        self.assertTrue(
            _should_poll_printer_now(
                latest_telemetry=offline_t,
                has_printing_order=False,
                has_sse_subscribers=True,
                now_mono=50.0,
                next_poll_mono=70.0,
            )
        )
        self.assertTrue(
            _should_poll_printer_now(
                latest_telemetry=offline_t,
                has_printing_order=True,
                has_sse_subscribers=False,
                now_mono=50.0,
                next_poll_mono=70.0,
            )
        )


if __name__ == "__main__":
    unittest.main()
