"""
CloudPrint Commerce — 金流與物流供應商抽象基底介面 (Provider Interfaces)

透過定義標準化的 Checkout 與 Logistics 介面，使前端與訂單系統完全不耦合特定廠商（如綠界 ECPay、藍新 NewebPay、LINE Pay 或 Stripe）。
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any


class PaymentConfigError(RuntimeError):
    """正式模式缺少必要金流／物流金鑰或設定不完整（Fail-Closed，禁止降級至測試環境）。"""


@dataclass
class CheckoutSessionResult:
    """建立金流結帳工作階段之標準回傳結構。"""
    provider: str
    # 'direct' (免跳轉，直接完成進入佇列) | 'form_post' (自動 POST 表單跳轉收銀台) | 'redirect' (GET 網址跳轉)
    action: str
    order_id: str
    access_token: str
    tracking_url: str
    status: str
    total_price: int
    merchant_trade_no: str = ""
    checkout_url: str = ""
    form_fields: dict[str, str] = field(default_factory=dict)
    raw_order: dict[str, Any] = field(default_factory=dict)


@dataclass
class WebhookVerifyResult:
    """金流背景回呼 (Webhook / ReturnURL / 主動查單) 驗證結果。"""
    is_valid: bool
    is_paid: bool
    is_pending: bool = False
    order_id: str = ""
    trade_no: str = ""
    merchant_trade_no: str = ""
    paid_amount: int = 0
    payment_type: str = ""
    response_body: str = "1|OK"
    error_message: str = ""


@dataclass
class PaymentInfoVerifyResult:
    """離線付款（ATM 虛擬帳號 / 超商代碼）取號結果回呼 (PaymentInfoURL) 驗證結果。"""
    is_valid: bool
    is_issued: bool = False
    order_id: str = ""
    trade_no: str = ""
    merchant_trade_no: str = ""
    payment_type: str = ""
    bank_code: str = ""
    v_account: str = ""
    payment_no: str = ""
    expire_date: str = ""
    amount: int = 0
    response_body: str = "1|OK"
    error_message: str = ""


class PaymentGateway(ABC):
    """金流供應商抽象介面。"""

    provider_name: str = "base"

    @abstractmethod
    def build_checkout_session(
        self,
        order_record: dict[str, Any],
        item_name: str,
        return_url: str,
        client_back_url: str,
        payment_info_url: str = "",
    ) -> CheckoutSessionResult:
        """根據訂單資料產生跳轉收銀台所需的表單或網址。"""
        raise NotImplementedError

    @abstractmethod
    def verify_webhook(self, payload: dict[str, Any]) -> WebhookVerifyResult:
        """驗證金流商背景回呼簽章 (如 CheckMacValue) 並解析付款結果。"""
        raise NotImplementedError

    def verify_payment_info(self, payload: dict[str, Any]) -> PaymentInfoVerifyResult:
        """驗證離線付款（ATM/超商）取號回呼簽章並解析繳費資訊（選填實作）。"""
        raise NotImplementedError

    async def query_trade_info(
        self,
        merchant_trade_no: str,
        order_id: str = "",
    ) -> WebhookVerifyResult:
        """向金流商主動查詢單筆交易結果（選填實作，供漏接 Webhook 時補單）。"""
        raise NotImplementedError


class LogisticsGateway(ABC):
    """超商物流電子地圖抽象介面。"""

    provider_name: str = "base"

    @abstractmethod
    def build_map_Redirect(
        self,
        sub_type: str,
        is_collection: str,
        server_reply_url: str,
        extra_data: str = "",
        device: str = "0",
    ) -> dict[str, Any]:
        """產生開啟超商電子地圖所需的表單欄位與目標網址。"""
        raise NotImplementedError

