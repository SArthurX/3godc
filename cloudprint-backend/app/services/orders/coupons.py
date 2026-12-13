"""
CloudPrint Backend — 優惠碼折扣服務

集中管理優惠碼折扣與有效性檢驗。
由伺服器端全權掌握計價與折扣計算，徹底杜絕前端竄改金額或免單後門。
"""

from typing import Optional
from pydantic import BaseModel

from app.services.core import runtime_config as runtime_config_mod


class CouponInfo(BaseModel):
    code: str
    discount: int  # 折扣金額（新台幣）
    description: str
    max_uses: int = 0  # 總兌換次數上限（0 表示不限）


def list_active_coupons() -> dict[str, CouponInfo]:
    """從執行期設定載入所有已啟用的優惠碼表。"""
    result: dict[str, CouponInfo] = {}
    for item in runtime_config_mod.runtime_config.get_coupons():
        if not item.get("enabled", True):
            continue
        code = str(item.get("code") or "").strip().upper()
        if not code:
            continue
        result[code] = CouponInfo(
            code=code,
            discount=int(item.get("discount") or 0),
            description=str(item.get("description") or ""),
            max_uses=max(0, int(item.get("max_uses") or 0)),
        )
    return result


def validate_coupon(code: Optional[str]) -> Optional[CouponInfo]:
    """檢驗優惠碼有效性，無優惠碼、為空或已停用則回傳 None。"""
    if not code:
        return None
    normalized = code.strip().upper()
    return list_active_coupons().get(normalized)
