"""
合併訂單免運驗證與結帳權威計價測試
"""

from __future__ import annotations

from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

from app.main import app
from app.services.orders import store as store_mod


_SAFE_GCODE = (
    "; filament used [g] = 40.0\n"
    "; estimated printing time (normal mode) = 1h 0m 0s\n"
    "G28\n"
    "G1 X10 Y10 Z0.2 E1.0 F1200\n"
)


class CombineOrderShippingTests(unittest.TestCase):
    def test_validate_and_checkout_combine_order_free_shipping(self):
        client = TestClient(app)
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_path = Path(tmpdir)
            gcode_path = tmp_path / "a1b2c3d4e5f6.gcode"
            gcode_path.write_text(_SAFE_GCODE, encoding="utf-8")

            with (
                patch.object(store_mod, "DATA_DIR", tmp_path),
                patch.object(store_mod, "ORDERS_FILE", tmp_path / "orders.json"),
            ):
                temp_store = store_mod.LocalOrderStore()

                # 建立一筆已付款未出貨主訂單 (queued) 與一筆已出貨訂單 (shipped)
                temp_store.create(
                    {
                        "id": "CP20261219-parent",
                        "orderId": "CP20261219-parent",
                        "access_token": "tok-parent",
                        "status": "queued",
                        "customer": {"name": "林小美", "phone": "0912345678", "email": "a@example.com"},
                        "shipping": {
                            "storeId": "170607",
                            "storeName": "統一超商 忠孝門市",
                            "storeAddress": "台北市大安區忠孝東路四段181號",
                        },
                    }
                )
                temp_store.create(
                    {
                        "id": "CP20261219-shipped",
                        "orderId": "CP20261219-shipped",
                        "access_token": "tok-shipped",
                        "status": "shipped",
                        "customer": {"name": "林小美", "phone": "0912345678", "email": "a@example.com"},
                        "shipping": {"storeId": "170607", "storeName": "統一超商 忠孝門市"},
                    }
                )

                with (
                    patch("app.commerce.router.order_store", temp_store),
                    patch("app.commerce.router.get_payment_gateway", return_value=None),
                    patch("app.commerce.router.resolve_or_download_gcode", new=AsyncMock(return_value=gcode_path)),
                    patch("app.commerce.router.schedule_order_confirmed_email"),
                    patch("app.commerce.router.schedule_auto_dispatch_for_order"),
                ):
                    headers = {"X-CloudPrint-Client": "1"}

                    # 1. 同門號 + 未出貨主單 -> 驗證通過並回傳門市
                    ok_val = client.post(
                        "/api/v1/commerce/combine/validate",
                        headers=headers,
                        json={"order_id": "CP20261219-parent", "phone": "0912345678"},
                    )
                    self.assertEqual(ok_val.status_code, 200)
                    vbody = ok_val.json()
                    self.assertTrue(vbody["valid"])
                    self.assertEqual(vbody["order_id"], "CP20261219-parent")
                    self.assertEqual(vbody["store"]["storeId"], "170607")

                    # 2. 不同門號 -> 驗證失敗（不外洩原單資訊）
                    wrong_phone = client.post(
                        "/api/v1/commerce/combine/validate",
                        headers=headers,
                        json={"order_id": "CP20261219-parent", "phone": "0988777666"},
                    )
                    self.assertEqual(wrong_phone.status_code, 200)
                    self.assertFalse(wrong_phone.json()["valid"])

                    # 3. 已出貨訂單 -> 驗證失敗
                    shipped_val = client.post(
                        "/api/v1/commerce/combine/validate",
                        headers=headers,
                        json={"order_id": "CP20261219-shipped", "phone": "0912345678"},
                    )
                    self.assertEqual(shipped_val.status_code, 200)
                    self.assertFalse(shipped_val.json()["valid"])
                    self.assertIn("已經出貨", shipped_val.json()["detail"])

                    # 4. 結帳帶入合法合併主單 -> 運費強制為 0 且自動同步主單門市
                    checkout_ok = client.post(
                        "/api/v1/commerce/checkout",
                        headers=headers,
                        json={
                            "gcode_filename": "a1b2c3d4e5f6.gcode",
                            "customer_name": "林小美",
                            "customer_phone": "0912345678",
                            "customer_email": "a@example.com",
                            "combine_order_id": "CP20261219-parent",
                            "shipping_store_id": "",
                            "shipping_store_name": "",
                        },
                    )
                    self.assertEqual(checkout_ok.status_code, 200)
                    cbody = checkout_ok.json()
                    self.assertEqual(cbody["pricing"]["shipping_cost"], 0)
                    self.assertTrue(cbody["pricing"]["combine_shipping_applied"])
                    self.assertEqual(cbody["pricing"]["total_price"], cbody["pricing"]["material_cost"])

                    saved_child = temp_store.get(cbody["order_id"])
                    self.assertIsNotNone(saved_child)
                    self.assertEqual(saved_child["combine_order_id"], "CP20261219-parent")
                    self.assertEqual(saved_child["shipping"]["storeId"], "170607")
                    self.assertEqual(saved_child["shipping"]["storeName"], "統一超商 忠孝門市")

                    # 5. 結帳帶入已出貨訂單 -> 伺服器權威拒絕 (HTTP 400)
                    checkout_bad = client.post(
                        "/api/v1/commerce/checkout",
                        headers=headers,
                        json={
                            "gcode_filename": "a1b2c3d4e5f6.gcode",
                            "customer_name": "林小美",
                            "customer_phone": "0912345678",
                            "customer_email": "a@example.com",
                            "combine_order_id": "CP20261219-shipped",
                            "shipping_store_id": "170607",
                            "shipping_store_name": "統一超商 忠孝門市",
                        },
                    )
                    self.assertEqual(checkout_bad.status_code, 400)


if __name__ == "__main__":
    unittest.main()
