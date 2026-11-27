"""Separate product text from checkout instructions and quantity tiers in seller copy."""

import re

from lxml import etree, html

from .normalize import text_key, visible_text

_NON_PRODUCT_HEADINGS = {
    "отзывы",
    "отзывы покупателей",
    "отзывы о товаре",
    "как купить",
    "как заказать",
    "как оформить заказ",
    "оформление заказа",
    "доставка и оплата",
    "оплата и доставка",
    "способы оплаты",
    "условия доставки",
}
_PRODUCT_HEADINGS = {
    "описание",
    "описание продукта",
    "характеристики",
    "совместимость",
    "лицензирование",
    "условия лицензирования",
    "комплектация",
    "особенности",
    "системные требования",
}
_TIER = re.compile(
    r"\bминимальная покупка\s*:\s*(?:от\s+)?(\d{1,19})(?:\s*(?:до|[-–—])\s*(\d{1,19}))?\s*шт\.?\b\.?", re.I
)
_INLINE_CHECKOUT = re.compile(
    r"(?:^|(?<=[.!?]))\s*(?:оплата после согласования условий заказа|"
    r"для оформления заказа (?:нажмите|перейдите|добавьте)\b[^.!?]{0,180}|"
    r"сделайте заказ и наш специалист\b[^.!?]{0,260}|позиция может продаваться комплектом,\s*уточняйте при заказе|"
    r"нажмите (?:на )?кнопку [«\"](?:купить|в корзину)[»\"][^.!?]{0,100})[.!?]?",
    re.I,
)
_BLOCKS = frozenset({"p", "li", "div", "br", "tr", "section", "h1", "h2", "h3", "h4", "h5", "h6"})


def _html_text(value, excluded):
    root = html.fragment_fromstring(
        value, create_parent="div", parser=html.HTMLParser(no_network=True, recover=True)
    )
    for node in root.xpath(".//script|.//style|.//noscript|.//template"):
        node.drop_tree()
    for node in root.xpath(".//*[@data-tab or @id]"):
        if node.get("data-tab", "").casefold() in {
            "delivery",
            "payment",
            "how-to-buy",
            "how_to_buy",
            "reviews",
        } or node.get("id", "").casefold() in {"delivery-block", "payment-block", "how-to-buy", "reviews-block"}:
            if node.getparent() is not None:
                excluded.add(node.get("data-tab") or node.get("id"))
                node.drop_tree()
    for heading in root.xpath(".//h1|.//h2|.//h3|.//h4|.//h5|.//h6"):
        label = text_key(heading.text_content()).rstrip(":")
        if label not in _NON_PRODUCT_HEADINGS or heading.getparent() is None:
            continue
        excluded.add(label)
        for sibling in list(heading.itersiblings()):
            if (
                isinstance(sibling.tag, str)
                and re.fullmatch(r"h[1-6]", sibling.tag)
                and sibling.tag <= heading.tag
            ):
                break
            sibling.tail = None
            sibling.drop_tree()
        # In lxml the text immediately after a heading is its tail, even without a paragraph.
        heading.tail = None
        heading.drop_tree()
    for node in root.iterdescendants():
        if node.tag in _BLOCKS:
            node.text = "\n" + (node.text or "")
            node.tail = "\n" + (node.tail or "")
    return root.text_content()


def split_description(raw):
    if not raw:
        return "", {}
    text = str(raw)
    sections = set()
    if re.search(r"<(?:/?[A-Za-z][\w:-]*\b|!--)", text):
        try:
            text = _html_text(text, sections)
        except (ValueError, etree.ParserError):
            # Keep ordinary text even if the merchant supplied a malformed fragment.
            text = re.sub(r"</?[A-Za-z][^<>]*>", " ", text)
    tiers = []

    def tier(match):
        quantity = {"min": int(match[1]), "unit": "шт."}
        if match[2]:
            quantity["max"] = int(match[2])
        if quantity not in tiers:
            tiers.append(quantity)
        return ""

    text = _TIER.sub(tier, text)
    kept = []
    in_excluded_section = False
    for line in text.splitlines():
        label = text_key(line).rstrip(":")
        if label in _NON_PRODUCT_HEADINGS:
            sections.add(label)
            in_excluded_section = True
        elif label in _PRODUCT_HEADINGS:
            in_excluded_section = False
        elif not in_excluded_section:
            kept.append(_INLINE_CHECKOUT.sub(" ", line))
    product = visible_text(" ".join(kept))
    product = re.sub(r"(?:\s*[•·]\s*){2,}", " • ", product).strip(" •·")
    metadata = {}
    if tiers:
        metadata["quantity_tiers"] = tiers
    if sections:
        metadata["excluded_sections"] = sorted(sections)
    return product[:4000], metadata
