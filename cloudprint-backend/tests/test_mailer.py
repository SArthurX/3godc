"""
CloudPrint Mailer Microservice, R2 Timelapse Storage & Backend Notification Integration Tests
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import os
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
from app.services.core import r2_storage
from app.services.core.runtime_config import RuntimeConfigStore
from app.services.notifications import mailer as backend_mailer
from app.services.orders.store import LocalOrderStore, sanitize_order_for_public
from app.services.printer.registry import printer_registry
from mailer import config as mailer_config
from mailer import main as mailer_main
from mailer import schemas as mailer_schemas
from mailer import templates as mailer_templates


class TestMailerMicroservice(unittest.TestCase):
    """驗證輕量純 JSON mailer 微服務之認證、樣板防注入、R2 縮時連結與三種發信驅動。"""

    def test_auth_health_templates_and_mock_delivery(self) -> None:
        env_patch = {
            "MAILER_API_KEY": "secret-mailer-key",
            "MAILER_PROVIDER": "mock",
            "MAILER_FROM_NAME": "TestPrint Lab",
            "MAILER_FROM_EMAIL": "noreply@example.com",
        }
        with mock.patch.dict(os.environ, env_patch, clear=False):
            client = TestClient(mailer_main.app)

            health = client.get("/health")
            self.assertEqual(health.status_code, 200)
            self.assertEqual(health.json()["provider"], "mock")
            self.assertTrue(health.json()["api_key_configured"])
            self.assertNotIn("ffmpeg_available", health.json())

            payload = {
                "order_id": "CP20261120-abc123",
                "to_email": "buyer@example.com",
                "customer_name": "<script>alert(1)</script>",
                "tracking_url": "javascript:alert(1)",
                "timelapse_url": "javascript:alert(2)",
                "total_price": 150,
                "store_name": "科技大樓門市",
                "store_id": "131387",
            }
            self.assertEqual(client.post("/send/order-confirmed", json=payload).status_code, 401)
            self.assertEqual(
                client.post(
                    "/send/order-confirmed",
                    headers={"Authorization": "Bearer wrong-key"},
                    json=payload,
                ).status_code,
                403,
            )

            # Header Injection 應回 422
            bad_payload = dict(payload, to_email="buyer@example.com\r\nBcc: evil@example.com")
            headers = {"Authorization": "Bearer secret-mailer-key"}
            self.assertEqual(
                client.post("/send/order-confirmed", headers=headers, json=bad_payload).status_code,
                422,
            )

            # XSS 跳脫與惡意 URL 過濾
            cfg = mailer_config.get_config()
            _, conf_html, _ = mailer_templates.render_order_confirmed_email(
                mailer_schemas.OrderEmailPayload.model_validate(payload),
                cfg,
            )
            self.assertNotIn("<script>", conf_html)
            self.assertIn("&lt;script&gt;", conf_html)
            self.assertNotIn("javascript:alert", conf_html)

            _, comp_html_bad, _ = mailer_templates.render_order_completed_email(
                mailer_schemas.OrderEmailPayload.model_validate(payload),
                cfg,
            )
            self.assertNotIn("javascript:alert", comp_html_bad)

            # 正常確認信與含 R2 高畫質連結之完工信（純 JSON）
            ok_conf = client.post("/send/order-confirmed", headers=headers, json=payload)
            self.assertEqual(ok_conf.status_code, 200, ok_conf.text)
            self.assertEqual(ok_conf.json()["provider"], "mock")

            tl_url = "https://assets.example.com/timelapses/CP20261120-abc123_0123456789abcdef01234567.mp4"
            comp_payload = dict(payload, timelapse_url=tl_url, timelapse_retention_days=30)
            ok_comp = client.post("/send/order-completed", headers=headers, json=comp_payload)
            self.assertEqual(ok_comp.status_code, 200, ok_comp.text)
            body = ok_comp.json()
            self.assertTrue(body["has_timelapse"])
            self.assertEqual(body["timelapse_url"], tl_url)

            _, comp_html_ok, comp_text_ok = mailer_templates.render_order_completed_email(
                mailer_schemas.OrderEmailPayload.model_validate(comp_payload),
                cfg,
            )
            self.assertIn(tl_url, comp_html_ok)
            self.assertIn("保留 30 天", comp_html_ok)
            self.assertIn(tl_url, comp_text_ok)

            # ATM 取號通知信與開印通知信：認證、XSS 防護、專屬資訊與訂單連結
            track_url = "https://shop.example.com/order/CP20261120-abc123#token=tok999"
            atm_payload = dict(
                payload,
                tracking_url=track_url,
                payment_kind="atm",
                bank_code="004",
                v_account="9990001234567890",
                expire_date="2026/11/23",
            )
            self.assertEqual(client.post("/send/payment-info", json=atm_payload).status_code, 401)
            ok_atm = client.post("/send/payment-info", headers=headers, json=atm_payload)
            self.assertEqual(ok_atm.status_code, 200, ok_atm.text)
            self.assertEqual(ok_atm.json()["event"], "payment_info_issued")

            atm_subj, atm_html, atm_text = mailer_templates.render_payment_info_email(
                mailer_schemas.OrderEmailPayload.model_validate(atm_payload),
                cfg,
            )
            self.assertIn("ATM", atm_subj)
            self.assertIn("004", atm_html)
            self.assertIn("9990001234567890", atm_html)
            self.assertIn("2026/11/23", atm_html)
            self.assertIn(track_url, atm_html)
            self.assertNotIn("<script>", atm_html)
            self.assertIn("9990001234567890", atm_text)
            self.assertIn(track_url, atm_text)

            cvs_payload = dict(
                payload,
                tracking_url=track_url,
                payment_kind="cvs",
                payment_no="LLL261120001234",
                expire_date="2026/11/23 23:59:59",
            )
            cvs_subj, cvs_html, cvs_text = mailer_templates.render_payment_info_email(
                mailer_schemas.OrderEmailPayload.model_validate(cvs_payload),
                cfg,
            )
            self.assertIn("超商", cvs_subj)
            self.assertIn("LLL261120001234", cvs_html)
            self.assertIn(track_url, cvs_html)
            self.assertIn("LLL261120001234", cvs_text)

            printing_payload = dict(
                payload,
                tracking_url=track_url,
                weight_g=42.5,
                printer_name="Ender-3 Main",
                estimated_print_time_human="約 1 小時 30 分鐘",
            )
            self.assertEqual(client.post("/send/order-printing", json=printing_payload).status_code, 401)
            ok_print = client.post("/send/order-printing", headers=headers, json=printing_payload)
            self.assertEqual(ok_print.status_code, 200, ok_print.text)
            self.assertEqual(ok_print.json()["event"], "order_printing")

            prt_subj, prt_html, prt_text = mailer_templates.render_order_printing_email(
                mailer_schemas.OrderEmailPayload.model_validate(printing_payload),
                cfg,
            )
            self.assertIn("已開始列印", prt_subj)
            self.assertIn("Ender-3 Main", prt_html)
            self.assertIn("約 1 小時 30 分鐘", prt_html)
            self.assertIn(track_url, prt_html)
            self.assertNotIn("<script>", prt_html)
            self.assertIn(track_url, prt_text)

            shipped_payload = dict(
                payload,
                tracking_url=track_url,
                tracking_number="N12345678901",
            )
            self.assertEqual(client.post("/send/order-shipped", json=shipped_payload).status_code, 401)
            ok_ship = client.post("/send/order-shipped", headers=headers, json=shipped_payload)
            self.assertEqual(ok_ship.status_code, 200, ok_ship.text)
            self.assertEqual(ok_ship.json()["event"], "order_shipped")

            ship_subj, ship_html, ship_text = mailer_templates.render_order_shipped_email(
                mailer_schemas.OrderEmailPayload.model_validate(shipped_payload),
                cfg,
            )
            self.assertIn("已出貨", ship_subj)
            self.assertIn("N12345678901", ship_html)
            self.assertIn(track_url, ship_html)
            self.assertNotIn("<script>", ship_html)
            self.assertIn("N12345678901", ship_text)
            self.assertIn(track_url, ship_text)

    def test_resend_provider_with_retry_and_timelapse_link(self) -> None:
        env_patch = {
            "MAILER_API_KEY": "secret-mailer-key",
            "MAILER_PROVIDER": "resend",
            "MAILER_FROM_NAME": "Craft3D",
            "MAILER_FROM_EMAIL": "noreply@craft3d.example",
            "RESEND_API_KEY": "re_test_123",
        }
        captured_json: list[dict] = []
        call_count = 0

        async def _fake_post(self_client, url, headers=None, json=None, **kwargs):
            nonlocal call_count
            call_count += 1
            captured_json.append(json)
            resp = mock.MagicMock()
            if call_count == 1:
                resp.status_code = 502
                resp.text = "temporary gateway error"
            else:
                resp.status_code = 200
                resp.text = '{"id":"re_msg_999"}'
                resp.json.return_value = {"id": "re_msg_999"}
            return resp

        with (
            mock.patch.dict(os.environ, env_patch, clear=False),
            mock.patch("mailer.providers.httpx.AsyncClient.post", new=_fake_post),
            mock.patch("mailer.providers.asyncio.sleep", new=mock.AsyncMock()),
        ):
            client = TestClient(mailer_main.app)
            tl_url = "https://assets.example.com/timelapses/CP20261120_res001.mp4"
            resp = client.post(
                "/send/order-completed",
                headers={"Authorization": "Bearer secret-mailer-key"},
                json={
                    "order_id": "CP20261120-res001",
                    "to_email": "customer@example.com",
                    "customer_name": "林小美",
                    "tracking_url": "https://shop.example.com/order/CP20261120-res001#token=tok123",
                    "timelapse_url": tl_url,
                },
            )
            self.assertEqual(resp.status_code, 200, resp.text)
            self.assertEqual(call_count, 2)
            self.assertEqual(resp.json()["message_id"], "re_msg_999")
            sent_payload = captured_json[-1]
            self.assertEqual(sent_payload["to"], ["customer@example.com"])
            self.assertNotIn("attachments", sent_payload)
            self.assertIn(tl_url, sent_payload["html"])

    def test_smtp_provider_sends_lightweight_html_and_text(self) -> None:
        env_patch = {
            "MAILER_API_KEY": "secret-mailer-key",
            "MAILER_PROVIDER": "smtp",
            "MAILER_FROM_NAME": "Craft3D",
            "MAILER_FROM_EMAIL": "noreply@craft3d.example",
            "SMTP_HOST": "smtp.email.ap-tokyo-1.oci.oraclecloud.com",
            "SMTP_PORT": "587",
            "SMTP_USER": "ocid1.user.test",
            "SMTP_PASSWORD": "oci-smtp-password",
            "SMTP_USE_TLS": "true",
            "SMTP_USE_SSL": "false",
        }
        sent_messages: list = []

        class _FakeSMTP:
            def __init__(self, host, port, timeout=30, context=None):
                self.host = host
                self.port = port
                self.timeout = timeout
                self.tls_context = context
                self.tls_started = False
                self.logged_in = False

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def ehlo(self):
                pass

            def starttls(self, context=None):
                self.tls_started = True
                self.tls_context = context

            def login(self, user, pwd):
                self.logged_in = True

            def send_message(self, msg):
                sent_messages.append((self.tls_started, self.tls_context, self.logged_in, msg))

        with (
            mock.patch.dict(os.environ, env_patch, clear=False),
            mock.patch("mailer.providers.smtplib.SMTP", _FakeSMTP),
        ):
            client = TestClient(mailer_main.app)
            tl_url = "https://assets.example.com/timelapses/CP20261120_smtp01.mp4"
            resp = client.post(
                "/send/order-completed",
                headers={"Authorization": "Bearer secret-mailer-key"},
                json={
                    "order_id": "CP20261120-smtp01",
                    "to_email": "customer@example.com",
                    "timelapse_url": tl_url,
                },
            )
            self.assertEqual(resp.status_code, 200, resp.text)
            self.assertEqual(len(sent_messages), 1)
            tls_started, tls_context, logged_in, msg = sent_messages[0]
            self.assertTrue(tls_started)
            self.assertIsNotNone(tls_context)
            self.assertTrue(logged_in)
            self.assertEqual(msg["To"], "customer@example.com")
            self.assertEqual(list(msg.iter_attachments()), [])
            html_part = msg.get_body(preferencelist=("html",)).get_content()
            plain_part = msg.get_body(preferencelist=("plain",)).get_content()
            self.assertIn(tl_url, html_part)
            self.assertIn(tl_url, plain_part)


class TestR2TimelapseStorageAndBackendIntegration(unittest.TestCase):
    """驗證 R2 SigV4 上傳、Moonraker 縮時抓檔→R2→純 JSON 通知信、訂單儲存連結與補寄重用。"""

    def test_r2_sigv4_headers_and_upload(self) -> None:
        url, headers = r2_storage.build_sigv4_put_headers(
            endpoint_url="https://acct123.r2.cloudflarestorage.com",
            bucket="cloudprint-assets",
            object_key="timelapses/CP001_abcd.mp4",
            access_key_id="AKIA_TEST",
            secret_access_key="SECRET_TEST",
            payload_sha256="e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
            now=datetime(2026, 11, 20, 6, 0, 0, tzinfo=timezone.utc),
        )
        self.assertEqual(url, "https://acct123.r2.cloudflarestorage.com/cloudprint-assets/timelapses/CP001_abcd.mp4")
        self.assertIn("AWS4-HMAC-SHA256 Credential=AKIA_TEST/20261120/auto/s3/aws4_request", headers["Authorization"])
        self.assertEqual(headers["x-amz-date"], "20261120T060000Z")
        self.assertEqual(headers["Content-Type"], "video/mp4")

        with tempfile.TemporaryDirectory() as tmpdir:
            mp4 = Path(tmpdir) / "sample.mp4"
            mp4.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"DATA" * 32)
            put_calls: list[tuple[str, dict]] = []

            async def _fake_put(self_client, req_url, headers=None, content=None, **kwargs):
                # 消費 async generator 確保檔案流正常讀取
                chunks = [c async for c in content]
                self.assertEqual(b"".join(chunks), mp4.read_bytes())
                put_calls.append((req_url, dict(headers or {})))
                resp = mock.MagicMock()
                resp.status_code = 200
                resp.text = ""
                return resp

            with (
                mock.patch.object(settings, "r2_account_id", "acct123"),
                mock.patch.object(settings, "r2_access_key_id", "AKIA_TEST"),
                mock.patch.object(settings, "r2_secret_access_key", "SECRET_TEST"),
                mock.patch.object(settings, "r2_bucket_name", "cloudprint-assets"),
                mock.patch.object(settings, "r2_public_domain", "https://assets.example.com"),
                mock.patch("app.services.core.r2_storage.httpx.AsyncClient.put", new=_fake_put),
            ):
                pub_url, obj_key = asyncio.run(r2_storage.upload_timelapse_mp4(mp4, "CP20261120-001"))
                self.assertTrue(obj_key.startswith("timelapses/CP20261120-001_"))
                self.assertTrue(obj_key.endswith(".mp4"))
                self.assertEqual(pub_url, f"https://assets.example.com/{obj_key}")
                self.assertEqual(len(put_calls), 1)

    def test_timelapse_selection_prefers_gcode_stem(self) -> None:
        files = [
            {"path": "timelapse_34bc10d42338.gcode_20261119_060000.jpg", "size": 50000, "modified": 1700000200},
            {"path": "timelapse_old_other.gcode_20261119_050000.mp4", "size": 4000000, "modified": 1700000250},
            {"path": "timelapse_34bc10d42338.gcode_20261119_060500.mp4", "size": 3500000, "modified": 1700000210},
        ]
        matched = backend_mailer._select_matching_timelapse(
            files,
            gcode_stem="34bc10d42338",
            started_ts=1700000100.0,
            finished_ts=1700000220.0,
        )
        self.assertIsNotNone(matched)
        self.assertEqual(matched["path"], "timelapse_34bc10d42338.gcode_20261119_060500.mp4")

    def test_confirmed_and_completed_r2_link_flow_idempotent_and_reused_on_resend(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            orders_file = Path(tmpdir) / "orders.json"
            with mock.patch("app.services.orders.store.ORDERS_FILE", orders_file):
                store = LocalOrderStore()

            order_id = "CP20261120-ntf001"
            store.create(
                {
                    "id": order_id,
                    "orderId": order_id,
                    "access_token": "tok_secret_xyz",
                    "status": "queued",
                    "gcode_filename": "34bc10d42338.gcode",
                    "queue_position": 2,
                    "started_at": "2026-11-20T06:00:00+00:00",
                    "finished_at": "2026-11-20T06:10:00+00:00",
                    "customer": {
                        "name": "陳工匠",
                        "phone": "0912345678",
                        "email": "maker@example.com",
                    },
                    "shipping": {"storeName": "台大門市", "storeId": "131387"},
                    "pricing": {"weight_g": 42.5, "print_time_sec": 5400, "total_price": 165},
                    "payment_provider": "ecpay",
                    "payment_type": "ATM_BOT",
                }
            )

            posted_calls: list[tuple[str, dict | None]] = []

            async def _fake_mailer_post(self_client, url, headers=None, json=None, **kwargs):
                posted_calls.append((url, json))
                resp = mock.MagicMock()
                resp.status_code = 200
                if url.endswith("/send/payment-info"):
                    resp.json.return_value = {"success": True, "provider": "mock", "message_id": "m-pay-1"}
                elif url.endswith("/send/order-confirmed"):
                    resp.json.return_value = {"success": True, "provider": "mock", "message_id": "m-conf-1"}
                elif url.endswith("/send/order-printing"):
                    resp.json.return_value = {"success": True, "provider": "mock", "message_id": "m-prt-1"}
                elif url.endswith("/send/order-shipped"):
                    resp.json.return_value = {"success": True, "provider": "mock", "message_id": "m-ship-1"}
                else:
                    tl = (json or {}).get("timelapse_url") or ""
                    resp.json.return_value = {
                        "success": True,
                        "provider": "mock",
                        "message_id": "m-comp-1",
                        "has_timelapse": bool(tl),
                        "timelapse_url": tl,
                    }
                return resp

            list_calls = 0

            async def _fake_list_timelapse(self_client):
                nonlocal list_calls
                list_calls += 1
                return [
                    {
                        "path": "timelapse_34bc10d42338.gcode_20261120_061005.mp4",
                        "size": 128,
                        "modified": 1795068605.0,
                    }
                ]

            async def _fake_download(self_client, remote_path: str, dest_path: Path, **kwargs) -> bool:
                dest_path.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"0" * 116)
                return True

            fake_delete = mock.AsyncMock(return_value=True)
            fake_r2_upload = mock.AsyncMock(
                return_value=(
                    "https://assets.example.com/timelapses/CP20261120-ntf001_aaaabbbbccccddddeeeeffff.mp4",
                    "timelapses/CP20261120-ntf001_aaaabbbbccccddddeeeeffff.mp4",
                )
            )

            rc_store = RuntimeConfigStore(file_path=Path(tmpdir) / "runtime_config.json")
            rc_store.upsert_printer(
                {
                    "id": "ender3_main",
                    "name": "Ender-3 Main",
                    "driver": "moonraker",
                    "host": "http://192.168.0.156:7125",
                    "timelapse_enabled": True,
                    "is_default": True,
                },
                is_create=True,
            )

            with (
                mock.patch.object(backend_mailer, "order_store", store),
                mock.patch.object(admin_router_mod, "order_store", store),
                mock.patch.object(backend_mailer, "runtime_config", rc_store),
                mock.patch("app.services.core.runtime_config.runtime_config", rc_store),
                mock.patch.object(settings, "mailer_url", "http://cloudprint-mailer:8000"),
                mock.patch.object(settings, "mailer_api_key", "key-123"),
                mock.patch.object(settings, "public_frontend_url", "https://shop.example.com"),
                mock.patch.object(settings, "admin_token", "test-admin-secret-token"),
                mock.patch.object(settings, "timelapse_enabled", True),
                mock.patch.object(settings, "timelapse_wait_timeout_sec", 10),
                mock.patch.object(settings, "timelapse_poll_interval_sec", 0.01),
                mock.patch.object(settings, "timelapse_delete_after_send", True),
                mock.patch.object(backend_mailer, "is_r2_upload_configured", return_value=True),
                mock.patch.object(backend_mailer, "upload_timelapse_mp4", new=fake_r2_upload),
                mock.patch("app.services.notifications.mailer.httpx.AsyncClient.post", new=_fake_mailer_post),
                mock.patch("app.services.printer.moonraker.MoonrakerClient.list_timelapse_files", new=_fake_list_timelapse),
                mock.patch("app.services.printer.moonraker.MoonrakerClient.download_timelapse", new=_fake_download),
                mock.patch("app.services.printer.moonraker.MoonrakerClient.delete_timelapse", new=fake_delete),
            ):
                printer_registry.reload()

                # 0. ATM 取號通知信：無 payment_info 略過 → 寫入取號後寄出 → 同帳號冪等略過 → 重新取號後再寄出
                r_pay_skip = asyncio.run(backend_mailer.send_payment_info_email(order_id))
                self.assertTrue(r_pay_skip["skipped"])
                self.assertEqual(r_pay_skip["reason"], "missing_payment_info")

                store.update(
                    order_id,
                    {
                        "payment_info": {
                            "kind": "atm",
                            "bank_code": "004",
                            "v_account": "9990001111222233",
                            "expire_date": "2026/11/23",
                            "merchant_trade_no": "CPMTN001",
                        }
                    },
                )
                r_pay1 = asyncio.run(backend_mailer.send_payment_info_email(order_id))
                self.assertTrue(r_pay1["success"])
                r_pay2 = asyncio.run(backend_mailer.send_payment_info_email(order_id))
                self.assertTrue(r_pay2["skipped"])
                self.assertEqual(r_pay2["reason"], "already_sent")
                self.assertEqual(posted_calls[-1][0], "http://cloudprint-mailer:8000/send/payment-info")
                self.assertEqual(posted_calls[-1][1]["v_account"], "9990001111222233")
                self.assertIn("#token=tok_secret_xyz", posted_calls[-1][1]["tracking_url"])

                # 顧客 /repay 重新取得新的虛擬帳號時應寄出新帳號通知
                store.update(
                    order_id,
                    {
                        "payment_info": {
                            "kind": "atm",
                            "bank_code": "004",
                            "v_account": "9990009999888877",
                            "expire_date": "2026/11/24",
                            "merchant_trade_no": "CPMTN002",
                        }
                    },
                )
                r_pay3 = asyncio.run(backend_mailer.send_payment_info_email(order_id))
                self.assertTrue(r_pay3["success"])
                self.assertEqual(posted_calls[-1][1]["v_account"], "9990009999888877")

                # 1. 訂單確認信（已付款）：第一次寄出、第二次冪等略過，並正確標示付款方式與訂單連結
                r1 = asyncio.run(backend_mailer.send_order_confirmed_email(order_id))
                self.assertTrue(r1["success"])
                r2 = asyncio.run(backend_mailer.send_order_confirmed_email(order_id))
                self.assertTrue(r2["skipped"])
                self.assertEqual(r2["reason"], "already_sent")
                self.assertEqual(posted_calls[-1][0], "http://cloudprint-mailer:8000/send/order-confirmed")
                self.assertEqual(posted_calls[-1][1]["payment_label"], "ATM 虛擬帳號轉帳已付款")
                self.assertIn("#token=tok_secret_xyz", posted_calls[-1][1]["tracking_url"])

                # 1.5 開印通知信：第一次寄出（含機台名稱、預估時間與訂單連結）、第二次冪等略過
                r_prt1 = asyncio.run(backend_mailer.send_order_printing_email(order_id))
                self.assertTrue(r_prt1["success"])
                r_prt2 = asyncio.run(backend_mailer.send_order_printing_email(order_id))
                self.assertTrue(r_prt2["skipped"])
                self.assertEqual(r_prt2["reason"], "already_sent")
                self.assertEqual(posted_calls[-1][0], "http://cloudprint-mailer:8000/send/order-printing")
                self.assertEqual(posted_calls[-1][1]["printer_name"], "Ender-3 Main")
                self.assertEqual(posted_calls[-1][1]["estimated_print_time_human"], "約 1 小時 30 分鐘")
                self.assertIn("#token=tok_secret_xyz", posted_calls[-1][1]["tracking_url"])

                # 2. 完工信：輪詢 Moonraker → 上傳 R2 → 持久化 timelapse_url → 寄送純 JSON 完工信 → 清理機台縮時
                r_done = asyncio.run(backend_mailer.send_order_completed_email(order_id))
                self.assertTrue(r_done["success"])
                self.assertTrue(r_done["has_timelapse"])
                self.assertGreaterEqual(list_calls, 2)
                fake_r2_upload.assert_awaited_once()
                fake_delete.assert_awaited_once_with("timelapse_34bc10d42338.gcode_20261120_061005.mp4")

                # 公開脫敏：保留 timelapse_url 供追蹤頁播放，隱藏內部 notifications 與 timelapse_key
                pub = sanitize_order_for_public(store.get(order_id))
                self.assertEqual(
                    pub["timelapse_url"],
                    "https://assets.example.com/timelapses/CP20261120-ntf001_aaaabbbbccccddddeeeeffff.mp4",
                )
                self.assertNotIn("notifications", pub)
                self.assertNotIn("timelapse_key", pub)

                # 3. 補寄完工信時應直接重用訂單已存的 timelapse_url，不再重覆上傳 R2
                api_client = TestClient(backend_app)
                self.assertIn(
                    api_client.post(
                        f"/api/v1/admin/orders/{order_id}/resend-email",
                        json={"event": "order_completed"},
                    ).status_code,
                    (401, 403),
                )
                resend = api_client.post(
                    f"/api/v1/admin/orders/{order_id}/resend-email",
                    headers={"Authorization": "Bearer test-admin-secret-token"},
                    json={"event": "order_completed"},
                )
                self.assertEqual(resend.status_code, 200, resend.text)
                self.assertTrue(resend.json()["success"])
                fake_r2_upload.assert_awaited_once()

                for extra_event in ("payment_info_issued", "order_confirmed", "order_printing", "order_shipped"):
                    r_extra = api_client.post(
                        f"/api/v1/admin/orders/{order_id}/resend-email",
                        headers={"Authorization": "Bearer test-admin-secret-token"},
                        json={"event": extra_event},
                    )
                    self.assertEqual(r_extra.status_code, 200, r_extra.text)
                    self.assertTrue(r_extra.json()["success"])

                # 4. 管理員標記已出貨：未完成不可標記 (409) → 轉 completed 後標記 shipped 並儲存交貨便單號
                ship_early = api_client.post(
                    f"/api/v1/admin/orders/{order_id}/ship",
                    headers={"Authorization": "Bearer test-admin-secret-token"},
                    json={"tracking_number": "N88887777666", "send_email": False},
                )
                self.assertEqual(ship_early.status_code, 409)

                store.update(order_id, {"status": "completed"})
                ship_ok = api_client.post(
                    f"/api/v1/admin/orders/{order_id}/ship",
                    headers={"Authorization": "Bearer test-admin-secret-token"},
                    json={"tracking_number": "N88887777666", "send_email": True},
                )
                self.assertEqual(ship_ok.status_code, 200, ship_ok.text)
                self.assertEqual(ship_ok.json()["order"]["status"], "shipped")
                self.assertEqual(ship_ok.json()["order"]["tracking_number"], "N88887777666")

                pub_shipped = sanitize_order_for_public(store.get(order_id))
                self.assertEqual(pub_shipped["tracking_number"], "N88887777666")
                self.assertNotIn("shipped_by", pub_shipped)

    def test_bambu_avi_baseline_matching_and_ffmpeg_transcode(self) -> None:
        """驗證 Bambu A1 Mini .avi 縮時可透過開印前 baseline 差集匹配（不受機台時鐘偏移影響）並轉檔為瀏覽器相容 .mp4。"""
        # 情境：A1 Mini LAN-Only 模式時鐘偏移至 2026-10-22，且 SD 卡已有舊 .avi
        files = [
            {"path": "video_2026-10-21_02-07-38.avi", "modified": 1792548458.0, "size": 9_300_000},
            {"path": "video_2026-10-22_02-19-36.avi", "modified": 1792635576.0, "size": 1_150_000},
        ]
        # 系統實際完成時間為 2026-12-19（遠大於檔案 mtime），應靠 baseline 差集精準挑出新生成的 .avi
        finished_ts = 1797640000.0
        matched = backend_mailer._select_matching_timelapse(
            files,
            gcode_stem="6429c692aecc",
            started_ts=finished_ts - 900.0,
            finished_ts=finished_ts,
            baseline_files={"video_2026-10-21_02-07-38.avi"},
        )
        self.assertIsNotNone(matched)
        self.assertEqual(matched["path"], "video_2026-10-22_02-19-36.avi")

        # 若無新增檔案（所有 .avi 都在 baseline 內且 mtime 過舊），不應誤拿舊影片
        no_new = backend_mailer._select_matching_timelapse(
            files,
            gcode_stem="6429c692aecc",
            started_ts=finished_ts - 900.0,
            finished_ts=finished_ts,
            baseline_files={"video_2026-10-21_02-07-38.avi", "video_2026-10-22_02-19-36.avi"},
        )
        self.assertIsNone(no_new)

        # 驗證 _ensure_browser_mp4：.mp4 直接透傳不呼叫 ffmpeg；.avi 透過 ffmpeg 轉檔產出 .mp4
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            mp4_src = tmp_dir / "ender_timelapse.mp4"
            mp4_src.write_bytes(b"fake-mp4-data")

            with mock.patch("app.services.notifications.mailer.asyncio.create_subprocess_exec") as mock_exec:
                out_mp4 = asyncio.run(backend_mailer._ensure_browser_mp4(mp4_src, tmp_dir))
                self.assertEqual(out_mp4, mp4_src)
                mock_exec.assert_not_called()

            avi_src = tmp_dir / "video_2026-10-22_02-19-36.avi"
            avi_src.write_bytes(b"RIFFfake-avi-data")
            captured_args: list[str] = []

            async def _fake_ffmpeg(*args, **kwargs):
                captured_args.extend(str(a) for a in args)
                out_path = Path(args[-1])
                out_path.write_bytes(b"\x00\x00\x00\x18ftypmp42fake-h264")
                proc = mock.MagicMock()
                proc.returncode = 0
                proc.communicate = mock.AsyncMock(return_value=(b"", b""))
                return proc

            with mock.patch(
                "app.services.notifications.mailer.asyncio.create_subprocess_exec",
                side_effect=_fake_ffmpeg,
            ):
                converted = asyncio.run(backend_mailer._ensure_browser_mp4(avi_src, tmp_dir))
                self.assertIsNotNone(converted)
                self.assertEqual(converted.suffix, ".mp4")
                self.assertTrue(converted.exists())
                self.assertIn("libx264", captured_args)
                self.assertIn("+faststart", captured_args)


if __name__ == "__main__":
    unittest.main(verbosity=2)
