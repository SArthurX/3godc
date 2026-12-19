"""
CloudPrint Backend — 多印表機抽象層 (PrinterDriver / PrinterRegistry) 與動態群組管理測試

涵蓋：
1. SSRF URL 防護（放行區網/Tailscale/Tunnel，阻擋 169.254 Metadata、link-local、file:// 與內嵌帳密）
2. 初始空集合乾淨啟動（不依賴 .env 機台參數）
3. 唯寫機密遮罩（API Key / CF Access / driver_options.access_code 永不回傳明文，部分更新自動保留，clear_* 正確清除）
4. 多印表機 CRUD API、草稿連線測試、依機台篩選與手動改派訂單 (assign-printer)
5. 多態能力調度：兩台獨立 Moonraker + 一台手動 Bambu A1 Mini AMS，互不干擾之 FIFO 派工、急停隔離與 Camera Ticket 綁定
"""

from __future__ import annotations

from contextlib import ExitStack
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

from fastapi.testclient import TestClient

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.api.v1 import admin as admin_router_mod
from app.config import settings
from app.main import app as backend_app
from app.services.core.runtime_config import RuntimeConfigStore
from app.services.orders.store import LocalOrderStore
from app.services.printer import camera_auth, dispatcher as print_dispatcher
from app.services.printer.base import PrinterConfig, validate_printer_url
from app.services.printer.moonraker import PrinterState, PrinterTelemetry
from app.services.printer.registry import printer_registry


class TestPrinterConfigAndSSRF(unittest.TestCase):
    """驗證 SSRF URL 防護、.env 自動匯入與唯寫憑證遮罩保存。"""

    def test_ssrf_url_validation(self) -> None:
        # 合法目標：區網、Tailscale、樹莓派本機、Cloudflare Tunnel HTTPS
        self.assertEqual(
            validate_printer_url("http://192.168.0.156:7125/", field_label="host"),
            "http://192.168.0.156:7125",
        )
        self.assertEqual(
            validate_printer_url("http://100.64.12.8:7125", field_label="host"),
            "http://100.64.12.8:7125",
        )
        self.assertEqual(
            validate_printer_url("http://127.0.0.1:7125", field_label="host"),
            "http://127.0.0.1:7125",
        )
        self.assertEqual(
            validate_printer_url("https://printer-a.example.com/webcam/?action=stream", field_label="webcam_stream_url"),
            "https://printer-a.example.com/webcam/?action=stream",
        )

        # 非法／SSRF 目標必須拒絕
        for bad in (
            "http://169.254.169.254/opc/v2/instance/",
            "http://metadata.google.internal/computeMetadata/v1/",
            "http://[fe80::1]:7125",
            "http://0.0.0.0:7125",
            "file:///etc/passwd",
            "ftp://192.168.0.156/file.gcode",
            "http://admin:secret@192.168.0.156:7125",
        ):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    validate_printer_url(bad, field_label="host")

    def test_empty_startup_and_write_only_secret_masking(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            cfg_file = Path(tmpdir) / "runtime_config.json"
            rc = RuntimeConfigStore(file_path=cfg_file)

            # 1. 初始無任何列印機時乾淨回傳空陣列
            self.assertEqual(rc.get_printers(), [])

            # 2. 寫入含機密之獨立認證機台，並驗證遮罩輸出、部分更新保留與 clear_* 清除
            rc.upsert_printer(
                {
                    "id": "voron_01",
                    "name": "Voron 2.4",
                    "driver": "moonraker",
                    "host": "https://voron.example.com",
                    "use_global_auth": False,
                    "api_key": "super-secret-moonraker-key",
                    "cf_access_client_id": "cf-id-123",
                    "cf_access_client_secret": "cf-secret-xyz",
                    "driver_options": {"serial": "SN-001", "access_code": "12345678"},
                },
                is_create=True,
            )

            admin_dict = PrinterConfig.from_dict(rc.get_printer("voron_01")).to_admin_dict()
            self.assertTrue(admin_dict["has_api_key"])
            self.assertTrue(admin_dict["has_cf_access"])
            self.assertTrue(admin_dict["has_driver_secret"])
            self.assertNotIn("api_key", admin_dict)
            self.assertNotIn("cf_access_client_secret", admin_dict)
            self.assertEqual(admin_dict["driver_options"], {"serial": "SN-001"})

            # 部分更新（不帶機密）必須完整保留原機密
            rc.upsert_printer(
                {
                    "id": "voron_01",
                    "name": "Voron 2.4 Renamed",
                    "driver": "moonraker",
                    "host": "https://voron.example.com",
                    "use_global_auth": False,
                },
                is_create=False,
            )
            stored_after = rc.get_printer("voron_01")
            self.assertEqual(stored_after["name"], "Voron 2.4 Renamed")
            self.assertEqual(stored_after["api_key"], "super-secret-moonraker-key")
            self.assertEqual(stored_after["cf_access_client_secret"], "cf-secret-xyz")
            self.assertEqual(stored_after["driver_options"].get("access_code"), "12345678")

            # 明確 clear_* 清除
            rc.upsert_printer(
                {
                    "id": "voron_01",
                    "name": "Voron 2.4 Renamed",
                    "driver": "moonraker",
                    "host": "https://voron.example.com",
                    "use_global_auth": False,
                    "clear_api_key": True,
                    "clear_cf_access": True,
                    "clear_driver_secret": True,
                },
                is_create=False,
            )
            cleared = rc.get_printer("voron_01")
            self.assertEqual(cleared["api_key"], "")
            self.assertEqual(cleared["cf_access_client_secret"], "")
            self.assertNotIn("access_code", cleared["driver_options"])


class TestMultiPrinterFleetAPIAndPolymorphicDispatch(unittest.TestCase):
    """端對端驗證多印表機群組 CRUD、能力導向調度、改派機台與急停隔離。"""

    def test_fleet_crud_polymorphic_dispatch_and_isolation(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            orders_file = tmp / "orders.json"
            rc_file = tmp / "runtime_config.json"
            gcodes_dir = tmp / "gcodes"
            gcodes_dir.mkdir(parents=True, exist_ok=True)

            with mock.patch("app.services.orders.store.ORDERS_FILE", orders_file):
                store = LocalOrderStore()
            rc_store = RuntimeConfigStore(file_path=rc_file)

            # 建立兩份合法測試 G-code
            (gcodes_dir / "aaaaaaaaaaaa.gcode").write_text("G28\nM104 S205\nG1 X10 Y10\n", encoding="utf-8")
            (gcodes_dir / "bbbbbbbbbbbb.gcode").write_text("G28\nM104 S235\nG1 X20 Y20\n", encoding="utf-8")

            with ExitStack() as stack:
                idle_t = PrinterTelemetry(state=PrinterState.STANDBY, is_connected=True)
                for cm in (
                    mock.patch.object(admin_router_mod, "order_store", store),
                    mock.patch.object(print_dispatcher, "order_store", store),
                    mock.patch.object(admin_router_mod, "runtime_config", rc_store),
                    mock.patch.object(print_dispatcher, "runtime_config", rc_store),
                    mock.patch("app.services.core.runtime_config.runtime_config", rc_store),
                    mock.patch("app.services.printer.moonraker.MoonrakerClient.get_telemetry", new=mock.AsyncMock(return_value=idle_t)),
                    mock.patch.object(settings, "admin_token", "fleet-admin-token"),
                    mock.patch.object(settings, "gcode_dir", str(gcodes_dir)),
                ):
                    stack.enter_context(cm)

                printer_registry.reload()
                client = TestClient(backend_app)
                a_headers = {"Authorization": "Bearer fleet-admin-token"}

                # 1. 未授權存取 /admin/printers -> 401/403
                self.assertIn(client.get("/api/v1/admin/printers").status_code, (401, 403))

                # 2. 無 .env 初始狀態應為 0 台，透過 API 直接新增 3 台不同驅動／IP 的列印機
                init_resp = client.get("/api/v1/admin/printers", headers=a_headers)
                self.assertEqual(init_resp.status_code, 200)
                self.assertEqual(init_resp.json()["printers"], [])

                # SSRF URL 寫入測試必須回 400
                ssrf_resp = client.post(
                    "/api/v1/admin/printers/test-connection",
                    headers=a_headers,
                    json={
                        "name": "Bad SSRF",
                        "driver": "moonraker",
                        "host": "http://169.254.169.254/latest/meta-data",
                    },
                )
                self.assertEqual(ssrf_resp.status_code, 400)

                # 新增第 1 台：Ender-3 (Moonraker 預設機台)
                p1 = client.post(
                    "/api/v1/admin/printers",
                    headers=a_headers,
                    json={
                        "id": "ender3_a",
                        "name": "Ender-3 A",
                        "driver": "moonraker",
                        "host": "http://192.168.0.156:7125",
                        "webcam_stream_url": "http://192.168.0.156/webcam/?action=stream",
                        "profile_ids": ["ke_pla"],
                        "tags": ["klipper"],
                        "is_default": True,
                    },
                )
                self.assertEqual(p1.status_code, 200, p1.text)

                # 新增第 2 台：Voron B (獨立 Moonraker + 獨立唯寫 API Key)
                p2 = client.post(
                    "/api/v1/admin/printers",
                    headers=a_headers,
                    json={
                        "id": "voron_b",
                        "name": "Voron B",
                        "driver": "moonraker",
                        "host": "http://192.168.0.157:7125",
                        "profile_ids": ["voron_petg"],
                        "use_global_auth": False,
                        "api_key": "voron-secret-key",
                    },
                )
                self.assertEqual(p2.status_code, 200, p2.text)
                self.assertTrue(p2.json()["printer"]["has_api_key"])
                self.assertNotIn("api_key", p2.json()["printer"])

                # 新增第 3 台：Bambu Lab A1 Mini (Manual 4 色 .3mf 機台)
                p3 = client.post(
                    "/api/v1/admin/printers",
                    headers=a_headers,
                    json={
                        "id": "bambu_a1_mini",
                        "name": "Bambu Lab A1 Mini AMS",
                        "driver": "manual",
                        "artifact_format": "3mf",
                        "max_colors": 4,
                        "profile_ids": ["bambu_a1_mini_ams"],
                        "tags": ["bambu_ams", "multicolor"],
                    },
                )
                self.assertEqual(p3.status_code, 200, p3.text)
                p3_caps = p3.json()["printer"]["capabilities"]
                self.assertFalse(p3_caps["supports_remote_dispatch"])
                self.assertTrue(p3_caps["supports_manual_status"])
                self.assertEqual(p3_caps["artifact_format"], "3mf")
                self.assertEqual(p3_caps["max_colors"], 4)

                # 手動機台連線測試應回傳 ready
                test_bambu = client.post("/api/v1/admin/printers/bambu_a1_mini/test", headers=a_headers)
                self.assertEqual(test_bambu.status_code, 200)
                self.assertTrue(test_bambu.json()["connected"])

                # 3. 建立 3 筆佇列訂單分別對應 3 台機台（透過 profile_id 自動匹配）
                store.create(
                    {
                        "id": "ORD-A1",
                        "orderId": "ORD-A1",
                        "status": "queued",
                        "profile_id": "ke_pla",
                        "gcode_filename": "aaaaaaaaaaaa.gcode",
                        "filename": "aaaaaaaaaaaa.gcode",
                        "created_at": "2026-11-19T10:00:00+00:00",
                    }
                )
                store.create(
                    {
                        "id": "ORD-B1",
                        "orderId": "ORD-B1",
                        "status": "queued",
                        "profile_id": "voron_petg",
                        "gcode_filename": "bbbbbbbbbbbb.gcode",
                        "filename": "bbbbbbbbbbbb.gcode",
                        "created_at": "2026-11-19T10:01:00+00:00",
                    }
                )
                store.create(
                    {
                        "id": "ORD-AMS1",
                        "orderId": "ORD-AMS1",
                        "status": "queued",
                        "profile_id": "bambu_a1_mini_ams",
                        "source_3mf_filename": "ORD-AMS1.3mf",
                        "created_at": "2026-11-19T10:02:00+00:00",
                    }
                )

                # 驗證後台依機台篩選與正向解析能力
                bambu_orders = client.get(
                    "/api/v1/admin/orders",
                    headers=a_headers,
                    params={"printer_id": "bambu_a1_mini"},
                )
                self.assertEqual(bambu_orders.status_code, 200)
                self.assertEqual([o["id"] for o in bambu_orders.json()["orders"]], ["ORD-AMS1"])
                self.assertEqual(bambu_orders.json()["orders"][0]["resolved_printer_id"], "bambu_a1_mini")

                # 4. 多態派工：在 voron_b 上觸發 FIFO，只會抓 ORD-B1，絕不碰 ORD-A1 或 ORD-AMS1
                drv_a = printer_registry.get("ender3_a")
                drv_b = printer_registry.get("voron_b")
                idle_t = PrinterTelemetry(state=PrinterState.STANDBY, is_connected=True)

                with (
                    mock.patch.object(drv_a, "get_telemetry", new=mock.AsyncMock(return_value=idle_t)),
                    mock.patch.object(drv_b, "get_telemetry", new=mock.AsyncMock(return_value=idle_t)),
                    mock.patch.object(drv_a, "dispatch_artifact", new=mock.AsyncMock(return_value=True)) as spy_a,
                    mock.patch.object(drv_b, "dispatch_artifact", new=mock.AsyncMock(return_value=True)) as spy_b,
                ):
                    disp_b = client.post(
                        "/api/v1/admin/printer/dispatch",
                        headers=a_headers,
                        json={"printer_id": "voron_b"},
                    )
                    self.assertEqual(disp_b.status_code, 200, disp_b.text)
                    self.assertEqual(disp_b.json()["order_id"], "ORD-B1")
                    self.assertEqual(disp_b.json()["printer_id"], "voron_b")
                    spy_b.assert_awaited_once()
                    spy_a.assert_not_awaited()

                    # 對 bambu_a1_mini 嘗試遠端派工應由 Capabilities 統一回 409
                    disp_bambu = client.post(
                        "/api/v1/admin/printer/dispatch",
                        headers=a_headers,
                        json={"printer_id": "bambu_a1_mini"},
                    )
                    self.assertEqual(disp_bambu.status_code, 409)

                # 5. 手動標記 Bambu 訂單為 printing，接著對 voron_b 觸發 M112 急停 -> 僅停止 ORD-B1，絕不誤停 ORD-AMS1！
                m_ams = client.post(
                    "/api/v1/admin/orders/ORD-AMS1/mark-status",
                    headers=a_headers,
                    json={"status": "printing"},
                )
                self.assertEqual(m_ams.status_code, 200)
                self.assertEqual(store.get("ORD-AMS1")["status"], "printing")

                # 刪除正在列印中的 bambu_a1_mini 必須回 409 保護
                del_busy = client.delete("/api/v1/admin/printers/bambu_a1_mini", headers=a_headers)
                self.assertEqual(del_busy.status_code, 409)

                with mock.patch.object(drv_b, "emergency_stop", new=mock.AsyncMock(return_value=True)) as spy_estop_b:
                    estop_resp = client.post(
                        "/api/v1/admin/printer/emergency-stop",
                        headers=a_headers,
                        json={"confirm": True, "printer_id": "voron_b"},
                    )
                    self.assertEqual(estop_resp.status_code, 200, estop_resp.text)
                    spy_estop_b.assert_awaited_once()

                self.assertEqual(store.get("ORD-B1")["status"], "stopped")
                self.assertEqual(store.get("ORD-AMS1")["status"], "printing")

                # 6. 改派佇列訂單 (assign-printer)：將 ORD-A1 改派至 voron_b，並驗證列印中訂單禁止改派
                reassign_ok = client.post(
                    "/api/v1/admin/orders/ORD-A1/assign-printer",
                    headers=a_headers,
                    json={"printer_id": "voron_b"},
                )
                self.assertEqual(reassign_ok.status_code, 200, reassign_ok.text)
                self.assertEqual(store.get("ORD-A1")["printer_id"], "voron_b")

                reassign_busy = client.post(
                    "/api/v1/admin/orders/ORD-AMS1/assign-printer",
                    headers=a_headers,
                    json={"printer_id": "ender3_a"},
                )
                self.assertEqual(reassign_busy.status_code, 409)

                # 7. Camera Ticket 綁定特定 printer_id 驗證
                ticket_resp = client.post(
                    "/api/v1/admin/printer/camera/ticket",
                    headers=a_headers,
                    params={"printer_id": "voron_b"},
                )
                self.assertEqual(ticket_resp.status_code, 200)
                t_val = ticket_resp.json()["ticket"]
                ok, bound_pid = camera_auth.consume_camera_ticket_with_printer(t_val)
                self.assertTrue(ok)
                self.assertEqual(bound_pid, "voron_b")

                # 8. 未註冊之指定機台 ID 不得靜默回退至預設機台（Fail-Safe 防誤派）
                store.create(
                    {
                        "id": "ORD-GHOST",
                        "orderId": "ORD-GHOST",
                        "status": "queued",
                        "printer_id": "unregistered_machine",
                        "created_at": "2026-11-19T10:05:00+00:00",
                    }
                )
                self.assertIsNone(printer_registry.resolve_for_order(store.get("ORD-GHOST")))
                ghost_disp = client.post(
                    "/api/v1/admin/printer/dispatch",
                    headers=a_headers,
                    json={"order_id": "ORD-GHOST"},
                )
                self.assertEqual(ghost_disp.status_code, 409)

                # 9. 刪除預設機台 ender3_a -> 自動遞補剩餘機台為預設
                del_default = client.delete("/api/v1/admin/printers/ender3_a", headers=a_headers)
                self.assertEqual(del_default.status_code, 200)
                self.assertEqual(del_default.json()["default_printer_id"], "voron_b")

                # 10. 完工後 1 分鐘攝影機觀看窗口與同機台開印新單立即截斷驗證
                now_utc = datetime.now(timezone.utc)
                store.create(
                    {
                        "id": "ORD-CAM-DONE",
                        "orderId": "ORD-CAM-DONE",
                        "status": "completed",
                        "printer_id": "voron_b",
                        "finished_at": (now_utc - timedelta(seconds=20)).isoformat(),
                    }
                )
                with mock.patch.object(camera_auth, "order_store", store):
                    self.assertTrue(
                        camera_auth.is_order_camera_window_open(store.get("ORD-CAM-DONE"), printer_id="voron_b")
                    )
                    # 超過 1 分鐘即自動關閉
                    store.update("ORD-CAM-DONE", {"finished_at": (now_utc - timedelta(seconds=75)).isoformat()})
                    self.assertFalse(
                        camera_auth.is_order_camera_window_open(store.get("ORD-CAM-DONE"), printer_id="voron_b")
                    )
                    # 即使在 1 分鐘內，若同台機台開印新單也立刻關閉舊單觀看權限
                    store.update("ORD-CAM-DONE", {"finished_at": (now_utc - timedelta(seconds=10)).isoformat()})
                    store.create(
                        {
                            "id": "ORD-CAM-NEXT",
                            "orderId": "ORD-CAM-NEXT",
                            "status": "printing",
                            "printer_id": "voron_b",
                        }
                    )
                    self.assertFalse(
                        camera_auth.is_order_camera_window_open(store.get("ORD-CAM-DONE"), printer_id="voron_b")
                    )

                # 11. 重新列印 (/reprint)：清除 seen_on_printer、舊縮時與 order_completed 通知，保留 order_confirmed
                store.update(
                    "ORD-CAM-DONE",
                    {
                        "gcode_filename": "abcdef123456.gcode",
                        "seen_on_printer": True,
                        "progress": 100,
                        "timelapse_url": "https://assets.example.com/timelapses/old.mp4",
                        "timelapse_key": "timelapses/old.mp4",
                        "notifications": {
                            "order_confirmed": {"sent": True},
                            "order_completed": {"sent": True},
                        },
                    },
                )
                reprint_gcode = gcodes_dir / "abcdef123456.gcode"
                reprint_gcode.write_text("; ok\nG28\n", encoding="utf-8")

                reprint_resp = client.post(
                    "/api/v1/admin/orders/ORD-CAM-DONE/reprint",
                    headers=a_headers,
                    json={"dispatch_immediately": False, "reason": "翹邊重印"},
                )
                self.assertEqual(reprint_resp.status_code, 200, reprint_resp.text)
                reprinted = store.get("ORD-CAM-DONE")
                self.assertEqual(reprinted["status"], "queued")
                self.assertFalse(reprinted["seen_on_printer"])
                self.assertEqual(reprinted["progress"], 0)
                self.assertEqual(reprinted["timelapse_url"], "")
                self.assertEqual(reprinted["reprint_count"], 1)
                self.assertIn("order_confirmed", reprinted["notifications"])
                self.assertNotIn("order_completed", reprinted["notifications"])

                # 進行中訂單不可直接重印 (409)
                reprint_busy = client.post(
                    "/api/v1/admin/orders/ORD-CAM-NEXT/reprint",
                    headers=a_headers,
                    json={"dispatch_immediately": False},
                )
                self.assertEqual(reprint_busy.status_code, 409)

    def test_customer_camera_stream_pause_hides_customer_only(self) -> None:
        import asyncio
        import json
        from app.services.printer.camera import CameraBroadcaster

        async def _run() -> None:
            bc = CameraBroadcaster(label="test_cam")
            bc.is_camera_online = True
            bc.status_message = "即時畫面連線中"

            cust_ws = mock.AsyncMock()
            admin_ws = mock.AsyncMock()
            cust_q: asyncio.Queue = asyncio.Queue(maxsize=5)
            admin_q: asyncio.Queue = asyncio.Queue(maxsize=5)
            bc.subscribers[cust_ws] = cust_q
            bc.subscriber_orders[cust_ws] = "ORD-CUST-1"
            bc.subscribers[admin_ws] = admin_q
            bc.subscriber_orders[admin_ws] = None

            # 1. 暫停前：顧客與管理員都收到影格
            await bc._dispatch_frame(b"\xff\xd8frame1\xff\xd9")
            self.assertEqual(cust_q.qsize(), 1)
            self.assertEqual(admin_q.qsize(), 1)

            # 2. 按下暫停顧客串流：顧客佇列清空、收到 paused=True 狀態，後續影格僅送管理員
            await bc.set_customer_stream_paused(True)
            self.assertTrue(bc.customer_stream_paused)
            self.assertEqual(cust_q.qsize(), 0)
            cust_ws.send_text.assert_awaited()
            sent_pause = json.loads(cust_ws.send_text.call_args.args[0])
            self.assertTrue(sent_pause["paused"])
            self.assertFalse(sent_pause["connected"])
            admin_ws.send_text.assert_not_awaited()

            await bc._dispatch_frame(b"\xff\xd8frame2\xff\xd9")
            self.assertEqual(cust_q.qsize(), 0)
            self.assertEqual(admin_q.qsize(), 2)

            # 3. 恢復顧客串流：立刻推入最新影格並通知 paused=False
            await bc.set_customer_stream_paused(False)
            self.assertFalse(bc.customer_stream_paused)
            self.assertEqual(cust_q.qsize(), 1)
            sent_resume = json.loads(cust_ws.send_text.call_args.args[0])
            self.assertFalse(sent_resume["paused"])
            self.assertTrue(sent_resume["connected"])

        asyncio.run(_run())


if __name__ == "__main__":
    unittest.main(verbosity=2)
