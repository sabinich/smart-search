from types import SimpleNamespace

from searchapp.llms_full import render_llms_full

ROW = {
    "offer_id": "100705",
    "title": "Cactus ABS d1.75mm 0.75kg",
    "vendor": "Cactus",
    "price": 1059,
    "currency": "RUB",
    "available": True,
    "license_type": None,
    "duration": None,
    "platform": None,
    "url": "https://store.softline.ru/cactus/cs-3d-abs-750-orange-100705/",
    "description": "ABS-пластик &nbsp;для 3D принтера.",
    "category": "Материалы",
    "category_path": "Оборудование / 3D / Материалы",
}


def conn_with(rows):
    return SimpleNamespace(execute=lambda sql, params: SimpleNamespace(fetchall=lambda: rows))


def test_render_real_cards():
    text = render_llms_full(conn_with([ROW]), 50)
    assert "## 1. Cactus ABS" in text
    assert "100705" in text
    assert "1059 RUB" in text
    assert "https://store.softline.ru/cactus/" in text
    assert "&nbsp;" not in text


def test_render_empty_catalog():
    text = render_llms_full(conn_with([]), 50)
    assert "Cards: 0" in text
