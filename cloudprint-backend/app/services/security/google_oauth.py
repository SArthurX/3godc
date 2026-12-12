"""
CloudPrint SaaS — Google Identity Services (OIDC ID Token) Verification
-----------------------------------------------------------------------
使用 Google 官方 OIDC JWKS 端點與 PyJWT[crypto] 非同步驗簽 RS256 ID Token：
- 嚴格檢查簽章 (RS256)、aud == GOOGLE_CLIENT_ID、iss 屬 Google、exp 與 email_verified == True
- 記憶體快取 Google 公鑰並依 Cache-Control 更新；遇到未知 kid 自動強制重拉一次（支援金鑰輪替）
"""

from __future__ import annotations

from dataclasses import dataclass
import json
import logging
import re
import time
from typing import Any

import httpx
import jwt

from app.config import settings

logger = logging.getLogger(__name__)

GOOGLE_JWKS_URL = "https://www.googleapis.com/oauth2/v3/certs"
GOOGLE_ISSUERS = ("accounts.google.com", "https://accounts.google.com")
_MIN_CACHE_TTL = 300
_MAX_CACHE_TTL = 21600
_MAX_AGE_RE = re.compile(r"max-age=(\d+)", re.IGNORECASE)


class GoogleAuthError(Exception):
    """Google ID Token 驗證失敗。"""


class GoogleAuthConfigError(GoogleAuthError):
    """伺服器尚未設定 GOOGLE_CLIENT_ID。"""


@dataclass(frozen=True)
class GoogleIdentity:
    sub: str
    email: str
    name: str
    picture: str
    email_verified: bool


class _GoogleJWKSCache:
    def __init__(self) -> None:
        self._keys: dict[str, Any] = {}
        self._expires_at: float = 0.0

    def reset(self) -> None:
        self._keys = {}
        self._expires_at = 0.0

    async def get_public_key(self, kid: str) -> Any:
        now = time.monotonic()
        if kid in self._keys and now < self._expires_at:
            return self._keys[kid]

        await self._refresh()
        key = self._keys.get(kid)
        if key is None:
            raise GoogleAuthError("無法比對 Google 簽章金鑰，請重新登入。")
        return key

    async def _refresh(self) -> None:
        try:
            async with httpx.AsyncClient(timeout=8.0) as client:
                resp = await client.get(GOOGLE_JWKS_URL)
                resp.raise_for_status()
                body = resp.json()
        except Exception as e:
            logger.warning(f"拉取 Google JWKS 失敗: {e}")
            raise GoogleAuthError("暫時無法連線至 Google 驗證服務，請稍後再試。") from e

        parsed: dict[str, Any] = {}
        for jwk in body.get("keys") or []:
            k_id = str(jwk.get("kid") or "").strip()
            if not k_id or jwk.get("kty") != "RSA":
                continue
            try:
                parsed[k_id] = jwt.algorithms.RSAAlgorithm.from_jwk(json.dumps(jwk))
            except Exception as e:
                logger.warning(f"略過無效的 Google JWK ({k_id}): {e}")

        if not parsed:
            raise GoogleAuthError("Google 驗證金鑰清單為空，請稍後再試。")

        ttl = 3600
        cc = resp.headers.get("cache-control", "")
        m = _MAX_AGE_RE.search(cc)
        if m:
            ttl = max(_MIN_CACHE_TTL, min(_MAX_CACHE_TTL, int(m.group(1))))

        self._keys = parsed
        self._expires_at = time.monotonic() + ttl


_jwks_cache = _GoogleJWKSCache()


async def verify_google_id_token(id_token: str) -> GoogleIdentity:
    """驗證前端 Google Identity Services 傳入的 ID Token，回傳已驗證之 Google 身分。"""
    client_id = (settings.google_client_id or "").strip()
    if not client_id:
        raise GoogleAuthConfigError("伺服器尚未設定 GOOGLE_CLIENT_ID，無法使用 Google 登入。")

    token = (id_token or "").strip()
    if not token or token.count(".") != 2:
        raise GoogleAuthError("無效的 Google 登入憑證格式。")

    try:
        header = jwt.get_unverified_header(token)
    except jwt.InvalidTokenError as e:
        raise GoogleAuthError("無效的 Google 登入憑證標頭。") from e

    if header.get("alg") != "RS256" or not header.get("kid"):
        raise GoogleAuthError("不支援的 Google 簽章演算法。")

    public_key = await _jwks_cache.get_public_key(str(header["kid"]))

    try:
        payload = jwt.decode(
            token,
            public_key,
            algorithms=["RS256"],
            audience=client_id,
            issuer=list(GOOGLE_ISSUERS),
            options={"require": ["exp", "iat", "sub", "email"]},
        )
    except jwt.ExpiredSignatureError as e:
        raise GoogleAuthError("Google 登入憑證已過期，請重新點擊登入。") from e
    except jwt.InvalidTokenError as e:
        raise GoogleAuthError("Google 登入憑證驗證失敗，請重新登入。") from e

    if payload.get("email_verified") is not True:
        raise GoogleAuthError("此 Google 帳號的電子信箱尚未完成驗證。")

    sub = str(payload.get("sub") or "").strip()
    email = str(payload.get("email") or "").strip().lower()
    if not sub or not email:
        raise GoogleAuthError("Google 登入憑證缺少必要的使用者識別資訊。")

    return GoogleIdentity(
        sub=sub,
        email=email,
        name=str(payload.get("name") or email.split("@")[0]).strip()[:80],
        picture=str(payload.get("picture") or "").strip()[:512],
        email_verified=True,
    )
