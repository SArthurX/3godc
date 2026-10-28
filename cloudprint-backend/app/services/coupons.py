"""
CloudPrint Backend — 優惠碼折扣服務

集中管理優惠碼折扣與有效性檢驗。
由伺服器端全權掌握計價與折扣計算，徹底杜絕前端竄改金額或免單後門。
"""

from typing import Optional
from pydantic import BaseModel


class CouponInfo(BaseModel):
    code: str
    discount: int  # 折扣金額（新台幣）
    description: str


# 伺服器端有效優惠碼表（未來可無縫遷移至資料庫）
VALID_COUPONS: dict[str, CouponInfo] = {
    "WELCOME20": CouponInfo(code="WELCOME20", discount=20, description="新人專屬首單折抵 NT$ 20"),
    "PRINT30": CouponInfo(code="PRINT30", discount=30, description="春季手作體驗折抵 NT$ 30"),
    "CRAFT50": CouponInfo(code="CRAFT50", discount=50, description="工藝職人回饋折抵 NT$ 50"),
}


def validate_coupon(code: Optional[str]) -> Optional[CouponInfo]:
    """檢驗優惠碼有效性，無優惠碼或為空則回傳 None。"""
    if not code:
        return None
    normalized = code.strip().upper()
    return VALID_COUPONS.get(normalized)
