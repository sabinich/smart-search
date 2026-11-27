#!/usr/bin/env python3
"""Convert a complete UTF-8 CSV or JSONL catalog to the Softline importer's YML.

Each offer requires offer_id, title, url, category_id, kind, available and
currency. Keep IDs as strings (including in JSONL) and reuse them across
imports. Category IDs and group IDs use 1–64 letters, digits, "_" or "-".
Offer IDs may also contain "." and use up to 256 characters.

Declare a category with record_type=category, category_id, category_name and
optional category_parent_id, or supply the same metadata inline on an offer.
record_type defaults to offer. Category references and parents may come later.

kind is software or hardware. available is a JSON boolean or CSV true/false.
price accepts a plain nonnegative decimal. Blank, null and zero mean quote.
currency is a three-letter uppercase code. The importer maps RUR to RUB.
Optional offer fields are vendor, vendor_code, group_id, image_url, description,
attributes and attribute_units. Each attribute maps to an array of strings.
Units map to an array of strings or nulls parallel to the attribute values.
Use JSON in the CSV attributes and attribute_units cells. Use LF or CRLF.
The default limits are 512 MiB each for received bytes, expanded input and
YML, and 1 MiB per input record, including multiline CSV records. The adapter
accepts at most 10,000 categories and 1,000,000 distinct offers.

Examples

  python3 scripts/catalog_formats.py --format csv offers.csv.gz catalog.yml
  python3 scripts/catalog_formats.py --format jsonl - catalog.yml < offers.jsonl
  python3 scripts/catalog_formats.py --example csv > offers.csv
  python3 scripts/catalog_formats.py --example jsonl > offers.jsonl

For HTTPS, pass the binary response body/staged input from the HTTPS downloader
to convert(source, output, input_format="csv" or "jsonl"). It accepts raw gzip
by magic or UTF-8 input already decompressed by the downloader. Apply the
downloader's transport checks before publishing the resulting complete YML.
"""

import argparse
from contextlib import nullcontext
import csv
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, InvalidOperation
import gzip
import io
import json
from pathlib import Path
import re
import sys
import tempfile
from typing import BinaryIO
import unicodedata
from urllib.parse import urlsplit
from xml.etree import ElementTree as XML
import zlib


DEFAULT_BYTES = 512 * 1024 * 1024
MAX_LINE_BYTES = 1024 * 1024
MAX_CATEGORIES = 10000
MAX_OFFERS = 1000000
MAX_CATEGORY_DEPTH = 64
_CATEGORY_FIELDS = {"category_id", "category_name", "category_parent_id"}
_OFFER_FIELDS = {
    "offer_id", "title", "url", "kind", "available", "price", "currency", "vendor",
    "vendor_code", "group_id", "attributes", "attribute_units", "image_url", "description",
}
_FIELDS = _CATEGORY_FIELDS | _OFFER_FIELDS | {"record_type"}
_ID = re.compile(r"[a-zA-Z0-9_-]{1,64}")
_OFFER_ID = re.compile(r"[a-zA-Z0-9_.-]{1,256}")
_XML_INVALID = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")
_URL_INVALID = re.compile(r"[\x00-\x20\x7f\\]|\s")
_PRODUCT_TYPE = "Тип продукта"
_KINDS = {"software": "софт", "hardware": "электроника"}
_STORE = "store.softline.ru"
_IMAGE_HOSTS = {_STORE, "img.softline.com"}


class FormatError(ValueError):
    """The input cannot be represented as a valid catalog under this contract."""


@dataclass(frozen=True)
class ConversionResult:
    offers: int
    categories: int
    xml_bytes: int


class _WireInput(io.RawIOBase):
    def __init__(self, source, limit):
        self.source = source
        self.remaining = limit

    def readable(self):
        return True

    def readinto(self, buffer):
        count = min(len(buffer), self.remaining + 1)
        if not count:
            return 0
        block = self.source.read(count)
        # BufferedReader.peek may fill once. Handle a short first transport read.
        if len(block) == 1 and count > 1:
            block += self.source.read(1)
        if len(block) > self.remaining:
            raise FormatError("wire size limit exceeded")
        self.remaining -= len(block)
        buffer[:len(block)] = block
        return len(block)


class _Lines:
    def __init__(self, source, max_input_bytes, max_line_bytes):
        self.source = source
        self.remaining = max_input_bytes
        self.max_line_bytes = max_line_bytes
        self.record_bytes = 0
        self.number = 0

    def __iter__(self):
        return self

    def __next__(self):
        raw = self.source.readline(min(self.remaining, self.max_line_bytes - self.record_bytes) + 1)
        if not raw:
            raise StopIteration
        self.remaining -= len(raw)
        self.record_bytes += len(raw)
        self.number += 1
        if self.remaining < 0:
            raise FormatError(f"line {self.number}: expanded input size limit exceeded")
        if self.record_bytes > self.max_line_bytes:
            raise FormatError(f"line {self.number}: line or record size limit exceeded")
        try:
            return raw.decode("utf-8-sig" if self.number == 1 else "utf-8")
        except UnicodeDecodeError:
            raise FormatError(f"line {self.number}: expected valid UTF-8") from None


def _object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise FormatError("duplicate JSON key")
        result[key] = value
    return result


def _nonfinite(_value):
    raise FormatError("nonfinite JSON number")


def _json(text):
    try:
        return json.loads(text, object_pairs_hook=_object, parse_float=Decimal, parse_constant=_nonfinite)
    except FormatError:
        raise
    except (json.JSONDecodeError, RecursionError):
        raise FormatError("invalid JSON") from None
    except (ValueError, InvalidOperation):
        raise FormatError("invalid JSON number") from None


def _known_fields(fields):
    unknown = set(fields) - _FIELDS
    if unknown:
        name = min(unknown)
        raise FormatError(f"unknown field {name[:80]!r}")


def _records(lines, input_format):
    if input_format == "jsonl":
        for line in lines:
            lines.record_bytes = 0
            if line.strip():
                yield lines.number, line
        return
    reader = csv.reader(lines, strict=True)
    header = None
    try:
        for fields in reader:
            lines.record_bytes = 0
            if not fields:
                continue
            if header is None:
                header = fields
                if len(header) != len(set(header)):
                    raise FormatError("duplicate CSV header")
                _known_fields(header)
                continue
            if len(fields) != len(header):
                raise FormatError("CSV column count differs from header")
            yield lines.number, dict(zip(header, fields, strict=True))
    except csv.Error:
        raise FormatError(f"line {lines.number}: invalid CSV or CSV field limit exceeded") from None
    except FormatError as error:
        if str(error).startswith("line "):
            raise
        raise FormatError(f"line {lines.number}: {error}") from None


def _text(value, field, *, required=False, maximum=65536):
    if value is None or value == "":
        if required:
            raise FormatError(f"{field} is required")
        return None
    if not isinstance(value, str) or len(value) > maximum or _XML_INVALID.search(value):
        raise FormatError(f"{field} must be XML-compatible text within {maximum} characters")
    if required and not any(not char.isspace() and not unicodedata.category(char).startswith("C") for char in value):
        raise FormatError(f"{field} is required")
    return value


def _id(row, field, *, required=False):
    value = _text(row.get(field), field, required=required, maximum=256)
    pattern = _OFFER_ID if field == "offer_id" else _ID
    if value is not None and not pattern.fullmatch(value):
        raise FormatError(f"invalid {field}")
    return value


def _url(row, field, *, required=False):
    value = _text(row.get(field), field, required=required, maximum=8192)
    if value is None:
        return None
    hosts = {_STORE} if field == "url" else _IMAGE_HOSTS
    try:
        parts = urlsplit(value)
        if (parts.scheme == "https" and parts.hostname in hosts and parts.username is None
                and parts.password is None and parts.port in (None, 443)
                and not _URL_INVALID.search(value)):
            return value
    except ValueError:
        pass
    raise FormatError(f"invalid {field}: expected an allowed HTTPS shop URL")


def _price(value):
    if value is None or value == "":
        return None
    if isinstance(value, str) or type(value) in (Decimal, int):
        value = str(value)
        if re.fullmatch(r"[0-9]{1,16}(?:\.[0-9]{1,8})?", value):
            return value
    raise FormatError("price must be a nonnegative decimal with up to 16 integer and 8 fractional digits")


def _parameters(row, kind):
    attrs = row.get("attributes")
    units = row.get("attribute_units")
    attrs = {} if attrs is None or attrs == "" else attrs
    units = {} if units is None or units == "" else units
    if not isinstance(attrs, dict) or not isinstance(units, dict):
        raise FormatError("attributes and attribute_units must be JSON objects")
    if attrs.get(_PRODUCT_TYPE, [_KINDS[kind]]) != [_KINDS[kind]]:
        raise FormatError("Тип продукта conflicts with kind")
    attrs = {_PRODUCT_TYPE: [_KINDS[kind]], **attrs}
    if units.keys() - attrs.keys():
        raise FormatError("attribute_units refers to an undeclared attribute")
    params = []
    for name, values in attrs.items():
        _text(name, "attribute name", required=True, maximum=256)
        if not isinstance(values, list) or not values:
            raise FormatError("attribute values must be nonempty arrays of strings")
        if len(params) + len(values) > 1024:
            raise FormatError("too many attribute values")
        parallel = units.get(name, [None] * len(values))
        if not isinstance(parallel, list) or len(parallel) != len(values):
            raise FormatError("attribute_units must be parallel to attribute values")
        for value, unit in zip(values, parallel, strict=True):
            _text(value, "attribute value", required=True)
            if unit is not None:
                _text(unit, "attribute unit", required=True, maximum=128)
            params.append((name, value, unit))
    return params


def _encoded(element):
    # Preserve CR in text (an XML parser otherwise normalizes it to LF).
    return XML.tostring(element, encoding="utf-8").replace(b"\r", b"&#13;") + b"\n"


def _offer(row, category, input_format):
    offer_id = _id(row, "offer_id", required=True)
    kind = _text(row.get("kind"), "kind", required=True)
    if kind not in _KINDS:
        raise FormatError("kind must be software or hardware")
    available = row.get("available")
    if input_format == "csv":
        available = {"true": True, "false": False}.get(available)
    if type(available) is not bool:
        raise FormatError("available must be true or false")
    currency = _text(row.get("currency"), "currency", required=True)
    if not re.fullmatch(r"[A-Z]{3}", currency):
        raise FormatError("currency must be a three-letter uppercase code")
    attrs = {"id": offer_id, "available": "true" if available else "false"}
    if family := _id(row, "group_id"):
        attrs["group_id"] = family
    element = XML.Element("offer", attrs)
    for tag, value in (
        ("url", _url(row, "url", required=True)), ("price", _price(row.get("price"))),
        ("currencyId", currency), ("categoryId", category), ("picture", _url(row, "image_url")),
        ("name", _text(row.get("title"), "title", required=True, maximum=1024)),
        ("vendor", _text(row.get("vendor"), "vendor", maximum=256)),
        ("vendorCode", _text(row.get("vendor_code"), "vendor_code", maximum=256)),
        ("description", _text(row.get("description"), "description", maximum=262144)),
    ):
        if value is not None:
            XML.SubElement(element, tag).text = value
    for name, value, unit in _parameters(row, kind):
        param = XML.SubElement(element, "param", {"name": name})
        if unit is not None:
            param.set("unit", unit)
        param.text = value
    return offer_id, _encoded(element)


def _check_categories(categories, used):
    if used - categories.keys():
        raise FormatError("offer references an undeclared category")
    for category in categories:
        path = set()
        while category is not None:
            if category not in categories:
                raise FormatError("missing category parent")
            if category in path:
                raise FormatError("cyclic category hierarchy")
            path.add(category)
            if len(path) > MAX_CATEGORY_DEPTH:
                raise FormatError("category hierarchy is too deep")
            _, category = categories[category]


def _prefix(date):
    timestamp = b""
    if date is not None:
        if not isinstance(date, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}[ T][0-9]{2}:[0-9]{2}(?::[0-9]{2})?", date):
            raise FormatError("date must be an ISO local datetime without timezone")
        try:
            datetime.fromisoformat(date)
        except ValueError:
            raise FormatError("invalid catalog date") from None
        timestamp = b' date="' + date.encode("ascii") + b'"'
    return (b'<?xml version="1.0" encoding="UTF-8"?>\n<yml_catalog' + timestamp + b'>\n<shop>\n'
            b'<name>store.softline.ru</name><company>store.softline.ru</company>'
            b'<url>https://store.softline.ru</url>\n<categories>\n')


def _stage(lines, input_format, offers, max_xml_bytes):
    categories, used, identities = {}, set(), set()
    content_size = 0
    for number, value in _records(lines, input_format):
        try:
            row = _json(value) if input_format == "jsonl" else value
            if not isinstance(row, dict):
                raise FormatError("JSONL record must be an object")
            _known_fields(row)
            record_type = _text(row.get("record_type"), "record_type") or "offer"
            if record_type not in {"category", "offer"}:
                raise FormatError("record_type must be offer or category")
            category = _id(row, "category_id", required=True)
            name = _text(row.get("category_name"), "category_name", required=record_type == "category", maximum=1024)
            parent = _id(row, "category_parent_id")
            if name is None and parent is not None:
                raise FormatError("category_parent_id requires category_name")
            if name is not None:
                metadata = (name, parent)
                if categories.setdefault(category, metadata) != metadata:
                    raise FormatError("conflicting category declarations")
                if len(categories) > MAX_CATEGORIES:
                    raise FormatError("too many categories")
            if record_type == "category":
                if any(row.get(key) is not None and row[key] != "" for key in _OFFER_FIELDS):
                    raise FormatError("category record contains offer fields")
                continue
            if input_format == "csv":
                for key in ("attributes", "attribute_units"):
                    if row.get(key):
                        row[key] = _json(row[key])
            identity, xml = _offer(row, category, input_format)
            if identity in identities:
                raise FormatError("duplicate offer ID")
            identities.add(identity)
            if len(identities) > MAX_OFFERS:
                raise FormatError("too many offers")
            used.add(category)
            content_size += len(xml)
            if content_size > max_xml_bytes:
                raise FormatError("YML size limit exceeded")
            offers.write(xml)
        except FormatError as error:
            raise FormatError(f"line {number}: {error}") from None
    if not identities:
        raise FormatError("catalog contains no offers")
    _check_categories(categories, used)
    return categories, len(identities), content_size


def convert(source: BinaryIO, output: BinaryIO, *, input_format: str, max_wire_bytes=DEFAULT_BYTES,
            max_input_bytes=DEFAULT_BYTES, max_line_bytes=MAX_LINE_BYTES, max_xml_bytes=DEFAULT_BYTES,
            date: str | None = None, work_dir: str | Path | None = None) -> ConversionResult:
    """Read a blocking binary stream and write validated YML without closing either stream.

    Limits cover the received stream, expanded input, each logical record and
    generated YML. Offers are staged to a temporary file in work_dir (or the
    system temporary directory) so categories can precede them in the YML.
    """
    if input_format not in {"csv", "jsonl"}:
        raise FormatError("input_format must be csv or jsonl")
    for name, value, maximum in (
        ("max_wire_bytes", max_wire_bytes, 4 * DEFAULT_BYTES), ("max_input_bytes", max_input_bytes, 4 * DEFAULT_BYTES),
        ("max_line_bytes", max_line_bytes, 8 * MAX_LINE_BYTES), ("max_xml_bytes", max_xml_bytes, 4 * DEFAULT_BYTES),
    ):
        if type(value) is not int or not 1 <= value <= maximum:
            raise FormatError(f"{name} must be an integer between 1 and {maximum}")
    header = _prefix(date)
    separator = b"</categories>\n<offers>\n"
    footer = b"</offers>\n</shop>\n</yml_catalog>\n"
    with tempfile.TemporaryFile(dir=work_dir) as offers, io.BufferedReader(_WireInput(source, max_wire_bytes)) as wire:
        compressed = wire.peek(2)[:2] == b"\x1f\x8b"
        try:
            with (gzip.GzipFile(fileobj=wire, mode="rb") if compressed else nullcontext(wire)) as text:
                categories, count, offer_bytes = _stage(_Lines(text, max_input_bytes, max_line_bytes), input_format,
                                                         offers, max_xml_bytes)
        except (gzip.BadGzipFile, EOFError, zlib.error):
            raise FormatError("invalid or truncated gzip input") from None
        category_xml = []
        for identity, (name, parent) in sorted(categories.items()):
            attrs = {"id": identity}
            if parent is not None:
                attrs["parentId"] = parent
            element = XML.Element("category", attrs)
            element.text = name
            category_xml.append(_encoded(element))
        xml_bytes = len(header) + sum(map(len, category_xml)) + len(separator) + offer_bytes + len(footer)
        if xml_bytes > max_xml_bytes:
            raise FormatError("YML size limit exceeded")
        for block in (header, *category_xml, separator):
            output.write(block)
        offers.seek(0)
        while block := offers.read(128 * 1024):
            output.write(block)
        output.write(footer)
    return ConversionResult(count, len(categories), xml_bytes)


def _example(input_format):
    rows = [
        {"record_type": "category", "category_id": "01", "category_name": "ПО"},
        {"offer_id": "0001", "title": "Программа & редактор", "url": "https://store.softline.ru/demo/",
         "category_id": "01", "kind": "software", "available": True, "price": "4900.00", "currency": "RUB",
         "vendor": "Пример", "vendor_code": "DEMO-1", "group_id": "010",
         "attributes": {"Срок действия": ["12 мес."]}, "attribute_units": {},
         "image_url": "https://img.softline.com/demo.jpg", "description": "<p>Лицензия на год.</p>"},
    ]
    stream = io.StringIO(newline="")
    if input_format == "csv":
        fields = list(dict.fromkeys(key for row in rows for key in row))
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        for row in rows:
            writer.writerow({key: json.dumps(value, ensure_ascii=False) if isinstance(value, (bool, dict)) else value
                             for key, value in row.items()})
    else:
        for row in rows:
            stream.write(json.dumps(row, ensure_ascii=False) + "\n")
    return stream.getvalue().encode("utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--format", choices=["csv", "jsonl"], dest="input_format")
    action.add_argument("--example", choices=["csv", "jsonl"])
    parser.add_argument("source", nargs="?", help="local input file or - for stdin")
    parser.add_argument("output", nargs="?", help="YML output file or - for stdout")
    parser.add_argument("--date", help='snapshot date in YML form, e.g. "2026-11-27 07:20"')
    for name, default in (("wire", DEFAULT_BYTES), ("input", DEFAULT_BYTES), ("line", MAX_LINE_BYTES),
                          ("xml", DEFAULT_BYTES)):
        parser.add_argument(f"--max-{name}-bytes", type=int, default=default,
                            help=f"maximum {name} bytes, default {default}")
    args = parser.parse_args()
    if args.example:
        if args.source is not None or args.output is not None:
            parser.error("--example writes to stdout and takes no paths")
        sys.stdout.buffer.write(_example(args.example))
        return
    if args.source is None or args.output is None:
        parser.error("source and output are required")
    if args.source != "-" and args.output != "-" and Path(args.source).resolve() == Path(args.output).resolve():
        parser.error("source and output must be different files")
    options = {key: value for key, value in vars(args).items() if key.startswith("max_")}
    options.update(date=args.date, input_format=args.input_format)
    temporary = None
    try:
        with (nullcontext(sys.stdin.buffer) if args.source == "-" else open(args.source, "rb")) as source:
            if args.output == "-":
                convert(source, sys.stdout.buffer, **options)
            else:
                target = Path(args.output)
                with tempfile.NamedTemporaryFile(dir=target.parent, prefix=".catalog-", delete=False) as stream:
                    temporary = Path(stream.name)
                    convert(source, stream, work_dir=target.parent, **options)
                temporary.replace(target)
    except (OSError, FormatError) as error:
        detail = str(error) if isinstance(error, FormatError) else "could not read or write the catalog"
        parser.exit(1, f"catalog_formats: {detail}\n")
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
