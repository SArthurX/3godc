"""
CloudPrint SaaS — Lightweight Sliding-Window Rate Limiter
---------------------------------------------------------
防止登入暴力破解、大量假帳號註冊搶佔商店 slug、訂單電話窮舉與免費估價濫用。
具記憶體上限保護（超過 max_keys 時自動淘汰最舊鍵），避免攻擊者以隨機 IP 撐爆 RAM。
"""

from __future__ import annotations

from collections import OrderedDict, deque
import threading
import time

from fastapi import HTTPException, Request, status


def get_client_ip(request: Request) -> str:
    cf_ip = (request.headers.get("CF-Connecting-IP") or "").strip()
    if cf_ip:
        return cf_ip[:64]
    xff = (request.headers.get("X-Forwarded-For") or "").strip()
    if xff:
        return xff.split(",")[0].strip()[:64]
    if request.client and request.client.host:
        return str(request.client.host)[:64]
    return "unknown"


class SlidingWindowRateLimiter:
    def __init__(self, *, max_requests: int, window_sec: int, max_keys: int = 10000) -> None:
        self.max_requests = max(1, int(max_requests))
        self.window_sec = max(1, int(window_sec))
        self.max_keys = max(100, int(max_keys))
        self._lock = threading.Lock()
        self._buckets: OrderedDict[str, deque[float]] = OrderedDict()

    def check(self, key: str, *, detail: str = "請求過於頻繁，請稍後再試。") -> None:
        now = time.monotonic()
        cutoff = now - self.window_sec
        with self._lock:
            dq = self._buckets.get(key)
            if dq is None:
                if len(self._buckets) >= self.max_keys:
                    self._buckets.popitem(last=False)
                dq = deque()
                self._buckets[key] = dq
            else:
                self._buckets.move_to_end(key)

            while dq and dq[0] <= cutoff:
                dq.popleft()

            if len(dq) >= self.max_requests:
                retry_after = max(1, int(self.window_sec - (now - dq[0])))
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail=detail,
                    headers={"Retry-After": str(retry_after)},
                )
            dq.append(now)

    def reset(self) -> None:
        with self._lock:
            self._buckets.clear()


# 各高風險公開端點專屬限流器
login_limiter = SlidingWindowRateLimiter(max_requests=10, window_sec=300)
register_limiter = SlidingWindowRateLimiter(max_requests=5, window_sec=3600)
order_lookup_limiter = SlidingWindowRateLimiter(max_requests=15, window_sec=300)
shop_quote_limiter = SlidingWindowRateLimiter(max_requests=30, window_sec=600)
