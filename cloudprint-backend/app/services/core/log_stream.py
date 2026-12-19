"""
CloudPrint Backend — 即時日誌記憶體緩衝區與 SSE 廣播器
-------------------------------------------------------
- 以執行緒安全的固定長度 Ring Buffer (deque) 保留最近 N 筆後端與 Uvicorn 日誌，不佔磁碟空間。
- 透過 asyncio.Queue 向已驗證的 /admin 管理員即時推送 Server-Sent Events (SSE)。
- 內建敏感字串遮罩（Bearer Token、金流雜湊、密碼參數），降低後台截圖或匯出外洩風險。
"""

from __future__ import annotations

import asyncio
from collections import deque
from datetime import datetime, timezone
import logging
import re
import threading
import traceback
from typing import Any

LEVEL_MAP: dict[str, int] = {
    "ALL": 0,
    "DEBUG": logging.DEBUG,
    "INFO": logging.INFO,
    "WARNING": logging.WARNING,
    "WARN": logging.WARNING,
    "ERROR": logging.ERROR,
    "CRITICAL": logging.CRITICAL,
}

_REDACT_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"(Bearer\s+)[A-Za-z0-9._\-+/=]{8,}", re.IGNORECASE), r"\1[REDACTED]"),
    (
        re.compile(
            r"((?:password|passwd|secret|api[_-]?key|access[_-]?token|hash[_-]?key|hash[_-]?iv|checkmacvalue)\s*[=:]\s*)[^\s,&'\";]+",
            re.IGNORECASE,
        ),
        r"\1[REDACTED]",
    ),
)


def parse_level_floor(level: str | None) -> int:
    key = (level or "ALL").strip().upper()
    return LEVEL_MAP.get(key, 0)


def redact_sensitive_text(text: str) -> str:
    out = text
    for pattern, repl in _REDACT_PATTERNS:
        out = pattern.sub(repl, out)
    return out


def matches_log_filter(entry: dict[str, Any], *, min_levelno: int = 0, query: str = "") -> bool:
    if min_levelno > 0 and int(entry.get("levelno", 0)) < min_levelno:
        return False
    q = query.strip().lower()
    if q:
        haystack = f"{entry.get('service', '')} {entry.get('level', '')} {entry.get('logger', '')} {entry.get('message', '')}".lower()
        if q not in haystack:
            return False
    return True


class InMemoryLogBroadcaster(logging.Handler):
    """將 Python logging 紀錄寫入固定大小環形緩衝區，並即時非同步廣播給訂閱的管理後台。"""

    def __init__(self, *, max_entries: int = 4000, max_subscribers: int = 20, queue_size: int = 250) -> None:
        super().__init__(level=logging.DEBUG)
        self.max_entries = max_entries
        self.max_subscribers = max_subscribers
        self.queue_size = queue_size
        self._lock = threading.Lock()
        self._seq = 0
        self._buffer: deque[dict[str, Any]] = deque(maxlen=max_entries)
        self._subscribers: dict[int, tuple[asyncio.AbstractEventLoop, asyncio.Queue[dict[str, Any]]]] = {}
        self._sub_seq = 0

    @staticmethod
    def _enqueue_nonblocking(queue: asyncio.Queue[dict[str, Any]], entry: dict[str, Any]) -> None:
        try:
            if queue.full():
                try:
                    queue.get_nowait()
                except asyncio.QueueEmpty:
                    pass
            queue.put_nowait(entry)
        except Exception:
            pass

    def emit(self, record: logging.LogRecord) -> None:
        try:
            msg = record.getMessage()
            if record.exc_info:
                exc_text = "".join(traceback.format_exception(*record.exc_info)).rstrip()
                msg = f"{msg}\n{exc_text}" if msg else exc_text
            if len(msg) > 4000:
                msg = msg[:4000] + " …[truncated]"
            msg = redact_sensitive_text(msg)

            ts_dt = datetime.fromtimestamp(record.created, tz=timezone.utc)
            with self._lock:
                self._seq += 1
                entry: dict[str, Any] = {
                    "id": self._seq,
                    "uid": f"backend:{self._seq}",
                    "service": "backend",
                    "ts": ts_dt.isoformat(),
                    "level": record.levelname,
                    "levelno": record.levelno,
                    "logger": record.name,
                    "message": msg,
                }
                self._buffer.append(entry)
                subs = list(self._subscribers.values())

            for loop, queue in subs:
                if not loop.is_closed():
                    try:
                        loop.call_soon_threadsafe(self._enqueue_nonblocking, queue, entry)
                    except RuntimeError:
                        pass
        except Exception:
            # 日誌 Handler 絕不可向外拋出例外影響主業務流程
            pass

    def snapshot(self, *, limit: int = 200, level: str = "ALL", query: str = "") -> list[dict[str, Any]]:
        min_levelno = parse_level_floor(level)
        safe_limit = max(1, min(int(limit or 200), self.max_entries))
        with self._lock:
            items = list(self._buffer)
        if min_levelno > 0 or query.strip():
            items = [e for e in items if matches_log_filter(e, min_levelno=min_levelno, query=query)]
        return items[-safe_limit:]

    def stats(self) -> dict[str, int]:
        with self._lock:
            return {
                "buffered": len(self._buffer),
                "capacity": self.max_entries,
                "subscribers": len(self._subscribers),
            }

    def clear(self) -> int:
        with self._lock:
            cleared = len(self._buffer)
            self._buffer.clear()
            return cleared

    def subscribe(self) -> tuple[int, asyncio.Queue[dict[str, Any]]]:
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=self.queue_size)
        with self._lock:
            if len(self._subscribers) >= self.max_subscribers:
                raise RuntimeError("同時監看即時日誌的連線數已達上限，請先關閉多餘分頁後再試。")
            self._sub_seq += 1
            sub_id = self._sub_seq
            self._subscribers[sub_id] = (loop, queue)
        return sub_id, queue

    def unsubscribe(self, sub_id: int) -> None:
        with self._lock:
            self._subscribers.pop(sub_id, None)


log_broadcaster = InMemoryLogBroadcaster(max_entries=4000, max_subscribers=20, queue_size=250)


def install_log_stream_handler() -> None:
    """冪等掛載即時日誌 Handler 至 root logger 與不向上傳遞的 uvicorn logger。"""
    root_logger = logging.getLogger()
    if log_broadcaster not in root_logger.handlers:
        root_logger.addHandler(log_broadcaster)

    # Uvicorn 預設將 uvicorn.error / uvicorn.access 設為 propagate=False，
    # 需個別補掛才能同步看見 HTTP 存取與伺服器事件（且避免 propagate=True 時重複收集）
    for name in ("uvicorn.error", "uvicorn.access"):
        uv_logger = logging.getLogger(name)
        if not uv_logger.propagate and log_broadcaster not in uv_logger.handlers:
            uv_logger.addHandler(log_broadcaster)
