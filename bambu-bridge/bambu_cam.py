"""
bambu-bridge — Bambu Lab A1 / A1 Mini / P1 Port 6000 TLS 原生 JPEG 攝影機串流客戶端

連線協議：
1. TLS 連線至 (BAMBU_IP, 6000)（自簽憑證 ssl.CERT_NONE）
2. 傳送 80-byte 認證封包：
   - struct.pack("<IIII", 0x40, 0x3000, 0, 0)
   - b"bblp" 零補齊至 32 bytes
   - access_code (ASCII) 零補齊至 32 bytes
3. 迴圈讀取 16-byte 影格標頭 `<IIII`（欄位 0 為 payload_size，上限 5MB）
   接著讀取 payload_size 位元組 JPEG 影格（驗證 0xFFD8 ... 0xFFD9）。
4. 採按需連線（On-Demand）：有觀看者或請求快照時才連線，觀看者離線即刻關閉連線節省頻寬與記憶體。
"""

from __future__ import annotations

import asyncio
import logging
import ssl
import struct
from typing import AsyncIterator

logger = logging.getLogger("bambu_bridge.cam")

MAX_FRAME_BYTES = 5 * 1024 * 1024  # 5MB 單幀上限
JPEG_SOI = b"\xff\xd8"
JPEG_EOI = b"\xff\xd9"


def build_auth_packet(access_code: str, username: str = "bblp") -> bytes:
    """組裝 Bambu Port 6000 攝影機 80-byte 認證封包。"""
    header = struct.pack("<IIII", 0x40, 0x3000, 0, 0)
    user_field = username.encode("ascii")[:32].ljust(32, b"\x00")
    code_field = access_code.encode("ascii")[:32].ljust(32, b"\x00")
    return header + user_field + code_field


class BambuCameraClient:
    """非同步按需連線之 Bambu A1/P1 Port 6000 攝影機客戶端。"""

    def __init__(
        self,
        *,
        host: str,
        access_code: str,
        port: int = 6000,
        connect_timeout: float = 10.0,
        frame_timeout: float = 15.0,
    ) -> None:
        self._host = host.strip()
        self._access_code = access_code.strip()
        self._port = int(port)
        self._connect_timeout = float(connect_timeout)
        self._frame_timeout = float(frame_timeout)

    def _build_ssl_context(self) -> ssl.SSLContext:
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        return ctx

    async def _open_stream(self) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
        if not self._host or not self._access_code:
            raise RuntimeError("Bambu Camera 尚未設定 BAMBU_IP 或 BAMBU_ACCESS_CODE")
        ssl_ctx = self._build_ssl_context()
        reader, writer = await asyncio.wait_for(
            asyncio.open_connection(self._host, self._port, ssl=ssl_ctx),
            timeout=self._connect_timeout,
        )
        writer.write(build_auth_packet(self._access_code))
        await asyncio.wait_for(writer.drain(), timeout=self._connect_timeout)
        return reader, writer

    async def _read_next_jpeg(self, reader: asyncio.StreamReader) -> bytes | None:
        header = await asyncio.wait_for(reader.readexactly(16), timeout=self._frame_timeout)
        payload_size, _flags, _f2, _f3 = struct.unpack("<IIII", header)
        if payload_size <= 0 or payload_size > MAX_FRAME_BYTES:
            raise ValueError(f"無效的攝影機影格大小: {payload_size}")
        jpeg = await asyncio.wait_for(reader.readexactly(payload_size), timeout=self._frame_timeout)
        if not (jpeg.startswith(JPEG_SOI) and jpeg.endswith(JPEG_EOI)):
            return None
        return jpeg

    @staticmethod
    async def _close_writer(writer: asyncio.StreamWriter | None) -> None:
        if writer is None:
            return
        try:
            writer.close()
            await asyncio.wait_for(writer.wait_closed(), timeout=2.0)
        except Exception:
            pass

    async def get_snapshot(self) -> bytes | None:
        """按需連線擷取單張 JPEG 快照後立即釋放連線。"""
        writer: asyncio.StreamWriter | None = None
        try:
            reader, writer = await self._open_stream()
            for _ in range(5):
                frame = await self._read_next_jpeg(reader)
                if frame:
                    return frame
            return None
        except Exception as exc:
            logger.warning("擷取 Bambu 攝影機快照失敗: %s", exc)
            return None
        finally:
            await self._close_writer(writer)

    async def mjpeg_generator(self) -> AsyncIterator[bytes]:
        """按需開啟 Port 6000 TLS 串流並輸出 multipart MJPEG；觀看者中斷時自動關閉連線。"""
        writer: asyncio.StreamWriter | None = None
        try:
            reader, writer = await self._open_stream()
            logger.info("Bambu Camera MJPEG 串流已連線 (%s:%d)", self._host, self._port)
            while True:
                frame = await self._read_next_jpeg(reader)
                if not frame:
                    continue
                yield (
                    b"--frame\r\n"
                    b"Content-Type: image/jpeg\r\n"
                    + f"Content-Length: {len(frame)}\r\n\r\n".encode("ascii")
                    + frame
                    + b"\r\n"
                )
        except asyncio.CancelledError:
            raise
        except (asyncio.IncompleteReadError, asyncio.TimeoutError, ConnectionError, OSError, ValueError) as exc:
            logger.info("Bambu Camera MJPEG 串流結束: %s", exc)
        finally:
            await self._close_writer(writer)
            logger.info("Bambu Camera 連線已釋放")
