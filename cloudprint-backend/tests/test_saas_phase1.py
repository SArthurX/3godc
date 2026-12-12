"""
CloudPrint SaaS Phase 1 — Multi-Tenant Isolation, Auth, 3-Tier Plans & Storefront Tests
"""

from __future__ import annotations

import asyncio
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest import mock

from fastapi.testclient import TestClient

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.api.v1 import dashboard as dashboard_mod
from app.api.v1 import shops as shops_mod
from app.config import settings
from app.db import base as db_base
from app.main import app
from app.services.security.rate_limit import (
    login_limiter,
    order_lookup_limiter,
    register_limiter,
    shop_quote_limiter,
)


def _make_cube_stl(size: float = 30.0) -> bytes:
    s = float(size)
    v = [
        (0.0, 0.0, 0.0), (s, 0.0, 0.0), (s, s, 0.0), (0.0, s, 0.0),
        (0.0, 0.0, s), (s, 0.0, s), (s, s, s), (0.0, s, s),
    ]
    faces = [
        (0, 2, 1), (0, 3, 2), (4, 5, 6), (4, 6, 7),
        (0, 1, 5), (0, 5, 4), (2, 3, 7), (2, 7, 6),
        (0, 4, 7), (0, 7, 3), (1, 2, 6), (1, 6, 5),
    ]
    buf = bytearray(b"saas test cube".ljust(80, b"\0"))
    buf += struct.pack("<I", len(faces))
    tri_struct = struct.Struct("<12fH")
    for a, b, c in faces:
        buf += tri_struct.pack(0.0, 0.0, 0.0, *v[a], *v[b], *v[c], 0)
    return bytes(buf)


class TestSaaSPhase1MultiTenant(unittest.TestCase):
    def test_end_to_end_multi_tenant_isolation_and_three_tier_plans(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_root = Path(tmpdir)
            db_url = f"sqlite+aiosqlite:///{tmp_root / 'saas_test.db'}"
            tenant_storage = tmp_root / "tenants"

            asyncio.run(db_base.reset_engine())
            for lim in (login_limiter, register_limiter, order_lookup_limiter, shop_quote_limiter):
                lim.reset()

            try:
                with (
                    mock.patch.object(settings, "database_url", db_url),
                    mock.patch.object(settings, "environment", "development"),
                    mock.patch.object(settings, "jwt_secret", "test-saas-jwt-secret-key-at-least-32-chars"),
                    mock.patch.object(settings, "secret_encryption_key", "test-saas-enc-secret-key"),
                    mock.patch.object(settings, "mock_slicer", True),
                    mock.patch.object(settings, "gcode_dir", str(tmp_root / "gcodes")),
                    mock.patch.object(dashboard_mod, "TENANT_STORAGE_ROOT", tenant_storage),
                    mock.patch.object(shops_mod, "TENANT_STORAGE_ROOT", tenant_storage),
                ):
                    asyncio.run(db_base.init_db(db_url))

                    client_a = TestClient(app)
                    client_b = TestClient(app)
                    public_client = TestClient(app)
                    csrf = {"X-CloudPrint-Client": "1"}

                    # 1. Register Tenant A (free) and Tenant B (will upgrade to pro)
                    reg_a = client_a.post(
                        "/api/v1/auth/register",
                        headers=csrf,
                        json={
                            "email": "alice@example.com",
                            "password": "password1234",
                            "display_name": "Alice",
                            "shop_name": "Alpha 3D Lab",
                            "shop_slug": "alpha-3d",
                            "region": "TW",
                            "currency": "TWD",
                        },
                    )
                    self.assertEqual(reg_a.status_code, 201, reg_a.text)
                    self.assertEqual(reg_a.json()["tenant"]["plan"], "free")
                    self.assertEqual(reg_a.json()["entitlements"]["quote_engine"], "geometric")

                    reg_b = client_b.post(
                        "/api/v1/auth/register",
                        headers=csrf,
                        json={
                            "email": "bob@example.com",
                            "password": "password5678",
                            "display_name": "Bob",
                            "shop_name": "Beta Pro Studio",
                            "shop_slug": "beta-studio",
                            "region": "TW",
                            "currency": "TWD",
                        },
                    )
                    self.assertEqual(reg_b.status_code, 201, reg_b.text)

                    # 2. CSRF defense-in-depth: Cookie-authenticated mutation WITHOUT X-CloudPrint-Client must fail (403)
                    no_csrf = client_a.post(
                        "/api/v1/dashboard/printers",
                        json={"code": "no-csrf", "name": "No CSRF", "driver_type": "manual"},
                    )
                    self.assertEqual(no_csrf.status_code, 403)

                    # 2b. Free plan blocks agent_ws printer
                    blocked_agent = client_a.post(
                        "/api/v1/dashboard/printers",
                        headers=csrf,
                        json={"code": "voron-1", "name": "Voron 2.4", "driver_type": "agent_ws"},
                    )
                    self.assertEqual(blocked_agent.status_code, 403)

                    # 3. Tenant A configures BYOG ECPay secrets -> stored encrypted, returned masked
                    upd_a = client_a.put(
                        "/api/v1/dashboard/tenant",
                        headers=csrf,
                        json={
                            "commerce_config": {"payment_provider": "none"},
                            "commerce_secrets": {
                                "ecpay_merchant_id": "3002607",
                                "ecpay_hash_key": "super-secret-hash-key",
                                "ecpay_hash_iv": "super-secret-hash-iv",
                            },
                        },
                    )
                    self.assertEqual(upd_a.status_code, 200, upd_a.text)
                    self.assertTrue(upd_a.json()["tenant"]["secrets_status"]["ecpay_configured"])
                    self.assertNotIn("super-secret-hash-key", upd_a.text)

                    # 4. Tenant A (free) quote uses geometric estimator & forbids gcode download
                    stl_bytes = _make_cube_stl(40.0)
                    q_a = public_client.post(
                        "/api/v1/shops/alpha-3d/quote",
                        headers=csrf,
                        files={"file": ("cube.stl", stl_bytes, "application/octet-stream")},
                        data={"scale": "100", "strength": "standard"},
                    )
                    self.assertEqual(q_a.status_code, 200, q_a.text)
                    qa_body = q_a.json()
                    self.assertEqual(qa_body["quote_mode"], "geometric")
                    self.assertFalse(qa_body["gcode_available"])
                    self.assertIsNone(qa_body["gcode_url"])
                    self.assertEqual(
                        public_client.get(f"/api/v1/shops/alpha-3d/jobs/{qa_body['job_id']}/gcode").status_code,
                        403,
                    )

                    # 5. Tenant A creates coupon OPEN30 & customer checks out at /s/alpha-3d
                    c_a = client_a.post(
                        "/api/v1/dashboard/coupons",
                        headers=csrf,
                        json={"code": "OPEN30", "discount_amount": 30, "description": "開幕折30"},
                    )
                    self.assertEqual(c_a.status_code, 201, c_a.text)

                    chk_a = public_client.post(
                        "/api/v1/shops/alpha-3d/checkout",
                        headers=csrf,
                        json={
                            "job_id": qa_body["job_id"],
                            "shipping_method": "cvs",
                            "customer_name": "王小明",
                            "customer_phone": "0912345678",
                            "customer_email": "buyer@example.com",
                            "shipping_store_name": "台科門市",
                            "coupon_code": "OPEN30",
                        },
                    )
                    self.assertEqual(chk_a.status_code, 200, chk_a.text)
                    order_a_id = chk_a.json()["order_id"]
                    order_a_num = chk_a.json()["order_number"]
                    order_a_tok = chk_a.json()["access_token"]

                    # Customer order lookup succeeds with token and fails with wrong token
                    self.assertEqual(
                        public_client.post(
                            "/api/v1/shops/alpha-3d/orders/lookup",
                            headers=csrf,
                            json={"order_number": order_a_num, "token": order_a_tok},
                        ).status_code,
                        200,
                    )
                    self.assertEqual(
                        public_client.post(
                            "/api/v1/shops/alpha-3d/orders/lookup",
                            headers=csrf,
                            json={"order_number": order_a_num, "token": "wrong"},
                        ).status_code,
                        403,
                    )

                    # 6. STRICT CROSS-TENANT ISOLATION: Tenant B cannot see/touch Tenant A's order or coupon
                    b_orders = client_b.get("/api/v1/dashboard/orders").json()["orders"]
                    self.assertEqual(b_orders, [])
                    self.assertEqual(
                        client_b.post(
                            f"/api/v1/dashboard/orders/{order_a_id}/status",
                            headers=csrf,
                            json={"status": "completed"},
                        ).status_code,
                        404,
                    )
                    self.assertEqual(
                        client_b.get(f"/api/v1/dashboard/orders/{order_a_id}/model").status_code,
                        404,
                    )
                    # Tenant A's coupon does NOT work on Tenant B's shop
                    self.assertEqual(
                        public_client.post(
                            "/api/v1/shops/beta-studio/validate-coupon",
                            headers=csrf,
                            json={"code": "OPEN30"},
                        ).status_code,
                        404,
                    )

                    # 7. Tenant B upgrades to Pro -> gets OrcaSlicer quote_mode & gcode_available=True
                    up_b = client_b.post("/api/v1/dashboard/plan", headers=csrf, json={"plan": "pro"})
                    self.assertEqual(up_b.status_code, 200, up_b.text)
                    self.assertEqual(up_b.json()["entitlements"]["quote_engine"], "orca")

                    # Tenant B adds PETG profile with NT$ 6/g override
                    petg = client_b.post(
                        "/api/v1/dashboard/profiles/manual",
                        headers=csrf,
                        json={
                            "slug": "petg-clear",
                            "display_name": "PETG 透明",
                            "filament_type": "PETG",
                            "price_per_gram_override": 6,
                            "is_public": True,
                            "is_default": True,
                        },
                    )
                    self.assertEqual(petg.status_code, 201, petg.text)
                    petg_id = petg.json()["profile"]["id"]

                    q_b = public_client.post(
                        "/api/v1/shops/beta-studio/quote",
                        headers=csrf,
                        files={"file": ("cube.stl", stl_bytes, "application/octet-stream")},
                        data={"profile_id": petg_id, "scale": "100", "strength": "standard"},
                    )
                    self.assertEqual(q_b.status_code, 200, q_b.text)
                    qb_body = q_b.json()
                    self.assertEqual(qb_body["quote_mode"], "orca")
                    self.assertTrue(qb_body["gcode_available"])
                    self.assertEqual(
                        public_client.get(qb_body["gcode_url"]).status_code,
                        200,
                    )

                    # 8. Studio plan unlocks agent_ws printer registration
                    up_studio = client_b.post("/api/v1/dashboard/plan", headers=csrf, json={"plan": "studio"})
                    self.assertEqual(up_studio.status_code, 200)
                    ok_agent = client_b.post(
                        "/api/v1/dashboard/printers",
                        headers=csrf,
                        json={"code": "voron-1", "name": "Voron 2.4", "driver_type": "agent_ws"},
                    )
                    self.assertEqual(ok_agent.status_code, 201, ok_agent.text)
            finally:
                asyncio.run(db_base.reset_engine())
                for lim in (login_limiter, register_limiter, order_lookup_limiter, shop_quote_limiter):
                    lim.reset()


if __name__ == "__main__":
    unittest.main(verbosity=2)
