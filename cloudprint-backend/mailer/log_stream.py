"""
CloudPrint Mailer Microservice — In-Memory Log Ring Buffer & SSE Broadcaster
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

SERVICE_NAME = "mailer"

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
            r"((?:password|passwd|secret|api[_-]?key|access[_-]?token)\s*[=:]\s*)[^\s,&'\";]+",
            re.IGNORECASE,
        ),
        r"\1[REDACTED]",
    ),
)


def parse_level_floor(level: str | None) -> int:
    return LEVEL_MAP.get((level or "ALL").strip().upper(), 0)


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
    def __init__(self, *, max_entries: int = 800, max_subscribers: int = 10, queue_size: int = 200) -> None:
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
                    "service": SERVICE_NAME,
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
                raise RuntimeError("Mailer 即時日誌訂閱數已達上限")
            self._sub_seq += 1
            sub_id = self._sub_seq
            self._subscribers[sub_id] = (loop, queue)
        return sub_id, queue

    def unsubscribe(self, sub_id: int) -> None:
        with self._lock:
            self._subscribers.pop(sub_id, None)


log_broadcaster = InMemoryLogBroadcaster()


def install_log_stream_handler() -> None:
    root_logger = logging.getLogger()
    if log_broadcaster not in root_logger.handlers:
        root_logger.addHandler(log_broadcaster)
    for name in ("uvicorn.error", "uvicorn.access"):
        uv_logger = logging.getLogger(name)
        if not uv_logger.propagate and log_broadcaster not in uv_logger.handlers:
            uv_logger.addHandler(log_broadcaster)
