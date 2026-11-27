"""Match notebook workloads and verify their memory requirements against one offer."""

from dataclasses import dataclass
from decimal import Decimal
import re

from .hardware_specs import parse_requested_specs
from .normalize import text_key
from .offers import ELIGIBLE, OFFER_COLUMNS, list_values
from .property_graph_units import measurement


_NOTEBOOK = re.compile(r"\b(?:ноутбук\w*|ноут(?:а|ы)?|лэптоп\w*|laptop)\b")
_PREFIX = re.compile(r"(?:нуж\w*|покаж\w*|подб\w*|ищ\w*|хочу|какой|посовет\w*|купить|мне|нам|заказать)")
_LINK = re.compile(r"\b(?:для|под|в|с)\b")
_HEAVY = re.compile(r"\b(?:4[kк]|uhd|тяжел\w* сцен\w*|сложн\w* модел\w*|сложн\w* сцен\w*|больш\w* проект\w*)\b")
_GPU_RENDER = re.compile(r"\b(?:cycles|(?:gpu|гпу)[ -]?рендер\w*|рендер\w* на видеокарт\w*)\b")
_GLUE = re.compile(r"\b(?:для|под|в|с|со|на|и|работ\w*|подойдет|нуж\w*|буд\w*|собират\w*|создава\w*|материал\w*|монтаж\w*|уточнение покупателя|hd|full hd)\b")
_INTEGRATED_BASE = re.compile(
    r"(?:amd )?radeon (?:680m|780m|880m|890m)|intel (?:iris xe graphics|arc graphics 1[34]0t)"
)
_RTX = re.compile(r"\b(?:rtx)\s+(?:[2-5]\d{3}|[2-6]000)\b")


@dataclass(frozen=True)
class Workload:
    label: str
    mentions: re.Pattern
    vram: int
    source_url: str
    basic_graphics: bool = False
    program: re.Pattern | None = None
    requires_windows: bool = False
    demanding_vram: int | None = None
    demanding_terms: re.Pattern | None = None

    def is_demanding(self, text):
        return bool(_HEAVY.search(text) or (self.demanding_terms and self.demanding_terms.search(text)))


_CAD_PROGRAM = re.compile(r"\b(?:auto[ -]?cad|автокад[аеу]?)\b")
_CAD_DEMANDING = re.compile(
    r"\b(?:(?:3[дd]|трехмерн\w+)\s*[- ]?\s*модел\w*|облак\w+\s+точек)\b"
)
_PHOTO_PROGRAM = re.compile(r"\b(?:adobe\s+photoshop|photoshop|фотошоп[аеу]?)\b")


_PROFILES = (
    Workload(
        "3D-моделирование",
        re.compile(
            r"\b(?:blender|blendеr|блендер[аеу]?|cycles|"
            r"(?:3[дd]|трехмерн\w+)\s*[- ]?\s*(?:моделир\w*|график\w*)|трехмерк\w*|рендер\w*)\b"
        ),
        8,
        "https://www.blender.org/download/requirements/",
        basic_graphics=True,
        program=re.compile(r"\b(?:blender|blendеr|блендер[аеу]?|cycles)\b"),
    ),
    Workload(
        "Видеомонтаж",
        re.compile(
            r"\b(?:adobe premiere(?: pro)?|premiere(?: pro)?|премьер(?:[ -]про)?|"
            r"видеомонтаж\w*|монтаж\w* видео)\b"
        ),
        8,
        "https://helpx.adobe.com/premiere/desktop/get-started/technical-requirements/adobe-premiere-pro-technical-requirements.html",
        program=re.compile(r"\b(?:premiere|премьер)(?:[ -](?:pro|про))?\b"),
    ),
    Workload(
        "Revit",
        re.compile(r"\b(?:revit|ревит[аеу]?)\b"),
        4,
        "https://www.autodesk.com/support/technical/article/caas/sfdcarticles/sfdcarticles/System-requirements-for-Revit-2026-products.html",
        requires_windows=True,
        program=re.compile(r"\b(?:revit|ревит[аеу]?)\b"),
    ),
    Workload(
        "AutoCAD",
        _CAD_PROGRAM,
        8,
        "https://www.autodesk.com/support/technical/article/caas/sfdcarticles/sfdcarticles/System-requirements-for-AutoCAD-2026-including-Specialized-Toolsets.html",
        program=_CAD_PROGRAM,
        requires_windows=True,
        demanding_vram=12,
        demanding_terms=_CAD_DEMANDING,
    ),
    Workload(
        "Photoshop",
        _PHOTO_PROGRAM,
        2,
        "https://helpx.adobe.com/photoshop/desktop/get-started/technical-requirements-installation/adobe-photoshop-on-desktop-technical-requirements.html",
        program=_PHOTO_PROGRAM,
        requires_windows=True,
        demanding_vram=4,
    ),
)


def workload_constraints(query):
    """Keep workload tiers across a rewrite, even when parsing the full query failed."""
    text = text_key(query)
    profiles = tuple(p.label for p in _PROFILES if p.mentions.search(text))
    if not profiles:
        return ()
    return profiles, any(profile.is_demanding(text) for profile in _PROFILES if profile.label in profiles), bool(_GPU_RENDER.search(text))


def _value(row, field):
    values = row["attributes"].get(field) or []
    return values[0] if len(values) == 1 else ""


def _memory(row, field):
    value = _value(row, field)
    observed = measurement(text_key(value))
    units = (row["attribute_units"] or {}).get(field) or []
    if not observed and len(units) == 1 and (row["raw_attributes"] or {}).get(field) == [value]:
        observed = measurement(text_key(f"{value} {units[0]}"))
    if observed and observed[0] == "storage":
        return observed[1] / 1000
    return Decimal(0)


@dataclass(frozen=True)
class NotebookWorkload:
    profile: Workload
    demanding: bool
    gpu_render: bool
    rendering: bool
    remainder: str

    @classmethod
    def match(cls, query, *, scoped=False):
        text = text_key(query)
        subject = _NOTEBOOK.search(text)
        if subject:
            before = text[: subject.start()]
            purpose = text[subject.end() :]
            if any(not _PREFIX.fullmatch(word) for word in re.findall(r"[\w-]+", before)):
                leading_goal = re.fullmatch(
                    r"((?:для|под)\s+.+?)\s+(?:подберите|нужен|ищу|хочу|посоветуйте)\s*", before
                )
                if not leading_goal:
                    return None
                purpose = leading_goal[1] + " " + purpose
        elif scoped:
            purpose = text
        else:
            return None
        link = _LINK.search(purpose)
        if not link or re.search(r"\b(?:не|без)\s*$", purpose[: link.start()]):
            return None
        goal = purpose[link.end() :]
        explicit = [profile for profile in _PROFILES if profile.program and profile.program.search(goal)]
        profiles = explicit or [profile for profile in _PROFILES if profile.mentions.search(goal)]
        if len(profiles) != 1:
            return None
        profile = profiles[0]
        gpu_render = profile is _PROFILES[0] and bool(_GPU_RENDER.search(goal))
        rendering = gpu_render or bool(re.search(r"\bрендер\w*\b", goal))
        purpose = re.sub(r"\bрендер\w*\b", " ", _GPU_RENDER.sub(" ", purpose))
        remainder = profile.mentions.sub(" ", _HEAVY.sub(" ", purpose))
        if profile.demanding_terms:
            remainder = profile.demanding_terms.sub(" ", remainder)
        return cls(profile, profile.is_demanding(goal), gpu_render, rendering, remainder)

    def unverified_terms(self, vendor):
        remainder = parse_requested_specs(self.remainder, category_id="70824").lexical
        for name in list_values(vendor) or []:
            remainder = re.sub(r"(?<!\w)" + re.escape(text_key(name)) + r"(?!\w)", " ", remainder)
        return re.findall(r"\w+", _GLUE.sub(" ", remainder))

    def rows(self, conn, params):
        return conn.execute(
            f"""
            SELECT {OFFER_COLUMNS}, o.attributes, o.attribute_units,
                   coalesce(o.raw_attributes, '{{}}'::jsonb) AS raw_attributes
            FROM catalog_offers o JOIN catalog_categories c USING(category_id)
            WHERE o.category_id='70824' AND o.kind='hardware'
              AND o.attributes->'Форм-фактор' @> '["Ноутбук"]'
              AND {ELIGIBLE}
            ORDER BY o.price NULLS LAST, o.offer_id
        """,
            params,
        ).fetchall()

    def rank(self, rows):
        selected, basic = [], []
        required_vram = (self.profile.demanding_vram or self.profile.vram) if self.demanding else self.profile.vram
        for row in rows:
            ram = _memory(row, "Объем установленной ОЗУ")
            vram = _memory(row, "Ёмкость дискретной видеопамяти")
            gpu = _value(row, "Видеопроцессор")
            os = text_key(_value(row, "Операционная система"))
            if self.profile.requires_windows and os not in {"без ос", "dos"} and "windows" not in os:
                continue
            if ram < (32 if self.demanding else 16) or not gpu:
                continue
            reason = f"{gpu} · {ram:f} ГБ ОЗУ"
            if vram >= required_vram and (not self.gpu_render or _RTX.search(text_key(gpu))):
                selected.append((int(ram >= 32), vram, row, reason + f" · {vram:f} ГБ видеопамяти"))
            elif (
                not self.demanding
                and not self.rendering
                and self.profile.basic_graphics
                and _INTEGRATED_BASE.fullmatch(text_key(gpu))
            ):
                basic.append((int(ram >= 32), vram, row, reason + " · для простых сцен"))
        return sorted(selected or basic, key=lambda item: (-item[0], -item[1])), bool(basic and not selected)

    @property
    def note(self):
        detail = (
            " Для этой конфигурации потребуется поддерживаемая Windows."
            if self.profile.requires_windows
            else " Для GPU-рендера в Cycles потребуется совместимая ОС и драйвер."
            if self.gpu_render
            else " Проверьте требования к ОС и драйверам для вашей версии программы."
        )
        return f"{self.profile.label}. Подбор по указанной в карточке памяти и видеокарте." + detail
