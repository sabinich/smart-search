from searchapp.llms_store import render_store_llms_full, render_store_llms_txt

PROMO_ROW = {
    "offer_id": "111", "title": "Astra Linux Special Edition", "vendor": "Astra",
    "price": 1000, "currency": "RUB", "available": True, "license_type": "полная версия",
    "duration": "12 мес.", "platform": "linux", "url": "https://store.softline.ru/astra/111/",
    "description": "Сертифицированная ОС.", "root_name": "Операционные системы",
}
CATEGORY_ROW = {
    "offer_id": "222", "title": "Коммутатор", "vendor": "Vendor",
    "price": 2000, "currency": "RUB", "available": True, "license_type": None,
    "duration": None, "platform": None, "url": "https://store.softline.ru/net/222/",
    "description": "Сетевое оборудование.", "root_name": "Сетевое оборудование",
}


class FakeConn:
    def __init__(self):
        self.sql = ""

    def execute(self, sql, params=None):
        self.sql = sql
        return self

    def fetchall(self):
        return [PROMO_ROW] if "-- store-llms-promo" in self.sql else [CATEGORY_ROW]


def test_store_index_mentions_agent_entry():
    text = render_store_llms_txt()
    assert "https://forge.sabini.ch/mcp" in text
    assert "https://forge.sabini.ch/ai" in text
    assert "https://forge.sabini.ch/llms-full.txt" in text
    assert "https://store.softline.ru/specials/" in text


def test_store_full_has_promos_and_categories():
    text = render_store_llms_full(FakeConn(), per_promo=1, per_category=1)
    assert "## Special offers" in text
    assert "### Astra Linux" in text
    assert "## Categories" in text
    assert "### Сетевое оборудование" in text
    assert "111" in text and "222" in text
    assert text.count("- **offer_id:**") == 2
