"""
CloudPrint Mailer Microservice & Backend Notification Integration Tests
"""

from __future__ import annotations

import asyncio
import base64
import json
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
from app.services.notifications import mailer as backend_mailer
from app.services.orders.store import LocalOrderStore, sanitize_order_for_public
from mailer import main as mailer_main


class TestMailerMicroservice(unittest.TestCase):
    """驗證獨立 mailer 微服務之認證、樣板防注入、三種發信驅動、ffmpeg 壓縮與暫存清理。"""

    def test_auth_and_health_and_mock_delivery_cleanup(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            jobs_dir = Path(tmpdir) / "jobs"
            jobs_dir.mkdir(parents=True, exist_ok=True)
            env_patch = {
                "MAILER_API_KEY": "secret-mailer-key",
                "MAILER_PROVIDER": "mock",
                "MAILER_FROM_NAME": "TestPrint Lab",
                "MAILER_FROM_EMAIL": "noreply@example.com",
                "MAILER_MAX_ATTACHMENT_MB": "8",
            }
            with (
                mock.patch.dict(os.environ, env_patch, clear=False),
                mock.patch.object(mailer_main, "JOBS_DIR", jobs_dir),
            ):
                client = TestClient(mailer_main.app)

                health = client.get("/health")
                self.assertEqual(health.status_code, 200)
                self.assertEqual(health.json()["provider"], "mock")
                self.assertTrue(health.json()["api_key_configured"])

                # 無憑證 / 錯誤憑證應攔截
                payload = {
                    "order_id": "CP20261119-abc123",
                    "to_email": "buyer@example.com",
                    "customer_name": "<script>alert(1)</script>",
                    "tracking_url": "javascript:alert(1)",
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

                # 確認 XSS 跳脫與惡意 tracking_url 過濾
                cfg = mailer_main.get_config()
                _, html_body, _ = mailer_main.render_order_confirmed_email(
                    mailer_main.OrderEmailPayload.model_validate(payload),
                    cfg,
                )
                self.assertNotIn("<script>", html_body)
                self.assertIn("&lt;script&gt;", html_body)
                self.assertNotIn("javascript:alert(1)", html_body)

                # 正常訂單確認信
                ok_conf = client.post("/send/order-confirmed", headers=headers, json=payload)
                self.assertEqual(ok_conf.status_code, 200, ok_conf.text)
                self.assertEqual(ok_conf.json()["provider"], "mock")

                # 完工通知含小型 .mp4 縮時附件，且寄完後 JOBS_DIR 必須完全清空
                sample_mp4 = b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 1024
                ok_comp = client.post(
                    "/send/order-completed",
                    headers=headers,
                    data={"payload": json.dumps(payload)},
                    files={"timelapse": ("timelapse_34bc10d42338.mp4", sample_mp4, "video/mp4")},
                )
                self.assertEqual(ok_comp.status_code, 200, ok_comp.text)
                body = ok_comp.json()
                self.assertTrue(body["timelapse_attached"])
                self.assertFalse(body["timelapse_compressed"])
                self.assertEqual(body["attachment_bytes"], len(sample_mp4))
                self.assertEqual(list(jobs_dir.iterdir()), [])

    def test_resend_provider_with_retry_and_attachment(self) -> None:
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
            mock.patch("mailer.main.httpx.AsyncClient.post", new=_fake_post),
            mock.patch("mailer.main.asyncio.sleep", new=mock.AsyncMock()),
        ):
            client = TestClient(mailer_main.app)
            sample_mp4 = b"\x00\x00\x00\x18ftypmp42" + b"DATA" * 64
            resp = client.post(
                "/send/order-completed",
                headers={"Authorization": "Bearer secret-mailer-key"},
                data={
                    "payload": json.dumps(
                        {
                            "order_id": "CP20261119-res001",
                            "to_email": "customer@example.com",
                            "customer_name": "林小美",
                            "tracking_url": "https://shop.example.com/order/CP20261119-res001#token=tok123",
                        }
                    )
                },
                files={"timelapse": ("tl.mp4", sample_mp4, "video/mp4")},
            )
            self.assertEqual(resp.status_code, 200, resp.text)
            self.assertEqual(call_count, 2)
            self.assertEqual(resp.json()["message_id"], "re_msg_999")
            sent_payload = captured_json[-1]
            self.assertEqual(sent_payload["to"], ["customer@example.com"])
            self.assertEqual(len(sent_payload["attachments"]), 1)
            self.assertEqual(
                base64.b64decode(sent_payload["attachments"][0]["content"]),
                sample_mp4,
            )

    def test_smtp_provider_sends_multipart_with_mp4_attachment(self) -> None:
        env_patch = {
            "MAILER_API_KEY": "secret-mailer-key",
            "MAILER_PROVIDER": "smtp",
            "MAILER_FROM_NAME": "Craft3D",
            "MAILER_FROM_EMAIL": "noreply@craft3d.example",
            "SMTP_HOST": "smtp.example.com",
            "SMTP_PORT": "587",
            "SMTP_USER": "noreply@craft3d.example",
            "SMTP_PASSWORD": "app-password-16",
            "SMTP_USE_TLS": "true",
            "SMTP_USE_SSL": "false",
        }
        sent_messages: list = []

        class _FakeSMTP:
            def __init__(self, host, port, timeout=30):
                self.host = host
                self.port = port
                self.tls_started = False
                self.logged_in = False

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def ehlo(self):
                pass

            def starttls(self):
                self.tls_started = True

            def login(self, user, pwd):
                self.logged_in = True

            def send_message(self, msg):
                sent_messages.append((self.tls_started, self.logged_in, msg))

        with (
            mock.patch.dict(os.environ, env_patch, clear=False),
            mock.patch("mailer.main.smtplib.SMTP", _FakeSMTP),
        ):
            client = TestClient(mailer_main.app)
            sample_mp4 = b"\x00\x00\x00\x18ftypmp42" + b"SMTP" * 32
            resp = client.post(
                "/send/order-completed",
                headers={"Authorization": "Bearer secret-mailer-key"},
                data={
                    "payload": json.dumps(
                        {
                            "order_id": "CP20261119-smtp01",
                            "to_email": "customer@example.com",
                        }
                    )
                },
                files={"timelapse": ("print.mp4", sample_mp4, "video/mp4")},
            )
            self.assertEqual(resp.status_code, 200, resp.text)
            self.assertEqual(len(sent_messages), 1)
            tls_started, logged_in, msg = sent_messages[0]
            self.assertTrue(tls_started)
            self.assertTrue(logged_in)
            self.assertEqual(msg["To"], "customer@example.com")
            attachments = list(msg.iter_attachments())
            self.assertEqual(len(attachments), 1)
            self.assertEqual(attachments[0].get_filename(), "print.mp4")

    def test_oversized_timelapse_compression_and_graceful_skip(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            work_dir = Path(tmpdir)
            big_file = work_dir / "big.mp4"
            big_file.write_bytes(b"X" * (2 * 1024 * 1024))  # 2MB > 1MB limit

            env_patch = {
                "MAILER_API_KEY": "secret-mailer-key",
                "MAILER_PROVIDER": "mock",
                "MAILER_MAX_ATTACHMENT_MB": "1",
            }
            with mock.patch.dict(os.environ, env_patch, clear=False):
                cfg = mailer_main.get_config()

                # 情況 1：系統無 ffmpeg -> 優雅略過附件並說明原因
                with mock.patch("mailer.main.shutil.which", return_value=None):
                    att, compressed, skip_reason = asyncio.run(
                        mailer_main.prepare_timelapse_attachment(big_file, work_dir, "big.mp4", cfg)
                    )
                    self.assertIsNone(att)
                    self.assertFalse(compressed)
                    self.assertIn("ffmpeg", skip_reason)

                # 情況 2：ffmpeg 存在且 Pass 1 成功壓縮至預算內
                async def _fake_ffmpeg(ffmpeg_bin, in_p, out_p, **kwargs):
                    out_p.write_bytes(b"COMPRESSED_MP4_DATA")
                    return True

                with (
                    mock.patch("mailer.main.shutil.which", return_value="/usr/bin/ffmpeg"),
                    mock.patch("mailer.main._probe_duration_sec", new=mock.AsyncMock(return_value=12.0)),
                    mock.patch("mailer.main._run_ffmpeg_pass", new=_fake_ffmpeg),
                ):
                    att, compressed, skip_reason = asyncio.run(
                        mailer_main.prepare_timelapse_attachment(big_file, work_dir, "big.mp4", cfg)
                    )
                    self.assertIsNotNone(att)
                    self.assertTrue(compressed)
                    self.assertEqual(skip_reason, "")
                    self.assertEqual(att.content, b"COMPRESSED_MP4_DATA")


class TestBackendNotificationIntegration(unittest.TestCase):
    """驗證後端訂單確認、Moonraker 縮時比對下載、冪等去重與管理員補寄 API。"""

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

    def test_confirmed_and_completed_notifications_idempotent_and_sanitized(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            orders_file = Path(tmpdir) / "orders.json"
            with mock.patch("app.services.orders.store.ORDERS_FILE", orders_file):
                store = LocalOrderStore()

            order_id = "CP20261119-ntf001"
            store.create(
                {
                    "id": order_id,
                    "orderId": order_id,
                    "access_token": "tok_secret_xyz",
                    "status": "queued",
                    "gcode_filename": "34bc10d42338.gcode",
                    "queue_position": 2,
                    "started_at": "2026-11-19T06:00:00+00:00",
                    "finished_at": "2026-11-19T06:10:00+00:00",
                    "customer": {
                        "name": "陳工匠",
                        "phone": "0912345678",
                        "email": "maker@example.com",
                    },
                    "shipping": {"storeName": "台大門市", "storeId": "131387"},
                    "pricing": {"weight_g": 42.5, "total_price": 165},
                }
            )

            posted_calls: list[tuple[str, dict | None, dict | None]] = []

            async def _fake_mailer_post(self_client, url, headers=None, json=None, data=None, files=None, **kwargs):
                posted_calls.append((url, json, files))
                resp = mock.MagicMock()
                resp.status_code = 200
                if url.endswith("/send/order-confirmed"):
                    resp.json.return_value = {"success": True, "provider": "mock", "message_id": "m-conf-1"}
                else:
                    resp.json.return_value = {
                        "success": True,
                        "provider": "mock",
                        "message_id": "m-comp-1",
                        "timelapse_attached": bool(files),
                        "timelapse_compressed": False,
                        "attachment_bytes": 128 if files else 0,
                    }
                return resp

            # 模擬兩次輪詢後檔案大小穩定
            list_calls = 0

            async def _fake_list_timelapse(self_client):
                nonlocal list_calls
                list_calls += 1
                return [
                    {
                        "path": "timelapse_34bc10d42338.gcode_20261119_061005.mp4",
                        "size": 128,
                        "modified": 1795068605.0,
                    }
                ]

            async def _fake_download(self_client, remote_path: str, dest_path: Path, **kwargs) -> bool:
                dest_path.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"0" * 116)
                return True

            fake_delete = mock.AsyncMock(return_value=True)

            rc_file = Path(tmpdir) / "runtime_config.json"
            from app.services.core.runtime_config import RuntimeConfigStore
            from app.services.printer.registry import printer_registry

            rc_store = RuntimeConfigStore(file_path=rc_file)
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
                mock.patch("app.services.notifications.mailer.httpx.AsyncClient.post", new=_fake_mailer_post),
                mock.patch("app.services.printer.moonraker.MoonrakerClient.list_timelapse_files", new=_fake_list_timelapse),
                mock.patch("app.services.printer.moonraker.MoonrakerClient.download_timelapse", new=_fake_download),
                mock.patch("app.services.printer.moonraker.MoonrakerClient.delete_timelapse", new=fake_delete),
            ):
                printer_registry.reload()
                # 1. 訂單確認信：第一次寄出、第二次冪等略過
                r1 = asyncio.run(backend_mailer.send_order_confirmed_email(order_id))
                self.assertTrue(r1["success"])
                r2 = asyncio.run(backend_mailer.send_order_confirmed_email(order_id))
                self.assertTrue(r2["skipped"])
                self.assertEqual(r2["reason"], "already_sent")
                self.assertEqual(len(posted_calls), 1)
                self.assertIn("#token=tok_secret_xyz", posted_calls[0][1]["tracking_url"])

                # 公開脫敏不得外洩內部 notifications 欄位
                pub = sanitize_order_for_public(store.get(order_id))
                self.assertNotIn("notifications", pub)

                # 2. 列印完工信：等待兩次穩定、下載縮時並夾帶寄出、且因設了 delete_after_send 會呼叫清理
                r_done = asyncio.run(backend_mailer.send_order_completed_email(order_id))
                self.assertTrue(r_done["success"])
                self.assertTrue(r_done["timelapse_attached"])
                self.assertGreaterEqual(list_calls, 2)
                fake_delete.assert_awaited_once_with("timelapse_34bc10d42338.gcode_20261119_061005.mp4")

                # 3. 管理員 API 權限保護與手動重寄
                api_client = TestClient(backend_app)
                self.assertIn(
                    api_client.post(
                        f"/api/v1/admin/orders/{order_id}/resend-email",
                        json={"event": "order_confirmed"},
                    ).status_code,
                    (401, 403),
                )
                resend = api_client.post(
                    f"/api/v1/admin/orders/{order_id}/resend-email",
                    headers={"Authorization": "Bearer test-admin-secret-token"},
                    json={"event": "order_confirmed"},
                )
                self.assertEqual(resend.status_code, 200, resend.text)
                self.assertTrue(resend.json()["success"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
