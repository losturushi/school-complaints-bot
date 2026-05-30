from __future__ import annotations

from dataclasses import dataclass

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder


@dataclass(frozen=True)
class ProblemOption:
    code: str
    title: str


REGISTERED_PLACE_CODE_PREFIX = "rp_"

PROBLEMS_BY_LOCATION_CODE: dict[str, list[ProblemOption]] = {
    "toilet": [
        ProblemOption("no_soap", "Нет мыла"),
        ProblemOption("no_paper", "Нет бумаги"),
        ProblemOption("dirty", "Очень грязно"),
        ProblemOption("broken_tap", "Не работает кран"),
        ProblemOption("other", "Другое"),
    ],
    "canteen": [
        ProblemOption("no_spoons", "Нет ложек"),
        ProblemOption("no_forks", "Нет вилок"),
        ProblemOption("dirty_tables", "Грязные столы"),
        ProblemOption("no_napkins", "Нет салфеток"),
        ProblemOption("other", "Другое"),
    ],
    "hall": [
        ProblemOption("trash", "Мусор"),
        ProblemOption("broken_furniture", "Сломана мебель"),
        ProblemOption("no_light", "Не работает свет"),
        ProblemOption("other", "Другое"),
    ],
    "corridor": [
        ProblemOption("trash", "Мусор"),
        ProblemOption("broken_furniture", "Сломана мебель"),
        ProblemOption("no_light", "Не работает свет"),
        ProblemOption("other", "Другое"),
    ],
    "cloakroom": [
        ProblemOption("mess", "Беспорядок/толкучка"),
        ProblemOption("broken_hooks", "Сломаны крючки/вешалки"),
        ProblemOption("lost_items", "Потерянные вещи/хранение"),
        ProblemOption("other", "Другое"),
    ],
    "library": [
        ProblemOption("closed", "Закрыто (нужно открыть)"),
        ProblemOption("noise", "Шумно/мешают заниматься"),
        ProblemOption("no_places", "Нет мест/стульев"),
        ProblemOption("other", "Другое"),
    ],
    "gym": [
        ProblemOption("dirty", "Грязно"),
        ProblemOption("broken_equipment", "Сломан инвентарь"),
        ProblemOption("cold_hot", "Слишком холодно/жарко"),
        ProblemOption("other", "Другое"),
    ],
    "physics": [
        ProblemOption("broken_equipment", "Не работает оборудование"),
        ProblemOption("dirty", "Грязно"),
        ProblemOption("no_ventilation", "Плохая вентиляция"),
        ProblemOption("other", "Другое"),
    ],
    "chemistry": [
        ProblemOption("bad_smell", "Запах/проветривание"),
        ProblemOption("broken_equipment", "Не работает оборудование"),
        ProblemOption("dirty", "Грязно"),
        ProblemOption("other", "Другое"),
    ],
    "assembly": [
        ProblemOption("no_sound", "Плохой звук/микрофон"),
        ProblemOption("no_light", "Плохой свет"),
        ProblemOption("dirty", "Грязно"),
        ProblemOption("other", "Другое"),
    ],
    "administration": [
        ProblemOption("queue", "Очередь/организация приема"),
        ProblemOption("rude", "Грубость/некорректное общение"),
        ProblemOption("closed", "Закрыто (нужно открыть)"),
        ProblemOption("other", "Другое"),
    ],
}

CUSTOM_LOCATION_PROBLEMS: list[ProblemOption] = [
    ProblemOption("trash", "Мусор"),
    ProblemOption("dirty", "Грязно"),
    ProblemOption("broken", "Поломка/неисправность"),
    ProblemOption("other", "Другое"),
]


def build_registered_place_code(place_id: int) -> str:
    return f"{REGISTERED_PLACE_CODE_PREFIX}{place_id}"


def parse_registered_place_code(location_code: str) -> int | None:
    if not location_code.startswith(REGISTERED_PLACE_CODE_PREFIX):
        return None
    suffix = location_code.removeprefix(REGISTERED_PLACE_CODE_PREFIX)
    if not suffix.isdigit():
        return None
    return int(suffix)


def _problem_options_for_location(location_code: str) -> list[ProblemOption]:
    return PROBLEMS_BY_LOCATION_CODE.get(location_code, CUSTOM_LOCATION_PROBLEMS)


def kb_choose_floor(floors: list[int]) -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    for fl in floors:
        b.button(text=f"{fl} этаж", callback_data=f"st_floor:{fl}")
    b.adjust(2)
    b.row(InlineKeyboardButton(text="🏠 В меню", callback_data="mn:home"))
    return b.as_markup()


def kb_choose_location(floor: int, extra_locations: list[tuple[str, str]] | None = None) -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    for code, title in (extra_locations or []):
        b.add(InlineKeyboardButton(text=title, callback_data=f"st_loc:{floor}:{code}"))
    b.adjust(2, 2)
    b.row(
        InlineKeyboardButton(text="🔙 Назад", callback_data="st_start"),
        InlineKeyboardButton(text="🏠 В меню", callback_data="mn:home"),
    )
    return b.as_markup()


def kb_choose_problem(
    location_code: str,
    floor: int,
    options: list[ProblemOption] | None = None,
) -> InlineKeyboardMarkup:
    if options is None:
        options = _problem_options_for_location(location_code)
    b = InlineKeyboardBuilder()
    for opt in options:
        b.add(InlineKeyboardButton(text=opt.title, callback_data=f"st_prob:{location_code}:{opt.code}"))
    b.adjust(2, 2, 1)
    b.row(
        InlineKeyboardButton(text="🔙 Назад", callback_data=f"st_floor:{floor}"),
        InlineKeyboardButton(text="🏠 В меню", callback_data="mn:home"),
    )
    return b.as_markup()


def kb_confirm_send(floor: int, location_code: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="✅ Отправить", callback_data="st_send"),
            ],
            [
                InlineKeyboardButton(text="🔙 Назад", callback_data=f"st_loc:{floor}:{location_code}"),
                InlineKeyboardButton(text="🏠 В меню", callback_data="mn:home"),
            ],
        ]
    )


def kb_vote(complaint_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="👍 Меня тоже касается", callback_data=f"st_vote:{complaint_id}")],
            [InlineKeyboardButton(text="🏠 В меню", callback_data="mn:home")],
        ]
    )


def kb_my_complaints(page: int, total_pages: int) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    # Пагинация показывается только когда страниц больше одной.
    if total_pages > 1:
        nav_row: list[InlineKeyboardButton] = []
        if page > 0:
            nav_row.append(InlineKeyboardButton(text="⬅️", callback_data=f"st_pg:{page - 1}"))
        nav_row.append(InlineKeyboardButton(text=f"{page + 1}/{total_pages}", callback_data="noop"))
        if page < total_pages - 1:
            nav_row.append(InlineKeyboardButton(text="➡️", callback_data=f"st_pg:{page + 1}"))
        rows.append(nav_row)
    rows.append([InlineKeyboardButton(text="🏠 В меню", callback_data="mn:home")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def resolve_location_title(floor: int, location_code: str) -> str | None:
    _ = (floor, location_code)
    return None


def resolve_problem_title(location_code: str, problem_code: str) -> str | None:
    for opt in _problem_options_for_location(location_code):
        if opt.code == problem_code:
            return opt.title
    return None
