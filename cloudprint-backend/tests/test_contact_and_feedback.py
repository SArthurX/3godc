"""
CloudPrint Backend & Mailer — Contact Form, Order Feedback & Shipping Correction Tests
"""

from __future__ import annotations

import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

from fastapi import FastAPI
from fastapi.testclient import TestClient

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.api.v1 import contact as contact_mod
from app.api.v1 import orders as orders_mod
from app.config import settings
from app.main import app as backend_app
from app.services.core.runtime_config import RuntimeConfigStore
from app.services.notifications import mailer as backend_mailer
from app.services.orders.store import LocalOrderStore
from mailer import config as mailer_config
from mailer import main as mailer_main
from mailer import schemas as mailer_schemas
from mailer import templates as mailer_templates


def _make_contact_test_app() -> FastAPI:
    test_app = FastAPI()
    test_app.include_router(contact_mod.router, prefix="/api/v1")
    return test_app


class TestMailerContactAndFeedbackEndpoints(unittest.TestCase):
    """驗證 mailer 微服務 /send/contact-inquiry 與 /send/order-feedback 端點、樣板防注入與 reply_to。"""

    def test_contact_inquiry_and_order_feedback_mock_delivery(self) -> None:
        env_patch = {
            "MAILER_API_KEY": "secret-mailer-key",
            "MAILER_PROVIDER": "mock",
            "MAILER_FROM_NAME": "TestPrint Lab",
            "MAILER_FROM_EMAIL": "noreply@example.com",
            "MAILER_REPLY_TO": "default-reply@example.com",
        }
        headers = {"Authorization": "Bearer secret-mailer-key"}
        with mock.patch.dict(os.environ, env_patch, clear=False):
            client = TestClient(mailer_main.app)

            inquiry_payload = {
                "to_email": "studio@example.com",
                "sender_name": "王小明<script>alert(1)</script>",
                "sender_email": "visitor@example.com",
                "subject": "客製模型詢問",
                "message": "請問 PLA 黑色有現貨嗎？\n謝謝！<img src=x onerror=alert(1)>",
                "brand_name": "Craft3D",
            }
            self.assertEqual(client.post("/send/contact-inquiry", json=inquiry_payload).status_code, 401)
            self.assertEqual(
                client.post(
                    "/send/contact-inquiry",
                    headers={"Authorization": "Bearer wrong-key"},
                    json=inquiry_payload,
                ).status_code,
                403,
            )

            bad_inquiry = dict(inquiry_payload, sender_email="bad@example.com\r\nBcc: evil@example.com")
            self.assertEqual(
                client.post("/send/contact-inquiry", headers=headers, json=bad_inquiry).status_code,
                422,
            )

            with mock.patch("mailer.main.dispatch_email", wraps=mailer_main.dispatch_email) as spy_dispatch:
                ok_inq = client.post("/send/contact-inquiry", headers=headers, json=inquiry_payload)
                self.assertEqual(ok_inq.status_code, 200, ok_inq.text)
                body = ok_inq.json()
                self.assertTrue(body["success"])
                self.assertEqual(body["event"], "contact_inquiry")
                self.assertEqual(body["provider"], "mock")
                spy_dispatch.assert_awaited_once()
                self.assertEqual(spy_dispatch.call_args.kwargs.get("reply_to"), "visitor@example.com")

            cfg = mailer_config.get_config()
            subj, html_body, text_body = mailer_templates.render_contact_inquiry_email(
                mailer_schemas.ContactInquiryPayload.model_validate(inquiry_payload),
                cfg,
            )
            self.assertIn("客製模型詢問", subj)
            self.assertNotIn("<script>", html_body)
            self.assertNotIn("<img", html_body)
            self.assertIn("&lt;script&gt;", html_body)
            self.assertIn("visitor@example.com", html_body)
            self.assertIn("visitor@example.com", text_body)

            feedback_payload = {
                "to_email": "studio@example.com",
                "order_id": "CP20261201-fb01",
                "customer_name": "林小美<script>",
                "comment": "表面超細緻！<script>alert(2)</script>",
                "tags": ["做工精細", "包裝完整"],
                "brand_name": "Craft3D",
                "admin_url": "https://shop.example.com/admin",
            }
            self.assertEqual(client.post("/send/order-feedback", json=feedback_payload).status_code, 401)
            ok_fb = client.post("/send/order-feedback", headers=headers, json=feedback_payload)
            self.assertEqual(ok_fb.status_code, 200, ok_fb.text)
            fb_body = ok_fb.json()
            self.assertTrue(fb_body["success"])
            self.assertEqual(fb_body["event"], "order_feedback")
            self.assertEqual(fb_body["order_id"], "CP20261201-fb01")
            self.assertEqual(fb_body["provider"], "mock")

            fb_subj, fb_html, fb_text = mailer_templates.render_order_feedback_email(
                mailer_schemas.OrderFeedbackNotifyPayload.model_validate(feedback_payload),
                cfg,
            )
            self.assertIn("顧客成品回饋", fb_subj)
            self.assertIn("CP20261201-fb01", fb_subj)
            self.assertNotIn("<script>", fb_html)
            self.assertIn("做工精細", fb_html)
            self.assertIn("https://shop.example.com/admin", fb_html)
            self.assertIn("CP20261201-fb01", fb_text)

    def test_resend_provider_uses_reply_to_override(self) -> None:
        env_patch = {
            "MAILER_API_KEY": "secret-mailer-key",
            "MAILER_PROVIDER": "resend",
            "MAILER_FROM_NAME": "Craft3D",
            "MAILER_FROM_EMAIL": "noreply@craft3d.example",
            "MAILER_REPLY_TO": "studio-default@craft3d.example",
            "RESEND_API_KEY": "re_test_123",
        }
        captured: list[dict] = []

        async def _fake_post(self_client, url, headers=None, json=None, **kwargs):
            captured.append(json)
            resp = mock.MagicMock()
            resp.status_code = 200
            resp.text = '{"id":"re_msg_contact"}'
            resp.json.return_value = {"id": "re_msg_contact"}
            return resp

        with (
            mock.patch.dict(os.environ, env_patch, clear=False),
            mock.patch("mailer.providers.httpx.AsyncClient.post", new=_fake_post),
        ):
            client = TestClient(mailer_main.app)
            resp = client.post(
                "/send/contact-inquiry",
                headers={"Authorization": "Bearer secret-mailer-key"},
                json={
                    "to_email": "studio@craft3d.example",
                    "sender_name": "陳大明",
                    "sender_email": "sender@customer.example",
                    "subject": "報價詢問",
                    "message": "請問大量列印是否有折扣？",
                },
            )
            self.assertEqual(resp.status_code, 200, resp.text)
            self.assertEqual(len(captured), 1)
            self.assertEqual(captured[0]["reply_to"], "sender@customer.example")


class TestContactApi(unittest.TestCase):
    """驗證 POST /api/v1/contact 與後端 send_contact_inquiry_email 邏輯。"""

    def setUp(self) -> None:
        contact_mod._contact_ip_history.clear()
        self.app = _make_contact_test_app()
        self.client = TestClient(self.app)

    def test_contact_success_verifies_reply_to_and_service_email(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            rc_store = RuntimeConfigStore(Path(tmpdir) / "runtime_config.json")
            rc_store.update({"site": {"contact_email": "service@studio.example"}})

            captured_mailer_calls: list[dict] = []

            async def _fake_post(self_client, url, headers=None, json=None, **kwargs):
                captured_mailer_calls.append({"url": url, "headers": headers, "json": json})
                resp = mock.MagicMock()
                resp.status_code = 200
                resp.text = '{"success":true}'
                resp.json.return_value = {"success": True, "provider": "mock", "message_id": "mock-1"}
                return resp

            with (
                mock.patch.object(backend_mailer, "runtime_config", rc_store),
                mock.patch.object(settings, "mailer_url", "http://mailer.local:8010"),
                mock.patch.object(settings, "mailer_api_key", "key-123"),
                mock.patch("app.services.notifications.mailer.httpx.AsyncClient.post", new=_fake_post),
            ):
                resp = self.client.post(
                    "/api/v1/contact",
                    json={
                        "name": "  張三  ",
                        "email": "zhang@example.com",
                        "subject": "模型尺寸問題",
                        "message": "請問 25x25x25cm 是否可以印製？",
                        "website": "",
                    },
                )
                self.assertEqual(resp.status_code, 200, resp.text)
                self.assertTrue(resp.json()["success"])
                self.assertEqual(len(captured_mailer_calls), 1)
                sent_json = captured_mailer_calls[0]["json"]
                self.assertEqual(sent_json["to_email"], "service@studio.example")
                self.assertEqual(sent_json["sender_email"], "zhang@example.com")
                self.assertEqual(sent_json["sender_name"], "張三")

                # 進階端到端驗證：直接送到 mailer_main.app 確認 reply_to = zhang@example.com
                with mock.patch.dict(
                    os.environ,
                    {"MAILER_API_KEY": "key-123", "MAILER_PROVIDER": "mock"},
                    clear=False,
                ):
                    mailer_client = TestClient(mailer_main.app)
                    with mock.patch("mailer.main.dispatch_email", wraps=mailer_main.dispatch_email) as spy_dispatch:
                        m_resp = mailer_client.post(
                            "/send/contact-inquiry",
                            headers=captured_mailer_calls[0]["headers"],
                            json=sent_json,
                        )
                        self.assertEqual(m_resp.status_code, 200, m_resp.text)
                        self.assertEqual(spy_dispatch.call_args.kwargs.get("reply_to"), "zhang@example.com")

    def test_contact_honeypot_silent_accept(self) -> None:
        with mock.patch("app.api.v1.contact.send_contact_inquiry_email", new=mock.AsyncMock()) as spy_send:
            resp = self.client.post(
                "/api/v1/contact",
                json={
                    "name": "Bot",
                    "email": "bot@spam.example",
                    "subject": "Buy now",
                    "message": "This is a spam bot message.",
                    "website": "https://spam.example",
                },
            )
            self.assertEqual(resp.status_code, 200, resp.text)
            self.assertTrue(resp.json()["success"])
            spy_send.assert_not_awaited()

    def test_contact_invalid_email_returns_422(self) -> None:
        resp = self.client.post(
            "/api/v1/contact",
            json={
                "name": "測試用戶",
                "email": "not-an-email",
                "subject": "測試",
                "message": "這是一段測試詢問內容。",
            },
        )
        self.assertEqual(resp.status_code, 422)

    def test_contact_rate_limit_429_and_unconfigured_503(self) -> None:
        with mock.patch(
            "app.api.v1.contact.send_contact_inquiry_email",
            new=mock.AsyncMock(return_value=(True, "")),
        ):
            payload = {
                "name": "王先生",
                "email": "wang@example.com",
                "subject": "詢問",
                "message": "請問今天有營業嗎？謝謝您。",
            }
            self.assertEqual(self.client.post("/api/v1/contact", json=payload).status_code, 200)
            self.assertEqual(self.client.post("/api/v1/contact", json=payload).status_code, 200)
            rate_limited = self.client.post("/api/v1/contact", json=payload)
            self.assertEqual(rate_limited.status_code, 429)

        contact_mod._contact_ip_history.clear()
        with tempfile.TemporaryDirectory() as tmpdir:
            rc_store = RuntimeConfigStore(Path(tmpdir) / "runtime_config.json")
            with (
                mock.patch.object(backend_mailer, "runtime_config", rc_store),
                mock.patch.object(settings, "mailer_url", ""),
                mock.patch.object(settings, "cf_access_allowed_emails", ""),
            ):
                unconfigured = self.client.post("/api/v1/contact", json=payload)
                self.assertEqual(unconfigured.status_code, 503)

    def test_resolve_service_email_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            rc_store = RuntimeConfigStore(Path(tmpdir) / "runtime_config.json")
            with (
                mock.patch.object(backend_mailer, "runtime_config", rc_store),
                mock.patch.object(settings, "cf_access_allowed_emails", "admin1@example.com, admin2@example.com"),
            ):
                self.assertEqual(backend_mailer._resolve_service_email(), "admin1@example.com")
                rc_store.update({"site": {"contact_email": "support@example.com"}})
                self.assertEqual(backend_mailer._resolve_service_email(), "support@example.com")


class TestOrderFeedbackAndShippingApi(unittest.TestCase):
    """驗證 POST /api/v1/orders/{id}/feedback 與 PUT /api/v1/orders/{id}/shipping。"""

    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.store = LocalOrderStore()
        self.store._orders = {}
        self.store._tokens = {}
        self.store._save = lambda: None  # type: ignore[method-assign]

        self.store.create(
            {
                "id": "CP-QUEUED",
                "orderId": "CP-QUEUED",
                "access_token": "tok-queued-123456",
                "status": "queued",
                "customer": {"name": "排隊客", "phone": "0912345678", "email": "q@example.com"},
                "shipping": {
                    "method": "7-ELEVEN 店到店門市取貨",
                    "storeName": "舊門市",
                    "storeId": "111111",
                    "storeAddress": "台北市舊地址",
                    "combineNotes": "",
                },
            }
        )
        self.store.create(
            {
                "id": "CP-DONE",
                "orderId": "CP-DONE",
                "access_token": "tok-done-123456",
                "status": "completed",
                "customer": {"name": "完工客", "phone": "0922334455", "email": "d@example.com"},
                "shipping": {
                    "method": "7-ELEVEN 店到店門市取貨",
                    "storeName": "忠孝門市",
                    "storeId": "222222",
                    "storeAddress": "台北市忠孝東路",
                    "combineNotes": "",
                },
            }
        )
        self.store.create(
            {
                "id": "CP-SHIPPED",
                "orderId": "CP-SHIPPED",
                "access_token": "tok-shipped-123456",
                "status": "shipped",
                "customer": {"name": "出貨客", "phone": "0933445566", "email": "s@example.com"},
                "shipping": {
                    "method": "7-ELEVEN 店到店門市取貨",
                    "storeName": "信義門市",
                    "storeId": "333333",
                    "storeAddress": "台北市信義路",
                    "combineNotes": "",
                },
            }
        )

        self.store_patch = mock.patch.object(orders_mod, "order_store", self.store)
        self.mailer_store_patch = mock.patch.object(backend_mailer, "order_store", self.store)
        self.store_patch.start()
        self.mailer_store_patch.start()
        self.client = TestClient(backend_app)

    def tearDown(self) -> None:
        self.store_patch.stop()
        self.mailer_store_patch.stop()
        self.tmpdir.cleanup()

    def test_feedback_authorization_status_and_persistence(self) -> None:
        # 錯誤 Token -> 404
        wrong_resp = self.client.post(
            "/api/v1/orders/CP-DONE/feedback",
            headers={"X-CloudPrint-Client": "1", "X-Order-Token": "wrong-token"},
            json={"comment": "很棒"},
        )
        self.assertEqual(wrong_resp.status_code, 404)

        # queued 狀態不可回饋 -> 409
        queued_resp = self.client.post(
            "/api/v1/orders/CP-QUEUED/feedback",
            headers={"X-CloudPrint-Client": "1", "X-Order-Token": "tok-queued-123456"},
            json={"comment": "還沒印好"},
        )
        self.assertEqual(queued_resp.status_code, 409)

        # 標籤與留言皆為空 -> 422
        empty_resp = self.client.post(
            "/api/v1/orders/CP-DONE/feedback",
            headers={"X-CloudPrint-Client": "1", "X-Order-Token": "tok-done-123456"},
            json={"comment": "   ", "tags": []},
        )
        self.assertEqual(empty_resp.status_code, 422)

        # completed 狀態可回饋並持久化
        with mock.patch("app.api.v1.orders.schedule_order_feedback_email") as spy_sched:
            ok_resp = self.client.post(
                "/api/v1/orders/CP-DONE/feedback",
                headers={"X-CloudPrint-Client": "1", "X-Order-Token": "tok-done-123456"},
                json={
                    "comment": "  層紋非常細緻，公差精準！  ",
                    "tags": ["做工精細", "做工精細", "出貨迅速", "", "tag3", "tag4", "tag5", "tag6", "tag7", "tag8", "tag9"],
                },
            )
            self.assertEqual(ok_resp.status_code, 200, ok_resp.text)
            body = ok_resp.json()
            self.assertTrue(body["success"])
            fb = body["feedback"]
            self.assertNotIn("rating", fb)
            self.assertEqual(fb["comment"], "層紋非常細緻，公差精準！")
            self.assertEqual(len(fb["tags"]), 8)
            self.assertEqual(fb["tags"][0], "做工精細")
            self.assertTrue(fb["submitted_at"])
            self.assertEqual(self.store.get("CP-DONE")["feedback"], fb)
            spy_sched.assert_called_once_with("CP-DONE", fb)

        # shipped 狀態亦可回饋，且重複送出保留原 submitted_at
        with mock.patch("app.api.v1.orders.schedule_order_feedback_email"):
            shipped_resp = self.client.post(
                "/api/v1/orders/CP-SHIPPED/feedback",
                headers={"X-CloudPrint-Client": "1"},
                json={"comment": "包裝用心", "token": "tok-shipped-123456"},
            )
            self.assertEqual(shipped_resp.status_code, 200, shipped_resp.text)
            first_sub = shipped_resp.json()["feedback"]["submitted_at"]

            shipped_resp2 = self.client.post(
                "/api/v1/orders/CP-SHIPPED/feedback",
                headers={"X-CloudPrint-Client": "1"},
                json={"comment": "補充：實際組裝完美！", "phone": "0933445566"},
            )
            self.assertEqual(shipped_resp2.status_code, 200, shipped_resp2.text)
            self.assertEqual(shipped_resp2.json()["feedback"]["submitted_at"], first_sub)

    def test_shipping_correction_authorization_status_and_persistence(self) -> None:
        # 錯誤 Token -> 404
        wrong_resp = self.client.put(
            "/api/v1/orders/CP-QUEUED/shipping",
            headers={"X-CloudPrint-Client": "1", "X-Order-Token": "bad-token"},
            json={"shipping_store_name": "新門市"},
        )
        self.assertEqual(wrong_resp.status_code, 404)

        # shipped 狀態不可更改 -> 409
        shipped_resp = self.client.put(
            "/api/v1/orders/CP-SHIPPED/shipping",
            headers={"X-CloudPrint-Client": "1", "X-Order-Token": "tok-shipped-123456"},
            json={"shipping_store_name": "新門市"},
        )
        self.assertEqual(shipped_resp.status_code, 409)

        # 電話格式無效 -> 422
        bad_phone_resp = self.client.put(
            "/api/v1/orders/CP-QUEUED/shipping",
            headers={"X-CloudPrint-Client": "1", "X-Order-Token": "tok-queued-123456"},
            json={"customer_phone": "12345"},
        )
        self.assertEqual(bad_phone_resp.status_code, 422)

        # queued 狀態更新門市與備註成功
        ok_queued = self.client.put(
            "/api/v1/orders/CP-QUEUED/shipping",
            headers={"X-CloudPrint-Client": "1", "X-Order-Token": "tok-queued-123456"},
            json={
                "customer_name": "新收件人",
                "customer_phone": "0988-777-666",
                "shipping_store_name": "公館門市",
                "shipping_store_id": "998877",
                "shipping_store_address": "台北市羅斯福路四段",
                "combine_notes": "請與前單合併寄出",
            },
        )
        self.assertEqual(ok_queued.status_code, 200, ok_queued.text)
        data = ok_queued.json()
        self.assertTrue(data["success"])
        self.assertEqual(data["order"]["shipping"]["storeName"], "公館門市")
        self.assertEqual(data["order"]["shipping"]["storeId"], "998877")
        self.assertEqual(data["order"]["shipping"]["storeAddress"], "台北市羅斯福路四段")
        self.assertEqual(data["order"]["shipping"]["combineNotes"], "請與前單合併寄出")
        self.assertTrue(data["order"]["shipping_updated_at"])
        self.assertNotIn("access_token", data["order"])

        raw_updated = self.store.get("CP-QUEUED")
        self.assertEqual(raw_updated["customer"]["name"], "新收件人")
        self.assertEqual(raw_updated["customer"]["phone"], "0988777666")
        self.assertEqual(raw_updated["shipping"]["storeName"], "公館門市")

        # completed 狀態亦允許於出貨前更正門市
        ok_done = self.client.put(
            "/api/v1/orders/CP-DONE/shipping",
            headers={"X-CloudPrint-Client": "1"},
            json={
                "token": "tok-done-123456",
                "shipping_store_name": "科技大樓門市",
                "shipping_store_id": "131387",
            },
        )
        self.assertEqual(ok_done.status_code, 200, ok_done.text)
        self.assertEqual(self.store.get("CP-DONE")["shipping"]["storeId"], "131387")


if __name__ == "__main__":
    unittest.main()
