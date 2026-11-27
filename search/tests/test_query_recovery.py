import pytest

from searchapp.normalize import Recovery, interpret, layout_candidates, recovery_candidates


@pytest.mark.parametrize(
    ("query", "method"),
    [
        ("аста линукс", "alias_typo"),
        ("Astra Linx", "alias_typo"),
        ("астра ленукс", "alias_typo"),
        ("фыекф дштгч", "keyboard_layout"),
        ("фыекфдштгч", "keyboard_layout"),
        ("fcnhf kbyerc", "keyboard_layout"),
        ("Астра Линукс", "alias"),
        ("Astra-Linux", "separator"),
        ("astralinux", "separator"),
        ("as tra linux", "separator"),
        ("as-tra li-nux", "separator"),
        ("Astra Linuks", "alias"),
        ("Astra Линукс", "alias"),
        ("Астра Linux", "alias"),
        ("астру линукс", "alias"),
        ("Aсtra", "lookalike"),
        ("Аstrа Linux", "lookalike"),
        ("Aсtra Linuх", "lookalike"),
        ("Аcтра Линукс", "lookalike"),
    ],
)
def test_astra_recovery_has_a_readable_canonical_label(query, method):
    assert recovery_candidates(query) == [Recovery("Astra Linux", "Astra Linux", method)]


@pytest.mark.parametrize(
    ("query", "corrected", "method"),
    [
        ("Windows Servre Standard 2022", "Windows Server Standard 2022", "alias_typo"),
        ("Крипто–Про CSP 5.0, продление на 12 мес.", "КриптоПро CSP 5.0, продление на 12 мес.", "separator"),
        ("корел дро эссеншиалс 2024 для Windows", "CorelDRAW Essentials 2024 для Windows", "alias"),
        ("антивирь для Linux на 12 месяцев", "антивирус для Linux на 12 месяцев", "alias"),
        ("Лицензия для фыекф дштгч 1.8", "Лицензия для Astra Linux 1.8", "keyboard_layout"),
        ("Астра-Линукс SKU/ASTRA-LINX/V2", "Astra Linux SKU/ASTRA-LINX/V2", "alias"),
        ("крип топро CSP 5.0", "КриптоПро CSP 5.0", "separator"),
        ("Лицензия Аstrа Linux 1.8 на 12 месяцев, EP2-07111", "Лицензия Astra Linux 1.8 на 12 месяцев, EP2-07111", "lookalike"),
        ("энидеск", "AnyDesk", "alias"),
        ("эни деск", "AnyDesk", "alias"),
        ("Продление анидеск на 12 месяцев", "Продление AnyDesk на 12 месяцев", "alias"),
        ("майкрософт офис 2024 для дома и бизнеса", "Microsoft Office 2024 для дома и бизнеса", "alias"),
        ("microsoft офис", "Microsoft Office", "alias"),
        ("мс офис", "Microsoft Office", "alias"),
        ("MS Office 2024", "Microsoft Office 2024", "alias"),
        ("криптопро цсп 5.0", "КриптоПро CSP 5.0", "alias"),
        ("КриптоПро/ЦСП 5.0", "КриптоПро CSP 5.0", "alias"),
        ("mx patrol", "MaxPatrol", "alias_typo"),
        ("amx patrol", "MaxPatrol", "alias_typo"),
        ("Max Patrl", "MaxPatrol", "alias_typo"),
        ("max патрол", "MaxPatrol", "alias"),
        ("макс patrol", "MaxPatrol", "alias"),
        ("сканер-вус", "Сканер-ВС", "alias_typo"),
        ("skaner-vs", "Сканер-ВС", "alias"),
        ("сканер-vs", "Сканер-ВС", "alias"),
        ("any desk", "AnyDesk", "separator"),
        ("КЕС клауд", "Kaspersky Endpoint Security Cloud", "alias"),
        ("Альт Server 11, бессрочная лицензия", "Альт Сервер 11, бессрочная лицензия", "alias"),
    ],
)
def test_known_phrase_recovery_keeps_the_surrounding_natural_query(query, corrected, method):
    assert recovery_candidates(query) == [Recovery(corrected, corrected, method)]


def test_recovery_keeps_the_typed_duration_license_version_and_sku():
    query = "Продление подписки: Astra Linx  1.8 на 12 месяцев, код Ep2-07111"
    corrected = "Продление подписки: Astra Linux  1.8 на 12 месяцев, код Ep2-07111"
    assert recovery_candidates(query) == [Recovery(corrected, corrected, "alias_typo")]
    assert interpret(corrected).filters == interpret(query).filters == {
        "duration": "12 мес.",
        "license_type": "продление",
    }


@pytest.mark.parametrize(
    "query",
    [
        "Astra Linux 1.8",
        "EP2-07111",
        "DEP-ASTRA-LINX-821",
        "ищу DEP-ASTRA-LINX-821 для 12 ПК",
        "ищу ZETA-ASTRA-LINX-OS",
        "Astra Linux_2024",
        "Astra",
        "AnyDesk",
        "Microsoft Office",
        "КриптоПро CSP",
        "Сканер-ВС",
        "m patrol",
        "mx patrl",
        "wim rar",
        "SKU-MX-PATROL-12",
        "Actra",
        "Aсme Linux",
        "ищу BX-Аstrа-Linux-11",
        "ищу AA-AS-TRA-LINUX-ZZ",
        "SKU-МС-ОФИС-2",
        "SKU/КриптоПро/ЦСП/V2",
        "офис",
        "CSP",
        "мс сертификат",
        "Windows Server Standard 2022",
        "Microsoft Visio Standard 2024",
        "Linux для офиса",
        "Kali Linux",
        "линyкс",
        "фыекф стол",
        "купить два билета",
        "365",
        "МТС",
    ],
)
def test_recovery_requires_a_known_anchor_and_preserves_identifiers(query):
    assert recovery_candidates(query) == []


def test_interpret_keeps_its_existing_alias_and_sku_paths():
    intent = interpret("Астра Линукс на 12 месяцев")
    assert intent.lexical == "астра линукс"
    assert intent.alternate == "astra linux"
    assert intent.filters == {"duration": "12 мес."}
    assert interpret("EP2-07111").exact_code == "ep2-07111"


@pytest.mark.parametrize(
    ("query", "corrected"),
    [
        ("Ghbdtn, 2024 vbh", "Привет, 2024 мир"),
        ("руддщ 1.8 цщкдв", "hello 1.8 world"),
        ("ФЫЕКФ ДШТГЧ", "ASTRA LINUX"),
        ("cthdth", "сервер"),
        ("yjen,er", "ноутбук"),
    ],
)
def test_layout_flips_an_entire_homogeneous_query_once(query, corrected):
    assert layout_candidates(query) == [Recovery(corrected, corrected, "keyboard_layout")]


def test_layout_changes_one_run_at_a_time_and_preserves_codes_and_mixed_words():
    query = "Купить ghbdtn 12 EP2-07111 Aсtra"
    assert layout_candidates(query) == [
        Recovery("Regbnm ghbdtn 12 EP2-07111 Aсtra", "Regbnm ghbdtn 12 EP2-07111 Aсtra", "keyboard_layout"),
        Recovery("Купить привет 12 EP2-07111 Aсtra", "Купить привет 12 EP2-07111 Aсtra", "keyboard_layout"),
    ]


@pytest.mark.parametrize("query", ["EP2-07111", "ZETA-ASTRA-LINX-OS", "SKU/ASTRA-LINX/V2", "Aсtra Linuх", "12.80", "ab"])
def test_layout_skips_skus_mixed_words_and_very_short_runs(query):
    assert layout_candidates(query) == []


@pytest.mark.parametrize("query", ["yjen,,er", "SKU-yjen,er-12", "yjen,er2026"])
def test_layout_punctuation_does_not_split_larger_components(query):
    assert layout_candidates(query) == []


def test_layout_keeps_unrelated_adult_text_out_of_known_recovery():
    query = "adult video"
    translated = "фвгде мшвущ"
    assert recovery_candidates(query) == []
    assert layout_candidates(query) == [Recovery(translated, translated, "keyboard_layout")]


@pytest.mark.parametrize(("query", "corrected"), [("asta Linx 1.8", "Astra Linux 1.8"), ("qnydesl", "AnyDesk")])
def test_two_edits_to_a_unique_known_name_keep_version(query, corrected):
    assert recovery_candidates(query) == [Recovery(corrected, corrected, "alias_typo")]
