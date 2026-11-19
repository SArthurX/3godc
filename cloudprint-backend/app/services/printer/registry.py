"""
CloudPrint Backend — 多印表機群組註冊表 (PrinterRegistry)

職責：
1. 從 `runtime_config.get_printers()` 動態載入與熱重載所有已註冊列印機驅動 (`PrinterDriver`)
2. 統一依 `printer_id` / `profile_id` / 舊版 `printer_type` 正向解析每筆訂單對應的目標機台 (`resolve_for_order`)
3. 維護每台機台獨立的派工鎖 (`asyncio.Lock`)、遙測廣播器 (`TelemetryBroadcaster`) 與攝影機廣播器 (`CameraBroadcaster`)
4. 保持與單機全域 `moonraker` / `telemetry_broadcaster` / `camera_broadcaster` 的 100% 向下相容
"""

from __future__ import annotations

import asyncio
import json
import logging
import threading
from typing import Any

from app.services.core import runtime_config as runtime_config_mod
from app.services.printer.base import PrinterConfig, PrinterDriver
from app.services.printer.camera import CameraBroadcaster, camera_broadcaster
from app.services.printer.drivers import build_printer_driver
from app.services.printer.moonraker import (
    TelemetryBroadcaster,
    moonraker,
    telemetry_broadcaster,
)

logger = logging.getLogger(__name__)


class PrinterRegistry:
    """多台列印機之執行期驅動註冊與調度中樞。"""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._drivers: dict[str, PrinterDriver] = {}
        self._order: list[str] = []
        self._default_id: str | None = None
        self._fingerprint: str | None = None

        self._dispatch_locks: dict[str, asyncio.Lock] = {}
        self._telemetry_broadcasters: dict[str, TelemetryBroadcaster] = {}
        self._camera_broadcasters: dict[str, CameraBroadcaster] = {}

    def _current_raw_printers(self) -> list[dict[str, Any]]:
        return runtime_config_mod.runtime_config.get_printers()

    def _compute_fingerprint(self, raw_list: list[dict[str, Any]]) -> str:
        return json.dumps(raw_list, sort_keys=True, ensure_ascii=False)

    def _ensure_synced(self) -> None:
        raw_list = self._current_raw_printers()
        fp = self._compute_fingerprint(raw_list)
        if fp == self._fingerprint:
            return
        self.reload(raw_list=raw_list, fingerprint=fp)

    def reload(
        self,
        *,
        raw_list: list[dict[str, Any]] | None = None,
        fingerprint: str | None = None,
    ) -> None:
        """根據 runtime_config 重新同步所有列印機驅動實例，並關閉已移除機台之連線池。"""
        with self._lock:
            entries = raw_list if raw_list is not None else self._current_raw_printers()
            fp = fingerprint if fingerprint is not None else self._compute_fingerprint(entries)

            parsed_configs: list[PrinterConfig] = []
            for item in entries:
                try:
                    parsed_configs.append(PrinterConfig.from_dict(item))
                except ValueError as e:
                    logger.warning(f"⚠️ PrinterRegistry 略過無效設定 ({item.get('id')!r}): {e}")

            # 決定哪一台 Moonraker 機台共用全域 moonraker singleton（優先取預設 Moonraker，否則取第一台 Moonraker）
            primary_moonraker_id: str | None = None
            for cfg in parsed_configs:
                if cfg.driver == "moonraker" and cfg.is_default:
                    primary_moonraker_id = cfg.id
                    break
            if primary_moonraker_id is None:
                for cfg in parsed_configs:
                    if cfg.driver == "moonraker":
                        primary_moonraker_id = cfg.id
                        break

            old_drivers = self._drivers
            new_drivers: dict[str, PrinterDriver] = {}
            new_order: list[str] = []
            default_id: str | None = None

            for cfg in parsed_configs:
                shared = moonraker if cfg.id == primary_moonraker_id else None
                driver = build_printer_driver(cfg, shared_moonraker=shared)
                new_drivers[cfg.id] = driver
                new_order.append(cfg.id)
                if cfg.is_default:
                    default_id = cfg.id

            if default_id is None and new_order:
                enabled_first = next((pid for pid in new_order if new_drivers[pid].config.enabled), new_order[0])
                default_id = enabled_first

            # 關閉已移除或替換的非共享驅動
            for old_id, old_drv in old_drivers.items():
                if old_id not in new_drivers or new_drivers[old_id] is not old_drv:
                    try:
                        loop = asyncio.get_running_loop()
                        loop.create_task(old_drv.close())
                    except RuntimeError:
                        pass

            self._drivers = new_drivers
            self._order = new_order
            self._default_id = default_id
            self._fingerprint = fp

            # 同步預設機台之全域攝影機廣播器來源，使既有 /api/v1/printer/camera/ws 自動跟隨設定變更
            if default_id and default_id in new_drivers:
                self._bind_camera_broadcaster(default_id, camera_broadcaster)

            # 更新既有個別機台的攝影機廣播器來源
            for pid, bc in list(self._camera_broadcasters.items()):
                if pid not in new_drivers:
                    self._camera_broadcasters.pop(pid, None)
                elif pid != default_id:
                    self._bind_camera_broadcaster(pid, bc)

    def _bind_camera_broadcaster(self, printer_id: str, broadcaster: CameraBroadcaster) -> None:
        def _get_url(pid: str = printer_id) -> str:
            drv = self.get(pid)
            cfg = drv.get_camera_stream_config() if drv else None
            return cfg[0] if cfg else ""

        def _get_headers(pid: str = printer_id) -> dict[str, str]:
            drv = self.get(pid)
            cfg = drv.get_camera_stream_config() if drv else None
            return cfg[1] if cfg else {}

        broadcaster.reconfigure_source(_get_url, _get_headers)

    def list_printers(self, *, include_disabled: bool = False) -> list[PrinterDriver]:
        self._ensure_synced()
        with self._lock:
            drivers = [self._drivers[pid] for pid in self._order if pid in self._drivers]
            if include_disabled:
                return drivers
            return [d for d in drivers if d.config.enabled]

    def get_default_id(self) -> str | None:
        self._ensure_synced()
        with self._lock:
            return self._default_id

    def get_default(self) -> PrinterDriver | None:
        self._ensure_synced()
        with self._lock:
            if self._default_id and self._default_id in self._drivers:
                return self._drivers[self._default_id]
            return None

    def get(self, printer_id: str | None = None) -> PrinterDriver | None:
        """依 printer_id 取得驅動；未指定時回傳預設機台。"""
        self._ensure_synced()
        with self._lock:
            if not printer_id:
                return self.get_default()
            return self._drivers.get(str(printer_id).strip().lower())

    def get_dispatch_lock(self, printer_id: str | None = None) -> asyncio.Lock:
        """取得每台列印機獨立的派工鎖，避免多台機台互相阻塞。"""
        self._ensure_synced()
        key = (str(printer_id).strip().lower() if printer_id else "") or (self._default_id or "__default__")
        with self._lock:
            lock = self._dispatch_locks.get(key)
            if lock is None:
                lock = asyncio.Lock()
                self._dispatch_locks[key] = lock
            return lock

    def get_broadcaster(self, printer_id: str | None = None) -> TelemetryBroadcaster:
        """取得指定機台之遙測 SSE 廣播器（預設機台共用全域 telemetry_broadcaster）。"""
        self._ensure_synced()
        key = (str(printer_id).strip().lower() if printer_id else "") or (self._default_id or "")
        with self._lock:
            if not key or key == self._default_id:
                return telemetry_broadcaster
            bc = self._telemetry_broadcasters.get(key)
            if bc is None:
                bc = TelemetryBroadcaster()
                self._telemetry_broadcasters[key] = bc
            return bc

    def get_camera_broadcaster(self, printer_id: str | None = None) -> CameraBroadcaster:
        """取得指定機台之 WebSocket 攝影機廣播器（預設機台共用全域 camera_broadcaster）。"""
        self._ensure_synced()
        key = (str(printer_id).strip().lower() if printer_id else "") or (self._default_id or "")
        with self._lock:
            if not key or key == self._default_id:
                return camera_broadcaster
            bc = self._camera_broadcasters.get(key)
            if bc is None:
                bc = CameraBroadcaster(label=key)
                self._bind_camera_broadcaster(key, bc)
                self._camera_broadcasters[key] = bc
            return bc

    def _find_by_profile_id(self, profile_id: str) -> PrinterDriver | None:
        clean_prof = (profile_id or "").strip()
        if not clean_prof:
            return None
        for pid in self._order:
            drv = self._drivers.get(pid)
            if drv and clean_prof in drv.config.profile_ids:
                return drv
        return None

    def _find_by_hint(self, hint: str) -> PrinterDriver | None:
        """依機台代號、機台標籤 (tags) 或驅動類型尋找對應的已註冊列印機。"""
        clean = (hint or "").strip().lower()
        if not clean:
            return None
        if clean in self._drivers:
            return self._drivers[clean]
        for pid in self._order:
            drv = self._drivers.get(pid)
            if not drv:
                continue
            if clean in drv.config.tags or clean == drv.driver_type:
                return drv
        return None

    def resolve_for_order(self, order: dict[str, Any] | None) -> PrinterDriver | None:
        """
        依訂單內容正向解析負責此筆工單的列印機驅動：
        1. 明確指定之 `order["printer_id"]`（若指定了尚未註冊的 ID，回傳 None，絕不靜默落回其他機台）
        2. 訂單 `profile_id` 對應至已綁定該切片檔的列印機
        3. 選填之 `order["printer_tag"]`（或相容舊欄位 `printer_type`）比對已註冊機台之 id / tags / driver
           （若有指定但群組中無對應機台，同樣回傳 None，防誤派）
        4. 未指定任何機台條件之一般訂單 → 回退至系統預設機台 (`get_default()`)
        """
        self._ensure_synced()
        if not isinstance(order, dict):
            return self.get_default()

        with self._lock:
            explicit_pid = str(order.get("printer_id") or "").strip().lower()
            if explicit_pid:
                return self._drivers.get(explicit_pid)

            prof_match = self._find_by_profile_id(str(order.get("profile_id") or ""))
            if prof_match is not None:
                return prof_match

            hint = str(order.get("printer_tag") or order.get("printer_type") or "").strip().lower()
            if hint:
                return self._find_by_hint(hint)

            return self.get_default()

    def resolve_printer_id_for_new_order(
        self,
        *,
        printer_id: str = "",
        profile_id: str = "",
        printer_hint: str = "",
    ) -> str:
        """建立新訂單時解析應寫入訂單的唯一 `printer_id`（單一事實來源，不冗餘保存 printer_type）。"""
        self._ensure_synced()
        with self._lock:
            clean_pid = (printer_id or "").strip().lower()
            if clean_pid:
                return clean_pid

            prof_match = self._find_by_profile_id(profile_id)
            if prof_match is not None:
                return prof_match.printer_id

            clean_hint = (printer_hint or "").strip().lower()
            if clean_hint:
                hint_match = self._find_by_hint(clean_hint)
                return hint_match.printer_id if hint_match is not None else ""

            default_drv = self.get_default()
            return default_drv.printer_id if default_drv is not None else ""

    async def close_all(self) -> None:
        """關閉所有機台之 HTTP 連線池（應用程式關閉時呼叫）。"""
        with self._lock:
            drivers = list(self._drivers.values())
        for drv in drivers:
            try:
                await drv.close()
            except Exception as e:
                logger.warning(f"關閉列印機連線池失敗 ({drv.printer_id}): {e}")
        await moonraker.close()


printer_registry = PrinterRegistry()

