import pytest

from searchapp.normalize import interpret
from searchapp.procurement import capability, product_text, supplier_candidates, title_evidence


@pytest.mark.parametrize(('query', 'expected'), [
    ('Для договора требуется лицензия на «Example Build» от ДомСофт для закупки', 'example build'),
    ('Подбираем средство для команды. Интересует лицензия на Example Build от ДомСофт', 'example build'),
    ('Уточняем стоимость лицензии на «Example Build (лицензия» от ДомСофт', 'example build'),
    ('В рамках закупки нужна «Example Build»', 'example build'),
])
def test_procurement_extracts_named_product(query, expected):
    intent = interpret(query)
    core = intent.lexical.split(' от домсофт')[0]
    assert product_text(core, scoped='домсофт' in intent.literal)[0] == expected


def test_supplier_candidates_include_company_suffix_and_stop_before_term():
    hits = supplier_candidates('ищу example build от Widgets Co.Ltd. для отдела')
    assert any(candidate.name == 'widgets co.ltd.' and candidate.identity == 'ищу example build' for candidate in hits)
    assert not supplier_candidates('лицензии для отдела')


@pytest.mark.parametrize(('query', 'filters'), [
    ('нужно продлить Example Build на год', {'license_type': 'продление', 'duration': '12 мес.'}),
    ('Example Build на двенадцать месяцев', {'duration': '12 мес.'}),
    ('Example Build на 6 лет', {'duration': '72 мес.'}),
    ('сервер с гарантией на год', {}),
    ('Example Build на 30 рабочих мест', {'min_seats': 30}),
    ('нужен сервер на 64 потока', {}),
    ('Example Build нужна бессрочка', {'duration': 'бессрочная'}),
    ('Example Build ровно на восемнадцать месяцев', {'duration': '18 мес.'}),
    ('Example Build только бессрочно', {'duration': 'бессрочная'}),
    ('Example Build на полтора года', {'duration': '18 мес.'}),
    ('В заявке Example Build срок лицензии два года', {'duration': '24 мес.'}),
    ('Для Example Build период действия подписки: год', {'duration': '12 мес.'}),
])
def test_explicit_spoken_license_conditions(query, filters):
    assert interpret(query).filters == filters


def test_acronym_and_mixed_translation_need_title_evidence():
    assert title_evidence('ксур', 'Компонент системы управления ресурсами', '') > 0
    assert title_evidence('квик server', 'Quick Server, 2 лицензии', '') > 0
    assert title_evidence('ксур', 'Компонент для системы контроля ресурсов', '') == 0
    assert title_evidence('квик client', 'Quick Server', '') == 0
    assert title_evidence('example 9', 'Example 8', '') == 0


def test_task_terms_require_positive_capability_and_no_conflict():
    assert capability('Нужно делать резервные копии рабочих машин') == 'резервное копирование'
    assert capability('нужен не бэкап, а восстановление системы после обновления') is None
    assert capability('защита от вирусов и резервное копирование') is None


def test_topic_maps_customer_task_to_taxonomy_without_changing_entity():
    from searchapp.topics import topics_for

    topics, domestic = topics_for('Ищем российское ПО для удалённого доступа к станциям')
    assert [topic.label for topic in topics] == ['удаленный доступ']
    assert domestic
    assert topics[0].category_pattern
    assert [topic.label for topic in topics_for('Что закупить, чтобы рисовать диаграммы рабочих процессов?')[0]] == ['схемы и диаграммы']
    assert not topics_for('не нужен видеоредактор')[0]
    assert topics_for('NGFW для сети')[0][0].title_pattern


def test_supplier_can_be_leading_or_after_a_named_role():
    leading = supplier_candidates('У ДомСофт нужна лицензия Example Build')
    trailing = supplier_candidates('ищу Example Build производителя ДомСофт')
    assert any(item.name == 'домсофт' and item.identity == 'нужна лицензия example build' for item in leading)
    assert any(item.name == 'домсофт' and item.identity == 'ищу example build' for item in trailing)
    production = supplier_candidates('Ищу «Example Build» производства ООО «ДомСофт»; лицензия уже есть')
    assert any(item.name == 'ооо «домсофт»' and item.identity == 'ищу «example build»' for item in production)
    required = supplier_candidates('Ищу «Example Build», разрешен только производитель ДомСофт.')
    assert any(item.name == 'домсофт' for item in required)


def test_dense_task_requires_catalog_class_and_vendor_consensus():
    from searchapp.search import _category_vote

    query = 'Подскажите какую программу можно приобрести для работы с чертежами'
    items = [
        {"title": "Редактор чертежами", "class_name": "Проектирование", "kind": "software",
         "vendor": vendor, "score": 0.89 - index * 0.01}
        for index, vendor in enumerate(("A", "B", "B"))
    ]
    assert _category_vote(items, query) == items
    assert not _category_vote([{**item, "vendor": "A"} for item in items], query)
    assert not _category_vote(items, "чертежами")


def test_category_fallback_preserves_a_named_product():
    from searchapp.topics import has_unbound_name, topics_for

    mixed_query = 'нужен редактор блок-схем example studio 2024'
    assert has_unbound_name(mixed_query, topics_for(mixed_query)[0])
    assert not has_unbound_name('нужен ngfw для офиса', topics_for('нужен ngfw для офиса')[0])
