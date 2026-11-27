"""Catalog-scoped candidate retrieval when purchase language differs from catalog labels."""

from collections import Counter, defaultdict
from dataclasses import dataclass, replace
from math import log1p
from functools import lru_cache
import re

from .evidence_text import equivalent, measures, measurements
from .hardware_vocabulary import reviewed_vocabulary
from .inventory_selection import Selection, _TOKEN, canonical, stem, warning_blocks
from .normalize import text_key
from .product_lookup import _SPEC_WORDS
from .structured_facets import eligible_values, requested_values


@lru_cache(maxsize=24000)
def words(text):
    result = set()
    for word in _TOKEN.findall(equivalent(text)):
        for part in (word, *re.split(r"[-/]", word)):
            if part and not part.isdecimal():
                base = stem(part)
                result.add(base[:6] if len(base) > 6 and not base.isascii() else base)
    return frozenset(result)


_CHATTER = words(
    canonical(
        "как какой какие какой-нибудь что если из есть у мы я на для с со или ли и в во к от до через из под как "
        "сам само хочу хотим нужен нужно надо нужны посмотреть взять подбирать подбираю выбираю выбирать "
        "ищу взять подходят может возможно можно надо такой это бы хотя хотя бы для кассы офиса компании работы "
        "подскажите купить какой какие бывают ищем вариант модели модель интересуют для каталога чтобы там "
        "заказать покажите мне нас насколько лучше подойдет чтобы уже теперь другой дела делать требуется "
        "подключить подключения воткнуть нужна нужен присоединить помощью сравнить наших чего подберите "
        "применять важен должен именно только отдельно отдельные тип вид какой характеристики свойство данные формат "
        "сколько цена стоимость предложения производитель фирма бренд марки штуки задача справится устройство листах бумаге документы место кабелем разъем разъемом разъемами гнездо выход вход интерфейс канал стандарт частота"
    )
)
_REFERENCE = re.compile(r"\b(?:аналог(?:и|а|ом|ов|у)?|вместо|против|кроме|похож\w* на|совместим\w* с)\b")
_UNSUPPORTED_NEG = re.compile(r"\b(?:не|без|кроме|исключ\w*)\b(?!\s+(?:менее|меньше|ниже|больше|выше|более))")
_NEGATED_CLAUSE = re.compile(
    r"\b(?:без|опционально|приобретается отдельно|продается отдельно|не поддерж\w*)\b", re.I
)
_STOP_SEGMENT = re.compile(r"[;•·\n!?]|\.(?:\s+|$)")
_ASCII_STOP = {"pc", "usb", "lan", "ethernet", "для", "компью", "сетев"}
_SEMANTIC_CLASS = (
    (r"\b(?:веб[ -]?камер\w*|камер\w* для видеосвязи|webcam)", r"вебкамеры"),
    (r"\b(?:пауэрбанк\w*|повербанк\w*|power[ -]?bank)", r"внешние аккумуляторы"),
    (r"\b(?:водянк\w*|сжо|кулер\w*)", r"системы охлаждения"),
    (r"\b(?:оптик\w*|трансивер\w*|медиаконвертер\w*)", r"медиаконвертеры"),
    (r"\b(?:радиотелефон\w*|dect)\b", r"телефоны dect"),
    (r"\b(?:регистратор\w*|nvr|dvr)\b", r"видеорегистраторы"),
    (r"\b(?:креплени\w*|держател\w*)\b", r"кронштейны|крепления"),
    (r"\b(?:копи\w*.*печат\w*|печат\w*.*копи\w*)", r"принтеры и мфу"),
    (r"\b(?:ryzen|epyc|xeon|core i\d)\b", r"процессоры"),
    (r"\b(?:wifi адаптер\w*|адаптер\w* wifi)", r"адаптеры wifi"),
    (r"\bподставк\w*.*ноут", r"подставки для ноутбуков"),
    (r"\b(?:счетчик\w*|пересчет\w*)\s+банкнот", r"счетчики банкнот"),
    (r"\b(?:принтер\w*.*этикет\w*|термотрансферн\w* принтер\w*)", r"^принтеры$"),
)
_SEMANTIC_CLASS = [(re.compile(a), re.compile(b)) for a, b in _SEMANTIC_CLASS]


@dataclass(slots=True)
class Evidence:
    id: str
    vendor: str
    cat: str
    owned: set
    identity: str
    facets: set
    description: set
    amounts: dict
    number_tokens: set
    warning: str


def positive_spec_text(text):
    return " ".join(chunk for chunk in _STOP_SEGMENT.split(text[:6000]) if not _NEGATED_CLAUSE.search(chunk))


class EvidenceIndex:
    def __init__(self, rows, selector, facts=None):
        self.selector = selector
        self.facts = facts or {}
        self.structured_items = {r.oid: r for members in selector.items.values() for r in members}
        self.scope_terms = {}
        self.by_vendor = defaultdict(list)
        self.cat_names = {}
        self.cat_words = {}
        self.title_roles = defaultdict(Counter)
        self.term_df = Counter()
        self.total = 0
        category_aliases, feature_aliases = reviewed_vocabulary()
        for row in rows:
            vendor, cat = canonical(row["vendor"] or ""), row["category_id"]
            if not vendor:
                continue
            cat_name = canonical(row["category_name"])
            self.cat_names[cat] = cat_name
            if cat not in self.cat_words:
                aliases = category_aliases.get(row["category_name"], ())
                self.cat_words[cat] = words(canonical(" ".join([cat_name, *aliases])))
            title = canonical(row["title"])
            body = positive_spec_text(canonical(row.get("description") or ""))
            fields = {
                text_key(k): [canonical(str(x)) for x in (vs if isinstance(vs, (list, tuple)) else [vs])]
                for k, vs in (row["attributes"] or {}).items()
                if k not in {"Тип продукта", "Тип поставки", "Warning", "Быстрый выбор"}
            }
            own = set(words(title) | words(canonical(row.get("vendor_code") or "")))
            # Use the attribute name as a capability only when its value is affirmative.
            values = [v for vs in fields.values() for v in vs if not _NEGATED_CLAUSE.search(v)]
            values += [k for k, vs in fields.items() if any(v == "да" for v in vs)]
            if fields.get("форма сигнала") == ["синусоида"]:
                values.append("puresine")
            if len(set(fields.get("диапазоны частот", ()))) >= 3:
                values.append("triband")
            aspect = set(words(" ".join(values)))
            for label, entries in (row["attributes"] or {}).items():
                for entry in entries if isinstance(entries, (list, tuple)) else [entries]:
                    for alias in feature_aliases.get((text_key(label), text_key(str(entry))), ()):
                        aspect.update(words(canonical(alias)))
            descr = words(body)
            if not re.search(r"[,/()]|\b(?:и|для)\b", cat_name):
                aspect.update(self.cat_words[cat])
            if re.search(r"(?:частота|скорость)\s*:\s*\d+\s*[-–]\s*\d+\s*(?:ход|об)/мин", body):
                aspect.add("variablespeed")
            if "dect" in own | aspect or any("dect" in v for v in values):
                aspect.add("wireless")
            if "протоколы wi-fi" in fields:
                aspect.add("wifi")
            if "wifi" in aspect or any("wifi" in v for v in values) or "bluetooth" in aspect:
                aspect.add("wireless")
            if "видеокамер" in cat_name and ("ip" in title or "ip" in cat_name):
                own.add("ipvideo")
            if "мфу" in fields.get("тип устройства", ()):
                aspect.update(("copier", "печат"))
            if "nvr" in title or "ip-видеорегистратор" in title:
                own.add("ipvideo")
            facts = " ".join((title, body, *values))
            # A SAS interface's feed notation Gb/s denotes link bits; preserve case
            # elsewhere because GB/s measures bytes rather than bits.
            facts = re.sub(r"\bsas (\d+)gb/s", r"sas \1gbps", facts)
            amounts = measurements(equivalent(facts), fields)
            quality = row.get("quality_details") or {}
            if quality.get("capacity_status"):
                # Only the declared capacity of this sale unit counts. Incidental cache,
                # accessory limits and unitless values may still occur in seller text.
                nominal = quality.get("nominal_capacity_gb")
                amounts["gb"] = {float(nominal)} if nominal is not None else set()
            if "камер" in cat_name:
                focal = re.findall(r"(?<![\d.])(\d+(?:\.\d+)?)\s*[-–]\s*\1\s*(?:mm|мм)", title + " " + body)
                for length in focal:
                    amounts.setdefault("focal_mm", set()).add(float(length))
                    aspect.add("fixedfocus")
            for band in fields.get("диапазоны частот", ()):
                for unit, value, _ in measures(band):
                    if unit == "mhz":
                        amounts.setdefault("radio_mhz", set()).add(value)
            if "liquidcooling" in own:
                # Nominal radiator class in an AIO model name, distinct from fan diameter.
                for size in re.findall(r"(?<![\w.])(120|140|240|280|360|420)(?![\w.])", title):
                    amounts.setdefault("radiator_mm", set()).add(float(size))
            for section in re.split(r"[,;•]", body):
                direction = re.match(r"\s*(wan|lan)\b", section)
                if direction and not re.search(r"\b(?:wan|lan)\b", section[direction.end() :]):
                    for kind, value, _ in measures(section):
                        if kind == "gbps":
                            amounts.setdefault(direction[1] + "_gbps", set()).add(value)
            item = Evidence(
                row["offer_id"],
                vendor,
                cat,
                own,
                title + " " + canonical(row.get("vendor_code") or ""),
                aspect,
                descr,
                amounts,
                set(re.findall(r"(?<!\w)\d+(?:\.\d+)?(?!\w)", facts)),
                " ".join((row["attributes"] or {}).get("Warning", [])).casefold(),
            )
            self.by_vendor[vendor].append(item)
            self.term_df.update(own | aspect | descr)
            self.total += 1
            prefix = title.split(vendor, 1)[0].strip() if vendor in title else ""
            if 0 < len(prefix.split()) <= 5:
                self.title_roles[cat].update(words(prefix) - _CHATTER)
        self.brand_aliases = {v: v for v in self.by_vendor}
        for v in self.by_vendor:
            short = re.sub(r"\s+(?:inc|ltd|corp|llc|gmbh)\.?$", "", v)
            if short != v and short not in self.by_vendor:
                self.brand_aliases[short] = v
        self.vendors = re.compile(
            r"(?<![\w-])(?:"
            + "|".join(map(re.escape, sorted(self.brand_aliases, key=len, reverse=True)))
            + r")(?![\w-])"
        )

    def selection(self, plan, recovered):
        vendor, ids = recovered
        if plan is None:
            selected_ids = set(ids)
            scope = tuple(sorted({item.cat for item in self.by_vendor[vendor] if item.id in selected_ids}))
            plan = Selection(scope, vendor, "", (), (), (), frozenset(), ())
        return plan, ids

    def _pool(self, text, vendor, plan):
        candidates = self.by_vendor[vendor]
        cats = {i.cat for i in candidates}
        for cue, category in _SEMANTIC_CLASS:
            clue = cue.search(text)
            if (
                clue
                and plan
                and plan.vendor == vendor
                and re.search(r"\b(?:под|для|с)\b[^;.!?]{0,36}$", text[: clue.start()])
                and not re.search(r"\b(?:подбира\w*|ищу|ищем|нужен)\b[^.?!]{0,18}$", text[: clue.start()])
            ):
                continue
            if clue and (matched := {c for c in cats if category.search(self.cat_names[c])}):
                return [i for i in candidates if i.cat in matched]
        if plan and plan.vendor == vendor and (scope := cats.intersection(plan.scope)):
            return [i for i in candidates if i.cat in scope]
        query = words(text) - _CHATTER - words(vendor)

        def score(cat):
            labels = self.cat_words[cat]
            matched = len(query & labels)
            role = self.title_roles[cat]
            return 3 * matched / max(1, len(labels)) ** 0.5 + sum(
                min(1, role[t] / 3) for t in query if t in role
            )

        best = max(map(score, cats))
        if best:
            cats = {c for c in cats if score(c) >= best - 0.2}
        return [item for item in candidates if item.cat in cats]

    def retrieve(self, query, plan=None, *, min_coverage=0.88, relative=0.96):
        text = canonical(query)
        spellings = self.vendors.findall(text)
        brands = {self.brand_aliases[name] for name in spellings}
        if len(brands) > 1 and plan and plan.vendor in brands:
            component_brands = {
                self.brand_aliases[m[0]]
                for m in self.vendors.finditer(text)
                if re.search(r"\b(?:процессор\w*|cpu|видеокарт\w*|чип\w*|график\w*)\s*$", text[: m.start()])
            }
            brands -= component_brands - {plan.vendor}
        # End-of-clause rejection of a particular USB generation is provable from the interface field.
        excluded_versions = set()

        def reject_usb(match):
            excluded_versions.add("usbgen" + match[1])
            return " "

        text = re.sub(
            r"(?:,?\s*(?:старая версия )?usb\s*([23])(?:\.0)? не (?:подойдет|нужна?))\b", reject_usb, text
        )
        if (
            len(brands) != 1
            or _REFERENCE.search(text)
            or _UNSUPPORTED_NEG.search(text)
            or re.search(r"\b(?:или|либо)\b(?!\s+(?:меньше|ниже|выше|больше))", text)
        ):
            return None
        vendor = next(iter(brands))
        items = self._pool(text, vendor, plan)
        if not items:
            return None
        # Anchor a manufacturer's model designation in identity fields. A feature
        # or a speed in the long description cannot establish that identity.
        names = []
        after_brand = self.vendors.split(text, maxsplit=1)[-1].lstrip()
        name = re.match(r"([a-z][a-z-]{2,} +\d{2,6}|[a-z]{2,}[-/]?\d{2,}[a-z0-9/-]*)\b", after_brand)
        if (
            name
            and name[0].split()[0] not in _SPEC_WORDS
            and not re.match(r"(?:usb|ddr|gddr|wifi|ip|sfp|lga|poe|hdmi|rj|am|rs)\d", name[0])
        ):
            anchor = re.compile(r"(?<![\w])" + re.escape(name[0]) + r"(?![\w])")
            names = [r for r in self.by_vendor[vendor] if anchor.search(r.identity)]
            if names:
                items = names
        text = equivalent(
            self.vendors.sub(lambda m: " " if self.brand_aliases[m[0]] == vendor else m[0], text)
        )
        vocab = words(text) - _CHATTER
        cat_terms = frozenset().union(*(self.cat_words[c] for c in {r.cat for r in items}))
        # Terms occurring in all items cannot distinguish a requested property.
        scope_key = vendor, frozenset(r.cat for r in items)
        by_term = self.scope_terms.get(scope_key)
        if names:
            by_term = None
        if by_term is None:
            by_term = Counter()
            for item in items:
                by_term.update(item.owned | item.facets | item.description)
            if not names and len(self.scope_terms) < 1024:
                self.scope_terms[scope_key] = by_term
        meaningful = {w for w in vocab if w not in cat_terms and by_term[w] and len(w) >= 2}
        protected = {
            w
            for w in vocab
            if w.isascii()
            and re.search("[a-z]", w)
            and w not in _ASCII_STOP
            and (w not in cat_terms or w in {"lte", "poe", "sfp28"})
        }
        requested = []
        chars = list(text)
        for k, n, (left, right) in measures(text):
            before = text[max(0, left - 28) : left]
            op = (
                "ge"
                if re.search(r"(?:от|хотя бы|минимум|не (?:ниже|менее|меньше))\s*(?:на\s+)?$", before)
                else ("le" if re.search(r"(?:до|максимум|не (?:выше|более|больше))\s*$", before) else "eq")
            )
            if k == "mm" and re.search(r"объектив|фокусн", text):
                k = "focal_mm"
            if k == "kg" and re.search(r"\b(?:выдерж\w*|нагруз\w*|весом)", text) and op == "eq":
                op = "ge"
            if k == "gbps":
                direction = re.search(r"\b(wan|lan)\b[^,.;!?]{0,18}$", before)
                if direction:
                    k = direction[1] + "_gbps"
            elif k == "mhz" and re.search(r"wifi|wi-fi|беспроводн", text):
                k = "radio_mhz"
            elif k == "mm" and re.search(r"радиатор", before):
                k = "radiator_mm"
            requested.append((k, n, op))
            chars[left:right] = " " * (right - left)
        # A cue already bound to a proven quantity must not be scored again as free text.
        if requested:
            residual = words("".join(chars))
            meaningful.intersection_update(residual)
            protected.intersection_update(residual)
            if any(k == "radiator_mm" for k, _, _ in requested) and "liquidcooling" in protected:
                meaningful.difference_update({"процес", "радиат"})
        if protected - by_term.keys():
            return vendor, []
        raw_numbers = set(re.findall(r"(?<![\w./-])\d+(?:\.\d+)?(?![\w./-])", "".join(chars)))
        discriminators = {w for w in meaningful if by_term[w] < len(items) or w in protected}
        if not names and not discriminators and not requested and not raw_numbers:
            return None
        weights = {w: 1.0 + min(5.0, log1p(self.total / (1 + self.term_df[w]))) for w in meaningful}
        total = sum(weights.values())
        # Keep typed boundaries even when a stray word prevents the all-structured route.
        # Only trust a role inside the same class the user actually asked to buy.
        hard_ids = None
        if plan and {r.cat for r in items} <= set(plan.scope):
            hard_plan = replace(plan, unresolved=(), words=frozenset(), required=())
            if (
                (plan.role and plan.role not in {"принтер", "filter"})
                or plan.numbers
                or plan.excluded
                or hard_plan.required
            ):
                hard_ids = set(self.selector.rank(hard_plan))
        typed = requested_values(query)
        found = []
        for r in items:
            if plan:
                fields = self.structured_items[r.id].fields
                if any(
                    w.isascii()
                    and not w.isnumeric()
                    and w not in {"usb", "gigabit", "wifi", "lte"}
                    and any(k in fields for k in keys)
                    and not any(w in fields.get(k, ()) for k in keys)
                    for w, keys in plan.required
                ):
                    continue
            # An explicit, populated field wins over incidental mentions in the description.
            known = self.facts.get(r.id) or {}
            if not eligible_values(known, [condition for condition in typed if known.get(condition.key)]):
                continue
            if hard_ids is not None and r.id not in hard_ids:
                continue
            if excluded_versions and (
                not any(t.startswith("usbgen") for t in (r.facets | r.owned))
                or excluded_versions & (r.facets | r.owned)
            ):
                continue
            disputed_socket = r.warning and any(re.fullmatch(r"(?:am|sp|lga)\d+", word) for word in protected)
            if warning_blocks(r.warning, plan) or disputed_socket or not raw_numbers <= r.number_tokens:
                continue
            if any(
                not any(
                    v >= n if op == "ge" else v <= n if op == "le" else v == n for v in r.amounts.get(k, ())
                )
                for k, n, op in requested
            ):
                continue
            proven = r.owned | r.facets | r.description
            if not protected <= proven:
                continue
            covered = meaningful & proven
            coverage = sum(weights[w] for w in covered) / total if total else 1.0
            if coverage < min_coverage:
                continue
            strength = sum(weights[w] for w in covered & (r.owned | r.facets))
            found.append((coverage, strength / max(total, 1), r.id))
        found.sort(key=lambda hit: (-hit[0], -hit[1], hit[2]))
        cutoff = found[0][0] * relative if found else 0
        return vendor, [i for cov, _, i in found if cov >= cutoff]
