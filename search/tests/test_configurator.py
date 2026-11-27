import base64
import json
from dataclasses import replace
from decimal import Decimal

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from searchapp import configurator
from searchapp.configurator_catalog import CatalogOffer
from searchapp.configurator_requirements import Requirements, Selection, extract_requirements
from searchapp.configurator_validation import validate_configuration


@pytest.fixture
def rack():
    return CatalogOffer(
        offer_id="482054", title="Rack-сервер SUPERMICRO SuperServer 621P-TRT",
        vendor="SUPERMICRO", vendor_code="SYS-621P-TRT.", category="Rack-серверы",
        category_root="Серверы и опции", kind="hardware", available=True, price=Decimal("290000"),
        currency="RUB", url="https://store.softline.ru/catalog/server/",
        description="Rackmount, 2U, 2 × Intel Xeon Silver 4410Y (2GHz), 128GB DDR5, SSD 480GB, LAN 10 Гбит/с",
        attributes={"Высота Rackmount": ["2U"], "Макс. объем памяти": ["4096"], "Установлено CPU": ["2"]},
    )


def test_extraction_exposes_editable_values_and_unmodelled_conditions():
    result = extract_requirements(
        "Нужен rack-сервер 2U, x86-64, ОЗУ от 128 ГБ, SSD 480 GB, без ОС. "
        "Два блока питания и RAID 10."
    )
    req = result["requirements"]
    assert (req.host_form, req.rack_units, req.architecture, req.os_family) == ("rack", 2, "x86_64", "none")
    assert (req.ram.operator, req.ram.gb, req.storage_kind, req.storage.gb) == ("min", 128, "ssd", 480)
    assert "128" in result["evidence"]["ram"]
    assert req.review_required and any("RAID 10" in item for item in result["unresolved"])


def test_conflicting_and_ambiguous_text_requires_review():
    req = extract_requirements("ОЗУ 64 ГБ или 128 ГБ RAM. Windows Server 2025 или Astra Linux 1.8.")["requirements"]
    assert req.ram is None and req.os_family == "unspecified" and req.review_required


def test_missing_installed_values_and_known_failures_are_distinct(rack):
    req = Requirements.model_validate({
        "os_family": "none", "host_form": "rack", "rack_units": 2, "architecture": "x86_64",
        "ram": {"gb": 128}, "storage": {"gb": 480}, "storage_kind": "ssd",
    })
    selected = Selection(host=rack.offer_id)
    assert validate_configuration(req, selected, {rack.offer_id: rack}, {})["status"] == "verified"
    larger_ram = req.model_copy(update={"ram": req.ram.model_copy(update={"gb": 512})})
    mismatch = validate_configuration(larger_ram, selected, {rack.offer_id: rack}, {})
    assert mismatch["status"] == "conflict"
    assert mismatch["quote"] is None
    assert next(c for c in mismatch["checks"] if c["code"] == "ram")["status"] == "conflict"
    missing = validate_configuration(req, selected, {rack.offer_id: replace(rack, description="")}, {})
    assert missing["status"] == "unknown"
    assert next(c for c in missing["checks"] if c["code"] == "ram")["status"] == "unknown"
    disputed_rack = replace(rack, quality_details={"blocked_fields": ["Объем установленной ОЗУ"]})
    disputed = validate_configuration(req, selected, {rack.offer_id: disputed_rack}, {})
    assert next(c for c in disputed["checks"] if c["code"] == "ram")["status"] == "unknown"


def test_nominal_disks_do_not_prove_raid_usable_capacity(rack):
    req = Requirements(os_family="none", storage={"gb": 480}, storage_kind="usable")
    result = validate_configuration(req, Selection(host=rack.offer_id), {rack.offer_id: rack}, {})
    assert result["status"] == "unknown"
    assert next(c for c in result["checks"] if c["code"] == "storage")["evidence"] == []
    assert result["quote"]["mode"] == "draft"


def test_exact_inferit_and_red_os_evidence_is_scoped():
    host = CatalogOffer(
        offer_id="542031",
        title="Сервер INFERIT RS108 R1G3D32/2x4314/2x16GB/2x1TB/9361-8i/4x1GbE/2x1200W",
        vendor="Инферит", vendor_code="IFS 00886", category="Rack-серверы", category_root="Серверы и опции",
        kind="hardware", available=True, price=Decimal("500000"), currency="RUB",
        url="https://store.softline.ru/inferit/ifs-00886-542031/",
    )
    os = CatalogOffer(
        offer_id="499417", title="РЕД СОФТ РЕД ОС Стандартная редакция, Конфигурация Сервер",
        vendor="РЕД СОФТ", vendor_code="REDOS-SRV-STD-UP0-1YE-0126",
        category="Российские операционные системы (Импортозамещение)", category_root="Операционные системы",
        kind="software", available=True, price=Decimal("15000"), currency="RUB",
        url="https://store.softline.ru/redsoft/redos-srv-std-up0-1ye-0825-499417/",
        license_type="полная версия",
        attributes={"Совместимая архитектура/платформа": ["x86-64"], "Тип организации": ["Коммерческая"]},
    )
    req = extract_requirements(
        "Стоечный сервер 1U, артикул IFS 00886, x86-64. ОЗУ от 32 ГБ, накопители от 2 ТБ. "
        "РЕД ОС 8 стандартная, 1 инсталляция. Коммерческая организация."
    )["requirements"]
    selected = Selection(host=host.offer_id, os=os.offer_id)
    bundle = validate_configuration(req, selected, {host.offer_id: host, os.offer_id: os}, {})
    assert bundle["status"] == "verified", bundle["checks"]
    assert bundle["pricing"]["known_totals"] == {"RUB": "515000"}
    renamed = replace(host, title=host.title.replace("R1G3D32", "R1G3D32R"))
    unsupported = validate_configuration(req, selected, {host.offer_id: renamed, os.offer_id: os}, {})
    assert next(c for c in unsupported["checks"] if c["code"] == "os_platform")["status"] == "unknown"
    different_sku = replace(os, vendor_code="REDOS-SRV-STD-UP1-1YE-0126")
    unknown_release = validate_configuration(req, selected, {host.offer_id: host, os.offer_id: different_sku}, {})
    assert next(c for c in unknown_release["checks"] if c["code"] == "os_release")["status"] == "unknown"


def test_share_is_versioned_private_and_checks_current_catalog(monkeypatch, rack):
    app = FastAPI()
    app.include_router(configurator.router)
    rows = {rack.offer_id: rack}
    monkeypatch.setattr(configurator, "selected_catalog", lambda request, selection: (rows, {}))
    monkeypatch.setattr(configurator, "_candidate_catalog", lambda request, req, selection: ({}, rows, {}))
    client = TestClient(app, base_url="https://testserver")
    response = client.post("/api/configurator/share", json={
        "requirements": {"host_ref": "CONFIDENTIAL-488000", "os_family": "none"},
        "selection": {"host": rack.offer_id},
    })
    assert response.status_code == 200
    token = response.json()["token"]
    assert response.json()["path"] == f"/configure#share={token}"
    version, encoded = token.split(".")
    assert version == "v1"
    raw = base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4))
    assert b"CONFIDENTIAL" not in raw and b"host_ref" not in raw
    assert b"price" not in raw and b"title" not in raw
    assert json.loads(raw)["selection"] == {"host": rack.offer_id}
    rows[rack.offer_id] = replace(rack, price=Decimal("310000"))
    refreshed = client.post("/api/configurator/resolve", json={"token": token}).json()["variant"]
    assert refreshed["pricing"]["known_totals"] == {"RUB": "310000"}
    rows[rack.offer_id] = replace(rack, available=False)
    unavailable = client.post("/api/configurator/resolve", json={"token": token}).json()["variant"]
    assert unavailable["status"] == "unknown" and unavailable["quote"] is None
    assert unavailable["pricing"]["known_totals"] == {}
    assert client.post("/api/configurator/resolve", json={"token": token.replace("v1.", "v2.")}).status_code == 400
    rows.clear()
    reopened = client.post("/api/configurator/resolve", json={"token": token}).json()
    assert reopened["variant"]["status"] == "unknown"
    assert reopened["variant"]["quote"] is None
    assert client.get("/configure").headers["referrer-policy"] == "no-referrer"
