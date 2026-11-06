import uuid


def mutate(client, headers, path, body, *, method="POST", key=None):
    return client.request(
        method, path, headers={**headers, "Idempotency-Key": key or uuid.uuid4().hex}, json=body
    )


def persona(client, headers, **extra):
    response = mutate(client, headers, "/v1/personas", {"name": "Synthetic author", **extra})
    assert response.status_code == 201, response.text
    return response.json()


def account(client, headers, **extra):
    response = mutate(
        client,
        headers,
        "/v1/accounts",
        {
            "platform": "instagram",
            "display_name": "Synthetic account",
            "external_id": uuid.uuid4().hex,
            **extra,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def resource(client, headers, **extra):
    response = mutate(
        client,
        headers,
        "/v1/resources",
        {
            "protocol": "http",
            "host": f"proxy-{uuid.uuid4().hex}.example",
            "port": 8080,
            **extra,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def command(client, headers, account, suffix, **extra):
    return mutate(
        client,
        headers,
        f"/v1/accounts/{account['id']}/{suffix}",
        {
            "expected_version": account["version"],
            "reason": "Synthetic test",
            **extra,
        },
    )


def active_account(client, headers):
    p = persona(client, headers)
    a = account(client, headers, persona_id=p["id"])
    a = command(client, headers, a, "confirm-persona", persona_expected_version=p["version"]).json()
    r = resource(client, headers)
    a = command(client, headers, a, "resource", resource_id=r["id"]).json()
    for state in ("warmup", "active"):
        response = command(client, headers, a, "transitions", target=state)
        assert response.status_code == 200, response.text
        a = response.json()
    return a, p, r
