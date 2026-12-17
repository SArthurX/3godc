"""
bambu-bridge — Bambu Lab Implicit FTPS (Port 990) 檔案與縮時傳輸客戶端

技術要點：
1. Bambu 內建 vsftpd 採用 Implicit FTPS（Port 990，TCP 連線建立後立即進行 TLS 握手，
   不經明文 AUTH TLS）。
2. Bambu vsftpd 強制要求資料通道 (PASV data socket) 重用控制通道的 TLS Session，
   否則資料傳輸會遭伺服器重置；因此子類化 `ftplib.FTP_TLS` 覆寫 `connect()` 與 `ntransfercmd()`。
"""

from __future__ import annotations

from datetime import datetime, timezone
import ftplib
import io
import logging
from pathlib import Path
import re
import socket
import ssl
import time
from typing import Any

logger = logging.getLogger("bambu_bridge.ftp")

MAX_TIMELAPSE_BYTES = 100 * 1024 * 1024  # 100MB 上限
_SAFE_FILENAME_RE = re.compile(r"^[a-zA-Z0-9._-]{1,128}$")
_TIMELAPSE_EXTS = (".mp4", ".avi")

# Unix `LIST` 輸出解析（例如 `-rw-r--r-- 1 root root 1234567 Jan 02 15:04 video.mp4`）
_UNIX_LIST_RE = re.compile(
    r"^[d\-lcbps][rwxstST\-]{9}\s+\d+\s+\S+\s+\S+\s+(\d+)\s+"
    r"([A-Z][a-z]{2}\s+\d{1,2}\s+(?:\d{2}:\d{2}|\d{4}))\s+(.+)$"
)


def sanitize_filename(raw: str) -> str:
    """嚴格驗證並清理遠端檔名，杜絕路徑穿越與非法字元。"""
    name = Path((raw or "").strip()).name
    if not name or name in (".", "..") or "/" in name or "\\" in name:
        raise ValueError(f"無效的檔名: {raw!r}")
    if not _SAFE_FILENAME_RE.fullmatch(name):
        raise ValueError(f"檔名包含不允許的字元: {name!r}")
    return name


def _parse_unix_list_time(date_str: str) -> float:
    now = datetime.now(timezone.utc)
    cleaned = " ".join(date_str.split())
    try:
        if ":" in cleaned:
            dt = datetime.strptime(f"{now.year} {cleaned}", "%Y %b %d %H:%M").replace(tzinfo=timezone.utc)
            if dt.timestamp() > now.timestamp() + 86400 * 2:
                dt = dt.replace(year=now.year - 1)
            return dt.timestamp()
        dt = datetime.strptime(cleaned, "%b %d %Y").replace(tzinfo=timezone.utc)
        return dt.timestamp()
    except ValueError:
        return time.time()


def _parse_mlsd_modify(raw: str) -> float:
    cleaned = (raw or "").strip()
    if len(cleaned) >= 14:
        try:
            dt = datetime.strptime(cleaned[:14], "%Y%m%d%H%M%S").replace(tzinfo=timezone.utc)
            return dt.timestamp()
        except ValueError:
            pass
    return time.time()


class ImplicitFTP_TLS(ftplib.FTP_TLS):
    """支援 Port 990 Implicit FTPS 與 TLS Session Reuse 的 FTP_TLS 實作。"""

    def connect(
        self,
        host: str = "",
        port: int = 0,
        timeout: float = -999,
        source_address: tuple[str, int] | None = None,
    ) -> str:
        if host != "":
            self.host = host
        if port > 0:
            self.port = port
        if timeout != -999:
            self.timeout = timeout
        if self.timeout is not None and not self.timeout:
            raise ValueError("Non-blocking socket (timeout=0) is not supported")
        if source_address is not None:
            self.source_address = source_address

        self.sock = socket.create_connection(
            (self.host, self.port),
            self.timeout,
            source_address=self.source_address,
        )
        self.af = self.sock.family
        # Implicit FTPS：在讀取伺服器 220 歡迎訊息之前先完成 TLS 握手
        self.sock = self.context.wrap_socket(self.sock, server_hostname=self.host)
        self.file = self.sock.makefile("r", encoding=self.encoding)
        self.welcome = self.getresp()
        return self.welcome

    def ntransfercmd(self, cmd: str, rest: int | None = None):
        conn, size = ftplib.FTP.ntransfercmd(self, cmd, rest)
        if self._prot_p:
            session = getattr(self.sock, "session", None)
            conn = self.context.wrap_socket(
                conn,
                server_hostname=self.host,
                session=session,
            )
        return conn, size

    def storbinary(self, cmd, fp, blocksize=8192, callback=None, rest=None):
        """
        覆寫 ftplib.FTP.storbinary：跳過資料通道的 `conn.unwrap()`。
        Bambu Lab 內建 vsftpd 不會回覆 TLS close_notify，標準庫呼叫 unwrap()
        會卡住等待直到 socket read timeout，導致 100% 傳完卻回報逾時。
        """
        self.voidcmd("TYPE I")
        with self.transfercmd(cmd, rest) as conn:
            while buf := fp.read(blocksize):
                conn.sendall(buf)
                if callback:
                    callback(buf)
        return self.voidresp()

    def retrbinary(self, cmd, callback, blocksize=8192, rest=None):
        """覆寫 ftplib.FTP.retrbinary：跳過資料通道 `conn.unwrap()` 避免 Bambu vsftpd 逾時。"""
        self.voidcmd("TYPE I")
        with self.transfercmd(cmd, rest) as conn:
            while data := conn.recv(blocksize):
                callback(data)
        return self.voidresp()

    def retrlines(self, cmd, callback=None):
        """覆寫 ftplib.FTP.retrlines（LIST / MLSD）：跳過資料通道 `conn.unwrap()` 避免逾時。"""
        if callback is None:
            callback = ftplib.print_line
        self.sendcmd("TYPE A")
        with self.transfercmd(cmd) as conn, conn.makefile("r", encoding=self.encoding) as fp:
            while True:
                line = fp.readline(self.maxline + 1)
                if len(line) > self.maxline:
                    raise ftplib.Error(f"got more than {self.maxline} bytes")
                if not line:
                    break
                if line[-2:] == ftplib.CRLF:
                    line = line[:-2]
                elif line[-1:] == "\n":
                    line = line[:-1]
                callback(line)
        return self.voidresp()


class BambuFTPClient:
    """Bambu Lab SD 卡 FTPS 操作封裝（所有方法皆為同步，由 FastAPI 透過 asyncio.to_thread 呼叫）。"""

    def __init__(
        self,
        *,
        host: str,
        access_code: str,
        port: int = 990,
        timeout: float = 30.0,
    ) -> None:
        self._host = host.strip()
        self._access_code = access_code.strip()
        self._port = int(port)
        self._timeout = float(timeout)

    def _open_connection(self) -> ImplicitFTP_TLS:
        if not self._host or not self._access_code:
            raise RuntimeError("Bambu FTPS 尚未設定 BAMBU_IP 或 BAMBU_ACCESS_CODE")
        ssl_ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ssl_ctx.check_hostname = False
        ssl_ctx.verify_mode = ssl.CERT_NONE
        # 鎖定最高 TLS 1.2，避免 OpenSSL 3 + TLS 1.3 與 vsftpd 的 TLS session reuse 衝突
        if hasattr(ssl, "TLSVersion"):
            ssl_ctx.maximum_version = ssl.TLSVersion.TLSv1_2

        ftp = ImplicitFTP_TLS(context=ssl_ctx)
        ftp.connect(host=self._host, port=self._port, timeout=self._timeout)
        ftp.login(user="bblp", passwd=self._access_code)
        ftp.prot_p()
        ftp.set_pasv(True)
        return ftp

    def upload_file(self, remote_name: str, data: bytes | Path) -> str:
        """將 `.gcode.3mf` 上傳至 Bambu SD 卡根目錄 `/`（支援 bytes 或磁碟 Path 串流上傳）。"""
        safe_name = sanitize_filename(remote_name)
        ftp = self._open_connection()
        try:
            if isinstance(data, Path):
                size_bytes = data.stat().st_size
                with data.open("rb") as fp:
                    ftp.storbinary(f"STOR /{safe_name}", fp, blocksize=64 * 1024)
            else:
                size_bytes = len(data)
                bio = io.BytesIO(data)
                ftp.storbinary(f"STOR /{safe_name}", bio, blocksize=64 * 1024)
            logger.info("FTPS 上傳成功: /%s (%d bytes)", safe_name, size_bytes)
            return safe_name
        finally:
            try:
                ftp.quit()
            except Exception:
                ftp.close()

    def delete_file(self, remote_name: str) -> bool:
        """刪除 SD 卡根目錄指定檔案（若檔案不存在視為已清理回傳 True）。"""
        safe_name = sanitize_filename(remote_name)
        ftp = self._open_connection()
        try:
            try:
                ftp.delete(f"/{safe_name}")
                logger.info("FTPS 已刪除檔案: /%s", safe_name)
            except ftplib.error_perm as exc:
                if str(exc).startswith("550"):
                    return True
                raise
            return True
        finally:
            try:
                ftp.quit()
            except Exception:
                ftp.close()

    def list_timelapses(self) -> list[dict[str, Any]]:
        """列出 SD 卡 `/timelapse` 目錄下的 `.mp4` / `.avi` 縮時影片清單。"""
        ftp = self._open_connection()
        items: list[dict[str, Any]] = []
        try:
            try:
                ftp.cwd("/timelapse")
            except ftplib.error_perm:
                return []

            # 優先嘗試 MLSD，若不支援則退回標準 LIST
            used_mlsd = False
            try:
                for name, facts in ftp.mlsd():
                    clean_name = Path(name).name
                    if not clean_name.lower().endswith(_TIMELAPSE_EXTS):
                        continue
                    size = int(facts.get("size") or 0)
                    modified = _parse_mlsd_modify(str(facts.get("modify") or ""))
                    items.append(
                        {
                            "filename": clean_name,
                            "path": clean_name,
                            "size": size,
                            "modified": modified,
                        }
                    )
                used_mlsd = True
            except Exception:
                used_mlsd = False

            if not used_mlsd:
                lines: list[str] = []
                ftp.retrlines("LIST", lines.append)
                for line in lines:
                    m = _UNIX_LIST_RE.match(line.strip())
                    if not m:
                        continue
                    size = int(m.group(1))
                    date_str = m.group(2)
                    raw_name = m.group(3).strip()
                    clean_name = Path(raw_name).name
                    if not clean_name.lower().endswith(_TIMELAPSE_EXTS):
                        continue
                    items.append(
                        {
                            "filename": clean_name,
                            "path": clean_name,
                            "size": size,
                            "modified": _parse_unix_list_time(date_str),
                        }
                    )

            items.sort(key=lambda x: x["modified"], reverse=True)
            return items
        finally:
            try:
                ftp.quit()
            except Exception:
                ftp.close()

    def download_timelapse(self, filename: str, *, max_bytes: int = MAX_TIMELAPSE_BYTES) -> bytes:
        """從 `/timelapse/{safe_name}` 下載縮時影片（強制大小上限防 OOM）。"""
        safe_name = sanitize_filename(filename)
        if not safe_name.lower().endswith(_TIMELAPSE_EXTS):
            raise ValueError(f"僅允許下載縮時影片檔 (.mp4/.avi): {safe_name}")

        ftp = self._open_connection()
        buf = bytearray()
        try:
            def _write_chunk(chunk: bytes) -> None:
                if len(buf) + len(chunk) > max_bytes:
                    raise ValueError(f"縮時影片超過上限 {max_bytes // (1024 * 1024)} MB")
                buf.extend(chunk)

            ftp.retrbinary(f"RETR /timelapse/{safe_name}", _write_chunk, blocksize=64 * 1024)
            return bytes(buf)
        finally:
            try:
                ftp.quit()
            except Exception:
                ftp.close()

    def delete_timelapse(self, filename: str) -> bool:
        """刪除 `/timelapse/{safe_name}` 縮時影片。"""
        safe_name = sanitize_filename(filename)
        if not safe_name.lower().endswith(_TIMELAPSE_EXTS):
            raise ValueError(f"僅允許刪除縮時影片檔 (.mp4/.avi): {safe_name}")

        ftp = self._open_connection()
        try:
            try:
                ftp.delete(f"/timelapse/{safe_name}")
                logger.info("FTPS 已刪除縮時影片: /timelapse/%s", safe_name)
            except ftplib.error_perm as exc:
                if str(exc).startswith("550"):
                    return True
                raise
            return True
        finally:
            try:
                ftp.quit()
            except Exception:
                ftp.close()
