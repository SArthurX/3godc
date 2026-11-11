"""
CloudPrint Backend — Printables 匯入

POST /api/v1/printables/resolve   貼上網址 → 回傳模型資訊與 STL 檔案清單
POST /api/v1/printables/stl       下載指定 STL（前端取得後走既有的預覽與切片報價流程）
"""

import asyncio
import logging
import time
from collections import deque
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Request, status
from fastapi.responses import Response
from pydantic import BaseModel, Field

from app.services.printables import (
    PrintablesError,
    download_stl,
    fetch_model,
    parse_file_hint,
    parse_model_id,
)

logger = logging.getLogger(__name__)

router = APIRouter()

# 限制同時只能有 1 個 Printables 檔案下載，防止樹莓派記憶體耗盡
_download_semaphore = asyncio.Semaphore(1)

# 簡易每 IP 速率限制：每 60 秒最多 3 次下載
_RATE_WINDOW_SEC = 60.0
_RATE_MAX_HITS = 3
_ip_hits: dict[str, deque[float]] = {}


def _check_download_rate_limit(request: Request) -> None:
    ip = (
        request.headers.get("cf-connecting-ip")
        or request.headers.get("x-forwarded-for", "").split(",")[0].strip()
        or (request.client.host if request.client else "unknown")
    )
    now = time.monotonic()
    q = _ip_hits.get(ip)
    if q is None:
        q = deque()
        _ip_hits[ip] = q
    while q and now - q[0] > _RATE_WINDOW_SEC:
        q.popleft()
    if len(q) >= _RATE_MAX_HITS:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail={"error": "RATE_LIMIT_EXCEEDED", "detail": "下載過於頻繁，請稍後再試。"},
        )
    q.append(now)
    # 防止字典無限成長
    if len(_ip_hits) > 1000:
        stale = [k for k, v in _ip_hits.items() if not v or now - v[-1] > _RATE_WINDOW_SEC]
        for k in stale:
            _ip_hits.pop(k, None)


class ResolveRequest(BaseModel):
    url: str = Field(..., max_length=500, description="Printables 模型頁面網址")


class DownloadStlRequest(BaseModel):
    model_id: str = Field(..., pattern=r"^\d{1,12}$")
    file_id: str = Field(..., pattern=r"^\d{1,12}$")


class PrintablesFileOut(BaseModel):
    id: str
    name: str
    size_bytes: int
    thumbnail_url: str = ""


class ResolveResponse(BaseModel):
    model_id: str
    name: str
    author: str
    license: str
    url: str
    thumbnail_url: str = ""
    # 網址帶 #preview.file.<id> 且該檔案屬於此模型時，前端可直接選用
    preselected_file_id: str | None = None
    files: list[PrintablesFileOut]


def _http(e: PrintablesError) -> HTTPException:
    return HTTPException(status_code=e.status, detail={"error": e.code, "detail": e.message})


@router.post("/resolve", response_model=ResolveResponse, summary="解析 Printables 網址")
async def resolve(req: ResolveRequest):
    try:
        model = await fetch_model(parse_model_id(req.url))
    except PrintablesError as e:
        raise _http(e)
    hint = parse_file_hint(req.url)
    preselected = hint if any(f.id == hint for f in model.files) else None
    return ResolveResponse(
        model_id=model.model_id,
        name=model.name,
        author=model.author,
        license=model.license,
        url=model.url,
        thumbnail_url=model.thumbnail_url,
        preselected_file_id=preselected,
        files=[
            PrintablesFileOut(id=f.id, name=f.name, size_bytes=f.size, thumbnail_url=f.thumbnail_url)
            for f in model.files
        ],
    )


@router.post("/stl", summary="下載 Printables 模型的 STL 檔案")
async def get_stl(
    req: DownloadStlRequest,
    request: Request,
):
    _check_download_rate_limit(request)
    if _download_semaphore.locked():
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail={"error": "SERVER_BUSY", "detail": "目前已有模型下載進行中，請稍後幾秒再試。"},
        )
    async with _download_semaphore:
        try:
            name, content, _ = await download_stl(req.model_id, req.file_id)
        except PrintablesError as e:
            raise _http(e)
        return Response(
            content=content,
            media_type="model/stl",
            headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}"},
        )
