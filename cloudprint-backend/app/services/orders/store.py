"""
CloudPrint Backend — 本地訂單存儲與存取控制服務

在尚未正式接入 PostgreSQL 前，提供輕量 JSON 持久化存儲，
實作雙軌隨機 Token 機制 (access_token) 與 PII 個資脫敏 (去識別化)。
杜絕 IDOR 遍歷枚舉與惡意覆寫訂單問題。
"""

import asyncio
import json
import logging
import re
import secrets
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

logger = logging.getLogger(__name__)

DATA_DIR = Path("./data")
ORDERS_FILE = DATA_DIR / "orders.json"
FULFILLMENT_DIR = DATA_DIR / "fulfillment"


def cleanup_fulfillment_artifact(order_id: str) -> None:
    """清理指定訂單對應的外部多色 .3mf 工單檔案（若存在）。"""
    safe_id = Path(str(order_id or "")).name
    if not safe_id:
        return
    target = FULFILLMENT_DIR / f"{safe_id}.3mf"
    try:
        target.unlink(missing_ok=True)
    except OSError:
        pass


# ── 個資去識別化（脫敏）輔助函式 ──────────────────────────────────────


def mask_name(name: str | None) -> str:
    """姓名脫敏：例如 '林書華' -> '林*華'、'王小明' -> '王*明'、'陳敏' -> '陳*'"""
    if not name:
        return ""
    clean = name.strip()
    if len(clean) <= 1:
        return clean
    if len(clean) == 2:
        return clean[0] + "*"
    return clean[0] + "*" * (len(clean) - 2) + clean[-1]


def mask_phone(phone: str | None) -> str:
    """電話脫敏：例如 '0912345678' -> '0912-***-678'"""
    if not phone:
        return ""
    digits = re.sub(r"\D", "", phone)
    if len(digits) >= 10:
        return f"{digits[:4]}-***-{digits[-3:]}"
    elif len(digits) >= 7:
        return f"{digits[:3]}-***-{digits[-2:]}"
    return "***"


def mask_email(email: str | None) -> str:
    """Email 脫敏：例如 'tester@cloudprint.tw' -> 't***r@cloudprint.tw'"""
    if not email or "@" not in email:
        return ""
    parts = email.strip().split("@", 1)
    local, domain = parts[0], parts[1]
    if len(local) <= 1:
        masked_local = "*"
    elif len(local) == 2:
        masked_local = local[0] + "*"
    else:
        masked_local = local[0] + "***" + local[-1]
    return f"{masked_local}@{domain}"


def sanitize_order_for_public(order_dict: dict[str, Any]) -> dict[str, Any]:
    """回傳去識別化後的公開訂單資料副本，防止任何 PII 個資與敏感 token 直接暴露。"""
    sanitized = dict(order_dict)
    # 永遠不向公開端點洩漏專屬 access_token、原始 JSON 或內部通知歷程
    sanitized.pop("access_token", None)
    sanitized.pop("token", None)
    sanitized.pop("raw_order_json", None)
    sanitized.pop("notifications", None)
    sanitized.pop("timelapse_key", None)
    sanitized.pop("source_models", None)
    sanitized.pop("shipped_by", None)
    sanitized.pop("last_reprint_by", None)

    if "customer" not in sanitized or not isinstance(sanitized["customer"], dict):
        sanitized["customer"] = {
            "name": mask_name(sanitized.get("customer_name")),
            "phone": mask_phone(sanitized.get("customer_phone")),
            "email": mask_email(sanitized.get("customer_email")),
        }
    else:
        cust = dict(sanitized["customer"])
        cust["name"] = mask_name(cust.get("name"))
        cust["phone"] = mask_phone(cust.get("phone"))
        cust["email"] = mask_email(cust.get("email"))
        sanitized["customer"] = cust

    if "customer_name" in sanitized:
        sanitized["customer_name"] = mask_name(sanitized.get("customer_name"))
    if "customer_phone" in sanitized:
        sanitized["customer_phone"] = mask_phone(sanitized.get("customer_phone"))
    if "customer_email" in sanitized:
        sanitized["customer_email"] = mask_email(sanitized.get("customer_email"))

    return sanitized


# ── 本地訂單持久化儲存庫 ──────────────────────────────────────────────


class LocalOrderStore:
    def __init__(self):
        self._orders: dict[str, dict[str, Any]] = {}
        self._tokens: dict[str, str] = {}  # access_token -> order_id
        self._subscribers: dict[str, set[asyncio.Queue]] = {}
        self._load()

    def _load(self):
        """從本地 orders.json 載入歷史訂單，並建立 access_token 索引。"""
        try:
            if ORDERS_FILE.exists():
                raw = ORDERS_FILE.read_text(encoding="utf-8")
                self._orders = json.loads(raw)
                for oid, rec in self._orders.items():
                    tok = rec.get("access_token")
                    if not tok:
                        tok = secrets.token_urlsafe(24)
                        rec["access_token"] = tok
                    self._tokens[tok] = oid
                logger.info(f"📦 已載入 {len(self._orders)} 筆本地訂單記錄")
        except Exception as e:
            logger.warning(f"⚠️ 讀取 orders.json 失敗: {e}，使用空白字典初始化")
            self._orders = {}
            self._tokens = {}

    def _save(self):
        """將訂單數據以原子操作持久化至 orders.json，防止突發斷電造成檔案截斷損毀。"""
        try:
            DATA_DIR.mkdir(parents=True, exist_ok=True)
            tmp_file = DATA_DIR / f"orders.json.tmp.{secrets.token_hex(4)}"
            tmp_file.write_text(
                json.dumps(self._orders, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            tmp_file.replace(ORDERS_FILE)
        except Exception as e:
            logger.error(f"❌ 儲存 orders.json 失敗: {e}")

    def exists(self, order_id: str) -> bool:
        """檢查訂單編號是否存在。"""
        return order_id in self._orders

    def create(self, order_data: dict[str, Any], allow_overwrite: bool = False) -> dict[str, Any]:
        """
        建立新訂單。
        若訂單編號已存在且未允許覆寫，拋出 ValueError 以防止 IDOR 覆寫他人訂單！
        自動生成不可猜測的 access_token (128-bit 以上 entropy)。
        """
        order_id = order_data.get("id") or order_data.get("orderId")
        if not order_id:
            now = datetime.now()
            order_id = f"CP{now.strftime('%Y%m%d')}-{secrets.token_hex(2)}"
            order_data["id"] = order_id
            order_data["orderId"] = order_id

        if not allow_overwrite and order_id in self._orders:
            raise ValueError(f"訂單編號 '{order_id}' 已存在，禁止重複建立或覆蓋已有訂單！")

        if not order_data.get("access_token"):
            order_data["access_token"] = secrets.token_urlsafe(24)

        if "created_at" not in order_data:
            order_data["created_at"] = datetime.utcnow().isoformat() + "Z"

        self._orders[order_id] = order_data
        self._tokens[order_data["access_token"]] = order_id
        self._save()
        logger.info(f"📝 建立本地訂單: {order_id} (Token: {order_data['access_token'][:8]}...)")
        return order_data

    def get(self, order_id: str) -> Optional[dict[str, Any]]:
        """依 order_id 取得單一訂單原始數據。"""
        return self._orders.get(order_id)

    def find_by_external_id(self, source_app: str, external_order_id: str) -> Optional[dict[str, Any]]:
        """依外部品牌站 (source_app, external_order_id) 查找既有訂單（保障冪等建單與查單）。"""
        clean_app = (source_app or "").strip().lower()
        clean_ext = (external_order_id or "").strip()
        if not clean_app or not clean_ext:
            return None
        for record in self._orders.values():
            if (
                str(record.get("source_app") or "").strip().lower() == clean_app
                and str(record.get("external_order_id") or "").strip() == clean_ext
            ):
                return record
        return None

    def get_by_token(self, token: str) -> Optional[dict[str, Any]]:
        """依 access_token 取得單一訂單。"""
        if not token:
            return None
        order_id = self._tokens.get(token)
        if order_id:
            return self._orders.get(order_id)
        # 容錯比對
        for record in self._orders.values():
            if record.get("access_token") == token:
                target_id = record.get("id") or record.get("orderId")
                self._tokens[token] = target_id
                return record
        return None

    def subscribe(self, order_id: str) -> asyncio.Queue:
        """訂閱單一訂單的即時狀態變更通知（供 SSE 推播使用）。"""
        q: asyncio.Queue = asyncio.Queue(maxsize=32)
        self._subscribers.setdefault(order_id, set()).add(q)
        return q

    def unsubscribe(self, order_id: str, q: asyncio.Queue) -> None:
        """取消訂閱訂單狀態通知。"""
        subs = self._subscribers.get(order_id)
        if not subs:
            return
        subs.discard(q)
        if not subs:
            self._subscribers.pop(order_id, None)

    def _notify(self, order_id: str, record: dict[str, Any]) -> None:
        """將脫敏後的訂單更新事件推播給所有訂閱此訂單的 SSE 連線。"""
        subs = self._subscribers.get(order_id)
        if not subs:
            return
        payload = sanitize_order_for_public(record)
        for q in list(subs):
            try:
                if q.full():
                    q.get_nowait()
                q.put_nowait(payload)
            except Exception:
                pass

    def update(self, order_id_or_data: str | dict[str, Any], updates: dict[str, Any] | None = None) -> Optional[dict[str, Any]]:
        """更新訂單欄位。支援 update(order_id, updates) 或 update(order_dict)。"""
        if isinstance(order_id_or_data, dict):
            oid = order_id_or_data.get("id") or order_id_or_data.get("orderId")
            if not oid or oid not in self._orders:
                return None
            self._orders[oid].update(order_id_or_data)
            self._save()
            self._notify(oid, self._orders[oid])
            return self._orders[oid]

        oid = str(order_id_or_data)
        if oid not in self._orders:
            return None
        if updates:
            self._orders[oid].update(updates)
        self._save()
        self._notify(oid, self._orders[oid])
        return self._orders[oid]

    def delete(self, order_id: str) -> Optional[dict[str, Any]]:
        """永久移除指定訂單並清理 access_token 索引。"""
        oid = str(order_id)
        removed = self._orders.pop(oid, None)
        if not removed:
            return None
        tok = removed.get("access_token")
        if tok:
            self._tokens.pop(tok, None)
        self._subscribers.pop(oid, None)
        self._save()
        logger.info(f"🗑️ 已移除訂單紀錄: {oid}")
        return removed

    def find_by_merchant_trade_no(self, merchant_trade_no: str) -> Optional[dict[str, Any]]:
        """依金流交易編號（含歷次重付 trade_attempts）全量查找訂單。"""
        if not merchant_trade_no:
            return None
        for record in self._orders.values():
            if record.get("merchant_trade_no") == merchant_trade_no or merchant_trade_no in (
                record.get("trade_attempts") or []
            ):
                return record
        return None

    def count_coupon_usage(self, coupon_code: str) -> int:
        """統計此優惠碼目前已被未終止（含 pending_payment）訂單使用的總次數。"""
        target = str(coupon_code or "").strip().upper()
        if not target:
            return 0
        count = 0
        for record in self._orders.values():
            if record.get("status") in ("failed", "cancelled", "stopped", "payment_failed"):
                continue
            used_code = str((record.get("pricing") or {}).get("coupon_code") or "").strip().upper()
            if used_code == target:
                count += 1
        return count

    def has_coupon_usage(self, phone: str, coupon_code: str) -> bool:
        """該手機是否已有未終止（含 pending_payment）的訂單使用過此優惠碼。"""
        for record in self._orders.values():
            if record.get("status") in ("failed", "cancelled", "stopped", "payment_failed"):
                continue
            existing_phone = re.sub(r"\D", "", str((record.get("customer") or {}).get("phone") or ""))
            if existing_phone == phone and (record.get("pricing") or {}).get("coupon_code") == coupon_code:
                return True
        return False

    def list_all(self, limit: int | None = None) -> list[dict[str, Any]]:
        """取得所有訂單（依建立時間倒序；limit=None 時回傳全量，避免超過筆數上限時漏掃活躍單）。"""
        sorted_orders = sorted(
            self._orders.values(),
            key=lambda x: x.get("created_at", ""),
            reverse=True,
        )
        return sorted_orders if limit is None else sorted_orders[:limit]


# 全域單例
order_store = LocalOrderStore()
