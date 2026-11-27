
import pytest

from searchapp.assistance import Assistant, Plan, can_assist, preserves_requirements


@pytest.mark.parametrize("url", ["https://127.0.0.1:8080", "http://10.42.0.1:8080",
                                  "http://127.0.0.1:8080/other", "http://127.0.0.1:8080@site.test"])
def test_assistant_accepts_only_plain_http_loopback_origin(url):
    with pytest.raises(ValueError, match="loopback"):
        Assistant(url, timeout=1)


def test_assistant_parses_validated_catalog_query():
    source = "хочу потратить меньше 40000 рублей и подключить внешний экран через HDMI"
    plan = Plan.model_validate({"action": "find", "product": "док-станция", "query": "док-станция с HDMI до 40000 рублей",
                                "evidence": ["подключить внешний экран"]})
    assert preserves_requirements(source, plan)
    assert not preserves_requirements(source, plan.model_copy(update={"query": "док-станция до 40000 рублей"}))
    assert not preserves_requirements(source, plan.model_copy(update={"evidence": ["работа в Windows"]}))


def test_assistant_does_not_change_known_or_malformed_articles():
    assert not can_assist("Артикул JX-4270-X", {"route": "exact"})
    assert not can_assist("аааааа", {"route": "lexical"})
    assert can_assist("надо подать картинку с ноутбука на стену переговорной", {"route": "lexical"})


def test_literals_and_exclusions_are_unchanged_by_a_rewrite():
    source = "Переключать два экрана через HDMI без DisplayPort"
    fields = {"action": "find", "product": "KVM", "evidence": ["два экрана"]}
    valid = Plan.model_validate({**fields, "query": "KVM с HDMI для двух экранов без DisplayPort"})
    missing = Plan.model_validate({**fields, "query": "KVM с HDMI для двух экранов"})
    assert preserves_requirements(source, valid)
    assert not preserves_requirements(source, missing)


@pytest.mark.parametrize(("original", "rewritten", "product"), [
    ("Нужен ноутбук без Windows", "ноутбук с Windows без Linux", "ноутбук"),
    ("Нужен ноутбук без Windows", "ноутбук с Windows без Windows", "ноутбук"),
    ("Нужен ноутбук без Microsoft Office", "ноутбук с Microsoft Office без подписки", "ноутбук"),
    ("Нужен антивирус без подписки", "антивирус с подпиской без обновлений", "антивирус"),
    ("Нужна лицензия для рабочих мест", "лицензия для Linux для рабочих мест", "лицензия"),
    ("Нужен монитор для рабочих мест", "монитор без камеры для рабочих мест", "монитор"),
])
def test_assistant_rejects_reversed_or_invented_exclusions_and_platforms(original, rewritten, product):
    plan = Plan(action="find", product=product, query=rewritten, evidence=[original])
    assert not preserves_requirements(original, plan)


def test_assistant_retains_an_explicit_exclusion_when_removing_context():
    original = "Подберите ноутбук без Windows для кабинета"
    plan = Plan(action="find", product="ноутбук", query="ноутбук без Windows", evidence=["ноутбук без Windows"])
    assert preserves_requirements(original, plan)


def test_assistant_can_name_a_catalog_abbreviation_but_cannot_invent_a_port():
    original = "Надо запитать маршрутизатор, когда отключают розетку"
    plan = Plan(action="find", product="источник бесперебойного питания", query="ИБП для маршрутизатора",
                evidence=["когда отключают розетку"])
    assert preserves_requirements(original, plan)
    plan.query = "ИБП с USB-C для маршрутизатора"
    assert not preserves_requirements(original, plan)


def test_assistant_does_not_drop_a_platform_in_a_requirements_conflict():
    source = "Оборудование без ОС, с завода должно загрузить установленную Windows"
    plan = Plan(action="find", product="ноутбук", query="ноутбук без ОС", evidence=["без ОС"])
    assert not preserves_requirements(source, plan)


def test_expanding_primary_has_an_extra_distinct_card_as_evidence():
    from searchapp.search import _primary_page

    rows = [{"offer_id": str(i), "title_norm": str(i), "url": str(i), "kind": "hardware"} for i in range(7)]
    result = {}
    returned = _primary_page(result, rows, 4, "fixture")
    assert len(returned) == 4
    assert result["next_limit"] == 12
    assert _primary_page(result, rows[:4], 4, "fixture") == returned
    assert result["next_limit"] is None


def test_automatic_model_fallback_is_limited_to_an_empty_customer_result():
    from searchapp.assistance import auto_assistance_allowed

    params = {"enabled": True, "requested": None, "mode": None, "available": True,
              "result": {"status": "clarify", "top_four": []}}
    assert auto_assistance_allowed(**params)
    assert not auto_assistance_allowed(**{**params, "requested": False})
    assert not auto_assistance_allowed(**{**params, "mode": "adaptive"})
    assert not auto_assistance_allowed(**{**params, "available": False})
    assert not auto_assistance_allowed(**{**params, "result": {"status": "no_match", "top_four": [{"offer_id": "1"}]}})


@pytest.mark.parametrize(("product", "original", "candidate", "accepted"), [
    ("монитор", "Для переговорной нужен монитор AOC.", "монитор для переговорной", False),
    ("монитор", "Для переговорной нужен монитор AOC.", "монитор ASUS", False),
    ("монитор", "Согласован только AOC, подберите монитор этой марки.", "монитор", False),
    ("монитор", "Купите монитор AOC 24G2SPU, другие модели не согласованы.", "Монитор AOC 24G2SPU", True),
    ("монитор", "Прошу подобрать монитор HP.", "монитор Philips", False),
    ("монитор", "Для переговорной нужен монитор AOC.", "монитор aoc", True),
    ("клавиатура", "Монитор уже есть от ASUS. Покупаем клавиатуру именно Logitech.", "клавиатура Logitech", True),
    ("принтер", "Нужен принтер Canon, но только не лазерный.", "Canon принтер", False),
    ("принтер", "Нужен принтер Canon, но только не лазерный.", "Принтер Canon, не лазерный", True),
    ("принтер", "Нужен принтер Canon, но только не лазерный.", "Canon принтер не лазерный", True),
    ("коммутатор", "Для стойки нужен коммутатор, только не MikroTik.", "коммутатор MikroTik", False),
    ("коммутатор", "Для стойки нужен коммутатор, только не MikroTik.", "коммутатор, только не MikroTik", True),
    ("коммутатор", "Нужен коммутатор, только не MikroTik.", "коммутатор MikroTik, только не MikroTik", False),
    ("проектор", "Прошу проектор BenQ, но не дороже 38000 рублей.", "проектор BenQ до 38000 рублей", True),
])
def test_assisted_rewrite_retains_requested_names_and_explicit_veto(product, original, candidate, accepted):
    plan = Plan(action="find", product=product, query=candidate, evidence=[original])
    assert preserves_requirements(original, plan) is accepted


@pytest.mark.parametrize(("question", "expected_status"), [
    ("   ", "unchanged"), ("Какое из двух устройств нужно?", "planned"),
])
def test_clarification_requires_a_question(monkeypatch, question, expected_status):
    import io
    import json

    assistant = Assistant("http://127.0.0.1:8042", timeout=1)
    content = Plan(action="clarify", product="", query="", evidence=[], question=question).model_dump_json()
    response = {"choices": [{"finish_reason": "stop", "message": {"content": content}}]}
    monkeypatch.setattr(assistant.opener, "open", lambda *args, **kwargs: io.BytesIO(json.dumps(response).encode()))
    plan, status = assistant.plan("камера или монитор")
    assert status == expected_status
    assert (plan is None) == (expected_status == "unchanged")


@pytest.mark.parametrize(("size", "accepted"), [("512", True), ("256", False)])
def test_assisted_rewrite_reads_capacity_before_sentence_punctuation(size, accepted):
    original = "Закупаем ноутбук с ОЗУ не менее 32 ГБ и SSD на 512 ГБ."
    candidate = f"Ноутбук с ОЗУ не менее 32 ГБ и SSD на {size} ГБ"
    plan = Plan(action="find", product="ноутбук", query=candidate, evidence=[original])
    assert preserves_requirements(original, plan) is accepted


@pytest.mark.parametrize(("connector", "accepted"), [("и", False), ("либо", True)])
def test_assisted_rewrite_keeps_an_explicit_choice_of_interfaces(connector, accepted):
    original = "Нужна док-станция с HDMI или DisplayPort"
    plan = Plan(action="find", product="док-станция", query=f"док-станция с HDMI {connector} DisplayPort",
                evidence=["HDMI или DisplayPort"])
    assert preserves_requirements(original, plan) is accepted


@pytest.mark.parametrize(("source", "product", "candidate", "allowed"), [
    ("Монитор уже есть от ASUS. Покупаем клавиатуру именно Logitech.",
     "клавиатура", "ASUS Mонитор Logitech Клавиатура", False),
    ("Монитор уже есть от ASUS. Покупаем клавиатуру именно Logitech.",
     "клавиатура", "Logitech Клавиатура, Logitech, ASUS Монитор", False),
    ("Клавиатура Logitech уже есть. Покупаем монитор ASUS.",
     "монитор", "монитор ASUS", True),
    ("Клавиатура Logitech уже есть. Покупаем монитор ASUS.",
     "монитор", "клавиатура Logitech и монитор ASUS", False),
    ("Монитор уже есть. Ищу клавиатуру.",
     "клавиатура", "клавиатура и мониторы", False),
    ("Монитор Dell уже есть. Ищу клавиатуру Dell.",
     "клавиатура", "клавиатура Dell", True),
    ("Монитор ASUS уже есть. Ищу клавиатуру Logitech.",
     "монитор ASUS", "монитор ASUS уже есть. Нужна клавиатура Logitech", False),
    ("Монитор ASUS уже есть. Ищу клавиатуру Logitech.",
     "клавиатура", "монитор ASUS уже есть. Нужна клавиатура Logitech", True),
    ("Монитор уже есть от Logitech. Покупаем клавиатуру именно ASUS.",
     "клавиатура", "Клавиатура ASUS для Logitech", False),
    ("Монитор уже есть от Logitech. Покупаем клавиатуру именно ASUS.",
     "клавиатура для Logitech", "Клавиатура ASUS", False),
    ("Ноутбук Lenovo уже есть. Ищу сумку для ноутбука Lenovo.",
     "сумка", "сумка для ноутбука Lenovo", True),
    ("Ноутбук Lenovo уже есть. Ищу сумку для ноутбука Lenovo.",
     "сумка", "сумка и ноутбук Lenovo", False),
    ("Монитор ASUS уже есть. Нужна клавиатура Logitech.",
     "клавиатура", "подставка для клавиатуры Logitech", False),
    ("Монитор ASUS уже есть. Нужна клавиатура Logitech.",
     "клавиатура", "клавиатура Logitech для монитора ASUS и монитор ASUS", False),
])
def test_assistance_separates_owned_and_purchased_subjects(source, product, candidate, allowed):
    plan = Plan(action="find", product=product, query=candidate, evidence=[source])
    assert preserves_requirements(source, plan) is allowed


def test_rewrite_keeps_workload_qualification():
    source = "Хочу работать со сложными сценами в Blender на ноутбуке"
    plan = Plan(action="find", product="ноутбук", query="ноутбук для Blender",
                evidence=["сложными сценами"])
    assert not preserves_requirements(source, plan)
    assert preserves_requirements(source, plan.model_copy(
        update={"query": "ноутбук для сложных сцен в Blender"}))
