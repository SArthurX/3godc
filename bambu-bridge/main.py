"""
bambu-bridge — 輕量級 Bambu Lab A1 Mini 居家區域網閘道服務 (FastAPI)

設計目標：
- 可直接部署於 Raspberry Pi Zero 2 W (<=30MB RAM)，搭配 Cloudflare Tunnel 對外安全暴露 HTTP API。
- 將 Bambu LAN Only + Developer Mode 的 MQTTS (8883)、Implicit FTPS (990)、原生 JPEG 鏡頭 (6000)
  統一轉譯為乾淨的 REST / MJPEG 介面，供 CloudPrint 後端 `BambuBridgePrinterDriver` 呼叫。
"""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
import logging
from pathlib import Path
import re
import secrets
from typing import Any

from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, Response, UploadFile, status
from fastapi.responses import StreamingResponse

from bambu_cam import BambuCameraClient
from bambu_ftp import BambuFTPClient, MAX_TIMELAPSE_BYTES, sanitize_filename
from bambu_mqtt import BambuMQTTClient
from config import settings
from threemf_pack import compute_md5_hex, pack_gcode_to_bambu_3mf

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("bambu_bridge.main")

MAX_PRINT_UPLOAD_BYTES = 100 * 1024 * 1024  # 100MB 上限
_SAFE_STEM_RE = re.compile(r"[^a-zA-Z0-9._-]+")

mqtt_client = BambuMQTTClient(
    host=settings.bambu_ip,
    serial=settings.bambu_serial,
    access_code=settings.bambu_access_code,
    port=settings.bambu_mqtt_port,
)
ftp_client = BambuFTPClient(
    host=settings.bambu_ip,
    access_code=settings.bambu_access_code,
    port=settings.bambu_ftp_port,
)
cam_client = BambuCameraClient(
    host=settings.bambu_ip,
    access_code=settings.bambu_access_code,
    port=settings.bambu_cam_port,
)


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
    mqtt_client.start()
    try:
        yield
    finally:
        mqtt_client.stop()


app = FastAPI(
    title="Bambu Bridge Gateway",
    version="1.0.0",
    lifespan=lifespan,
)


@app.get("/health", summary="健康檢查")
async def health() -> dict[str, Any]:
    return {
        "status": "ok",
        "configured": settings.is_configured,
        "mqtt_connected": mqtt_client.is_connected,
        "serial_tail": settings.bambu_serial[-4:] if len(settings.bambu_serial) >= 4 else "",
    }


@app.get("/telemetry", summary="取得即時遙測狀態", dependencies=[Depends(require_bridge_auth)])
async def get_telemetry() -> dict[str, Any]:
    return mqtt_client.get_telemetry()


@app.post("/print", summary="上傳 G-code / 3MF 並自動透過 FTPS + MQTT 開印", dependencies=[Depends(require_bridge_auth)])
async def upload_and_start_print(
    file: UploadFile = File(...),
    use_ams: bool = Form(False),
    bed_leveling: bool = Form(True),
    timelapse: bool = Form(True),
    subtask_name: str | None = Form(None),
) -> dict[str, Any]:
    raw_name = (file.filename or "print.gcode").strip()
    lower_name = raw_name.lower()
    if not lower_name.endswith((".gcode", ".3mf")):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"僅支援 .gcode 或 .3mf 檔案，收到: {raw_name}",
        )

    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = await file.read(1024 * 1024)
        if not chunk:
            break
        total += len(chunk)
        if total > MAX_PRINT_UPLOAD_BYTES:
            raise HTTPException(
                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                detail="檔案大小超過 100MB 上限",
            )
        chunks.append(chunk)

    raw_bytes = b"".join(chunks)
    chunks.clear()
    if not raw_bytes:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="上傳檔案不可為空")

    try:
        threemf_bytes = await asyncio.to_thread(pack_gcode_to_bambu_3mf, raw_bytes)
        file_md5 = compute_md5_hex(threemf_bytes)
        remote_name = _normalize_remote_3mf_name(raw_name)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))

    try:
        uploaded_name = await asyncio.to_thread(ftp_client.upload_file, remote_name, threemf_bytes)
    except Exception as exc:
        logger.error("FTPS 上傳失敗 (%s): %s", remote_name, exc)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"FTPS 上傳至印表機失敗: {exc}",
        )

    eff_subtask = (subtask_name or "").strip() or Path(raw_name).name
    started = mqtt_client.start_print(
        uploaded_name,
        subtask_name=eff_subtask,
        use_ams=use_ams,
        bed_leveling=bed_leveling,
        timelapse=timelapse,
        md5=file_md5,
    )
    if not started:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="檔案已上傳至 SD 卡，但 MQTT 開印指令發送失敗（請確認印表機連線狀態）。",
        )

    return {
        "success": True,
        "remote_filename": uploaded_name,
        "subtask_name": eff_subtask,
        "size_bytes": len(threemf_bytes),
        "md5": file_md5,
    }


@app.delete("/files/{filename}", summary="刪除 SD 卡根目錄上的列印檔案", dependencies=[Depends(require_bridge_auth)])
async def delete_file(filename: str) -> dict[str, Any]:
    try:
        safe_name = sanitize_filename(filename)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))

    candidates = [safe_name]
    if safe_name.lower().endswith(".gcode"):
        alt = _normalize_remote_3mf_name(safe_name)
        if alt not in candidates:
            candidates.append(alt)

    for target in candidates:
        try:
            await asyncio.to_thread(ftp_client.delete_file, target)
        except Exception as exc:
            logger.warning("刪除 SD 卡檔案失敗 (%s): %s", target, exc)
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=f"刪除檔案失敗: {exc}",
            )

    return {"success": True, "deleted": candidates}


@app.post("/pause", summary="暫停列印", dependencies=[Depends(require_bridge_auth)])
async def pause_print() -> dict[str, Any]:
    if not mqtt_client.pause_print():
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail="MQTT 暫停指令發送失敗")
    return {"success": True, "action": "pause"}


@app.post("/resume", summary="繼續列印", dependencies=[Depends(require_bridge_auth)])
async def resume_print() -> dict[str, Any]:
    if not mqtt_client.resume_print():
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail="MQTT 繼續指令發送失敗")
    return {"success": True, "action": "resume"}


@app.post("/cancel", summary="停止／取消列印", dependencies=[Depends(require_bridge_auth)])
async def cancel_print() -> dict[str, Any]:
    if not mqtt_client.stop_print():
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail="MQTT 停止指令發送失敗")
    return {"success": True, "action": "cancel"}


@app.get("/timelapses", summary="列出 SD 卡縮時影片清單", dependencies=[Depends(require_bridge_auth)])
async def list_timelapses() -> dict[str, Any]:
    try:
        items = await asyncio.to_thread(ftp_client.list_timelapses)
    except Exception as exc:
        logger.warning("查詢縮時影片清單失敗: %s", exc)
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=f"無法讀取縮時清單: {exc}")
    return {"files": items}


@app.get("/timelapses/{filename}", summary="下載指定縮時影片", dependencies=[Depends(require_bridge_auth)])
async def download_timelapse(filename: str) -> Response:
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
async def delete_timelapse(filename: str) -> dict[str, Any]:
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
async def camera_snapshot() -> Response:
    frame = await cam_client.get_snapshot()
    if not frame:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="無法取得攝影機畫面")
    return Response(
        content=frame,
        media_type="image/jpeg",
        headers={"Cache-Control": "no-store, no-cache, must-revalidate"},
    )


@app.get("/camera/stream", summary="MJPEG 即時攝影機串流（按需連線）", dependencies=[Depends(require_bridge_auth)])
async def camera_stream() -> StreamingResponse:
    return StreamingResponse(
        cam_client.mjpeg_generator(),
        media_type="multipart/x-mixed-replace; boundary=frame",
        headers={
            "Cache-Control": "no-store, no-cache, must-revalidate",
            "X-Accel-Buffering": "no",
        },
    )


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("main:app", host="0.0.0.0", port=settings.bridge_port, log_level="info")
