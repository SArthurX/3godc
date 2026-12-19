"""
CloudPrint Backend — 聯絡我們表單 API (v1)

提供訪客透過網站送出聯絡表單訊息至工作室客服信箱，
內建 Honeypot 蜜罐欄位與單 IP 速率限制，防止垃圾訊息濫發。
"""

from __future__ import annotations

import re
import time

from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel, Field, field_validator

from app.services.notifications.mailer import send_contact_inquiry_email
from app.services.notifications.telegram import schedule_telegram_contact_inquiry

router = APIRouter()

_EMAIL_RE = re.compile(r"^[^@\s<>\"']+@[^@\s<>\"']+\.[^@\s<>\"']+$")
_contact_ip_history: dict[str, list[float]] = {}


class ContactFormRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=64, description="聯絡人姓名")
    email: str = Field(..., min_length=3, max_length=128, description="聯絡信箱")
    subject: str = Field(default="", max_length=120, description="來信主旨")
    message: str = Field(..., min_length=5, max_length=2000, description="詢問內容")
    website: str = Field(default="", max_length=128, description="防機器人蜜罐欄位")

    @field_validator("name")
    @classmethod
    def _validate_name(cls, v: str) -> str:
        clean = (v or "").strip()
        if not clean:
            raise ValueError("請輸入您的姓名或稱呼。")
        return clean

    @field_validator("email")
    @classmethod
    def _validate_email(cls, v: str) -> str:
        clean = (v or "").strip()
        if not clean or "\r" in clean or "\n" in clean or len(clean) < 3 or len(clean) > 128:
            raise ValueError("電子郵件格式不正確。")
        if not _EMAIL_RE.fullmatch(clean):
            raise ValueError("電子郵件格式不正確。")
        return clean

    @field_validator("subject")
    @classmethod
    def _validate_subject(cls, v: str) -> str:
        return (v or "").strip()

    @field_validator("message")
    @classmethod
    def _validate_message(cls, v: str) -> str:
        clean = (v or "").strip()
        if len(clean) < 5:
            raise ValueError("詢問內容至少需要 5 個字元。")
        return clean


def _check_contact_rate_limit(request: Request) -> None:
    client_ip = (
        request.headers.get("cf-connecting-ip")
        or (request.headers.get("x-forwarded-for") or "").split(",")[0].strip()
        or (request.client.host if request.client else "unknown")
    )
    now = time.monotonic()
    history = [ts for ts in _contact_ip_history.get(client_ip, []) if now - ts < 3600.0]
    min_hits = sum(1 for ts in history if now - ts < 60.0)
    if min_hits >= 2 or len(history) >= 5:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="您的來信過於頻繁，請稍候再試。",
        )
    if len(_contact_ip_history) > 1000 and client_ip not in _contact_ip_history:
        _contact_ip_history.pop(next(iter(_contact_ip_history)), None)
    history.append(now)
    _contact_ip_history[client_ip] = history


@router.post(
    "/contact",
    summary="送出聯絡我們表單訊息",
    tags=["聯絡我們"],
)
async def submit_contact_form(request: Request, req: ContactFormRequest):
    if (req.website or "").strip():
        return {"success": True, "message": "感謝您的來信，我們會盡快與您聯繫！"}

    _check_contact_rate_limit(request)

    ok, _reason = await send_contact_inquiry_email(
        sender_name=req.name,
        sender_email=req.email,
        subject=req.subject,
        message=req.message,
    )
    schedule_telegram_contact_inquiry(
        sender_name=req.name,
        sender_email=req.email,
        subject=req.subject,
        message=req.message,
    )
    if not ok:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="目前寄信服務暫時無法使用，請直接來信至客服信箱與我們聯繫。",
        )

    return {
        "success": True,
        "message": "訊息已寄出，工作室收到後將盡快回覆您的信箱！",
    }
