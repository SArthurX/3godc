"""
Printables 整合：解析網址、透過 GraphQL 取得模型資訊與 STL 下載連結。

安全重點：
- 只接受 printables.com 網址，model_id 僅限數字。
- 下載連結只允許 https://files.printables.com（避免被當成 SSRF 跳板）。
- file_id 必須屬於該模型的檔案清單，下載大小有上限。
"""

import logging
import re
from dataclasses import dataclass
from urllib.parse import urlparse

import httpx

from app.config import settings
from app.services.slicing.threemf_utils import ThreeMFParseError, extract_stl_from_3mf

logger = logging.getLogger(__name__)

GRAPHQL_URL = "https://api.printables.com/graphql/"
ALLOWED_FILE_HOST = "files.printables.com"
FILES_BASE = f"https://{ALLOWED_FILE_HOST}/"
_HEADERS = {"User-Agent": "Mozilla/5.0 CloudPrint/0.1", "Content-Type": "application/json"}
MEDIA_BASE = "https://media.printables.com/"
_FRAGMENT_FILE_RE = re.compile(r"^preview\.[a-z0-9_]+\.(\d{1,12})")
_MODEL_PATH_RE = re.compile(r"^/(?:[a-z]{2}/)?model/(\d{1,12})(?:-[^/]*)?(?:/.*)?$")
_PREVIEW_SUFFIX_RE = re.compile(r"_preview\.png$", re.IGNORECASE)

_MODEL_QUERY = """
query ModelFiles($id: ID!) {
  print(id: $id) {
    id name slug
    image { filePath }
    license { name }
    user { publicUsername }
    stls { id name fileSize folder filePreviewPath }
  }
}
"""


class PrintablesError(Exception):
    """可直接顯示給使用者的錯誤。code 供前端判斷。"""

    def __init__(self, code: str, message: str, status: int = 422):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


@dataclass
class PrintablesFile:
    id: str
    name: str
    size: int
    thumbnail_url: str = ""
    download_url: str = ""


@dataclass
class PrintablesModel:
    model_id: str
    name: str
    slug: str
    license: str
    author: str
    files: list[PrintablesFile]
    thumbnail_url: str = ""

    @property
    def url(self) -> str:
        if self.slug:
            return f"https://www.printables.com/model/{self.model_id}-{self.slug}"
        return f"https://www.printables.com/model/{self.model_id}"


def parse_model_id(url: str) -> str:
    """從 Printables 網址取出數字 model id。"""
    try:
        parsed = urlparse(url.strip())
    except ValueError:
        raise PrintablesError("INVALID_URL", "網址格式不正確")
    host = (parsed.hostname or "").lower()
    if parsed.scheme not in ("http", "https") or not (
        host == "printables.com" or host.endswith(".printables.com")
    ):
        raise PrintablesError("INVALID_URL", "請貼上 Printables 模型頁面網址（printables.com/model/...）")
    m = _MODEL_PATH_RE.match(parsed.path)
    if not m:
        raise PrintablesError("INVALID_URL", "無法從網址辨識模型編號，請確認是模型頁面網址")
    return m.group(1)


def parse_file_hint(url: str) -> str | None:
    """網址 #preview.file.<id> 這類片段所指的檔案 id（只取數字，之後仍須比對檔案清單）。"""
    try:
        fragment = urlparse(url.strip()).fragment
    except ValueError:
        return None
    m = _FRAGMENT_FILE_RE.match(fragment.lower())
    return m.group(1) if m else None


def _media_url(path: str | None) -> str:
    return f"{MEDIA_BASE}{path.lstrip('/')}" if path else ""


def _build_download_url(preview_path: str | None, file_name: str) -> str:
    """由 filePreviewPath 推導靜態 CDN 下載網址（繞過 getDownloadLink 的 Turnstile）。"""
    if not preview_path or "." not in file_name or not _PREVIEW_SUFFIX_RE.search(preview_path):
        return ""
    ext = file_name.rsplit(".", 1)[-1].lower()
    cdn_path = _PREVIEW_SUFFIX_RE.sub(f".{ext}", preview_path.lstrip("/"))
    return f"{FILES_BASE}{cdn_path}"


async def _graphql(client: httpx.AsyncClient, query: str, variables: dict) -> dict:
    try:
        resp = await client.post(GRAPHQL_URL, json={"query": query, "variables": variables})
        resp.raise_for_status()
        body = resp.json()
    except (httpx.HTTPError, ValueError) as e:
        logger.error(f"Printables GraphQL 失敗: {e}")
        raise PrintablesError("UPSTREAM_ERROR", "無法連線到 Printables，請稍後再試", 502)
    if body.get("errors"):
        logger.error(f"Printables GraphQL errors: {body['errors']}")
        raise PrintablesError("UPSTREAM_ERROR", "Printables 回應異常，請稍後再試", 502)
    return body.get("data") or {}


async def fetch_model(model_id: str) -> PrintablesModel:
    async with httpx.AsyncClient(headers=_HEADERS, timeout=15.0) as client:
        data = await _graphql(client, _MODEL_QUERY, {"id": model_id})
    p = data.get("print")
    if not p:
        raise PrintablesError("MODEL_NOT_FOUND", "找不到此模型，可能已被移除或不是公開模型", 404)
    files = [
        PrintablesFile(
            id=str(f["id"]),
            name=f["name"],
            size=int(f.get("fileSize") or 0),
            thumbnail_url=_media_url(f.get("filePreviewPath")),
            download_url=_build_download_url(f.get("filePreviewPath"), f["name"]),
        )
        for f in (p.get("stls") or [])
        if str(f.get("name", "")).lower().endswith((".stl", ".3mf"))
    ]
    if not files:
        raise PrintablesError("NO_STL", "此模型沒有可用的 STL 或 3MF 檔案")
    return PrintablesModel(
        model_id=str(p["id"]),
        name=p.get("name") or "",
        slug=p.get("slug") or "",
        license=(p.get("license") or {}).get("name") or "未標示",
        author=(p.get("user") or {}).get("publicUsername") or "",
        files=files,
        thumbnail_url=_media_url((p.get("image") or {}).get("filePath")),
    )


async def download_stl(model_id: str, file_id: str) -> tuple[str, bytes, PrintablesModel]:
    """下載指定 STL，回傳 (檔名, 內容, 模型資訊)。"""
    model = await fetch_model(model_id)
    target = next((f for f in model.files if f.id == file_id), None)
    if target is None:
        raise PrintablesError("FILE_NOT_FOUND", "此檔案不屬於該模型", 404)
    if target.size > settings.max_upload_bytes:
        raise PrintablesError(
            "FILE_TOO_LARGE",
            f"檔案 {target.size / 1024 / 1024:.1f}MB 超過上限 {settings.max_upload_size_mb}MB",
            413,
        )

    link = target.download_url
    if not link:
        logger.warning(f"Printables 無法推導下載連結: model={model_id}, file={file_id}, name={target.name}")
        raise PrintablesError("DOWNLOAD_DENIED", "Printables 未提供此檔案的下載連結", 502)

    parsed = urlparse(link)
    if (
        parsed.scheme != "https"
        or (parsed.hostname or "").lower() != ALLOWED_FILE_HOST
        or ".." in parsed.path
    ):
        logger.error(f"拒絕非預期的下載主機或路徑: {link}")
        raise PrintablesError("DOWNLOAD_DENIED", "下載連結來源不受信任", 502)

    buf = bytearray()
    try:
        # 不跟隨轉址：避免被導到其他主機
        async with httpx.AsyncClient(headers={"User-Agent": _HEADERS["User-Agent"]}, timeout=60.0) as client:
            async with client.stream("GET", link, follow_redirects=False) as resp:
                resp.raise_for_status()
                async for chunk in resp.aiter_bytes(1024 * 256):
                    buf.extend(chunk)
                    if len(buf) > settings.max_upload_bytes:
                        raise PrintablesError("FILE_TOO_LARGE", f"檔案超過上限 {settings.max_upload_size_mb}MB", 413)
    except httpx.HTTPStatusError as e:
        logger.error(f"下載 STL 失敗 [{e.response.status_code}]: {link}")
        raise PrintablesError("DOWNLOAD_FAILED", "STL 檔案下載失敗，請稍後再試", 502)
    except httpx.HTTPError as e:
        logger.error(f"下載 STL 連線異常: {e} ({link})")
        raise PrintablesError("DOWNLOAD_FAILED", "STL 檔案下載失敗，請稍後再試", 502)

    data_bytes = bytes(buf)
    file_name = target.name

    # 如果是 .3mf，在此萃取成純幾何 Binary STL
    if file_name.lower().endswith(".3mf"):
        try:
            data_bytes = extract_stl_from_3mf(data_bytes)
            # 將副檔名更新為 .stl
            file_name = re.sub(r"\.3mf$", ".stl", file_name, flags=re.IGNORECASE)
        except ThreeMFParseError as e:
            logger.error(f"3MF 解析轉 STL 失敗: {e}")
            raise PrintablesError("PARSE_FAILED", "3MF 檔案解析失敗，無法提取 3D 幾何模型", 422)

    return file_name, data_bytes, model