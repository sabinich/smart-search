from searchapp.description_text import split_description


def test_quantity_tier_is_not_a_seat_count():
    body, sale = split_description(
        "Платформа: Linux • Минимальная покупка: от 50 до 99 шт. • К-во пользователей: 1"
    )
    assert body == "Платформа: Linux • К-во пользователей: 1"
    assert sale["quantity_tiers"] == [{"min": 50, "max": 99, "unit": "шт."}]


def test_how_to_buy_section_is_outside_product_even_if_it_precedes_it():
    raw = (
        "<h2>Как купить</h2><p>"
        + "В корзину " * 600
        + "</p><h2>Совместимость</h2><p>Поддерживает Astra Linux.</p>"
    )
    body, sale = split_description(raw)
    assert body == "Поддерживает Astra Linux."
    assert sale["excluded_sections"] == ["как купить"]


def test_payment_as_product_function_and_license_restrictions_survive():
    raw = '<li data-tab="delivery"><b>Нажмите купить</b></li><p>Модуль оплаты для 1С. Только для Windows.</p>'
    assert split_description(raw)[0] == "Модуль оплаты для 1С. Только для Windows."
    assert (
        split_description(
            "Обучает, как купить билет. Оплата после согласования условий заказа. Совместим с Linux."
        )[0]
        == "Обучает, как купить билет. Совместим с Linux."
    )


def test_plain_text_between_checkout_and_next_html_heading():
    raw = "<h3>Как купить</h3>Положите в корзину.<p>Затем</p>оплатите.<h3>Описание</h3>Ключ для Linux."
    assert split_description(raw)[0] == "Ключ для Linux."


def test_feed_maximum_quantity_survives_large_wholesale_tier():
    product, sale = split_description("Платформа: Linux • Минимальная покупка: от 16000 до 4294967295 шт.")
    assert product == "Платформа: Linux"
    assert sale["quantity_tiers"] == [{"min": 16000, "max": 4294967295, "unit": "шт."}]
