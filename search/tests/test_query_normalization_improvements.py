from searchapp.normalize import compact_query


def test_chatter_is_removed_but_purchase_intent_stays():
    assert compact_query(
        "Здравствуйте подскажите где купить КриптоПро 5.0 для 10 компьютеров"
    ) == "купить КриптоПро 5.0 10 компьютеров"


def test_negations_are_not_stop_words():
    assert compact_query("не хочу пиратить и без подписки") == "не пиратить без подписки"


def test_only_build_numbers_are_cut():
    assert compact_query("1С 8.3.27 Office 2021 5.0 на 5 пк") == "1С 8.3 Office 2021 5.0 5 пк"


def test_years_and_short_versions_survive():
    assert compact_query("Office 2021 лицензия 5.0") == "Office 2021 5.0"


def test_short_query_keeps_its_original_form():
    assert compact_query("где купить") == "где купить"
