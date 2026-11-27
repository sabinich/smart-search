"""Rank and verify individual catalog offers for a hardware task."""

import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from math import log1p

from .normalize import text_key
from .family_identity import FamilyNames
from .inventory_selection import InventorySelection
from .property_graph import PropertyGraph
from .offer_evidence_index import EvidenceIndex
from .offer_attributes import requested_capabilities
from .structured_facets import Condition, conflicting_values, eligible_values, requested_values
from .task_catalog import _features
from .topics import Topic


_COMPATIBLE = re.compile(
    r"\b(?:совместим(?:ост[ьи]|[ыаое]?)\s+(?:с|со)|подход\w*\s+к|"
    r"под\s+(?:сокет|модел\w*)|для\s+(?:сокет\w*|модел\w*))\s+(?P<target>[^.!?;,]+)"
)
_REQUIRED_DESPITE_WITHOUT = re.compile(
    r"\bбез\s+(?P<term>[^.!?;,]+?)\s+(?:не\s+обойтись|не\s+подойдет|никак)\b"
)
_NEGATION = re.compile(
    r"\b(?:без|не\s+нуж\w*|не\s+поддержива\w*)\s+(?P<terms>[^.!?;,]+?)"
    r"(?=[.!?;,]|\s+(?:но|зато|с|со|через|при\s+этом|и\s+(?:нуж\w*|долж\w+))\b|$)"
)
_REQUIRE_PORT = re.compile(
    r"\b(?:разъем\w*|порт\w*|интерфейс\w*|вход\w*|выход\w*|подключ\w*|обязател\w*|строго|именно)\b"
)
_PORT_NAME = r"(?:iec\s+(?:60320\s+)?)?[\w.+/-]+"
_PORT_DIRECTION = re.compile(
    rf"\b(?P<direction>вход\w*|выход\w*|input|output)\s*[:=]?\s*"
    rf"(?:(?:питани|разъем|порт|интерфейс)\w*\s+)?(?P<value>{_PORT_NAME})"
)
_PORT_BEFORE_DIRECTION = re.compile(rf"(?<![\w.-])(?P<value>{_PORT_NAME})\s+на\s+(?P<direction>вход\w*|выход\w*)\b")
_COPPER = re.compile(r"\b(?:мед(?:н|[ьи])\w*|вит\w+\s+пар\w*|rj[ -]?45)\b")
_FIBER = re.compile(r"\b(?:оптоволок\w*|волок\w*|опти(?:ка|ку|ки|че\w*)|светов\w+\s+сигнал\w*)\b")
_TRANSFER = re.compile(r"\b(?:соедин\w*|перев\w*|преобраз\w*|состыков\w*|переход\w*|перед\w*)\b")
_INSERT = re.compile(r"\b(?:встав\w*|сменн\w*|съемн\w*|установ\w*|вставн\w*|расшир\w*)\b")
_MODULE = re.compile(r"\b(?:модул\w*|трансивер\w*)\b")
_COOL_CPU = re.compile(r"\b(?:прохлад\w*|охлад\w*|охлажд\w*|отвод\w*|отвести|кулер\w*)\b")
_SCAN = re.compile(r"\b(?:скан\w*|оцифров\w*|оцифру\w*|перевест\w*|перевод\w*|перенос\w*)\b")
_DOCUMENT = re.compile(r"\b(?:лист\w*|бума\w*|документ\w*|архив\w*|накладн\w*|договор\w*)\b")
_ADF = re.compile(r"\b(?:автопода\w*|adf|апд|дапд|стопк\w*|пачк\w*|затяги\w*|втягива\w*)\b")
_DUPLEX = re.compile(r"\b(?:(?:дву|двух)сторон\w*|дуплекс\w*|(?:с|и)\s+(?:обеих|обоих)\s+сторон|обе\s+сторон\w*)\b")
_HOST_MODULE = re.compile(r"\b(?:коммутатор\w*|switch|маршрутизатор\w*|роутер\w*|оптическ\w+\s+слот\w*)\b")
_SWITCH_PORTS = re.compile(r"\b(?:добав\w*|расшир\w*|увелич\w*)\b.{0,40}\b(?:порт\w*|локальн\w+\s+сет\w*)\b")
_NETWORK = re.compile(r"\b(?:ethernet|rj[ -]?45|локал\w*|сет\w*|вит\w+\s+пар\w*)\b")
_TYPES = {
    "media_converter": ("86456", "Медиаконвертеры Ethernet", "медиаконвертер"),
    "optical_module": ("86456", "Вставные сетевые трансиверы", "трансивер"),
    "cpu_cooler": ("78570", "Охлаждение процессора", r"кулер|охлаждение процессора|cpu"),
    "document_feeder": ("94641", "Сканеры документов с автоподачей", r"сканер"),
    "ethernet_switch": ("85741", "Коммутаторы Ethernet", ""),
}


@dataclass(frozen=True, slots=True)
class OfferDemand:
    interfaces: frozenset[str] = frozenset()
    compatibility: frozenset[str] = frozenset()
    capabilities: frozenset[str] = frozenset()
    absent: frozenset[str] = frozenset()
    role: str | None = None
    inputs: frozenset[str] = frozenset()
    outputs: frozenset[str] = frozenset()
    values: tuple[Condition, ...] = ()

    @property
    def hard(self):
        return bool(self.interfaces or self.compatibility or self.capabilities or self.absent or self.inputs or self.outputs or self.values)

    @property
    def conflicting(self):
        return bool(self.absent & (self.interfaces | self.inputs | self.outputs)) or conflicting_values(self.values)


def offer_demand(text, *, rejected=""):
    from .offer_facts import compatibility_terms, interface_terms

    text = _REQUIRED_DESPITE_WITHOUT.sub(r"с \g<term>", text_key(text))
    absent = frozenset(term for part in (text, text_key(rejected)) for match in _NEGATION.finditer(part)
                       for term in interface_terms(match["terms"]))
    text = _NEGATION.sub(" ", text)
    compatible = frozenset(term for match in _COMPATIBLE.finditer(text)
                           if not re.search(r"\bне\s+$", text[:match.start()])
                           for term in compatibility_terms(match["target"]))
    interfaces = interface_terms(text) if _REQUIRE_PORT.search(text) else frozenset(
        term for match in re.finditer(r"\b(?:с|со|через)\s+([^.!?;,]+)", text)
        for term in interface_terms(" ".join(match[1].split()[:4]))
    )
    inputs, outputs = set(), set()
    for pattern in (_PORT_DIRECTION, _PORT_BEFORE_DIRECTION):
        for match in pattern.finditer(text):
            if re.search(r"\b(?:без|нет)\s+$", text[:match.start()]):
                continue
            target = inputs if match["direction"].startswith("вход") or match["direction"] == "input" else outputs
            target.update(interface_terms(match["value"]))
    role = None
    capabilities = requested_capabilities(text)
    if _MODULE.search(text) and (
        (_INSERT.search(text) and (_HOST_MODULE.search(text) or _FIBER.search(text)))
        or (_HOST_MODULE.search(text) and compatible)
    ):
        role = "optical_module"
    elif _COPPER.search(text) and _FIBER.search(text) and _TRANSFER.search(text):
        role = "media_converter"
    elif _COOL_CPU.search(text) and re.search(r"\b(?:процессор\w*|cpu|сокет\w*)\b", text):
        role = "cpu_cooler"
        if re.search(r"\bвоздушн\w*\b", text):
            capabilities.add("air_cooling")
        elif re.search(r"\b(?:водян\w*|жидкостн\w*)\b", text):
            capabilities.add("liquid_cooling")
    elif _SCAN.search(text) and _DOCUMENT.search(text) and _ADF.search(text):
        role = "document_feeder"
        capabilities.add("adf")
        if _DUPLEX.search(text):
            capabilities.add("duplex_scan")
    elif _SWITCH_PORTS.search(text) and _NETWORK.search(text):
        role = "ethernet_switch"
    return OfferDemand(interfaces, compatible, frozenset(capabilities), absent, role,
                       frozenset(inputs), frozenset(outputs), requested_values(text))


def demand_topic(demand, profiles):
    if not demand.role:
        return None
    category, label, pattern = _TYPES[demand.role]
    for profile in profiles:
        if profile.category_id == category and profile.label == label:
            return profile.topic
    return Topic(label, "", re.compile(""), pattern, "hardware", category)


@dataclass(frozen=True, slots=True)
class OfferRecord:
    offer_id: str
    category_id: str
    identity: str
    purpose: tuple[str, ...]
    interfaces: frozenset[str]
    compatibility: frozenset[str]
    capabilities: tuple[str, ...] | frozenset[str]
    absent: frozenset[str] = frozenset()
    vector: tuple[float, ...] = ()
    inputs: frozenset[str] = frozenset()
    outputs: frozenset[str] = frozenset()
    values: dict | None = None
    available: bool = True
    priced: bool = True

    def in_inventory(self, available, inventory):
        return ((available is None or self.available == available)
                and (inventory != "priced" or self.priced)
                and (inventory != "quote" or not self.priced))


class OfferTaskIndex:
    """Snapshot-bound catalog facts and scores, followed by live offer eligibility."""

    def __init__(self, records, *, revision=None, memberships=None, categories=None, inventory_selection=None,
                 family_names=None, catalog_names=None, models=None):
        self.records = tuple(records)
        self.by_offer_id = {record.offer_id: record for record in self.records}
        self.inventory_selection = inventory_selection
        self.family_names = family_names
        self.catalog_names = catalog_names
        self.models = models
        self.revision = revision
        self.memberships = memberships or {}
        self.categories = categories or {}
        self.by_category = defaultdict(list)
        self.by_value_key = defaultdict(set)
        self.features = []
        counts = Counter()
        for index, record in enumerate(self.records):
            self.by_category[record.category_id].append(index)
            for key in record.values or ():
                self.by_value_key[key].add(index)
            identity = frozenset(_features(record.identity))
            purpose = frozenset(_features(" ".join(record.purpose)))
            self.features.append((identity, purpose))
            counts.update(identity | purpose)
        self.idf = {key: log1p(len(self.records) / count) for key, count in counts.items()}
        self.vectors = None
        if width := next((len(record.vector) for record in self.records if len(record.vector)), 0):
            import numpy as np

            self.vectors = np.asarray([record.vector if len(record.vector) else [0.0] * width
                                       for record in self.records], dtype=np.float32)

    @classmethod
    def load(cls, conn, model_id, profiles):
        import numpy as np

        from .catalog_names import CatalogNames
        from .offer_facts import extract_offer_facts
        from .offer_metadata import extract_offer_metadata
        from .product_lookup import CatalogModels

        snapshot = conn.execute("""
            SELECT sha256 FROM catalog_snapshots ORDER BY imported_at DESC,sha256 DESC LIMIT 1
        """).fetchone()
        if not snapshot:
            return cls(())
        rows = conn.execute("""
            SELECT o.offer_id,o.category_id,coalesce(o.quality_details->>'search_title',o.title) AS title,
                   o.vendor,o.vendor_code,o.attributes,o.quality_status,o.quality_details,
                   (SELECT jsonb_object_agg(a.key,a.value) FROM jsonb_each(o.attribute_units) a
                    WHERE o.raw_attributes IS NULL OR o.raw_attributes->a.key = o.attributes->a.key) AS attribute_units,
                   CASE WHEN o.quality_status IS NULL THEN o.description ELSE o.index_description END AS description,
                   o.available,c.name AS category_name,
                   coalesce(o.price > 0, false) AS priced,
                   v.embedding::text AS vector
            FROM catalog_offers o
            JOIN search_documents d USING (doc_key)
            JOIN catalog_categories c ON c.category_id=o.category_id
            LEFT JOIN search_vectors v ON v.doc_key=d.doc_key AND v.text_hash=d.text_hash AND v.model_id=%s
            WHERE o.kind='hardware'
            ORDER BY o.offer_id
        """, (model_id,)).fetchall()
        records = []
        categories = {row["category_id"]: row["category_name"] for row in rows}
        for row in rows:
            facts = extract_offer_facts(row["title"], row["vendor"], row["attributes"], row["description"])
            metadata = extract_offer_metadata(row["title"], row["attributes"], row["description"],
                                              identity=facts.identity, category=row["category_name"])
            vector = (np.fromstring(row["vector"][1:-1], dtype=np.float32, sep=",")
                      if row["vector"] else ())
            records.append(OfferRecord(row["offer_id"], row["category_id"], facts.identity, facts.purpose,
                                       facts.interfaces, facts.compatibility, facts.capabilities | metadata.capabilities,
                                       facts.negative_interfaces, vector, facts.input_interfaces, facts.output_interfaces,
                                       metadata.values, row["available"], row["priced"]))

        offer_values = {r.offer_id: r.values for r in records}
        selection = InventorySelection(rows, offer_values)
        software_codes = conn.execute("""
            SELECT DISTINCT vendor_code FROM catalog_offers
            WHERE kind='software' AND vendor_code_norm ~ '[0-9]'
        """)
        models = CatalogModels(rows, software_codes)
        selection.properties = PropertyGraph(rows, snapshot["sha256"])
        selection.evidence = EvidenceIndex(rows, selection, offer_values)
        software_names = conn.execute("""
            SELECT doc_key,title,vendor FROM search_documents WHERE kind='software' AND doc_key LIKE 'family:%'
        """).fetchall()
        shapes = [p for p in profiles if p.title_pattern]
        members = {(p.category_id, p.title_pattern): set() for p in shapes}
        if shapes and records:
            rows = conn.execute("""
                WITH facts AS (
                    SELECT cid, identity, ordinality - 1 AS record_id
                    FROM unnest(%s::text[], %s::text[]) WITH ORDINALITY AS t(cid, identity, ordinality)
                ), shapes AS (
                    SELECT cid, pattern FROM unnest(%s::text[], %s::text[]) AS t(cid, pattern)
                )
                SELECT f.cid, s.pattern, f.record_id
                FROM facts f JOIN shapes s USING (cid) WHERE f.identity ~* s.pattern
            """, ([r.category_id for r in records], [r.identity for r in records],
                  [p.category_id for p in shapes], [p.title_pattern for p in shapes])).fetchall()
            for row in rows:
                members[row["cid"], row["pattern"]].add(row["record_id"])
        return cls(records, revision=snapshot["sha256"], memberships=members,
                   categories=categories, inventory_selection=selection,
                   family_names=FamilyNames(software_names), catalog_names=CatalogNames(software_names), models=models)

    def supports(self, topic, demand, available, inventory=None):
        members = self.memberships.get((topic.category_id, topic.title_pattern),
                                       self.by_category.get(topic.category_id, ()))
        records = (self.records[index] for index in members)
        return any(record.in_inventory(available, inventory) and accepted(record, demand, {})
                   for record in records)

    def confirm(self, ids, query):
        demand = offer_demand(query)
        if not demand.hard:
            return ids
        return tuple(oid for oid in ids if (record := self.by_offer_id.get(oid)) and accepted(record, demand, {}))

    def structured_topics(self, demand, scope, available=True, inventory=None):
        if not demand.values:
            return []
        partitions = [self.by_value_key.get(key, set()) for key in {rule.key for rule in demand.values}]
        members = set.intersection(*sorted(partitions, key=len))
        records = (self.records[index] for index in sorted(members))
        counts = Counter(record.category_id for record in records if record.in_inventory(available, inventory)
                         and (scope is None or record.category_id in scope) and accepted(record, demand, {}))
        return [Topic(self.categories[category], "", re.compile(""), "", "hardware", category)
                for category, _ in counts.most_common(4) if category in self.categories]

    def rank(self, query, embedding, category_ids, demand, *, topic=None, live_compatibility=None, limit=96):
        terms = frozenset(_features(query))
        if topic and (topic.category_id, topic.title_pattern) in self.memberships:
            members = self.memberships[topic.category_id, topic.title_pattern]
        else:
            members = [i for cid in sorted(category_ids) for i in self.by_category.get(cid, ())]
        if not members:
            return []
        live_compatibility = live_compatibility or {}
        dense = None
        if self.vectors is not None and embedding is not None:
            import numpy as np

            dense = np.einsum("ij,j->i", self.vectors, np.asarray(embedding, dtype=np.float32))
        scored = []
        for i in members:
            record = self.records[i]
            if record.category_id not in category_ids or not accepted(record, demand, live_compatibility):
                continue
            ident, purpose = self.features[i]
            words = sum(self.idf[t] for t in terms & (ident | purpose))
            score = (float(dense[i]) if dense is not None and len(record.vector) else 0.79)
            score += min(words, 33) * 0.002
            scored.append((score, record.offer_id))
        scored.sort(key=lambda row: (-row[0], row[1]))
        return [offer_id for _, offer_id in scored[:limit]]


def accepted(record, demand, live_compatibility):
    compatible = record.compatibility | live_compatibility.get(record.offer_id, frozenset())
    if not (demand.interfaces <= record.interfaces and demand.absent <= record.absent
            and demand.inputs <= record.inputs and demand.outputs <= record.outputs
            and demand.compatibility <= compatible and demand.capabilities <= set(record.capabilities)
            and (not demand.values or eligible_values(record.values or {}, demand.values))):
        return False
    if demand.role == "cpu_cooler":
        return bool(re.search(r"\b(?:кулер\w*|cooler|cpu|процессорн\w*)\b", record.identity)) or bool(
            re.search(r"\b(?:am[45]|lga\d+|sp[35])\b", " ".join(compatible))
        )
    return True
