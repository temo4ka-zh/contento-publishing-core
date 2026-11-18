"""HTTP contract for saved persona consistency reports."""


def test_saved_consistent_persona_reports_unverified_asn(client, tenant_factory):
    _, _, headers = tenant_factory()
    headers["Idempotency-Key"] = "consistent-persona-01"
    body = {
        "name": "Author",
        "country": "RU",
        "timezone": "Europe/Moscow",
        "locale": "ru-RU",
        "asn": 12345,
        "network_country": "RU",
        "device_timezone": "Europe/Moscow",
        "device_locale": "ru-RU",
    }
    created = client.post("/v1/personas", headers=headers, json=body)
    assert created.status_code == 201
    identifier = created.json()["id"]
    report = client.get(f"/v1/personas/{identifier}/consistency", headers=headers)
    assert report.status_code == 200
    assert report.json()["warnings"] == []
    assert "asn_geolocation" in report.json()["unverified"]
    assert "network_observation" in report.json()["unverified"]
    assert "device_observation" in report.json()["unverified"]
    assert report.json()["status"] == "incomplete"


def test_report_does_not_change_saved_persona(client, tenant_factory):
    _, _, headers = tenant_factory()
    headers["Idempotency-Key"] = "readonly-persona-report"
    created = client.post("/v1/personas", headers=headers, json={"name": "Read only"})
    assert created.status_code == 201
    url = f"/v1/personas/{created.json()['id']}"
    before = client.get(url, headers=headers).json()
    for _ in range(2):
        report = client.get(url + "/consistency", headers=headers)
        assert report.status_code == 200
        assert "device_observation" in report.json()["unverified"]
    assert client.get(url, headers=headers).json() == before


def test_mismatches_are_warnings_and_not_proven_fraud(client, tenant_factory):
    _, _, headers = tenant_factory()
    headers["Idempotency-Key"] = "mismatching-persona"
    created = client.post(
        "/v1/personas",
        headers=headers,
        json={
            "name": "Example",
            "country": "RU",
            "timezone": "America/New_York",
            "locale": "en-US",
            "network_country": "US",
            "asn": 64500,
            "device_timezone": "Europe/Moscow",
            "device_locale": "ru-RU",
        },
    )
    assert created.status_code == 201
    report = client.get(f"/v1/personas/{created.json()['id']}/consistency", headers=headers).json()
    assert report["status"] == "warning"
    assert {warning["code"] for warning in report["warnings"]} == {
        "COUNTRY_TIMEZONE_MISMATCH",
        "COUNTRY_LOCALE_MISMATCH",
        "COUNTRY_NETWORK_MISMATCH",
        "DEVICE_TIMEZONE_MISMATCH",
        "DEVICE_LOCALE_MISMATCH",
    }
    assert "asn_geolocation" in report["unverified"]


def test_old_persona_is_incomplete_and_can_be_updated_idempotently(client, tenant_factory):
    _, _, headers = tenant_factory()
    headers["Idempotency-Key"] = "old-persona-create"
    created = client.post("/v1/personas", headers=headers, json={"name": "Existing"})
    identifier = created.json()["id"]
    before = client.get(f"/v1/personas/{identifier}/consistency", headers=headers).json()
    assert before["status"] == "incomplete"
    assert "country_timezone" in before["unverified"]
    headers["Idempotency-Key"] = "old-persona-update"
    changes = {"country": "ru", "timezone": "Europe/Moscow", "locale": "ru-RU"}
    first = client.patch(f"/v1/personas/{identifier}/attributes", headers=headers, json=changes)
    second = client.patch(f"/v1/personas/{identifier}/attributes", headers=headers, json=changes)
    assert first.status_code == 200
    assert second.json() == first.json()
    assert second.headers["idempotency-replayed"] == "true"
    assert first.json()["country"] == "RU"
    assert (
        "country_timezone"
        not in client.get(f"/v1/personas/{identifier}/consistency", headers=headers).json()[
            "unverified"
        ]
    )


def test_invalid_attributes_are_rejected_without_echoing_input(client, tenant_factory):
    _, _, headers = tenant_factory()
    headers["Idempotency-Key"] = "invalid-persona"
    for field, value in [
        ("country", "ZZ"),
        ("timezone", "not/a-zone"),
        ("locale", "invalid_locale"),
        ("asn", 4294967296),
        ("asn", True),
        ("device_timezone", "../etc/passwd"),
    ]:
        response = client.post(
            "/v1/personas", headers=headers, json={"name": "Example", field: value}
        )
        assert response.status_code == 422
        assert response.json()["error"]["code"] == "E_VALIDATION"


def test_consistency_access_requires_scope_and_is_tenant_isolated(client, tenant_factory):
    _, _, owner = tenant_factory()
    _, _, other = tenant_factory()
    _, _, restricted = tenant_factory(scopes={"identity:read"})
    owner["Idempotency-Key"] = "private-persona"
    created = client.post("/v1/personas", headers=owner, json={"name": "Private"})
    identifier = created.json()["id"]
    url = f"/v1/personas/{identifier}/consistency"
    assert client.get(url).status_code == 401
    assert client.get(url, headers=restricted).status_code == 403
    assert client.get(url, headers=other).status_code == 404
    other["Idempotency-Key"] = "other-update-key"
    assert (
        client.patch(
            f"/v1/personas/{identifier}/attributes", headers=other, json={"country": "RU"}
        ).status_code
        == 404
    )
    assert client.get(url, headers=owner).status_code == 200
