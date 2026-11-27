"""The editable requirements and the deterministic first pass over a pasted brief."""

import re
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StrictBool, StringConstraints

from .normalize import visible_text


Architecture = Literal["x86_64", "arm64", "x86", "elbrus"]
OSFamily = Literal["unspecified", "none", "windows_server", "astra", "alt_server", "red_os", "other"]
Edition = Literal["standard", "datacenter", "essentials", "smolensk", "voronezh", "orel", "certified"]
Sku = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,95}$")]
Release = Annotated[str, StringConstraints(pattern=r"^[0-9]{1,4}(?:\.[0-9]{1,2}){0,2}$")]
HostReference = Annotated[str, StringConstraints(min_length=1, max_length=120, strip_whitespace=True)]
CapacityGB = Annotated[float, Field(strict=True, gt=0, le=100_000_000)]
Sockets = Annotated[int, Field(strict=True, ge=1, le=64)]
Count = Annotated[int, Field(strict=True, ge=1, le=100_000)]


class ConfiguratorInput(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Capacity(ConfiguratorInput):
    gb: CapacityGB
    operator: Literal["min", "max", "exact", "gt", "lt"] = "min"


class Requirements(ConfiguratorInput):
    host_mode: Literal["new", "existing"] = "new"
    host_ref: HostReference | None = None
    existing_as_catalogued: StrictBool = False
    host_form: Literal["rack", "tower", "blade"] | None = None
    rack_units: Annotated[int, Field(strict=True, ge=1, le=48)] | None = None
    architecture: Architecture | None = None
    ram: Capacity | None = None
    storage: Capacity | None = None
    storage_kind: Literal["any", "ssd", "hdd", "usable"] = "any"
    os_family: OSFamily = "unspecified"
    os_release: Release | None = None
    os_edition: Edition | None = None
    installations: Count | None = None
    organization: Literal["commercial", "government", "education"] | None = None
    backup: StrictBool = False
    backup_gb: CapacityGB | None = None
    support: StrictBool = False
    access_type: Literal["user", "device"] | None = None
    access_count: Count | None = None
    rds: StrictBool | None = None
    windows_basis: Literal["physical", "virtual"] | None = None
    cpu_sockets: Sockets | None = None
    cores_per_cpu: Annotated[int, Field(strict=True, ge=1, le=512)] | None = None
    windows_vms: Annotated[int, Field(strict=True, ge=0, le=1000)] | None = None
    windows_host_role: Literal["management", "workload"] | None = None
    review_required: StrictBool = False


class Selection(ConfiguratorInput):
    host: Sku | None = None
    os: Sku | None = None
    backup: Sku | None = None
    access: Sku | None = None
    support: Sku | None = None


OS_NAMES = {
    "windows_server": "Windows Server", "astra": "Astra Linux Special Edition",
    "alt_server": "Альт Сервер", "red_os": "РЕД ОС", "other": "Другая ОС",
}
EDITION_NAMES = {
    "standard": "Standard / Стандартная", "datacenter": "Datacenter", "essentials": "Essentials",
    "smolensk": "Смоленск", "voronezh": "Воронеж", "orel": "Орёл", "certified": "Сертифицированная",
}
OS_PATTERNS = {
    "windows_server": r"(?:microsoft\s+)?windows\s*server",
    "astra": r"(?:astra\s*linux|астра\s*линукс)(?:\s+special\s+edition)?",
    "alt_server": r"(?:альт|alt)[ -]+сервер|alt[ -]+server",
    "red_os": r"ред[ -]+ос|red[ -]*os",
}
_EDITIONS = {
    "standard": r"standard|стандартн\w*", "datacenter": r"data[ -]?center",
    "essentials": r"essentials", "smolensk": r"смоленск", "voronezh": r"воронеж",
    "orel": r"ор[её]л", "certified": r"сертифицированн\w*",
}
_ARCH_PATTERNS = {
    "x86_64": r"[xх]86[-_ ]64|amd64|[xх]64|intel\s*64",
    "arm64": r"aarch64|arm[-_ ]?64|armv8[.-]a",
    "x86": r"[xх]86(?![-_ ]64)|i[3-6]86|ia[- ]32",
    "elbrus": r"e2k|эльбрус",
}
_FORMS = {
    "rack": r"rack(?:[ -]?mount)?|стоечн\w*|(?:в|для)\s+стойк\w*",
    "tower": r"tower|башен\w*",
    "blade": r"blade|блейд",
}
_NEGATIVE = re.compile(r"\b(?:без|кроме|without|no|не)\s+(?:(?:нуж\w*|требу\w*|подход\w*)\s+)?$")
_AFTER_NEGATIVE = re.compile(r"[\s,]+(?:не\s+(?:нуж\w*|требу\w*)|не\s+предлаг\w*)\b")
_CLAUSE = re.compile(r"[\r\n;!?]+|\.(?=\s|$)")
_NUMBER = r"[0-9]{1,9}(?:[.,][0-9]{1,6})?"
_UNIT = r"ги?б(?:айт\w*)?|ти?б(?:айт\w*)?|gib|tib|gb|tb"
_OPERATORS = {
    "не менее": "min", "не меньше": "min", "от": "min", "минимум": "min", "≥": "min", ">=": "min",
    "не более": "max", "не больше": "max", "до": "max", "максимум": "max", "≤": "max", "<=": "max",
    "строго": "exact", "ровно": "exact", "=": "exact", "более": "gt", ">": "gt", "менее": "lt", "<": "lt",
}
_OP = "|".join(map(re.escape, _OPERATORS))
_AMOUNT = rf"(?:(?P<operator>{_OP})\s*)?(?P<number>{_NUMBER})\s*(?P<unit>{_UNIT})"
_STORAGE = {
    "ssd": r"ssd|ссд|твердотельн\w+\s+накопител\w*",
    "hdd": r"hdd|ж[её]стк\w+\s+диск\w*",
    "usable": r"полезн\w+\s+(?:об[ъь][её]м\w*|[её]мкост\w*)(?:\s+хранилищ\w*)?",
    "any": r"накопител\w*|диск\w*|storage|хранилищ\w*",
}
_MEASUREMENTS = {
    "ram": r"ram|озу|оперативн\w+\s+памят\w*",
    **_STORAGE,
    "backup_gb": r"резервн\w+\s+копировани\w*|б[эе]кап\w*|backup",
}
_REST = re.compile(
    r"\b(?:нуж\w*|требу\w*|подб[ео]р\w*|пожалуйста|нам|для|на|нов\w*|готов\w*|име\w*|есть|"
    r"server|сервер\w*|и|с|со|закуп\w*|хотим|один|one|в|обязательно|задача|тз|"
    r"физическ\w*|установлен\w*|архитектур\w*|форм[ -]?фактор\w*)\b",
    re.I,
)


def _words(pattern):
    return re.compile(rf"(?<![\w-])(?:{pattern})(?!\w)", re.I)


def architectures(value):
    return frozenset(key for key, pattern in _ARCH_PATTERNS.items() if _words(pattern).search(value))


def os_identity(value):
    """A literal product identity and release, never a supported-platform inference."""
    for family, pattern in OS_PATTERNS.items():
        match = _words(rf"(?:{pattern})(?:\s+(?P<release>[0-9]{{1,4}}(?:\.[0-9]{{1,2}}){{0,2}})(?![\w.]))?").search(value)
        if match:
            editions = [key for key, pat in _EDITIONS.items() if _words(pat).search(value[match.end():])]
            return family, match["release"], editions[0] if len(editions) == 1 else None
    return None, None, None


def capacity_gb(number, unit):
    unit = unit.casefold()
    factors = {"tb": 1000, "тб": 1000, "tib": 1099.511627776, "тиб": 1099.511627776,
               "gib": 1.073741824, "гиб": 1.073741824}
    factor = factors.get(unit[:3], factors.get(unit[:2], 1))
    return round(float(number.replace(",", ".")) * factor, 6)


def _negative(clause, match):
    return bool(_NEGATIVE.search(clause[:match.start()]) or _AFTER_NEGATIVE.match(clause, match.end()))


def _measurements():
    for key, marker in _MEASUREMENTS.items():
        yield key, _words(rf"(?:{marker})\s*[:=]?\s*{_AMOUNT}")
        yield key, _words(rf"{_AMOUNT}\s+(?:{marker})")


_MEASURES = tuple(_measurements())


def extract_requirements(text):
    """Return suggestions and quotes for review, with meaningful leftover clauses visible."""
    values, evidence, ambiguous = {}, {}, set()
    unresolved = []

    for segment in _CLAUSE.split(text):
        clause = visible_text(segment).strip(" •–—-")
        if not clause:
            continue
        spans = []
        needs_review = False

        def take(key, value, match):
            nonlocal needs_review
            spans.append(match.span())
            if key in ambiguous or (key in values and values[key] != value):
                values.pop(key, None)
                evidence.pop(key, None)
                ambiguous.add(key)
                needs_review = True
            else:
                values[key] = value
                evidence[key] = match[0]

        def found(key, pattern, value):
            nonlocal needs_review
            for match in _words(pattern).finditer(clause):
                if _negative(clause, match):
                    needs_review = True
                else:
                    take(key, value(match) if callable(value) else value, match)

        found("host_mode", r"(?:сервер\w*\s+(?:уже\s+)?есть|(?:уже\s+)?есть\s+сервер\w*|имеющ\w+\s+сервер\w*|сво[йе]\s+сервер\w*|existing\s+server)", "existing")
        found("host_mode", r"(?:новый|купить)\s+(?:сервер|rack[ -]?сервер)|new\s+server", "new")
        found("host_ref", r'(?:артикул|sku|код\s+товара)\s*[:=]?\s*(?P<ref>["«][^"»]{1,118}["»]|[A-Z]{2,10}\s+[0-9]{3,12}|[A-Z0-9][A-Z0-9_./+#:-]{0,95})',
              lambda m: m["ref"].strip('«»"'))
        for form, pattern in _FORMS.items():
            found("host_form", pattern, form)
        found("rack_units", r"(?P<count>[1-9]|[1-3][0-9]|4[0-8])\s*(?:[uу]|юнит\w*)", lambda m: int(m["count"]))
        for architecture, pattern in _ARCH_PATTERNS.items():
            found("architecture", rf"(?:арх(?:итектур\w*)?\.?\s*[:=]?\s*)?(?:{pattern})", architecture)

        for key, pattern in _MEASURES:
            for match in pattern.finditer(clause):
                if _negative(clause, match) or any(a <= match.start() and match.end() <= b for a, b in spans):
                    continue
                gb = capacity_gb(match["number"], match["unit"])
                if not 0 < gb <= 100_000_000:
                    needs_review = True
                    continue
                if key == "backup_gb":
                    take("backup_gb", gb, match)
                    take("backup", True, match)
                else:
                    field = "storage" if key in _STORAGE else key
                    take(field, Capacity(gb=gb, operator=_OPERATORS.get((match["operator"] or "").lower(), "min")), match)
                    if field == "storage":
                        take("storage_kind", key, match)

        found("os_family", r"(?:без\s+(?:ос|операционн\w+\s+систем\w*)|(?:ос|операционн\w+\s+систем\w*)\s+не\s+нуж\w*)", "none")
        for family, pattern in OS_PATTERNS.items():
            for match in _words(rf"(?:{pattern})(?:\s+(?P<release>[0-9]{{1,4}}(?:\.[0-9]{{1,2}}){{0,2}})(?![\w.]))?").finditer(clause):
                if _negative(clause, match):
                    needs_review = True
                    continue
                take("os_family", family, match)
                if match["release"]:
                    take("os_release", match["release"], match)
        if "os_family" in values and values["os_family"] not in ("none", "unspecified"):
            for edition, pattern in _EDITIONS.items():
                found("os_edition", pattern, edition)

        found("backup", r"без\s+(?:резервн\w+\s+копировани\w*|б[эе]кап\w*|backup)", False)
        found("support", r"без\s+(?:техподдержк\w*|техническ\w+\s+поддержк\w*)", False)
        for key, pattern in (("backup", _MEASUREMENTS["backup_gb"]),
                             ("support", r"техподдержк\w*|техническ\w+\s+поддержк\w*")):
            for match in _words(pattern).finditer(clause):
                if not _negative(clause, match) and not any(a <= match.start() and match.end() <= b for a, b in spans):
                    take(key, True, match)

        for key, pattern in (("user", r"пользовател\w*|сотрудник\w*|users?"),
                             ("device", r"устройств\w*|devices?")):
            for match in _words(rf"(?:на\s+|для\s+)?(?P<count>[1-9][0-9]{{0,4}})\s+(?:{pattern})(?:\s+cal)?").finditer(clause):
                if not _negative(clause, match):
                    take("access_type", key, match)
                    take("access_count", int(match["count"]), match)
        found("rds", r"без\s+(?:rds(?:\s+cal)?|терминальн\w+\s+доступ\w*)", False)
        for match in _words(r"rds(?:\s+cal)?|терминальн\w+\s+доступ\w*").finditer(clause):
            if not _negative(clause, match):
                take("rds", True, match)
        found("windows_basis", r"по\s+физическ\w+\s+ядр\w*|physical\s+cores?", "physical")
        found("windows_basis", r"лицензи\w+\s+по\s+(?:вм|виртуальн\w+\s+машин\w*)|per\s+vm", "virtual")
        found("cpu_sockets", r"(?P<count>[1-9]|[1-5][0-9]|6[0-4])\s+(?:cpu|процессор\w*|сокет\w*)", lambda m: int(m["count"]))
        found("cores_per_cpu", r"(?:по|по\s+каждому\s+cpu:)\s+(?P<count>[1-9][0-9]{0,2})\s+(?:физическ\w+\s+)?(?:яд[её]?р\w*|cores?)",
              lambda m: int(m["count"]) if int(m["count"]) <= 512 else None)
        found("windows_vms", r"(?P<count>[0-9]{1,3})\s+(?:windows[- ]?)?(?:вм|vm|виртуальн\w+\s+машин\w*)",
              lambda m: int(m["count"]))
        found("windows_host_role", r"(?:хост|host)\s+только\s+(?:управляет|для\s+управления)\s+(?:вм|vm)", "management")
        found("windows_host_role", r"(?:хост|host)\s+(?:выполняет|запускает)\s+нагрузк\w*", "workload")
        found("installations", r"(?P<count>[1-9][0-9]{0,4})\s+(?:инсталляц\w*|установ[ко]\w*|installations?)",
              lambda m: int(m["count"]))
        for key, pattern in (("commercial", r"коммерческ\w+"), ("government", r"государственн\w+"),
                             ("education", r"образовательн\w+")):
            found("organization", rf"(?:{pattern})\s+(?:организаци\w+|компани\w+|учреждени\w+)", key)

        remainder = list(clause)
        for left, right in spans:
            remainder[left:right] = " " * (right - left)
        if needs_review or re.search(r"\w", _REST.sub("", "".join(remainder))):
            unresolved.append(clause[:240])

    if values.get("os_family") in (None, "none") or "os_family" in ambiguous:
        for field in ("os_release", "os_edition"):
            values.pop(field, None)
            evidence.pop(field, None)
    if "storage" in ambiguous or "storage_kind" in ambiguous:
        for field in ("storage", "storage_kind"):
            values.pop(field, None)
            evidence.pop(field, None)
    if values.get("os_family") != "windows_server":
        for field in ("access_count", "rds", "windows_basis", "cpu_sockets", "cores_per_cpu", "windows_vms"):
            if field in evidence:
                unresolved.append(evidence[field])
    values["review_required"] = bool(unresolved or ambiguous)
    return {"requirements": Requirements(**values), "evidence": evidence, "unresolved": unresolved[:16]}
