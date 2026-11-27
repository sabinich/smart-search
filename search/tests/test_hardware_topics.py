import re

import pytest

from searchapp.hardware_topics import HARDWARE_TOPICS
from searchapp.normalize import text_key


def matches(query):
    return [topic for topic in HARDWARE_TOPICS if topic.cue.search(text_key(query))]


@pytest.mark.parametrize(("query", "label", "category"), [
    ("Нужны ноутбуки для выездных сотрудников", "ноутбуки", "Ноутбуки"),
    ("Док-станция для ноутбука с USB-C", "док-станции для ноутбуков", "Док-станции для ноутбуков"),
    ("Рабочая станция для расчётов и САПР", "рабочие станции", "Десктопы"),
    ("Ethernet switch with PoE", "сетевые коммутаторы", "Коммутаторы"),
    ("Сетевой свитч на 24 порта", "сетевые коммутаторы", "Коммутаторы"),
    ("Нужно сетевое хранилище для общих файлов", "сетевые хранилища NAS", "Сетевые хранилища (NAS)"),
    ("ИБП для NAS", "источники бесперебойного питания", "ИБП (Источники бесперебойного питания)"),
    ("Экран для компьютера на рабочее место", "мониторы", "Мониторы"),
    ("Твердотельный накопитель для апгрейда", "внутренние SSD", "Внутренние твердотельные накопители (SSD)"),
    ("Жёсткий диск под рабочие данные", "жесткие диски", "Жесткие диски"),
    ("Нужен внешний HDD для переноса файлов", "внешние HDD", "Внешние HDD"),
    ("Лазерное МФУ для документов в офисе", "принтеры и МФУ", "Принтеры и МФУ"),
    ("Подберите оборудование, чтобы оцифровать бумажные договоры", "сканеры документов", "Сканеры"),
    ("Оборудование для небольшой переговорной", "оборудование для переговорных", "Конференц-связь"),
    ("Спикерфон для видеозвонков", "спикерфоны", "Спикерфоны"),
    ("Веб-камера с микрофоном", "вебкамеры", "Вебкамеры"),
    ("Нужны стоечные серверы, 2U", "стоечные серверы", "Rack-серверы"),
    ("Нужен физический сервер для офиса", "серверы", "Rack-серверы"),
    ("Микросервер для локальных задач", "серверы", "Микросерверы"),
    ("Серверный шкаф на 42U", "серверные стойки", "Стойки серверные"),
])
def test_buyer_cue_matches_a_verified_catalog_category(query, label, category):
    alternatives = matches(query)
    assert [topic.label for topic in alternatives] == [label]
    assert alternatives[0].kind == "hardware"
    assert re.fullmatch(alternatives[0].category_pattern, text_key(category))


@pytest.mark.parametrize("query", [
    "не нужны ноутбуки",
    "драйвер для офисного принтера",
    "антивирус для ноутбука",
    "прошивка для сетевого коммутатора",
    "подставка для ноутбука",
    "батарея для ИБП",
    "адаптер USB для внешнего HDD",
    "принтер этикеток для складской маркировки",
    "сканер уязвимостей для сети",
    "сканер",
    "облачное хранилище файлов",
    "Nintendo Switch",
    "KVM-коммутатор",
    "switch",
    "ПО для мониторинга сети",
    "UPS delivery tracking",
    "ВКС для удаленной команды",
    "внешний SSD",
    "сумка для ноутбука",
    "шкаф для документов",
    "лицензия на сервер",
    "Windows Server",
    "облачный сервер",
    "док-станция для HDD",
])
def test_ambiguous_named_or_accessory_intents_do_not_choose_hardware(query):
    assert matches(query) == []


def test_negated_accessory_mention_does_not_hide_the_requested_workstation():
    assert [topic.label for topic in matches("Рабочая станция без монитора")] == ["рабочие станции"]


def test_a_barcode_scanner_uses_its_own_catalog_leaf():
    [topic] = matches("сканер штрихкодов")
    assert topic.label == "сканеры штрихкодов"
    assert re.fullmatch(topic.category_pattern, "сканеры штрихкодов")


def test_workstation_and_rack_server_titles_preserve_the_mixed_leaf_boundary():
    workstation = matches("рабочая станция")[0]
    rack = matches("стоечный сервер")[0]
    assert re.fullmatch(workstation.category_pattern, "rack-серверы")
    for title in ("Рабочая станция DEPO Race ST918", "Rack-сервер DEPO Storm 3470S2A", "Сервер INFERIT RS108"):
        title = text_key(title)
        is_workstation = title.startswith("рабочая станция")
        assert bool(re.search(workstation.title_pattern, title)) == is_workstation
        assert bool(re.search(rack.title_pattern, title)) != is_workstation


def test_exact_category_patterns_exclude_adjacent_classes():
    category_labels = {
        "ноутбуки": ("Док-станции для ноутбуков", "Источники питания для ноутбуков"),
        "источники бесперебойного питания": ("Аксессуары для ИБП", "Сменные батареи для ИБП"),
        "сетевые хранилища NAS": ("Сетевые системы хранения данных",),
        "сканеры документов": ("3D Сканеры", "Сканеры штрихкодов", "Сканеры уязвимостей"),
        "внешние HDD": ("HDD external case", "Жесткие диски"),
        "серверные стойки": ("Серверы и опции", "Шасси и платформы"),
    }
    by_label = {topic.label: topic for topic in HARDWARE_TOPICS}
    assert len(by_label) == len(HARDWARE_TOPICS)
    for label, adjacent in category_labels.items():
        assert all(not re.search(by_label[label].category_pattern, text_key(category)) for category in adjacent)


@pytest.mark.parametrize(("query", "category"), [
    ("Копир уже есть, а нужен прибор нарезать старые бумаги перед утилизацией", "Шредеры"),
    ("Подбираем радиотрубку DECT для кабинета", "Телефоны DECT"),
    ("Ищем готовый набор из мыши и клавиатуры для новых операторов", "Клавиатуры, мыши, комплекты"),
    ("Нужен маленький компьютер, у которого дисплей и ПК в одном корпусе", "Моноблоки"),
    ("Свитч уже купили. Нужны сетевые шнуры с коннекторами на обоих концах", "Кабели, переходники, разъемы"),
    ("Для организации ищем NAS чтобы хранить рабочие папки совместно", "Сетевые хранилища (NAS)"),
    ("На столы подбираем отдельные SIP-аппараты для звонков", "IP-телефоны"),
    ("Хотим печатать и сканировать на одном устройстве", "Принтеры и МФУ"),
])
def test_hardware_request_binds_the_device_to_its_catalog_category(query, category):
    from searchapp.hardware_topics import hardware_request

    topic = hardware_request(query)
    assert topic is not None
    assert re.fullmatch(topic.category_pattern, text_key(category))


@pytest.mark.parametrize("query", [
    "Ищем программу для подключения к NAS из дома",
    "Не нужны камеры или роутеры, посоветуйте что-нибудь",
    "Нужен монитор ASUS для переговорной",
    "Нужен ноутбук или мини-ПК для обучения",
    "Нужен Wi-Fi адаптер Netgear, конкретная модель A7000",
    "Нужна клавиатура для Lenovo ThinkPad",
    "Подберите сервер Аквариус T50 для небольшого офиса",
    "Нужен монитор Самсунг S24R350 для кабинета",
])
def test_hardware_request_defers_ambiguous_and_named_queries(query):
    from searchapp.hardware_topics import hardware_request

    assert hardware_request(query) is None
