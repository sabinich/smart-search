from searchapp.software_addons import astra_base_version, scanner_platform_declared, software_addons


def test_platform_proof_requires_compatible_version_architecture_and_standalone_os():
    offer = {"family_id": "121231", "availability": True, "license_type": "полная версия",
             "title": "Astra Linux Special Edition 1.8 x86-64"}
    assert astra_base_version(offer) == "1.8"
    assert astra_base_version({**offer, "title": "ALSE 1.8, х86-64"}) == "1.8"
    assert astra_base_version({**offer, "title": "Astra Linux Special Edition 1.8 ARM64"}) is None
    assert astra_base_version({**offer, "title": "Astra Linux Special Edition 1.80 x86-64"}) is None
    assert astra_base_version({**offer, "license_type": "техподдержка"}) is None
    assert astra_base_version({**offer, "availability": False}) is None
    assert not scanner_platform_declared({"declared_platforms": ["Astra Linux Special Edition 1.80"]}, "1.8")
    assert not scanner_platform_declared({"declared_platforms": ["Кибер Бэкап 1.8"]}, "1.8")
    assert scanner_platform_declared(
        {"description": "Срок: 12 мес. • Платформа: Astra Linux Special Edition6 / 1.7 / 1.8/Windows 11"}, "1.8",
    )
    assert not scanner_platform_declared({"description": "Упоминание Astra Linux Special Edition 1.8"}, "1.8")


def test_scanner_is_returned_only_after_its_own_platform_is_verified():
    class Connection:
        def execute(self, sql):
            assert "o.license_type='полная версия'" in sql
            assert "o.vendor_code_norm" in sql
            return iter([
                {"offer_id": "unsupported", "declared_platforms": ["Astra Linux Special Edition 1.7"]},
                {"offer_id": "eligible", "declared_platforms": ["Astra Linux Special Edition 1.6 / 1.7 / 1.8"]},
            ])

    anchor = {"family_id": "121231", "doc_key": "family:121231", "offer_id": "anchor",
              "availability": True, "license_type": "полная версия", "title": "ALSE 1.8 x86-64"}
    [result] = software_addons(Connection(), [anchor])
    assert result["offer_id"] == "eligible"
    assert result["source_offer_id"] == "anchor"
    assert result["programmatically_verified"]
    assert result["source_url"].startswith("https://")
    assert not software_addons(Connection(), [{**anchor, "organization_type": ["Государственная"]}])
