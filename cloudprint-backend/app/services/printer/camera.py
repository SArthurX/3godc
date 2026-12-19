"""
CloudPrint Backend — 輕量 WebSocket 攝影機中繼廣播服務 (Camera Stream Broadcaster)

架構特色：
1. 【二進位標記掃描】：直接在位元組緩衝區尋找 JPEG SOI (0xFF 0xD8) 與 EOI (0xFF 0xD9)，
   完全不依賴非標準的 HTTP multipart boundary 或 Content-Length 文字標頭，相容各種嵌入式鏡頭。
2. 【連貫平滑串流 (Smooth FIFO Queue)】：
   為每位觀眾配置帶有安全上限的定長佇列 (預設 30 幀，約 1~2 秒平滑緩衝)。
   確保每一影格皆能連貫播放，維持視覺的絲滑流暢度，避免生硬跳幀。
3. 【滑動溢出保護 (Sliding Window Drop)】：
   若觀眾端嚴重斷網導致佇列積滿 30 幀，自動滑動擠掉最舊的 1 幀騰出空間，
   單一客戶端記憶體佔用嚴格鎖定在 ~1.5MB 上限，徹底杜絕 512MB RAM 溢出 (OOM)。
4. 【按需啟動 (On-Demand)】：
   有觀眾連入時才與印表機 ustreamer 建立連線；無人觀看時自動斷開休眠，節省頻寬與樹莓派 CPU。
"""

import asyncio
import json
import logging
from typing import Callable, Dict, Optional

import httpx
from fastapi import WebSocket, WebSocketDisconnect

logger = logging.getLogger(__name__)

# JPEG 二進位關鍵標記
JPEG_SOI = b"\xff\xd8"  # Start of Image
JPEG_EOI = b"\xff\xd9"  # End of Image

# 每個觀眾的流暢平滑緩衝區容量（影格數，約 1~2 秒）
MAX_QUEUE_FRAMES = 30
# 全系統同時觀看人數上限（防止 512MB RAM 溢出）
MAX_TOTAL_SUBSCRIBERS = 10


class CameraBroadcaster:
    """兼顧影像流暢度與記憶體安全上限的 WebSocket 攝影機廣播器。"""

    def __init__(
        self,
        *,
        stream_url_getter: Optional[Callable[[], str]] = None,
        headers_getter: Optional[Callable[[], dict[str, str]]] = None,
        label: str = "default",
    ):
        # 每位觀眾的專屬有界佇列：WebSocket -> asyncio.Queue
        self.subscribers: Dict[WebSocket, asyncio.Queue] = {}
        # 顧客連線所綁定的 order_id（管理員為 None，不會被自動踢斷）
        self.subscriber_orders: Dict[WebSocket, Optional[str]] = {}
        self.latest_frame: Optional[bytes] = None
        self.is_camera_online: bool = False
        self.status_message: str = "攝影機未連線"
        self.customer_stream_paused: bool = False
        self._label = label
        self._stream_url_getter = stream_url_getter or (lambda: "")
        self._headers_getter = headers_getter or (lambda: {})

        self._reader_task: Optional[asyncio.Task] = None
        self._lock = asyncio.Lock()

    def reconfigure_source(
        self,
        stream_url_getter: Callable[[], str],
        headers_getter: Callable[[], dict[str, str]],
    ) -> None:
        """熱重載攝影機來源網址與標頭（管理員更新機台設定時呼叫）。"""
        self._stream_url_getter = stream_url_getter
        self._headers_getter = headers_getter
        if self._reader_task and not self._reader_task.done():
            self._reader_task.cancel()
            self._reader_task = None
            self.latest_frame = None
            if len(self.subscribers) > 0:
                try:
                    loop = asyncio.get_running_loop()
                    self._reader_task = loop.create_task(self._upstream_reader_loop())
                except RuntimeError:
                    pass

    async def disconnect_other_orders(self, active_order_id: str) -> int:
        """當同台機台開印新訂單時，立即切斷其他顧客尚未關閉的舊攝影機連線（不影響管理員）。"""
        stale: list[WebSocket] = []
        async with self._lock:
            for ws, bound_oid in list(self.subscriber_orders.items()):
                if bound_oid and bound_oid != active_order_id:
                    stale.append(ws)
        closed = 0
        for ws in stale:
            try:
                await ws.send_text(
                    json.dumps(
                        {
                            "type": "status",
                            "connected": False,
                            "ended": True,
                            "message": "機台已開始下一筆製作，本訂單即時監控已自動關閉",
                        }
                    )
                )
            except Exception:
                pass
            try:
                await ws.close(code=1000, reason="Next order started")
                closed += 1
            except Exception:
                pass
            async with self._lock:
                q = self.subscribers.get(ws)
                if q is not None:
                    if q.full():
                        try:
                            q.get_nowait()
                        except asyncio.QueueEmpty:
                            pass
                    try:
                        q.put_nowait(None)
                    except asyncio.QueueFull:
                        pass
        if closed:
            logger.info(f"🔒 [{self._label}] 已主動切斷 {closed} 條舊訂單攝影機連線（新訂單: {active_order_id}）")
        return closed

    async def set_customer_stream_paused(self, paused: bool) -> bool:
        """暫停或恢復對顧客端的即時影像推送（管理員端不受影響，仍可持續監看）。"""
        next_paused = bool(paused)
        self.customer_stream_paused = next_paused
        targets: list[tuple[WebSocket, asyncio.Queue]] = []
        async with self._lock:
            for ws, q in list(self.subscribers.items()):
                if not self.subscriber_orders.get(ws):
                    continue  # 管理員連線不受影響
                if next_paused:
                    while not q.empty():
                        try:
                            q.get_nowait()
                        except asyncio.QueueEmpty:
                            break
                elif self.latest_frame:
                    if q.full():
                        try:
                            q.get_nowait()
                        except asyncio.QueueEmpty:
                            pass
                    try:
                        q.put_nowait(self.latest_frame)
                    except asyncio.QueueFull:
                        pass
                targets.append((ws, q))

        payload = json.dumps(
            {
                "type": "status",
                "connected": False if next_paused else self.is_camera_online,
                "paused": next_paused,
                "message": (
                    "工坊巡檢與機台微調中，即時影像暫時關閉"
                    if next_paused
                    else self.status_message
                ),
            }
        )
        for ws, _ in targets:
            try:
                await ws.send_text(payload)
            except Exception:
                pass
        return next_paused

    async def handle_client(self, websocket: WebSocket, *, order_id: Optional[str] = None):
        """處理單一客戶端的 WebSocket 生命週期與流暢發送迴圈。"""
        if len(self.subscribers) >= MAX_TOTAL_SUBSCRIBERS:
            await websocket.close(code=1008, reason="超過攝影機最大觀看人數上限 (10 人)")
            return

        await websocket.accept()

        # 為該觀眾建立平滑有界佇列
        client_queue: asyncio.Queue = asyncio.Queue(maxsize=MAX_QUEUE_FRAMES)

        async with self._lock:
            self.subscribers[websocket] = client_queue
            self.subscriber_orders[websocket] = order_id
            active_count = len(self.subscribers)
            logger.info(f"📹 攝影機觀看者連入 (當前線上: {active_count})")

            # 顧客連線若處於工坊暫停對外串流狀態，不推送影格並回報中性巡檢提示
            is_paused_customer = bool(order_id and self.customer_stream_paused)
            if self.latest_frame and not is_paused_customer:
                await client_queue.put(self.latest_frame)

            # 推送目前連線狀態
            try:
                await websocket.send_text(
                    json.dumps({
                        "type": "status",
                        "connected": False if is_paused_customer else self.is_camera_online,
                        "paused": is_paused_customer,
                        "message": (
                            "工坊巡檢與機台微調中，即時影像暫時關閉"
                            if is_paused_customer
                            else self.status_message
                        ),
                    })
                )
            except Exception:
                pass

            # 若尚未啟動背景拉流任務，立即按需啟動
            if self._reader_task is None or self._reader_task.done():
                self._reader_task = asyncio.create_task(self._upstream_reader_loop())

        # 建立客戶端心跳維持子任務，以及顧客連線的完工 1 分鐘自動斷線監控
        keepalive_task = asyncio.create_task(self._client_keepalive(websocket))
        guard_task = (
            asyncio.create_task(self._order_access_guard(websocket, order_id))
            if order_id
            else None
        )

        try:
            # 流暢連續發送迴圈：幀幀平滑播放
            while True:
                frame_data = await client_queue.get()
                if frame_data is None:
                    break
                await websocket.send_bytes(frame_data)
                client_queue.task_done()

        except (WebSocketDisconnect, ConnectionResetError):
            pass
        except Exception as e:
            logger.debug(f"觀看者連線中斷: {e}")
        finally:
            keepalive_task.cancel()
            if guard_task:
                guard_task.cancel()
            async with self._lock:
                self.subscribers.pop(websocket, None)
                self.subscriber_orders.pop(websocket, None)
                remaining = len(self.subscribers)
                logger.info(f"📹 攝影機觀看者離開 (剩餘線上: {remaining})")

                # 若所有觀眾皆已離開，休眠上游拉流以節省系統資源
                if remaining == 0 and self._reader_task and not self._reader_task.done():
                    self._reader_task.cancel()
                    self._reader_task = None
                    self.latest_frame = None
                    logger.info("💤 所有觀眾離線，攝影機拉流服務休眠")

    async def _order_access_guard(self, websocket: WebSocket, order_id: str):
        """定期檢查顧客訂單觀看窗口：完工超過 1 分鐘或非觀看狀態時主動推送通知並關閉連線。"""
        from app.services.orders.store import order_store
        from app.services.printer.camera_auth import is_order_camera_window_open

        try:
            while True:
                await asyncio.sleep(5)
                order = order_store.get(order_id)
                if not is_order_camera_window_open(order, printer_id=self._label):
                    logger.info(f"⏱️ 訂單 {order_id} 攝影機觀看期限已結束，主動關閉即時串流")
                    try:
                        await websocket.send_text(
                            json.dumps(
                                {
                                    "type": "status",
                                    "connected": False,
                                    "ended": True,
                                    "message": "列印已完工，即時監控畫面關閉",
                                }
                            )
                        )
                    except Exception:
                        pass
                    try:
                        await websocket.close(code=1000, reason="Camera viewing window ended")
                    except Exception:
                        pass
                    async with self._lock:
                        q = self.subscribers.get(websocket)
                        if q is not None:
                            if q.full():
                                try:
                                    q.get_nowait()
                                except asyncio.QueueEmpty:
                                    pass
                            try:
                                q.put_nowait(None)
                            except asyncio.QueueFull:
                                pass
                    return
        except asyncio.CancelledError:
            pass

    async def _client_keepalive(self, websocket: WebSocket):
        """維持與客戶端的心跳避免中間代理斷線。"""
        try:
            while True:
                msg = await websocket.receive_text()
                if msg == "ping":
                    await websocket.send_text("pong")
        except Exception:
            pass

    async def _broadcast_status(self, connected: bool, message: str):
        """狀態變更時通知所有線上觀眾。"""
        self.is_camera_online = connected
        self.status_message = message
        payload = json.dumps({"type": "status", "connected": connected, "message": message})

        async with self._lock:
            for ws in list(self.subscribers.keys()):
                if self.customer_stream_paused and self.subscriber_orders.get(ws):
                    continue
                try:
                    await ws.send_text(payload)
                except Exception:
                    pass

    async def _dispatch_frame(self, frame: bytes):
        """將新切出的 JPEG 影格推入每位觀眾的佇列（滑動溢出保護）。"""
        self.latest_frame = frame

        async with self._lock:
            for ws, q in list(self.subscribers.items()):
                if self.customer_stream_paused and self.subscriber_orders.get(ws):
                    continue
                # 若佇列已滿（觀眾網路嚴重卡頓），滑動擠掉最舊的一張，騰出空間給新圖
                if q.full():
                    try:
                        q.get_nowait()
                    except asyncio.QueueEmpty:
                        pass
                try:
                    q.put_nowait(frame)
                except asyncio.QueueFull:
                    pass

    async def _upstream_reader_loop(self):
        """背景持續從上游拉取串流，採用二進位 SOI/EOI 標記掃描。"""
        retry_delay = 3
        while len(self.subscribers) > 0:
            stream_url = (self._stream_url_getter() or "").strip()
            if not stream_url:
                await self._broadcast_status(False, "此機台尚未設定攝影機串流網址")
                try:
                    await asyncio.sleep(5)
                except asyncio.CancelledError:
                    break
                continue

            logger.info(f"🚀 啟動攝影機上游抓流任務 [{self._label}]: {stream_url}")
            try:
                # 建立無讀取逾時的 HTTP 串流客戶端（自動附帶該機台認證標頭）
                timeout_cfg = httpx.Timeout(connect=5.0, read=None, write=5.0, pool=None)
                headers = self._headers_getter() or {}
                async with httpx.AsyncClient(timeout=timeout_cfg, headers=headers) as client:
                    async with client.stream("GET", stream_url) as response:
                        if response.status_code != 200:
                            raise ConnectionError(f"攝影機回傳 HTTP {response.status_code}")

                        retry_delay = 3
                        await self._broadcast_status(True, "攝影機已連線")
                        logger.info("🟢 攝影機訊號源已連線並開始推流")

                        buffer = bytearray()
                        # 以 8KB-16KB 為單位持續消化串流
                        async for chunk in response.aiter_bytes():
                            if len(self.subscribers) == 0:
                                break

                            buffer.extend(chunk)

                            # ── 二進位標記掃描 (SOI: 0xFF 0xD8 / EOI: 0xFF 0xD9) ──
                            while True:
                                soi = buffer.find(JPEG_SOI)
                                if soi == -1:
                                    # 找不到檔頭，丟棄無效資料避免記憶體膨脹
                                    if len(buffer) > 256 * 1024:
                                        buffer.clear()
                                    break

                                eoi = buffer.find(JPEG_EOI, soi)
                                if eoi == -1:
                                    # 檔尾尚未接收完整，等待後續 chunk
                                    break

                                # 提取純淨完整的單張 JPEG 圖檔
                                frame = bytes(buffer[soi : eoi + 2])
                                del buffer[: eoi + 2]

                                # ── 分發影格至每位觀眾的流暢平滑佇列 ──
                                await self._dispatch_frame(frame)

            except asyncio.CancelledError:
                logger.info("🛑 攝影機串流任務取消")
                break
            except Exception as e:
                logger.warning(f"⚠️ 攝影機連線異常: {e}，{retry_delay} 秒後自動重試...")
                self.latest_frame = None
                await self._broadcast_status(False, "攝影機未連線或關閉中")

                try:
                    await asyncio.sleep(retry_delay)
                except asyncio.CancelledError:
                    break
                retry_delay = min(30, retry_delay * 2)

        self.latest_frame = None
        self.is_camera_online = False
        self.status_message = "攝影機未連線"
