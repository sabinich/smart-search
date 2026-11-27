from searchapp.family_identity import FamilyNames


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
