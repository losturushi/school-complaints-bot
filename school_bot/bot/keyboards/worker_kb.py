from __future__ import annotations

from enum import StrEnum

from aiogram.filters.callback_data import CallbackData
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup


class WorkerAction(StrEnum):
    take = "take"
    done = "done"
    spam = "spam"


class ComplaintAction(CallbackData, prefix="wk"):
    action: WorkerAction
    complaint_id: int


def kb_new_complaint(complaint_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="✅ Взять в работу",
                    callback_data=ComplaintAction(action=WorkerAction.take, complaint_id=complaint_id).pack(),
                ),
                InlineKeyboardButton(
                    text="❌ Спам",
                    callback_data=ComplaintAction(action=WorkerAction.spam, complaint_id=complaint_id).pack(),
                ),
            ]
        ]
    )


def kb_in_work(complaint_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="🏁 Выполнено",
                    callback_data=ComplaintAction(action=WorkerAction.done, complaint_id=complaint_id).pack(),
                )
            ]
        ]
    )


def kb_worker_active(complaints: list[tuple[int, int, str, str]]) -> InlineKeyboardMarkup:
    """
    complaints: [(id, floor, location, problem), ...]
    Shows a ✅ button per complaint to mark done.
    """
    rows: list[list[InlineKeyboardButton]] = []
    for cid, floor, loc, prob in complaints:
        rows.append([
            InlineKeyboardButton(
                text=f"✅ #{cid}  {floor}эт. {loc}",
                callback_data=f"wm:done:{cid}",
            )
        ])
    rows.append([InlineKeyboardButton(text="🏠 В меню", callback_data="mn:home")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def kb_worker_stats_back() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="🏠 В меню", callback_data="mn:home")],
        ]
    )
