from searchapp.normalize import compact_query, composed_variant_terms, layout_variant_terms, recovery_candidates, reviewed_target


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


def test_layout_and_typo_are_composed_for_reviewed_names():
    assert [(item.query, item.method) for item in recovery_candidates("dbyljdv")] == [
        ("Windows", "keyboard_layout_typo")
    ]
    assert [(item.query, item.method) for item in recovery_candidates("dbyljdc сервер")] == [
        ("Windows Server", "keyboard_layout_typo")
    ]
    assert [(item.query, item.method) for item in recovery_candidates("шиндовс")] == [
        ("Windows", "alias_typo")
    ]


def test_reviewed_target_maps_layout_typo_to_catalog_term():
    assert reviewed_target("виндовс") == "windows"
    assert reviewed_target("abcdefgh") is None


def test_composed_variant_terms_needs_a_catalog_anchor():
    assert composed_variant_terms(
        "dbyljdc", {"windows", "астра", "linux"}, {"windows": 500}
    ) == "windows"
    assert composed_variant_terms("dbyljdc", set(), {}) == ""


def test_composed_variant_terms_uses_deletion_keys_from_catalogue():
    assert composed_variant_terms(
        "fcnhe", {"астра"}, {"астра": 14}, {"fcnhe": ["астра", "астро"]}
    ) == "астра"
    assert composed_variant_terms(
        "fcnhe", {"астра", "астро"}, {"астра": 14, "астро": 14},
        {"fcnhe": ["астра", "астро"]},
    ) == ""


def test_composed_variant_terms_keeps_exact_layout_and_correct_words():
    assert composed_variant_terms(
        "фыекф дштгч", {"astra", "linux", "сервер"}
    ) == "astra linux"
    assert composed_variant_terms("astra linux", {"astra", "linux"}) == ""
def test_required_webinar_capacity_and_new_licenses_remain_hard_filters():
    from searchapp.normalize import interpret

    assert interpret("Нужен вебинар на 10 тысяч зрителей, смотрим тарифы").filters["min_seats"] == 10000
    assert interpret("Ищем платформу для конференции до 2 500 одновременных участников").filters["min_seats"] == 2500
    assert interpret("Новая лицензия Soft Program, старая отсутствует").filters["license_type"] == "полная версия"
