"""
CloudPrint Backend — Moonraker API 硬體控制服務

負責與 Klipper/Moonraker 通訊：
- 查詢列印機狀態（溫度、列印進度、狀態機）
- 上傳 gcode 檔案
- 啟動列印
- 拍攝快照

Moonraker API 文件：https://moonraker.readthedocs.io/en/latest/web_api/
"""

import asyncio
import logging
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Optional
import urllib.parse

import httpx

from app.config import settings

logger = logging.getLogger(__name__)


# ── 列印機狀態定義 ───────────────────────────────────


class PrinterState(str, Enum):
    """Klipper 列印機狀態機（對應 print_stats.state）"""
    STANDBY = "standby"       # 待機
    PRINTING = "printing"     # 列印中
    PAUSED = "paused"         # 暫停
    COMPLETE = "complete"     # 完成
    CANCELLED = "cancelled"   # 已取消
    ERROR = "error"           # 錯誤
    UNKNOWN = "unknown"       # 未知


@dataclass
class PrinterTelemetry:
    """列印機即時遙測數據。"""
    # 溫度
    nozzle_temp: float = 0.0          # 噴嘴當前溫度（°C）
    nozzle_target: float = 0.0        # 噴嘴目標溫度（°C）
    bed_temp: float = 0.0             # 熱床當前溫度（°C）
    bed_target: float = 0.0          # 熱床目標溫度（°C）

    # 列印進度
    state: PrinterState = PrinterState.UNKNOWN
    filename: str = ""                # 正在列印的檔名
    progress: float = 0.0            # 列印進度 0.0 ~ 1.0
    print_duration: float = 0.0      # 已列印秒數
    filament_used: float = 0.0       # 已使用線材（mm）

    # 連線狀態
    is_connected: bool = False
    error_message: str = ""

    # 選填：AMS / AMS Lite 槽位即時耗材狀態（Bambu Bridge 回報）
    ams_trays: list[dict[str, Any]] = field(default_factory=list)
    ams_tray_now: int | None = None

    # 選填：開印前預熱／歸位／調平階段狀態（供 timeline_status 區分「機台加熱」與「正在列印」）
    is_preparing: bool = False
    stage_code: int | None = None
    layer_num: int = 0
    total_layer_num: int = 0


# ── Moonraker 客戶端 ─────────────────────────────────


class MoonrakerClient:
    """
    Moonraker REST API 非同步客戶端。

    使用方式：
        client = MoonrakerClient()
        telemetry = await client.get_telemetry()
    """

    def __init__(
        self,
        *,
        base_url: str,
        timeout_sec: float = 10.0,
        webcam_stream_url: str = "",
        webcam_snapshot_url: str = "",
        headers_override: Optional[dict[str, str]] = None,
    ):
        self._base_url = (base_url or "").strip().rstrip("/")
        self._timeout = float(timeout_sec)
        self._webcam_stream_url: str = (webcam_stream_url or "").strip()
        self._webcam_snapshot_url: str = (webcam_snapshot_url or "").strip()
        self._headers_override: Optional[dict[str, str]] = (
            dict(headers_override) if headers_override is not None else None
        )
        # 共享 httpx 非同步客戶端（connection pooling）
        self._client: Optional[httpx.AsyncClient] = None
        self._client_signature: Optional[tuple] = None
        # 記錄最近一次連線狀態鍵（online / offline:<reason>），避免關機時每 5 秒重覆洗版日誌
        self._conn_log_state: Optional[str] = None

    @property
    def base_url(self) -> str:
        return self._base_url

    @property
    def effective_headers(self) -> dict[str, str]:
        if self._headers_override is not None:
            return dict(self._headers_override)
        return settings.cf_access_headers

    @property
    def webcam_stream_url(self) -> str:
        """MJPEG 串流 URL"""
        return self._webcam_stream_url

    @property
    def webcam_snapshot_url(self) -> str:
        """單張快照 URL"""
        return self._webcam_snapshot_url

    async def _get_client(self) -> httpx.AsyncClient:
        if not self._base_url:
            raise httpx.ConnectError("尚未設定 Moonraker 主機網址")
        headers = self.effective_headers
        sig = (self._base_url, self._timeout, tuple(sorted(headers.items())))
        if self._client is None or self._client.is_closed or self._client_signature != sig:
            if self._client is not None and not self._client.is_closed:
                try:
                    await self._client.aclose()
                except Exception:
                    pass
            self._client = httpx.AsyncClient(
                base_url=self._base_url,
                timeout=self._timeout,
                headers=headers,
            )
            self._client_signature = sig
        return self._client

    async def close(self):
        """關閉 HTTP 連線池。"""
        if self._client and not self._client.is_closed:
            await self._client.aclose()
        self._client = None
        self._client_signature = None

    # ── 遙測查詢 ──────────────────────────────────────

    async def get_telemetry(self) -> PrinterTelemetry:
        """
        查詢列印機當前完整遙測狀態。

        呼叫 Moonraker:
            GET /printer/objects/query?print_stats&extruder&heater_bed
        """
        telemetry = PrinterTelemetry()

        try:
            client = await self._get_client()
            resp = await client.get(
                "/printer/objects/query",
                params={
                    "print_stats": None,
                    "extruder": None,
                    "heater_bed": None,
                    "display_status": None,
                },
            )
            resp.raise_for_status()
            data = resp.json().get("result", {}).get("status", {})

            # 解析溫度
            extruder = data.get("extruder", {})
            heater_bed = data.get("heater_bed", {})
            telemetry.nozzle_temp = round(extruder.get("temperature", 0.0), 1)
            telemetry.nozzle_target = round(extruder.get("target", 0.0), 1)
            telemetry.bed_temp = round(heater_bed.get("temperature", 0.0), 1)
            telemetry.bed_target = round(heater_bed.get("target", 0.0), 1)

            # 解析列印狀態
            print_stats = data.get("print_stats", {})
            state_str = print_stats.get("state", "unknown")
            try:
                telemetry.state = PrinterState(state_str)
            except ValueError:
                telemetry.state = PrinterState.UNKNOWN

            telemetry.filename = print_stats.get("filename", "")
            telemetry.print_duration = print_stats.get("print_duration", 0.0)
            telemetry.filament_used = print_stats.get("filament_used", 0.0)

            # 列印進度（display_status.progress 更準確）
            display_status = data.get("display_status", {})
            telemetry.progress = round(display_status.get("progress", 0.0), 4)

            telemetry.is_connected = True
            if self._conn_log_state is not None and self._conn_log_state != "online":
                logger.info(f"🟢 Moonraker 機台已恢復連線 ({self._base_url}, 狀態={telemetry.state.value})")
            self._conn_log_state = "online"
            logger.debug(
                f"🌡️  遙測: 噴嘴={telemetry.nozzle_temp}°C, "
                f"熱床={telemetry.bed_temp}°C, "
                f"狀態={telemetry.state.value}, "
                f"進度={telemetry.progress:.1%}"
            )

        except httpx.HTTPStatusError as e:
            code = e.response.status_code if e.response is not None else 0
            if code in (502, 503, 504):
                telemetry.error_message = "列印機未開機或離線中。"
                state_key = f"offline:http_{code}"
                if self._conn_log_state != state_key:
                    logger.info(f"💤 Moonraker 機台離線或已關機 (HTTP {code}): {self._base_url}")
                    self._conn_log_state = state_key
                else:
                    logger.debug(f"Moonraker 機台持續離線 (HTTP {code}): {self._base_url}")
            else:
                telemetry.error_message = f"列印機閘道回傳 HTTP {code}。"
                state_key = f"error:http_{code}"
                if self._conn_log_state != state_key:
                    logger.warning(f"⚠️  Moonraker HTTP 異常 (HTTP {code}): {self._base_url}")
                    self._conn_log_state = state_key
                else:
                    logger.debug(f"Moonraker 持續 HTTP 異常 (HTTP {code}): {self._base_url}")
        except httpx.ConnectError:
            telemetry.error_message = "列印機未開機或無法連線。"
            state_key = "offline:connect"
            if self._conn_log_state != state_key:
                logger.info(f"💤 Moonraker 機台離線或無法連線: {self._base_url}")
                self._conn_log_state = state_key
            else:
                logger.debug(f"Moonraker 機台持續無法連線: {self._base_url}")
        except httpx.TimeoutException:
            telemetry.error_message = "列印機回應逾時（可能已關機或休眠）。"
            state_key = "offline:timeout"
            if self._conn_log_state != state_key:
                logger.info(f"💤 Moonraker 機台回應逾時（可能已關機）: {self._base_url}")
                self._conn_log_state = state_key
            else:
                logger.debug(f"Moonraker 機台持續回應逾時: {self._base_url}")
        except Exception as e:
            telemetry.error_message = "查詢列印機狀態時發生內部錯誤。"
            state_key = f"error:{type(e).__name__}"
            if self._conn_log_state != state_key:
                logger.error(f"❌  Moonraker 查詢錯誤: {e}")
                self._conn_log_state = state_key
            else:
                logger.debug(f"Moonraker 持續查詢錯誤: {e}")

        return telemetry

    # ── 檔案上傳 ──────────────────────────────────────

    async def upload_gcode(self, gcode_path_str: str, print_immediately: bool = False) -> bool:
        """
        上傳 gcode 檔案至 Moonraker。

        呼叫 Moonraker:
            POST /server/files/upload

        Args:
            gcode_path_str: 本機 gcode 檔案路徑。
            print_immediately: 若為 True，上傳完成後 Moonraker 自動開始列印。

        Returns:
            True 表示上傳成功。
        """
        from pathlib import Path
        gcode_path = Path(gcode_path_str)

        if not gcode_path.exists():
            logger.error(f"❌  gcode 檔案不存在: {gcode_path}")
            return False

        try:
            client = await self._get_client()
            upload_data = {"root": "gcodes"}
            if print_immediately:
                upload_data["print"] = "true"

            with open(gcode_path, "rb") as f:
                files = {"file": (gcode_path.name, f, "application/octet-stream")}
                resp = await client.post(
                    "/server/files/upload",
                    files=files,
                    data=upload_data,
                    timeout=60.0,
                )
            resp.raise_for_status()
            if print_immediately:
                try:
                    payload = resp.json()
                    res = payload.get("result", payload) if isinstance(payload, dict) else {}
                    if isinstance(res, dict) and res.get("print_started") is False:
                        logger.warning(f"⚠️  Moonraker 已接收檔案但未啟動列印 (print_started=False): {gcode_path.name}")
                        return False
                except Exception:
                    pass
            logger.info(f"✅  gcode 上傳成功: {gcode_path.name} (print_immediately={print_immediately})")
            return True

        except Exception as e:
            logger.error(f"❌  gcode 上傳失敗: {e}")
            return False

    # ── 啟動列印 ──────────────────────────────────────

    async def start_print(self, filename: str) -> bool:
        """
        啟動列印指定 gcode 檔案。

        呼叫 Moonraker:
            POST /printer/print/start?filename={filename}

        Args:
            filename: Moonraker gcodes 目錄中的檔名（不含路徑）。

        Returns:
            True 表示成功觸發列印。
        """
        try:
            client = await self._get_client()
            resp = await client.post(
                "/printer/print/start",
                params={"filename": filename},
            )
            resp.raise_for_status()
            logger.info(f"🖨️  列印已啟動: {filename}")
            return True

        except httpx.HTTPStatusError as e:
            logger.error(f"❌  啟動列印失敗 (HTTP {e.response.status_code}): {e}")
            return False
        except Exception as e:
            logger.error(f"❌  啟動列印失敗: {e}")
            return False

    async def delete_gcode(self, filename: str) -> bool:
        """
        從 Moonraker 刪除已完成或已失敗的 G-code 檔案，釋放機台儲存空間。

        呼叫 Moonraker:
            DELETE /server/files/gcodes/{filename}
        """
        safe_name = Path(filename).name
        if not safe_name:
            return False
        try:
            client = await self._get_client()
            resp = await client.delete(f"/server/files/gcodes/{safe_name}")
            if resp.status_code == 404:
                return True
            resp.raise_for_status()
            logger.info(f"🗑️  已從 Moonraker 清理 G-code: {safe_name}")
            return True
        except Exception as e:
            logger.warning(f"Moonraker G-code 清理失敗 ({safe_name}): {e}")
            return False

    # ── moonraker-timelapse 縮時影片查詢與下載 ────────

    async def list_timelapse_files(self) -> Optional[list[dict[str, Any]]]:
        """
        向 Moonraker 查詢 moonraker-timelapse 產出的縮時檔案清單。

        呼叫 Moonraker:
            GET /server/files/list?root=timelapse

        Returns:
            檔案字典列表；若 Moonraker 回傳 400/404（代表未安裝/未啟用 timelapse root）則回傳 None。
        """
        try:
            client = await self._get_client()
            resp = await client.get("/server/files/list", params={"root": "timelapse"})
            if resp.status_code in (400, 404):
                logger.info(f"ℹ️  Moonraker 未啟用 timelapse 目錄 (HTTP {resp.status_code})")
                return None
            resp.raise_for_status()
            items = resp.json().get("result", [])
            return items if isinstance(items, list) else []
        except Exception as e:
            logger.warning(f"⚠️  查詢 Moonraker 縮時檔案清單失敗: {e}")
            return []

    async def download_timelapse(
        self,
        remote_path: str,
        dest_path: Path,
        *,
        max_bytes: int = 100 * 1024 * 1024,
    ) -> bool:
        """
        串流下載 Moonraker timelapse 檔案至本機暫存路徑（防記憶體溢出與容量上限保護）。

        呼叫 Moonraker:
            GET /server/files/timelapse/{remote_path}
        """
        clean_rel = (remote_path or "").strip().lstrip("/")
        if not clean_rel or ".." in Path(clean_rel).parts:
            logger.warning(f"⚠️  非法的縮時檔案路徑: {remote_path!r}")
            return False

        encoded = urllib.parse.quote(clean_rel, safe="/")
        total = 0
        try:
            client = await self._get_client()
            async with client.stream(
                "GET",
                f"/server/files/timelapse/{encoded}",
                timeout=120.0,
            ) as resp:
                if resp.status_code != 200:
                    logger.warning(f"⚠️  下載 Moonraker 縮時失敗 (HTTP {resp.status_code}): {clean_rel}")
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
            logger.info(f"🎬  已從 Moonraker 下載縮時影片: {clean_rel} ({total / 1024 / 1024:.2f} MB)")
            return True
        except Exception as e:
            dest_path.unlink(missing_ok=True)
            logger.warning(f"⚠️  下載 Moonraker 縮時失敗 ({clean_rel}): {e}")
            return False

    async def delete_timelapse(self, remote_path: str) -> bool:
        """從 Moonraker 刪除已寄出的縮時檔案（僅在啟用 TIMELAPSE_DELETE_AFTER_SEND 時呼叫）。"""
        clean_rel = (remote_path or "").strip().lstrip("/")
        if not clean_rel or ".." in Path(clean_rel).parts:
            return False
        encoded = urllib.parse.quote(clean_rel, safe="/")
        try:
            client = await self._get_client()
            resp = await client.delete(f"/server/files/timelapse/{encoded}")
            if resp.status_code == 404:
                return True
            resp.raise_for_status()
            logger.info(f"🗑️  已清理 Moonraker 縮時影片: {clean_rel}")
            return True
        except Exception as e:
            logger.warning(f"Moonraker 縮時影片清理失敗 ({clean_rel}): {e}")
            return False

    # ── 列印控制與緊急停止 ────────────────────────────

    async def _post_command(
        self, endpoint: str, action_label: str, *, warn: bool = False
    ) -> bool:
        """共用 Moonraker 控制指令 POST 呼叫。"""
        try:
            client = await self._get_client()
            resp = await client.post(endpoint)
            resp.raise_for_status()
            if warn:
                logger.warning(f"🛑  {action_label}已觸發！")
            else:
                logger.info(f"🎛️  {action_label}指令已發送 ({endpoint})")
            return True
        except Exception as e:
            logger.error(f"❌  {action_label}失敗 ({endpoint}): {e}")
            return False

    async def pause_print(self) -> bool:
        """暫停目前列印任務（POST /printer/print/pause），不關閉韌體。"""
        return await self._post_command("/printer/print/pause", "暫停列印")

    async def resume_print(self) -> bool:
        """繼續已暫停的列印任務（POST /printer/print/resume）。"""
        return await self._post_command("/printer/print/resume", "繼續列印")

    async def cancel_print(self) -> bool:
        """溫和終止目前列印任務（POST /printer/print/cancel / CANCEL_PRINT），不重啟韌體。"""
        return await self._post_command("/printer/print/cancel", "終止列印", warn=True)

    async def firmware_restart(self) -> bool:
        """重啟 Klipper 韌體與 MCU 連線（POST /printer/firmware_restart），用於 M112 後復歸。"""
        return await self._post_command("/printer/firmware_restart", "韌體重啟", warn=True)

    async def emergency_stop(self) -> bool:
        """
        緊急停止列印機（M112，會立即關閉 MCU 並需執行 FIRMWARE_RESTART 才能復歸）。

        呼叫 Moonraker:
            POST /printer/emergency_stop
        """
        return await self._post_command("/printer/emergency_stop", "緊急停止", warn=True)

    # ── 快照 ─────────────────────────────────────────

    async def get_snapshot_bytes(self) -> Optional[bytes]:
        """
        從攝影機取得即時快照（JPEG bytes）。

        Returns:
            JPEG 圖片 bytes，失敗時回傳 None。
        """
        snapshot_url = (self.webcam_snapshot_url or "").strip()
        if not snapshot_url:
            return None
        try:
            async with httpx.AsyncClient(timeout=10.0, headers=self.effective_headers) as client:
                resp = await client.get(snapshot_url)
                resp.raise_for_status()
                return resp.content
        except Exception as e:
            logger.error(f"❌  快照取得失敗: {e}")
            return None


class TelemetryBroadcaster:
    """單一遙測廣播器：由後端單一排程抓取機台狀態，統一推播給所有 SSE 訂閱者。"""

    def __init__(self):
        self.subscribers: set[asyncio.Queue] = set()
        self.latest_telemetry: Optional[PrinterTelemetry] = None

    def subscribe(self) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=8)
        self.subscribers.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue) -> None:
        self.subscribers.discard(q)

    def publish(self, telemetry: PrinterTelemetry) -> None:
        self.latest_telemetry = telemetry
        for q in list(self.subscribers):
            try:
                if q.full():
                    q.get_nowait()
                q.put_nowait(telemetry)
            except Exception:
                pass
