"""Select a cable by its two interfaces and the length declared on the offer."""
from dataclasses import dataclass
from decimal import Decimal
import re

from .normalize import SPOKEN_NUMBERS, text_key
from .offers import ELIGIBLE, OFFER_COLUMNS

_CONNECTORS = {"hdmi": "HDMI", "displayport": "DisplayPort", "dvi": "DVI", "vga": "VGA",
               "usb-c": "USB-C", "usb-a": "USB-A", "rj-45": "RJ-45", "sata": "SATA"}
_CONNECTOR = "|".join(_CONNECTORS)
_NUMBER = r"\d{1,4}(?:[.,]\d{1,3})?|" + "|".join(sorted(SPOKEN_NUMBERS, key=len, reverse=True))
_REQUEST = re.compile(
    rf"(?:(?:нужен|ищу|покажите|купить)\s+)?(?:кабель|шнур)\s+({_CONNECTOR})"
    rf"(?:\s*(?:[-–—/]|на)\s*({_CONNECTOR}))?\s*[,]?\s+(?:длин(?:ой|а)\s+)?"
    rf"({_NUMBER})\s*(мм|см|сантиметр[а-я]*|миллиметр[а-я]*|метр[а-я]*|м)\.?",
)


@dataclass(frozen=True)
class CableSelection:
    input_name: str
    output_name: str
    length_mm: Decimal

    @property
    def label(self):
        return f"{self.input_name} → {self.output_name}, {format(self.length_mm / 1000, 'f')} м"

    @classmethod
    def match(cls, query):
        match = _REQUEST.fullmatch(text_key(query).strip(" !?"))
        if not match:
            return None
        first, second, number, unit = match.groups()
        multiplier = 10 if unit == "см" or unit.startswith("сантиметр") else (
            1 if unit == "мм" or unit.startswith("миллиметр") else 1000)
        length = Decimal(str(SPOKEN_NUMBERS.get(number, number)).replace(",", ".")) * multiplier
        return cls(_CONNECTORS[first], _CONNECTORS[second or first], length) if length else None

    def rows(self, conn, params):
        return conn.execute(f"""
            SELECT DISTINCT ON (o.doc_key) {OFFER_COLUMNS}
            FROM catalog_categories c JOIN catalog_offers o USING (category_id)
            WHERE o.kind='hardware' AND c.name ~* 'кабел|шнур|патч-корд' AND {ELIGIBLE}
              AND o.attributes->'Входной интерфейс' @> jsonb_build_array(%(first)s::text)
              AND o.attributes->'Выходной интерфейс' @> jsonb_build_array(%(second)s::text)
              AND jsonb_array_length(o.attributes->'Длина кабеля')=1
              AND jsonb_array_length(o.attribute_units->'Длина кабеля')=1
              AND CASE WHEN o.attributes->'Длина кабеля'->>0 ~ '^[0-9]{{1,8}}([.,][0-9]{{1,4}})?$'
                       THEN replace(o.attributes->'Длина кабеля'->>0, ',', '.')::numeric END
                    * CASE lower(o.attribute_units->'Длина кабеля'->>0)
                        WHEN 'мм' THEN 1 WHEN 'см' THEN 10 WHEN 'м' THEN 1000 END = %(mm)s
            ORDER BY o.doc_key, o.price, o.offer_id LIMIT %(cap)s
        """, {**params, "first": self.input_name, "second": self.output_name, "mm": self.length_mm}).fetchall()
