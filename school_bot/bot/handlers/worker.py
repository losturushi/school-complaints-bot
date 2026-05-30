from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Iterable

from aiogram import Router
from aiogram.filters import Command
from aiogram.types import CallbackQuery, Message
from sqlalchemy import desc, func, select

from school_bot.bot.keyboards.worker_kb import (
    ComplaintAction, WorkerAction,
    kb_in_work, kb_new_complaint, kb_worker_active, kb_worker_stats_back,
)
from school_bot.database.models import Complaint, ComplaintStatus, ComplaintVote, User, UserRole, WorkerMessage

router = Router(name="worker")


def _ensure_worker(user: User) -> bool:
    return user.role == UserRole.worker


def _fmt_time(dt: datetime) -> str:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).strftime("%H:%M")


def _fmt_date(dt: datetime) -> str:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def _fmt_avg(minutes: float) -> str:
    if minutes < 1:
        return "менее 1 мин"
    h = int(minutes // 60)
    m = int(minutes % 60)
    return f"{h}ч {m}мин" if h else f"{m}мин"


# ── Worker message helpers ────────────────────────────────────────


async def _store_worker_message(complaint_id: int, worker_telegram_id: int, chat_id: int, message_id: int) -> None:
    from school_bot.database.session import SessionMaker

    async with SessionMaker() as session:
        existing = await session.scalar(
            select(WorkerMessage)
            .where(
                WorkerMessage.complaint_id == complaint_id,
                WorkerMessage.worker_telegram_id == worker_telegram_id,
            )
            .with_for_update()
        )
        if existing is None:
            session.add(
                WorkerMessage(
                    complaint_id=complaint_id,
                    worker_telegram_id=worker_telegram_id,
                    chat_id=chat_id,
                    message_id=message_id,
                )
            )
        else:
            existing.chat_id = chat_id
            existing.message_id = message_id
        await session.commit()


async def _iter_worker_messages(complaint_id: int):
    from school_bot.database.session import SessionMaker

    async with SessionMaker() as session:
        rows = (
            await session.execute(
                select(
                    WorkerMessage.worker_telegram_id,
                    WorkerMessage.chat_id,
                    WorkerMessage.message_id,
                ).where(WorkerMessage.complaint_id == complaint_id)
            )
        ).all()

    for worker_tid, chat_id, message_id in rows:
        yield int(worker_tid), int(chat_id), int(message_id)


# ── notification helpers ──────────────────────────────────────────

async def _build_worker_text(session, complaint: Complaint) -> str:
    student_class = await session.scalar(select(User.class_name).where(User.id == complaint.student_id))
    subs_count = await session.scalar(
        select(func.count(ComplaintVote.id)).where(ComplaintVote.complaint_id == complaint.id)
    )
    student_class = student_class or "—"
    subs_count = int(subs_count or 0)
    created_at = complaint.created_at
    header = f"🔔 Новая жалоба #{complaint.id}"
    body = (
        f"📍 {complaint.floor} этаж → {complaint.location}\n"
        f"❗ {complaint.problem}\n"
        f"👤 От: [скрыто] (класс {student_class})\n"
        f"👥 Подписчиков: {subs_count}\n"
        f"🕐 {_fmt_time(created_at)}"
    )
    if complaint.status == ComplaintStatus.resolved:
        return header + "\n" + body + "\n\n✅ Статус: решено"
    if complaint.status == ComplaintStatus.rejected:
        return header + "\n" + body + "\n\n❌ Статус: отклонено"
    if complaint.worker_id is not None:
        return header + "\n" + body + "\n\n📌 Взята в работу"
    return header + "\n" + body


async def notify_workers(bot, complaint_id: int) -> None:
    from school_bot.database.session import SessionMaker
    async with SessionMaker() as session:
        complaint = await session.get(Complaint, complaint_id)
        if complaint is None:
            return
        workers = (await session.scalars(select(User).where(User.role == UserRole.worker))).all()
        text = await _build_worker_text(session, complaint)
    for w in workers:
        try:
            msg = await bot.send_message(w.telegram_id, text, reply_markup=kb_new_complaint(complaint_id))
            await _store_worker_message(complaint_id, w.telegram_id, msg.chat.id, msg.message_id)
        except Exception:
            continue


async def refresh_worker_messages(bot, complaint_id: int) -> None:
    from school_bot.database.session import SessionMaker
    async with SessionMaker() as session:
        complaint = await session.get(Complaint, complaint_id)
        if complaint is None:
            return
        text = await _build_worker_text(session, complaint)
        assigned_worker_tid: int | None = None
        if complaint.worker_id is not None:
            assigned_worker_tid = await session.scalar(select(User.telegram_id).where(User.id == complaint.worker_id))

    async for worker_tid, chat_id, message_id in _iter_worker_messages(complaint_id):
        try:
            markup = None
            if complaint.status == ComplaintStatus.pending:
                if complaint.worker_id is None:
                    markup = kb_new_complaint(complaint_id)
                elif assigned_worker_tid is not None and worker_tid == assigned_worker_tid:
                    markup = kb_in_work(complaint_id)
            await bot.edit_message_text(text=text, chat_id=chat_id, message_id=message_id, reply_markup=markup)
        except Exception:
            continue


async def _notify_users(bot, telegram_ids: Iterable[int], text: str) -> None:
    for tid in set(int(x) for x in telegram_ids if x):
        try:
            await bot.send_message(tid, text)
        except Exception:
            continue


# ── ban logic ─────────────────────────────────────────────────────

async def apply_ban(student_id: int) -> tuple[bool, datetime | None]:
    from school_bot.database.session import SessionMaker
    now = datetime.now(timezone.utc)
    async with SessionMaker() as session:
        student = await session.get(User, student_id, with_for_update=True)
        if student is None:
            return False, None
        student.rejection_count = int(student.rejection_count or 0) + 1
        if student.rejection_count >= 3:
            student.is_blocked = True
            student.block_until = None
            await session.commit()
            return True, None
        days = 7 if student.rejection_count == 1 else 30
        student.block_until = now + timedelta(days=days)
        await session.commit()
        return False, student.block_until


# ── complaint action callbacks (take / done / spam) ───────────────

@router.callback_query(ComplaintAction.filter())
async def cb_worker_action(call: CallbackQuery, callback_data: ComplaintAction, user: User) -> None:
    if call.from_user is None:
        return
    if not _ensure_worker(user):
        await call.answer("Доступно только сотрудникам.", show_alert=True)
        return

    complaint_id = int(callback_data.complaint_id)
    action = callback_data.action

    from school_bot.database.session import SessionMaker

    async with SessionMaker() as session:
        complaint = await session.get(Complaint, complaint_id, with_for_update=True)
        if complaint is None:
            await call.answer("Жалоба не найдена.", show_alert=True)
            return

        # ── take ──
        if action == WorkerAction.take:
            if complaint.status != ComplaintStatus.pending:
                await call.answer("Жалоба уже закрыта.", show_alert=True)
                return
            if complaint.worker_id is not None:
                await call.answer("Уже взята другим сотрудником.", show_alert=True)
                return
            complaint.worker_id = user.id
            await session.commit()
            await call.answer("Вы взяли жалобу в работу.")
            if call.message:
                new_text = await _build_worker_text(session, complaint)
                try:
                    await call.message.edit_text(text=new_text, reply_markup=kb_in_work(complaint_id))
                except Exception:
                    await call.message.answer(
                        f"Вы взяли жалобу #{complaint_id} в работу.",
                        reply_markup=kb_in_work(complaint_id),
                    )
            await refresh_worker_messages(call.bot, complaint_id)
            return

        # ── done ──
        if action == WorkerAction.done:
            if complaint.status != ComplaintStatus.pending:
                await call.answer("Жалоба уже закрыта.", show_alert=True)
                return
            if complaint.worker_id != user.id:
                await call.answer("Жалоба не назначена вам.", show_alert=True)
                return
            complaint.status = ComplaintStatus.resolved
            complaint.resolved_at = datetime.now(timezone.utc)
            await session.commit()

            author_tid = await session.scalar(select(User.telegram_id).where(User.id == complaint.student_id))
            voter_tids = (await session.scalars(
                select(User.telegram_id)
                .join(ComplaintVote, ComplaintVote.student_id == User.id)
                .where(ComplaintVote.complaint_id == complaint_id)
            )).all()
            text = f"✅ Проблема решена: {complaint.floor} этаж, {complaint.location} — {complaint.problem} (жалоба #{complaint_id})"
            await _notify_users(call.bot, [author_tid, *voter_tids], text)

            await call.answer("Закрыто!")
            if call.message:
                new_text = await _build_worker_text(session, complaint)
                try:
                    await call.message.edit_text(text=new_text, reply_markup=None)
                except Exception:
                    pass
            await refresh_worker_messages(call.bot, complaint_id)
            return

        # ── spam ──
        if action == WorkerAction.spam:
            if complaint.status != ComplaintStatus.pending:
                await call.answer("Жалоба уже закрыта.", show_alert=True)
                return
            complaint.status = ComplaintStatus.rejected
            complaint.is_spam = True
            await session.commit()

            is_perm, until = await apply_ban(complaint.student_id)
            author_tid = await session.scalar(select(User.telegram_id).where(User.id == complaint.student_id))
            voter_tids = (await session.scalars(
                select(User.telegram_id)
                .join(ComplaintVote, ComplaintVote.student_id == User.id)
                .where(ComplaintVote.complaint_id == complaint_id)
            )).all()

            if is_perm:
                author_text = f"❌ Ваша жалоба #{complaint_id} отклонена как спам.\nВы заблокированы навсегда."
            else:
                author_text = f"❌ Ваша жалоба #{complaint_id} отклонена как спам.\nБлокировка до {_fmt_date(until)}."
            await _notify_users(call.bot, [author_tid], author_text)
            await _notify_users(call.bot, voter_tids, f"❌ Жалоба #{complaint_id} отклонена.")

            await call.answer("Отклонено.")
            if call.message:
                new_text = await _build_worker_text(session, complaint)
                try:
                    await call.message.edit_text(text=new_text, reply_markup=None)
                except Exception:
                    pass
            await refresh_worker_messages(call.bot, complaint_id)
            return

    await call.answer("Ошибка.", show_alert=True)


# ═══════════════════════════════════════════════════════════════════
# Worker menu: active complaints & self-stats
# ═══════════════════════════════════════════════════════════════════

@router.callback_query(lambda c: c.data == "wm:active")
async def cb_worker_active(call: CallbackQuery, user: User) -> None:
    if not _ensure_worker(user):
        await call.answer("Недоступно.", show_alert=True)
        return

    from school_bot.database.session import SessionMaker

    async with SessionMaker() as session:
        active = (await session.scalars(
            select(Complaint)
            .where(Complaint.worker_id == user.id, Complaint.status == ComplaintStatus.pending)
            .order_by(desc(Complaint.created_at))
        )).all()

    if not active:
        text = "📋 <b>Мои активные жалобы</b>\n\nВсё чисто! Активных жалоб нет."
        markup = kb_worker_active([])
    else:
        lines = ["📋 <b>Мои активные жалобы</b>\n"]
        items = []
        for c in active:
            created = c.created_at
            if created and created.tzinfo is None:
                created = created.replace(tzinfo=timezone.utc)
            lines.append(
                f"<b>#{c.id}</b>  📍 {c.floor}эт. {c.location}\n"
                f"    ❗ {c.problem}\n"
                f"    🕐 {created.strftime('%d.%m %H:%M') if created else '—'}"
            )
            items.append((c.id, c.floor, c.location, c.problem))
        text = "\n\n".join(lines) + "\n\n<i>Нажмите ✅ чтобы завершить:</i>"
        markup = kb_worker_active(items)

    await call.answer()
    if call.message:
        try:
            await call.message.edit_text(text, reply_markup=markup, parse_mode="HTML")
        except Exception:
            await call.message.answer(text, reply_markup=markup, parse_mode="HTML")


@router.callback_query(lambda c: (c.data or "").startswith("wm:done:"))
async def cb_worker_done_from_list(call: CallbackQuery, user: User) -> None:
    """Mark complaint done from the active list."""
    if not _ensure_worker(user):
        await call.answer("Недоступно.", show_alert=True)
        return

    complaint_id = int(call.data.split(":", maxsplit=2)[2])

    from school_bot.database.session import SessionMaker

    async with SessionMaker() as session:
        complaint = await session.get(Complaint, complaint_id, with_for_update=True)
        if complaint is None:
            await call.answer("Жалоба не найдена.", show_alert=True)
            return
        if complaint.status != ComplaintStatus.pending:
            await call.answer("Уже закрыта.", show_alert=True)
            return
        if complaint.worker_id != user.id:
            await call.answer("Не ваша жалоба.", show_alert=True)
            return

        complaint.status = ComplaintStatus.resolved
        complaint.resolved_at = datetime.now(timezone.utc)
        await session.commit()

        author_tid = await session.scalar(select(User.telegram_id).where(User.id == complaint.student_id))
        voter_tids = (await session.scalars(
            select(User.telegram_id)
            .join(ComplaintVote, ComplaintVote.student_id == User.id)
            .where(ComplaintVote.complaint_id == complaint_id)
        )).all()
        text = f"✅ Проблема решена: {complaint.floor} этаж, {complaint.location} — {complaint.problem} (жалоба #{complaint_id})"
        await _notify_users(call.bot, [author_tid, *voter_tids], text)

    await refresh_worker_messages(call.bot, complaint_id)
    await call.answer(f"✅ Жалоба #{complaint_id} закрыта!")

    # Refresh the active list
    await cb_worker_active(call, user)


@router.callback_query(lambda c: c.data == "wm:stats")
async def cb_worker_stats(call: CallbackQuery, user: User) -> None:
    if not _ensure_worker(user):
        await call.answer("Недоступно.", show_alert=True)
        return

    from school_bot.database.session import SessionMaker

    now = datetime.now(timezone.utc)
    start_day = now.replace(hour=0, minute=0, second=0, microsecond=0)
    start_month = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)

    async with SessionMaker() as session:
        active = int(await session.scalar(
            select(func.count(Complaint.id)).where(
                Complaint.worker_id == user.id, Complaint.status == ComplaintStatus.pending,
            )
        ) or 0)
        resolved_total = int(await session.scalar(
            select(func.count(Complaint.id)).where(
                Complaint.worker_id == user.id, Complaint.status == ComplaintStatus.resolved,
            )
        ) or 0)
        today = int(await session.scalar(
            select(func.count(Complaint.id)).where(
                Complaint.worker_id == user.id,
                Complaint.status == ComplaintStatus.resolved,
                Complaint.resolved_at >= start_day,
            )
        ) or 0)
        month = int(await session.scalar(
            select(func.count(Complaint.id)).where(
                Complaint.worker_id == user.id,
                Complaint.status == ComplaintStatus.resolved,
                Complaint.resolved_at >= start_month,
            )
        ) or 0)

        rows = (await session.execute(
            select(Complaint.created_at, Complaint.resolved_at).where(
                Complaint.worker_id == user.id,
                Complaint.status == ComplaintStatus.resolved,
                Complaint.resolved_at.isnot(None),
            )
        )).all()
        avg_min = 0.0
        if rows:
            deltas = []
            for ca, ra in rows:
                if ca and ra:
                    if ca.tzinfo is None:
                        ca = ca.replace(tzinfo=timezone.utc)
                    if ra.tzinfo is None:
                        ra = ra.replace(tzinfo=timezone.utc)
                    deltas.append((ra - ca).total_seconds())
            if deltas:
                avg_min = sum(deltas) / len(deltas) / 60

    text = (
        f"📊 <b>Моя статистика</b>\n\n"
        f"⏳ В работе: {active}\n"
        f"✅ Решено всего: {resolved_total}\n"
        f"📅 Сегодня: {today}\n"
        f"📅 За месяц: {month}\n"
        f"⏱ Среднее время: {_fmt_avg(avg_min)}"
    )

    await call.answer()
    if call.message:
        try:
            await call.message.edit_text(text, reply_markup=kb_worker_stats_back(), parse_mode="HTML")
        except Exception:
            await call.message.answer(text, reply_markup=kb_worker_stats_back(), parse_mode="HTML")


# ── /mywork shortcut ──────────────────────────────────────────────

@router.message(Command("mywork"))
async def cmd_mywork(message: Message, user: User) -> None:
    if not _ensure_worker(user):
        await message.answer("Команда доступна только сотрудникам.")
        return
    from school_bot.bot.handlers.auth import send_main_menu
    await send_main_menu(message, user)
