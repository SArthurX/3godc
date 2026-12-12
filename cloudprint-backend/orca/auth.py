"""
OrcaSlicer Microservice Bearer Token Authentication
"""

from __future__ import annotations

import secrets

from fastapi import Header, HTTPException, status

from .config import config


def verify_orca_auth(authorization: str | None = Header(None)) -> None:
    """強制要求設定並驗證 ORCA_API_KEY Bearer Token，防止未授權公網呼叫。"""
    if not config.api_key:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="服務尚未設定 ORCA_API_KEY，拒絕未保護存取",
        )
    if not authorization:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="缺少授權憑證 (Authorization: Bearer <key>)",
        )
    parts = authorization.strip().split()
    if len(parts) != 2 or parts[0].lower() != "bearer":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="授權格式錯誤，必須為 Bearer <token>",
        )
    if not secrets.compare_digest(
        parts[1].encode("utf-8"), config.api_key.encode("utf-8")
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="無效的 API 密鑰",
        )
