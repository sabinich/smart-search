from searchapp.task_match import task_frames, task_matches
import pytest


def test_disjunction_requires_two_independently_supported_product_types():
    from searchapp.task_match import hardware_choice

    choices = hardware_choice("Нужна веб-камера для созвонов или монитор для офиса")
    assert [topic.label for topic, _ in choices] == ["вебкамеры", "мониторы"]
    assert hardware_choice("Нужна док-станция с HDMI или DisplayPort") == ()
    assert hardware_choice("Нужны настольные компьютеры или офисные ПК") == ()


def test_excludes_owned_and_rejected_equipment_from_the_requested_action():
    frame = task_frames(
        "Ноутбук и акустика уже есть. Нужен способ записывать речь сотрудников на ПК. "
        "Воспроизводить музыку не нужно."
    )
    assert "записывать речь" in frame.goal
    assert "акустика" not in frame.goal and "музыку" not in frame.goal
    assert "акустика" in frame.context and "музыку" in frame.rejected


def test_completed_purchase_is_context_for_the_new_request():
    frame = task_frames("Закупили рабочие ноутбуки. Нужно присоединить мониторы и клавиатуры одним шнуром.")
    assert "ноутбуки" in frame.context and "ноутбуки" not in frame.goal
    assert "присоединить" in frame.goal
    target = task_frames("Нужно закупить рабочие ноутбуки для диспетчеров.")
    assert "ноутбуки" in target.goal and not target.context


@pytest.mark.parametrize("query, label", [
    ("Для сотрудников уже взяли ноутбуки. Как одним шнуром подключать экран и мышь вместе?", "Подключение периферии к ноутбуку одним кабелем"),
    ("Для сотрудников надо запитать телефон в дороге, розетки поблизости нет.", "Автономная подзарядка телефона"),
    ("Требуется передавать изображение с компьютера на белую стену в переговорной.", "Проекция изображения на стену или экран"),
])
def test_task_signatures_confirm_role_from_independent_facts(query, label):
    assert [topic.label for topic in task_matches(query)] == [label]


def test_task_class_can_enforce_a_subtype_inside_a_mixed_feed_leaf():
    topics = task_matches(
        "На имеющийся компьютер надо записывать голос при обучении. Слушать будем через то, что уже подключено."
    )
    assert [topic.label for topic in topics] == ["Микрофоны для записи речи"]
    assert topics[0].title_pattern


def test_task_class_uses_function_and_object_together():
    assert not task_matches("Нужна запись речи в реестре сотрудников")
    assert not task_matches("Ищем программу для записи речи на компьютер")
    topics = task_matches(
        "Хотим отвести несколько гнезд от розетки для разных приборов и убрать импульсные скачки."
    )
    assert [topic.label for topic in topics] == ["Сетевые фильтры"]


def test_postfix_negation_does_not_hide_the_affirmative_request():
    frame = task_frames("Камера уже стоит. Сохранять её трансляцию на диск нужно, выводить видео на экран не надо.")
    assert "сохранять" in frame.goal
    assert "выводить видео" in frame.rejected


def test_audio_output_and_installation_location_do_not_imply_loudspeakers():
    assert not task_matches("Надо воспроизводить звук диспетчеру в шумном помещении без помех коллегам")
