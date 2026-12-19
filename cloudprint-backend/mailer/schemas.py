"""
CloudPrint Mailer — API 請求模型定義
"""

from __future__ import annotations

from pydantic import BaseModel, Field


class OrderEmailPayload(BaseModel):
    order_id: str = Field(..., min_length=1, max_length=64)
    to_email: str = Field(..., min_length=3, max_length=254)
    customer_name: str = Field(default="貴賓", max_length=64)
    brand_name: str = Field(default="", max_length=80)
    contact_email: str = Field(default="", max_length=128)
    tracking_url: str = Field(default="", max_length=512)
    timelapse_url: str = Field(default="", max_length=1024)
    timelapse_retention_days: int = Field(default=30, ge=1, le=365)
    queue_position: int | None = Field(default=None, ge=0, le=99999)
    weight_g: float | None = Field(default=None, ge=0)
    material_cost: int | None = Field(default=None, ge=0)
    shipping_cost: int | None = Field(default=None, ge=0)
    discount: int = Field(default=0, ge=0)
    total_price: int | None = Field(default=None, ge=0)
    shipping_method: str = Field(default="7-ELEVEN 店到店門市取貨", max_length=128)
    store_name: str = Field(default="", max_length=128)
    store_id: str = Field(default="", max_length=32)
    store_address: str = Field(default="", max_length=256)
    payment_label: str = Field(default="已確認付款", max_length=64)
    payment_kind: str = Field(default="", max_length=16)
    bank_code: str = Field(default="", max_length=16)
    v_account: str = Field(default="", max_length=64)
    payment_no: str = Field(default="", max_length=64)
    expire_date: str = Field(default="", max_length=64)
    printer_name: str = Field(default="", max_length=80)
    estimated_print_time_human: str = Field(default="", max_length=64)
    tracking_number: str = Field(default="", max_length=64)
    shipped_at: str = Field(default="", max_length=64)
    finished_at: str = Field(default="", max_length=64)
    admin_url: str = Field(default="", max_length=512)
    material_label: str = Field(default="", max_length=128)
    combine_order_id: str = Field(default="", max_length=64)


class TestEmailRequest(BaseModel):
    to_email: str = Field(..., min_length=3, max_length=254)
    brand_name: str = Field(default="", max_length=80)


class ContactInquiryPayload(BaseModel):
    to_email: str = Field(..., min_length=3, max_length=254)
    sender_name: str = Field(..., min_length=1, max_length=64)
    sender_email: str = Field(..., min_length=3, max_length=254)
    subject: str = Field(default="", max_length=120)
    message: str = Field(..., min_length=1, max_length=2000)
    brand_name: str = Field(default="", max_length=80)


class OrderFeedbackNotifyPayload(BaseModel):
    to_email: str = Field(..., min_length=3, max_length=254)
    order_id: str = Field(..., min_length=1, max_length=64)
    customer_name: str = Field(default="", max_length=64)
    comment: str = Field(default="", max_length=1000)
    tags: list[str] = Field(default_factory=list, max_length=16)
    brand_name: str = Field(default="", max_length=80)
    admin_url: str = Field(default="", max_length=512)
