"""Exact catalog SKUs for a Windows workstation with vendor platform evidence."""

import re

from .feed import safe_url
from .normalize import sku_key, text_key
from .offers import OFFER_COLUMNS, public_offer


_WINDOWS = "FQC-10572"
_OFFICE = "EP2-06605"
_SECURITY = "KL4141RCEFS"
_ASUS = "90NX0801-M00EU0"
_SKUS = (_WINDOWS, _OFFICE, _SECURITY, _ASUS)
_PROFILES = {
    _WINDOWS: ("286676", "Microsoft", r"\bwindows 11 pro\b", {"esd"},
               "https://learn.microsoft.com/en-us/windows/whats-new/windows-11-requirements"),
    _OFFICE: ("391338", "Microsoft", r"\boffice для дома и бизнеса 2024\b", {"full"},
              "https://support.microsoft.com/en-us/office/system-requirements/office-suites-for-individuals-and-families"),
    _SECURITY: ("3761", "Лаборатория Касперского", r"^kaspersky small office security\b", {"полная версия"},
                "https://www.kaspersky.com/small-business-security/small-office-security"),
    _ASUS: (None, "ASUS", r"^ноутбук asus expertbook b1 b1503cva\b", {None},
            "https://www.asus.com/laptops/for-work/expertbook/asus-expertbook-b1-b1503/techspec/"),
}
_WINDOWS_CONTEXT = re.compile(r"\b(?:windows|виндовс|виндоус|винда)\s+11\b")
_OTHER_OS = re.compile(r"\b(?:linux|линукс|astra|астра|red os|ред ос|ubuntu|mac(?:os| os|book)?|os x|мак|windows 10)\b")
_NO_WINDOWS = re.compile(r"\b(?:без|не|кроме|исключая|without|except)\s+(?:ос\s+)?(?:windows|виндовс|винды)\b")
_OFFICE_REASON = "Office Home & Business 2024 поддерживает Windows 11. Эта лицензия рассчитана на 1 ПК."
_SECURITY_REASON = "Kaspersky Small Office Security поддерживает Windows 11. Эта лицензия рассчитана на 5 устройств."
_PC_REASON = "У этого ExpertBook в каталоге указано «Без ОС». ASUS включает Windows 11 Pro в спецификацию модели."
_OS_REASON = "ASUS подтверждает поддержку Windows 11 Pro для этой модели ExpertBook."
_TYPE = {_WINDOWS: "os", _OFFICE: "office", _SECURITY: "security", _ASUS: "computer"}


def _matches(row, code):
    family, vendor, pattern, licenses, _ = _PROFILES[code]
    actual_vendor = text_key(row["vendor"]).strip("«» \"")
    if code == _SECURITY:
        vendors = {"лаборатория касперского", "kaspersky", "kaspersky lab", "касперский"}
    elif code == _WINDOWS or code == _OFFICE:
        vendors = {"microsoft", "microsoft corporation", "программы и лицензии microsoft corporation"}
    else:
        vendors = {text_key(vendor)}
    if (row["family_id"] != family or actual_vendor not in vendors or row["license_type"] not in licenses
            or not re.search(pattern, text_key(row["title"])) or row["kind"] != ("hardware" if code == _ASUS else "software")):
        return False
    platform = text_key(row.get("platform"))
    if _OTHER_OS.search(platform) and not re.search(r"\bwindows(?: 11|(?=$|\|))\b", platform):
        return False
    return code != _ASUS or row["factory_os"] == ["Без ОС"]


def workplace_addons(conn, primary, query):
    """Keep OS support distinct from presumptions about a customer's environment."""
    profile_query = text_key(query)
    if _NO_WINDOWS.search(profile_query) or _OTHER_OS.search(profile_query):
        return []
    selected = {offer_id: offer for offer in primary if (offer_id := offer.get("offer_id"))}
    if not any(offer.get("family_id") in {"286676", "391338", "3761"}
               or (offer.get("category") == "Ноутбуки" and text_key(offer.get("vendor")) == "asus")
               for offer in selected.values()):
        return []
    rows = conn.execute(f"""
        SELECT {OFFER_COLUMNS},o.vendor_code,o.attributes->'Операционная система' AS factory_os
        FROM catalog_offers o JOIN catalog_categories c USING (category_id)
        WHERE o.available AND o.price > 0 AND o.vendor_code_norm = ANY(%(codes)s)
              AND (o.offer_id = ANY(%(selected)s) OR o.doc_key <> ALL(%(occupied)s))
        ORDER BY (o.offer_id = ANY(%(selected)s)) DESC,o.price,o.offer_id
    """, {"codes": [sku_key(code) for code in _SKUS], "selected": list(selected),
          "occupied": [offer["doc_key"] for offer in selected.values() if offer.get("doc_key")]}).fetchall()
    by_code = {}
    anchors = {}
    for row in rows:
        code = row["vendor_code"].upper()
        if code not in _PROFILES or not _matches(row, code):
            continue
        if row["offer_id"] in selected:
            anchors[row["offer_id"]] = code
        elif safe_url(row["url"]):
            by_code.setdefault(code, row)
    links = {
        _WINDOWS: ((_ASUS, _PC_REASON), (_OFFICE, _OFFICE_REASON), (_SECURITY, _SECURITY_REASON)),
        _ASUS: ((_WINDOWS, _OS_REASON), (_OFFICE, _OFFICE_REASON), (_SECURITY, _SECURITY_REASON)),
        _OFFICE: ((_SECURITY, _SECURITY_REASON),),
        _SECURITY: ((_OFFICE, _OFFICE_REASON),),
    }
    result, seen = [], set()
    for oid in selected:
        source = anchors.get(oid)
        if not source:
            continue
        for code, reason in links[source]:
            if code in seen or not (target := by_code.get(code)):
                continue
            seen.add(code)
            evidence = _PROFILES[_ASUS if code == _WINDOWS else code][-1]
            if source in {_OFFICE, _SECURITY}:
                reason = "Для рабочего места на Windows 11. " + reason
            result.append({
                **public_offer({k: v for k, v in target.items() if k not in {"vendor_code", "factory_os"}}),
                "relation": "complements", "recommendation_purpose": _TYPE[code],
                "source_offer_id": oid, "source_doc_key": selected[oid]["doc_key"], "reason": reason,
                "evidence_kind": "catalog_and_vendor_platform", "evidence_url": evidence, "source_url": evidence,
                "evidence_detail": {"rule": "workplace_platform", "platform": "Windows 11",
                                    "source_sku": source, "target_sku": code},
            })
    return result


_RED_MATRIX = "https://redos.red-soft.ru/compatible/?PAGEN_1=34&PAGEN_2=19"
_REDOS = re.compile(r"^(?:ред софт\s+)?(?:лицензия на\s+)?(?:операционная система\s+)?"
                    r"ред ос[ .,]*(?:(?:версии|версия)[ :]+)?8(?:[.]\d+)?(?!\w|[.]\d)")
_RED_UNSUITABLE = re.compile(r"\b(?:сервер\w*|техподдерж\w*|обновлен\w*|образован\w*|учебн\w*)\b")
_RED_EXCLUDE = re.compile(r"\b(?:без|не|кроме)\s+(?:ред ос|redos|linux|линукс)\b")
_GRAVITON_CODE = "149700"


def _red_license(row):
    title = text_key(row["title"])
    return (row["kind"] == "software" and text_key(row["vendor"]) == "ред софт"
            and row["license_type"] in {"полная версия", "full", "базовая"}
            and _REDOS.search(title)
            and not _RED_UNSUITABLE.search(title)
            and (row.get("platform") or "").casefold() in {"x86-64", "x86_64", "amd64"})


def red_workplace_addons(conn, primary, query):
    scope = text_key(query)
    if _WINDOWS_CONTEXT.search(scope) or _RED_EXCLUDE.search(scope) or re.search(r"\bastra\b|\bастра\b", scope):
        return []
    hardware = any(row.get("category") == "Ноутбуки" and text_key(row.get("vendor")) == "гравитон" for row in primary)
    software = any(row.get("kind") == "software" and text_key(row.get("vendor")) == "ред софт" for row in primary)
    if not (hardware or software):
        return []
    ids = {row["offer_id"]: row["doc_key"] for row in primary}
    rows = conn.execute(f"""
        SELECT {OFFER_COLUMNS}, o.vendor_code_norm AS code, o.attributes->'Операционная система' AS factory_os
        FROM catalog_offers o JOIN catalog_categories c USING (category_id)
        WHERE o.available AND o.price > 0 AND (
            (o.vendor_code_norm = %(graviton)s AND o.kind='hardware' AND lower(o.vendor)='гравитон')
            OR (o.kind='software' AND lower(o.vendor)='ред софт' AND o.vendor_code_norm LIKE 'red%%'
                AND o.title_norm ~ 'ред ос' AND coalesce(o.license_type, '') IN ('полная версия','full','базовая')
                AND (o.offer_id = ANY(%(ids)s) OR %(has_computer)s))
        )
        ORDER BY o.price,o.offer_id
    """, {"graviton": _GRAVITON_CODE, "ids": list(ids), "has_computer": hardware}).fetchall()
    computers = [row for row in rows if row["code"] == _GRAVITON_CODE and row["category"] == "Ноутбуки"
                 and row["factory_os"] == ["Без ОС"] and re.search(r"\bн14и-тп\b", text_key(row["title"]))]
    licenses = [row for row in rows if _red_license(row)]
    for sources, targets, reason in (
        (licenses, computers, "Ноутбук без ОС. В матрице РЕД СОФТ для Гравитон Н14И-ТП указан сертификат РЕД ОС 8 x86-64."),
        (computers, licenses, "РЕД ОС 8 x86-64 сертифицирована для Гравитон Н14И-ТП."),
    ):
        source = next((row for row in sources if row["offer_id"] in ids), None)
        target = next((row for row in targets if row["doc_key"] not in ids.values() and safe_url(row["url"])), None)
        if source and target:
            return [{
                **public_offer({key: value for key, value in target.items() if key not in {"code", "factory_os"}}),
                "relation": "compatible_with", "source_offer_id": source["offer_id"], "source_doc_key": source["doc_key"],
                "reason": reason, "evidence_kind": "catalog_and_vendor_platform",
                "evidence_url": _RED_MATRIX, "source_url": _RED_MATRIX,
                "evidence_detail": {"rule": "workplace_platform", "platform": "РЕД ОС 8 x86-64",
                                    "source_sku": source["code"], "target_sku": target["code"]},
            }]
    return []
