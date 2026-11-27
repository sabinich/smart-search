from datetime import date
from decimal import Decimal
from types import SimpleNamespace

from searchapp.promotions import offer_promotion
from searchapp.workplace_addons import _red_license, workplace_addons


def row(code, family, title, vendor, license_type, **fields):
    return {
        "vendor_code": code, "family_id": family, "offer_id": code,
        "doc_key": f"family:{family}" if family else f"offer:{code}", "title": title,
        "vendor": vendor, "license_type": license_type, "kind": "software" if family else "hardware",
        "url": f"https://store.softline.ru/item/{code}", "category": "ПО" if family else "Ноутбуки", **fields,
    }


def test_exact_software_hardware_edges_respect_shared_platform_and_cart_contents():
    laptop = row("90NX0801-M00EU0", None, "Ноутбук ASUS ExpertBook B1 B1503CVA", "ASUS", None, factory_os=["Без ОС"])
    windows = row("FQC-10572", "286676", "Microsoft Windows 11 Pro", "Программы и лицензии Microsoft Corporation", "esd")
    office = row("EP2-06605", "391338", "Microsoft Office для дома и бизнеса 2024", "Microsoft", "full")
    av = row("KL4141RCEFS", "3761", "Kaspersky Small Office Security", "«Лаборатория Касперского»", "полная версия")
    database = SimpleNamespace(execute=lambda *_args: SimpleNamespace(fetchall=lambda: [laptop, windows, office, av]))
    assert {offer["offer_id"] for offer in workplace_addons(database, [laptop], "")} == {
        windows["offer_id"], office["offer_id"], av["offer_id"],
    }
    assert {offer["offer_id"] for offer in workplace_addons(database, [av], "антивирус")} == {office["offer_id"]}
    assert not workplace_addons(database, [av], "антивирус под Linux")
    assert {offer["offer_id"] for offer in workplace_addons(database, [windows, laptop], "")} == {
        office["offer_id"], av["offer_id"],
    }
    assert not workplace_addons(database, [office], "Microsoft Office для Mac")
    office["platform"] = "macos"
    assert not workplace_addons(database, [office], "")
    office.pop("platform")
    laptop["factory_os"] = ["Windows 11 Home"]
    assert not workplace_addons(database, [laptop], "")


def test_promotion_requires_live_matching_offer_price_identity_and_campaign_dates():
    day = date(2026, 11, 28)
    card = {"offer_id": "528070", "title": "ПАК UserGate NGFW С100 без ограничений",
            "url": "https://store.softline.ru/entensys/-528070/", "vendor": "UserGate",
            "availability": True, "currency": "RUB", "price": Decimal(229000)}
    assert offer_promotion(card, today=day)["ends_on"] == "2026-12-31"
    assert offer_promotion(card, today=date(2027, 1, 1)) is None
    assert offer_promotion({**card, "price": 457700}, today=day) is None
    assert offer_promotion({**card, "availability": False}, today=day) is None
    assert offer_promotion({**card, "offer_id": "999"}, today=day) is None


def test_red_os_uses_the_version_next_to_the_product_name():
    red = row("RED-8", "example", "Операционная система РЕД ОС версия 8.1", "РЕД СОФТ", "полная версия", platform="x86-64")
    assert _red_license(red)
    assert not _red_license({**red, "title": "РЕД ОС 7.3, лицензия на 8 рабочих станций"})
    assert not _red_license({**red, "platform": "aarch64"})
