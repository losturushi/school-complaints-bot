from __future__ import annotations

import asyncio

from aiogram import Bot, Dispatcher
from aiogram.types import BotCommand, BotCommandScopeDefault
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.client.session.aiohttp import AiohttpSession

from school_bot.bot.handlers import router as root_router
from school_bot.bot.middlewares.auth_middleware import AuthMiddleware
from school_bot.bot.middlewares.ban_middleware import BanMiddleware
from school_bot.config import get_settings
from school_bot.database.session import init_db


async def main() -> None:
    settings = get_settings()
    await init_db()
    bot = Bot(
        token=settings.bot_token.get_secret_value(),
        session=AiohttpSession(proxy=settings.proxy_url) if settings.proxy_url else None
    )
    storage = MemoryStorage()
    dp = Dispatcher(storage=storage)

    dp.message.middleware(BanMiddleware())
    dp.message.middleware(AuthMiddleware())
    dp.callback_query.middleware(BanMiddleware())
    dp.callback_query.middleware(AuthMiddleware())

    dp.include_router(root_router)

    await bot.set_my_commands(
        [BotCommand(command="start", description="Главное меню")],
        scope=BotCommandScopeDefault(),
    )

    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())

