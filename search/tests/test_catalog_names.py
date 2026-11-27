from searchapp.catalog_names import CatalogNames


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
