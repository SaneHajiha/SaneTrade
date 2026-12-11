from tools.security import license_allowed


def test_a49_license_policy():
    assert license_allowed("example", "MIT", {})
    assert not license_allowed("example", "AGPL-3.0-or-later", {})
    assert not license_allowed("example", "MPL-2.0", {})
    assert not license_allowed("example", "NOASSERTION", {})
    assert not license_allowed("example", "MIT AND GPL-3.0", {})
    exceptions = {"example": {"license": "MPL-2.0", "adr": "ADR-005", "scope": "dev only"}}
    assert license_allowed("example", "MPL-2.0", exceptions)
    assert not license_allowed("other", "MPL-2.0", exceptions)
