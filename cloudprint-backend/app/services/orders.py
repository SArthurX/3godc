"""
CloudPrint Backend — 本地簡易訂單存儲服務（階段一 MVP）

在尚未正式接入 PostgreSQL 前，提供輕量 JSON 持久化存儲，
確保在重整頁面、重啟伺服器或跨分頁時，訂單資訊不會遺失。
"""

import json
import logging
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

logger = logging.getLogger(__name__)

DATA_DIR = Path("./data")
ORDERS_FILE = DATA_DIR / "orders.json"


class LocalOrderStore:
    def __init__(self):
        self._orders: dict[str, dict[str, Any]] = {}
        self._load()

    def _load(self):
        """從本地 orders.json 載入歷史訂單。"""
        try:
            if ORDERS_FILE.exists():
                raw = ORDERS_FILE.read_text(encoding="utf-8")
                self._orders = json.loads(raw)
                logger.info(f"📦 已載入 {len(self._orders)} 筆本地訂單記錄")
        except Exception as e:
            logger.warning(f"⚠️ 讀取 orders.json 失敗: {e}，使用空白字典初始化")
            self._orders = {}

    def _save(self):
        """將訂單數據持久化至 orders.json。"""
        try:
            DATA_DIR.mkdir(parents=True, exist_ok=True)
            ORDERS_FILE.write_text(
                json.dumps(self._orders, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except Exception as e:
            logger.error(f"❌ 儲存 orders.json 失敗: {e}")

    def create(self, order_data: dict[str, Any]) -> dict[str, Any]:
        """新增或覆蓋訂單。"""
        order_id = order_data.get("id") or order_data.get("orderId")
        if not order_id:
            now = datetime.now()
            order_id = f"CP{now.strftime('%Y%m%d')}{now.strftime('%H%M%S')[-3:]}"
            order_data["id"] = order_id
            order_data["orderId"] = order_id

        if "created_at" not in order_data:
            order_data["created_at"] = datetime.utcnow().isoformat() + "Z"

        self._orders[order_id] = order_data
        self._save()
        logger.info(f"📝 建立/更新本地訂單: {order_id}")
        return order_data

    def get(self, order_id: str) -> Optional[dict[str, Any]]:
        """取得單一訂單。"""
        return self._orders.get(order_id)

    def update(self, order_id: str, updates: dict[str, Any]) -> Optional[dict[str, Any]]:
        """更新訂單欄位。"""
        if order_id not in self._orders:
            return None
        self._orders[order_id].update(updates)
        self._save()
        return self._orders[order_id]

    def list_all(self, limit: int = 50) -> list[dict[str, Any]]:
        """取得所有訂單（依建立時間倒序）。"""
        sorted_orders = sorted(
            self._orders.values(),
            key=lambda x: x.get("created_at", ""),
            reverse=True,
        )
        return sorted_orders[:limit]


# 全域單例
order_store = LocalOrderStore()
