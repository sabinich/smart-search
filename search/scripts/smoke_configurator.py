"""Check the registered configurator against a running full-catalog preview."""

import argparse
import json
import ssl
from urllib.error import HTTPError
from urllib.parse import urljoin, urlsplit
from urllib.request import Request, urlopen


VERIFIED_BRIEF = (
    "Стоечный сервер 1U, артикул IFS 00886, x86-64. ОЗУ от 32 ГБ, накопители от 2 ТБ. "
    "РЕД ОС 8 стандартная, 1 инсталляция. Коммерческая организация."
)
CONFLICT_BRIEF = "Артикул SYS-621P-TRT. Сервер 2U, ARM64, ОЗУ от 512 ГБ, SSD от 960 ГБ, без ОС."
UNKNOWN_BRIEF = (
    "Артикул SYS-621P-TRT. Сервер 2U, x86-64, ОЗУ от 128 ГБ, SSD от 480 ГБ. "
    "Windows Server 2025 Standard по физическим ядрам. "
    "2 CPU по 12 ядер, 2 Windows-ВМ, хост только управляет ВМ. "
    "25 пользователей, без RDS. Резервное копирование 2 ТБ. RAID 10 и RPO 1 час."
)


def run(url, context):
    def fetch(path, payload=None):
        body = json.dumps(payload).encode() if payload is not None else None
        headers = {"Content-Type": "application/json"} if body else {}
        request = Request(urljoin(url, path), data=body, headers=headers)
        with urlopen(request, timeout=12, context=context) as response:
            return response.read()

    def post(route, payload):
        return json.loads(fetch("/api/configurator/" + route, payload))

    def configure(text):
        parsed = post("extract", {"text": text})
        req = parsed["requirements"]
        result = post("variants", {"requirements": req})
        assert 1 <= len(result["variants"]) <= 3
        return req, result["variants"][0], result["options"]

    assert b"/static/configurator.js" in fetch("/configure")
    assert b".cfg-workbench" in fetch("/static/configurator.css")
    assert b"/api/configurator/" in fetch("/static/configurator.js")

    satisfied, verified, options = configure(VERIFIED_BRIEF)
    assert verified["status"] == "verified", verified["checks"]
    assert verified["selection"] == {"host": "542031", "os": "499417"}, verified["selection"]
    assert {c["code"] for c in verified["checks"] if c["status"] == "verified"} >= {
        "host_form", "rack_units", "architecture", "ram", "storage", "os_release", "os_architecture", "os_platform", "os_license"
    }
    assert verified["quote"]["mode"] == "checked"
    assert all(urlsplit(line["offer"]["url"]).scheme == "https" for line in verified["lines"])
    share = post("share", {"requirements": satisfied, "selection": verified["selection"]})
    parts = urlsplit(urljoin(url, share["path"]))
    assert parts.path == "/configure" and not parts.query and parts.fragment == "share=" + share["token"]
    assert share["token"].startswith("v1.")
    reopened = post("resolve", {"token": share["token"]})
    assert reopened["requirements"]["host_ref"] is None
    assert reopened["variant"]["pricing"] == verified["pricing"]
    assert reopened["variant"]["selection"] == verified["selection"]
    assert reopened["variant"]["status"] == "verified"
    print("verified", verified["selection"], verified["pricing"]["known_totals"])

    bad = VERIFIED_BRIEF.replace("x86-64", "ARM64").replace("32 ГБ", "128 ГБ")
    altered = post("extract", {"text": bad})["requirements"]
    result = post("validate", {"requirements": altered, "selection": verified["selection"]})["variant"]
    assert result["status"] == "conflict" and result["quote"] is None
    assert {c["code"] for c in result["checks"] if c["status"] == "conflict"} >= {"ram", "architecture"}
    _, conflict, _ = configure(CONFLICT_BRIEF)
    assert conflict["status"] == "conflict" and conflict["selection"]["host"] == "482054"
    assert conflict["quote"] is None
    print("conflict", conflict["selection"],
          [c["code"] for c in conflict["checks"] if c["status"] == "conflict"])

    req, unknown, choices = configure(UNKNOWN_BRIEF)
    checks = {c["code"]: c for c in unknown["checks"]}
    assert unknown["status"] == "unknown" and unknown["selection"]["host"] == "482054"
    assert checks["os_platform"]["status"] == "verified"
    assert checks["os_sku"]["status"] == checks["backup_scope"]["status"] == checks["review"]["status"] == "unknown"
    assert "24 " in checks["windows_core_plan"]["message"]
    assert len(choices["backup"]) >= 2
    addon = next(offer["offer_id"] for offer in choices["backup"] if offer["offer_id"] != unknown["selection"]["backup"])
    new = {**unknown["selection"], "backup": addon}
    replaced = post("validate", {"requirements": req, "selection": new})["variant"]
    assert replaced["selection"]["backup"] == addon and replaced["status"] == "unknown"
    assert replaced["quote"]["mode"] == "draft"
    print("unknown", unknown["selection"], "replacement", replaced["selection"])

    try:
        post("resolve", {"token": "v2.invalid"})
    except HTTPError as error:
        assert error.code == 400
    else:
        raise AssertionError("accepted an unsupported share version")
    assert options["host"][0]["offer_id"] == "542031"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("url", help="Base URL of the local preview")
    parser.add_argument("--ca-file", help="Trust a local HTTPS certificate when running a TLS preview")
    args = parser.parse_args()
    run(args.url, ssl.create_default_context(cafile=args.ca_file))
