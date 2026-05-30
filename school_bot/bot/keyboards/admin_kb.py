from __future__ import annotations

from enum import StrEnum

from aiogram.filters.callback_data import CallbackData
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

# ── /users navigation ──────────────────────────────────────────────

class UsersNav(StrEnum):
    root = "root"
    workers = "workers"
    students = "students"
    admins = "admins"
    class_list = "class"
    view = "view"            # payload = user.id
    delete = "del"           # payload = user.id
    confirm_delete = "cdel"  # payload = user.id
    ban = "ban"              # payload = user.id
    ban_apply = "bana"       # payload = user.id_duration


class UsersAction(CallbackData, prefix="usr"):
    nav: UsersNav
    payload: str = ""


def kb_users_root(
    workers_n: int,
    students_n: int,
    admins_n: int,
    *,
    include_staff: bool = True,
) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    if include_staff:
        rows.append([InlineKeyboardButton(
            text=f"👷 Работники ({workers_n})",
            callback_data=UsersAction(nav=UsersNav.workers).pack(),
        )])
    rows.extend([
        [InlineKeyboardButton(
            text=f"🎓 Ученики ({students_n})",
            callback_data=UsersAction(nav=UsersNav.students).pack(),
        )],
    ])
    if include_staff:
        rows.append(
        [InlineKeyboardButton(
            text=f"👑 Администраторы ({admins_n})",
            callback_data=UsersAction(nav=UsersNav.admins).pack(),
        )])
    rows.append([InlineKeyboardButton(text="🏠 В меню", callback_data="mn:home")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def kb_user_list(users: list[tuple[int, str]], back_nav: UsersNav, back_payload: str = "") -> InlineKeyboardMarkup:
    """List of users as buttons. Each opens a user card."""
    rows = [
        [InlineKeyboardButton(
            text=name,
            callback_data=UsersAction(nav=UsersNav.view, payload=str(uid)).pack(),
        )]
        for uid, name in users
    ]
    rows.append([
        InlineKeyboardButton(
            text="🔙 Назад",
            callback_data=UsersAction(nav=back_nav, payload=back_payload).pack(),
        ),
    ])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def kb_class_list(classes: list[tuple[str, int]]) -> InlineKeyboardMarkup:
    """Grid of class buttons, 3 per row."""
    rows: list[list[InlineKeyboardButton]] = []
    row: list[InlineKeyboardButton] = []
    for cls_name, cnt in classes:
        row.append(InlineKeyboardButton(
            text=f"{cls_name} ({cnt})",
            callback_data=UsersAction(nav=UsersNav.class_list, payload=cls_name).pack(),
        ))
        if len(row) == 3:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    rows.append([InlineKeyboardButton(
        text="🔙 Назад",
        callback_data=UsersAction(nav=UsersNav.root).pack(),
    )])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def kb_student_class_list(students: list[tuple[int, str]], class_name: str) -> InlineKeyboardMarkup:
    """Students in a class as clickable buttons."""
    rows = [
        [InlineKeyboardButton(
            text=name,
            callback_data=UsersAction(nav=UsersNav.view, payload=str(uid)).pack(),
        )]
        for uid, name in students
    ]
    rows.append([InlineKeyboardButton(
        text="🔙 Назад",
        callback_data=UsersAction(nav=UsersNav.students).pack(),
    )])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def kb_user_card(
    user_id: int,
    stats_cb: str | None,
    back_cb: str,
    *,
    can_delete: bool = True,
    can_ban: bool = False,
    is_banned: bool = False,
) -> InlineKeyboardMarkup:
    """User card with available moderation actions."""
    rows: list[list[InlineKeyboardButton]] = []
    first_row: list[InlineKeyboardButton] = []
    if stats_cb is not None:
        first_row.append(InlineKeyboardButton(text="📊 Статистика", callback_data=stats_cb))
    if can_ban:
        first_row.append(InlineKeyboardButton(
            text="🚫 Изменить бан" if is_banned else "🚫 Забанить",
            callback_data=UsersAction(nav=UsersNav.ban, payload=str(user_id)).pack(),
        ))
    if first_row:
        rows.append(first_row)
    if can_delete:
        rows.append([InlineKeyboardButton(
            text="🗑 Удалить",
            callback_data=UsersAction(nav=UsersNav.delete, payload=str(user_id)).pack(),
        )])
    rows.append([InlineKeyboardButton(text="🔙 Назад", callback_data=back_cb)])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def kb_ban_duration(user_id: int, back_cb: str, *, is_banned: bool) -> InlineKeyboardMarkup:
    rows = [
        [
            InlineKeyboardButton(
                text="1 день",
                callback_data=UsersAction(nav=UsersNav.ban_apply, payload=f"{user_id}_1d").pack(),
            ),
            InlineKeyboardButton(
                text="7 дней",
                callback_data=UsersAction(nav=UsersNav.ban_apply, payload=f"{user_id}_7d").pack(),
            ),
        ],
        [
            InlineKeyboardButton(
                text="30 дней",
                callback_data=UsersAction(nav=UsersNav.ban_apply, payload=f"{user_id}_30d").pack(),
            ),
            InlineKeyboardButton(
                text="Навсегда",
                callback_data=UsersAction(nav=UsersNav.ban_apply, payload=f"{user_id}_forever").pack(),
            ),
        ],
    ]
    if is_banned:
        rows.append([InlineKeyboardButton(
            text="✅ Снять бан",
            callback_data=UsersAction(nav=UsersNav.ban_apply, payload=f"{user_id}_unban").pack(),
        )])
    rows.append([InlineKeyboardButton(text="🔙 Назад", callback_data=back_cb)])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def kb_delete_confirm(user_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(
                text="✅ Да, удалить",
                callback_data=UsersAction(nav=UsersNav.confirm_delete, payload=str(user_id)).pack(),
            ),
            InlineKeyboardButton(
                text="❌ Отмена",
                callback_data=UsersAction(nav=UsersNav.view, payload=str(user_id)).pack(),
            ),
        ],
    ])


# ── /stats navigation ──────────────────────────────────────────────

class StatsNav(StrEnum):
    root = "root"
    pick_worker = "pw"
    pick_student_class = "psc"
    pick_student = "ps"
    pick_class = "pc"
    show_worker = "sw"
    show_student = "ss"
    show_class = "sc"


class StatsAction(CallbackData, prefix="st"):
    nav: StatsNav
    payload: str = ""


def kb_stats_root() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(
            text="👷 По работнику",
            callback_data=StatsAction(nav=StatsNav.pick_worker).pack(),
        )],
        [InlineKeyboardButton(
            text="🎓 По ученику",
            callback_data=StatsAction(nav=StatsNav.pick_student_class).pack(),
        )],
        [InlineKeyboardButton(
            text="🏫 По классу",
            callback_data=StatsAction(nav=StatsNav.pick_class).pack(),
        )],
        [InlineKeyboardButton(text="🏠 В меню", callback_data="mn:home")],
    ])


def kb_stats_worker_list(workers: list[tuple[int, str]]) -> InlineKeyboardMarkup:
    rows = [
        [InlineKeyboardButton(
            text=name,
            callback_data=StatsAction(nav=StatsNav.show_worker, payload=str(uid)).pack(),
        )]
        for uid, name in workers
    ]
    rows.append([InlineKeyboardButton(
        text="🔙 Назад",
        callback_data=StatsAction(nav=StatsNav.root).pack(),
    )])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def kb_stats_class_picker(classes: list[str], target: StatsNav) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    row: list[InlineKeyboardButton] = []
    for cls in classes:
        row.append(InlineKeyboardButton(
            text=cls,
            callback_data=StatsAction(nav=target, payload=cls).pack(),
        ))
        if len(row) == 3:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    rows.append([InlineKeyboardButton(
        text="🔙 Назад",
        callback_data=StatsAction(nav=StatsNav.root).pack(),
    )])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def kb_stats_student_list(students: list[tuple[int, str]]) -> InlineKeyboardMarkup:
    rows = [
        [InlineKeyboardButton(
            text=name,
            callback_data=StatsAction(nav=StatsNav.show_student, payload=str(uid)).pack(),
        )]
        for uid, name in students
    ]
    rows.append([InlineKeyboardButton(
        text="🔙 Назад",
        callback_data=StatsAction(nav=StatsNav.pick_student_class).pack(),
    )])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def kb_stats_back(nav: StatsNav) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(
            text="🔙 Назад",
            callback_data=StatsAction(nav=nav).pack(),
        )],
    ])


# ── QR-code generation ─────────────────────────────────────────────

def kb_qr_floors(floors: list[int]) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    row: list[InlineKeyboardButton] = []
    for fl in floors:
        row.append(InlineKeyboardButton(text=f"{fl} этаж", callback_data=f"adm:qr:{fl}"))
        if len(row) == 2:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    rows.append([InlineKeyboardButton(text="🏠 В меню", callback_data="mn:home")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def kb_qr_locations(floor: int, extra_locations: list[tuple[str, str]] | None = None) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    for code, title in (extra_locations or []):
        rows.append([InlineKeyboardButton(
            text=title,
            callback_data=f"adm:qr:{floor}:{code}",
        )])
    rows.append([
        InlineKeyboardButton(text="🔙 Назад", callback_data="adm:qr"),
        InlineKeyboardButton(text="🏠 В меню", callback_data="mn:home"),
    ])
    return InlineKeyboardMarkup(inline_keyboard=rows)


# ── Dashboard period picker ────────────────────────────────────────

def kb_dashboard_period() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="📅 Неделя", callback_data="adm:dash:week"),
            InlineKeyboardButton(text="📅 Месяц", callback_data="adm:dash:month"),
            InlineKeyboardButton(text="📅 Год", callback_data="adm:dash:year"),
        ],
        [InlineKeyboardButton(text="🏠 В меню", callback_data="mn:home")],
    ])


def kb_place_delete_picker(floor: int, places: list[tuple[int, str]], next_floor: int) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    for place_id, title in places:
        rows.append([InlineKeyboardButton(
            text=title,
            callback_data=f"adm:place:delete:pick:{floor}:{place_id}",
        )])
    rows.append([InlineKeyboardButton(
        text=f"🧹 Удалить этаж {floor}",
        callback_data=f"adm:place:delete:dropfloor:{floor}",
    )])
    rows.append([InlineKeyboardButton(text="🏠 В меню", callback_data="mn:home")])
    rows.append([InlineKeyboardButton(
        text=f"🏢 Переключить этаж ({next_floor})",
        callback_data=f"adm:place:delete:floor:{next_floor}",
    )])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def kb_place_delete_confirm(floor: int, place_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(
                text="✅ Подтвердить",
                callback_data=f"adm:place:delete:confirm:{floor}:{place_id}",
            ),
            InlineKeyboardButton(
                text="❌ Отмена",
                callback_data=f"adm:place:delete:floor:{floor}",
            ),
        ],
    ])


# ── Problem editor (per place) ─────────────────────────────────────

def kb_problem_floors(floors: list[int]) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    row: list[InlineKeyboardButton] = []
    for fl in floors:
        row.append(InlineKeyboardButton(text=f"{fl} этаж", callback_data=f"adm:prob:floor:{fl}"))
        if len(row) == 2:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    rows.append([InlineKeyboardButton(text="🏠 В меню", callback_data="mn:home")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def kb_problem_places(floor: int, places: list[tuple[int, str]]) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    for place_id, title in places:
        rows.append([InlineKeyboardButton(
            text=title,
            callback_data=f"adm:prob:place:{floor}:{place_id}",
        )])
    rows.append([InlineKeyboardButton(text="🔙 К этажам", callback_data="adm:prob")])
    rows.append([InlineKeyboardButton(text="🏠 В меню", callback_data="mn:home")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def kb_problem_editor(
    floor: int,
    place_id: int,
    items: list[tuple[str, str]],
    has_custom: bool,
) -> InlineKeyboardMarkup:
    """items: list of (code, title). For custom problems code is the DB id."""
    rows: list[list[InlineKeyboardButton]] = []
    for code, title in items:
        if has_custom:
            rows.append([InlineKeyboardButton(
                text=f"🗑 {title}",
                callback_data=f"adm:prob:del:{floor}:{place_id}:{code}",
            )])
        else:
            rows.append([InlineKeyboardButton(text=f"• {title}", callback_data="noop")])
    rows.append([InlineKeyboardButton(
        text="➕ Добавить проблему",
        callback_data=f"adm:prob:add:{floor}:{place_id}",
    )])
    if not has_custom:
        rows.append([InlineKeyboardButton(
            text="📋 Редактировать стандартные",
            callback_data=f"adm:prob:seed:{floor}:{place_id}",
        )])
    rows.append([InlineKeyboardButton(text="🔙 К местам", callback_data=f"adm:prob:floor:{floor}")])
    rows.append([InlineKeyboardButton(text="🏠 В меню", callback_data="mn:home")])
    return InlineKeyboardMarkup(inline_keyboard=rows)
