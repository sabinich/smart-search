"""An optional local model links buyer requirements to observed, offer-owned facts."""

from collections import Counter, OrderedDict
from threading import BoundedSemaphore, Lock
from time import monotonic
import json
import re
from urllib.error import URLError
from urllib.parse import urlsplit
from urllib.request import ProxyHandler, Request, build_opener

from .assistance import _RejectRedirect, loopback_origin

from .property_graph import PropertyMatch
from .property_graph_units import measurement, measurements
from .normalize import text_key


def _object(properties):
    return {
        "type": "object",
        "properties": properties,
        "required": list(properties),
        "additionalProperties": False,
    }


def _choices(indices, cap):
    return {
        "type": "array",
        "items": {"type": "integer", "enum": list(indices)},
        "maxItems": cap,
    }


class PropertyPlanner:
    def __init__(self, url, *, model="", timeout=5):
        endpoint = urlsplit(url)
        if endpoint.path not in {"", "/", "/v1/chat/completions"} or endpoint.query or endpoint.fragment:
            raise ValueError("Property planner needs a loopback chat completions endpoint")
        origin = endpoint._replace(path="").geturl()
        self.url = loopback_origin(origin) + "/v1/chat/completions"
        self.model, self.timeout = model, timeout
        self.opener = build_opener(ProxyHandler({}), _RejectRedirect())
        self.slot = BoundedSemaphore(1)
        self.lock = Lock()
        self.cache = OrderedDict()
        self.resume_at = 0

    def _ask(self, instruction, data, schema, deadline):
        left = deadline - monotonic()
        if left <= 0:
            raise TimeoutError
        body = {
            "temperature": 0,
            "max_tokens": 700,
            "seed": 17,
            "messages": [
                {"role": "system", "content": instruction},
                {
                    "role": "user",
                    "content": json.dumps(data, ensure_ascii=False, separators=(",", ":")),
                },
            ],
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": "catalog", "strict": True, "schema": schema},
            },
        }
        if self.model:
            body["model"] = self.model
        req = Request(self.url, json.dumps(body).encode(), {"Content-Type": "application/json"})
        with self.opener.open(req, timeout=left) as response:
            result = json.loads(response.read(96000))
        return json.loads(result["choices"][0]["message"]["content"])

    def match(self, graph, query):
        if len(query.split()) < 6 or len(query) > 240 or monotonic() < self.resume_at:
            return None
        if _unsupported_operator(query):
            return None
        brands = graph.named_brands(query)
        if len(brands) > 1:
            return None
        key = graph.revision, query
        with self.lock:
            if key in self.cache:
                self.cache.move_to_end(key)
                return self.cache[key]
        if not self.slot.acquire(blocking=False):
            return None
        try:
            result = self._plan(graph, query, next(iter(brands), None), monotonic() + self.timeout)
            with self.lock:
                self.cache[key] = result
                if len(self.cache) > 256:
                    self.cache.popitem(last=False)
            return result
        except (TimeoutError, OSError, URLError):
            self.resume_at = monotonic() + 10
        except (ValueError, KeyError, IndexError, TypeError):
            pass
        finally:
            self.slot.release()
        return None

    def _plan(self, graph, query, brand, deadline):
        cats = {cid: name for cid, name in graph.category_names.items() if graph.members(brand, cid)}
        if not cats:
            return None
        category_plan = self._ask(
            "Выбери раздел именно покупаемого устройства. Если бренд относится к другому устройству или "
            "запрос неоднозначен, выбери пустой раздел. Перечисли отдельно ВСЕ обязательные свойства, кроме бренда "
            "и самого названия категории. Сохрани направление, отрицания, единицы и числовые границы. "
            "Если описано лишь назначение, которое однозначно определяет тип товара, условий может не быть. "
            "Если нужен товар, которого нет в списке, либо выбрать тип для задачи можно только гаданием, верни пустой раздел.",
            {"query": query, "vendor": brand, "categories": cats},
            _object(
                {
                    "category": {"type": "string", "enum": ["", *cats]},
                    "conditions": {
                        "type": "array",
                        "maxItems": 8,
                        "items": {"type": "string"},
                    },
                }
            ),
            deadline,
        )
        cid, conditions = category_plan["category"], category_plan["conditions"]
        if cid not in cats or not isinstance(conditions, list) or len(conditions) > 8:
            return None
        if not conditions:
            # Category-only plans must not stand in for specification or compatibility checks.
            if brand or re.search(r"\d|\b(?:совместим\w*|обязательн\w*|только)\b", text_key(query)):
                return None
            return PropertyMatch(cid, None, tuple(sorted(row[0] for row in graph.members(None, cid))),
                                 (), graph.revision, named_fields=True, category_name=cats[cid])
        if not all(isinstance(c, str) and 0 < len(c) <= 210 for c in conditions):
            return None

        # Bind bounds to the condition that requested them. A matching number elsewhere
        # on the card cannot repair an omitted or reversed requirement.
        raw_bounds = _bound_keys(query)
        parsed_bounds = sum((_bound_keys(c) for c in conditions), Counter())
        numbers = lambda text: Counter(re.findall(r"\d+(?:[.,]\d+)?", text_key(text)))
        if parsed_bounds != raw_bounds or sum((numbers(c) for c in conditions), Counter()) != numbers(query):
            return None
        # An identical bound on width and height needs the explicit field reader.
        if any(count > 1 for count in raw_bounds.values()):
            return None
        fields = graph.fields(brand, cid)
        keys = sorted(fields)
        if not keys:
            return None
        questions = {f"c{i}": s for i, s in enumerate(conditions)}
        sample = {i: [k, [" ".join(v) for v in list(fields[k])[:2]]] for i, k in enumerate(keys)}
        chosen = self._ask(
            "Для каждого условия укажи номера тех полей XML, значения которых могут его подтвердить. "
            "Порт входа отличается от выхода, параметры упаковки от характеристик изделия. Если поля нет, верни [].",
            {"query": query, "requirements": questions, "fields": sample},
            _object({k: _choices(range(len(keys)), min(4, len(keys))) for k in questions}),
            deadline,
        )
        edges, choices = {}, {}
        for slot in questions:
            indices = chosen[slot]
            if not isinstance(indices, list) or not 1 <= len(indices) <= 4:
                return None
            options = []
            for ix in dict.fromkeys(indices):
                if type(ix) is not int or not 0 <= ix < len(keys):
                    return None
                field = keys[ix]
                for value, ids in sorted(fields[field].items(), key=lambda x: (-len(x[1]), x[0])):
                    label = " ".join(value)
                    if len(label) > 180:
                        continue
                    if len(options) >= 100:
                        return None
                    eid = len(edges)
                    edges[eid] = field, label, ids
                    options.append(eid)
            if not options:
                return None
            choices[slot] = options
        observations = {k: [[i, *edges[i][:2]] for i in options] for k, options in choices.items()}
        if len(json.dumps(observations, ensure_ascii=False)) > 23000:
            return None
        approved = self._ask(
            "Определи для каждого условия все значения, которые сами подтверждают его для этого товара. "
            "Сверь единицы, границу и отрицания. Неизвестное значение и характеристика совместимого устройства "
            "не подходят. Верни индексы из соответствующей группы. Если доказательств нет, верни [].",
            {"query": query, "requirements": questions, "observations": observations},
            _object({k: _choices(v, min(len(v), 40)) for k, v in choices.items()}),
            deadline,
        )
        witnesses = []
        numeric_slots = []
        for slot, condition in questions.items():
            allowed = approved[slot]
            if (
                not isinstance(allowed, list)
                or not allowed
                or any(type(i) is not int or i not in choices[slot] for i in allowed)
            ):
                return None
            quantitative = list(measurements(text_key(condition)))
            if quantitative:
                numeric_slots.append((len(witnesses), {dim for _, dim, _, _ in quantitative}))
            confirmed = {}
            for i in allowed:
                field, value, ids = edges[i]
                if quantitative and not _satisfies(value, quantitative):
                    continue
                for oid in ids:
                    confirmed.setdefault(oid, (field, value))
            if not confirmed:
                return None
            witnesses.append(confirmed)
        common = set.intersection(*(set(w) for w in witnesses))
        # The LLM chooses edges. PostgreSQL checks inventory, host filters and the same snapshot before display.
        if not common:
            return None
        for i, (left, dimensions) in enumerate(numeric_slots):
            for right, other_dimensions in numeric_slots[i + 1 :]:
                if dimensions & other_dimensions:
                    common = {oid for oid in common if witnesses[left][oid][0] != witnesses[right][oid][0]}
        if not common:
            return None
        proof = {oid: tuple(dict.fromkeys(w[oid] for w in witnesses)) for oid in common}
        labels = tuple(dict.fromkeys(k for facts in proof.values() for k, _ in facts))
        return PropertyMatch(cid, brand, tuple(sorted(proof)), labels, graph.revision, proof, named_fields=True)


def _bound_keys(text):
    return Counter((dim, amount, op) for _, dim, amount, op in measurements(text_key(text)))


def _unsupported_operator(query):
    words = re.sub(r"\bне (?:менее|более|меньше|больше|ниже|выше)\b", "", text_key(query))
    return bool(re.search(r"[<>≤≥]|(?<!\w)[−-]\d|\b(?:не|без|кроме|вместо|или)\b", words))


def _satisfies(value, bounds):
    numeric = measurement(value)
    if numeric is None:
        return False
    return all(
        numeric[0] == dimension
        and (
            numeric[1] >= amount
            if op == "min"
            else numeric[1] <= amount
            if op == "max"
            else numeric[1] == amount
        )
        for _, dimension, amount, op in bounds
    )
