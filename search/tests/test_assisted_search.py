
import pytest

from searchapp.assistance import (Assistant, ExternalAssistant, Plan, can_assist, external_assistance_allowed,
                                  preserves_requirements, stream_of_thought)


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


@pytest.mark.parametrize("url", [
    "http://api.example.test/v1/chat/completions",
    "https://name:secret@api.example.test/v1/chat/completions",
    "https://api.example.test/v1/chat/completions?token=sensitive",
    "https://api.example.test/v1",
])
def test_external_endpoint_requires_https_completion_url(url):
    with pytest.raises(ValueError, match="HTTPS"):
        ExternalAssistant(url, model="demo", token="demo-token", timeout=1)


def test_external_endpoint_allows_http_only_with_explicit_opt_in(monkeypatch):
    url = "http://89.125.213.25:5551/api/v1/chat/completions"
    monkeypatch.delenv("SOFTLINE_EXTERNAL_ASSIST_ALLOW_HTTP", raising=False)
    with pytest.raises(ValueError, match="HTTPS"):
        ExternalAssistant(url, model="demo", token="demo-token", timeout=1)
    monkeypatch.setenv("SOFTLINE_EXTERNAL_ASSIST_ALLOW_HTTP", "1")
    assert ExternalAssistant(url, model="demo", token="demo-token", timeout=1).endpoint == url


def test_external_provider_uses_portable_chat_protocol(monkeypatch):
    import json

    import httpx

    assistant = ExternalAssistant("https://api.example.test/v1/chat/completions", model="test-model",
                                  token="test-token", timeout=1)
    create_client = httpx.AsyncClient
    source = "Пока в офисе пропадает питание нужно успеть сохранить работу"

    def fake_provider(request):
        assert request.url == httpx.URL(assistant.endpoint)
        assert request.headers["Authorization"] == "Bearer test-token"
        body = json.loads(request.content)
        assert body["model"] == "test-model" and not body["stream"]
        assert body["max_tokens"] >= 1024
        assert body["response_format"] == {"type": "json_object"}
        assert "chat_template_kwargs" not in body
        assert body["messages"][1] == {"role": "user", "content": source}
        plan = Plan(action="find", product="ИБП", query="ИБП", evidence=["пропадает питание"])
        return httpx.Response(200, json={"choices": [{"finish_reason": "stop",
                                                     "message": {"content": plan.model_dump_json()}}]})

    def client(**kwargs):
        assert not kwargs["trust_env"] and not kwargs["follow_redirects"]
        return create_client(transport=httpx.MockTransport(fake_provider), **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", client)
    plan, status = assistant.plan(source)
    assert status == "planned" and preserves_requirements(source, plan)


def test_external_upstream_timeout_and_cooldown(monkeypatch):
    assistant = ExternalAssistant("https://api.example.test/v1/chat/completions", model="m",
                                  token="secret", timeout=0.01)
    calls = []

    async def outage(body):
        calls.append(1)
        raise TimeoutError

    monkeypatch.setattr(assistant, "_exchange", outage)
    for _ in range(4):
        assert assistant.plan("Нужно выбрать то что решает задачу") == (None, "unavailable")
    assert len(calls) == 3


def test_external_fallback_only_sends_eligible_unresolved_customer_queries():
    params = {"requested": None, "mode": None, "automatic": True}
    empty = {"status": "clarify", "route": "clarify", "primary": [], "top_four": []}
    source = "Хотим чтобы при отключении света осталось время сохранить работу"
    assert external_assistance_allowed(source, empty, **params)
    assert not external_assistance_allowed(source, empty, **{**params, "requested": False})
    assert not external_assistance_allowed(source, empty, **{**params, "mode": "adaptive"})
    assert not external_assistance_allowed(source, {**empty, "top_four": [{"offer_id": "1"}]}, **params)
    assert not external_assistance_allowed("Спросите у person@example.test какое ПО здесь нужно", empty, **params)
    assert not external_assistance_allowed("Нужно позвонить +7 (999) 123-45-67 для точного подбора", empty, **params)


def test_external_configuration_is_opt_in_and_requires_all_credentials(monkeypatch):
    from searchapp.config import Settings

    monkeypatch.setenv("SOFTLINE_DSN", "dbname=unused")
    monkeypatch.delenv("SOFTLINE_EXTERNAL_ASSIST_TOKEN_FILE", raising=False)
    monkeypatch.delenv("SOFTLINE_EXTERNAL_ASSIST_TOKEN", raising=False)
    monkeypatch.setenv("SOFTLINE_EXTERNAL_ASSIST_URL", "https://api.example.test/v1/chat/completions")
    monkeypatch.setenv("SOFTLINE_EXTERNAL_ASSIST_MODEL", "model")
    with pytest.raises(ValueError, match="requires"):
        Settings.from_env()
    monkeypatch.setenv("SOFTLINE_EXTERNAL_ASSIST_TOKEN", "token")
    assert Settings.from_env().external_assistant_model == "model"


def test_search_api_tries_external_plan_after_miss_and_rechecks_it_with_host_filters(monkeypatch):
    from contextlib import nullcontext
    from types import SimpleNamespace

    from fastapi.testclient import TestClient

    from searchapp import api
    from searchapp.config import Settings

    source = "Коллегам нужно продолжить работу после отключения света"
    rewritten = "Источник бесперебойного питания"
    searches, planning = [], []
    local_reply = Plan(action="find", product="ИБП", query=rewritten, evidence=["отключения света"])
    result = {"status": "no_match", "route": "lexical", "reason": "no_candidates", "timings_ms": {},
              "primary": [], "top_four": [], "inventory": "priced"}

    def search(conn, query, filters, *args, **kwargs):
        searches.append((query, filters))
        if query == rewritten:
            return {**result, "timings_ms": {}, "status": "ok", "route": "catalog_capability",
                    "primary": [{"offer_id": "offer-1"}], "top_four": [{"offer_id": "offer-1"}],
                    "minimum_distinct_met": False}
        return {**result, "timings_ms": {}}

    def plan(self, query):
        planning.append(query)
        return local_reply, "planned"

    monkeypatch.setattr(api, "search", search)
    monkeypatch.setattr(api, "product_dialog", lambda *args: None)
    monkeypatch.setattr(api.analytics, "record_search", lambda *args: None)
    monkeypatch.setattr(api, "discover", lambda *args: [])
    monkeypatch.setattr(ExternalAssistant, "plan", plan)
    settings = Settings("dbname=unused", None, None, None, True, 1, 450, 0.78, 2, (), assistant_auto=True,
                        external_assistant_url="https://api.example.test/v1/chat/completions",
                        external_assistant_model="test-model", external_assistant_token="test-token")
    app = api.create_app(settings)
    app.state.pool = SimpleNamespace(connection=lambda: nullcontext(SimpleNamespace(
        execute=lambda *args: None, transaction=nullcontext)))
    app.state.semantic = None
    app.state.variant_secret = b"x" * 32
    client = TestClient(app)
    params = {"query": source, "filters": {"vendor": "Ippon"}}
    same = client.post("/api/v1/search", json={**params, "assist": False})
    assert same.status_code == 200 and same.json()["status"] == "no_match" and not planning
    good = client.post("/api/v1/search", json=params)
    assert good.status_code == 200 and good.json()["query"] == source
    assert good.json()["assist"] == {"available": False, "status": "refined", "provider": "external",
                                     "query": rewritten, "automatic": True}
    assert planning == [source]
    assert searches[-2:] == [(source, {"vendor": "ippon"}), (rewritten, {"vendor": "ippon"})]
    changed = client.post("/api/v1/search", json={**params, "query": source + " с бюджетом 50000 рублей"})
    assert changed.status_code == 200 and changed.json()["status"] == "no_match"
    assert len(planning) == 2 and searches[-1][0].endswith("50000 рублей")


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


@pytest.mark.parametrize("query", [
    "Обновление лицензии Касперский не возможно, почему автоматом подписка не продлевается, что делать",
    "Здравствуйте подскажите у нас 1с не работает курсор песочные часы подскажите в чем проблема мы обновились",
    "так у нас ноутбук не работает мы обновились и теперь все тормозит подскажите что делать короче",
    "Нужна лицензия на пять сотрудников астра лиinux или астра лицензия сколько стоит подскажите",
])
def test_stream_of_thought_detects_rambling_and_voice_like_queries(query):
    assert stream_of_thought(query)


@pytest.mark.parametrize("query", [
    "ноутбук для работы с таблицами",
    "Нужен ноутбук без Windows до 50000 рублей",
    "ИБП для маршрутизатора",
    "Артикул JX-4270-X",
])
def test_stream_of_thought_ignores_plain_product_queries(query):
    assert not stream_of_thought(query)


def test_external_assist_accepts_stream_of_thought_even_with_search_results():
    params = {"requested": True, "mode": None, "automatic": False}
    result = {"status": "ok", "route": "lexical", "reason": "catalog_match",
              "primary": [{"offer_id": "1"}], "top_four": [{"offer_id": "1"}]}
    query = "Здравствуйте подскажите у нас 1с не работает обновились почему подписка не продлевается что делать"
    assert stream_of_thought(query)
    assert external_assistance_allowed(query, result, **params)


def test_search_input_accepts_500_character_query():
    from searchapp.api import SearchInput

    assert SearchInput(query="x" * 500).query == "x" * 500
    with pytest.raises(ValueError):
        SearchInput(query="x" * 501)
