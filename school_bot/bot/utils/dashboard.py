"""
PNG-dashboard generator.

Produces a ~1200x1600 dark-themed statistics image:
  - metric cards (total / resolved / spam / open)
  - average resolution time
  - complaints dynamics chart (by day / week / month)
  - complaints by floor (horizontal bar)
  - top-5 workers
  - top-5 classes
  - status donut chart
"""

from __future__ import annotations

import io
import math
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Literal

import matplotlib
matplotlib.use("Agg")

import matplotlib.pyplot as plt
import matplotlib.patches as mpatches
from matplotlib.figure import Figure
from PIL import Image, ImageDraw, ImageFont

from sqlalchemy import func, select, case, extract
from sqlalchemy.ext.asyncio import AsyncSession

from school_bot.database.models import Complaint, ComplaintStatus, ComplaintVote, User

# ── colour palette ──────────────────────────────────────────────────
BG_TOP = (26, 26, 46)       # #1a1a2e
BG_BOT = (22, 33, 62)       # #16213e
CARD_BG = (30, 39, 73)      # #1e2749
CARD_GLOW = (0, 210, 255, 25)

WHITE = "#ffffff"
MUTED = "#8892b0"
ACCENT_GREEN = "#00d2ff"
ACCENT_RED = "#ff6b6b"
ACCENT_YELLOW = "#feca57"
ACCENT_PURPLE = "#a29bfe"
ACCENT_ORANGE = "#fdcb6e"

Period = Literal["week", "month", "year"]


# ── data structures ────────────────────────────────────────────────
@dataclass
class DashboardData:
    period_label: str = ""
    total: int = 0
    resolved: int = 0
    spam: int = 0
    opened: int = 0
    avg_resolve_minutes: float = 0.0
    dynamics_labels: list[str] = field(default_factory=list)
    dynamics_total: list[int] = field(default_factory=list)
    dynamics_resolved: list[int] = field(default_factory=list)
    floors: dict[int, int] = field(default_factory=dict)
    top_workers: list[tuple[str, int]] = field(default_factory=list)
    top_classes: list[tuple[str, int]] = field(default_factory=list)


# ── DB queries ─────────────────────────────────────────────────────
def _period_bounds(period: Period) -> tuple[datetime, datetime, str]:
    now = datetime.now(timezone.utc)
    if period == "week":
        start = (now - timedelta(days=now.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)
        label = f"{start.strftime('%d.%m')} – {now.strftime('%d.%m.%Y')}"
    elif period == "month":
        start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        label = now.strftime("%B %Y")
    else:
        start = now.replace(month=1, day=1, hour=0, minute=0, second=0, microsecond=0)
        label = now.strftime("%Y")
    return start, now, label


async def fetch_dashboard_data(session: AsyncSession, period: Period) -> DashboardData:
    start, now, period_label = _period_bounds(period)
    d = DashboardData(period_label=period_label)

    base = select(Complaint).where(Complaint.created_at >= start)

    # ── cards ──
    d.total = int(await session.scalar(
        select(func.count(Complaint.id)).where(Complaint.created_at >= start)
    ) or 0)
    d.resolved = int(await session.scalar(
        select(func.count(Complaint.id)).where(
            Complaint.created_at >= start,
            Complaint.status == ComplaintStatus.resolved,
        )
    ) or 0)
    d.spam = int(await session.scalar(
        select(func.count(Complaint.id)).where(
            Complaint.created_at >= start,
            Complaint.is_spam == True,
        )
    ) or 0)
    d.opened = int(await session.scalar(
        select(func.count(Complaint.id)).where(
            Complaint.created_at >= start,
            Complaint.status == ComplaintStatus.pending,
        )
    ) or 0)

    # ── avg resolve time (in seconds → minutes) ──
    # SQLite doesn't support EXTRACT on intervals; compute in Python.
    resolved_rows = (await session.execute(
        select(Complaint.created_at, Complaint.resolved_at).where(
            Complaint.created_at >= start,
            Complaint.status == ComplaintStatus.resolved,
            Complaint.resolved_at.isnot(None),
        )
    )).all()
    if resolved_rows:
        deltas = []
        for created, resolved in resolved_rows:
            if created and resolved:
                if created.tzinfo is None:
                    created = created.replace(tzinfo=timezone.utc)
                if resolved.tzinfo is None:
                    resolved = resolved.replace(tzinfo=timezone.utc)
                deltas.append((resolved - created).total_seconds())
        d.avg_resolve_minutes = (sum(deltas) / len(deltas) / 60) if deltas else 0

    # ── dynamics ──
    all_complaints = (await session.execute(
        select(Complaint.created_at, Complaint.status).where(Complaint.created_at >= start)
    )).all()

    if period == "week":
        buckets: dict[str, list[int]] = {}
        day_names = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"]
        for i in range(7):
            day = start + timedelta(days=i)
            key = day.strftime("%Y-%m-%d")
            buckets[key] = [0, 0]  # total, resolved
        for created_at, status in all_complaints:
            if created_at.tzinfo is None:
                created_at = created_at.replace(tzinfo=timezone.utc)
            key = created_at.strftime("%Y-%m-%d")
            if key in buckets:
                buckets[key][0] += 1
                if status == ComplaintStatus.resolved:
                    buckets[key][1] += 1
        for i, key in enumerate(sorted(buckets.keys())):
            d.dynamics_labels.append(day_names[i % 7])
            d.dynamics_total.append(buckets[key][0])
            d.dynamics_resolved.append(buckets[key][1])

    elif period == "month":
        # group by week number within month
        weeks: dict[int, list[int]] = {}
        for created_at, status in all_complaints:
            if created_at.tzinfo is None:
                created_at = created_at.replace(tzinfo=timezone.utc)
            week_num = (created_at.day - 1) // 7 + 1
            if week_num not in weeks:
                weeks[week_num] = [0, 0]
            weeks[week_num][0] += 1
            if status == ComplaintStatus.resolved:
                weeks[week_num][1] += 1
        for wn in sorted(weeks.keys()):
            d.dynamics_labels.append(f"Нед {wn}")
            d.dynamics_total.append(weeks[wn][0])
            d.dynamics_resolved.append(weeks[wn][1])

    else:  # year
        months_ru = ["Янв", "Фев", "Мар", "Апр", "Май", "Июн",
                     "Июл", "Авг", "Сен", "Окт", "Ноя", "Дек"]
        month_data: dict[int, list[int]] = {}
        for created_at, status in all_complaints:
            if created_at.tzinfo is None:
                created_at = created_at.replace(tzinfo=timezone.utc)
            m = created_at.month
            if m not in month_data:
                month_data[m] = [0, 0]
            month_data[m][0] += 1
            if status == ComplaintStatus.resolved:
                month_data[m][1] += 1
        for m in range(1, 13):
            if m in month_data:
                d.dynamics_labels.append(months_ru[m - 1])
                d.dynamics_total.append(month_data[m][0])
                d.dynamics_resolved.append(month_data[m][1])

    # ── by floor ──
    floor_rows = (await session.execute(
        select(Complaint.floor, func.count(Complaint.id))
        .where(Complaint.created_at >= start)
        .group_by(Complaint.floor)
        .order_by(Complaint.floor)
    )).all()
    d.floors = {int(f): int(c) for f, c in floor_rows}

    # ── top workers ──
    worker_rows = (await session.execute(
        select(User.full_name, func.count(Complaint.id))
        .join(Complaint, Complaint.worker_id == User.id)
        .where(
            Complaint.created_at >= start,
            Complaint.status == ComplaintStatus.resolved,
        )
        .group_by(User.id, User.full_name)
        .order_by(func.count(Complaint.id).desc())
        .limit(5)
    )).all()
    d.top_workers = [(name, int(cnt)) for name, cnt in worker_rows]

    # ── top classes ──
    class_rows = (await session.execute(
        select(User.class_name, func.count(Complaint.id))
        .join(Complaint, Complaint.student_id == User.id)
        .where(
            Complaint.created_at >= start,
            User.class_name.isnot(None),
        )
        .group_by(User.class_name)
        .order_by(func.count(Complaint.id).desc())
        .limit(5)
    )).all()
    d.top_classes = [(cls or "—", int(cnt)) for cls, cnt in class_rows]

    return d


# ── image rendering ───────────────────────────────────────────────
WIDTH = 1200
ROW_H = 60

def _try_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    names = [
        "Inter-Bold.ttf" if bold else "Inter-Regular.ttf",
        "Roboto-Bold.ttf" if bold else "Roboto-Regular.ttf",
        "DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf",
        "arial.ttf",
        "Arial.ttf",
    ]
    for n in names:
        try:
            return ImageFont.truetype(n, size)
        except (OSError, IOError):
            continue
    return ImageFont.load_default()


def _gradient_bg(w: int, h: int) -> Image.Image:
    img = Image.new("RGB", (w, h))
    draw = ImageDraw.Draw(img)
    for y in range(h):
        ratio = y / h
        r = int(BG_TOP[0] + (BG_BOT[0] - BG_TOP[0]) * ratio)
        g = int(BG_TOP[1] + (BG_BOT[1] - BG_TOP[1]) * ratio)
        b = int(BG_TOP[2] + (BG_BOT[2] - BG_TOP[2]) * ratio)
        draw.line([(0, y), (w, y)], fill=(r, g, b))
    return img


def _draw_rounded_rect(draw: ImageDraw.ImageDraw, xy: tuple, radius: int, fill: tuple) -> None:
    x0, y0, x1, y1 = xy
    draw.rounded_rectangle(xy, radius=radius, fill=fill)


def _make_chart_dynamics(data: DashboardData) -> Image.Image:
    fig, ax = plt.subplots(figsize=(10.5, 3.2), dpi=120)
    fig.patch.set_alpha(0)
    ax.set_facecolor("none")

    x = range(len(data.dynamics_labels))
    bar_width = 0.38

    bars_total = ax.bar(
        [i - bar_width / 2 for i in x], data.dynamics_total,
        width=bar_width, color="#4a5568", label="Всего", zorder=2,
        edgecolor="none", linewidth=0,
    )
    bars_resolved = ax.bar(
        [i + bar_width / 2 for i in x], data.dynamics_resolved,
        width=bar_width, color=ACCENT_GREEN, label="Решено", zorder=2,
        edgecolor="none", linewidth=0,
    )

    # value labels on bars
    for bar in bars_total:
        h = bar.get_height()
        if h > 0:
            ax.text(bar.get_x() + bar.get_width() / 2, h + 0.3,
                    str(int(h)), ha="center", va="bottom", color="#8892b0",
                    fontsize=9, fontweight="bold")
    for bar in bars_resolved:
        h = bar.get_height()
        if h > 0:
            ax.text(bar.get_x() + bar.get_width() / 2, h + 0.3,
                    str(int(h)), ha="center", va="bottom", color=ACCENT_GREEN,
                    fontsize=9, fontweight="bold")

    ax.set_xticks(list(x))
    ax.set_xticklabels(data.dynamics_labels, color="#8892b0", fontsize=10)
    ax.tick_params(axis="y", colors="#8892b0", labelsize=9)
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    ax.spines["left"].set_color("#2d3748")
    ax.spines["bottom"].set_color("#2d3748")
    ax.yaxis.grid(True, color="#2d3748", linewidth=0.5, zorder=0)
    ax.set_axisbelow(True)

    legend = ax.legend(loc="upper right", fontsize=9, frameon=False,
                       labelcolor="#8892b0")

    buf = io.BytesIO()
    fig.savefig(buf, format="png", transparent=True, bbox_inches="tight", pad_inches=0.1)
    plt.close(fig)
    buf.seek(0)
    return Image.open(buf).convert("RGBA")


def _make_chart_floors(data: DashboardData) -> Image.Image:
    if not data.floors:
        # empty placeholder
        img = Image.new("RGBA", (1, 1), (0, 0, 0, 0))
        return img

    fig, ax = plt.subplots(figsize=(10.5, max(1.5, len(data.floors) * 0.7)), dpi=120)
    fig.patch.set_alpha(0)
    ax.set_facecolor("none")

    floors = sorted(data.floors.keys())
    counts = [data.floors[f] for f in floors]
    labels = [f"{f} этаж" for f in floors]

    colors_floor = [ACCENT_PURPLE, ACCENT_GREEN, ACCENT_ORANGE, ACCENT_RED,
                    "#74b9ff", "#55efc4", "#fd79a8", "#636e72"]
    bar_colors = [colors_floor[i % len(colors_floor)] for i in range(len(floors))]

    bars = ax.barh(labels, counts, color=bar_colors, height=0.55, edgecolor="none", zorder=2)
    for bar, cnt in zip(bars, counts):
        ax.text(bar.get_width() + 0.3, bar.get_y() + bar.get_height() / 2,
                str(cnt), ha="left", va="center", color="#ffffff", fontsize=11, fontweight="bold")

    ax.tick_params(axis="y", colors="#8892b0", labelsize=11)
    ax.tick_params(axis="x", colors="#8892b0", labelsize=9)
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    ax.spines["left"].set_color("#2d3748")
    ax.spines["bottom"].set_color("#2d3748")
    ax.xaxis.grid(True, color="#2d3748", linewidth=0.5, zorder=0)
    ax.set_axisbelow(True)
    ax.invert_yaxis()

    buf = io.BytesIO()
    fig.savefig(buf, format="png", transparent=True, bbox_inches="tight", pad_inches=0.1)
    plt.close(fig)
    buf.seek(0)
    return Image.open(buf).convert("RGBA")


def _make_donut(data: DashboardData) -> Image.Image:
    values = [data.resolved, data.spam, data.opened]
    labels_d = ["Решено", "Спам", "Открыто"]
    colors = [ACCENT_GREEN, ACCENT_RED, ACCENT_YELLOW]

    # filter out zeros
    filtered = [(v, l, c) for v, l, c in zip(values, labels_d, colors) if v > 0]
    if not filtered:
        filtered = [(1, "Нет данных", "#4a5568")]

    vals = [x[0] for x in filtered]
    labs = [x[1] for x in filtered]
    cols = [x[2] for x in filtered]

    fig, ax = plt.subplots(figsize=(3.5, 3.5), dpi=120)
    fig.patch.set_alpha(0)
    ax.set_facecolor("none")

    wedges, texts, autotexts = ax.pie(
        vals, labels=None, colors=cols, autopct="%1.0f%%",
        startangle=90, pctdistance=0.78,
        wedgeprops={"width": 0.4, "edgecolor": "none"},
    )
    for at in autotexts:
        at.set_color("#ffffff")
        at.set_fontsize(11)
        at.set_fontweight("bold")

    legend = ax.legend(
        wedges, labs, loc="center", frameon=False,
        fontsize=10, labelcolor="#8892b0",
        bbox_to_anchor=(0.5, 0.5),
    )

    buf = io.BytesIO()
    fig.savefig(buf, format="png", transparent=True, bbox_inches="tight", pad_inches=0.05)
    plt.close(fig)
    buf.seek(0)
    return Image.open(buf).convert("RGBA")


def _fmt_avg_time(minutes: float) -> str:
    if minutes < 1:
        return "< 1 мин"
    hours = int(minutes // 60)
    mins = int(minutes % 60)
    if hours > 0:
        return f"{hours}ч {mins}мин"
    return f"{mins}мин"


def render_dashboard(data: DashboardData) -> bytes:
    """Compose all elements into a single PNG. Returns raw bytes."""
    font_big = _try_font(48, bold=True)
    font_title = _try_font(32, bold=True)
    font_section = _try_font(24, bold=True)
    font_medium = _try_font(20, bold=False)
    font_medium_b = _try_font(20, bold=True)
    font_small = _try_font(16, bold=False)
    font_label = _try_font(14, bold=False)
    font_footer = _try_font(13, bold=False)

    PAD = 50
    CARD_W = 235
    CARD_H = 120
    CARD_GAP = 30

    # pre-render charts
    chart_dynamics = _make_chart_dynamics(data)
    chart_floors = _make_chart_floors(data)
    chart_donut = _make_donut(data)

    # calculate total height
    y = PAD
    y += 50   # header
    y += 30   # spacing
    y += CARD_H  # cards
    y += 30   # spacing
    y += 40   # avg time
    y += 40   # spacing

    # dynamics section
    y += 35   # section title
    y += 15
    dyn_h = chart_dynamics.height
    y += dyn_h
    y += 40

    # floors section
    y += 35
    y += 15
    floor_h = chart_floors.height
    y += floor_h
    y += 40

    # top workers & top classes + donut — side by side with donut
    left_block_h = 0
    # top workers
    left_block_h += 35  # section title
    left_block_h += 10
    left_block_h += max(len(data.top_workers), 1) * 38
    left_block_h += 30
    # top classes
    left_block_h += 35
    left_block_h += 10
    left_block_h += max(len(data.top_classes), 1) * 38

    donut_h = chart_donut.height
    right_block_h = 35 + 15 + donut_h  # section title + gap + donut

    combined_h = max(left_block_h, right_block_h)
    y += combined_h
    y += 40

    # footer
    y += 25
    y += PAD

    HEIGHT = y

    # ── create background ──
    img = _gradient_bg(WIDTH, HEIGHT)
    draw = ImageDraw.Draw(img, "RGBA")

    cy = PAD

    # ── header ──
    draw.text((PAD, cy), "📊  ДАШБОРД ШКОЛЫ", fill="#ffffff", font=font_title)
    # period on the right
    bbox = font_medium.getbbox(data.period_label)
    pw = bbox[2] - bbox[0]
    draw.text((WIDTH - PAD - pw, cy + 8), data.period_label, fill=MUTED, font=font_medium)
    cy += 50 + 30

    # ── metric cards ──
    cards = [
        (str(data.total), "Всего", "#4a5568"),
        (str(data.resolved), "Решено", ACCENT_GREEN),
        (str(data.spam), "Спам", ACCENT_RED),
        (str(data.opened), "Открыто", ACCENT_YELLOW),
    ]
    total_cards_w = 4 * CARD_W + 3 * CARD_GAP
    start_x = (WIDTH - total_cards_w) // 2

    for i, (val, label, accent) in enumerate(cards):
        cx = start_x + i * (CARD_W + CARD_GAP)
        # glow
        draw.rounded_rectangle(
            (cx - 2, cy - 2, cx + CARD_W + 2, cy + CARD_H + 2),
            radius=18, fill=CARD_GLOW,
        )
        # card bg
        draw.rounded_rectangle(
            (cx, cy, cx + CARD_W, cy + CARD_H),
            radius=16, fill=CARD_BG,
        )
        # accent bar at top
        draw.rounded_rectangle(
            (cx, cy, cx + CARD_W, cy + 5),
            radius=2, fill=accent,
        )
        # value
        vbox = font_big.getbbox(val)
        vw = vbox[2] - vbox[0]
        draw.text((cx + (CARD_W - vw) // 2, cy + 22), val, fill="#ffffff", font=font_big)
        # label
        lbox = font_small.getbbox(label)
        lw = lbox[2] - lbox[0]
        draw.text((cx + (CARD_W - lw) // 2, cy + CARD_H - 30), label, fill=MUTED, font=font_small)

    cy += CARD_H + 30

    # ── avg resolve time ──
    avg_text = f"⏱  Среднее время решения: {_fmt_avg_time(data.avg_resolve_minutes)}"
    draw.text((PAD, cy), avg_text, fill="#ffffff", font=font_medium_b)
    cy += 40 + 40

    # ── dynamics chart ──
    draw.text((PAD, cy), "── Динамика жалоб", fill=ACCENT_GREEN, font=font_section)
    cy += 35 + 15
    img.paste(chart_dynamics, (PAD - 10, cy), chart_dynamics)
    cy += dyn_h + 40

    # ── floors chart ──
    draw.text((PAD, cy), "── Жалобы по этажам", fill=ACCENT_PURPLE, font=font_section)
    cy += 35 + 15
    img.paste(chart_floors, (PAD - 10, cy), chart_floors)
    cy += floor_h + 40

    # ── left column: top workers + top classes ──
    left_x = PAD
    right_x = WIDTH // 2 + 40
    combined_cy = cy

    # top workers
    medals = ["🥇", "🥈", "🥉", "4.", "5."]
    draw.text((left_x, cy), "── ТОП работников", fill=ACCENT_ORANGE, font=font_section)
    cy += 35 + 10
    if data.top_workers:
        for i, (name, cnt) in enumerate(data.top_workers):
            prefix = medals[i] if i < len(medals) else f"{i+1}."
            line = f"{prefix}  {name} — {cnt} решено"
            draw.text((left_x + 10, cy), line, fill="#ffffff", font=font_medium)
            cy += 38
    else:
        draw.text((left_x + 10, cy), "Нет данных", fill=MUTED, font=font_medium)
        cy += 38
    cy += 30

    # top classes
    fire = ["🔥", "  ", "  ", "  ", "  "]
    draw.text((left_x, cy), "── ТОП классов", fill=ACCENT_RED, font=font_section)
    cy += 35 + 10
    if data.top_classes:
        for i, (cls, cnt) in enumerate(data.top_classes):
            prefix = fire[i] if i < len(fire) else "  "
            suffix = _plural_complaints(cnt)
            line = f"{prefix}  {cls} — {cnt} {suffix}"
            draw.text((left_x + 10, cy), line, fill="#ffffff", font=font_medium)
            cy += 38
    else:
        draw.text((left_x + 10, cy), "Нет данных", fill=MUTED, font=font_medium)
        cy += 38

    # ── right column: donut ──
    donut_cy = combined_cy
    draw.text((right_x, donut_cy), "── Статусы", fill=ACCENT_YELLOW, font=font_section)
    donut_cy += 35 + 15
    # center donut in right half
    donut_x = right_x + (WIDTH // 2 - PAD - 40 - chart_donut.width) // 2
    img.paste(chart_donut, (donut_x, donut_cy), chart_donut)

    cy = max(cy, donut_cy + donut_h)
    cy += 40

    # ── footer ──
    now_str = datetime.now(timezone.utc).strftime("%d.%m.%Y %H:%M UTC")
    footer = f"school_bot  •  сгенерировано {now_str}"
    fbox = font_footer.getbbox(footer)
    fw = fbox[2] - fbox[0]
    draw.text(((WIDTH - fw) // 2, cy), footer, fill=MUTED, font=font_footer)

    # ── output ──
    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    buf.seek(0)
    return buf.getvalue()


def _plural_complaints(n: int) -> str:
    if 11 <= n % 100 <= 19:
        return "жалоб"
    mod = n % 10
    if mod == 1:
        return "жалоба"
    if 2 <= mod <= 4:
        return "жалобы"
    return "жалоб"


async def generate_dashboard_png(session: AsyncSession, period: Period = "week") -> bytes:
    """High-level entry: query DB + render PNG. Returns raw bytes."""
    data = await fetch_dashboard_data(session, period)
    return render_dashboard(data)
