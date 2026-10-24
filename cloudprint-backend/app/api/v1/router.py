"""
CloudPrint Backend — API v1 路由聚合器
"""

from fastapi import APIRouter

from app.api.v1.slice import router as slice_router
from app.api.v1.printer import router as printer_router
from app.api.v1.orders import router as orders_router
from app.api.v1.printables import router as printables_router

router = APIRouter(prefix="/api/v1")

# 掛載各模組路由
router.include_router(slice_router, tags=["切片試算"])
router.include_router(printer_router, prefix="/printer", tags=["列印機"])
router.include_router(orders_router, prefix="/orders", tags=["訂單"])
router.include_router(printables_router, prefix="/printables", tags=["Printables 匯入"])

