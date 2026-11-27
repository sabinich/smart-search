import os

import psycopg
import pytest
from psycopg.rows import dict_row

from searchapp.catalog_intent import catalogue_topics, focused_terms, topic_candidates
from searchapp.normalize import interpret
from searchapp.search import effective_filters
from searchapp.suggestions import literal_prefix, token_prefix


def test_focused_terms_keep_the_bought_object_and_preserve_unknown_names():
    phrase = 'Свитчи уже стоят. Нужны модули SFP+ для оптики между шкафами.'
    result = focused_terms(phrase)
    assert 'трансиверы' in result and 'свитчи' not in result
    assert 'thinkpad' in focused_terms('Подберите ноутбук ThinkPad для работы')


def test_taxonomy_requires_a_distinct_winner_or_returns_a_question():
    def row(name, score):
        return {'name': name, 'kind': 'hardware', 'score': score}

    assert [x.label for x in topic_candidates([row('Сетевые карты', 18), row('Адаптеры Wi-Fi', 11)])] == ['Сетевые карты']
    assert len(topic_candidates([row('Мониторы', 16), row('Кронштейны', 15)])) == 2
    assert not topic_candidates([row('Прочие аксессуары', 6)])


def test_single_category_word_does_not_drop_other_product_requirements():
    dsn = os.getenv("GRAPH_TEST_DSN")
    if not dsn:
        pytest.skip("set GRAPH_TEST_DSN for PostgreSQL tests")
    with psycopg.connect(dsn, row_factory=dict_row) as conn:
        conn.execute("""
            CREATE TEMP TABLE catalog_query_categories(
                category_id text, name text, kind text, label_norm text, lexemes text[],
                has_available boolean, has_unavailable boolean
            ) ON COMMIT DROP
        """)
        conn.execute("""
            INSERT INTO catalog_query_categories
            VALUES ('1','Чайники','hardware','чайники',
                    tsvector_to_array(to_tsvector('pg_catalog.russian','Чайники')),true,false)
        """)
        params = {"available": True, "kind": None, "category_scope": None}
        assert catalogue_topics(conn, focused_terms("Купить чайник"), params)
        assert not catalogue_topics(conn, focused_terms("Квантовый чайник для орбитального вокзала"), params)


def test_budget_intersects_host_cap_and_does_not_touch_ports_or_other_currency():
    query = interpret("Монитор до 45 тыс. рублей")
    assert query.filters == {"max_price": 45000}
    assert query.lexical == "монитор"
    assert effective_filters(query, {"max_price": 40000}) == {"max_price": 40000}
    assert effective_filters(query, {"min_price": 50000}) is None
    assert not interpret("В коммутаторе до 24 портов").filters
    assert not interpret("Ноутбук не дороже 800 евро").filters


def test_availability_from_user_text_cannot_widen_an_archive_scope():
    intent = interpret("Требуется проектор, только в наличии")
    assert intent.filters["available"] is True
    assert effective_filters(intent, {"available": False}) is None
    assert "available" not in interpret("Подскажите, если кабель появится в наличии").filters
    assert interpret("Подберите проектор из наличия").filters["available"] is True
    assert interpret("Нужны ноутбуки только со склада").filters["available"] is True


def test_code_and_price_survive_procurement_prose():
    intent = interpret('Нужен артикул «CD-190/A-24». На позицию можно потратить не больше 12000 руб.')
    assert intent.explicit_code and intent.exact_code == "cd-190/a-24"
    assert intent.filters["max_price"] == 12000
    ceiling = interpret("В смете осталось 32000 рублей на устройство")
    assert ceiling.filters["max_price"] == 32000
    assert not interpret("На складе осталось 2 коробки").filters


def test_currency_bounds_stay_separate_from_technical_quantities():
    assert interpret("Кабель, по позиции лимит 11000 руб.").filters["max_price"] == 11000
    assert interpret("Проектор, смета — максимум 8 900 рублей.").filters["max_price"] == 8900
    assert interpret("Потолок закупки на одну позицию — 12996 рублей").filters["max_price"] == 12996
    assert interpret("Для закупки цена не выше 152 000 рублей").filters["max_price"] == 152000
    assert interpret("Цена не ниже 3000 рублей за единицу").filters["min_price"] == 3000
    assert "max_price" not in interpret("Коммутатор не больше 48 портов").filters
    assert "max_price" not in interpret("Блок питания не выше 750 Вт").filters
    assert "max_price" not in interpret("Ноутбук, максимум 16 ГБ").filters


def test_exact_lookup_accepts_a_separately_quoted_code():
    intent = interpret("Для склада согласовали «PRS.041/12». Ищи строго по артикулу.")
    assert intent.explicit_code and intent.exact_code == "prs.041/12"
    assert not interpret("Подбери аналог «PRS.041/12» по артикулу").explicit_code
    assert not interpret("Для CAD «v1.2.3» написали в спецификации").explicit_code


def test_bare_and_explicit_vendor_codes_preserve_punctuation():
    from searchapp.normalize import structured_code

    for code in ("CRS326-24G-2S+RM", "OEM-A7#UK", "KIT_008/1"):
        assert interpret(code).exact_code == code.casefold()
        assert structured_code(interpret(code).exact_code)
        typed = interpret("Нужен точно артикул " + code)
        assert typed.explicit_code and typed.exact_code == code.casefold()


def test_suggestion_prefixes_are_bounded_and_do_not_accept_query_syntax():
    assert literal_prefix(r"10%_go\shop") == r"10\%\_go\\shop%"
    assert token_prefix("лазерный прин") == "лазерный <-> прин:*"
    assert token_prefix("x:y & |!") is None
def test_explicit_requested_software_excludes_reference_to_existing_software():
    from searchapp.catalog_intent import requests_software

    assert requests_software("Отдел сохраняет отчёты вручную. Нужна отдельная программа для снимков.")
    assert requests_software("Ищем настольное программное средство для анкет.")
    assert requests_software("Хочется, чтобы программа сама восстанавливала файлы.")
    assert requests_software("Какое ПО поставить для виртуализации?")
    assert not requests_software("Нужен сканер, который передавал бы коды в программу на кассе.")
    assert not requests_software("Нам не нужна программа, подберите устройство.")
