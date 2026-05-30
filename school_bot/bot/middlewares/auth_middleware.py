from __future__ import annotations

from typing import Any, Awaitable, Callable, Dict

from aiogram import BaseMiddleware
from aiogram.types import Message
from sqlalchemy import select

from school_bot.database.models import User


def _is_allowed_without_auth(event: Any) -> bool:
    text = getattr(event, "text", None)
    if not text:
        return False
    text = text.strip()
    if not text.startswith("/"):
        return False
    cmd = text.split(maxsplit=1)[0].split("@")[0].lower()
    return cmd in {"/start", "/generate_keys"}


class AuthMiddleware(BaseMiddleware):
    async def __call__(
        self,
        handler: Callable[[Message, Dict[str, Any]], Awaitable[Any]],
        event: Message,
        data: Dict[str, Any],
    ) -> Any:
        if event.from_user is None:
            return await handler(event, data)

        if _is_allowed_without_auth(event):
            return await handler(event, data)

        from aiogram.fsm.context import FSMContext
        from school_bot.bot.handlers.auth import AuthStates

        state: FSMContext | None = data.get("state")
        if state is not None:
            curr = await state.get_state()
            if curr == AuthStates.WaitingForKey.state:
                return await handler(event, data)

        from school_bot.database.session import SessionMaker

        async with SessionMaker() as session:
            user = await session.scalar(select(User).where(User.telegram_id == event.from_user.id))

        if user is None:
            if hasattr(event, "message") and event.message is not None:
                await event.answer("Сначала авторизуйтесь: /start", show_alert=True)
            else:
                await event.answer("Сначала авторизуйтесь: /start")
            return None

        data["user"] = user
        return await handler(event, data)

