import re

import pytest

from searchapp.function_intent import function_requirements, function_topic
from searchapp.normalize import text_key


@pytest.mark.parametrize("query, label", [
    ("В письмах много PDF из сканера. Нужна утилита извлечь текст из сканов и править в редакторе", "Распознавание текста"),
    ("В офисе надо вести реестр паркa компьютеров, видеть установленное ПО и состав железа", "Учёт компьютеров"),
    ("Ищу чем преобразовать сигнал с RJ45 в оптический кабель в соседний корпус", "Медиаконвертеры"),
    ("На приёмке склада нужен ручной прибор с экраном, читать штрихкоды и обновлять остатки", "Терминалы сбора данных"),
    ("Хотим вести реестр рабочих ПК и понимать где какой компьютер стоит", "Учёт компьютеров"),
    ("Ищу чем выдавать сотрудникам помощь и подключаться к их рабочим столам удалённо", "Удалённое управление компьютерами"),
    ("В филиале поставили камеры. Нужна программа, чтобы смотреть трансляцию и архив записей", "ПО для видеонаблюдения"),
    ("Офисный компьютер вырубается когда свет гаснет. Что купить, чтобы успеть сохранить файлы?", "ИБП для рабочего места"),
    ("Для упаковки надо самим печатать этикетки с кодом товара и клеить на коробки", "Принтеры этикеток"),
    ("Хотим поставить программу чтобы регулярно делать копии данных и потом восстановить файлы", "Резервное копирование"),
])
def test_action_and_object_identify_a_catalog_function(query, label):
    assert function_topic(query).label == label


@pytest.mark.parametrize("query", [
    "Нужен ноутбук чтобы моделировать трёхмерные сцены, рендерить их и настроить свет",
    "Ищу принтер, в котором сканирование и распознавание текста на кнопке",
    "Нужен OCR без Интернета, чтобы распознавать сканы текста",
    "Не нужна программа для распознавания текста из отсканированных страниц",
    "OCT-A2341", "Как купить антивирус и ноутбук?", "Нужен абонемент в бассейн",
])
def test_function_never_replaces_the_requested_product_or_hides_an_exclusion(query):
    assert function_topic(query) is None


def test_printing_function_keeps_the_required_paper_size():
    from searchapp.structured_facets import eligible_values

    query = "Нужен аппарат печатать схемы А0 с рулона вместо склейки листов"
    topic = function_topic(query)
    assert topic.label == "Плоттеры"
    req = function_requirements(topic, query)
    assert eligible_values({"paper_max": ("a0",)}, req)
    assert not eligible_values({"paper_max": ("a1",)}, req)
    assert not eligible_values({}, req)


@pytest.mark.parametrize("query, label, category, accepted, rejected", [
    ("Нам нужен отдельный принтер для печати наклеек на ящики", "Принтеры этикеток", "Принтеры",
     "Термопринтер TSC TE310 203dpi для печ.этик. черный", "Чековый принтер MERTECH G80"),
    ("Подберите бумагу формата A1 для плоттера, печатаем выкройки с рулона", "Бумага для плоттеров", "Расходные материалы",
     "Бумага белый Lomond 24&quot;(A1) 610мм-30м", "Бумага белый Lomond 36&quot;(A0) 914мм-30м"),
    ("Ищем утилиту, чтобы стереть содержимое SSD без возможности восстановления", "Удаление информации",
     "Программы для очистки диска", "O&O SafeErase (лицензия Workstation Edition)", "Шредер Office Kit"),
    ("Купим готовый онлайн-курс, чтобы провести вводный инструктаж для новичков", "Вводные электронные курсы",
     "Обучающие программы", "Электронный курс Вводный инструктаж (лицензия)", "Adobe Captivate (лицензия)"),
    ("Подбираем ПО для оптимизации раскроя листов ЛДСП", "Раскрой мебельных плит",
     "Программы для мебельного производства", "bCAD Мебель (включая bCUT)", "bCAD Мебель (лицензия)"),
    ("Какой программой отфильтровать и сшить облако точек после съемки?", "Обработка облаков точек",
     "Инфраструктура: изыскания, генплан, транспорт", "ТИМ КРЕДО 3D СКАН (фильтрация облаков точек)", "Autodesk InfraWorks"),
    ("Нужно регистрировать обращения в техподдержку и отслеживать их статус", "Service Desk",
     "Системы автоматизации", "AuditPro Helpdesk (лицензия)", "Tripwire App (интеграция с Service Desk)"),
    ("Ищем платформу, чтобы проводить регулярные онлайн-вебинары для клиентов", "Платформы для вебинаров",
     "Программное обеспечение для онлайн общения", "VKurse Classic Webinars (подписка)", "VKurse Classic Meetings"),
    ("Чем вести инвентаризацию имущества по радиочастотным меткам? Считыватели стоят.", "Инвентаризация с RFID",
     "Складские программы", "DataMobile: Invent, Модуль RFID (подписка)", "DataMobile: Invent (подписка)"),
    ("Подскажите, чем делать резервные копии виртуальных машин целиком", "Резервное копирование виртуальных машин",
     "Программное обеспечение для резервного копирования", "Paragon VM Backup (лицензия)", "Paragon Hard Disk Manager"),
])
def test_purchase_subject_requires_matching_category_and_offer_title(query, label, category, accepted, rejected):
    topic = function_topic(query)
    assert topic is not None and topic.label == label
    assert re.search(topic.category_pattern, text_key(category))
    title = (topic.title_pattern.replace(r"\m", r"(?<!\w)").replace(r"\M", r"(?!\w)")
             .replace("[[:alpha:]]", r"[^\W\d_]").replace("[[:space:]]", r"\s"))
    assert re.search(title, text_key(accepted))
    assert not re.search(title, text_key(rejected))


def test_roll_paper_uses_the_requested_format_even_with_a_larger_host():
    query = "Плоттер А0 уже работает. Нужна рулонная бумага А1 для инженерных чертежей."
    topic = function_topic(query)
    assert topic is not None and topic.label == "Бумага для плоттеров"
    assert "[aа]1" in topic.title_pattern
    assert function_requirements(topic, query) == ()


@pytest.mark.parametrize("query", [
    "Ищем готовые этикетки для имеющегося принтера, будем печатать коды товаров",
    "Нужен лазерный сканер, чтобы снимать и сшивать облака точек",
    "Выбираем станок для раскроя плит МДФ, программа уже есть",
    "Нужны RFID-считыватели для инвентаризации коробок на складе",
    "Подберите ПО для очистки диска от временных файлов",
    "Нужна программа, чтобы восстановить случайно стертые файлы с SSD",
    "Проводим вебинары для партнеров каждый месяц",
])
def test_related_context_does_not_imply_a_different_purchase(query):
    assert function_topic(query) is None
