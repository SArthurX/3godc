"""
CloudPrint Commerce — 綠界科技 (ECPay) 金流與 7-11 C2C 電子地圖供應商實作

包含：
1. AioCheckOut V5 全方位金流 SHA256 CheckMacValue 簽章計算與常數時間安全驗證 (解決 SEC-12)
2. Express/map 超商電子地圖 (7-ELEVEN C2C) 門市選擇表單生成
3. 內建 Stage 測試環境金鑰支援（當 PAYMENT_TEST_MODE=true 時免填金鑰即可直接以測試卡號 4311-9522-2222-2222 測試）
"""

from datetime import datetime, timezone, timedelta
import hashlib
import logging
import re
import secrets
import time
import urllib.parse
from typing import Any

import httpx
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.commerce.base import (
    CheckoutSessionResult,
    LogisticsGateway,
    PaymentConfigError,
    PaymentGateway,
    WebhookVerifyResult,
)


class ECPayProviderSettings(BaseSettings):
    """綠界外掛專屬設定（自動從 .env.commerce 或 .env 讀取，完全不污染主系統 config.py）。"""

    model_config = SettingsConfigDict(
        env_file=(".env.commerce", ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    ecpay_test_mode: bool = True
    ecpay_payment_methods: str = "Credit"

    # 綠界【全方位金流 AioCheckOut】正式金鑰
    ecpay_merchant_id: str = ""
    ecpay_hash_key: str = ""
    ecpay_hash_iv: str = ""

    # 綠界【超商物流 7-11 C2C】正式金鑰
    ecpay_logistics_merchant_id: str = ""
    ecpay_logistics_hash_key: str = ""
    ecpay_logistics_hash_iv: str = ""


ecpay_settings = ECPayProviderSettings()

# ── 綠界官方測試環境 (Stage) 預設參數 ────────────────────────────────
_STAGE_PAYMENT_MERCHANT_ID = "3002607"
_STAGE_PAYMENT_HASH_KEY = "pwFHCqoQZGmho4w6"
_STAGE_PAYMENT_HASH_IV = "EkRm7iFT261dpevs"
_STAGE_PAYMENT_ACTION_URL = "https://payment-stage.ecpay.com.tw/Cashier/AioCheckOut/V5"
_PROD_PAYMENT_ACTION_URL = "https://payment.ecpay.com.tw/Cashier/AioCheckOut/V5"
_STAGE_QUERY_TRADE_URL = "https://payment-stage.ecpay.com.tw/Cashier/QueryTradeInfo/V5"
_PROD_QUERY_TRADE_URL = "https://payment.ecpay.com.tw/Cashier/QueryTradeInfo/V5"

# 綠界物流 C2C 測試特店
_STAGE_LOGISTICS_MERCHANT_ID = "2000933"
_STAGE_LOGISTICS_HASH_KEY = "XBERn1YOvpM9nfZc"
_STAGE_LOGISTICS_HASH_IV = "h1ONHk4P4yqbl5LK"
_STAGE_LOGISTICS_MAP_URL = "https://logistics-stage.ecpay.com.tw/Express/map"
_PROD_LOGISTICS_MAP_URL = "https://logistics.ecpay.com.tw/Express/map"

_TW_TZ = timezone(timedelta(hours=8))
logger = logging.getLogger(__name__)


def _ecpay_url_encode(raw: str) -> str:
    """
    綠界規範之 .NET 相容 URL Encode（對齊官方 ecpay_payment_sdk）：
    1. quote_plus(..., safe='-_.!*()')（空白轉 '+', 保留 -_.!*()）
    2. 轉為全小寫
    """
    return urllib.parse.quote_plus(raw, safe="-_.!*()").lower()


def compute_check_mac_value(params: dict[str, Any], hash_key: str, hash_iv: str, encrypt_type: int = 1) -> str:
    """
    計算綠界 CheckMacValue 檢查碼：
    - encrypt_type = 1: SHA256 (金流 AioCheckOut V5 標準)
    - encrypt_type = 0: MD5 (部分舊版物流介面使用)
    """
    filtered = {
        k: "" if v is None else str(v)
        for k, v in params.items()
        if k != "CheckMacValue"
    }
    sorted_keys = sorted(filtered.keys(), key=lambda x: x.lower())
    param_str = "&".join(f"{k}={filtered[k]}" for k in sorted_keys)
    raw = f"HashKey={hash_key}&{param_str}&HashIV={hash_iv}"
    encoded = _ecpay_url_encode(raw)

    if encrypt_type == 1:
        digest = hashlib.sha256(encoded.encode("utf-8")).hexdigest().upper()
    else:
        digest = hashlib.md5(encoded.encode("utf-8")).hexdigest().upper()
    return digest


def _runtime_ecpay_flags() -> tuple[bool, str]:
    """讀取執行期可變的綠界測試開關與付款方式（避免模組循環匯入）。"""
    try:
        from app.services.core.runtime_config import runtime_config
        cfg = runtime_config.get_commerce()
        return bool(cfg["ecpay_test_mode"]), str(cfg["ecpay_payment_methods"] or "Credit").strip()
    except Exception:
        return bool(ecpay_settings.ecpay_test_mode), (ecpay_settings.ecpay_payment_methods or "Credit").strip()


class ECPayPaymentGateway(PaymentGateway):
    """綠界科技 AioCheckOut V5 金流供應商（支援全域預設與多租戶 BYOG 獨立金鑰）。"""

    provider_name = "ecpay"

    def __init__(self, custom_settings: ECPayProviderSettings | None = None) -> None:
        self._custom_settings = custom_settings

    def _resolve_flags(self) -> tuple[bool, str]:
        if self._custom_settings is not None:
            return (
                bool(self._custom_settings.ecpay_test_mode),
                (self._custom_settings.ecpay_payment_methods or "Credit").strip(),
            )
        return _runtime_ecpay_flags()

    def _get_credentials(self) -> tuple[str, str, str, str]:
        test_mode, _ = self._resolve_flags()
        if test_mode:
            return (
                _STAGE_PAYMENT_MERCHANT_ID,
                _STAGE_PAYMENT_HASH_KEY,
                _STAGE_PAYMENT_HASH_IV,
                _STAGE_PAYMENT_ACTION_URL,
            )
        src = self._custom_settings or ecpay_settings
        if not (
            src.ecpay_merchant_id
            and src.ecpay_hash_key
            and src.ecpay_hash_iv
        ):
            raise PaymentConfigError(
                "正式金流模式已啟用，但伺服器尚未設定完整的 ECPAY_MERCHANT_ID / ECPAY_HASH_KEY / ECPAY_HASH_IV（拒絕降級至測試環境）。"
            )
        return (
            src.ecpay_merchant_id.strip(),
            src.ecpay_hash_key.strip(),
            src.ecpay_hash_iv.strip(),
            _PROD_PAYMENT_ACTION_URL,
        )

    def build_checkout_session(
        self,
        order_record: dict[str, Any],
        item_name: str,
        return_url: str,
        client_back_url: str,
    ) -> CheckoutSessionResult:
        merchant_id, hash_key, hash_iv, action_url = self._get_credentials()

        order_id = str(order_record.get("id") or order_record.get("orderId"))
        access_token = str(order_record.get("access_token") or "")
        total_price = int((order_record.get("pricing") or {}).get("total_price") or 80)

        # 綠界 MerchantTradeNo 限制：20 碼以內英數字（不可含連字號 '-'，且每次送出不可重複）
        clean_oid = "".join(c for c in order_id if c.isalnum())[:14]
        trade_suffix = secrets.token_hex(3).upper()
        merchant_trade_no = f"{clean_oid}{trade_suffix}"[:20]

        now_tw = datetime.now(_TW_TZ).strftime("%Y/%m/%d %H:%M:%S")
        _, raw_methods = self._resolve_flags()
        choose_payment = raw_methods or "Credit"
        if choose_payment not in ("Credit", "ALL", "WebATM", "ATM", "CVS"):
            choose_payment = "Credit"

        safe_item_name = re.sub(r"\s+", " ", re.sub(r"[#^%'\"&<>]", " ", item_name or "")).strip()[:200]
        if not safe_item_name:
            safe_item_name = "CloudPrint 3D Printing Service"

        # 使用 CustomField1 綁定系統內部 order_id，方便 Webhook 精確對帳
        fields: dict[str, str] = {
            "MerchantID": merchant_id,
            "MerchantTradeNo": merchant_trade_no,
            "MerchantTradeDate": now_tw,
            "PaymentType": "aio",
            "TotalAmount": str(max(1, total_price)),
            "TradeDesc": "CloudPrint 3D Craft Printing Service",
            "ItemName": safe_item_name,
            "ReturnURL": return_url,
            "ClientBackURL": client_back_url,
            "ChoosePayment": choose_payment,
            "EncryptType": "1",
            "NeedExtraPaidInfo": "N",
            "CustomField1": order_id,
        }
        fields["CheckMacValue"] = compute_check_mac_value(fields, hash_key, hash_iv, encrypt_type=1)

        return CheckoutSessionResult(
            provider=self.provider_name,
            action="form_post",
            order_id=order_id,
            access_token=access_token,
            tracking_url=f"/order/{order_id}#token={access_token}",
            status=str(order_record.get("status") or "pending_payment"),
            total_price=total_price,
            merchant_trade_no=merchant_trade_no,
            checkout_url=action_url,
            form_fields=fields,
            raw_order=order_record,
        )

    def _query_url(self) -> str:
        _, _, _, action_url = self._get_credentials()
        return _STAGE_QUERY_TRADE_URL if action_url == _STAGE_PAYMENT_ACTION_URL else _PROD_QUERY_TRADE_URL

    async def query_trade_info(
        self,
        merchant_trade_no: str,
        order_id: str = "",
    ) -> WebhookVerifyResult:
        """向綠界 QueryTradeInfo/V5 主動查詢單筆交易結果並驗證 CheckMacValue。"""
        merchant_id, hash_key, hash_iv, _ = self._get_credentials()
        query_params: dict[str, str] = {
            "MerchantID": merchant_id,
            "MerchantTradeNo": merchant_trade_no,
            "TimeStamp": str(int(time.time())),
            "PlatformID": "",
        }
        query_params["CheckMacValue"] = compute_check_mac_value(query_params, hash_key, hash_iv, encrypt_type=1)

        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(self._query_url(), data=query_params)
            resp.raise_for_status()

        parsed = dict(
            urllib.parse.parse_qsl(
                resp.text,
                keep_blank_values=True,
                encoding="utf-8",
                errors="replace",
            )
        )
        received_mac = str(parsed.get("CheckMacValue") or "").strip().upper()
        if not received_mac:
            return WebhookVerifyResult(
                is_valid=False,
                is_paid=False,
                order_id=order_id,
                merchant_trade_no=merchant_trade_no,
                error_message=parsed.get("RtnMsg") or "綠界查詢回應缺少 CheckMacValue",
            )

        expected_mac = compute_check_mac_value(parsed, hash_key, hash_iv, encrypt_type=1)
        if not secrets.compare_digest(received_mac.encode("utf-8"), expected_mac.encode("utf-8")):
            return WebhookVerifyResult(
                is_valid=False,
                is_paid=False,
                order_id=order_id,
                merchant_trade_no=merchant_trade_no,
                error_message="綠界查詢回應 CheckMacValue 驗證失敗",
            )

        trade_status = str(parsed.get("TradeStatus") or "").strip()
        trade_no = str(parsed.get("TradeNo") or merchant_trade_no).strip()
        payment_type = str(parsed.get("PaymentType") or "").strip()
        resolved_oid = str(parsed.get("CustomField1") or order_id).strip()
        try:
            paid_amount = int(parsed.get("TradeAmt") or 0)
        except (ValueError, TypeError):
            paid_amount = 0

        if trade_status == "1":
            return WebhookVerifyResult(
                is_valid=True,
                is_paid=True,
                order_id=resolved_oid,
                trade_no=trade_no,
                merchant_trade_no=merchant_trade_no,
                paid_amount=paid_amount,
                payment_type=payment_type,
            )
        if trade_status == "0":
            return WebhookVerifyResult(
                is_valid=True,
                is_paid=False,
                is_pending=True,
                order_id=resolved_oid,
                trade_no=trade_no,
                merchant_trade_no=merchant_trade_no,
                paid_amount=paid_amount,
                payment_type=payment_type,
                error_message="綠界回報此筆交易尚未付款",
            )
        return WebhookVerifyResult(
            is_valid=True,
            is_paid=False,
            is_pending=False,
            order_id=resolved_oid,
            trade_no=trade_no,
            merchant_trade_no=merchant_trade_no,
            paid_amount=paid_amount,
            payment_type=payment_type,
            error_message=f"交易未成立或付款失敗 (TradeStatus={trade_status or 'unknown'})",
        )

    def verify_webhook(self, payload: dict[str, Any]) -> WebhookVerifyResult:
        """
        嚴格驗證綠界背景付款通知 (ReturnURL)：
        1. 檢查 CheckMacValue 是否存在且以 secrets.compare_digest 常數時間比對 SHA256 簽章
        2. 驗證 MerchantID 是否與當前設定一致
        3. 解析 RtnCode == '1' (付款成功) 與實際交易金額 TradeAmt
        """
        merchant_id, hash_key, hash_iv, _ = self._get_credentials()

        received_mid = str(payload.get("MerchantID") or "").strip()
        if received_mid != merchant_id:
            return WebhookVerifyResult(
                is_valid=False,
                is_paid=False,
                response_body="0|MerchantID Mismatch",
                error_message=f"綠界 MerchantID 不符 (received={received_mid!r})",
            )

        received_mac = str(payload.get("CheckMacValue") or "").strip().upper()
        if not received_mac:
            return WebhookVerifyResult(
                is_valid=False,
                is_paid=False,
                response_body="0|Missing CheckMacValue",
                error_message="缺少 CheckMacValue 簽章",
            )

        expected_mac = compute_check_mac_value(payload, hash_key, hash_iv, encrypt_type=1)
        if not secrets.compare_digest(received_mac.encode("utf-8"), expected_mac.encode("utf-8")):
            expected_md5 = compute_check_mac_value(payload, hash_key, hash_iv, encrypt_type=0)
            safe_keys = sorted(k for k in payload.keys() if k != "CheckMacValue")
            logger.warning(
                "🔍 ECPay CheckMacValue 不符診斷: "
                f"received_len={len(received_mac)}, received_prefix={received_mac[:12]}, "
                f"expected_sha256_prefix={expected_mac[:12]}, md5_match={expected_md5 == received_mac}, "
                f"merchant_id={payload.get('MerchantID')!r}, expected_merchant={merchant_id!r}, "
                f"rtn_code={payload.get('RtnCode')!r}, rtn_msg={payload.get('RtnMsg')!r}, "
                f"payment_type={payload.get('PaymentType')!r}, simulate_paid={payload.get('SimulatePaid')!r}, "
                f"keys={safe_keys}"
            )
            return WebhookVerifyResult(
                is_valid=False,
                is_paid=False,
                response_body="0|CheckMacValue Verify Fail",
                error_message="綠界 CheckMacValue 簽章驗證失敗",
            )

        order_id = str(payload.get("CustomField1") or "").strip()
        merchant_trade_no = str(payload.get("MerchantTradeNo") or "").strip()
        trade_no = str(payload.get("TradeNo") or merchant_trade_no).strip()
        rtn_code = str(payload.get("RtnCode") or "").strip()
        payment_type = str(payload.get("PaymentType") or "").strip()
        try:
            paid_amount = int(payload.get("TradeAmt") or 0)
        except (ValueError, TypeError):
            paid_amount = 0

        # 模擬付款通知 (SimulatePaid == '1')：僅在測試模式下允許視為付款成功，正式環境僅回 1|OK 不改狀態
        test_mode, _ = _runtime_ecpay_flags()
        simulate_paid = str(payload.get("SimulatePaid") or "0").strip() == "1"
        if simulate_paid and not test_mode:
            return WebhookVerifyResult(
                is_valid=True,
                is_paid=False,
                is_pending=True,
                order_id=order_id,
                trade_no=trade_no,
                merchant_trade_no=merchant_trade_no,
                paid_amount=paid_amount,
                payment_type=payment_type,
                response_body="1|OK",
            )

        is_paid = rtn_code == "1"
        return WebhookVerifyResult(
            is_valid=True,
            is_paid=is_paid,
            order_id=order_id,
            trade_no=trade_no,
            merchant_trade_no=merchant_trade_no,
            paid_amount=paid_amount,
            payment_type=payment_type,
            response_body="1|OK",
        )


class ECPayLogisticsGateway(LogisticsGateway):
    """綠界科技 7-11 C2C 超商電子地圖供應商。"""

    provider_name = "ecpay"

    def _get_credentials(self) -> tuple[str, str]:
        test_mode, _ = _runtime_ecpay_flags()
        if test_mode:
            return _STAGE_LOGISTICS_MERCHANT_ID, _STAGE_LOGISTICS_MAP_URL
        if not ecpay_settings.ecpay_logistics_merchant_id:
            raise PaymentConfigError(
                "正式物流模式已啟用，但伺服器尚未設定 ECPAY_LOGISTICS_MERCHANT_ID（拒絕降級至測試地圖）。"
            )
        return ecpay_settings.ecpay_logistics_merchant_id.strip(), _PROD_LOGISTICS_MAP_URL

    def build_map_Redirect(
        self,
        sub_type: str = "UNIMARTC2C",
        is_collection: str = "N",
        server_reply_url: str = "",
        extra_data: str = "",
        device: str = "0",
    ) -> dict[str, Any]:
        merchant_id, map_url = self._get_credentials()
        trade_no = f"MAP{secrets.token_hex(6).upper()}"[:20]

        fields = {
            "MerchantID": merchant_id,
            "MerchantTradeNo": trade_no,
            "LogisticsType": "CVS",
            "LogisticsSubType": sub_type if sub_type in ("UNIMARTC2C", "UNIMART") else "UNIMARTC2C",
            "IsCollection": "Y" if is_collection == "Y" else "N",
            "ServerReplyURL": server_reply_url,
            "ExtraData": extra_data[:20],
            "Device": "1" if str(device).strip() == "1" else "0",
        }
        return {
            "provider": self.provider_name,
            "action": "form_post",
            "map_url": map_url,
            "fields": fields,
        }

