"""
CloudPrint SaaS — SQLAlchemy 2 Async Database Engine & Session Management
-------------------------------------------------------------------------
支援 PostgreSQL (postgresql+asyncpg://...) 作為正式環境主資料庫，
以及 SQLite (sqlite+aiosqlite://...) 供本地快速開發與單元測試。
"""

from __future__ import annotations

from collections.abc import AsyncGenerator
from pathlib import Path
import uuid

from sqlalchemy import JSON, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase

from app.config import settings

# PostgreSQL 自動使用 JSONB，SQLite 測試環境自動退回標準 JSON
PortableJSON = JSON().with_variant(JSONB, "postgresql")


def new_uuid() -> str:
    return str(uuid.uuid4())


class Base(DeclarativeBase):
    pass


_engine: AsyncEngine | None = None
_session_factory: async_sessionmaker[AsyncSession] | None = None
_engine_url: str = ""


def _ensure_sqlite_parent_dir(db_url: str) -> None:
    if db_url.startswith("sqlite+aiosqlite:///") and ":memory:" not in db_url:
        raw_path = db_url.removeprefix("sqlite+aiosqlite:///")
        if raw_path:
            Path(raw_path).parent.mkdir(parents=True, exist_ok=True)


def get_engine(database_url: str | None = None) -> AsyncEngine:
    global _engine, _session_factory, _engine_url
    target_url = (database_url or settings.database_url or "").strip()
    if not target_url:
        raise RuntimeError("尚未設定 DATABASE_URL")

    if _engine is not None and _engine_url == target_url:
        return _engine

    _ensure_sqlite_parent_dir(target_url)
    kwargs: dict = {
        "echo": False,
        "pool_pre_ping": True,
    }
    if target_url.startswith("postgresql+"):
        kwargs["pool_size"] = 10
        kwargs["max_overflow"] = 20

    _engine = create_async_engine(target_url, **kwargs)
    _session_factory = async_sessionmaker(
        bind=_engine,
        class_=AsyncSession,
        expire_on_commit=False,
        autoflush=False,
    )
    _engine_url = target_url
    return _engine


def get_session_factory(database_url: str | None = None) -> async_sessionmaker[AsyncSession]:
    get_engine(database_url)
    assert _session_factory is not None
    return _session_factory


async def reset_engine() -> None:
    """關閉既有連線池並重置單例（供測試或動態切換 DATABASE_URL 使用）。"""
    global _engine, _session_factory, _engine_url
    if _engine is not None:
        await _engine.dispose()
    _engine = None
    _session_factory = None
    _engine_url = ""


async def init_db(database_url: str | None = None) -> None:
    """確保資料表已建立（開發／SQLite 測試快速啟動；正式機建議搭配 Alembic migration）。"""
    from app.db import models  # noqa: F401  確保所有 ORM Model 已註冊至 Base.metadata

    engine = get_engine(database_url)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        # 既有機台若已建立早期 users 表，冪等補齊 Google Auth 欄位並放寬 password_hash
        if conn.dialect.name == "postgresql":
            await conn.execute(text("ALTER TABLE users ADD COLUMN IF NOT EXISTS google_sub VARCHAR(64)"))
            await conn.execute(text("ALTER TABLE users ADD COLUMN IF NOT EXISTS avatar_url VARCHAR(512) NOT NULL DEFAULT ''"))
            await conn.execute(text("ALTER TABLE users ALTER COLUMN password_hash DROP NOT NULL"))
            await conn.execute(text("CREATE UNIQUE INDEX IF NOT EXISTS ix_users_google_sub ON users (google_sub)"))


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    factory = get_session_factory()
    async with factory() as session:
        yield session
