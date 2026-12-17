"""
CloudPrint Backend — Cloudflare R2 / S3 相容物件儲存上傳工具（純標準庫 AWS SigV4，零 boto3 依賴）

目前用於將列印完工後向印表機取得的縮時攝影 .mp4 上傳至 R2 `timelapses/` 前綴，
搭配 R2 Bucket Lifecycle Rule（例如 30 天自動刪除）與不可猜測隨機檔名提供高畫質串流與下載連結。
"""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import hmac
import logging
from pathlib import Path
import re
import secrets
import urllib.parse

import httpx

from app.config import settings

logger = logging.getLogger(__name__)

_SAFE_ID_RE = re.compile(r"[^A-Za-z0-9_-]+")


def _resolve_r2_endpoint() -> str:
    custom = (settings.r2_endpoint_url or "").strip().rstrip("/")
    if custom:
        return custom
    acct = (settings.r2_account_id or "").strip()
    if not acct:
        return ""
    return f"https://{acct}.r2.cloudflarestorage.com"


def is_r2_upload_configured() -> bool:
    """檢查是否已完整設定 R2 / S3 上傳所需憑證與公開網域。"""
    return bool(
        _resolve_r2_endpoint()
        and (settings.r2_access_key_id or "").strip()
        and (settings.r2_secret_access_key or "").strip()
        and (settings.r2_bucket_name or "").strip()
        and (settings.r2_public_domain or "").strip()
    )


def _sha256_file_hex(file_path: Path) -> str:
    h = hashlib.sha256()
    with open(file_path, "rb") as fp:
        while True:
            chunk = fp.read(1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def _sign(key: bytes, msg: str) -> bytes:
    return hmac.new(key, msg.encode("utf-8"), hashlib.sha256).digest()


def build_sigv4_put_headers(
    *,
    endpoint_url: str,
    bucket: str,
    object_key: str,
    access_key_id: str,
    secret_access_key: str,
    payload_sha256: str,
    content_type: str = "video/mp4",
    cache_control: str = "public, max-age=2592000, immutable",
    content_disposition: str = "",
    region: str = "auto",
    now: datetime | None = None,
) -> tuple[str, dict[str, str]]:
    """
    計算標準 AWS Signature Version 4 PUT 請求網址與標頭（相容 Cloudflare R2 / AWS S3 / MinIO）。
    回傳: (request_url, headers)
    """
    dt = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    amz_date = dt.strftime("%Y%m%dT%H%M%SZ")
    date_stamp = dt.strftime("%Y%m%d")

    parsed = urllib.parse.urlparse(endpoint_url.rstrip("/"))
    host = parsed.netloc
    base_path = parsed.path.rstrip("/")
    clean_bucket = bucket.strip("/")
    clean_key = object_key.lstrip("/")
    canonical_uri = f"{base_path}/{urllib.parse.quote(clean_bucket, safe='')}/{urllib.parse.quote(clean_key, safe='/')}"
    request_url = f"{parsed.scheme}://{host}{canonical_uri}"

    sign_headers: dict[str, str] = {
        "cache-control": cache_control,
        "content-type": content_type,
        "host": host,
        "x-amz-content-sha256": payload_sha256,
        "x-amz-date": amz_date,
    }
    if content_disposition:
        sign_headers["content-disposition"] = content_disposition

    sorted_keys = sorted(sign_headers.keys())
    canonical_headers = "".join(f"{k}:{sign_headers[k].strip()}\n" for k in sorted_keys)
    signed_headers = ";".join(sorted_keys)

    canonical_request = "\n".join(
        [
            "PUT",
            canonical_uri,
            "",
            canonical_headers,
            signed_headers,
            payload_sha256,
        ]
    )
    credential_scope = f"{date_stamp}/{region}/s3/aws4_request"
    string_to_sign = "\n".join(
        [
            "AWS4-HMAC-SHA256",
            amz_date,
            credential_scope,
            hashlib.sha256(canonical_request.encode("utf-8")).hexdigest(),
        ]
    )

    k_date = _sign(f"AWS4{secret_access_key}".encode("utf-8"), date_stamp)
    k_region = _sign(k_date, region)
    k_service = _sign(k_region, "s3")
    k_signing = _sign(k_service, "aws4_request")
    signature = hmac.new(k_signing, string_to_sign.encode("utf-8"), hashlib.sha256).hexdigest()

    authorization = (
        f"AWS4-HMAC-SHA256 Credential={access_key_id}/{credential_scope}, "
        f"SignedHeaders={signed_headers}, Signature={signature}"
    )

    headers = {
        "Authorization": authorization,
        "Content-Type": content_type,
        "Cache-Control": cache_control,
        "x-amz-content-sha256": payload_sha256,
        "x-amz-date": amz_date,
    }
    if content_disposition:
        headers["Content-Disposition"] = content_disposition
    return request_url, headers


async def upload_timelapse_mp4(local_path: Path, order_id: str) -> tuple[str, str]:
    """
    將本機暫存的縮時攝影 .mp4 上傳至 Cloudflare R2 `timelapses/` 路徑。
    回傳: (public_url, object_key)
    """
    if not is_r2_upload_configured():
        raise RuntimeError("尚未設定 R2 上傳憑證 (R2_ACCOUNT_ID / R2_ACCESS_KEY_ID / R2_SECRET_ACCESS_KEY / R2_BUCKET_NAME / R2_PUBLIC_DOMAIN)")
    if not local_path.is_file() or local_path.stat().st_size <= 0:
        raise ValueError("縮時影片檔案不存在或為空")

    safe_oid = _SAFE_ID_RE.sub("_", (order_id or "order").strip()).strip("_")[:40] or "order"
    token = secrets.token_hex(12)  # 96-bit 不可猜測隨機 token，避免他單枚舉
    object_key = f"timelapses/{safe_oid}_{token}.mp4"

    retention_days = max(1, int(settings.timelapse_retention_days or 30))
    cache_control = f"public, max-age={retention_days * 86400}, immutable"
    content_disposition = f'inline; filename="timelapse_{safe_oid}.mp4"'

    payload_sha256 = _sha256_file_hex(local_path)
    request_url, headers = build_sigv4_put_headers(
        endpoint_url=_resolve_r2_endpoint(),
        bucket=settings.r2_bucket_name.strip(),
        object_key=object_key,
        access_key_id=settings.r2_access_key_id.strip(),
        secret_access_key=settings.r2_secret_access_key.strip(),
        payload_sha256=payload_sha256,
        content_type="video/mp4",
        cache_control=cache_control,
        content_disposition=content_disposition,
    )

    file_size = local_path.stat().st_size
    headers["Content-Length"] = str(file_size)

    async def _file_stream():
        with open(local_path, "rb") as fp:
            while True:
                chunk = fp.read(256 * 1024)
                if not chunk:
                    break
                yield chunk

    async with httpx.AsyncClient(timeout=180.0) as client:
        resp = await client.put(request_url, headers=headers, content=_file_stream())
    if resp.status_code >= 400:
        raise RuntimeError(f"R2 上傳縮時失敗 (HTTP {resp.status_code}): {resp.text[:250]}")

    public_url = f"{settings.r2_public_domain.strip().rstrip('/')}/{object_key}"
    logger.info(f"☁️ 已上傳高畫質縮時影片至 R2: {object_key} ({file_size / 1024 / 1024:.2f} MB)")
    return public_url, object_key


async def upload_source_model_bytes(
    raw_bytes: bytes,
    object_key: str,
    *,
    content_type: str = "application/octet-stream",
) -> bool:
    """將原始模型位元組 (.stl / .3mf) 上傳至 Cloudflare R2 指定物件路徑。"""
    clean_key = (object_key or "").strip().lstrip("/")
    if not is_r2_upload_configured() or not raw_bytes or not clean_key:
        return False

    try:
        payload_sha256 = hashlib.sha256(raw_bytes).hexdigest()
        request_url, headers = build_sigv4_put_headers(
            endpoint_url=_resolve_r2_endpoint(),
            bucket=settings.r2_bucket_name.strip(),
            object_key=clean_key,
            access_key_id=settings.r2_access_key_id.strip(),
            secret_access_key=settings.r2_secret_access_key.strip(),
            payload_sha256=payload_sha256,
            content_type=content_type,
        )
        headers["Content-Length"] = str(len(raw_bytes))

        async with httpx.AsyncClient(timeout=60.0) as client:
            resp = await client.put(request_url, headers=headers, content=raw_bytes)
        if 200 <= resp.status_code < 300:
            logger.info(f"☁️ 已備份原始模型至 R2: {clean_key} ({len(raw_bytes) / 1024:.1f} KB)")
            return True
        logger.warning(f"⚠️ R2 上傳原始模型失敗 ({clean_key}, HTTP {resp.status_code}): {resp.text[:200]}")
        return False
    except Exception as e:
        logger.warning(f"⚠️ R2 上傳原始模型異常 ({clean_key}): {e}")
        return False
