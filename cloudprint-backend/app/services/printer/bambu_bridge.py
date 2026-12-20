"""
CloudPrint Backend — Bambu Bridge 列印機驅動 (BambuBridgePrinterDriver)

透過居家 RPi Zero 2 W 執行的輕量級 `bambu-bridge` HTTP 閘道（經由 Cloudflare Tunnel 或區網），
控制 Bambu Lab A1 Mini (LAN Only + Developer Mode) 的遙測、開印、暫停／繼續／取消、
縮時影片下載與即時攝影機串流。
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any
import urllib.parse

import httpx

from app.config import settings
from app.services.printer.base import (
    PrinterCapabilities,
    PrinterConfig,
    PrinterDriver,
    build_printer_auth_headers,
)
from app.services.printer.moonraker import PrinterState, PrinterTelemetry

logger = logging.getLogger(__name__)

_STATE_LOOKUP: dict[str, PrinterState] = {
    "standby": PrinterState.STANDBY,
    "idle": PrinterState.STANDBY,
    "printing": PrinterState.PRINTING,
    "running": PrinterState.PRINTING,
    "paused": PrinterState.PAUSED,
    "pause": PrinterState.PAUSED,
    "complete": PrinterState.COMPLETE,
    "finish": PrinterState.COMPLETE,
    "cancelled": PrinterState.CANCELLED,
    "canceled": PrinterState.CANCELLED,
    "error": PrinterState.ERROR,
    "failed": PrinterState.ERROR,
}


_BAMBU_PREP_STAGES = frozenset({
    1, 2, 3, 4, 7, 8, 9, 11, 12, 13, 14, 15, 18, 19, 22, 24, 25, 29, 31,
})

# Bambu Lab 使用者取消列印時回報之 print_error 低 16 位代碼（0x03008001 / 0x05008001 / 0x0300400C / 0x0500400C）
_BAMBU_USER_CANCEL_ERROR_LOW16 = frozenset({0x8001, 0x400C})


def _is_bambu_user_cancel_error(print_error: int) -> bool:
    if print_error == 0:
        return True
    return (print_error & 0xFFFF) in _BAMBU_USER_CANCEL_ERROR_LOW16


def _safe_float(val: Any, default: float = 0.0) -> float:
    try:
        return float(val)
    except (TypeError, ValueError):
        return default


def _safe_int(val: Any, default: int = 0) -> int:
    try:
        return int(float(val))
    except (TypeError, ValueError):
        return default


def _parse_bool_option(raw: str | None, default: bool) -> bool:
    if raw is None or raw == "":
        return default
    return str(raw).strip().lower() in ("1", "true", "yes", "on")


def _parse_ams_slot(raw: Any, default: int = 0) -> int:
    if raw is None or str(raw).strip() == "":
        return default
    try:
        val = int(str(raw).strip())
        return val if 0 <= val <= 15 else default
    except (TypeError, ValueError):
        return default


def _sanitize_ams_trays(raw: Any) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        return []
    out: list[dict[str, Any]] = []
    for item in raw[:16]:
        if not isinstance(item, dict):
            continue
        try:
            slot = int(item.get("slot", len(out)))
        except (TypeError, ValueError):
            continue
        if not (0 <= slot <= 15):
            continue
        tray_id = int(item.get("tray_id", slot % 4))
        ams_id = int(item.get("ams_id", slot // 4))
        label = str(item.get("label") or f"A{tray_id + 1}").strip()[:12]
        material = str(item.get("material") or "").strip()[:32]
        sub_brand = str(item.get("sub_brand") or "").strip()[:48]
        color = str(item.get("color") or "").strip()[:16]
        raw_remain = item.get("remain")
        remain: int | None = None
        if isinstance(raw_remain, (int, float)) and 0 <= int(raw_remain) <= 100:
            remain = int(raw_remain)
        out.append(
            {
                "slot": slot,
                "ams_id": ams_id,
                "tray_id": tray_id,
                "label": label,
                "material": material,
                "sub_brand": sub_brand,
                "color": color,
                "empty": bool(item.get("empty", not bool(material))),
                "active": bool(item.get("active", False)),
                "remain": remain,
            }
        )
    out.sort(key=lambda x: x["slot"])
    return out


class BambuBridgePrinterDriver(PrinterDriver):
    """透過 `bambu-bridge` HTTP 閘道通訊之 Bambu Lab 網路自動化列印機驅動。"""

    def __init__(self, config: PrinterConfig) -> None:
        super().__init__(config)
        self._base_url = (config.host or "").strip().rstrip("/")
        self._timeout = float(config.timeout_sec or 10.0)
        self._client: httpx.AsyncClient | None = None
        self._client_signature: tuple[Any, ...] | None = None
        self._cancelled_by_user: bool = False
        self._saw_failed_after_cancel: bool = False
        self._conn_log_state: str | None = None

    @property
    def base_url(self) -> str:
        return self._base_url

    @property
    def effective_headers(self) -> dict[str, str]:
        headers = dict(build_printer_auth_headers(self._config))
        opts = self._config.driver_options or {}
        if opts.get("bambu_ip"):
            headers["X-Bambu-Ip"] = str(opts["bambu_ip"]).strip()
        if opts.get("bambu_serial"):
            headers["X-Bambu-Serial"] = str(opts["bambu_serial"]).strip()
        if opts.get("access_code"):
            headers["X-Bambu-Access-Code"] = str(opts["access_code"]).strip()
        return headers

    @property
    def capabilities(self) -> PrinterCapabilities:
        has_cam = bool(
            (self._config.webcam_stream_url or "").strip()
            or (self._config.webcam_snapshot_url or "").strip()
            or self._base_url
        )
        return PrinterCapabilities(
            supports_remote_dispatch=True,
            supports_telemetry=True,
            supports_camera=has_cam,
            supports_timelapse=bool(self._config.timelapse_enabled and settings.timelapse_enabled),
            supports_pause_resume=True,
            supports_cancel=True,
            supports_emergency_stop=True,
            supports_firmware_restart=False,
            supports_manual_status=False,
            artifact_format=self._config.artifact_format or "gcode",
            max_colors=self._config.max_colors,
        )

    async def _get_client(self) -> httpx.AsyncClient:
        if not self._base_url:
            raise httpx.ConnectError("尚未設定 Bambu Bridge 主機網址")
        headers = self.effective_headers
        sig = (self._base_url, self._timeout, tuple(sorted(headers.items())))
        if self._client is None or self._client.is_closed or self._client_signature != sig:
            if self._client is not None and not self._client.is_closed:
                await self._client.aclose()
            self._client = httpx.AsyncClient(
                base_url=self._base_url,
                timeout=self._timeout,
                headers=headers,
            )
            self._client_signature = sig
        return self._client

    def _map_telemetry_payload(self, data: dict[str, Any]) -> PrinterTelemetry:
        raw_state = str(data.get("state") or "").strip().lower()
        state = _STATE_LOOKUP.get(raw_state, PrinterState.UNKNOWN)

        nozzle_temp = _safe_float(data.get("nozzle_temp", data.get("nozzle_temper")), 0.0)
        nozzle_target = _safe_float(data.get("nozzle_target", data.get("nozzle_target_temper")), 0.0)
        bed_temp = _safe_float(data.get("bed_temp", data.get("bed_temper")), 0.0)
        bed_target = _safe_float(data.get("bed_target", data.get("bed_target_temper")), 0.0)

        if "mc_percent" in data and data["mc_percent"] is not None:
            progress = max(0.0, min(1.0, _safe_float(data["mc_percent"], 0.0) / 100.0))
        else:
            raw_prog = _safe_float(data.get("progress"), 0.0)
            progress = max(0.0, min(1.0, raw_prog / 100.0 if raw_prog > 1.0 else raw_prog))

        filename = str(
            data.get("filename")
            or data.get("subtask_name")
            or data.get("gcode_file")
            or ""
        ).strip()

        print_duration = max(
            0.0,
            _safe_float(data.get("print_duration_sec", data.get("print_duration")), 0.0),
        )
        is_connected = bool(data.get("is_connected", True))
        error_message = str(data.get("error_message") or "").strip()
        ams_trays = _sanitize_ams_trays(data.get("ams_trays"))
        raw_tray_now = data.get("ams_tray_now")
        ams_tray_now: int | None = None
        if raw_tray_now is not None and str(raw_tray_now).strip() != "":
            try:
                parsed_now = int(raw_tray_now)
                if 0 <= parsed_now <= 15 or parsed_now == 254:
                    ams_tray_now = parsed_now
            except (TypeError, ValueError):
                ams_tray_now = None

        layer_num = max(0, _safe_int(data.get("layer_num"), 0))
        total_layer_num = max(0, _safe_int(data.get("total_layer_num"), 0))
        raw_stg = data.get("stg_cur")
        stage_code: int | None = _safe_int(raw_stg, -1) if raw_stg is not None and str(raw_stg).strip() != "" else None
        raw_gcode_state = str(data.get("gcode_state") or "").strip().upper()
        print_error = _safe_int(data.get("print_error"), 0)

        # Bambu 韌體無 CANCELLED 狀態，使用者執行溫和終止／急停後會回報 gcode_state=FAILED；
        # 即使 RPi 端仍跑舊版 bambu-bridge 回傳 state="error"，後端也應將使用者取消辨識為 CANCELLED，
        # 讓機台保持在可調度狀態，同時保留真正非零硬體故障的 ERROR 保護。
        if state in (PrinterState.STANDBY, PrinterState.COMPLETE):
            self._cancelled_by_user = False
            self._saw_failed_after_cancel = False
        elif state == PrinterState.PRINTING and self._saw_failed_after_cancel:
            self._cancelled_by_user = False
            self._saw_failed_after_cancel = False
        elif state == PrinterState.ERROR:
            if self._cancelled_by_user or (
                raw_gcode_state == "FAILED" and _is_bambu_user_cancel_error(print_error)
            ):
                state = PrinterState.CANCELLED
                if self._cancelled_by_user:
                    self._saw_failed_after_cancel = True
                if error_message.startswith("Bambu print_error:"):
                    error_message = ""

        is_preparing = False
        if state == PrinterState.PRINTING:
            if isinstance(data.get("is_preparing"), bool):
                is_preparing = data["is_preparing"]
            elif raw_gcode_state == "PREPARE":
                is_preparing = True
            elif layer_num == 0:
                if stage_code is not None and (
                    stage_code in _BAMBU_PREP_STAGES or (stage_code == 255 and progress < 0.05)
                ):
                    is_preparing = True
                elif total_layer_num > 0:
                    is_preparing = True
                elif (nozzle_target > 0 and nozzle_temp < nozzle_target - 5.0) or (
                    bed_target > 0 and bed_temp < bed_target - 3.0
                ):
                    is_preparing = True
                elif raw_gcode_state == "RUNNING" and nozzle_target <= 0 and bed_target <= 0 and progress < 0.05:
                    is_preparing = True

        return PrinterTelemetry(
            nozzle_temp=round(nozzle_temp, 1),
            nozzle_target=round(nozzle_target, 1),
            bed_temp=round(bed_temp, 1),
            bed_target=round(bed_target, 1),
            state=state,
            filename=filename,
            progress=progress,
            print_duration=print_duration,
            is_connected=is_connected,
            error_message=error_message,
            ams_trays=ams_trays,
            ams_tray_now=ams_tray_now,
            is_preparing=is_preparing,
            stage_code=stage_code,
            layer_num=layer_num,
            total_layer_num=total_layer_num,
        )

    def _record_conn_state(self, state_key: str, *, log_level: int = logging.INFO, message: str = "") -> None:
        if self._conn_log_state == state_key:
            return
        prev = self._conn_log_state
        self._conn_log_state = state_key
        if state_key == "online":
            if prev is not None:
                logger.info(f"🟢 Bambu 機台 ({self.printer_id}) 已恢復連線")
            return
        if message:
            logger.log(log_level, message)

    async def get_telemetry(self) -> PrinterTelemetry:
        try:
            client = await self._get_client()
            resp = await client.get("/telemetry")
            resp.raise_for_status()
            payload = resp.json()
            if not isinstance(payload, dict):
                self._record_conn_state(
                    "error:bad_payload",
                    log_level=logging.WARNING,
                    message=f"⚠️ Bambu Bridge ({self.printer_id}) 回傳格式異常",
                )
                return PrinterTelemetry(
                    state=PrinterState.UNKNOWN,
                    is_connected=False,
                    error_message="Bambu Bridge 回傳格式異常",
                )
            t = self._map_telemetry_payload(payload)
            if t.is_connected:
                self._record_conn_state("online")
            else:
                self._record_conn_state(
                    "offline:mqtt",
                    log_level=logging.INFO,
                    message=f"💤 Bambu 機台 ({self.printer_id}) 離線或已關機（等待 MQTT 上線）",
                )
            return t
        except httpx.TimeoutException:
            self._record_conn_state(
                "offline:timeout",
                log_level=logging.INFO,
                message=f"💤 Bambu Bridge ({self.printer_id}) 連線逾時（機台或橋接器可能離線）",
            )
            return PrinterTelemetry(
                state=PrinterState.UNKNOWN,
                is_connected=False,
                error_message="列印機未開機或橋接服務逾時",
            )
        except httpx.HTTPStatusError as exc:
            code = exc.response.status_code if exc.response is not None else 0
            if code in (502, 503, 504):
                self._record_conn_state(
                    f"offline:http_{code}",
                    log_level=logging.INFO,
                    message=f"💤 Bambu Bridge ({self.printer_id}) 離線或已關機 (HTTP {code})",
                )
                return PrinterTelemetry(
                    state=PrinterState.UNKNOWN,
                    is_connected=False,
                    error_message="列印機未開機或橋接服務離線",
                )
            self._record_conn_state(
                f"error:http_{code}",
                log_level=logging.WARNING,
                message=f"⚠️ Bambu Bridge ({self.printer_id}) HTTP 異常 (HTTP {code})",
            )
            return PrinterTelemetry(
                state=PrinterState.UNKNOWN,
                is_connected=False,
                error_message=f"Bambu Bridge HTTP 錯誤 ({code})",
            )
        except httpx.ConnectError:
            self._record_conn_state(
                "offline:connect",
                log_level=logging.INFO,
                message=f"💤 Bambu Bridge ({self.printer_id}) 無法連線（可能已關機）",
            )
            return PrinterTelemetry(
                state=PrinterState.UNKNOWN,
                is_connected=False,
                error_message="列印機未開機或橋接服務離線",
            )
        except Exception as exc:
            self._record_conn_state(
                f"error:{type(exc).__name__}",
                log_level=logging.WARNING,
                message=f"⚠️ Bambu Bridge ({self.printer_id}) 遙測查詢異常: {exc}",
            )
            return PrinterTelemetry(
                state=PrinterState.UNKNOWN,
                is_connected=False,
                error_message=f"無法連線至 Bambu Bridge: {exc}",
            )

    async def test_connection(self) -> dict[str, Any]:
        t = await self.get_telemetry()
        if t.is_connected:
            ams_note = ""
            if t.ams_trays:
                loaded = [f"{tr['label']}:{tr['material']}" for tr in t.ams_trays if not tr.get("empty")]
                ams_note = f"，AMS 偵測 {len(loaded)}/{len(t.ams_trays)} 槽有線" + (
                    f"（{' / '.join(loaded)}）" if loaded else ""
                )
            return {
                "connected": True,
                "state": t.state.value,
                "nozzle_temp": t.nozzle_temp,
                "bed_temp": t.bed_temp,
                "ams_trays": t.ams_trays,
                "ams_tray_now": t.ams_tray_now,
                "message": f"Bambu Bridge 連線成功（狀態：{t.state.value}，噴嘴 {t.nozzle_temp}°C / 熱床 {t.bed_temp}°C{ams_note}）",
            }
        # 若 /telemetry 顯示 MQTT 尚未連上但 /health 可達，回傳精準診斷訊息
        try:
            client = await self._get_client()
            health_resp = await client.get("/health")
            if health_resp.status_code == 200:
                health_data = health_resp.json() if health_resp.content else {}
                if isinstance(health_data, dict) and not health_data.get("mqtt_connected", False):
                    return {
                        "connected": False,
                        "state": t.state.value,
                        "message": t.error_message
                        or "已連上 Bambu Bridge，但尚未連線至 Bambu 印表機 MQTT（請確認 LAN Only Mode 與存取碼）。",
                    }
        except Exception:
            pass
        return {
            "connected": False,
            "state": t.state.value,
            "message": t.error_message or "無法連線至 Bambu Bridge 主機，請檢查網址與 API Key 設定。",
        }

    async def dispatch_artifact(self, artifact_path: Path, *, order: dict[str, Any]) -> bool:
        if not artifact_path.is_file():
            logger.error(f"❌ Bambu Bridge ({self.printer_id}) 找不到切片檔案: {artifact_path}")
            return False

        opts = self._config.driver_options or {}
        use_ams = _parse_bool_option(opts.get("use_ams"), default=self._config.max_colors > 1)
        ams_slot = _parse_ams_slot(order.get("ams_slot"), default=_parse_ams_slot(opts.get("ams_slot"), default=0))
        bed_leveling = _parse_bool_option(opts.get("bed_leveling"), default=False)
        flow_cali = _parse_bool_option(opts.get("flow_cali"), default=False)
        timelapse = bool(self._config.timelapse_enabled and settings.timelapse_enabled)
        subtask_name = str(order.get("gcode_filename") or artifact_path.name)

        form_data: dict[str, str] = {
            "use_ams": str(use_ams).lower(),
            "bed_leveling": str(bed_leveling).lower(),
            "flow_cali": str(flow_cali).lower(),
            "timelapse": str(timelapse).lower(),
            "subtask_name": subtask_name,
        }
        if use_ams:
            form_data["ams_slot"] = str(ams_slot)
            form_data["ams_mapping"] = json.dumps([ams_slot])

        try:
            content = artifact_path.read_bytes()
            client = await self._get_client()
            resp = await client.post(
                "/print",
                files={"file": (artifact_path.name, content, "application/octet-stream")},
                data=form_data,
                timeout=max(self._timeout, 60.0),
            )
            if resp.status_code != 200:
                logger.error(
                    f"❌ Bambu Bridge ({self.printer_id}) 開印失敗 (HTTP {resp.status_code}): {resp.text[:200]}"
                )
                return False
            ams_desc = f"AMS 槽 {ams_slot + 1}" if use_ams else "外掛料架"
            self._cancelled_by_user = False
            self._saw_failed_after_cancel = False
            logger.info(
                f"🚀 Bambu Bridge ({self.printer_id}) 已上傳並啟動列印 ({ams_desc}): {artifact_path.name}"
            )
            return True
        except Exception as exc:
            logger.error(f"❌ Bambu Bridge ({self.printer_id}) 派工失敗: {exc}")
            return False

    async def delete_remote_artifact(self, filename: str) -> bool:
        safe_name = Path(filename).name
        if not safe_name:
            return False
        encoded = urllib.parse.quote(safe_name, safe="")
        try:
            client = await self._get_client()
            resp = await client.delete(f"/files/{encoded}")
            if resp.status_code == 404:
                return True
            resp.raise_for_status()
            return True
        except Exception as exc:
            logger.warning(f"⚠️ Bambu Bridge ({self.printer_id}) 清理檔案失敗 ({safe_name}): {exc}")
            return False

    async def _post_action(self, endpoint: str, label: str) -> bool:
        try:
            client = await self._get_client()
            resp = await client.post(endpoint)
            resp.raise_for_status()
            logger.info(f"🎛️ Bambu Bridge ({self.printer_id}) {label}指令已發送 ({endpoint})")
            return True
        except Exception as exc:
            logger.error(f"❌ Bambu Bridge ({self.printer_id}) {label}失敗 ({endpoint}): {exc}")
            return False

    async def pause_print(self) -> bool:
        return await self._post_action("/pause", "暫停列印")

    async def resume_print(self) -> bool:
        return await self._post_action("/resume", "繼續列印")

    async def cancel_print(self) -> bool:
        ok = await self._post_action("/cancel", "終止列印")
        if ok:
            self._cancelled_by_user = True
            self._saw_failed_after_cancel = False
        return ok

    async def emergency_stop(self) -> bool:
        ok = await self._post_action("/cancel", "緊急停止（轉為取消列印）")
        if ok:
            self._cancelled_by_user = True
            self._saw_failed_after_cancel = False
        return ok

    async def list_timelapse_files(self) -> list[dict[str, Any]] | None:
        if not self.capabilities.supports_timelapse:
            return None
        try:
            client = await self._get_client()
            resp = await client.get("/timelapses")
            if resp.status_code in (400, 404):
                return None
            resp.raise_for_status()
            payload = resp.json()
            raw_items = payload.get("files", []) if isinstance(payload, dict) else payload
            if not isinstance(raw_items, list):
                return []
            normalized: list[dict[str, Any]] = []
            for item in raw_items:
                if not isinstance(item, dict):
                    continue
                fname = str(item.get("filename") or item.get("path") or "").strip()
                if not fname:
                    continue
                normalized.append(
                    {
                        "path": fname,
                        "filename": fname,
                        "size": int(item.get("size") or 0),
                        "modified": _safe_float(item.get("modified"), 0.0),
                    }
                )
            return normalized
        except Exception as exc:
            logger.warning(f"⚠️ Bambu Bridge ({self.printer_id}) 查詢縮時清單失敗: {exc}")
            return []

    async def download_timelapse(
        self,
        remote_path: str,
        dest_path: Path,
        *,
        max_bytes: int = 100 * 1024 * 1024,
    ) -> bool:
        safe_name = Path((remote_path or "").strip()).name
        if not safe_name or safe_name in (".", ".."):
            return False
        encoded = urllib.parse.quote(safe_name, safe="")
        total = 0
        try:
            client = await self._get_client()
            async with client.stream("GET", f"/timelapses/{encoded}", timeout=120.0) as resp:
                if resp.status_code != 200:
                    logger.warning(
                        f"⚠️ Bambu Bridge ({self.printer_id}) 下載縮時失敗 (HTTP {resp.status_code}): {safe_name}"
                    )
                    return False
                with open(dest_path, "wb") as fp:
                    async for chunk in resp.aiter_bytes(chunk_size=256 * 1024):
                        total += len(chunk)
                        if total > max_bytes:
                            raise ValueError(f"縮時檔案超過下載上限 ({max_bytes // 1024 // 1024} MB)")
                        fp.write(chunk)
            if total <= 0:
                dest_path.unlink(missing_ok=True)
                return False
            logger.info(f"🎬 Bambu Bridge ({self.printer_id}) 已下載縮時影片: {safe_name} ({total / 1024 / 1024:.2f} MB)")
            return True
        except Exception as exc:
            dest_path.unlink(missing_ok=True)
            logger.warning(f"⚠️ Bambu Bridge ({self.printer_id}) 下載縮時失敗 ({safe_name}): {exc}")
            return False

    async def delete_timelapse(self, remote_path: str) -> bool:
        safe_name = Path((remote_path or "").strip()).name
        if not safe_name or safe_name in (".", ".."):
            return False
        encoded = urllib.parse.quote(safe_name, safe="")
        try:
            client = await self._get_client()
            resp = await client.delete(f"/timelapses/{encoded}")
            if resp.status_code == 404:
                return True
            resp.raise_for_status()
            return True
        except Exception as exc:
            logger.warning(f"⚠️ Bambu Bridge ({self.printer_id}) 清理縮時失敗 ({safe_name}): {exc}")
            return False

    def get_camera_stream_config(self) -> tuple[str, dict[str, str]] | None:
        custom_url = (self._config.webcam_stream_url or "").strip()
        if custom_url:
            return custom_url, self.effective_headers
        if not self._base_url:
            return None
        return f"{self._base_url}/camera/stream", self.effective_headers

    async def get_snapshot_bytes(self) -> bytes | None:
        custom_snap = (self._config.webcam_snapshot_url or "").strip()
        snap_url = custom_snap or (f"{self._base_url}/camera/snapshot" if self._base_url else "")
        if not snap_url:
            return None
        try:
            async with httpx.AsyncClient(timeout=10.0, headers=self.effective_headers) as client:
                resp = await client.get(snap_url)
                resp.raise_for_status()
                return resp.content
        except Exception as exc:
            logger.warning(f"⚠️ Bambu Bridge ({self.printer_id}) 快照取得失敗: {exc}")
            return None

    async def close(self) -> None:
        if self._client is not None and not self._client.is_closed:
            await self._client.aclose()
        self._client = None
        self._client_signature = None
