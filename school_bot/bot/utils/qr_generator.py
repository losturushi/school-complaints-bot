from __future__ import annotations

from io import BytesIO
from urllib.parse import quote

import qrcode

from school_bot.config import get_settings


def generate_qr(floor: int, location: str) -> bytes:
    settings = get_settings()
    if not settings.bot_username:
        raise RuntimeError("BOT_USERNAME не задан в .env")

    payload = f"qr_floor{floor}_{location}"
    deep_link = f"https://t.me/{settings.bot_username}?start={quote(payload)}"

    qr = qrcode.QRCode(
        version=None,
        error_correction=qrcode.constants.ERROR_CORRECT_M,
        box_size=10,
        border=2,
    )
    qr.add_data(deep_link)
    qr.make(fit=True)

    img = qr.make_image(fill_color="black", back_color="white")
    buf = BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()

