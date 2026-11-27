import pytest

from searchapp.function_intent import function_topic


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
    from searchapp.function_intent import function_requirements
    from searchapp.structured_facets import eligible_values

    query = "Нужен аппарат печатать схемы А0 с рулона вместо склейки листов"
    topic = function_topic(query)
    assert topic.label == "Плоттеры"
    req = function_requirements(topic, query)
    assert eligible_values({"paper_max": ("a0",)}, req)
    assert not eligible_values({"paper_max": ("a1",)}, req)
    assert not eligible_values({}, req)
