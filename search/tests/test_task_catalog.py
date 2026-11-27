from searchapp.hardware_specs import Spec, parse_requested_specs
from searchapp.task_catalog import TaskCatalog, TaskProfile, task_subject


class SmallEncoder:
    def encode(self, texts, *, query=False):
        return [
            [0.3, 0.9, 0.3] if "оптики" in text else
            [0.9, 0.3, 0.3] if "волокна" in text else
            [0.3, 0.3, 0.9]
            for text in texts
        ]


def index():
    return TaskCatalog(SmallEncoder(), (
        TaskProfile("913", "Преобразователи среды", "медиаконвертер",
                    ("Перевести сигнал с волокна на витую пару",), ("Переход с волокна на медь",)),
        TaskProfile("913", "Вставные модули", "трансивер",
                    ("Вставить деталь для оптики в свободный слот",), ("Установить сменную часть для оптики",)),
        TaskProfile("628", "Весы", "",
                    ("Измерить вес коробки",), ("Узнать массу упаковки",)),
    ))


def test_nearby_subtypes_in_same_feed_category_remain_separate_candidates():
    ranked = index().rank("деталь для оптики в свободный слот", [0.3, 0.9, 0.3])
    assert [row.profile.title_pattern for row in ranked if row.profile.category_id == "913"] == [
        "трансивер", "медиаконвертер",
    ]


def test_host_category_scope_applies_before_selecting_candidates():
    ranked = index().rank("измерить вес коробки", [0.3, 0.3, 0.9], category_scope={"913"})
    assert ranked and {row.profile.category_id for row in ranked} == {"913"}


def test_implicit_switch_enforces_port_count_after_subtype_resolution():
    text = "Надо расширить локалку, не менее 24 портов под рабочие места"
    assert Spec("switch_ports", "ge", "24") not in parse_requested_specs(text).constraints
    assert Spec("switch_ports", "ge", "24") in parse_requested_specs(text, category_id="85741").constraints


def test_goal_preserves_true_alternatives_and_drops_owned_equipment():
    frame, disjunction = task_subject(
        "Компьютер уже есть. Нужно снимать улицу или открывать дверь для гостя."
    )
    assert disjunction
    assert "открывать дверь" in frame.goal and "компьютер" not in frame.goal
    assert "компьютер" in frame.context


def test_short_task_can_be_eligible_for_subtype_search():
    assert task_subject("Чем снять засохшую краску?")
    assert task_subject("Сетевая карта") is None


def test_ranked_scope_selection_checks_offer_evidence_before_committing():
    from searchapp.offer_retrieval import OfferDemand, OfferRecord, OfferTaskIndex
    from searchapp.structured_facets import Condition
    from searchapp.task_catalog import TaskCandidate, TaskProfile, select_task

    incorrect = TaskProfile("1", "ordinary dock", "", ("USB",), ("dock",))
    compatible = TaskProfile("2", "docking station with display", "", ("DisplayPort",), ("display dock",))
    ranks = [TaskCandidate(incorrect, 3.1, .31, 12, .84, .89),
             TaskCandidate(compatible, 2.75, .30, 11, .84, .89)]
    idx = OfferTaskIndex([
        OfferRecord("usb", "1", "dock", (), frozenset({"usb"}), frozenset(), (), values={"proof:feature": ("other",)}),
        OfferRecord("dp", "2", "dock", (), frozenset({"displayport"}), frozenset(), (), values={"proof:feature": ("yes",)}),
    ])
    demand = OfferDemand(interfaces=frozenset({"displayport"}), values=(Condition("proof:feature", "eq", "yes"),))
    picked, directions = select_task(ranks, offer_index=idx, demand=demand)
    assert picked.category_id == "2"
    assert directions == []


def test_scope_selection_cannot_invent_a_proven_match_when_catalog_has_none():
    from searchapp.offer_retrieval import OfferDemand, OfferTaskIndex
    from searchapp.task_catalog import TaskCandidate, TaskProfile, select_task
    profile = TaskProfile("1", "adapter", "", ("USB",), ("adapter",))
    ranks = [TaskCandidate(profile, 3.1, .31, 12, .84, .89)]
    assert select_task(ranks, offer_index=OfferTaskIndex([]),
                       demand=OfferDemand(interfaces=frozenset({"hdmi"}))) == (None, [])
