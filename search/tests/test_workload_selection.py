from searchapp.workload_selection import NotebookWorkload


def offer(gpu, ram, vram=None, *, unit="ГБ", os="Без ОС"):
    attrs = {
        "Видеопроцессор": [gpu],
        "Объем установленной ОЗУ": [ram],
        "Операционная система": [os],
    }
    if vram is not None:
        attrs["Ёмкость дискретной видеопамяти"] = [vram]
    return dict(
        attributes=attrs, raw_attributes=attrs, attribute_units={"Ёмкость дискретной видеопамяти": [unit]}
    )


def test_workload_resolves_the_purchased_object_and_reuses_specs():
    cases = (
        ("Какой ноут нужен под блендер", "3D-моделирование"),
        ("ноутбук Lenovo для 3д моделирования с 32 ГБ ОЗУ", "3D-моделирование"),
        ("ноутбук для видеомонтажа 4К", "Видеомонтаж"),
        ("ноутбук для рендера в Adobe Premiere Pro", "Видеомонтаж"),
        ("ноутбук для Revit и сложных моделей", "Revit"),
    )
    for query, expected in cases:
        workload = NotebookWorkload.match(query)
        assert workload.profile.label == expected
        assert workload.unverified_terms("lenovo") == []
    for query in ("блендер для кухни", "подставка для ноутбука под Blender", "ноутбук, не для Blender"):
        assert NotebookWorkload.match(query) is None
    assert NotebookWorkload.match("ноутбук для Blender только с экраном OLED").unverified_terms(None)


def test_distinguishes_rendering_from_basic_work_and_proves_memory_on_the_same_offer():
    low = offer("AMD Radeon 680M", "16 ГБ")
    dedicated = offer("NVIDIA GeForce RTX 5060", "16 ГБ", "8")
    ambiguous = offer("NVIDIA GeForce RTX 5060", "32 ГБ", "8", unit=None)
    workstation = offer("NVIDIA GeForce RTX 5070 Ti", "32 ГБ", "12")
    basic = NotebookWorkload.match("ноутбук для Blender")
    assert basic.rank([low])[1]
    assert [item[2] for item in basic.rank([low, dedicated, ambiguous, workstation])[0]] == [
        workstation,
        dedicated,
    ]
    render = NotebookWorkload.match("ноутбук для рендера в Cycles")
    assert render.rank([low, ambiguous]) == ([], False)
    assert [item[2] for item in render.rank([low, dedicated])[0]] == [dedicated]
    edit = NotebookWorkload.match("ноутбук для монтажа видео 4к")
    assert [item[2] for item in edit.rank([dedicated, workstation])[0]] == [workstation]
    revit = NotebookWorkload.match("ноутбук для Revit")
    assert revit.rank([offer("NVIDIA GeForce RTX 5060", "32 ГБ", "8", os="Linux")]) == ([], False)


def test_leading_software_goal_does_not_leave_part_of_gpu_requirement_unparsed():
    selection = NotebookWorkload.match("Для Cycles нужен ноутбук с рендером на видеокарте")
    assert selection is not None and selection.gpu_render
    assert not selection.unverified_terms(None)


def test_cad_and_photo_profiles_check_workload_tier_and_installed_os():
    medium = offer("NVIDIA GeForce RTX 5060", "16 ГБ", "8", os="Windows 11 Pro")
    large = offer("NVIDIA GeForce RTX 5070 Ti", "32 ГБ", "12")
    linux = offer("NVIDIA GeForce RTX 5070 Ti", "32 ГБ", "12", os="Linux")
    cad = NotebookWorkload.match("ноутбук под AutoCAD для 3д моделирования")
    assert cad.profile.label == "AutoCAD"
    assert not cad.unverified_terms(None)
    assert [item[2] for item in cad.rank([medium, large, linux])[0]] == [large]
    photo = NotebookWorkload.match("ноутбук для фотошопа")
    assert not photo.unverified_terms(None)
    assert [item[2] for item in photo.rank([medium, linux])[0]] == [medium]
