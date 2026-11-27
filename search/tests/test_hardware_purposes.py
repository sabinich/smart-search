from searchapp.hardware_purposes import Purpose, purpose_topics


def test_a_purpose_needs_independent_catalog_evidence():
    profiles = [
        Purpose("Резаки", "резаки бумаги", (("бумаг", "картон"), ("рез", "подрез"))),
        Purpose("Ножницы", "ножницы", (("картон",), ("фигур",))),
    ]
    assert [topic.label for topic in purpose_topics(
        "Надо ровно подрезать стопку бумаги для пропусков", profiles
    )] == ["резаки бумаги"]
    assert not purpose_topics("Нужен картон для печати", profiles)
    assert not purpose_topics("Не ищем прибор для бумаги или для резки", profiles)


def test_a_quote_or_named_product_stays_on_the_identity_route():
    profiles = [Purpose("Мониторы", "мониторы", (("экран",), ("рабоч",)))]
    assert not purpose_topics('Ищем именно «Экран А-17» для рабочих мест', profiles)


def test_shared_purpose_can_propose_a_clarification():
    profiles = [
        Purpose("Лазерные принтеры", "лазерные принтеры", (("печат",), ("бумаг",))),
        Purpose("Струйные принтеры", "струйные принтеры", (("печат",), ("бумаг",))),
    ]
    assert len(purpose_topics("Нужна печать на бумаге в переговорной", profiles)) == 2


def test_purpose_index_keeps_close_catalog_classes_as_choices():
    from searchapp.hardware_purposes import PurposeIndex

    profiles = [
        Purpose("Сканеры", "Оцифровать стопку", (("скан",), ("бумаг",)), examples=("Стопка листов",)),
        Purpose("Сканеры", "Сканировать договоры", (("скан",), ("договор",)), examples=("Скан договоров",)),
        Purpose("МФУ", "Оцифровать и напечатать", (("скан",), ("печат",)), examples=("Печать и копия",)),
    ]

    class Encoder:
        def encode(self, examples):
            return [[0.91, 0], [0.909, 0], [0.904, 0.91]][:len(examples)]

    index = PurposeIndex(Encoder(), profiles=profiles)
    decisive, nearby = index.classify([1, 0])
    assert not decisive
    assert [topic.label for topic in nearby] == ["Оцифровать стопку", "Оцифровать и напечатать"]
    decisive, nearby = index.classify([0, 1], "Нужно сканировать")
    assert not decisive
    assert [topic.label for topic in nearby] == ["Оцифровать и напечатать"]
    decisive, nearby = index.classify([0, 1], "Нужно сканировать и печатать")
    assert decisive.label == "Оцифровать и напечатать"
    assert not nearby
