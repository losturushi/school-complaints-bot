from __future__ import annotations

import math
from datetime import datetime, timezone

from aiogram import Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message
from sqlalchemy import desc, func, select
from sqlalchemy.exc import IntegrityError

from school_bot.bot.keyboards.student_kb import (
    CUSTOM_LOCATION_PROBLEMS,
    PROBLEMS_BY_LOCATION_CODE,
    ProblemOption,
    build_registered_place_code,
    kb_choose_floor,
    kb_choose_location,
    kb_choose_problem,
    kb_confirm_send,
    kb_my_complaints,
    kb_vote,
    parse_registered_place_code,
    resolve_location_title,
    resolve_problem_title,
)
from school_bot.database.models import Complaint, ComplaintStatus, ComplaintVote, RegisteredFloor, RegisteredPlace, RegisteredProblem, User, UserRole

router = Router(name="student")

COMPLAINTS_PER_PAGE = 5


class StudentComplaintStates(StatesGroup):
    ChoosingFloor = State()
    ChoosingLocation = State()
    ChoosingProblem = State()
    Confirming = State()


def _ensure_student(user: User) -> bool:
    return user.role == UserRole.student


def _status_icon(s: ComplaintStatus) -> str:
    if s == ComplaintStatus.resolved:
        return "✅"
    if s == ComplaintStatus.rejected:
        return "❌"
    return "⏳"


async def _registered_place_title(session, floor: int, location_code: str) -> str | None:
    place_id = parse_registered_place_code(location_code)
    if place_id is None:
        return None
    return await session.scalar(
        select(RegisteredPlace.title).where(
            RegisteredPlace.id == place_id,
            RegisteredPlace.floor == floor,
        )
    )


async def _resolve_location_title(session, floor: int, location_code: str) -> str | None:
    built_in = resolve_location_title(floor, location_code)
    if built_in is not None:
        return built_in
    return await _registered_place_title(session, floor, location_code)


async def _resolve_problem_options(session, location_code: str) -> list[ProblemOption]:
    """Custom problems for a registered place take priority; otherwise defaults."""
    place_id = parse_registered_place_code(location_code)
    if place_id is not None:
        rows = (
            await session.execute(
                select(RegisteredProblem.id, RegisteredProblem.title)
                .where(RegisteredProblem.place_id == place_id)
                .order_by(RegisteredProblem.id)
            )
        ).all()
        if rows:
            return [ProblemOption(f"dp_{pid}", title) for pid, title in rows]
        return CUSTOM_LOCATION_PROBLEMS
    return PROBLEMS_BY_LOCATION_CODE.get(location_code, CUSTOM_LOCATION_PROBLEMS)


async def _resolve_problem_title(session, location_code: str, problem_code: str) -> str | None:
    if problem_code.startswith("dp_"):
        suffix = problem_code[3:]
        if suffix.isdigit():
            return await session.scalar(
                select(RegisteredProblem.title).where(RegisteredProblem.id == int(suffix))
            )
        return None
    return resolve_problem_title(location_code, problem_code)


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


# ── QR deep-link flow ─────────────────────────────────────────────

async def start_qr_flow(message: Message, state: FSMContext, user: User, floor: int, location_code: str) -> None:
    if not _ensure_student(user):
        await message.answer("Этот QR доступен только ученикам.")
        return

    from school_bot.database.session import SessionMaker
    async with SessionMaker() as session:
        location_title = await _resolve_location_title(session, floor, location_code)
        options = await _resolve_problem_options(session, location_code) if location_title else None
    if location_title is None:
        await message.answer("Неверный QR-код (локация не найдена).")
        return

    await state.update_data(floor=floor, location_code=location_code, location_title=location_title)
    await state.set_state(StudentComplaintStates.ChoosingProblem)
    await message.answer(
        f"📍 Этаж {floor} → {location_title}\n\nШаг 3/4. Выберите проблему.",
        reply_markup=kb_choose_problem(location_code, floor, options),
    )


# ── start complaint from menu button ──────────────────────────────

@router.callback_query(lambda c: c.data == "st_start")
async def cb_start_complaint(call: CallbackQuery, state: FSMContext, user: User) -> None:
    if not _ensure_student(user):
        await call.answer("Доступно только ученикам.", show_alert=True)
        return
    from school_bot.database.session import SessionMaker
    async with SessionMaker() as session:
        floors = await _get_registered_floors(session)
    if not floors:
        await call.answer("Нет доступных этажей.", show_alert=True)
        return
    await state.clear()
    await state.set_state(StudentComplaintStates.ChoosingFloor)
    await call.answer()
    if call.message:
        try:
            await call.message.edit_text(
                "📝 <b>Новая жалоба</b>\n\nШаг 1/4. Выберите этаж.",
                reply_markup=kb_choose_floor(floors),
                parse_mode="HTML",
            )
        except Exception:
            await call.message.answer(
                "📝 <b>Новая жалоба</b>\n\nШаг 1/4. Выберите этаж.",
                reply_markup=kb_choose_floor(floors),
                parse_mode="HTML",
            )


# ── /complaint shortcut ───────────────────────────────────────────

@router.message(Command("complaint"))
async def cmd_complaint(message: Message, state: FSMContext, user: User) -> None:
    if not _ensure_student(user):
        await message.answer("Команда доступна только ученикам.")
        return
    from school_bot.database.session import SessionMaker
    async with SessionMaker() as session:
        floors = await _get_registered_floors(session)
    if not floors:
        await message.answer("Нет доступных этажей.")
        return
    await state.clear()
    await state.set_state(StudentComplaintStates.ChoosingFloor)
    await message.answer(
        "📝 <b>Новая жалоба</b>\n\nШаг 1/4. Выберите этаж.",
        reply_markup=kb_choose_floor(floors),
        parse_mode="HTML",
    )


# ── floor → location ──────────────────────────────────────────────

@router.callback_query(lambda c: (c.data or "").startswith("st_floor:"))
async def cb_choose_floor(call: CallbackQuery, state: FSMContext, user: User) -> None:
    if call.data is None or call.message is None:
        return
    if not _ensure_student(user):
        await call.answer("Доступно только ученикам.", show_alert=True)
        return

    floor = int(call.data.split(":", maxsplit=1)[1])
    from school_bot.database.session import SessionMaker
    async with SessionMaker() as session:
        floors = await _get_registered_floors(session)
        if floor not in floors:
            await call.answer("Этаж не зарегистрирован.", show_alert=True)
            return
        extra_locations = await _get_registered_place_buttons(session, floor)
    await state.update_data(floor=floor)
    await state.set_state(StudentComplaintStates.ChoosingLocation)
    await call.answer()
    await call.message.edit_text(
        f"📝 <b>Новая жалоба</b>\n\nШаг 2/4. Этаж {floor}. Выберите место.",
        reply_markup=kb_choose_location(floor, extra_locations=extra_locations),
        parse_mode="HTML",
    )


# ── location → problem ────────────────────────────────────────────

@router.callback_query(lambda c: (c.data or "").startswith("st_loc:"))
async def cb_choose_location(call: CallbackQuery, state: FSMContext, user: User) -> None:
    if call.data is None or call.message is None:
        return
    if not _ensure_student(user):
        await call.answer("Доступно только ученикам.", show_alert=True)
        return

    _, floor_s, location_code = call.data.split(":", maxsplit=2)
    floor = int(floor_s)
    from school_bot.database.session import SessionMaker
    async with SessionMaker() as session:
        location_title = await _resolve_location_title(session, floor, location_code)
        options = await _resolve_problem_options(session, location_code) if location_title else None
    if location_title is None:
        await call.answer("Локация не найдена.", show_alert=True)
        return

    await state.update_data(floor=floor, location_code=location_code, location_title=location_title)
    await state.set_state(StudentComplaintStates.ChoosingProblem)
    await call.answer()
    await call.message.edit_text(
        f"📝 <b>Новая жалоба</b>\n\n"
        f"Шаг 3/4. Этаж {floor} → {location_title}\nВыберите проблему.",
        reply_markup=kb_choose_problem(location_code, floor, options),
        parse_mode="HTML",
    )


# ── problem → confirm ─────────────────────────────────────────────

@router.callback_query(lambda c: (c.data or "").startswith("st_prob:"))
async def cb_choose_problem(call: CallbackQuery, state: FSMContext, user: User) -> None:
    if call.data is None or call.message is None:
        return
    if not _ensure_student(user):
        await call.answer("Доступно только ученикам.", show_alert=True)
        return

    _, location_code, problem_code = call.data.split(":", maxsplit=2)
    from school_bot.database.session import SessionMaker
    async with SessionMaker() as session:
        problem_title = await _resolve_problem_title(session, location_code, problem_code)
    if problem_title is None:
        await call.answer("Проблема не найдена.", show_alert=True)
        return

    data = await state.get_data()
    floor = int(data.get("floor"))
    location_title = str(data.get("location_title"))

    await state.update_data(problem_code=problem_code, problem_title=problem_title)
    await state.set_state(StudentComplaintStates.Confirming)
    await call.answer()
    await call.message.edit_text(
        f"📝 <b>Новая жалоба</b>\n\n"
        f"Шаг 4/4. Подтвердите отправку:\n\n"
        f"📍 Этаж {floor} → {location_title}\n"
        f"❗ {problem_title}",
        reply_markup=kb_confirm_send(floor, location_code),
        parse_mode="HTML",
    )


# ── send complaint ─────────────────────────────────────────────────

@router.callback_query(lambda c: (c.data or "") == "st_send")
async def cb_send_complaint(call: CallbackQuery, state: FSMContext, user: User) -> None:
    if call.message is None:
        return
    if not _ensure_student(user):
        await call.answer("Доступно только ученикам.", show_alert=True)
        return

    data = await state.get_data()
    floor = int(data["floor"])
    location_title = str(data["location_title"])
    problem_title = str(data["problem_title"])

    from school_bot.database.session import SessionMaker

    async with SessionMaker() as session:
        existing = await session.scalar(
            select(Complaint)
            .where(
                Complaint.status == ComplaintStatus.pending,
                Complaint.floor == floor,
                Complaint.location == location_title,
                Complaint.problem == problem_title,
            )
            .order_by(desc(Complaint.created_at))
            .limit(1)
        )
        if existing is not None:
            await state.clear()
            await call.answer()
            await call.message.edit_text(
                f"Такая жалоба уже есть (#{existing.id}). Подпишитесь на её решение!",
                reply_markup=kb_vote(existing.id),
            )
            return

        complaint = Complaint(
            student_id=user.id,
            floor=floor,
            location=location_title,
            problem=problem_title,
            status=ComplaintStatus.pending,
        )
        session.add(complaint)
        await session.flush()
        complaint_id = complaint.id
        await session.commit()

    try:
        from school_bot.bot.handlers.worker import notify_workers
        await notify_workers(call.bot, complaint_id)
    except Exception:
        pass

    await state.clear()
    await call.answer()
    await call.message.edit_text(
        f"✅ Жалоба #{complaint_id} принята!\n\n"
        f"📍 {floor} этаж → {location_title}\n"
        f"❗ {problem_title}\n\n"
        f"Мы сообщим, когда проблема будет решена.",
        reply_markup=kb_vote(complaint_id),
    )


# ── vote ───────────────────────────────────────────────────────────

@router.callback_query(lambda c: (c.data or "").startswith("st_vote:"))
async def cb_vote(call: CallbackQuery, user: User) -> None:
    if call.data is None or call.message is None:
        return
    if not _ensure_student(user):
        await call.answer("Доступно только ученикам.", show_alert=True)
        return

    complaint_id = int(call.data.split(":", maxsplit=1)[1])

    from school_bot.database.session import SessionMaker

    async with SessionMaker() as session:
        complaint_exists = await session.scalar(select(Complaint.id).where(Complaint.id == complaint_id))
        if complaint_exists is None:
            await call.answer("Жалоба не найдена.", show_alert=True)
            return

        existing_vote = await session.scalar(
            select(ComplaintVote.id).where(
                ComplaintVote.complaint_id == complaint_id,
                ComplaintVote.student_id == user.id,
            )
        )
        if existing_vote is not None:
            await call.answer("Вы уже подписаны.", show_alert=False)
            return

        vote = ComplaintVote(complaint_id=complaint_id, student_id=user.id)
        session.add(vote)
        try:
            await session.commit()
        except IntegrityError:
            await session.rollback()
            await call.answer("Не удалось подписаться.", show_alert=True)
            return

    try:
        from school_bot.bot.handlers.worker import refresh_worker_messages
        await refresh_worker_messages(call.bot, complaint_id)
    except Exception:
        pass

    await call.answer("✅ Подписка добавлена!")


# ── my complaints ──────────────────────────────────────────────────

async def _show_my_complaints(message, user: User, page: int) -> None:
    from school_bot.database.session import SessionMaker

    async with SessionMaker() as session:
        total = int(await session.scalar(
            select(func.count(Complaint.id)).where(Complaint.student_id == user.id)
        ) or 0)

        if total == 0:
            try:
                await message.edit_text(
                    "📋 <b>Мои жалобы</b>\n\nУ вас пока нет жалоб.",
                    reply_markup=kb_my_complaints(0, 1),
                    parse_mode="HTML",
                )
            except Exception:
                await message.answer(
                    "📋 <b>Мои жалобы</b>\n\nУ вас пока нет жалоб.",
                    reply_markup=kb_my_complaints(0, 1),
                    parse_mode="HTML",
                )
            return

        total_pages = max(1, math.ceil(total / COMPLAINTS_PER_PAGE))
        page = max(0, min(page, total_pages - 1))

        rows = (await session.scalars(
            select(Complaint)
            .where(Complaint.student_id == user.id)
            .order_by(desc(Complaint.created_at))
            .offset(page * COMPLAINTS_PER_PAGE)
            .limit(COMPLAINTS_PER_PAGE)
        )).all()

    lines = [f"📋 <b>Мои жалобы</b>\n"]
    for c in rows:
        created = c.created_at
        if created.tzinfo is None:
            created = created.replace(tzinfo=timezone.utc)
        date_s = created.strftime("%d.%m.%Y %H:%M")
        icon = _status_icon(c.status)
        lines.append(
            f"{icon} <b>#{c.id}</b>  {c.floor}эт. {c.location}\n"
            f"    {c.problem}\n"
            f"    🕐 {date_s}"
        )

    text = "\n\n".join(lines)

    try:
        await message.edit_text(text, reply_markup=kb_my_complaints(page, total_pages), parse_mode="HTML")
    except Exception:
        await message.answer(text, reply_markup=kb_my_complaints(page, total_pages), parse_mode="HTML")


@router.callback_query(lambda c: c.data == "st_my")
async def cb_my_complaints(call: CallbackQuery, user: User) -> None:
    if not _ensure_student(user):
        await call.answer("Доступно только ученикам.", show_alert=True)
        return
    await call.answer()
    if call.message:
        await _show_my_complaints(call.message, user, 0)


@router.callback_query(lambda c: (c.data or "").startswith("st_pg:"))
async def cb_my_complaints_page(call: CallbackQuery, user: User) -> None:
    if not _ensure_student(user):
        await call.answer("Доступно только ученикам.", show_alert=True)
        return
    page = int(call.data.split(":", maxsplit=1)[1])
    await call.answer()
    if call.message:
        await _show_my_complaints(call.message, user, page)


# ── /mycomplaints shortcut ─────────────────────────────────────────

@router.message(Command("mycomplaints"))
async def cmd_mycomplaints(message: Message, user: User) -> None:
    if not _ensure_student(user):
        await message.answer("Команда доступна только ученикам.")
        return
    # Send a placeholder that will be "edited" by _show_my_complaints
    msg = await message.answer("⏳")
    await _show_my_complaints(msg, user, 0)
