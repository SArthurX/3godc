"""
Unit tests for app.services.core.log_stream (ring buffer, redaction, filtering & async SSE pub/sub).
"""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path
import sys
import threading
import unittest

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.services.core.log_stream import (
    InMemoryLogBroadcaster,
    matches_log_filter,
    parse_level_floor,
    redact_sensitive_text,
)


class TestInMemoryLogBroadcaster(unittest.TestCase):
    def test_redacts_bearer_tokens_and_secret_kv(self) -> None:
        raw = "Authorization: Bearer super_secret_token_12345 CheckMacValue=ABCDEF123456 password=my_pw"
        redacted = redact_sensitive_text(raw)
        self.assertNotIn("super_secret_token_12345", redacted)
        self.assertNotIn("ABCDEF123456", redacted)
        self.assertNotIn("my_pw", redacted)
        self.assertIn("Bearer [REDACTED]", redacted)
        self.assertIn("CheckMacValue=[REDACTED]", redacted)
        self.assertIn("password=[REDACTED]", redacted)

    def test_ring_buffer_snapshot_filter_and_clear(self) -> None:
        broadcaster = InMemoryLogBroadcaster(max_entries=3)
        test_logger = logging.getLogger("test.log_stream.buffer")
        test_logger.propagate = False
        test_logger.setLevel(logging.DEBUG)
        test_logger.addHandler(broadcaster)
        try:
            test_logger.info("first info")
            test_logger.warning("second warn order CP123")
            test_logger.error("third error fail")
            test_logger.info("fourth info evicts first")

            all_items = broadcaster.snapshot(limit=10)
            self.assertEqual(len(all_items), 3)
            self.assertEqual([e["message"] for e in all_items], [
                "second warn order CP123",
                "third error fail",
                "fourth info evicts first",
            ])

            warn_up = broadcaster.snapshot(limit=10, level="WARNING")
            self.assertEqual(len(warn_up), 2)
            self.assertTrue(all(e["levelno"] >= logging.WARNING for e in warn_up))

            matched = broadcaster.snapshot(limit=10, query="cp123")
            self.assertEqual(len(matched), 1)
            self.assertEqual(matched[0]["level"], "WARNING")

            cleared = broadcaster.clear()
            self.assertEqual(cleared, 3)
            self.assertEqual(broadcaster.snapshot(limit=10), [])
        finally:
            test_logger.removeHandler(broadcaster)

    def test_cross_thread_async_pubsub_and_subscriber_cap(self) -> None:
        async def _scenario() -> None:
            broadcaster = InMemoryLogBroadcaster(max_entries=20, max_subscribers=1, queue_size=2)
            test_logger = logging.getLogger("test.log_stream.async")
            test_logger.propagate = False
            test_logger.setLevel(logging.INFO)
            test_logger.addHandler(broadcaster)
            try:
                sub_id, queue = broadcaster.subscribe()
                with self.assertRaises(RuntimeError):
                    broadcaster.subscribe()

                # Emit from background worker thread to verify thread-safe call_soon_threadsafe
                t = threading.Thread(target=lambda: test_logger.info("hello from worker thread Bearer secret_token_9999"))
                t.start()
                t.join()

                entry = await asyncio.wait_for(queue.get(), timeout=2.0)
                self.assertIn("hello from worker thread", entry["message"])
                self.assertIn("Bearer [REDACTED]", entry["message"])
                self.assertNotIn("secret_token_9999", entry["message"])

                broadcaster.unsubscribe(sub_id)
                self.assertEqual(broadcaster.stats()["subscribers"], 0)
            finally:
                test_logger.removeHandler(broadcaster)

        asyncio.run(_scenario())

    def test_level_floor_and_filter_helper(self) -> None:
        self.assertEqual(parse_level_floor("ALL"), 0)
        self.assertEqual(parse_level_floor("warn"), logging.WARNING)
        self.assertEqual(parse_level_floor("ERROR"), logging.ERROR)
        entry = {"service": "orca", "level": "WARNING", "levelno": logging.WARNING, "logger": "orca-service", "message": "printer offline"}
        self.assertTrue(matches_log_filter(entry, min_levelno=logging.INFO, query="offline"))
        self.assertTrue(matches_log_filter(entry, min_levelno=logging.INFO, query="orca"))
        self.assertFalse(matches_log_filter(entry, min_levelno=logging.ERROR, query="offline"))

    def test_orca_and_mailer_log_broadcasters_tag_service_name(self) -> None:
        from mailer import log_stream as mailer_ls
        from orca import log_stream as orca_ls

        for mod, expected_svc in ((orca_ls, "orca"), (mailer_ls, "mailer")):
            b = mod.InMemoryLogBroadcaster(max_entries=10)
            lg = logging.getLogger(f"test.{expected_svc}.ls")
            lg.propagate = False
            lg.setLevel(logging.INFO)
            lg.addHandler(b)
            try:
                lg.info("service log test Bearer secret_abc_9999")
                items = b.snapshot(limit=5)
                self.assertEqual(len(items), 1)
                self.assertEqual(items[0]["service"], expected_svc)
                self.assertIn("Bearer [REDACTED]", items[0]["message"])
                self.assertNotIn("secret_abc_9999", items[0]["message"])
            finally:
                lg.removeHandler(b)


if __name__ == "__main__":
    unittest.main(verbosity=2)
