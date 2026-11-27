"""Offer-level campaigns confirmed on the retailer's public conditions page."""

from datetime import date, datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

from .feed import safe_url
from .normalize import text_key


_MOSCOW = ZoneInfo("Europe/Moscow")
_USERGATE = "https://store.softline.ru/specials/detail/50-skidka-na-usergate-ngfw-s100/"
_ACTIVE = {
    "528070": ("https://store.softline.ru/entensys/-528070/", "без ограничений", 229000),
    "528071": ("https://store.softline.ru/entensys/-528071/", "как 1-ая нода", 229000),
    "528072": ("https://store.softline.ru/entensys/-528072/", "как 2-я нода", 213000),
}
_START = date(2026, 4, 1)
_END = date(2026, 12, 31)


def offer_promotion(row, *, today=None):
    info = _ACTIVE.get(str(row.get("offer_id")))
    if not info or row.get("availability") is not True or row.get("currency") != "RUB":
        return None
    expected_url, title_marker, expected_amount = info
    day = today or datetime.now(_MOSCOW).date()
    if (_START <= day <= _END and text_key(row.get("vendor")) == "usergate"
            and title_marker in text_key(row.get("title"))
            and safe_url(row.get("url")) == expected_url and row.get("price") == Decimal(expected_amount)):
        return {"title": "Акция Softline", "url": _USERGATE, "ends_on": _END.isoformat()}
    return None


def mark_promotion(card):
    promo = offer_promotion(card)
    return {**card, "promotion": promo} if promo else card
