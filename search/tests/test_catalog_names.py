from searchapp.catalog_names import CatalogNames, declared_software_identity


def make_names():
    return CatalogNames([
        {"doc_key": "family:matrix", "title": "Kappa Matrix Studio v25 (лицензия на 1 год), редакция Standard"},
        {"doc_key": "family:old", "title": "Kappa Matrix Studio v24 (лицензия на 1 год), редакция Standard"},
        {"doc_key": "family:markup", "title": "Acme Редактор чертежей (лицензия на 12 месяцев), редакция Проф"},
        {"doc_key": "family:inventory", "title": "Nordfox Учёт парка (годовая подписка), для Windows"},
    ])


def test_full_catalog_name_repair_needs_an_identifiable_family():
    names = make_names()
    for query in [
        "Kappa Mtarix Studio v25 (лицензия на 1 год), редакция Standard",
        "Kappa MatrixStudio v25 (лицензия на 1 год), редакция Standard",
        "Kappa Matrix Studio v25 (litsenziya на 1 год), редакция Standard",
        "Нужна Kappa Matrix Studio v25 (kbwtypbz на 1 год), редакция Standard",
    ]:
        found = names.find(query)
        assert found and found.doc_key == "family:matrix"
        assert found.corrected


def test_recovery_never_repairs_numeric_conditions_or_guesses_a_release():
    names = make_names()
    assert names.find("Kappa Matrix Studio v26 (лицензия на 1 год), редакция Standard") is None
    assert names.find("Kappa Matrix Studio v25 (лицензия на 2 года), редакция Standard") is None
    assert names.find("Kappa Matrix Studio (лицензия на 1 год), редакция Standard") is None
    assert names.find("Acme Редактор чертежей (лицензия на 12 месяцев), редакция Проф без обновлений") is None
    assert names.find("Антивирусы для организаций") is None


def test_original_title_and_naturally_spoken_leading_request_return_without_a_correction():
    result = make_names().find("Нужна Nordfox Учёт парка (годовая подписка), для Windows")
    assert result.doc_key == "family:inventory"
    assert not result.corrected


def test_product_name_inside_purchase_keeps_the_edition_and_version():
    names = CatalogNames([
        {"doc_key":"family:solo", "title":"AnyScreen (лицензия на 1 год), Solo"},
        {"doc_key":"family:team", "title":"AnyScreen (лицензия на 1 год), Team"},
        {"doc_key":"family:archive", "title":"АО Системы Комплекс RuArchive OneClick, бессрочные лицензии"},
        {"doc_key":"family:server", "title":"НордПечать CSP 5.0: серверная лицензия"},
        {"doc_key":"family:personal", "title":"НордПечать CSP 5.0: лицензия на одном рабочем месте"},
    ])
    for query, key, last in [
        ("Нужен энискрин соло для одного коллеги", "family:solo", "solo"),
        ("Есть позиция рyархив OneClick? Проверяем закупку", "family:archive", "oneclick"),
        ("Для сервера нужна лицензия НордПечать CSP 5.0", "family:server", "5.0"),
    ]:
        item = names.find_in_sentence(query)
        assert item and item.doc_key == key and item.anchors[-1] == last
    assert names.find_in_sentence("Для сервера нужна лицензия НордПечать CSP 7.0") is None
    assert names.find_in_sentence("Ищем аналог энискрин соло") is None


def test_literal_license_query_requires_product_and_all_qualifiers():
    name, proof = declared_software_identity("Kappa PDF Java нужна лицензия Developer OEM")
    assert name == "kappa pdf java"
    assert len(proof) == 2 and any("oem" in pattern for pattern in proof)
    assert any("developer" in pattern for pattern in proof)
    term, proof = declared_software_identity("Для команды на маках нужен AnyScreen Pro, бессрочный Team")
    assert term == "anyscreen" and len(proof) == 4
    assert declared_software_identity("Нужна лицензия для лечения вируса") is None
    assert declared_software_identity("Нужна лицензия вместо Kappa PDF Java") is None
    assert declared_software_identity("Kappa Advanced Text Recognition Studio лицензия на 12 мес.") is None
