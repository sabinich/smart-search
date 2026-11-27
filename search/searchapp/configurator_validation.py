"""Check an exact saved or edited configuration against current SKU evidence."""

import math
import re
from collections import defaultdict
from decimal import Decimal
from operator import eq, ge, gt, le, lt

from .configurator_catalog import (
    Fact, documented_host_os, host_architectures, host_dimensions, host_reference_matches,
    installed_sockets, software_architectures,
)
from .configurator_requirements import EDITION_NAMES, OS_NAMES
from .normalize import text_key


QUOTE_URL = "https://store.softline.ru/b2b/"
MICROSOFT_LICENSE = "https://www.microsoft.com/licensing/guidance/Windows-Server-2025"
RED_OS_LICENSE = "https://redos.red-soft.ru/product/red-os/"
STATUS_RANK = {"verified": 0, "unknown": 1, "conflict": 2}
SLOT_LABELS = {
    "host": "Сервер", "os": "Операционная система", "backup": "Резервное копирование",
    "access": "Лицензия доступа", "support": "Техническая поддержка",
}
FORMS = {"rack": "стоечный", "tower": "башенный", "blade": "блейд"}
COMPARISONS = {"min": (ge, "не менее"), "max": (le, "не более"), "exact": (eq, "ровно"),
               "gt": (gt, "более"), "lt": (lt, "менее")}


class Checks(list):
    def add(self, code, status, message, *facts, offer=None):
        self.append({"code": code, "status": status, "message": message,
                     "offer_id": offer.offer_id if offer else None, "evidence": [f.public() for f in facts if f]})

    def dimension(self, code, label, request, fact, offer, *, unit="", names=None):
        display = (lambda value: names[value]) if names else (lambda value: f"{value:g}{unit}" if isinstance(value, (int, float)) else value)
        if hasattr(request, "operator"):
            compare, operator = COMPARISONS[request.operator]
            value = request.gb
            target = f"{operator} {display(value)}"
        else:
            compare, value, target = eq, request, display(request)
        if not fact:
            self.add(code, "unknown", f"{label} · нужно подтвердить {target}.", offer=offer)
        else:
            status = "verified" if compare(fact.value, value) else "conflict"
            self.add(code, status, f"{label} · требуется {target}, в комплектации {display(fact.value)}.", fact,
                     offer=offer)


def _check_host(req, host, checks):
    if req.host_ref and host and not host_reference_matches((host,), req.host_ref):
        checks.add("host_reference", "conflict", "Выбранный сервер отличается от закреплённого артикула.", offer=host)
    dims = host_dimensions(host) if host else {}
    known_config = req.host_mode == "new" or req.existing_as_catalogued
    arch = host_architectures(host) if host and known_config else {}
    if host and req.host_mode == "existing" and not known_config:
        checks.add("existing_configuration", "unknown", "Сверьте установленную комплектацию вашего сервера с карточкой.",
                   offer=host)
    if req.host_form:
        checks.dimension("host_form", "Форм-фактор", req.host_form, dims.get("form"), host, names=FORMS)
    if req.rack_units:
        checks.dimension("rack_units", "Высота", req.rack_units, dims.get("rack_units"), host, unit="U")
    if req.architecture:
        checks.dimension("architecture", "Архитектура сервера", req.architecture, next(iter(arch.values()), None), host)
    if req.ram:
        checks.dimension("ram", "Установленная ОЗУ", req.ram, dims.get("ram") if known_config else None, host, unit=" ГБ")
    if req.storage:
        label = {"any": "Номинальный объём дисков", "ssd": "Объём установленных SSD", "hdd": "Объём установленных HDD",
                 "usable": "Полезный объём хранилища"}[req.storage_kind]
        fact = dims.get(f"storage_{req.storage_kind}") if known_config else None
        checks.dimension("storage", label, req.storage, fact, host, unit=" ГБ")
    return arch


def _os_checks(req, host, os, arch, edges, checks):
    if req.os_family == "none":
        if os:
            checks.add("os_identity", "conflict", "В требованиях указано «без покупки ОС».", offer=os)
        return
    if req.os_family == "unspecified" and not os:
        checks.add("os_intent", "unknown", "Укажите, нужна ли ОС и какой выпуск требуется.")
        return
    if req.os_family == "other":
        checks.add("os_intent", "unknown", "Для этой ОС потребуется ручной подбор выпуска и лицензии.")
        return
    family, release, edition = os.os if os else (None, None, None)
    title_fact = Fact(os.title, "Название SKU", os.title, os.link) if os else None
    if os and req.os_family not in ("unspecified", family):
        checks.add("os_identity", "conflict", f"Требуется {OS_NAMES[req.os_family]}.", title_fact, offer=os)
        return
    family = family or req.os_family
    if os and req.os_release:
        release_fact = os.documented_release
        if release and (not release_fact or release_fact.value != release):
            release_fact = Fact(release, "Название SKU", os.title, os.link)
        checks.dimension("os_release", "Выпуск ОС", req.os_release, release_fact, os)
    if os and req.os_edition:
        checks.dimension("os_edition", "Редакция ОС", req.os_edition,
                         Fact(edition, "Название SKU", os.title, os.link) if edition else None, os, names=EDITION_NAMES)
    release = release or req.os_release

    if os:
        software_arch = software_architectures(os)
        host_arch = next(iter(arch), None)
        requested = host_arch or req.architecture
        if requested and software_arch:
            status = "verified" if requested in software_arch and host_arch else (
                "unknown" if requested in software_arch else "conflict")
            checks.add("os_architecture", status,
                       f"Архитектура ОС · проверка для {requested}.", arch.get(requested),
                       *software_arch.values(), offer=os)
        else:
            checks.add("os_architecture", "unknown", "Подтвердите архитектуру сервера и выпуска ОС.",
                       *arch.values(), *software_arch.values(), offer=os)

    proof = None
    if host and family and release and (req.host_mode == "new" or req.existing_as_catalogued):
        proof = edges.get((host.offer_id, os.offer_id)) if os else None
        proof = proof or documented_host_os(host, family, release)
    if proof:
        checks.add("os_platform", "verified", f"Есть подтверждение для модели сервера и {OS_NAMES[family]} {release}.",
                   proof, offer=host)
    else:
        checks.add("os_platform", "unknown", "Нужна матрица поддержки этой модели сервера и выпуска ОС.",
                   offer=host)


def _organization(req, offer, checks):
    labels = {"commercial": "коммерческая", "government": "государственная", "education": "образовательная"}
    known = {label: f for f in offer.facts("Тип организации") for label in labels.values() if text_key(f.shown) == label}
    if not known:
        return True
    if req.organization is None:
        checks.add("organization", "unknown", "Уточните тип организации для выбранной лицензии.",
                   *known.values(), offer=offer)
        return False
    requested = labels[req.organization]
    if requested not in known:
        checks.add("organization", "conflict", f"Лицензия для указанного типа организации ({requested}) не заявлена.",
                   *known.values(), offer=offer)
        return False
    checks.add("organization", "verified", "Тип организации указан в условиях лицензии.", known[requested], offer=offer)
    return True


def _windows_plan(req, host, checks):
    if req.os_release != "2025" or req.os_edition not in ("standard", "datacenter"):
        return None
    if req.windows_basis != "physical":
        checks.add("windows_core_plan", "unknown", "Для расчёта укажите лицензирование по физическим ядрам. Схема по ВМ требует сверки.")
        return None
    sockets = installed_sockets(host) if host and (req.host_mode == "new" or req.existing_as_catalogued) else None
    if sockets and req.cpu_sockets and sockets.value != req.cpu_sockets:
        checks.add("windows_core_plan", "conflict", "В расчёте и карточке указано разное число установленных CPU.",
                   sockets, offer=host)
        return None
    cpu_count = req.cpu_sockets or (sockets.value if sockets else None)
    vms = req.windows_vms
    needs_vm_usage = req.os_edition == "standard" and (vms is None or (vms > 0 and not req.windows_host_role))
    if not cpu_count or not req.cores_per_cpu or needs_vm_usage:
        checks.add("windows_core_plan", "unknown", "Укажите физические ядра на CPU и сценарий использования Windows Server.")
        return None
    base_cores = max(16, cpu_count * max(8, req.cores_per_cpu))
    stacks = 1
    if req.os_edition == "standard" and vms:
        ose_count = vms + (req.windows_host_role == "workload")
        stacks = math.ceil(ose_count / 2)
    cores = base_cores * stacks
    proof = Fact(cores, "Правила Microsoft", f"{base_cores} ядер × {stacks}", MICROSOFT_LICENSE, "manufacturer")
    checks.add("windows_core_plan", "verified", f"По указанным параметрам требуется {cores} лицензируемых ядер.", proof)
    return cores


_CORE_PACK = re.compile(
    r"(?<![\d.,-])(?P<size>2|16)\s*[- ]?\s*(?:cores?|ядер)\s+(?:pack(?:age)?|пакет)\b"
    r"|\b(?:pack(?:age)?|пакет)\s+(?:of\s+|на\s+)?(?P<prefix_size>2|16)\s+(?:cores?|ядер)\b",
    re.I,
)
_CAL_PACK = re.compile(r"(?<![\d.,-])(?P<size>[1-9][0-9]?)\s*[- ]?\s*(?P<kind>users?|devices?)(?!\w)", re.I)
_NEW_LICENSE = {"полная версия", "подписка", "подписка csp", "full", "subscription"}


def _os_quantity(req, os, checks, plan):
    if not os:
        return None
    if text_key(os.license_type or "") not in _NEW_LICENSE:
        checks.add("os_license", "unknown", "Уточните право первичной установки для выбранного артикула.", offer=os)
        return None
    if not _organization(req, os, checks):
        return None
    family, release, edition = os.os
    if family == "windows_server" and plan and (release, edition) == (req.os_release, req.os_edition):
        packs = {int(m["size"] or m["prefix_size"]) for m in _CORE_PACK.finditer(os.title)}
        if len(packs) == 1:
            pack = next(iter(packs))
            quantity = math.ceil(plan / pack)
            checks.add("os_license", "verified", f"{quantity} × {pack} ядер покрывает расчёт по количеству.",
                       Fact(pack, "Название SKU", os.title, os.link), offer=os)
            return quantity
    if family == "red_os" and req.installations:
        checks.add("os_license", "verified", f"Требуется {req.installations} лицензий по числу инсталляций.",
                   Fact(req.installations, "Правила РЕД СОФТ", "Одна лицензия на инсталляцию",
                        RED_OS_LICENSE, "manufacturer"), offer=os)
        return req.installations
    checks.add("os_license", "unknown", "Сверьте единицу лицензирования, покрытие и количество по этому артикулу.", offer=os)
    return None


def _access_quantity(req, access, checks):
    if req.os_family != "windows_server":
        if req.access_count or req.rds or access:
            checks.add("access_terms", "unknown", "Уточните правила доступа и тип лицензии для этой ОС.", offer=access)
        return None
    if req.access_count or req.rds or access:
        proof = Fact(req.access_count or 0, "Правила Microsoft", "User CAL / Device CAL и отдельная RDS CAL",
                     MICROSOFT_LICENSE, "manufacturer") if req.os_release == "2025" else None
        if req.rds is True:
            checks.add("rds_license", "unknown", "Для RDS отдельно подберите RDS CAL в дополнение к базовым CAL.",
                       proof, offer=access)
        elif req.rds is None:
            checks.add("rds_license", "unknown", "Уточните, нужен ли удалённый рабочий стол (RDS).", proof)
        if not access or not req.access_type or not req.access_count or not req.os_release:
            checks.add("access_terms", "unknown", "Уточните выпуск, тип и число CAL. Нужен отдельный артикул базовой CAL.",
                       proof, offer=access)
            return None
        packs = {(m["kind"].lower().rstrip("s"), int(m["size"])) for m in _CAL_PACK.finditer(access.title)}
        if re.search(r"\brds\b|remote desktop|терминальн", access.title, re.I):
            checks.add("access_terms", "conflict", "RDS CAL не покрывает базовый доступ Windows Server.", offer=access)
            return None
        if access.os[1] and access.os[1] != req.os_release:
            checks.add("access_terms", "conflict", "Выпуск CAL отличается от запрошенного выпуска ОС.", offer=access)
            return None
        if len(packs) == 1 and access.os[1] == req.os_release:
            kind, pack = next(iter(packs))
            if kind != req.access_type:
                checks.add("access_terms", "conflict", "Тип CAL отличается от выбранного типа доступа.", offer=access)
                return None
            if text_key(access.license_type or "") in _NEW_LICENSE and _organization(req, access, checks):
                quantity = math.ceil(req.access_count / pack)
                checks.add("access_terms", "verified", f"{quantity} × {pack} базовых CAL покрывает указанный доступ.",
                           Fact(pack, "Название SKU", access.title, access.link), offer=access)
                return quantity
        checks.add("access_terms", "unknown", "Сверьте тип, выпуск, условия и размер пакета CAL.", offer=access)
    elif req.os_release:
        checks.add("access_terms", "unknown", "Уточните пользователей или устройства, которым нужен доступ к Windows Server.")
    return None


def _addon_checks(req, os, backup, support, edges, checks):
    for slot, requested, addon in (("backup", req.backup or req.backup_gb, backup),
                                   ("support", req.support, support)):
        if not requested and not addon:
            continue
        proof = edges.get((os.offer_id, addon.offer_id)) if os and addon else None
        if proof:
            checks.add(f"{slot}_platform", "verified", "Есть проверенная связь для выбранных артикулов.",
                       proof, offer=addon)
        else:
            checks.add(f"{slot}_platform", "unknown", "Подтвердите применимость к выбранной версии и типу поставки.",
                       offer=addon)
        if slot == "backup":
            volume = f"Объём исходных данных {req.backup_gb:g} ГБ. " if req.backup_gb else "Уточните объём исходных данных. "
            checks.add("backup_scope", "unknown", volume + "Сверьте окно, хранение, восстановление и единицы лицензирования.",
                       offer=addon)
        else:
            checks.add("support_terms", "unknown", "Сверьте покрываемые артикулы, срок и уровень поддержки.", offer=addon)


def _pricing(lines):
    totals = defaultdict(Decimal)
    pending = []
    for line in lines:
        if line["existing"]:
            continue
        offer = line["offer"]
        if offer["available"] and offer["price"] is not None and line["quantity"] is not None:
            totals[offer["currency"]] += Decimal(offer["price"]) * line["quantity"]
        else:
            pending.append(line["slot"])
    return {"known_totals": {key: str(totals[key]) for key in sorted(totals)}, "pending": pending}


def validate_configuration(req, selection, offers, edges):
    checks = Checks()
    lines = []
    resolved = {}
    requested = {
        "host": True, "os": req.os_family not in ("none", "unspecified", "other"),
        "backup": req.backup or req.backup_gb, "support": req.support, "access": req.access_count or req.rds,
    }
    for slot, identifier in selection:
        offer = offers.get(identifier)
        if not identifier and not requested[slot]:
            continue
        if offer is None:
            message = "Артикул отсутствует в текущем каталоге." if identifier else "Позиция ещё не подобрана."
            if slot == "host" and req.host_ref and not identifier:
                message = "Закреплённый артикул не найден или совпадает с несколькими позициями."
            checks.add(f"{slot}_sku", "unknown", f"{SLOT_LABELS[slot]} · {message}")
            continue
        if offer.role != slot:
            checks.add(f"{slot}_sku", "conflict", f"{SLOT_LABELS[slot]} · артикул другого типа.", offer=offer)
            continue
        resolved[slot] = offer
        existing = slot == "host" and req.host_mode == "existing"
        if not offer.available and not existing:
            checks.add(f"{slot}_sku", "unknown", f"{SLOT_LABELS[slot]} · недоступно по данным снимка.", offer=offer)
        else:
            checks.add(f"{slot}_sku", "verified", f"{SLOT_LABELS[slot]} · артикул найден в каталоге.", offer=offer)
        lines.append({"slot": slot, "offer": offer.public(), "quantity": None, "existing": existing})

    host, os, backup, access, support = (resolved.get(slot) for slot in SLOT_LABELS)
    arch = _check_host(req, host, checks)
    _os_checks(req, host, os, arch, edges, checks)
    cores = _windows_plan(req, host, checks) if req.os_family == "windows_server" else None
    os_quantity = _os_quantity(req, os, checks, cores)
    access_quantity = _access_quantity(req, access, checks)
    _addon_checks(req, os, backup, support, edges, checks)
    if req.review_required:
        checks.add("review", "unknown", "В ТЗ остались условия для ручной сверки.")
    for line in lines:
        line["quantity"] = {"host": 1, "os": os_quantity, "access": access_quantity}.get(line["slot"])

    status = max((check["status"] for check in checks), default="unknown", key=STATUS_RANK.get)
    purchasing = [line for line in lines if not line["existing"]]
    quote = None
    if status != "conflict" and purchasing and all(line["offer"]["available"] for line in purchasing):
        if all(slot in resolved for slot, identifier in selection if identifier):
            quote = {"url": QUOTE_URL, "mode": "draft" if status == "unknown" else "checked"}
    pricing = _pricing(lines)
    return {
        "status": status, "selection": selection.model_dump(exclude_none=True),
        "checks": checks, "lines": lines, "pricing": pricing, "quote": quote,
    }


def variant_rank(variant):
    checks = variant["checks"]
    totals = variant["pricing"]["known_totals"]
    return (STATUS_RANK[variant["status"]],
            sum(c["status"] == "conflict" for c in checks),
            sum(c["status"] == "unknown" for c in checks),
            len(variant["pricing"]["pending"]), Decimal(totals.get("RUB", "Infinity")),
            tuple(variant["selection"].values()))
