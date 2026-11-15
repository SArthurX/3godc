"""
CloudPrint Backend — 持久化執行期設定服務 (data/runtime_config.json)

設計原則：
1. `.env` / `.env.commerce` 與機密憑證 (ADMIN_TOKEN, ECPAY_HASH_KEY, ORCA_API_KEY 等) 維持唯讀不落地，
   避免任何敏感金鑰透過前端或檔案被匯出／竄改。
2. 所有營運面可動態調整的設定（目前啟用 .3mf、計價公式、優惠碼、金流／物流開關、
   公告與聯絡資訊、鏡頭翻轉、上傳/切片限制）集中寫入 `./data/runtime_config.json`，
   支援 Atomic Rename 寫入並可安全跨越 OCI `git reset --hard` 部署與唯讀 `:ro` profiles 掛載。
"""

from __future__ import annotations

import copy
import json
import logging
import math
import os
import re
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.commerce.providers.ecpay import ecpay_settings
from app.config import settings

logger = logging.getLogger(__name__)

RUNTIME_CONFIG_FILE = Path("./data/runtime_config.json")
_COUPON_CODE_RE = re.compile(r"^[A-Z0-9_-]{2,32}$")

DEFAULT_COUPONS: list[dict[str, Any]] = [
    {
        "code": "WELCOME20",
        "discount": 20,
        "description": "新人專屬首單折抵 NT$ 20",
        "enabled": True,
    },
    {
        "code": "PRINT30",
        "discount": 30,
        "description": "春季手作體驗折抵 NT$ 30",
        "enabled": True,
    },
    {
        "code": "CRAFT50",
        "discount": 50,
        "description": "工藝職人回饋折抵 NT$ 50",
        "enabled": True,
    },
]

_VALID_PAYMENT_PROVIDERS = {"none", "mock", "ecpay"}
_VALID_LOGISTICS_PROVIDERS = {"mock", "ecpay", "none"}


def _clamp_int(val: Any, default: int, lo: int, hi: int) -> int:
    try:
        parsed = int(round(float(val)))
        return max(lo, min(hi, parsed))
    except (TypeError, ValueError):
        return default


def _normalize_coupon(raw: dict[str, Any]) -> dict[str, Any] | None:
    code = str(raw.get("code") or "").strip().upper()
    if not _COUPON_CODE_RE.fullmatch(code):
        return None
    discount = _clamp_int(raw.get("discount"), 0, 1, 10000)
    description = str(raw.get("description") or "").strip()[:120] or f"折抵 NT$ {discount}"
    enabled = bool(raw.get("enabled", True))
    return {
        "code": code,
        "discount": discount,
        "description": description,
        "enabled": enabled,
    }


class RuntimeConfigStore:
    """線程安全的執行期設定持久化管理器。"""

    def __init__(self, file_path: Path = RUNTIME_CONFIG_FILE) -> None:
        self._path = file_path
        self._lock = threading.RLock()
        self._cache: dict[str, Any] | None = None

    def _read_raw(self) -> dict[str, Any]:
        with self._lock:
            if self._cache is not None:
                return copy.deepcopy(self._cache)
            if not self._path.is_file():
                self._cache = {}
                return {}
            try:
                data = json.loads(self._path.read_text(encoding="utf-8"))
                self._cache = data if isinstance(data, dict) else {}
            except Exception as e:
                logger.warning(f"⚠️ 讀取 {self._path} 失敗，使用 .env 預設值: {e}")
                self._cache = {}
            return copy.deepcopy(self._cache)

    def _write_raw(self, payload: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            data = copy.deepcopy(payload)
            data["updated_at"] = datetime.now(timezone.utc).isoformat()
            tmp_path = self._path.with_suffix(".json.tmp")
            tmp_path.write_text(
                json.dumps(data, indent=2, ensure_ascii=False) + "\n",
                encoding="utf-8",
            )
            os.replace(tmp_path, self._path)
            self._cache = copy.deepcopy(data)
            return data

    def get_active_profile_id(self) -> str | None:
        raw = self._read_raw()
        val = str(raw.get("active_profile_id") or "").strip()
        return val or None

    def set_active_profile_id(self, profile_id: str) -> None:
        with self._lock:
            raw = self._read_raw()
            raw["active_profile_id"] = profile_id
            self._write_raw(raw)

    def get_pricing(self) -> dict[str, int]:
        raw = self._read_raw().get("pricing") or {}
        return {
            "price_per_gram": _clamp_int(raw.get("price_per_gram"), settings.price_per_gram, 1, 500),
            "min_print_fee": _clamp_int(raw.get("min_print_fee"), settings.min_print_fee, 0, 5000),
            "cvs_shipping_fee": _clamp_int(
                raw.get("cvs_shipping_fee", raw.get("shipping_fee")),
                settings.shipping_fee,
                0,
                1000,
            ),
            "myship_shipping_fee": _clamp_int(raw.get("myship_shipping_fee"), 38, 0, 1000),
            "myship_craft_fee": _clamp_int(raw.get("myship_craft_fee"), 20, 0, 1000),
            "free_shipping_threshold": _clamp_int(raw.get("free_shipping_threshold"), 0, 0, 100000),
        }

    def get_commerce(self) -> dict[str, Any]:
        raw = self._read_raw().get("commerce") or {}
        default_pay = (settings.payment_provider or "none").strip().lower()
        if default_pay == "direct":
            default_pay = "none"
        pay = str(raw.get("payment_provider") or default_pay).strip().lower()
        if pay == "direct":
            pay = "none"
        if pay not in _VALID_PAYMENT_PROVIDERS:
            pay = default_pay if default_pay in _VALID_PAYMENT_PROVIDERS else "none"

        default_log = (settings.logistics_provider or "mock").strip().lower()
        log = str(raw.get("logistics_provider") or default_log).strip().lower()
        if log not in _VALID_LOGISTICS_PROVIDERS:
            log = default_log if default_log in _VALID_LOGISTICS_PROVIDERS else "mock"

        if "ecpay_test_mode" in raw:
            test_mode = bool(raw.get("ecpay_test_mode"))
        else:
            test_mode = bool(ecpay_settings.ecpay_test_mode)

        methods = str(
            raw.get("ecpay_payment_methods") or ecpay_settings.ecpay_payment_methods or "Credit"
        ).strip()
        if not methods:
            methods = "Credit"

        return {
            "payment_provider": pay,
            "logistics_provider": log,
            "ecpay_test_mode": test_mode,
            "ecpay_payment_methods": methods,
        }

    def get_coupons(self) -> list[dict[str, Any]]:
        raw = self._read_raw()
        if "coupons" not in raw or not isinstance(raw.get("coupons"), list):
            return copy.deepcopy(DEFAULT_COUPONS)

        seen: set[str] = set()
        result: list[dict[str, Any]] = []
        for item in raw["coupons"]:
            if not isinstance(item, dict):
                continue
            norm = _normalize_coupon(item)
            if norm and norm["code"] not in seen:
                seen.add(norm["code"])
                result.append(norm)
        return result

    def get_site(self) -> dict[str, Any]:
        raw = self._read_raw().get("site") or {}
        return {
            "printer_display_name": str(raw.get("printer_display_name") or "").strip()[:80],
            "material_display_name": str(raw.get("material_display_name") or "").strip()[:80],
            "site_announcement": str(raw.get("site_announcement") or "").strip()[:240],
            "contact_email": str(raw.get("contact_email") or "").strip()[:120],
            "contact_phone": str(raw.get("contact_phone") or "").strip()[:40],
            "contact_hours": str(
                raw.get("contact_hours") if raw.get("contact_hours") is not None else "週一至週五 10:00 – 18:00"
            ).strip()[:80],
            "contact_location": str(
                raw.get("contact_location") if raw.get("contact_location") is not None else "台灣・台北市"
            ).strip()[:80],
            "camera_flip_vertical": bool(raw.get("camera_flip_vertical", True)),
            "camera_mirror_horizontal": bool(raw.get("camera_mirror_horizontal", False)),
        }

    def get_operations(self) -> dict[str, int]:
        raw = self._read_raw().get("operations") or {}
        return {
            "max_upload_size_mb": _clamp_int(raw.get("max_upload_size_mb"), settings.max_upload_size_mb, 1, 200),
            "slice_timeout_sec": _clamp_int(raw.get("slice_timeout_sec"), settings.slice_timeout_sec, 15, 600),
        }

    def get_max_upload_bytes(self) -> int:
        return self.get_operations()["max_upload_size_mb"] * 1024 * 1024

    def get_all(self) -> dict[str, Any]:
        raw = self._read_raw()
        return {
            "active_profile_id": self.get_active_profile_id(),
            "pricing": self.get_pricing(),
            "commerce": self.get_commerce(),
            "coupons": self.get_coupons(),
            "site": self.get_site(),
            "operations": self.get_operations(),
            "updated_at": raw.get("updated_at"),
        }

    def update(self, patch: dict[str, Any]) -> dict[str, Any]:
        """驗證並持久化管理員提交的設定變更（部分更新或整批更新皆可）。"""
        with self._lock:
            current = self._read_raw()

            if "pricing" in patch and isinstance(patch["pricing"], dict):
                cur_p = self.get_pricing()
                in_p = patch["pricing"]
                cur_p["price_per_gram"] = _clamp_int(in_p.get("price_per_gram"), cur_p["price_per_gram"], 1, 500)
                cur_p["min_print_fee"] = _clamp_int(in_p.get("min_print_fee"), cur_p["min_print_fee"], 0, 5000)
                cur_p["cvs_shipping_fee"] = _clamp_int(in_p.get("cvs_shipping_fee"), cur_p["cvs_shipping_fee"], 0, 1000)
                cur_p["myship_shipping_fee"] = _clamp_int(in_p.get("myship_shipping_fee"), cur_p["myship_shipping_fee"], 0, 1000)
                cur_p["myship_craft_fee"] = _clamp_int(in_p.get("myship_craft_fee"), cur_p["myship_craft_fee"], 0, 1000)
                cur_p["free_shipping_threshold"] = _clamp_int(
                    in_p.get("free_shipping_threshold"), cur_p["free_shipping_threshold"], 0, 100000
                )
                current["pricing"] = cur_p

            if "commerce" in patch and isinstance(patch["commerce"], dict):
                cur_c = self.get_commerce()
                in_c = patch["commerce"]
                if "payment_provider" in in_c:
                    pay = str(in_c["payment_provider"]).strip().lower()
                    if pay == "direct":
                        pay = "none"
                    if pay not in _VALID_PAYMENT_PROVIDERS:
                        raise ValueError(f"不支援的 payment_provider: {pay}")
                    cur_c["payment_provider"] = pay
                if "logistics_provider" in in_c:
                    log = str(in_c["logistics_provider"]).strip().lower()
                    if log not in _VALID_LOGISTICS_PROVIDERS:
                        raise ValueError(f"不支援的 logistics_provider: {log}")
                    cur_c["logistics_provider"] = log
                if "ecpay_test_mode" in in_c:
                    cur_c["ecpay_test_mode"] = bool(in_c["ecpay_test_mode"])
                if "ecpay_payment_methods" in in_c:
                    methods = str(in_c["ecpay_payment_methods"] or "").strip()[:64]
                    if not methods:
                        raise ValueError("ecpay_payment_methods 不可為空（例如 Credit 或 ALL）")
                    cur_c["ecpay_payment_methods"] = methods
                current["commerce"] = cur_c

            if "coupons" in patch:
                if not isinstance(patch["coupons"], list):
                    raise ValueError("coupons 必須為陣列格式")
                seen: set[str] = set()
                cleaned: list[dict[str, Any]] = []
                for item in patch["coupons"]:
                    if not isinstance(item, dict):
                        continue
                    norm = _normalize_coupon(item)
                    if not norm:
                        raise ValueError(f"無效的優惠碼格式: {item.get('code')!r}（僅允許 2-32 碼英數字、底線與連字號）")
                    if norm["code"] in seen:
                        raise ValueError(f"優惠碼重複: {norm['code']}")
                    seen.add(norm["code"])
                    cleaned.append(norm)
                current["coupons"] = cleaned

            if "site" in patch and isinstance(patch["site"], dict):
                cur_s = self.get_site()
                in_s = patch["site"]
                for key, limit in (
                    ("printer_display_name", 80),
                    ("material_display_name", 80),
                    ("site_announcement", 240),
                    ("contact_email", 120),
                    ("contact_phone", 40),
                    ("contact_hours", 80),
                    ("contact_location", 80),
                ):
                    if key in in_s:
                        cur_s[key] = str(in_s[key] or "").strip()[:limit]
                if "camera_flip_vertical" in in_s:
                    cur_s["camera_flip_vertical"] = bool(in_s["camera_flip_vertical"])
                if "camera_mirror_horizontal" in in_s:
                    cur_s["camera_mirror_horizontal"] = bool(in_s["camera_mirror_horizontal"])
                current["site"] = cur_s

            if "operations" in patch and isinstance(patch["operations"], dict):
                cur_o = self.get_operations()
                in_o = patch["operations"]
                cur_o["max_upload_size_mb"] = _clamp_int(
                    in_o.get("max_upload_size_mb"), cur_o["max_upload_size_mb"], 1, 200
                )
                cur_o["slice_timeout_sec"] = _clamp_int(
                    in_o.get("slice_timeout_sec"), cur_o["slice_timeout_sec"], 15, 600
                )
                current["operations"] = cur_o

            self._write_raw(current)
            return self.get_all()


runtime_config = RuntimeConfigStore()


def calculate_order_pricing(weight_g: float, shipping_method: str = "cvs") -> dict[str, Any]:
    """依執行期計價公式計算材料費、免運資格、超商／賣貨便運費與包材費。"""
    p = runtime_config.get_pricing()
    raw_material = max(0.0, float(weight_g)) * p["price_per_gram"]
    material_cost = max(p["min_print_fee"], math.ceil(raw_material))

    is_myship = str(shipping_method or "cvs").strip().lower() == "myship"
    base_ship = p["myship_shipping_fee"] if is_myship else p["cvs_shipping_fee"]
    threshold = p["free_shipping_threshold"]
    free_shipping_applied = bool(threshold > 0 and material_cost >= threshold)
    shipping_cost = 0 if free_shipping_applied else base_ship
    craft_fee = p["myship_craft_fee"] if is_myship else 0
    subtotal = material_cost + shipping_cost + craft_fee

    return {
        "material_cost": material_cost,
        "shipping_cost": shipping_cost,
        "craft_fee": craft_fee,
        "subtotal": subtotal,
        "free_shipping_applied": free_shipping_applied,
        "base_shipping_fee": base_ship,
    }

