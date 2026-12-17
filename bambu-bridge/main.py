"""
bambu-bridge — 輕量級 Bambu Lab 居家區域網閘道服務 (FastAPI)

設計目標：
- 可直接部署於 Raspberry Pi Zero 2 W 或與 CloudPrint 同機之 Docker Compose，搭配 Cloudflare Tunnel 對外安全暴露 HTTP API。
- 支援**無狀態多機台動態目標**：由 CloudPrint 後台 `/admin` 直接填寫每台 Bambu 的區網 IP、Serial 與 8 碼 Access Code，
  透過 HTTPS Header (`X-Bambu-Ip` / `X-Bambu-Serial` / `X-Bambu-Access-Code`) 動態路由，同一支橋接服務可同時代理多台 Bambu 機台。
- 若未帶 Header，亦向下相容讀取 `.env` 中的 `BAMBU_IP` / `BAMBU_SERIAL` / `BAMBU_ACCESS_CODE`。
"""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from dataclasses import dataclass
import ipaddress
import json
import logging
from pathlib import Path
import re
import secrets
import tempfile
import threading
import time
from typing import Any

from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, Response, UploadFile, status
from fastapi.responses import StreamingResponse

from bambu_cam import BambuCameraClient
from bambu_ftp import BambuFTPClient, MAX_TIMELAPSE_BYTES, sanitize_filename
from bambu_mqtt import BambuMQTTClient
from config import settings
from threemf_pack import pack_file_to_bambu_3mf

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("bambu_bridge.main")

MAX_PRINT_UPLOAD_BYTES = 100 * 1024 * 1024  # 100MB 上限
MQTT_POOL_IDLE_TTL_SEC = 600.0  # 10 分鐘無任何請求自動釋放閒置 MQTT 連線
_SAFE_STEM_RE = re.compile(r"[^a-zA-Z0-9._-]+")
_HOST_RE = re.compile(r"^[a-zA-Z0-9.-]{1,128}$")
_SERIAL_RE = re.compile(r"^[a-zA-Z0-9_-]{4,48}$")


@dataclass(frozen=True)
class BambuTarget:
    ip: str
    serial: str
    access_code: str


def _validate_bambu_ip(raw: str) -> str:
    clean = (raw or "").strip()
    if not clean or not _HOST_RE.fullmatch(clean):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="缺少或無效的 Bambu 區網 IP（請於後台機台設定填寫 bambu_ip）",
        )
    try:
        ip_obj = ipaddress.ip_address(clean)
        if ip_obj.is_link_local or ip_obj.is_unspecified or ip_obj.is_multicast:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"不允許的目標 IP 位址: {clean}",
            )
    except ValueError:
        if clean.lower() in ("metadata", "metadata.google.internal", "metadata.goog", "instance-data"):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"不允許的目標主機名稱: {clean}",
            )
    return clean


class BambuMQTTPool:
    """依 (ip, serial, access_code) 動態維護多台 Bambu MQTT 連線池，閒置自動回收。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._clients: dict[BambuTarget, tuple[BambuMQTTClient, float]] = {}

    def get(self, target: BambuTarget) -> BambuMQTTClient:
        now = time.monotonic()
        stale_to_stop: list[BambuMQTTClient] = []
        created: BambuMQTTClient | None = None

        with self._lock:
            for key in list(self._clients.keys()):
                client, last_used = self._clients[key]
                if key != target and (now - last_used) > MQTT_POOL_IDLE_TTL_SEC:
                    stale_to_stop.append(client)
                    self._clients.pop(key, None)

            existing = self._clients.get(target)
            if existing is not None:
                client, _ = existing
                self._clients[target] = (client, now)
                result = client
            else:
                # 若同台序號換了 IP 或 Access Code，先把舊連線停掉
                for key in list(self._clients.keys()):
                    if key.serial == target.serial and key != target:
                        old_client, _ = self._clients.pop(key)
                        stale_to_stop.append(old_client)
                created = BambuMQTTClient(
                    host=target.ip,
                    serial=target.serial,
                    access_code=target.access_code,
                    port=settings.bambu_mqtt_port,
                )
                self._clients[target] = (created, now)
                result = created

        for old in stale_to_stop:
            try:
                old.stop()
            except Exception:
                pass
        if created is not None:
            created.start()
        return result

    def active_count(self) -> int:
        with self._lock:
            return len(self._clients)

    def any_connected(self) -> bool:
        with self._lock:
            return any(c.is_connected for c, _ in self._clients.values())

    def stop_all(self) -> None:
        with self._lock:
            clients = [c for c, _ in self._clients.values()]
            self._clients.clear()
        for c in clients:
            try:
                c.stop()
            except Exception:
                pass


mqtt_pool = BambuMQTTPool()


def require_bridge_auth(
    authorization: str | None = Header(default=None),
    x_api_key: str | None = Header(default=None, alias="X-Api-Key"),
) -> None:
    """若設定 BRIDGE_API_KEY，強制要求 Authorization: Bearer 或 X-Api-Key 驗證。"""
    expected = settings.bridge_api_key
    if not expected:
        return

    candidate = ""
    if x_api_key:
        candidate = x_api_key.strip()
    elif authorization:
        parts = authorization.strip().split(None, 1)
        if len(parts) == 2 and parts[0].lower() == "bearer":
            candidate = parts[1].strip()

    if not candidate or not secrets.compare_digest(candidate.encode("utf-8"), expected.encode("utf-8")):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Unauthorized: invalid or missing bridge API key",
        )


def resolve_bambu_target(
    x_bambu_ip: str | None = Header(default=None, alias="X-Bambu-Ip"),
    x_bambu_serial: str | None = Header(default=None, alias="X-Bambu-Serial"),
    x_bambu_access_code: str | None = Header(default=None, alias="X-Bambu-Access-Code"),
) -> BambuTarget:
    """從請求標頭解析目標 Bambu 機台；未提供時自動回退至 .env 預設值。"""
    ip = _validate_bambu_ip(x_bambu_ip or settings.bambu_ip)
    serial = (x_bambu_serial or settings.bambu_serial or "").strip()
    access_code = (x_bambu_access_code or settings.bambu_access_code or "").strip()
    if serial and not _SERIAL_RE.fullmatch(serial):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="無效的 Bambu 機台序號 (Serial) 格式",
        )
    if not access_code:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="缺少 Bambu 8 碼存取碼 (Access Code)，請於管理後台機台設定填寫。",
        )
    return BambuTarget(ip=ip, serial=serial, access_code=access_code)


def _require_serial(target: BambuTarget) -> None:
    if not target.serial:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="缺少 Bambu 機台序號 (Serial)，請於管理後台機台設定填寫。",
        )


def _build_ftp(target: BambuTarget, *, timeout: float = 30.0) -> BambuFTPClient:
    return BambuFTPClient(
        host=target.ip,
        access_code=target.access_code,
        port=settings.bambu_ftp_port,
        timeout=timeout,
    )


def _build_cam(target: BambuTarget) -> BambuCameraClient:
    return BambuCameraClient(
        host=target.ip,
        access_code=target.access_code,
        port=settings.bambu_cam_port,
    )


def _normalize_remote_3mf_name(original_filename: str) -> str:
    raw = Path((original_filename or "print.gcode").strip()).name
    lower = raw.lower()
    if lower.endswith(".gcode.3mf"):
        stem = raw[: -len(".gcode.3mf")]
    elif lower.endswith(".3mf"):
        stem = raw[: -len(".3mf")]
    elif lower.endswith(".gcode"):
        stem = raw[: -len(".gcode")]
    else:
        stem = Path(raw).stem
    safe_stem = _SAFE_STEM_RE.sub("_", stem).strip("._-")[:80] or "print_job"
    return sanitize_filename(f"{safe_stem}.gcode.3mf")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    # 若 .env 有填寫預設機台則於啟動時預連；否則採完全按需動態連線
    if settings.is_configured:
        mqtt_pool.get(
            BambuTarget(
                ip=settings.bambu_ip,
                serial=settings.bambu_serial,
                access_code=settings.bambu_access_code,
            )
        )
    try:
        yield
    finally:
        mqtt_pool.stop_all()


app = FastAPI(
    title="Bambu Bridge Gateway",
    version="1.1.0",
    lifespan=lifespan,
)


@app.get("/health", summary="健康檢查")
async def health() -> dict[str, Any]:
    return {
        "status": "ok",
        "mode": "dynamic_multi_printer",
        "env_default_configured": settings.is_configured,
        "active_printers": mqtt_pool.active_count(),
        "mqtt_connected": mqtt_pool.any_connected(),
    }


@app.get("/telemetry", summary="取得即時遙測狀態", dependencies=[Depends(require_bridge_auth)])
async def get_telemetry(target: BambuTarget = Depends(resolve_bambu_target)) -> dict[str, Any]:
    _require_serial(target)
    client = mqtt_pool.get(target)
    # 剛建立的新連線最多等 2.5 秒讓首份 MQTT pushall 回報抵達
    if not client.is_connected:
        for _ in range(10):
            if client.is_connected:
                break
            await asyncio.sleep(0.25)
    return client.get_telemetry()


def _parse_ams_mapping(raw_mapping: str | None, ams_slot: int | None) -> list[int] | None:
    """解析 ams_mapping（JSON 陣列或逗號分隔）或單一 ams_slot（0~15）。"""
    text = (raw_mapping or "").strip()
    if text:
        parsed_vals: list[int] = []
        try:
            if text.startswith("["):
                loaded = json.loads(text)
                if not isinstance(loaded, list):
                    raise ValueError("ams_mapping 須為整數陣列")
                parsed_vals = [int(x) for x in loaded]
            else:
                parsed_vals = [int(part.strip()) for part in text.split(",") if part.strip()]
        except Exception as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"無效的 ams_mapping 格式: {exc}",
            )
        if not parsed_vals or len(parsed_vals) > 16 or any(v < -1 or v > 15 for v in parsed_vals):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="ams_mapping 槽位編號須介於 -1 ~ 15（0=槽1、1=槽2、2=槽3、3=槽4）",
            )
        return parsed_vals

    if ams_slot is not None:
        if ams_slot < 0 or ams_slot > 15:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="ams_slot 槽位編號須介於 0 ~ 15（0=槽1、1=槽2、2=槽3、3=槽4）",
            )
        return [ams_slot]

    return None


@app.post("/print", summary="上傳 G-code / 3MF 並自動透過 FTPS + MQTT 開印", dependencies=[Depends(require_bridge_auth)])
async def upload_and_start_print(
    file: UploadFile = File(...),
    use_ams: bool = Form(False),
    ams_slot: int | None = Form(None),
    ams_mapping: str | None = Form(None),
    bed_leveling: bool = Form(False),
    flow_cali: bool = Form(False),
    timelapse: bool = Form(True),
    subtask_name: str | None = Form(None),
    target: BambuTarget = Depends(resolve_bambu_target),
) -> dict[str, Any]:
    _require_serial(target)
    parsed_ams_mapping = _parse_ams_mapping(ams_mapping, ams_slot)
    raw_name = (file.filename or "print.gcode").strip()
    lower_name = raw_name.lower()
    if not lower_name.endswith((".gcode", ".3mf")):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"僅支援 .gcode 或 .3mf 檔案，收到: {raw_name}",
        )

    with tempfile.TemporaryDirectory(prefix="bambu_print_") as tmp_dir:
        tmp_root = Path(tmp_dir)
        src_path = tmp_root / "upload.bin"
        packed_path = tmp_root / "packed.gcode.3mf"

        total = 0
        with src_path.open("wb") as out_fp:
            while True:
                chunk = await file.read(256 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                if total > MAX_PRINT_UPLOAD_BYTES:
                    raise HTTPException(
                        status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                        detail="檔案大小超過 100MB 上限",
                    )
                out_fp.write(chunk)

        if total <= 0:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="上傳檔案不可為空")

        try:
            upload_path, file_md5, upload_size = await asyncio.to_thread(
                pack_file_to_bambu_3mf, src_path, packed_path
            )
            remote_name = _normalize_remote_3mf_name(raw_name)
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))

        ftp_client = _build_ftp(target, timeout=60.0)
        try:
            uploaded_name = await asyncio.to_thread(ftp_client.upload_file, remote_name, upload_path)
        except Exception as exc:
            logger.error("FTPS 上傳失敗 (%s -> %s): %s", remote_name, target.ip, exc)
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=f"FTPS 上傳至印表機失敗: {exc}",
            )

    mqtt_client = mqtt_pool.get(target)
    if not mqtt_client.is_connected:
        for _ in range(10):
            if mqtt_client.is_connected:
                break
            await asyncio.sleep(0.25)

    eff_subtask = (subtask_name or "").strip() or Path(raw_name).name
    started = mqtt_client.start_print(
        uploaded_name,
        subtask_name=eff_subtask,
        use_ams=use_ams,
        ams_mapping=parsed_ams_mapping,
        bed_leveling=bed_leveling,
        flow_cali=flow_cali,
        timelapse=timelapse,
        md5=file_md5,
    )
    if not started:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="檔案已上傳至 SD 卡，但 MQTT 開印指令發送失敗（請確認印表機連線狀態與開發者模式）。",
        )

    return {
        "success": True,
        "remote_filename": uploaded_name,
        "subtask_name": eff_subtask,
        "use_ams": use_ams,
        "ams_mapping": parsed_ams_mapping if use_ams else None,
        "bed_leveling": bed_leveling,
        "flow_cali": flow_cali,
        "size_bytes": upload_size,
        "md5": file_md5,
    }


@app.delete("/files/{filename}", summary="刪除 SD 卡根目錄上的列印檔案", dependencies=[Depends(require_bridge_auth)])
async def delete_file(
    filename: str,
    target: BambuTarget = Depends(resolve_bambu_target),
) -> dict[str, Any]:
    try:
        safe_name = sanitize_filename(filename)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))

    candidates = [safe_name]
    if safe_name.lower().endswith(".gcode"):
        alt = _normalize_remote_3mf_name(safe_name)
        if alt not in candidates:
            candidates.append(alt)

    ftp_client = _build_ftp(target)
    for item in candidates:
        try:
            await asyncio.to_thread(ftp_client.delete_file, item)
        except Exception as exc:
            logger.warning("刪除 SD 卡檔案失敗 (%s): %s", item, exc)
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=f"刪除檔案失敗: {exc}",
            )

    return {"success": True, "deleted": candidates}


@app.post("/pause", summary="暫停列印", dependencies=[Depends(require_bridge_auth)])
async def pause_print(target: BambuTarget = Depends(resolve_bambu_target)) -> dict[str, Any]:
    _require_serial(target)
    if not mqtt_pool.get(target).pause_print():
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail="MQTT 暫停指令發送失敗")
    return {"success": True, "action": "pause"}


@app.post("/resume", summary="繼續列印", dependencies=[Depends(require_bridge_auth)])
async def resume_print(target: BambuTarget = Depends(resolve_bambu_target)) -> dict[str, Any]:
    _require_serial(target)
    if not mqtt_pool.get(target).resume_print():
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail="MQTT 繼續指令發送失敗")
    return {"success": True, "action": "resume"}


@app.post("/cancel", summary="停止／取消列印", dependencies=[Depends(require_bridge_auth)])
async def cancel_print(target: BambuTarget = Depends(resolve_bambu_target)) -> dict[str, Any]:
    _require_serial(target)
    if not mqtt_pool.get(target).stop_print():
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail="MQTT 停止指令發送失敗")
    return {"success": True, "action": "cancel"}


@app.get("/timelapses", summary="列出 SD 卡縮時影片清單", dependencies=[Depends(require_bridge_auth)])
async def list_timelapses(target: BambuTarget = Depends(resolve_bambu_target)) -> dict[str, Any]:
    ftp_client = _build_ftp(target)
    try:
        items = await asyncio.to_thread(ftp_client.list_timelapses)
    except Exception as exc:
        logger.warning("查詢縮時影片清單失敗: %s", exc)
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=f"無法讀取縮時清單: {exc}")
    return {"files": items}


@app.get("/timelapses/{filename}", summary="下載指定縮時影片", dependencies=[Depends(require_bridge_auth)])
async def download_timelapse(
    filename: str,
    target: BambuTarget = Depends(resolve_bambu_target),
) -> Response:
    ftp_client = _build_ftp(target)
    try:
        safe_name = sanitize_filename(filename)
        data = await asyncio.to_thread(ftp_client.download_timelapse, safe_name, max_bytes=MAX_TIMELAPSE_BYTES)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    except Exception as exc:
        logger.warning("下載縮時影片失敗 (%s): %s", filename, exc)
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=f"下載縮時影片失敗: {exc}")

    media_type = "video/mp4" if safe_name.lower().endswith(".mp4") else "video/x-msvideo"
    return Response(
        content=data,
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{safe_name}"'},
    )


@app.delete("/timelapses/{filename}", summary="刪除指定縮時影片", dependencies=[Depends(require_bridge_auth)])
async def delete_timelapse(
    filename: str,
    target: BambuTarget = Depends(resolve_bambu_target),
) -> dict[str, Any]:
    ftp_client = _build_ftp(target)
    try:
        safe_name = sanitize_filename(filename)
        await asyncio.to_thread(ftp_client.delete_timelapse, safe_name)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    except Exception as exc:
        logger.warning("刪除縮時影片失敗 (%s): %s", filename, exc)
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=f"刪除縮時影片失敗: {exc}")
    return {"success": True, "deleted": safe_name}


@app.get("/camera/snapshot", summary="擷取單張即時攝影機 JPEG 快照", dependencies=[Depends(require_bridge_auth)])
async def camera_snapshot(target: BambuTarget = Depends(resolve_bambu_target)) -> Response:
    frame = await _build_cam(target).get_snapshot()
    if not frame:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="無法取得攝影機畫面")
    return Response(
        content=frame,
        media_type="image/jpeg",
        headers={"Cache-Control": "no-store, no-cache, must-revalidate"},
    )


@app.get("/camera/stream", summary="MJPEG 即時攝影機串流（按需連線）", dependencies=[Depends(require_bridge_auth)])
async def camera_stream(target: BambuTarget = Depends(resolve_bambu_target)) -> StreamingResponse:
    return StreamingResponse(
        _build_cam(target).mjpeg_generator(),
        media_type="multipart/x-mixed-replace; boundary=frame",
        headers={
            "Cache-Control": "no-store, no-cache, must-revalidate",
            "X-Accel-Buffering": "no",
        },
    )


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "main:app",
        host="0.0.0.0",
        port=settings.bridge_port,
        log_level="info",
        timeout_keep_alive=120,
    )
