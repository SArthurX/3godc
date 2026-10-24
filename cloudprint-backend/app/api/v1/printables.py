"""
CloudPrint Backend — Printables 匯入

POST /api/v1/printables/resolve   貼上網址 → 回傳模型資訊與 STL 檔案清單
GET  /api/v1/printables/stl       下載指定 STL（前端取得後走既有的預覽與切片報價流程）
"""

import logging
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Query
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


class ResolveRequest(BaseModel):
    url: str = Field(..., max_length=500, description="Printables 模型頁面網址")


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


@router.get("/stl", summary="下載 Printables 模型的 STL 檔案")
async def get_stl(
    model_id: str = Query(..., pattern=r"^\d{1,12}$"),
    file_id: str = Query(..., pattern=r"^\d{1,12}$"),
):
    try:
        name, content, _ = await download_stl(model_id, file_id)
    except PrintablesError as e:
        raise _http(e)
    return Response(
        content=content,
        media_type="model/stl",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}"},
    )
