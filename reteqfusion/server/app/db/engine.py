from __future__ import annotations

import logging

from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy import text

from app.config import settings

log = logging.getLogger(__name__)

engine: AsyncEngine = create_async_engine(
    settings.db_url,
    pool_size=settings.DB_POOL_SIZE,
    max_overflow=settings.DB_POOL_MAX_OVERFLOW,
    pool_pre_ping=True,        # detect stale connections before use
    pool_recycle=3600,         # recycle connections every hour
    echo=settings.DEBUG,
)

AsyncSessionFactory: async_sessionmaker[AsyncSession] = async_sessionmaker(
    bind=engine,
    expire_on_commit=False,
    autocommit=False,
    autoflush=False,
)


async def init_db() -> None:
    """
    Verify DB connectivity. Tables are created by timescaledb/init.sql on first run.
    Continuous aggregates and policies are also handled there.
    """
    async with engine.connect() as conn:
        await conn.execute(text("SELECT 1"))
    log.info("Database connection verified.")


async def close_db() -> None:
    await engine.dispose()
    log.info("Database pool closed.")
