from __future__ import annotations

from pathlib import Path
from typing import AsyncIterator

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from school_bot.config import get_settings
from school_bot.database.models import Base

# Корень проекта (папка tg_botik) — рядом лежит пакет school_bot.
_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent


def _anchor_sqlite_path(url: str) -> str:
    """Относительный путь к SQLite-файлу привязываем к корню проекта.

    Иначе база создаётся относительно текущей рабочей директории —
    то есть «уезжает» из папки проекта при запуске из другого места.
    """
    prefix = "sqlite+aiosqlite:///"
    if not url.startswith(prefix):
        return url
    db_path = url[len(prefix):]
    # Абсолютный путь (начинается с / или X:\) не трогаем.
    if Path(db_path).is_absolute():
        return url
    return prefix + str(_PROJECT_ROOT / db_path)


settings = get_settings()

engine = create_async_engine(_anchor_sqlite_path(settings.database_url), echo=False, pool_pre_ping=True)
SessionMaker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)


async def get_session() -> AsyncIterator[AsyncSession]:
    async with SessionMaker() as session:
        yield session


async def init_db() -> None:
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
