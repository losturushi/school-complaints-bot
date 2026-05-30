from __future__ import annotations

import secrets
import string
import html

from aiogram import Bot, Router
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import BotCommand, BotCommandScopeChat, CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from school_bot.config import get_settings
from school_bot.database.models import AccessKey, Complaint, ComplaintStatus, User, UserRole
from school_bot.bot.keyboards.menu_kb import (
    kb_admin_menu, kb_student_menu, kb_worker_menu,
    menu_text_admin, menu_text_student, menu_text_worker,
)

router = Router(name="auth")


class AuthStates(StatesGroup):
    WaitingForKey = State()


# ── helpers ────────────────────────────────────────────────────────

def _normalize_key(text: str) -> str:
    return text.strip().upper()


def _format_role(role: UserRole) -> str:
    if role == UserRole.student:
        return "ученик"
    if role == UserRole.worker:
        return "сотрудник"
    if role == UserRole.admin:
        return "администратор"
    return role.value


def _generate_access_key() -> str:
    alphabet = string.ascii_uppercase + string.digits
    parts = ["".join(secrets.choice(alphabet) for _ in range(4)) for _ in range(3)]
    return "-".join(parts)


def _keygen_markup() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🏠 В меню", callback_data="mn:home")],
    ])


async def _edit_keygen_screen(
    message: Message,
    state: FSMContext,
    text: str,
    *,
    parse_mode: str | None = None,
) -> bool:
    data = await state.get_data()
    chat_id = data.get("keygen_prompt_chat_id")
    message_id = data.get("keygen_prompt_message_id")
    if chat_id is None or message_id is None:
        return False

    try:
        await message.bot.edit_message_text(
            chat_id=int(chat_id),
            message_id=int(message_id),
            text=text,
            reply_markup=_keygen_markup(),
            parse_mode=parse_mode,
        )
        return True
    except Exception:
        return False


async def _show_keygen_result(
    message: Message,
    state: FSMContext,
    text: str,
    *,
    parse_mode: str | None = None,
) -> None:
    if await _edit_keygen_screen(message, state, text, parse_mode=parse_mode):
        try:
            await message.delete()
        except Exception:
            pass
        return
    await message.answer(text, reply_markup=_keygen_markup(), parse_mode=parse_mode)


async def set_user_commands(bot: Bot, telegram_id: int, role: UserRole) -> None:
    commands = [BotCommand(command="start", description="Главное меню")]
    await bot.set_my_commands(commands, scope=BotCommandScopeChat(chat_id=telegram_id))


async def _get_worker_active_count(session, user_id: int) -> int:
    return int(await session.scalar(
        select(func.count(Complaint.id)).where(
            Complaint.worker_id == user_id,
            Complaint.status == ComplaintStatus.pending,
        )
    ) or 0)


async def send_main_menu(target, user, session=None) -> None:
    """Send the role-based main menu.

    target: Message or CallbackQuery.message
    """
    if user.role == UserRole.student:
        text = menu_text_student(user.full_name, user.class_name)
        markup = kb_student_menu()
    elif user.role == UserRole.worker:
        active = 0
        if session:
            active = await _get_worker_active_count(session, user.id)
        else:
            from school_bot.database.session import SessionMaker
            async with SessionMaker() as s:
                active = await _get_worker_active_count(s, user.id)
        text = menu_text_worker(user.full_name)
        markup = kb_worker_menu(active)
    else:
        text = menu_text_admin(user.full_name)
        settings = get_settings()
        markup = kb_admin_menu(
            is_super_admin=settings.super_admin_id is not None and user.telegram_id == settings.super_admin_id
        )

    await target.answer(text, reply_markup=markup, parse_mode="HTML")


async def edit_main_menu(message, user, session=None) -> None:
    """Edit the current message to show the role-based main menu."""
    if user.role == UserRole.student:
        text = menu_text_student(user.full_name, user.class_name)
        markup = kb_student_menu()
    elif user.role == UserRole.worker:
        active = 0
        if session:
            active = await _get_worker_active_count(session, user.id)
        else:
            from school_bot.database.session import SessionMaker
            async with SessionMaker() as s:
                active = await _get_worker_active_count(s, user.id)
        text = menu_text_worker(user.full_name)
        markup = kb_worker_menu(active)
    else:
        text = menu_text_admin(user.full_name)
        settings = get_settings()
        markup = kb_admin_menu(
            is_super_admin=settings.super_admin_id is not None and user.telegram_id == settings.super_admin_id
        )

    try:
        await message.edit_text(text, reply_markup=markup, parse_mode="HTML")
    except Exception:
        await message.answer(text, reply_markup=markup, parse_mode="HTML")


# ── QR deep-link parsing ──────────────────────────────────────────

def _parse_qr_payload(payload: str | None) -> tuple[int, str] | None:
    if not payload:
        return None
    payload = payload.strip()
    if not payload.startswith("qr_floor"):
        return None
    rest = payload.removeprefix("qr_floor")
    if "_" not in rest:
        return None
    floor_s, location_code = rest.split("_", maxsplit=1)
    if not floor_s.isdigit():
        return None
    floor = int(floor_s)
    if floor < 1 or not location_code:
        return None
    return floor, location_code


def _extract_start_payload(message: Message) -> str | None:
    text = (message.text or "").strip()
    parts = text.split(maxsplit=1)
    if len(parts) <= 1:
        return None
    return parts[1].strip() or None


# ── /start ─────────────────────────────────────────────────────────

@router.message(CommandStart())
async def cmd_start(message: Message, state: FSMContext) -> None:
    if message.from_user is None:
        return

    from school_bot.database.session import SessionMaker

    telegram_id = message.from_user.id
    start_payload = _extract_start_payload(message)
    qr = _parse_qr_payload(start_payload)

    async with SessionMaker() as session:
        user = await session.scalar(select(User).where(User.telegram_id == telegram_id))
        if user is not None and user.username != message.from_user.username:
            user.username = message.from_user.username
            await session.commit()

        # Авторегистрация супер-админа без ключа
        if user is None:
            settings = get_settings()
            if settings.super_admin_id is not None and telegram_id == settings.super_admin_id:
                full_name = message.from_user.full_name or "Super Admin"
                user = User(
                    telegram_id=telegram_id,
                    username=message.from_user.username,
                    full_name=full_name,
                    role=UserRole.admin,
                    class_name=None,
                    access_key="SUPER_ADMIN",
                )
                session.add(user)
                await session.commit()
                await set_user_commands(message.bot, telegram_id, user.role)
                await message.answer(f"👑 Вы зарегистрированы как Super Admin.")
                await send_main_menu(message, user)
                return

    if user is not None:
        await state.clear()
        await set_user_commands(message.bot, telegram_id, user.role)
        await send_main_menu(message, user)
        if qr and user.role == UserRole.student:
            from school_bot.bot.handlers.student import start_qr_flow
            floor, location_code = qr
            await start_qr_flow(message, state, user, floor=floor, location_code=location_code)
        return

    if qr:
        await state.update_data(post_auth_qr=qr)

    await state.set_state(AuthStates.WaitingForKey)
    await message.answer("👋 Добро пожаловать!\n\nВведите ваш персональный ключ доступа.")


# ── key input ──────────────────────────────────────────────────────

@router.message(AuthStates.WaitingForKey)
async def waiting_for_key(message: Message, state: FSMContext) -> None:
    if message.from_user is None:
        return

    key_text = message.text or ""
    key = _normalize_key(key_text)
    if not key:
        await message.answer("Введите ключ доступа текстом.")
        return

    from school_bot.database.session import SessionMaker

    telegram_id = message.from_user.id

    async with SessionMaker() as session:
        access_key = await session.scalar(
            select(AccessKey).where(AccessKey.key == key).with_for_update()
        )
        if access_key is None:
            await message.answer("❌ Ключ недействителен.")
            return

        if access_key.is_used:
            await message.answer("Этот ключ уже используется. Обратитесь к администратору.")
            return

        user = User(
            telegram_id=telegram_id,
            username=message.from_user.username,
            full_name=access_key.full_name,
            role=access_key.role,
            class_name=access_key.class_name,
            access_key=access_key.key,
        )

        access_key.is_used = True
        access_key.used_by_telegram_id = telegram_id

        session.add(user)
        try:
            await session.commit()
        except IntegrityError:
            await session.rollback()
            await message.answer("Не удалось привязать ключ. Попробуйте ещё раз.")
            return

    data = await state.get_data()
    qr = data.get("post_auth_qr")

    await state.clear()
    await set_user_commands(message.bot, telegram_id, user.role)

    role = _format_role(user.role)
    cls = f" ({user.class_name})" if user.class_name else ""
    await message.answer(f"✅ Добро пожаловать, {user.full_name}!\nРоль: {role}{cls}")
    await send_main_menu(message, user)

    if qr and user.role == UserRole.student:
        from school_bot.bot.handlers.student import start_qr_flow
        floor, location_code = qr
        await start_qr_flow(message, state, user, floor=int(floor), location_code=str(location_code))


# ── mn:home callback ──────────────────────────────────────────────

@router.callback_query(lambda c: c.data == "mn:home")
async def cb_menu_home(call: CallbackQuery, user: User, state: FSMContext) -> None:
    await state.clear()
    if call.message:
        await edit_main_menu(call.message, user)
    await call.answer()


# ── noop (for pagination counter) ─────────────────────────────────

@router.callback_query(lambda c: c.data == "noop")
async def cb_noop(call: CallbackQuery) -> None:
    await call.answer()


# ── /help ──────────────────────────────────────────────────────────

@router.message(Command("help"))
async def cmd_help(message: Message, user: User) -> None:
    await send_main_menu(message, user)


# ── /generate_keys (admin text command) ────────────────────────────

@router.message(Command("generate_keys"))
async def cmd_generate_keys(message: Message, state: FSMContext) -> None:
    if message.from_user is None:
        return

    settings = get_settings()
    if settings.super_admin_id is None or message.from_user.id != settings.super_admin_id:
        await message.answer("Недостаточно прав.")
        return

    lines = (message.text or "").splitlines()
    payload = [ln.strip() for ln in lines[1:] if ln.strip()]
    if not payload:
        await _show_keygen_result(
            message,
            state,
            "Формат:\n"
            "/generate_keys\n"
            "student|9А|Иванов Иван Иванович\n"
            "worker|null|Сидоров Пётр Алексеевич\n"
            "admin|null|Директорова Анна Петровна",
        )
        return

    from school_bot.database.session import SessionMaker

    created: list[tuple[str, str]] = []

    async with SessionMaker() as session:
        for ln in payload:
            parts = [p.strip() for p in ln.split("|", maxsplit=2)]
            if len(parts) != 3:
                continue

            role_raw, class_raw, full_name = parts
            try:
                role = UserRole(role_raw)
            except ValueError:
                continue

            class_name = None if class_raw.lower() == "null" else class_raw

            for _ in range(20):
                k = _generate_access_key()
                exists = await session.scalar(select(AccessKey.id).where(AccessKey.key == k))
                if exists is None:
                    key_value = k
                    break
            else:
                raise RuntimeError("Не удалось сгенерировать уникальный ключ")

            ak = AccessKey(
                key=key_value,
                role=role,
                class_name=class_name,
                full_name=full_name,
            )
            session.add(ak)
            created.append((full_name, key_value))

        await session.commit()

    if not created:
        await _show_keygen_result(message, state, "Не удалось создать ключи. Проверьте формат строк.")
        return

    text = "🔑 <b>Ключи созданы</b>\n\n" + "\n".join(
        [f"{html.escape(fio)} — <code>{k}</code>" for fio, k in created]
    )
    await _show_keygen_result(message, state, text, parse_mode="HTML")
