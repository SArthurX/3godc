"""
CloudPrint Backend — 切片使用統計持久化服務 (data/slice_stats.json)

輕量級原子寫入統計模組，統一彙總：
- Cloudflare Worker 邊緣快取命中 (edge_d1_cache / edge_r2_cache)
- Cloudflare Worker 直連遠端 OrcaSlicer (edge_orca)
- 主後端直接切片 (backend)

隱私與效能：
- 訪客 IP 僅取不可逆 SHA-256 前 10 碼作不重複人數 (UV) 估算，絕不保存原始 IP。
- 每日統計自動保留近 90 天；最近明細採 30 筆環形清單。
"""

from __future__ import annotations

from contextlib import suppress
from datetime import datetime, timedelta, timezone
import hashlib
import json
import logging
import os
from pathlib import Path
import threading
from typing import Any

logger = logging.getLogger(__name__)

SLICE_STATS_FILE = Path("./data/slice_stats.json")
_TW_TZ = timezone(timedelta(hours=8))
_MAX_DAILY_DAYS = 90
_MAX_VISITORS_PER_DAY = 2000
_MAX_RECENT_EVENTS = 30
_CACHE_SOURCES = {"edge_d1_cache", "edge_r2_cache", "cache"}


def _hash_visitor(client_ip: str | None) -> str:
    clean = str(client_ip or "").strip()
    if not clean or clean.lower() == "unknown":
        return ""
    return hashlib.sha256(f"cp-slice-v1:{clean}".encode("utf-8")).hexdigest()[:10]


def _tw_today_str(now: datetime | None = None) -> str:
    dt = (now or datetime.now(_TW_TZ)).astimezone(_TW_TZ)
    return dt.strftime("%Y-%m-%d")


class SliceStatsStore:
    """線程安全的切片使用統計管理器。"""

    def __init__(self, file_path: Path = SLICE_STATS_FILE) -> None:
        self._path = file_path
        self._lock = threading.RLock()
        self._data: dict[str, Any] | None = None

    def _default_state(self) -> dict[str, Any]:
        return {
            "totals": {
                "total": 0,
                "cache_hits": 0,
                "compute": 0,
                "failed": 0,
            },
            "daily": {},
            "recent": [],
            "updated_at": "",
        }

    def _load(self) -> dict[str, Any]:
        if self._data is not None:
            return self._data
        if not self._path.is_file():
            self._data = self._default_state()
            return self._data
        try:
            parsed = json.loads(self._path.read_text(encoding="utf-8"))
            if isinstance(parsed, dict):
                base = self._default_state()
                if isinstance(parsed.get("totals"), dict):
                    base["totals"].update(
                        {
                            k: max(0, int(parsed["totals"].get(k) or 0))
                            for k in ("total", "cache_hits", "compute", "failed")
                        }
                    )
                if isinstance(parsed.get("daily"), dict):
                    base["daily"] = parsed["daily"]
                if isinstance(parsed.get("recent"), list):
                    base["recent"] = parsed["recent"][:_MAX_RECENT_EVENTS]
                base["updated_at"] = str(parsed.get("updated_at") or "")
                self._data = base
                return self._data
        except Exception as e:
            logger.warning(f"⚠️ 讀取 {self._path} 失敗，初始化空白切片統計: {e}")
        self._data = self._default_state()
        return self._data

    def _save(self, data: dict[str, Any]) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        data["updated_at"] = datetime.now(timezone.utc).isoformat()
        tmp_path = self._path.with_suffix(".json.tmp")
        tmp_path.write_text(
            json.dumps(data, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        with suppress(OSError):
            os.chmod(tmp_path, 0o600)
        os.replace(tmp_path, self._path)

    def _prune_daily(self, daily: dict[str, Any], now_tw: datetime) -> None:
        cutoff = (now_tw - timedelta(days=_MAX_DAILY_DAYS)).strftime("%Y-%m-%d")
        stale = [k for k in daily.keys() if not isinstance(k, str) or k < cutoff]
        for k in stale:
            daily.pop(k, None)

    def record(
        self,
        *,
        source: str = "backend",
        status: str = "ok",
        client_ip: str | None = None,
        visitor_hash: str | None = None,
        filename: str = "",
        weight_g: float | None = None,
        print_time_sec: int | None = None,
        total_price: int | None = None,
        material: str = "",
        printer_id: str = "",
        job_id: str = "",
    ) -> None:
        clean_source = str(source or "backend").strip().lower()[:32]
        clean_status = "error" if str(status or "ok").strip().lower() == "error" else "ok"
        is_cache = clean_status == "ok" and clean_source in _CACHE_SOURCES
        is_compute = clean_status == "ok" and not is_cache
        vhash = str(visitor_hash or "").strip()[:16] or _hash_visitor(client_ip)

        now_utc = datetime.now(timezone.utc)
        now_tw = now_utc.astimezone(_TW_TZ)
        day_key = _tw_today_str(now_tw)

        with self._lock:
            data = self._load()
            totals = data["totals"]
            daily = data["daily"]
            bucket = daily.get(day_key)
            if not isinstance(bucket, dict):
                bucket = {
                    "total": 0,
                    "cache_hits": 0,
                    "compute": 0,
                    "failed": 0,
                    "visitors": [],
                }
                daily[day_key] = bucket

            if clean_status == "ok":
                totals["total"] += 1
                bucket["total"] = int(bucket.get("total") or 0) + 1
                if is_cache:
                    totals["cache_hits"] += 1
                    bucket["cache_hits"] = int(bucket.get("cache_hits") or 0) + 1
                elif is_compute:
                    totals["compute"] += 1
                    bucket["compute"] = int(bucket.get("compute") or 0) + 1
            else:
                totals["failed"] += 1
                bucket["failed"] = int(bucket.get("failed") or 0) + 1

            visitors = bucket.get("visitors")
            if not isinstance(visitors, list):
                visitors = []
                bucket["visitors"] = visitors
            if vhash and vhash not in visitors and len(visitors) < _MAX_VISITORS_PER_DAY:
                visitors.append(vhash)

            event = {
                "ts": now_utc.isoformat(),
                "source": clean_source,
                "status": clean_status,
                "filename": str(filename or "")[:120],
                "weight_g": round(float(weight_g), 2) if weight_g is not None else None,
                "print_time_sec": int(print_time_sec) if print_time_sec is not None else None,
                "total_price": int(total_price) if total_price is not None else None,
                "material": str(material or "")[:64],
                "printer_id": str(printer_id or "")[:32],
                "job_id": str(job_id or "")[:16],
                "visitor": vhash,
            }
            recent = data["recent"]
            recent.insert(0, event)
            del recent[_MAX_RECENT_EVENTS:]

            self._prune_daily(daily, now_tw)
            try:
                self._save(data)
            except Exception as e:
                logger.warning(f"⚠️ 寫入切片統計檔失敗: {e}")

    def get_summary(
        self,
        *,
        paid_order_count: int = 0,
        today_paid_orders: int = 0,
        days: int = 14,
    ) -> dict[str, Any]:
        now_tw = datetime.now(_TW_TZ)
        today_key = _tw_today_str(now_tw)
        window_days = max(7, min(60, int(days or 14)))

        with self._lock:
            data = self._load()
            totals = dict(data["totals"])
            daily = data["daily"]
            recent = list(data["recent"][:20])

            def _aggregate_days(num_days: int) -> dict[str, int]:
                agg_total = 0
                agg_cache = 0
                agg_compute = 0
                agg_failed = 0
                uniq: set[str] = set()
                for offset in range(num_days):
                    key = (now_tw - timedelta(days=offset)).strftime("%Y-%m-%d")
                    b = daily.get(key)
                    if not isinstance(b, dict):
                        continue
                    agg_total += int(b.get("total") or 0)
                    agg_cache += int(b.get("cache_hits") or 0)
                    agg_compute += int(b.get("compute") or 0)
                    agg_failed += int(b.get("failed") or 0)
                    for v in b.get("visitors") or []:
                        if v:
                            uniq.add(str(v))
                return {
                    "total": agg_total,
                    "cache_hits": agg_cache,
                    "compute": agg_compute,
                    "failed": agg_failed,
                    "unique_visitors": len(uniq),
                }

            today_stats = _aggregate_days(1)
            today_stats["paid_orders"] = max(0, int(today_paid_orders))
            last_7d = _aggregate_days(7)
            last_30d = _aggregate_days(30)

            daily_series: list[dict[str, Any]] = []
            for offset in range(window_days - 1, -1, -1):
                dt = now_tw - timedelta(days=offset)
                key = dt.strftime("%Y-%m-%d")
                b = daily.get(key) if isinstance(daily.get(key), dict) else {}
                daily_series.append(
                    {
                        "date": key,
                        "label": dt.strftime("%m/%d"),
                        "total": int(b.get("total") or 0),
                        "cache_hits": int(b.get("cache_hits") or 0),
                        "compute": int(b.get("compute") or 0),
                        "failed": int(b.get("failed") or 0),
                        "unique_visitors": len(b.get("visitors") or []),
                    }
                )

            all_total = int(totals.get("total") or 0)
            all_cache = int(totals.get("cache_hits") or 0)
            all_compute = int(totals.get("compute") or 0)
            all_failed = int(totals.get("failed") or 0)
            cache_hit_rate = round((all_cache / all_total) * 100, 1) if all_total > 0 else 0.0
            clean_paid = max(0, int(paid_order_count))
            conversion_rate = round((clean_paid / all_total) * 100, 1) if all_total > 0 else 0.0

            return {
                "today_date": today_key,
                "today": today_stats,
                "last_7d": last_7d,
                "last_30d": last_30d,
                "all_time": {
                    "total": all_total,
                    "cache_hits": all_cache,
                    "compute": all_compute,
                    "failed": all_failed,
                    "cache_hit_rate_pct": cache_hit_rate,
                    "paid_orders": clean_paid,
                    "conversion_rate_pct": conversion_rate,
                },
                "daily_series": daily_series,
                "recent": recent,
                "updated_at": data.get("updated_at") or "",
            }


slice_stats = SliceStatsStore()
