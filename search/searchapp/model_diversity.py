"""Choose different product lines first among already eligible inventory offers."""

from functools import lru_cache
import re


@lru_cache(maxsize=12000)
def _signature(title, vendor, code):
    name = title.partition(vendor)[2] if vendor and vendor in title else title
    name = re.split(r"[,;(]|\b(?:цвет|цвета|черный|белый|silver|white|black)\b", name)[0]
    name = re.sub(r"\b\d{6,}\b|\b\d+(?:[.,]\d+)?\s*(?:gb|гб|вт|квт|ва|ква|кг)\b", "", name)
    # Option/package codes often share a leading catalog model. Cap input length
    # so long descriptions or part numbers cannot dominate the similarity.
    name = re.sub(r"\s+", " ", name).strip()[:72]
    series = re.match(r"[a-zа-я]{2,}", code or "")
    return {name[i : i + 3] for i in range(max(0, len(name) - 2))}, series[0] if series else ""


def diversify(rows):
    if len(rows) < 4:
        return rows
    signatures = [
        _signature(r["title_norm"], (r.get("vendor") or "").casefold(), r.get("model_identity")) for r in rows
    ]
    selected = [0]
    remaining = list(range(1, len(rows)))

    def similarity(left, right):
        a, sa = signatures[left]
        b, sb = signatures[right]
        return len(a & b) / max(1, len(a | b)) + (0.20 if sa and sa == sb else 0)

    while remaining and len(selected) < 4:
        next_index = min(remaining, key=lambda i: max(similarity(i, j) for j in selected))
        selected.append(next_index)
        remaining.remove(next_index)
    return [rows[i] for i in selected + remaining]


_GENERIC_CODE = re.compile(r"(?<![\w-])([a-z]{2,6}-[a-z]{2,10})\s*$")


def model_code_for_generic_title(row):
    """Split otherwise identical titles only on a manufacturer part number extending the title."""
    code = row.get("model_identity") or ""
    title = row.get("title_norm") or ""
    ending = _GENERIC_CODE.search(title)
    if ending and re.fullmatch(re.escape(ending[1]) + r"-?\d[a-z0-9.#+/-]{2,35}", code):
        return code
    return None
