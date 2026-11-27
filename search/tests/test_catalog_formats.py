import csv
from decimal import Decimal
from email.message import Message
import gzip
import io
import json
from pathlib import Path
import subprocess
import sys
from xml.etree import ElementTree

import pytest

from scripts import catalog_formats
from scripts.refresh_catalog_feed import config_for, stage, unpack_xml
from searchapp.feed import read_feed


CATEGORY = {"record_type": "category", "category_id": "001", "category_name": "Каталог и ПО"}
OFFER = {
    "offer_id": "0009", "title": "Назначение & тест", "url": "https://store.softline.ru/demo/?a=1&b=2",
    "category_id": "002", "category_name": "ПО <тест>", "category_parent_id": "001",
    "kind": "software", "available": True, "price": "1570.25", "currency": "RUR",
    "vendor": "Производитель", "vendor_code": "T-0009", "group_id": "0007",
    "attributes": {"Срок действия": ["12 мес."], "Длина кабеля": ["1", "2"], "Платформа": ["Windows"]},
    "attribute_units": {"Длина кабеля": ["м", "см"]},
    "image_url": "https://img.softline.com/demo.jpg",
    "description": "<p>Подходит для теста &amp; показа.</p><p>Цены указаны при покупке от 1 до 24 шт.</p>",
}


def source_bytes(records, input_format):
    if input_format == "jsonl":
        return ("\n".join(json.dumps(row, ensure_ascii=False) for row in records) + "\n").encode("utf-8")
    text = io.StringIO(newline="")
    fields = list(dict.fromkeys(key for row in records for key in row))
    writer = csv.DictWriter(text, fieldnames=fields)
    writer.writeheader()
    for row in records:
        writer.writerow({key: json.dumps(value, ensure_ascii=False) if isinstance(value, (bool, dict)) else value
                         for key, value in row.items()})
    return text.getvalue().encode("utf-8")


class NonSeekable:
    def __init__(self, data):
        self.source = io.BytesIO(data)

    def read(self, size):
        assert size > 0
        return self.source.read(min(size, 1 if self.source.tell() == 0 else 31))


def convert(payload, input_format="jsonl", **limits):
    output = io.BytesIO()
    result = catalog_formats.convert(NonSeekable(payload), output, input_format=input_format, **limits)
    return result, output.getvalue()


@pytest.mark.parametrize("input_format", ["csv", "jsonl"])
@pytest.mark.parametrize("compressed", [False, True])
def test_current_yml_parser_round_trip(input_format, compressed):
    second = {
        "offer_id": "0008", "title": "Проводная мышь", "url": "https://store.softline.ru/mouse/",
        "category_id": "003", "category_name": "Мыши", "category_parent_id": "001",
        "kind": "hardware", "available": False, "price": 0, "currency": "RUB",
    }
    data = b"\xef\xbb\xbf" + source_bytes([OFFER, second, CATEGORY], input_format)
    payload = gzip.compress(data) if compressed else data
    stats, xml = convert(payload, input_format, date="2026-11-27 07:20")
    feed = read_feed(io.BytesIO(xml))
    assert feed.timestamp == "2026-11-27 07:20"
    assert feed.categories["002"].path == ("Каталог и ПО", "ПО <тест>")
    assert feed.categories["003"].parent_id == "001"
    software, hardware = list(feed.offers)
    assert (software.offer_id, software.doc_key, software.family_id) == ("0009", "family:0007", "0007")
    assert (software.kind, software.available, software.price, software.currency) == ("software", True, Decimal("1570.25"), "RUB")
    assert software.url == OFFER["url"] and software.image_url == OFFER["image_url"]
    assert (software.title, software.vendor, software.vendor_code) == ("Назначение & тест", "Производитель", "T-0009")
    assert (software.duration, software.platform) == ("12 мес.", "windows")
    assert software.attribute_units["Длина кабеля"] == ["м", "см"]
    assert (software.raw_attributes or software.attributes)["Длина кабеля"] == ["1", "2"]
    assert "Подходит для теста & показа." in software.description
    assert (hardware.offer_id, hardware.doc_key, hardware.kind, hardware.available, hardware.price) == (
        "0008", "offer:0008", "hardware", False, None)
    assert stats.offers == 2 and stats.categories == 3 and stats.xml_bytes == len(xml)
    assert convert(payload, input_format, date="2026-11-27 07:20")[1] == xml


def test_yml_passes_host_validation_and_both_formats_produce_the_same_bytes():
    _, jsonl = convert(source_bytes([CATEGORY, OFFER], "jsonl"))
    _, csv_xml = convert(source_bytes([CATEGORY, OFFER], "csv"), "csv")
    assert jsonl == csv_xml
    validated = io.BytesIO()
    unpack_xml(io.BufferedReader(io.BytesIO(jsonl)), validated, len(jsonl), gzip_required=False)
    assert validated.getvalue() == jsonl
    assert next(read_feed(io.BytesIO(validated.getvalue())).offers).offer_id == "0009"


def test_csv_quoted_multiline_description_and_reference_to_declared_category():
    offer = {**OFFER, "description": '<p>первая, "строка"</p>\r\n<p>вторая</p>'}
    declaration = {"record_type": "category", "category_id": "002", "category_name": "ПО <тест>", "category_parent_id": "001"}
    for name in ("category_name", "category_parent_id"):
        del offer[name]
    _, xml = convert(source_bytes([CATEGORY, declaration, offer], "csv"), "csv")
    assert ElementTree.fromstring(xml).findtext("./shop/offers/offer/description") == offer["description"]
    assert next(read_feed(io.BytesIO(xml)).offers).description == 'первая, "строка" вторая'


@pytest.mark.parametrize(("change", "message"), [
    ({"unknown_field": None}, "unknown field"),
    ({"offer_id": 9}, "offer_id"),
    ({"kind": "unknown"}, "kind"),
    ({"title": "\u200b"}, "title"),
    ({"url": "https://store.softline.ru/a\\b"}, "url"),
    ({"available": 1}, "available"),
    ({"price": "-1"}, "price"),
    ({"price": "1e9000000"}, "price"),
    ({"currency": "rub"}, "currency"),
    ({"url": "https://store.softline.ru@other.example/p"}, "url"),
    ({"url": "http://store.softline.ru/p"}, "url"),
    ({"url": "https://img.softline.com/p"}, "url"),
    ({"image_url": "https://store.softline.ru:444/p"}, "image_url"),
    ({"description": "invalid\0"}, "description"),
    ({"attributes": {"Тип продукта": ["электроника"]}, "attribute_units": {}}, "Тип продукта"),
    ({"attribute_units": {"Длина кабеля": ["м"]}}, "attribute_units"),
    ({"attribute_units": {"Несуществующий": ["м"]}}, "attribute_units"),
])
def test_invalid_record_fails_before_any_output(change, message):
    output = io.BytesIO()
    with pytest.raises(catalog_formats.FormatError, match=message):
        catalog_formats.convert(io.BytesIO(source_bytes([CATEGORY, {**OFFER, **change}], "jsonl")),
                                output, input_format="jsonl")
    assert output.getvalue() == b""


@pytest.mark.parametrize(("records", "message"), [
    ([OFFER, CATEGORY, OFFER], "duplicate offer ID"),
    ([OFFER], "missing category parent"),
    ([{**OFFER, "category_name": None, "category_parent_id": None}, CATEGORY], "undeclared category"),
    ([OFFER, CATEGORY, {**CATEGORY, "category_name": "Different"}], "conflicting category"),
    ([OFFER, {**CATEGORY, "category_parent_id": "002"}], "cyclic category"),
    ([CATEGORY], "contains no offers"),
])
def test_rejects_invalid_whole_catalog(records, message):
    with pytest.raises(catalog_formats.FormatError, match=message):
        convert(source_bytes(records, "jsonl"))


@pytest.mark.parametrize(("payload", "input_format", "message"), [
    (b"offer_id,wat\n1,\n", "csv", "unknown field"),
    (b"offer_id,offer_id\n1,2\n", "csv", "duplicate CSV header"),
    (b"offer_id,title\n1,2,3\n", "csv", "CSV column count"),
    (b"offer_id,title\n1,\"bad", "csv", "invalid CSV"),
    (b'{"offer_id":"1","offer_id":"2"}\n', "jsonl", "duplicate JSON key"),
    (b'{"attributes":{"a":["1"],"a":["2"]}}\n', "jsonl", "duplicate JSON key"),
    (b'{"price":NaN}\n', "jsonl", "nonfinite JSON"),
    (b'{"offer_id":"\xff"}\n', "jsonl", "UTF-8"),
])
def test_rejects_malformed_input(payload, input_format, message):
    with pytest.raises(catalog_formats.FormatError, match=message):
        convert(payload, input_format)


def test_wire_expanded_line_and_xml_limits_and_broken_gzip():
    raw = source_bytes([CATEGORY, OFFER], "jsonl")
    wire = gzip.compress(raw)
    assert convert(wire, max_wire_bytes=len(wire), max_input_bytes=len(raw))[0].offers == 1
    for limits, message in [
        ({"max_wire_bytes": len(wire) - 1}, "wire size"),
        ({"max_input_bytes": len(raw) - 1}, "expanded input size"),
        ({"max_line_bytes": 140}, "line or record"),
        ({"max_xml_bytes": 250}, "YML size"),
    ]:
        with pytest.raises(catalog_formats.FormatError, match=message):
            convert(wire, **limits)
    with pytest.raises(catalog_formats.FormatError, match="gzip"):
        convert(wire[:-3])
    with pytest.raises(catalog_formats.FormatError, match="line or record"):
        convert(b'offer_id,description\n1,"' + b'1234567890\n' * 20 + b'"\n', "csv", max_line_bytes=40)


def test_cli_manual_file_and_stdin_have_no_partial_publication(tmp_path):
    script = Path(catalog_formats.__file__)
    output = tmp_path / "catalog.yml"
    raw = source_bytes([CATEGORY, OFFER], "jsonl")
    args = [sys.executable, "-S", str(script), "--format", "jsonl", "-", str(output)]
    success = subprocess.run(args, input=raw, capture_output=True, check=True)
    assert success.stdout == b""
    previous = output.read_bytes()
    assert next(read_feed(output).offers).offer_id == OFFER["offer_id"]
    failure = subprocess.run(args, input=raw + b"{}\n", capture_output=True)
    assert failure.returncode != 0 and b"line 3: category_id" in failure.stderr and failure.stdout == b""
    assert output.read_bytes() == previous
    assert list(tmp_path.iterdir()) == [output]


@pytest.mark.parametrize("input_format", ["csv", "jsonl"])
def test_documented_example_converts_with_system_python(input_format, tmp_path):
    script = Path(catalog_formats.__file__)
    example = subprocess.check_output([sys.executable, "-S", str(script), "--example", input_format])
    original = tmp_path / (input_format + ".gz")
    original.write_bytes(gzip.compress(example))
    output = subprocess.check_output([sys.executable, "-S", str(script), "--format", input_format, str(original), "-"])
    feed = read_feed(io.BytesIO(output))
    offer, = feed.offers
    assert offer.offer_id == "0001" and offer.doc_key == "family:010"
    assert offer.kind == "software" and offer.duration == "12 мес."
    assert feed.timestamp is None


@pytest.mark.parametrize(("input_format", "content_encoding"), [("csv", "gzip"), ("jsonl", "identity")])
def test_https_host_stage_converts_binary_response_through_current_importer(input_format, content_encoding, tmp_path):
    raw = b"\xef\xbb\xbf" + source_bytes([OFFER, CATEGORY], input_format)
    body = gzip.compress(raw) if content_encoding == "gzip" else raw
    requests = []

    class Response(io.BytesIO):
        status = 200

        def __init__(self):
            super().__init__(body)
            self.headers = Message()
            self.headers["Content-Length"] = str(len(body))
            self.headers["Content-Encoding"] = content_encoding

    class Connection:
        def __init__(self, host, *, port, timeout):
            assert host == "supplier.example" and port is None and timeout > 0

        def request(self, method, target, *, headers):
            requests.append((method, target, headers["Accept-Encoding"]))

        def getresponse(self):
            return Response()

        def close(self):
            pass

    config = tmp_path / "config.json"
    config.write_text(json.dumps({"enabled": True, "source": {"https": "https://supplier.example/catalog"},
                                  "format": input_format, "source_date": "2026-11-27 07:20"}), encoding="utf-8")
    work = tmp_path / "work"
    work.mkdir()
    stage(config_for(config, check=True), work, connection_factory=Connection)
    feed = read_feed(work / "feed.xml")
    offer, = feed.offers
    assert requests == [("GET", "/catalog", "gzip, identity")]
    assert feed.timestamp == "2026-11-27 07:20"
    assert (offer.offer_id, offer.doc_key, offer.kind) == ("0009", "family:0007", "software")
