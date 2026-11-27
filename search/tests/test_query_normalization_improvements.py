from searchapp.normalize import compact_query, layout_variant_terms


def test_chatter_and_purchase_verbs_are_removed():
    assert compact_query(
        "Здравствуйте подскажите где купить КриптоПро 5.0 для 10 компьютеров"
    ) == "КриптоПро 5.0 10 компьютеров"


def test_negations_are_not_stop_words():
    assert compact_query("не хочу пиратить и без подписки") == "не пиратить без подписки"


def test_only_build_numbers_are_cut():
    assert compact_query("1С 8.3.27 Office 2021 5.0 на 5 пк") == "1С 8.3 Office 2021 5.0 5 пк"


def test_years_and_short_versions_survive():
    assert compact_query("Office 2021 лицензия 5.0") == "Office 2021 5.0"


def test_short_query_keeps_its_original_form():
    assert compact_query("где купить") == "где купить"


def test_wrong_layout_phrase_is_repaired_from_catalogue():
    known = {"astra", "linux", "сервер"}
    assert layout_variant_terms("фыекф дштгч", known) == "astra linux"
    assert layout_variant_terms("fcnhf", {"астра"}) == "астра"


def test_correct_and_unknown_words_are_not_broadened():
    known = {"astra", "linux", "сервер"}
    assert layout_variant_terms("astra linux", known) == ""
    assert layout_variant_terms("фыекф дштгч", set()) == ""
    assert layout_variant_terms("1234 сервер", known) == ""
