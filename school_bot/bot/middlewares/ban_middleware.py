from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Awaitable, Callable, Dict

from aiogram import BaseMiddleware
from aiogram.types import Message
from sqlalchemy import select

from school_bot.database.models import User


def _format_until(dt: datetime | None) -> str:
    if dt is None:
        return "навсегда"
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


class BanMiddleware(BaseMiddleware):
    async def __call__(
        self,
        handler: Callable[[Message, Dict[str, Any]], Awaitable[Any]],
        event: Message,
        data: Dict[str, Any],
    ) -> Any:
        if event.from_user is None:
            return await handler(event, data)

        from school_bot.database.session import SessionMaker

        async with SessionMaker() as session:
            user = await session.scalar(select(User).where(User.telegram_id == event.from_user.id))

        if user is None:
            return await handler(event, data)

        now = datetime.now(timezone.utc)
        block_until = user.block_until
        if block_until is not None and block_until.tzinfo is None:
            block_until = block_until.replace(tzinfo=timezone.utc)
        if user.is_blocked or (block_until is not None and block_until > now):
            until = block_until if block_until and block_until > now else None
            msg = f"Вы заблокированы до: {_format_until(until)}"
            if hasattr(event, "message") and event.message is not None:
                await event.answer(msg, show_alert=True)
            else:
                await event.answer(msg)
            return None

        data["user"] = user
        return await handler(event, data)

