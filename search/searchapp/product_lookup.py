"""Evidence for purchase queries that name a model or a product line."""

import re

from .normalize import sku_key, tokens


_MODEL = re.compile(r"(?<![\w./+#-])[a-z0-9][a-z0-9_./+#-]{3,94}(?![\w./+#-])")
_CLAUSE = re.compile(r"[;!?]|\.(?=\s|$)")
_REFERENCE = re.compile(
    r"\b(?:для|под|от|к|совместим\w*|замен\w*|аналог\w*|вместо|где|кроме|без|не|"
    r"имеется|имеются|стоит|стоят|установ\w*|использу\w*|на\s+базе)\b"
)
_QUALIFICATION = re.compile(r"\b(?:бел\w*|черн\w*|серебрист\w*|син\w*|красн\w*|цвет\w*|редакци\w*)\b")
_SECONDARY = re.compile(
    r"\b(?:плюс|вдобавок|также|отдельно|добав\w*|дополнительно|и\s+(?:еще\s+)?(?:обычн\w+\s+)?"
    r"(?:кабел\w*|провод\w*|батаре\w*|картридж\w*|модул\w*|кассет\w*|расходник\w*))\b"
)
_PURCHASE_TAIL = re.compile(
    r"(?:[, ]*(?:монитор\w*|экран\w*|ноутбук\w*|видеокарт\w*|сканер\w*|принтер\w*|коммутатор\w*|ибп))?"
    r"(?:[, ]*(?:для\s+(?:смет\w*|закупк\w*|заказ\w*)|в\s+(?:смет\w*|заказ\w*|наличии)|под\s+заказ))?"
    r"(?:[, ]*(?:" + _SECONDARY.pattern + r"|и\s+проверенн\w+\s+модул\w*).*|[ ,:)]*)$"
)
_RELATION_IN_TITLE = re.compile(
    r"\b(?:для|под|совместим\w*\s+с|подходит\s+к|for|compatible\s+with)\s+"
)
_ACCESSORY = re.compile(
    r"\b(?:док[ -]?станц\w*|аксессуар\w*|адаптер\w*|переходник\w*|чехл\w*|чехол\w*|сумк\w*|"
    r"креплени\w*|кронштейн\w*|зарядн\w*|dock\w*|adapter\w*|case|charger\w*)\b"
)
_SPEC_WORDS = frozenset("""usb type hdmi displayport dp ethernet ssd hdd sata nvme ram ddr dimm sodimm ecc
nas san wifi lan wan poe sfp qsfp gpu cpu ups rack atx itx matx bluetooth sim ips va oled qled wqhd
fullhd rj45 vga dvi pppoe ipsec nfs raid gb tb gib inch desktop laptop print scanner monitor switch
printer touchscreen wi fi sfx psu lan wlan led mhz ghz kv gbit mbps inch 1080p 1440p 4k 8k""".split())


_CODE_LABEL = re.compile(r"\b(?:артикул(?:ом)?|sku|код(?:ом)? (?:поставки|модели|производителя))\s*[:№]?\s*"
                         r"([a-z0-9][a-z0-9./+#-]*(?: +[a-z0-9./+#-]+){0,5})\b", re.I)
_PRICE_TAIL = re.compile(r"(?:цена|стоимость|в наличии|сколько стоит)\??$")
_KEEP_MODEL = re.compile(r"\s+без\s+(?:подмены|замены)\s+на\b.*$")
_REPLACEMENT_PREFIX = re.compile(r"^(?:комплект|оборудование) на замену[: ]+")


def embedded_model(conn, query):
    """Use the first identified purchase clause only when the catalog knows the code."""
    codes = set()
    normalized = sku_key(query)
    for name in _CODE_LABEL.finditer(normalized):
        candidate = name[1].strip(" .")
        if (any(c.isdigit() for c in candidate) and not _REFERENCE.search(normalized[:name.start()])
                and not normalized[name.end():].strip(" .,!?")):
            codes.add(candidate)
    for clause in _CLAUSE.split(normalized):
        clause = _KEEP_MODEL.sub("", _REPLACEMENT_PREFIX.sub("", clause.rstrip(" .")))
        clause = _PRICE_TAIL.sub("", clause).rstrip(" ,")
        parts = [m for m in _MODEL.finditer(clause) if any(c.isalpha() for c in m[0]) and any(c.isdigit() for c in m[0])]
        for i, part in enumerate(parts):
            head = clause[:part.start()].strip(" ,:\"«(")
            if (_REFERENCE.search(head) or _QUALIFICATION.search(head) or _SECONDARY.search(head)
                    or len(tokens(head)) > 8 or i):
                continue
            for end in range(i, min(i + 3, len(parts))):
                if end > i and not clause[parts[end - 1].end():parts[end].start()].isspace():
                    break
                tail = clause[parts[end].end():].strip(" .\"»)")
                own_class = re.fullmatch(r"(?:wd )?(?:ж[её]стк\w+ диск\w*|hdd|ssd|материнск\w+ плат\w*|видеокарт\w*)", tail)
                if _PURCHASE_TAIL.fullmatch(tail) or (not head and own_class and (not tail.startswith("wd ") or part[0].startswith("wd"))):
                    code = clause[part.start():parts[end].end()]
                    codes.add(code)
    if not codes:
        return None
    matches = conn.execute("""
        SELECT DISTINCT vendor_code_norm AS code
        FROM catalog_offers WHERE vendor_code_norm=ANY(%s)
        LIMIT 2
    """, (list(codes),)).fetchall()
    return matches[0]["code"] if len(matches) == 1 else None


def owned_title(row):
    return _RELATION_IN_TITLE.split(row["title_norm"], maxsplit=1)[0]


def prefer_product_titles(rows, term):
    if _ACCESSORY.search(term):
        return rows
    independent = [row for row in rows if row["kind"] != "hardware" or not _ACCESSORY.search(row["category"].casefold())]
    return independent or rows


def stated_vendor(conn, subject):
    # Look up whole tokens or ranges, never a substring of a model code.
    words = re.findall(r"[a-z0-9][a-z0-9-]*", subject)
    if not words:
        return None
    names = {word for word in words if len(word) >= 2 and any(c.isalpha() for c in word)}
    names.update(" ".join(words[index:index + width]) for width in (2, 3)
                 for index in range(len(words) - width + 1))
    rows = conn.execute("""
        SELECT candidate.name FROM unnest(%s::text[]) AS candidate(name)
        WHERE EXISTS (SELECT 1 FROM catalog_offers WHERE lower(vendor)=candidate.name)
        ORDER BY length(candidate.name) DESC, candidate.name
    """, (list(names),)).fetchall()
    matches = [row["name"] for row in rows if re.search(rf"(?<![\w-]){re.escape(row['name'])}(?![\w-])", subject)]
    return matches[0] if matches and all(name in matches[0].split() for name in matches[1:]) else None


def title_words(subject, vendors):
    brand = {word for vendor in (vendors or ()) for word in tokens(vendor)}
    return list(dict.fromkeys(word for word in tokens(subject)
                              if len(word) >= 3 and word.isascii() and not word.isdigit()
                              and word not in brand and word not in _SPEC_WORDS
                              and not re.fullmatch(r"(?:g?ddr|sata|usb|wifi|poe|lga|am|pcie)\d+", word)))
