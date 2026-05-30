from __future__ import annotations

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from school_bot.bot.keyboards.admin_kb import (
    StatsAction, StatsNav, UsersAction, UsersNav,
)

MENU_CB = "mn:home"


def kb_student_menu() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📝 Оставить жалобу", callback_data="st_start")],
        [InlineKeyboardButton(text="📋 Мои жалобы", callback_data="st_my")],
    ])


def kb_worker_menu(active_count: int) -> InlineKeyboardMarkup:
    label = f"📋 Мои активные ({active_count})"
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=label, callback_data="wm:active")],
        [InlineKeyboardButton(
            text="👥 Пользователи",
            callback_data=UsersAction(nav=UsersNav.root).pack(),
        )],
        [InlineKeyboardButton(text="📊 Моя статистика", callback_data="wm:stats")],
    ])


def kb_admin_menu(*, is_super_admin: bool = False) -> InlineKeyboardMarkup:
    rows = [
        [InlineKeyboardButton(
            text="👥 Пользователи",
            callback_data=UsersAction(nav=UsersNav.root).pack(),
        )],
        [InlineKeyboardButton(
            text="📊 Статистика",
            callback_data=StatsAction(nav=StatsNav.root).pack(),
        )],
        [InlineKeyboardButton(text="📈 Дашборд", callback_data="adm:dash")],
        [InlineKeyboardButton(text="📱 QR-коды", callback_data="adm:qr")],
        [InlineKeyboardButton(text="🔑 Генерация ключей", callback_data="adm:keys")],
    ]
    if is_super_admin:
        rows.append([InlineKeyboardButton(text="🏢 Регистрация этажа", callback_data="adm:floor:new")])
        rows.append([InlineKeyboardButton(text="📍 Регистрация места", callback_data="adm:place:new")])
        rows.append([InlineKeyboardButton(text="🗑 Удаление места", callback_data="adm:place:delete")])
        rows.append([InlineKeyboardButton(text="❗ Проблемы мест", callback_data="adm:prob")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def menu_text_student(full_name: str, class_name: str | None) -> str:
    cls = f" ({class_name})" if class_name else ""
    return f"🏫 <b>Школьный бот</b>\nПривет, {full_name}{cls}!"


def menu_text_worker(full_name: str) -> str:
    return f"🔧 <b>Панель сотрудника</b>\nПривет, {full_name}!"


def menu_text_admin(full_name: str) -> str:
    return f"👑 <b>Панель администратора</b>\nПривет, {full_name}!"
