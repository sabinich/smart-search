from searchapp.family_identity import FamilyNames, conflicting_purchases, identity_releases


def test_family_is_bound_before_license_terms():
    names = FamilyNames(
        [dict(title="Acme Matrix Studio (новая лицензия), Standard", vendor="Acme", doc_key="family:a")]
    )
    match = names.match("Годовая подписка Matrix Studio")
    assert match.docs == ("family:a",)
    assert match.duration == "12 мес."
    assert match.subscription
    assert names.match("аналог Matrix Studio без подписки") is None
    assert names.match("лицензия Matrix Studio 999") is None
    assert names.match("лицензия Matrix Studio Advanced") is None


def test_personal_mac_license_requires_both_title_evidence_and_perpetual_term():
    names = FamilyNames(
        [
            dict(
                title="Example Studio Video Converter (бессрочная лицензия)",
                vendor="Example Studio",
                doc_key="family:video",
            )
        ]
    )
    matched = names.match("Ищу Video Converter на Mac для дома, нужна бессрочная лицензия")
    assert set(matched.qualifiers) == {"macos", "персональная"}
    assert matched.duration == "бессрочная"


def test_null_platform_does_not_satisfy_an_explicit_mac_requirement():
    import os
    import psycopg
    import pytest
    from searchapp.offers import OFFER_FILTERS

    dsn = os.getenv("GRAPH_TEST_DSN")
    if not dsn:
        pytest.skip("requires local PostgreSQL")
    anchors = OFFER_FILTERS[
        OFFER_FILTERS.index("AND NOT EXISTS (\n       SELECT 1 FROM unnest(%(title_anchors)") :
    ].split("AND (%(equipment)")[0]
    sql = """SELECT title FROM (VALUES ('Обычная лицензия', NULL::text),
            ('Лицензия для Мас', NULL), ('Профессиональная', 'macOS')) AS o(title, platform)
            CROSS JOIN LATERAL (SELECT lower(o.title) AS title_norm) display
            WHERE true """ + anchors.replace("o.title_norm", "display.title_norm")
    with psycopg.connect(dsn) as conn:
        assert {r[0] for r in conn.execute(sql, {"title_anchors": ["macos"]})} == {
            "Лицензия для Мас",
            "Профессиональная",
        }


def test_catalog_bound_recovery_keeps_purchase_conditions_and_requires_a_unique_name():
    names = FamilyNames([
        dict(title="Kappa Matrix Studio (лицензия)", vendor="Kappa", doc_key="family:matrix"),
        dict(title="Acme Marel Studio (лицензия)", vendor="Acme", doc_key="family:marel"),
        dict(title="Acme Marol Studio (лицензия)", vendor="Acme", doc_key="family:marol"),
    ])
    found = names.recover("Ищу MAtRix Stdio на год")
    assert found is not None
    query, match = found
    assert query.lower() == "ищу matrix studio на год"
    assert match.docs == ("family:matrix",) and match.duration == "12 мес."
    assert names.recover("Maril Studio") is None
    assert names.recover("артикул Maril Studio 12") is None
    assert names.recover("аналог Matrix Stdio") is None
    assert names.recover("Matrix Stdio без подписки")[1].duration == "бессрочная"


def test_family_can_be_found_without_a_release_and_keeps_an_explicit_version():
    names = FamilyNames([
        dict(title="Acme Crystal Planner 2024 (поставка)", vendor="Acme", doc_key="family:2024"),
        dict(title="Acme Crystal Planner 2025 (поставка)", vendor="Acme", doc_key="family:2025"),
    ])
    assert names.match("Crystal Planner").docs == ("family:2024", "family:2025")
    assert names.match("Crystal Planner 2024").docs == ("family:2024",)
    assert names.match("Crystal Planner 2023") is None


def test_a_version_between_the_name_and_edition_can_be_omitted():
    names = FamilyNames([
        dict(title="Acme Crystal Planner 2024 Retail (лицензия)", vendor="Acme", doc_key="family:2024"),
        dict(title="Acme Crystal Planner 2025 Retail (лицензия)", vendor="Acme", doc_key="family:2025"),
    ])
    assert names.match("Crystal Planner Retail").docs == ("family:2024", "family:2025")
    assert names.match("Crystal Planner 2024 Retail").docs == ("family:2024",)
    assert names.match("Crystal Planner 2026 Retail") is None


def test_two_different_seat_counts_or_explicit_versions_need_clarification():
    assert conflicting_purchases("Crystal Planer для 10 пользователей и 20 пользователей")
    assert conflicting_purchases("Crystal Planer, версия 2024, версия 2025")
    assert not conflicting_purchases("Crystal Planer для 10 пользователей и 10 рабочих мест")
    assert not conflicting_purchases("Crystal Planer для 10 пользователей или 20 пользователей")
    assert not conflicting_purchases("Лицензия на 10 пользователей для 20 устройств")
    names = FamilyNames([
        dict(title="Acme Crystal Planner 2024 (поставка)", vendor="Acme", doc_key="family:shared"),
        dict(title="Acme Crystal Planner 2025 (поставка)", vendor="Acme", doc_key="family:shared"),
    ])
    query = "Crystal Planner 2024, версия 2025"
    assert conflicting_purchases(query, names.match(query))
    leading = "Ищу 2024 Crystal Planner, версия 2025"
    assert conflicting_purchases(leading, names.match("Crystal Planner"))


def test_dotted_release_with_four_digit_major_is_kept_in_offer_filter():
    names = FamilyNames([
        dict(title="Acme Crystal Planner 2024.1 (поставка)", vendor="Acme", doc_key="family:shared"),
        dict(title="Acme Crystal Planner 2024.2 (поставка)", vendor="Acme", doc_key="family:shared"),
    ])
    query = "Crystal Planner 2024.1"
    assert identity_releases(query, names.match(query).identity) == ("2024.1",)
    assert identity_releases("Crystal Planner", names.match("Crystal Planner").identity) == ()
    assert conflicting_purchases(query + ", версия 2025", names.match(query))


def test_missing_duration_is_proved_by_an_explicit_perpetual_offer_title():
    import os
    import psycopg
    import pytest
    from searchapp.offers import OFFER_FILTERS

    dsn = os.getenv("GRAPH_TEST_DSN")
    if not dsn:
        pytest.skip("requires local PostgreSQL")
    sql = """SELECT o.title_norm FROM (VALUES
        ('planner 2024, бессрочная', NULL::text, 'software'),
        ('planner 2024, бессрочная', '12 мес.', 'software'),
        ('подписка на planner, бессрочная', NULL, 'software'),
        ('переход на planner, бессрочная', NULL, 'software'),
        ('planner 2024', NULL, 'software')
        ) AS o(title_norm, duration, kind) WHERE true """ + OFFER_FILTERS[
            OFFER_FILTERS.index("AND (%(duration)"):OFFER_FILTERS.index("AND (%(platform)")
        ]
    with psycopg.connect(dsn) as conn:
        assert conn.execute(sql, {"duration": ["бессрочная"]}).fetchall() == [("planner 2024, бессрочная",)]


def test_seat_capacity_requires_users_or_workplaces():
    import os
    import psycopg
    import pytest
    from searchapp.offers import OFFER_FILTERS

    dsn = os.getenv("GRAPH_TEST_DSN")
    if not dsn:
        pytest.skip("requires local PostgreSQL")
    sql = """SELECT o.title_norm FROM (VALUES
        ('planner для 10 устройств', '{}'::jsonb),
        ('planner для 10 пользователей', '{}'::jsonb),
        ('planner на 12 рабочих мест', '{}'::jsonb),
        ('planner, 5 пользователей', '{"К-во пользователей до":["20"]}'::jsonb)
        ) AS o(title_norm, attributes) WHERE true """ + OFFER_FILTERS[
            OFFER_FILTERS.index("AND (%(min_seats)"):OFFER_FILTERS.index("AND NOT EXISTS (SELECT 1 FROM unnest(%(releases)")
        ]
    with psycopg.connect(dsn) as conn:
        assert {r[0] for r in conn.execute(sql, {"min_seats": 10})} == {
            "planner для 10 пользователей", "planner на 12 рабочих мест", "planner, 5 пользователей",
        }
