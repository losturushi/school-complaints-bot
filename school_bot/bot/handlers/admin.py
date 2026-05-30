from __future__ import annotations

import html as html_mod
from datetime import datetime, timedelta, timezone

from aiogram import Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import BotCommandScopeChat, BufferedInputFile, CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError

from school_bot.config import get_settings
from school_bot.database.models import AccessKey, Complaint, ComplaintStatus, RegisteredFloor, RegisteredPlace, RegisteredProblem, User, UserRole
from school_bot.bot.keyboards.admin_kb import (
    StatsAction, StatsNav, UsersAction, UsersNav,
    kb_class_list, kb_dashboard_period, kb_delete_confirm,
    kb_place_delete_confirm, kb_place_delete_picker,
    kb_problem_editor, kb_problem_floors, kb_problem_places,
    kb_qr_floors, kb_qr_locations,
    kb_stats_back, kb_stats_class_picker, kb_stats_root,
    kb_stats_student_list, kb_stats_worker_list,
    kb_student_class_list, kb_ban_duration, kb_user_card, kb_user_list, kb_users_root,
)
from school_bot.bot.keyboards.student_kb import CUSTOM_LOCATION_PROBLEMS, build_registered_place_code, parse_registered_place_code

router = Router(name="admin")


class AdminStates(StatesGroup):
    WaitingForFloorNumber = State()
    WaitingForPlaceTitle = State()
    WaitingForPlaceFloor = State()
    WaitingForProblemTitle = State()


def _is_super_admin(telegram_id: int) -> bool:
    settings = get_settings()
    return settings.super_admin_id is not None and telegram_id == settings.super_admin_id


def _ensure_admin(user: User) -> bool:
    return user.role == UserRole.admin


def _can_use_users(user: User) -> bool:
    return user.role in (UserRole.admin, UserRole.worker)


def _can_ban_students(user: User) -> bool:
    return user.role in (UserRole.admin, UserRole.worker)


def _active_block_until(user: User) -> datetime | None:
    block_until = user.block_until
    if block_until is not None and block_until.tzinfo is None:
        block_until = block_until.replace(tzinfo=timezone.utc)
    return block_until


def _is_user_banned(user: User) -> bool:
    block_until = _active_block_until(user)
    return user.is_blocked or (block_until is not None and block_until > datetime.now(timezone.utc))


def _format_ban_status(user: User) -> str:
    block_until = _active_block_until(user)
    if user.is_blocked:
        return "навсегда 🔴"
    if block_until is not None and block_until > datetime.now(timezone.utc):
        return f"до {block_until.strftime('%d.%m.%Y %H:%M')} 🟡"
    if block_until is not None:
        return "нет (срок истёк)"
    return "нет"


def _format_ban_result(duration: str, block_until: datetime | None) -> str:
    if duration == "unban":
        return "Бан снят."
    if duration == "forever":
        return "Ученик забанен навсегда."
    if block_until is None:
        return "Бан обновлён."
    return f"Ученик забанен до {block_until.strftime('%d.%m.%Y %H:%M')}."


def _user_card_content(viewer: User, target: User) -> tuple[str, InlineKeyboardMarkup]:
    role_label = {"student": "🎓 Ученик", "worker": "👷 Работник", "admin": "👑 Админ"}.get(target.role.value, target.role.value)
    username_line = f"\n📱 @{html_mod.escape(target.username)}" if target.username else ""
    class_line = f"\n🏫 Класс: {html_mod.escape(target.class_name)}" if target.class_name else ""
    created = target.created_at
    if created and created.tzinfo is None:
        created = created.replace(tzinfo=timezone.utc)
    date_line = f"\n📅 Регистрация: {created.strftime('%d.%m.%Y')}" if created else ""
    ban_line = f"\n🚫 Бан: {_format_ban_status(target)}" if target.role == UserRole.student else ""

    text = f"👤 <b>{html_mod.escape(target.full_name)}</b>{username_line}\n\n{role_label}{class_line}{date_line}{ban_line}"

    stats_cb: str | None = None
    if _ensure_admin(viewer):
        if target.role == UserRole.worker:
            stats_cb = StatsAction(nav=StatsNav.show_worker, payload=str(target.id)).pack()
        elif target.role == UserRole.student:
            stats_cb = StatsAction(nav=StatsNav.show_student, payload=str(target.id)).pack()
        else:
            stats_cb = StatsAction(nav=StatsNav.root).pack()

    if target.role == UserRole.worker:
        back_cb = UsersAction(nav=UsersNav.workers).pack()
    elif target.role == UserRole.student:
        back_cb = UsersAction(nav=UsersNav.class_list, payload=target.class_name or "").pack()
    else:
        back_cb = UsersAction(nav=UsersNav.admins).pack()

    markup = kb_user_card(
        target.id,
        stats_cb,
        back_cb,
        can_delete=_ensure_admin(viewer),
        can_ban=target.role == UserRole.student and _can_ban_students(viewer),
        is_banned=_is_user_banned(target),
    )
    return text, markup


async def _get_registered_place_buttons(session, floor: int) -> list[tuple[str, str]]:
    rows = (
        await session.execute(
            select(RegisteredPlace.id, RegisteredPlace.title)
            .where(RegisteredPlace.floor == floor)
            .order_by(RegisteredPlace.title)
        )
    ).all()
    return [(build_registered_place_code(place_id), title) for place_id, title in rows]


async def _get_registered_floors(session) -> list[int]:
    return list(
        await session.scalars(
            select(RegisteredFloor.floor).order_by(RegisteredFloor.floor)
        )
    )


def _next_floor(current_floor: int, floors: list[int]) -> int:
    if not floors:
        return current_floor
    if current_floor not in floors:
        return floors[0]
    idx = floors.index(current_floor)
    return floors[(idx + 1) % len(floors)]


async def _edit_place_delete_picker(message: Message, floor: int, session, floors: list[int]) -> None:
    places = (
        await session.execute(
            select(RegisteredPlace.id, RegisteredPlace.title)
            .where(RegisteredPlace.floor == floor)
            .order_by(RegisteredPlace.title)
        )
    ).all()
    next_floor = _next_floor(floor, floors)
    if places:
        text = f"🗑 <b>Удаление места — {floor} этаж</b>\n\nВыберите место для удаления:"
    else:
        text = (
            f"🗑 <b>Удаление места — {floor} этаж</b>\n\n"
            "На этом этаже нет зарегистрированных мест.\n"
            "Используйте нижнюю кнопку для переключения этажа."
        )
    await message.edit_text(
        text,
        reply_markup=kb_place_delete_picker(floor, [(pid, title) for pid, title in places], next_floor),
        parse_mode="HTML",
    )


async def _get_registered_places(session, floor: int) -> list[tuple[int, str]]:
    return (
        await session.execute(
            select(RegisteredPlace.id, RegisteredPlace.title)
            .where(RegisteredPlace.floor == floor)
            .order_by(RegisteredPlace.title)
        )
    ).all()


async def _remember_place_registration_message(state: FSMContext, message: Message) -> None:
    await state.update_data(
        place_prompt_chat_id=message.chat.id,
        place_prompt_message_id=message.message_id,
    )


async def _edit_place_registration_message(
    message: Message,
    state: FSMContext,
    text: str,
    *,
    reply_markup: InlineKeyboardMarkup | None = None,
    parse_mode: str | None = None,
) -> None:
    data = await state.get_data()
    chat_id = data.get("place_prompt_chat_id")
    message_id = data.get("place_prompt_message_id")

    if chat_id is not None and message_id is not None:
        try:
            await message.bot.edit_message_text(
                chat_id=int(chat_id),
                message_id=int(message_id),
                text=text,
                reply_markup=reply_markup,
                parse_mode=parse_mode,
            )
            return
        except Exception:
            pass

    prompt = await message.answer(text, reply_markup=reply_markup, parse_mode=parse_mode)
    await _remember_place_registration_message(state, prompt)


async def _delete_user_input(message: Message) -> None:
    try:
        await message.delete()
    except Exception:
        pass


def _place_registration_done_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🏠 В меню", callback_data="mn:home")],
    ])


# ═══════════════════════════════════════════════════════════════════
# /delete_user @username  (text shortcut)
# ═══════════════════════════════════════════════════════════════════

@router.message(Command("delete_user"))
async def cmd_delete_user(message: Message) -> None:
    if message.from_user is None:
        return
    if not _is_super_admin(message.from_user.id):
        await message.answer("Недостаточно прав.")
        return

    parts = (message.text or "").split(maxsplit=1)
    if len(parts) < 2 or not parts[1].strip():
        await message.answer("Формат: /delete_user @username")
        return

    raw = parts[1].strip().lstrip("@")
    if not raw:
        await message.answer("Укажите username.")
        return

    from school_bot.database.session import SessionMaker
    async with SessionMaker() as session:
        user = await session.scalar(select(User).where(User.username == raw).with_for_update())
        if user is None:
            await message.answer(f"Пользователь @{raw} не найден.")
            return
        telegram_id = user.telegram_id
        access_key = await session.scalar(select(AccessKey).where(AccessKey.key == user.access_key).with_for_update())
        if access_key is not None:
            access_key.is_used = False
            access_key.used_by_telegram_id = None
        user_name = user.full_name
        await session.delete(user)
        await session.commit()

    try:
        await message.bot.delete_my_commands(scope=BotCommandScopeChat(chat_id=telegram_id))
    except Exception:
        pass
    await message.answer(f"✅ {user_name} (@{raw}) удалён. Ключ свободен.")


# ═══════════════════════════════════════════════════════════════════
# /dashboard (text shortcut)
# ═══════════════════════════════════════════════════════════════════

@router.message(Command("dashboard"))
async def cmd_dashboard(message: Message, user: User) -> None:
    if not _ensure_admin(user) and user.role != UserRole.worker:
        await message.answer("Недоступно.")
        return
    parts = (message.text or "").split(maxsplit=1)
    raw_period = parts[1].strip().lower() if len(parts) > 1 else "week"
    period_map = {"week": "week", "неделя": "week", "month": "month", "месяц": "month", "year": "year", "год": "year"}
    period = period_map.get(raw_period, "week")
    await _generate_and_send_dashboard(message, period)


async def _generate_and_send_dashboard(target, period: str) -> None:
    """target: Message (to answer with photo)."""
    wait_msg = await target.answer("⏳ Генерирую дашборд...")
    from school_bot.bot.utils.dashboard import generate_dashboard_png
    from school_bot.database.session import SessionMaker
    async with SessionMaker() as session:
        png_bytes = await generate_dashboard_png(session, period)
    await target.answer_photo(photo=BufferedInputFile(png_bytes, filename="dashboard.png"))
    try:
        await wait_msg.delete()
    except Exception:
        pass


# ═══════════════════════════════════════════════════════════════════
# Admin menu callbacks
# ═══════════════════════════════════════════════════════════════════

# ── Dashboard period picker ───────────────────────────────────────

@router.callback_query(lambda c: c.data == "adm:dash")
async def cb_dash_picker(call: CallbackQuery, user: User) -> None:
    if not _ensure_admin(user):
        await call.answer("Недоступно.", show_alert=True)
        return
    await call.answer()
    if call.message:
        await call.message.edit_text(
            "📈 <b>Дашборд</b>\n\nВыберите период:",
            reply_markup=kb_dashboard_period(),
            parse_mode="HTML",
        )


@router.callback_query(lambda c: (c.data or "").startswith("adm:dash:"))
async def cb_dash_generate(call: CallbackQuery, user: User) -> None:
    if not _ensure_admin(user):
        await call.answer("Недоступно.", show_alert=True)
        return
    period = call.data.split(":", maxsplit=2)[2]
    await call.answer()

    if call.message:
        try:
            await call.message.edit_text("⏳ Генерирую дашборд...")
        except Exception:
            pass

    from school_bot.bot.utils.dashboard import generate_dashboard_png
    from school_bot.database.session import SessionMaker
    async with SessionMaker() as session:
        png_bytes = await generate_dashboard_png(session, period)

    if call.message:
        await call.message.answer_photo(photo=BufferedInputFile(png_bytes, filename="dashboard.png"))
        # restore menu
        from school_bot.bot.handlers.auth import edit_main_menu
        await edit_main_menu(call.message, user)


# ── QR-code generation ────────────────────────────────────────────

@router.callback_query(lambda c: c.data == "adm:qr")
async def cb_qr_floors(call: CallbackQuery, user: User) -> None:
    if not _ensure_admin(user):
        await call.answer("Недоступно.", show_alert=True)
        return
    from school_bot.database.session import SessionMaker
    async with SessionMaker() as session:
        floors = await _get_registered_floors(session)
    await call.answer()
    if call.message:
        if not floors:
            await call.message.edit_text("📱 Нет зарегистрированных этажей.")
            return
        await call.message.edit_text(
            "📱 <b>QR-коды</b>\n\nВыберите этаж:",
            reply_markup=kb_qr_floors(floors),
            parse_mode="HTML",
        )


@router.callback_query(lambda c: (c.data or "").startswith("adm:qr:") and c.data.count(":") == 2)
async def cb_qr_locations(call: CallbackQuery, user: User) -> None:
    if not _ensure_admin(user):
        await call.answer("Недоступно.", show_alert=True)
        return
    floor = int(call.data.split(":")[2])
    from school_bot.database.session import SessionMaker
    async with SessionMaker() as session:
        floors = await _get_registered_floors(session)
        if floor not in floors:
            await call.answer("Этаж не зарегистрирован.", show_alert=True)
            return
        extra_locations = await _get_registered_place_buttons(session, floor)
    await call.answer()
    if call.message:
        await call.message.edit_text(
            f"📱 <b>QR-коды — {floor} этаж</b>\n\nВыберите место:",
            reply_markup=kb_qr_locations(floor, extra_locations=extra_locations),
            parse_mode="HTML",
        )


@router.callback_query(lambda c: (c.data or "").startswith("adm:qr:") and c.data.count(":") == 3)
async def cb_qr_generate(call: CallbackQuery, user: User) -> None:
    if not _ensure_admin(user):
        await call.answer("Недоступно.", show_alert=True)
        return
    parts = call.data.split(":")
    floor = int(parts[2])
    location_code = parts[3]
    from school_bot.database.session import SessionMaker
    async with SessionMaker() as session:
        floors = await _get_registered_floors(session)
    if floor not in floors:
        await call.answer("Этаж не зарегистрирован.", show_alert=True)
        return

    from school_bot.bot.utils.qr_generator import generate_qr
    from school_bot.bot.keyboards.student_kb import resolve_location_title

    location_title = resolve_location_title(floor, location_code)
    if location_title is None:
        place_id = parse_registered_place_code(location_code)
        if place_id is not None:
            from school_bot.database.session import SessionMaker
            async with SessionMaker() as session:
                location_title = await session.scalar(
                    select(RegisteredPlace.title).where(
                        RegisteredPlace.id == place_id,
                        RegisteredPlace.floor == floor,
                    )
                )
    if location_title is None:
        location_title = location_code

    try:
        qr_bytes = generate_qr(floor, location_code)
    except RuntimeError as e:
        await call.answer(str(e), show_alert=True)
        return

    await call.answer()
    if call.message:
        await call.message.answer_photo(
            photo=BufferedInputFile(qr_bytes, filename=f"qr_{floor}_{location_code}.png"),
            caption=f"📱 QR: {floor} этаж → {location_title}",
        )
        # go back to floor picker
        await call.message.edit_text(
            "📱 <b>QR-коды</b>\n\nВыберите этаж:",
            reply_markup=kb_qr_floors(floors),
            parse_mode="HTML",
        )


@router.callback_query(lambda c: c.data == "adm:floor:new")
async def cb_floor_registration_start(call: CallbackQuery, user: User, state: FSMContext) -> None:
    if call.from_user is None:
        await call.answer("Не удалось определить пользователя.", show_alert=True)
        return
    if not _is_super_admin(call.from_user.id):
        await call.answer("Только super admin может регистрировать этажи.", show_alert=True)
        return
    if user.role != UserRole.admin:
        await call.answer("Функция доступна только в панели администратора.", show_alert=True)
        return
    await call.answer()
    if call.message:
        await state.clear()
        await state.set_state(AdminStates.WaitingForFloorNumber)
        await _remember_place_registration_message(state, call.message)
        await _edit_place_registration_message(
            call.message,
            state,
            "🏢 <b>Регистрация этажа</b>\n\nВведите номер этажа.",
            parse_mode="HTML",
        )


@router.message(AdminStates.WaitingForFloorNumber)
async def msg_floor_registration_finish(message: Message, user: User, state: FSMContext) -> None:
    if message.from_user is None:
        await state.clear()
        return
    if not _is_super_admin(message.from_user.id):
        await state.clear()
        await message.answer("Недостаточно прав.")
        return
    if user.role != UserRole.admin:
        await state.clear()
        await message.answer("Функция доступна только в панели администратора.")
        return

    floor_raw = (message.text or "").strip()
    if not floor_raw.isdigit():
        await _delete_user_input(message)
        await _edit_place_registration_message(
            message,
            state,
            "🏢 <b>Регистрация этажа</b>\n\nВведите номер этажа числом.",
            parse_mode="HTML",
        )
        return
    floor = int(floor_raw)
    if floor <= 0:
        await _delete_user_input(message)
        await _edit_place_registration_message(
            message,
            state,
            "🏢 <b>Регистрация этажа</b>\n\nЭтаж должен быть больше нуля.",
            parse_mode="HTML",
        )
        return

    from school_bot.database.session import SessionMaker
    async with SessionMaker() as session:
        exists = await session.scalar(
            select(RegisteredFloor.id).where(RegisteredFloor.floor == floor)
        )
        if exists is not None:
            await _delete_user_input(message)
            await _edit_place_registration_message(
                message,
                state,
                f"🏢 <b>Регистрация этажа</b>\n\nЭтаж {floor} уже зарегистрирован. Введите другой номер.",
                parse_mode="HTML",
            )
            return
        session.add(
            RegisteredFloor(
                floor=floor,
                created_by_telegram_id=message.from_user.id,
            )
        )
        try:
            await session.commit()
        except IntegrityError:
            await session.rollback()
            await _delete_user_input(message)
            await _edit_place_registration_message(
                message,
                state,
                "🏢 <b>Регистрация этажа</b>\n\nНе удалось зарегистрировать этаж. Попробуйте ещё раз.",
                parse_mode="HTML",
            )
            return

    await _delete_user_input(message)
    await _edit_place_registration_message(
        message,
        state,
        f"✅ Этаж {floor} зарегистрирован.",
        reply_markup=_place_registration_done_kb(),
    )
    await state.clear()


# ── Key generation instructions ───────────────────────────────────

@router.callback_query(lambda c: c.data == "adm:keys")
async def cb_keys_instructions(call: CallbackQuery, user: User, state: FSMContext) -> None:
    if not _ensure_admin(user):
        await call.answer("Недоступно.", show_alert=True)
        return
    await call.answer()
    from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
    text = (
        "🔑 <b>Генерация ключей</b>\n\n"
        "Отправьте команду в формате:\n\n"
        "<code>/generate_keys\n"
        "student|9А|Иванов Иван Иванович\n"
        "worker|null|Сидоров Пётр Алексеевич\n"
        "admin|null|Директорова Анна Петровна</code>"
    )
    markup = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🏠 В меню", callback_data="mn:home")],
    ])
    if call.message:
        await state.clear()
        await state.update_data(
            keygen_prompt_chat_id=call.message.chat.id,
            keygen_prompt_message_id=call.message.message_id,
        )
        await call.message.edit_text(text, reply_markup=markup, parse_mode="HTML")


@router.callback_query(lambda c: c.data == "adm:place:new")
async def cb_place_registration_start(call: CallbackQuery, user: User, state: FSMContext) -> None:
    if call.from_user is None:
        await call.answer("Не удалось определить пользователя.", show_alert=True)
        return
    if not _is_super_admin(call.from_user.id):
        await call.answer("Только super admin может регистрировать места.", show_alert=True)
        return
    await call.answer()
    if call.message:
        await state.clear()
        await state.set_state(AdminStates.WaitingForPlaceTitle)
        await _remember_place_registration_message(state, call.message)
        await _edit_place_registration_message(
            call.message,
            state,
            "📍 <b>Регистрация нового места</b>\n\nВведите название места текстом.",
            parse_mode="HTML",
        )


@router.callback_query(lambda c: c.data == "adm:place:delete")
async def cb_place_delete_start(call: CallbackQuery, user: User) -> None:
    if call.from_user is None:
        await call.answer("Не удалось определить пользователя.", show_alert=True)
        return
    if not _is_super_admin(call.from_user.id):
        await call.answer("Только super admin может удалять места.", show_alert=True)
        return
    if user.role != UserRole.admin:
        await call.answer("Функция доступна только в панели администратора.", show_alert=True)
        return
    await call.answer()
    if call.message is None:
        return
    from school_bot.database.session import SessionMaker
    async with SessionMaker() as session:
        floors = await _get_registered_floors(session)
        if not floors:
            await call.message.edit_text("🗑 Нет зарегистрированных этажей.")
            return
        await _edit_place_delete_picker(call.message, floors[0], session, floors)


@router.callback_query(lambda c: (c.data or "").startswith("adm:place:delete:floor:"))
async def cb_place_delete_floor(call: CallbackQuery, user: User) -> None:
    if call.from_user is None:
        await call.answer("Не удалось определить пользователя.", show_alert=True)
        return
    if not _is_super_admin(call.from_user.id):
        await call.answer("Недостаточно прав.", show_alert=True)
        return
    if user.role != UserRole.admin:
        await call.answer("Недоступно.", show_alert=True)
        return
    parts = (call.data or "").split(":")
    if len(parts) != 5 or not parts[4].isdigit():
        await call.answer("Некорректный этаж.", show_alert=True)
        return
    floor = int(parts[4])
    await call.answer()
    if call.message is None:
        return
    from school_bot.database.session import SessionMaker
    async with SessionMaker() as session:
        floors = await _get_registered_floors(session)
        if floor not in floors:
            await call.answer("Этаж не зарегистрирован.", show_alert=True)
            return
        await _edit_place_delete_picker(call.message, floor, session, floors)


@router.callback_query(lambda c: (c.data or "").startswith("adm:place:delete:dropfloor:"))
async def cb_place_delete_floor_entry(call: CallbackQuery, user: User) -> None:
    if call.from_user is None:
        await call.answer("Не удалось определить пользователя.", show_alert=True)
        return
    if not _is_super_admin(call.from_user.id):
        await call.answer("Недостаточно прав.", show_alert=True)
        return
    if user.role != UserRole.admin:
        await call.answer("Недоступно.", show_alert=True)
        return
    if call.message is None:
        await call.answer()
        return

    parts = (call.data or "").split(":")
    if len(parts) != 5 or not parts[4].isdigit():
        await call.answer("Некорректный этаж.", show_alert=True)
        return
    floor = int(parts[4])

    from school_bot.database.session import SessionMaker
    async with SessionMaker() as session:
        floors = await _get_registered_floors(session)
        if floor not in floors:
            await call.answer("Этаж не зарегистрирован.", show_alert=True)
            return
        if len(floors) <= 1:
            await call.answer("Нельзя удалить последний этаж.", show_alert=True)
            return

        places_count = int(
            await session.scalar(
                select(func.count(RegisteredPlace.id)).where(RegisteredPlace.floor == floor)
            ) or 0
        )
        if places_count > 0:
            await call.answer("Сначала удалите все места с этого этажа.", show_alert=True)
            return

        floor_row = await session.scalar(
            select(RegisteredFloor).where(RegisteredFloor.floor == floor).with_for_update()
        )
        if floor_row is None:
            await call.answer("Этаж уже удалён.", show_alert=True)
            return

        await session.delete(floor_row)
        await session.commit()

        floors_after = await _get_registered_floors(session)
        if not floors_after:
            await call.message.edit_text("🗑 Нет зарегистрированных этажей.")
            await call.answer("Этаж удалён")
            return
        await call.message.edit_text(
            f"✅ Этаж {floor} удалён.\n\n🗑 <b>Удаление места — {floors_after[0]} этаж</b>\n\n"
            "Выберите место для удаления:",
            reply_markup=kb_place_delete_picker(
                floors_after[0],
                await _get_registered_places(session, floors_after[0]),
                _next_floor(floors_after[0], floors_after),
            ),
            parse_mode="HTML",
        )
    await call.answer("Этаж удалён")


@router.callback_query(lambda c: (c.data or "").startswith("adm:place:delete:pick:"))
async def cb_place_delete_pick(call: CallbackQuery, user: User) -> None:
    if call.from_user is None:
        await call.answer("Не удалось определить пользователя.", show_alert=True)
        return
    if not _is_super_admin(call.from_user.id):
        await call.answer("Недостаточно прав.", show_alert=True)
        return
    if user.role != UserRole.admin:
        await call.answer("Недоступно.", show_alert=True)
        return
    parts = (call.data or "").split(":")
    if len(parts) != 6 or not parts[4].isdigit() or not parts[5].isdigit():
        await call.answer("Некорректные данные.", show_alert=True)
        return
    floor = int(parts[4])
    place_id = int(parts[5])
    if call.message is None:
        await call.answer()
        return

    from school_bot.database.session import SessionMaker
    async with SessionMaker() as session:
        floors = await _get_registered_floors(session)
        if floor not in floors:
            await call.answer("Этаж не зарегистрирован.", show_alert=True)
            return
        place = await session.scalar(
            select(RegisteredPlace).where(RegisteredPlace.id == place_id, RegisteredPlace.floor == floor)
        )
        if place is None:
            await _edit_place_delete_picker(call.message, floor, session, floors)
            await call.answer("Место уже удалено или не найдено.", show_alert=True)
            return
        await call.message.edit_text(
            (
                f"🗑 <b>Подтверждение удаления</b>\n\n"
                f"Этаж: {floor}\n"
                f"Место: <b>{html_mod.escape(place.title)}</b>\n\n"
                "Удалить это место?"
            ),
            reply_markup=kb_place_delete_confirm(floor, place_id),
            parse_mode="HTML",
        )
    await call.answer()


@router.callback_query(lambda c: (c.data or "").startswith("adm:place:delete:confirm:"))
async def cb_place_delete_confirm(call: CallbackQuery, user: User) -> None:
    if call.from_user is None:
        await call.answer("Не удалось определить пользователя.", show_alert=True)
        return
    if not _is_super_admin(call.from_user.id):
        await call.answer("Недостаточно прав.", show_alert=True)
        return
    if user.role != UserRole.admin:
        await call.answer("Недоступно.", show_alert=True)
        return
    parts = (call.data or "").split(":")
    if len(parts) != 6 or not parts[4].isdigit() or not parts[5].isdigit():
        await call.answer("Некорректные данные.", show_alert=True)
        return
    floor = int(parts[4])
    place_id = int(parts[5])
    if call.message is None:
        await call.answer()
        return

    from school_bot.database.session import SessionMaker
    async with SessionMaker() as session:
        floors = await _get_registered_floors(session)
        if floor not in floors:
            await call.answer("Этаж не зарегистрирован.", show_alert=True)
            return
        place = await session.scalar(
            select(RegisteredPlace)
            .where(RegisteredPlace.id == place_id, RegisteredPlace.floor == floor)
            .with_for_update()
        )
        if place is None:
            await _edit_place_delete_picker(call.message, floor, session, floors)
            await call.answer("Место уже удалено или не найдено.", show_alert=True)
            return
        title = place.title
        await session.execute(delete(RegisteredProblem).where(RegisteredProblem.place_id == place_id))
        await session.delete(place)
        await session.commit()
        places_after_delete = await _get_registered_places(session, floor)
        await call.message.edit_text(
            (
                f"✅ Место <b>{html_mod.escape(title)}</b> удалено.\n\n"
                f"🗑 <b>Удаление места — {floor} этаж</b>\n\n"
                "Выберите следующее место для удаления:"
            ),
            reply_markup=kb_place_delete_picker(
                floor,
                [(pid, ptitle) for pid, ptitle in places_after_delete],
                _next_floor(floor, floors),
            ),
            parse_mode="HTML",
        )
    await call.answer("Удалено")


@router.message(AdminStates.WaitingForPlaceTitle)
async def msg_place_registration_title(message: Message, user: User, state: FSMContext) -> None:
    if message.from_user is None:
        await state.clear()
        return
    if not _is_super_admin(message.from_user.id):
        await state.clear()
        await message.answer("Недостаточно прав.")
        return
    if user.role != UserRole.admin:
        await state.clear()
        await message.answer("Функция доступна только в панели администратора.")
        return

    title = (message.text or "").strip()
    if not title:
        await _delete_user_input(message)
        await _edit_place_registration_message(
            message,
            state,
            "📍 <b>Регистрация нового места</b>\n\nНазвание не может быть пустым. Введите название места текстом.",
            parse_mode="HTML",
        )
        return
    if len(title) > 255:
        await _delete_user_input(message)
        await _edit_place_registration_message(
            message,
            state,
            "📍 <b>Регистрация нового места</b>\n\nСлишком длинное название. Максимум 255 символов.",
            parse_mode="HTML",
        )
        return

    from school_bot.database.session import SessionMaker
    async with SessionMaker() as session:
        floors = await _get_registered_floors(session)
    if not floors:
        await _delete_user_input(message)
        await _edit_place_registration_message(
            message,
            state,
            "📍 <b>Регистрация нового места</b>\n\nНет зарегистрированных этажей. Сначала зарегистрируйте этаж.",
            reply_markup=_place_registration_done_kb(),
            parse_mode="HTML",
        )
        await state.clear()
        return

    await _delete_user_input(message)
    await state.update_data(place_title=title)
    await state.set_state(AdminStates.WaitingForPlaceFloor)
    await _edit_place_registration_message(
        message,
        state,
        f"📍 <b>Регистрация нового места</b>\n\n"
        f"Место: <b>{html_mod.escape(title)}</b>\n"
        f"Введите этаж: {'/'.join(map(str, floors))}.",
        parse_mode="HTML",
    )


@router.message(AdminStates.WaitingForPlaceFloor)
async def msg_place_registration_finish(message: Message, user: User, state: FSMContext) -> None:
    if message.from_user is None:
        await state.clear()
        return
    if not _is_super_admin(message.from_user.id):
        await state.clear()
        await message.answer("Недостаточно прав.")
        return
    if user.role != UserRole.admin:
        await state.clear()
        await message.answer("Функция доступна только в панели администратора.")
        return

    floor_raw = (message.text or "").strip()
    if not floor_raw.isdigit():
        await _delete_user_input(message)
        await _edit_place_registration_message(
            message,
            state,
            "📍 <b>Регистрация нового места</b>\n\nВведите номер этажа числом.",
            parse_mode="HTML",
        )
        return
    floor = int(floor_raw)

    data = await state.get_data()
    title = str(data.get("place_title", "")).strip()
    if not title:
        await _delete_user_input(message)
        await _edit_place_registration_message(
            message,
            state,
            "📍 <b>Регистрация нового места</b>\n\nНе удалось получить название места. Начните регистрацию заново.",
            reply_markup=_place_registration_done_kb(),
            parse_mode="HTML",
        )
        await state.clear()
        return

    from school_bot.database.session import SessionMaker

    async with SessionMaker() as session:
        floors = await _get_registered_floors(session)
        if floor not in floors:
            await _delete_user_input(message)
            await _edit_place_registration_message(
                message,
                state,
                f"📍 <b>Регистрация нового места</b>\n\n"
                f"Место: <b>{html_mod.escape(title)}</b>\n"
                f"Недопустимый этаж. Доступно: {'/'.join(map(str, floors))}.",
                parse_mode="HTML",
            )
            return
        exists = await session.scalar(
            select(RegisteredPlace.id).where(
                func.lower(RegisteredPlace.title) == title.lower(),
                RegisteredPlace.floor == floor,
            )
        )
        if exists is not None:
            await _delete_user_input(message)
            await state.update_data(place_title="")
            await state.set_state(AdminStates.WaitingForPlaceTitle)
            await _edit_place_registration_message(
                message,
                state,
                f"📍 <b>Регистрация нового места</b>\n\n"
                f"Место <b>{html_mod.escape(title)}</b> на этаже {floor} уже зарегистрировано.\n"
                "Введите другое название места текстом.",
                parse_mode="HTML",
            )
            return

        place = RegisteredPlace(
            title=title,
            floor=floor,
            created_by_telegram_id=message.from_user.id,
        )
        session.add(place)
        try:
            await session.commit()
        except IntegrityError:
            await session.rollback()
            await _delete_user_input(message)
            await _edit_place_registration_message(
                message,
                state,
                "📍 <b>Регистрация нового места</b>\n\nНе удалось сохранить место. Попробуйте ещё раз.",
                parse_mode="HTML",
            )
            return

    await _delete_user_input(message)
    await _edit_place_registration_message(
        message,
        state,
        f"✅ Место <b>{html_mod.escape(title)}</b> (этаж {floor}) зарегистрировано.",
        reply_markup=_place_registration_done_kb(),
        parse_mode="HTML",
    )
    await state.clear()


# ═══════════════════════════════════════════════════════════════════
# Problem editor (super admin) — customize problems per place
# ═══════════════════════════════════════════════════════════════════

async def _floors_with_places(session) -> list[int]:
    return list(
        await session.scalars(
            select(RegisteredPlace.floor).distinct().order_by(RegisteredPlace.floor)
        )
    )


async def _problem_editor_view(session, floor: int, place_id: int) -> tuple[str, InlineKeyboardMarkup] | None:
    place = await session.get(RegisteredPlace, place_id)
    if place is None or place.floor != floor:
        return None
    custom = (
        await session.execute(
            select(RegisteredProblem.id, RegisteredProblem.title)
            .where(RegisteredProblem.place_id == place_id)
            .order_by(RegisteredProblem.id)
        )
    ).all()
    has_custom = len(custom) > 0
    if has_custom:
        items = [(str(pid), title) for pid, title in custom]
        note = (
            "Свои проблемы. Нажмите 🗑, чтобы удалить.\n"
            "Когда список пуст — ученикам снова показываются стандартные."
        )
    else:
        items = [(opt.code, opt.title) for opt in CUSTOM_LOCATION_PROBLEMS]
        note = (
            "Сейчас показываются стандартные проблемы.\n"
            "Добавьте свою — и стандартные перестанут показываться ученикам."
        )
    text = (
        f"❗ <b>Проблемы места</b>\n\n"
        f"📍 {html_mod.escape(place.title)} ({floor} этаж)\n\n{note}"
    )
    return text, kb_problem_editor(floor, place_id, items, has_custom)


def _problem_super_admin_guard(call: CallbackQuery, user: User) -> str | None:
    """Returns an error message if the caller may not edit problems, else None."""
    if call.from_user is None:
        return "Не удалось определить пользователя."
    if not _is_super_admin(call.from_user.id):
        return "Только super admin может редактировать проблемы."
    if user.role != UserRole.admin:
        return "Функция доступна только в панели администратора."
    return None


@router.callback_query(lambda c: c.data == "adm:prob")
async def cb_problem_root(call: CallbackQuery, user: User) -> None:
    err = _problem_super_admin_guard(call, user)
    if err is not None:
        await call.answer(err, show_alert=True)
        return
    from school_bot.database.session import SessionMaker
    async with SessionMaker() as session:
        floors = await _floors_with_places(session)
    await call.answer()
    if call.message is None:
        return
    if not floors:
        await call.message.edit_text("❗ Нет зарегистрированных мест. Сначала зарегистрируйте место.")
        return
    await call.message.edit_text(
        "❗ <b>Редактирование проблем</b>\n\nВыберите этаж:",
        reply_markup=kb_problem_floors(floors),
        parse_mode="HTML",
    )


@router.callback_query(lambda c: (c.data or "").startswith("adm:prob:floor:"))
async def cb_problem_floor(call: CallbackQuery, user: User) -> None:
    err = _problem_super_admin_guard(call, user)
    if err is not None:
        await call.answer(err, show_alert=True)
        return
    parts = (call.data or "").split(":")
    if len(parts) != 4 or not parts[3].isdigit():
        await call.answer("Некорректный этаж.", show_alert=True)
        return
    floor = int(parts[3])
    from school_bot.database.session import SessionMaker
    async with SessionMaker() as session:
        places = await _get_registered_places(session, floor)
    await call.answer()
    if call.message is None:
        return
    if not places:
        await call.message.edit_text(
            f"❗ <b>{floor} этаж</b>\n\nНа этом этаже нет зарегистрированных мест.",
            reply_markup=kb_problem_places(floor, []),
            parse_mode="HTML",
        )
        return
    await call.message.edit_text(
        f"❗ <b>Проблемы — {floor} этаж</b>\n\nВыберите место:",
        reply_markup=kb_problem_places(floor, [(pid, title) for pid, title in places]),
        parse_mode="HTML",
    )


@router.callback_query(lambda c: (c.data or "").startswith("adm:prob:place:"))
async def cb_problem_place(call: CallbackQuery, user: User) -> None:
    err = _problem_super_admin_guard(call, user)
    if err is not None:
        await call.answer(err, show_alert=True)
        return
    parts = (call.data or "").split(":")
    if len(parts) != 5 or not parts[3].isdigit() or not parts[4].isdigit():
        await call.answer("Некорректные данные.", show_alert=True)
        return
    floor = int(parts[3])
    place_id = int(parts[4])
    from school_bot.database.session import SessionMaker
    async with SessionMaker() as session:
        view = await _problem_editor_view(session, floor, place_id)
    await call.answer()
    if call.message is None:
        return
    if view is None:
        await call.answer("Место не найдено.", show_alert=True)
        return
    text, markup = view
    await call.message.edit_text(text, reply_markup=markup, parse_mode="HTML")


@router.callback_query(lambda c: (c.data or "").startswith("adm:prob:add:"))
async def cb_problem_add(call: CallbackQuery, user: User, state: FSMContext) -> None:
    err = _problem_super_admin_guard(call, user)
    if err is not None:
        await call.answer(err, show_alert=True)
        return
    parts = (call.data or "").split(":")
    if len(parts) != 5 or not parts[3].isdigit() or not parts[4].isdigit():
        await call.answer("Некорректные данные.", show_alert=True)
        return
    floor = int(parts[3])
    place_id = int(parts[4])
    from school_bot.database.session import SessionMaker
    async with SessionMaker() as session:
        place = await session.get(RegisteredPlace, place_id)
        if place is None or place.floor != floor:
            await call.answer("Место не найдено.", show_alert=True)
            return
    await call.answer()
    if call.message is None:
        return
    await state.clear()
    await state.set_state(AdminStates.WaitingForProblemTitle)
    await state.update_data(problem_place_id=place_id, problem_floor=floor)
    await _remember_place_registration_message(state, call.message)
    await _edit_place_registration_message(
        call.message,
        state,
        f"❗ <b>Новая проблема</b>\n\nМесто: <b>{html_mod.escape(place.title)}</b>\n"
        "Введите название проблемы текстом.",
        parse_mode="HTML",
    )


@router.callback_query(lambda c: (c.data or "").startswith("adm:prob:del:"))
async def cb_problem_del(call: CallbackQuery, user: User) -> None:
    err = _problem_super_admin_guard(call, user)
    if err is not None:
        await call.answer(err, show_alert=True)
        return
    parts = (call.data or "").split(":")
    if len(parts) != 6 or not all(p.isdigit() for p in parts[3:6]):
        await call.answer("Некорректные данные.", show_alert=True)
        return
    floor = int(parts[3])
    place_id = int(parts[4])
    problem_id = int(parts[5])
    if call.message is None:
        await call.answer()
        return
    from school_bot.database.session import SessionMaker
    async with SessionMaker() as session:
        problem = await session.get(RegisteredProblem, problem_id)
        if problem is not None and problem.place_id == place_id:
            await session.delete(problem)
            await session.commit()
        view = await _problem_editor_view(session, floor, place_id)
    if view is None:
        await call.answer("Место не найдено.", show_alert=True)
        return
    text, markup = view
    await call.message.edit_text(text, reply_markup=markup, parse_mode="HTML")
    await call.answer("Удалено")


@router.callback_query(lambda c: (c.data or "").startswith("adm:prob:seed:"))
async def cb_problem_seed(call: CallbackQuery, user: User) -> None:
    err = _problem_super_admin_guard(call, user)
    if err is not None:
        await call.answer(err, show_alert=True)
        return
    parts = (call.data or "").split(":")
    if len(parts) != 5 or not parts[3].isdigit() or not parts[4].isdigit():
        await call.answer("Некорректные данные.", show_alert=True)
        return
    floor = int(parts[3])
    place_id = int(parts[4])
    if call.message is None:
        await call.answer()
        return
    from school_bot.database.session import SessionMaker
    async with SessionMaker() as session:
        place = await session.get(RegisteredPlace, place_id)
        if place is None or place.floor != floor:
            await call.answer("Место не найдено.", show_alert=True)
            return
        existing = int(
            await session.scalar(
                select(func.count(RegisteredProblem.id)).where(RegisteredProblem.place_id == place_id)
            ) or 0
        )
        if existing == 0:
            for opt in CUSTOM_LOCATION_PROBLEMS:
                session.add(RegisteredProblem(place_id=place_id, title=opt.title))
            await session.commit()
        view = await _problem_editor_view(session, floor, place_id)
    if view is None:
        await call.answer("Место не найдено.", show_alert=True)
        return
    text, markup = view
    await call.message.edit_text(text, reply_markup=markup, parse_mode="HTML")
    await call.answer("Стандартные скопированы — теперь их можно редактировать")


@router.message(AdminStates.WaitingForProblemTitle)
async def msg_problem_add(message: Message, user: User, state: FSMContext) -> None:
    if message.from_user is None:
        await state.clear()
        return
    if not _is_super_admin(message.from_user.id):
        await state.clear()
        await message.answer("Недостаточно прав.")
        return
    if user.role != UserRole.admin:
        await state.clear()
        await message.answer("Функция доступна только в панели администратора.")
        return

    data = await state.get_data()
    place_id = data.get("problem_place_id")
    floor = data.get("problem_floor")
    if place_id is None or floor is None:
        await state.clear()
        await message.answer("Не удалось определить место. Начните заново.")
        return
    place_id = int(place_id)
    floor = int(floor)

    title = (message.text or "").strip()
    if not title:
        await _delete_user_input(message)
        await _edit_place_registration_message(
            message, state,
            "❗ <b>Новая проблема</b>\n\nНазвание не может быть пустым. Введите текст.",
            parse_mode="HTML",
        )
        return
    if len(title) > 255:
        await _delete_user_input(message)
        await _edit_place_registration_message(
            message, state,
            "❗ <b>Новая проблема</b>\n\nСлишком длинное название. Максимум 255 символов.",
            parse_mode="HTML",
        )
        return

    from school_bot.database.session import SessionMaker
    async with SessionMaker() as session:
        place = await session.get(RegisteredPlace, place_id)
        if place is None or place.floor != floor:
            await state.clear()
            await message.answer("Место не найдено.")
            return
        exists = await session.scalar(
            select(RegisteredProblem.id).where(
                RegisteredProblem.place_id == place_id,
                func.lower(RegisteredProblem.title) == title.lower(),
            )
        )
        if exists is not None:
            await _delete_user_input(message)
            await _edit_place_registration_message(
                message, state,
                f"❗ <b>Новая проблема</b>\n\nПроблема «{html_mod.escape(title)}» уже есть. Введите другую.",
                parse_mode="HTML",
            )
            return
        session.add(RegisteredProblem(place_id=place_id, title=title))
        try:
            await session.commit()
        except IntegrityError:
            await session.rollback()
            await _delete_user_input(message)
            await _edit_place_registration_message(
                message, state,
                "❗ <b>Новая проблема</b>\n\nНе удалось сохранить. Попробуйте ещё раз.",
                parse_mode="HTML",
            )
            return
        view = await _problem_editor_view(session, floor, place_id)

    await _delete_user_input(message)
    prompt_chat_id = data.get("place_prompt_chat_id")
    prompt_message_id = data.get("place_prompt_message_id")
    await state.clear()
    if view is not None and prompt_chat_id is not None and prompt_message_id is not None:
        text, markup = view
        try:
            await message.bot.edit_message_text(
                chat_id=int(prompt_chat_id),
                message_id=int(prompt_message_id),
                text=f"✅ Проблема добавлена.\n\n{text}",
                reply_markup=markup,
                parse_mode="HTML",
            )
            return
        except Exception:
            pass
    await message.answer("✅ Проблема добавлена.")


# ═══════════════════════════════════════════════════════════════════
# /users navigation
# ═══════════════════════════════════════════════════════════════════

async def _users_root_content(session, *, include_staff: bool = True):
    workers_n = int(await session.scalar(select(func.count(User.id)).where(User.role == UserRole.worker)) or 0)
    students_n = int(await session.scalar(select(func.count(User.id)).where(User.role == UserRole.student)) or 0)
    admins_n = int(await session.scalar(select(func.count(User.id)).where(User.role == UserRole.admin)) or 0)
    return "👥 <b>Пользователи</b>\n\nВыберите категорию:", kb_users_root(
        workers_n,
        students_n,
        admins_n,
        include_staff=include_staff,
    )


@router.message(Command("users"))
async def cmd_users(message: Message, user: User) -> None:
    if not _can_use_users(user):
        await message.answer("Недоступно.")
        return
    from school_bot.database.session import SessionMaker
    async with SessionMaker() as session:
        text, markup = await _users_root_content(session, include_staff=_ensure_admin(user))
    await message.answer(text, reply_markup=markup, parse_mode="HTML")


@router.callback_query(UsersAction.filter())
async def cb_users(call: CallbackQuery, callback_data: UsersAction, user: User) -> None:
    if not _can_use_users(user):
        await call.answer("Недоступно.", show_alert=True)
        return

    from school_bot.database.session import SessionMaker
    nav = callback_data.nav
    payload = callback_data.payload

    async with SessionMaker() as session:

        # ── root ──
        if nav == UsersNav.root:
            text, markup = await _users_root_content(session, include_staff=_ensure_admin(user))
            await call.message.edit_text(text, reply_markup=markup, parse_mode="HTML")
            await call.answer()
            return

        # ── workers list ──
        if nav == UsersNav.workers:
            if not _ensure_admin(user):
                await call.answer("Недоступно.", show_alert=True)
                return
            workers = (await session.execute(
                select(User.id, User.full_name).where(User.role == UserRole.worker).order_by(User.full_name)
            )).all()
            if not workers:
                text = "👷 <b>Работники</b>\n\nСписок пуст."
                from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
                markup = InlineKeyboardMarkup(inline_keyboard=[
                    [InlineKeyboardButton(text="🔙 Назад", callback_data=UsersAction(nav=UsersNav.root).pack())],
                ])
            else:
                text = "👷 <b>Работники</b>\n\nВыберите:"
                markup = kb_user_list([(uid, name) for uid, name in workers], UsersNav.root)
            await call.message.edit_text(text, reply_markup=markup, parse_mode="HTML")
            await call.answer()
            return

        # ── admins list ──
        if nav == UsersNav.admins:
            if not _ensure_admin(user):
                await call.answer("Недоступно.", show_alert=True)
                return
            admins = (await session.execute(
                select(User.id, User.full_name).where(User.role == UserRole.admin).order_by(User.full_name)
            )).all()
            if not admins:
                text = "👑 <b>Администраторы</b>\n\nСписок пуст."
                from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
                markup = InlineKeyboardMarkup(inline_keyboard=[
                    [InlineKeyboardButton(text="🔙 Назад", callback_data=UsersAction(nav=UsersNav.root).pack())],
                ])
            else:
                text = "👑 <b>Администраторы</b>\n\nВыберите:"
                markup = kb_user_list([(uid, name) for uid, name in admins], UsersNav.root)
            await call.message.edit_text(text, reply_markup=markup, parse_mode="HTML")
            await call.answer()
            return

        # ── students class picker ──
        if nav == UsersNav.students:
            rows = (await session.execute(
                select(User.class_name, func.count(User.id))
                .where(User.role == UserRole.student, User.class_name.isnot(None))
                .group_by(User.class_name).order_by(User.class_name)
            )).all()
            classes = [(cls, int(cnt)) for cls, cnt in rows]
            if not classes:
                text = "🎓 <b>Ученики</b>\n\nНет учеников."
                from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
                markup = InlineKeyboardMarkup(inline_keyboard=[
                    [InlineKeyboardButton(text="🔙 Назад", callback_data=UsersAction(nav=UsersNav.root).pack())],
                ])
            else:
                text = "🎓 <b>Классы</b>\n\nВыберите класс:"
                markup = kb_class_list(classes)
            await call.message.edit_text(text, reply_markup=markup, parse_mode="HTML")
            await call.answer()
            return

        # ── students in class ──
        if nav == UsersNav.class_list:
            students = (await session.execute(
                select(User.id, User.full_name)
                .where(User.role == UserRole.student, User.class_name == payload)
                .order_by(User.full_name)
            )).all()
            if not students:
                text = f"🎓 <b>Класс {payload}</b>\n\nНет учеников."
                from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
                markup = InlineKeyboardMarkup(inline_keyboard=[
                    [InlineKeyboardButton(text="🔙 Назад", callback_data=UsersAction(nav=UsersNav.students).pack())],
                ])
            else:
                text = f"🎓 <b>Класс {payload}</b>\n\nВыберите ученика:"
                markup = kb_student_class_list([(uid, name) for uid, name in students], payload)
            await call.message.edit_text(text, reply_markup=markup, parse_mode="HTML")
            await call.answer()
            return

        # ── view user card ──
        if nav == UsersNav.view:
            uid = int(payload)
            u = await session.get(User, uid)
            if not u:
                await call.answer("Пользователь не найден.", show_alert=True)
                return
            if user.role == UserRole.worker and u.role != UserRole.student:
                await call.answer("Сотрудникам доступны только ученики.", show_alert=True)
                return

            text, markup = _user_card_content(user, u)
            await call.message.edit_text(text, reply_markup=markup, parse_mode="HTML")
            await call.answer()
            return

        # ── ban duration picker ──
        if nav == UsersNav.ban:
            if not _can_ban_students(user):
                await call.answer("Недоступно.", show_alert=True)
                return
            uid = int(payload)
            u = await session.get(User, uid)
            if not u or u.role != UserRole.student:
                await call.answer("Ученик не найден.", show_alert=True)
                return
            back_cb = UsersAction(nav=UsersNav.view, payload=str(uid)).pack()
            text = (
                f"🚫 <b>Бан ученика</b>\n\n"
                f"👤 <b>{html_mod.escape(u.full_name)}</b>\n"
                f"Текущий статус: {_format_ban_status(u)}\n\n"
                "Выберите срок:"
            )
            await call.message.edit_text(
                text,
                reply_markup=kb_ban_duration(uid, back_cb, is_banned=_is_user_banned(u)),
                parse_mode="HTML",
            )
            await call.answer()
            return

        # ── apply ban / unban ──
        if nav == UsersNav.ban_apply:
            if not _can_ban_students(user):
                await call.answer("Недоступно.", show_alert=True)
                return
            try:
                uid_s, duration = payload.split("_", maxsplit=1)
                uid = int(uid_s)
            except (ValueError, AttributeError):
                await call.answer("Некорректные данные.", show_alert=True)
                return

            u = await session.get(User, uid, with_for_update=True)
            if not u or u.role != UserRole.student:
                await call.answer("Ученик не найден.", show_alert=True)
                return

            now = datetime.now(timezone.utc)
            block_until: datetime | None = None
            if duration == "unban":
                u.is_blocked = False
                u.block_until = None
                u.rejection_count = 0
            elif duration == "forever":
                u.is_blocked = True
                u.block_until = None
            elif duration in {"1d", "7d", "30d"}:
                days = int(duration.removesuffix("d"))
                block_until = now + timedelta(days=days)
                u.is_blocked = False
                u.block_until = block_until
            else:
                await call.answer("Некорректный срок.", show_alert=True)
                return

            await session.commit()
            text, markup = _user_card_content(user, u)
            result = _format_ban_result(duration, block_until)
            await call.message.edit_text(f"✅ {result}\n\n{text}", reply_markup=markup, parse_mode="HTML")
            await call.answer(result)
            return

        # ── delete confirmation ──
        if nav == UsersNav.delete:
            if not _ensure_admin(user):
                await call.answer("Недоступно.", show_alert=True)
                return
            uid = int(payload)
            u = await session.get(User, uid)
            if not u:
                await call.answer("Не найден.", show_alert=True)
                return
            text = f"🗑 <b>Удалить {html_mod.escape(u.full_name)}?</b>\n\nЭто действие необратимо. Ключ будет освобождён."
            await call.message.edit_text(text, reply_markup=kb_delete_confirm(uid), parse_mode="HTML")
            await call.answer()
            return

        # ── confirm delete ──
        if nav == UsersNav.confirm_delete:
            if not _ensure_admin(user):
                await call.answer("Недоступно.", show_alert=True)
                return
            uid = int(payload)
            u = await session.get(User, uid, with_for_update=True)
            if not u:
                await call.answer("Не найден.", show_alert=True)
                return

            telegram_id = u.telegram_id
            user_name = u.full_name

            access_key = await session.scalar(select(AccessKey).where(AccessKey.key == u.access_key).with_for_update())
            if access_key is not None:
                access_key.is_used = False
                access_key.used_by_telegram_id = None

            await session.delete(u)
            await session.commit()

            try:
                await call.bot.delete_my_commands(scope=BotCommandScopeChat(chat_id=telegram_id))
            except Exception:
                pass

            # go back to users root
            text_root, markup_root = await _users_root_content(session)
            await call.message.edit_text(
                f"✅ {user_name} удалён. Ключ свободен.\n\n{text_root}",
                reply_markup=markup_root,
                parse_mode="HTML",
            )
            await call.answer()
            return

    await call.answer()


# ═══════════════════════════════════════════════════════════════════
# /stats navigation
# ═══════════════════════════════════════════════════════════════════

def _fmt_avg(minutes: float) -> str:
    if minutes < 1:
        return "менее 1 мин"
    h = int(minutes // 60)
    m = int(minutes % 60)
    return f"{h}ч {m}мин" if h else f"{m}мин"


@router.message(Command("stats"))
async def cmd_stats(message: Message, user: User) -> None:
    if not _ensure_admin(user):
        await message.answer("Недоступно.")
        return
    await message.answer("📊 <b>Статистика</b>\n\nВыберите:", reply_markup=kb_stats_root(), parse_mode="HTML")


@router.callback_query(StatsAction.filter())
async def cb_stats(call: CallbackQuery, callback_data: StatsAction, user: User) -> None:
    if not _ensure_admin(user):
        await call.answer("Недоступно.", show_alert=True)
        return

    from school_bot.database.session import SessionMaker
    nav = callback_data.nav
    payload = callback_data.payload

    async with SessionMaker() as session:

        if nav == StatsNav.root:
            await call.message.edit_text("📊 <b>Статистика</b>\n\nВыберите:", reply_markup=kb_stats_root(), parse_mode="HTML")
            await call.answer()
            return

        if nav == StatsNav.pick_worker:
            workers = (await session.execute(
                select(User.id, User.full_name).where(User.role == UserRole.worker).order_by(User.full_name)
            )).all()
            if not workers:
                await call.answer("Нет работников.", show_alert=True)
                return
            await call.message.edit_text(
                "👷 <b>Выберите работника:</b>",
                reply_markup=kb_stats_worker_list([(uid, name) for uid, name in workers]),
                parse_mode="HTML",
            )
            await call.answer()
            return

        if nav == StatsNav.show_worker:
            uid = int(payload)
            w = await session.get(User, uid)
            if not w:
                await call.answer("Не найден.", show_alert=True)
                return
            now = datetime.now(timezone.utc)
            start_day = now.replace(hour=0, minute=0, second=0, microsecond=0)
            start_month = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)

            resolved = int(await session.scalar(select(func.count(Complaint.id)).where(Complaint.worker_id == uid, Complaint.status == ComplaintStatus.resolved)) or 0)
            active = int(await session.scalar(select(func.count(Complaint.id)).where(Complaint.worker_id == uid, Complaint.status == ComplaintStatus.pending)) or 0)
            today = int(await session.scalar(select(func.count(Complaint.id)).where(Complaint.worker_id == uid, Complaint.status == ComplaintStatus.resolved, Complaint.resolved_at >= start_day)) or 0)
            month = int(await session.scalar(select(func.count(Complaint.id)).where(Complaint.worker_id == uid, Complaint.status == ComplaintStatus.resolved, Complaint.resolved_at >= start_month)) or 0)

            rows = (await session.execute(
                select(Complaint.created_at, Complaint.resolved_at).where(Complaint.worker_id == uid, Complaint.status == ComplaintStatus.resolved, Complaint.resolved_at.isnot(None))
            )).all()
            avg_min = 0.0
            if rows:
                deltas = []
                for ca, ra in rows:
                    if ca and ra:
                        if ca.tzinfo is None: ca = ca.replace(tzinfo=timezone.utc)
                        if ra.tzinfo is None: ra = ra.replace(tzinfo=timezone.utc)
                        deltas.append((ra - ca).total_seconds())
                if deltas:
                    avg_min = sum(deltas) / len(deltas) / 60

            text = (
                f"👷 <b>{html_mod.escape(w.full_name)}</b>\n\n"
                f"✅ Решено: {resolved}\n⏳ В работе: {active}\n"
                f"⏱ Среднее время: {_fmt_avg(avg_min)}\n"
                f"📅 Сегодня: {today}\n📅 За месяц: {month}"
            )
            await call.message.edit_text(text, reply_markup=kb_stats_back(StatsNav.pick_worker), parse_mode="HTML")
            await call.answer()
            return

        if nav == StatsNav.pick_student_class:
            classes = (await session.scalars(
                select(User.class_name).where(User.role == UserRole.student, User.class_name.isnot(None))
                .group_by(User.class_name).order_by(User.class_name)
            )).all()
            if not classes:
                await call.answer("Нет учеников.", show_alert=True)
                return
            await call.message.edit_text(
                "🎓 <b>Выберите класс:</b>",
                reply_markup=kb_stats_class_picker(list(classes), StatsNav.pick_student),
                parse_mode="HTML",
            )
            await call.answer()
            return

        if nav == StatsNav.pick_student:
            students = (await session.execute(
                select(User.id, User.full_name).where(User.role == UserRole.student, User.class_name == payload).order_by(User.full_name)
            )).all()
            if not students:
                await call.answer("Нет учеников.", show_alert=True)
                return
            await call.message.edit_text(
                f"🎓 <b>Класс {payload}</b> — выберите:",
                reply_markup=kb_stats_student_list([(uid, name) for uid, name in students]),
                parse_mode="HTML",
            )
            await call.answer()
            return

        if nav == StatsNav.show_student:
            uid = int(payload)
            s = await session.get(User, uid)
            if not s:
                await call.answer("Не найден.", show_alert=True)
                return
            total = int(await session.scalar(select(func.count(Complaint.id)).where(Complaint.student_id == uid)) or 0)
            resolved = int(await session.scalar(select(func.count(Complaint.id)).where(Complaint.student_id == uid, Complaint.status == ComplaintStatus.resolved)) or 0)
            spam = int(await session.scalar(select(func.count(Complaint.id)).where(Complaint.student_id == uid, Complaint.is_spam == True)) or 0)
            opened = int(await session.scalar(select(func.count(Complaint.id)).where(Complaint.student_id == uid, Complaint.status == ComplaintStatus.pending)) or 0)

            ban_text = "нет"
            if s.is_blocked:
                ban_text = "навсегда 🔴"
            elif s.block_until is not None:
                bu = s.block_until
                if bu.tzinfo is None: bu = bu.replace(tzinfo=timezone.utc)
                if bu > datetime.now(timezone.utc):
                    ban_text = f"до {bu.strftime('%d.%m.%Y %H:%M')} 🟡"

            cls_label = f" ({html_mod.escape(s.class_name)})" if s.class_name else ""
            text = (
                f"🎓 <b>{html_mod.escape(s.full_name)}{cls_label}</b>\n\n"
                f"📝 Жалоб: {total}\n✅ Решено: {resolved}\n❌ Спам: {spam}\n⏳ Открыто: {opened}\n🚫 Бан: {ban_text}"
            )
            await call.message.edit_text(text, reply_markup=kb_stats_back(StatsNav.pick_student_class), parse_mode="HTML")
            await call.answer()
            return

        if nav == StatsNav.pick_class:
            classes = (await session.scalars(
                select(User.class_name).where(User.role == UserRole.student, User.class_name.isnot(None))
                .group_by(User.class_name).order_by(User.class_name)
            )).all()
            if not classes:
                await call.answer("Нет классов.", show_alert=True)
                return
            await call.message.edit_text(
                "🏫 <b>Выберите класс:</b>",
                reply_markup=kb_stats_class_picker(list(classes), StatsNav.show_class),
                parse_mode="HTML",
            )
            await call.answer()
            return

        if nav == StatsNav.show_class:
            class_name = payload
            student_ids_q = select(User.id).where(User.role == UserRole.student, User.class_name == class_name)
            students_n = int(await session.scalar(select(func.count(User.id)).where(User.role == UserRole.student, User.class_name == class_name)) or 0)
            total = int(await session.scalar(select(func.count(Complaint.id)).where(Complaint.student_id.in_(student_ids_q))) or 0)
            resolved = int(await session.scalar(select(func.count(Complaint.id)).where(Complaint.student_id.in_(student_ids_q), Complaint.status == ComplaintStatus.resolved)) or 0)
            spam = int(await session.scalar(select(func.count(Complaint.id)).where(Complaint.student_id.in_(student_ids_q), Complaint.is_spam == True)) or 0)
            pct = f"{resolved * 100 // total}%" if total else "—"

            floor_row = (await session.execute(
                select(Complaint.floor, func.count(Complaint.id).label("cnt")).where(Complaint.student_id.in_(student_ids_q))
                .group_by(Complaint.floor).order_by(func.count(Complaint.id).desc()).limit(1)
            )).first()
            top_floor = f"{floor_row[0]} этаж" if floor_row else "—"

            loc_row = (await session.execute(
                select(Complaint.location, func.count(Complaint.id).label("cnt")).where(Complaint.student_id.in_(student_ids_q))
                .group_by(Complaint.location).order_by(func.count(Complaint.id).desc()).limit(1)
            )).first()
            top_loc = loc_row[0] if loc_row else "—"

            text = (
                f"🏫 <b>Класс {class_name}</b>\n\n"
                f"👥 Учеников: {students_n}\n📝 Жалоб: {total}\n✅ Решено: {resolved} ({pct})\n❌ Спам: {spam}\n"
                f"📍 Частый этаж: {top_floor}\n🔥 Частая проблема: {top_loc}"
            )
            await call.message.edit_text(text, reply_markup=kb_stats_back(StatsNav.pick_class), parse_mode="HTML")
            await call.answer()
            return

    await call.answer()
