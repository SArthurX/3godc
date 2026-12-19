"""
Telegram Bot 通知、管理員新訂單信件與切片統計模組測試
"""

from __future__ import annotations

import asyncio
from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

from app.config import settings
from app.main import app
from app.services.core.runtime_config import RuntimeConfigStore
from app.services.notifications import telegram as tg_mod
from app.services.slicing.stats import SliceStatsStore
from mailer.config import MailerConfig
from mailer.schemas import OrderEmailPayload
from mailer.templates import render_admin_new_order_email


class FakeResponse:
    def __init__(self, status_code: int, payload: dict):
        self.status_code = status_code
        self._payload = payload
        self.content = b"{}"

    def json(self):
        return self._payload


class NotificationsAndStatsTests(unittest.TestCase):
    def test_runtime_config_masks_telegram_token(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            store = RuntimeConfigStore(Path(tmpdir) / "runtime_config.json")
            store.update(
                {
                    "notifications": {
                        "telegram_enabled": True,
                        "telegram_bot_token": "999999:TEST_SECRET_TOKEN",
                        "telegram_chat_id": "123456789",
                        "admin_order_email_enabled": True,
                    }
                }
            )
            masked = store.get_notifications_masked()
            self.assertTrue(masked["has_telegram_bot_token"])
            self.assertEqual(masked["telegram_chat_id"], "123456789")
            self.assertNotIn("telegram_bot_token", masked)

            raw = store.get_notifications()
            self.assertEqual(raw["telegram_bot_token"], "999999:TEST_SECRET_TOKEN")

            # 更新其他欄位時留空 token 須保留既有值
            store.update({"notifications": {"telegram_chat_id": "987654321"}})
            self.assertEqual(store.get_notifications()["telegram_bot_token"], "999999:TEST_SECRET_TOKEN")
            self.assertEqual(store.get_notifications()["telegram_chat_id"], "987654321")

            # 明確清除
            store.update({"notifications": {"clear_telegram_bot_token": True}})
            self.assertEqual(store.get_notifications()["telegram_bot_token"], settings.telegram_bot_token.strip())

    def test_telegram_send_and_detect_chat_id(self):
        captured: dict = {}

        class MockAsyncClient:
            def __init__(self, *args, **kwargs):
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return None

            async def post(self, url, json=None):
                captured["post_url"] = url
                captured["post_json"] = json
                return FakeResponse(200, {"ok": True, "result": {"message_id": 1}})

            async def get(self, url, params=None):
                captured["get_url"] = url
                return FakeResponse(
                    200,
                    {
                        "ok": True,
                        "result": [
                            {
                                "update_id": 100,
                                "message": {
                                    "chat": {"id": 55667788, "type": "private", "first_name": "SX"},
                                    "text": "/start",
                                },
                            }
                        ],
                    },
                )

        with patch.object(tg_mod.httpx, "AsyncClient", MockAsyncClient):
            detected = asyncio.run(tg_mod.detect_telegram_chat_id(bot_token="111:FAKE"))
            self.assertEqual(detected["chat_id"], "55667788")
            self.assertEqual(detected["label"], "SX")

            ok = asyncio.run(
                tg_mod.send_telegram_message(
                    "<b>Test</b>",
                    bot_token="111:FAKE",
                    chat_id="55667788",
                    require_enabled=False,
                )
            )
            self.assertTrue(ok)
            self.assertEqual(captured["post_json"]["chat_id"], "55667788")
            self.assertEqual(captured["post_json"]["parse_mode"], "HTML")

    def test_render_admin_new_order_email(self):
        cfg = MailerConfig(
            provider="mock",
            api_key="test",
            from_email="noreply@example.com",
            from_name="CloudPrint 3D",
            resend_api_key="",
            smtp_host="",
            smtp_port=587,
            smtp_user="",
            smtp_password="",
            smtp_use_tls=True,
            smtp_use_ssl=False,
            reply_to="",
        )
        payload = OrderEmailPayload(
            order_id="CP20261219-abcdef",
            to_email="service@example.com",
            customer_name="王小明",
            total_price=240,
            weight_g=42.5,
            estimated_print_time_human="約 1 小時 30 分鐘",
            material_label="PETG Matte",
            store_name="松江門市",
            store_id="123456",
            admin_url="https://cloudprint.quantumiceball.com/admin",
        )
        subject, html_body, text_body = render_admin_new_order_email(payload, cfg)
        self.assertIn("CP20261219-abcdef", subject)
        self.assertIn("240", subject)
        self.assertIn("王小明", html_body)
        self.assertIn("PETG Matte", html_body)
        self.assertIn("https://cloudprint.quantumiceball.com/admin", text_body)

    def test_slice_stats_store_aggregation_and_privacy(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            store = SliceStatsStore(Path(tmpdir) / "slice_stats.json")
            store.record(
                source="edge_orca",
                status="ok",
                client_ip="1.2.3.4",
                filename="vase.stl",
                weight_g=35.0,
                print_time_sec=3600,
                total_price=195,
            )
            store.record(
                source="edge_d1_cache",
                status="ok",
                client_ip="1.2.3.4",
                filename="vase.stl",
                weight_g=35.0,
                print_time_sec=3600,
                total_price=195,
            )
            store.record(
                source="backend",
                status="ok",
                client_ip="5.6.7.8",
                filename="tray.3mf",
                weight_g=80.0,
                print_time_sec=5400,
                total_price=345,
            )
            store.record(
                source="edge_orca",
                status="error",
                client_ip="9.9.9.9",
                filename="broken.stl",
            )

            raw_text = (Path(tmpdir) / "slice_stats.json").read_text(encoding="utf-8")
            self.assertNotIn("1.2.3.4", raw_text)
            self.assertNotIn("5.6.7.8", raw_text)

            summary = store.get_summary(paid_order_count=1, today_paid_orders=1, days=14)
            self.assertEqual(summary["all_time"]["total"], 3)
            self.assertEqual(summary["all_time"]["cache_hits"], 1)
            self.assertEqual(summary["all_time"]["compute"], 2)
            self.assertEqual(summary["all_time"]["failed"], 1)
            self.assertEqual(summary["today"]["unique_visitors"], 3)
            self.assertEqual(summary["today"]["paid_orders"], 1)
            self.assertEqual(len(summary["daily_series"]), 14)
            self.assertAlmostEqual(summary["all_time"]["conversion_rate_pct"], 33.3, places=1)

    def test_internal_slice_stats_endpoint_auth_and_admin_stats_api(self):
        client = TestClient(app)
        with tempfile.TemporaryDirectory() as tmpdir:
            temp_stats = SliceStatsStore(Path(tmpdir) / "slice_stats.json")
            with (
                patch.object(settings, "admin_token", "test-admin-secret"),
                patch.object(settings, "orca_api_key", "test-orca-secret"),
                patch("app.api.v1.slice.slice_stats", temp_stats),
                patch("app.api.v1.admin.slice_stats", temp_stats),
            ):
                # 未帶金鑰應回 403
                bad_resp = client.post(
                    "/api/v1/internal/slice-stats/record",
                    json={"source": "edge_orca", "status": "ok", "filename": "cube.stl"},
                )
                self.assertEqual(bad_resp.status_code, 403)

                # 正確 ORCA_API_KEY 寫入成功
                ok_resp = client.post(
                    "/api/v1/internal/slice-stats/record",
                    headers={"Authorization": "Bearer test-orca-secret"},
                    json={
                        "source": "edge_r2_cache",
                        "status": "ok",
                        "client_ip": "203.0.113.10",
                        "filename": "cube.stl",
                        "weight_g": 20.0,
                        "total_price": 140,
                    },
                )
                self.assertEqual(ok_resp.status_code, 200)

                # 管理員查詢統計
                stats_resp = client.get(
                    "/api/v1/admin/stats/slices?days=14",
                    headers={"Authorization": "Bearer test-admin-secret"},
                )
                self.assertEqual(stats_resp.status_code, 200)
                body = stats_resp.json()
                self.assertEqual(body["all_time"]["total"], 1)
                self.assertEqual(body["all_time"]["cache_hits"], 1)


if __name__ == "__main__":
    unittest.main()
