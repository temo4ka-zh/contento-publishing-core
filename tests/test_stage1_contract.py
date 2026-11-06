import json
from pathlib import Path
from uuid import uuid4

import pytest

from api.contracts import NEW_OPERATIONS
from api.main import app


def test_reviewed_openapi_matches_all_routes_and_request_response_models():
    expected = json.loads(Path("docs/openapi.yaml").read_text())
    assert app.openapi() == expected
    for method, path, scope, model, status in NEW_OPERATIONS:
        operation = expected["paths"][path][method.lower()]
        assert scope in operation["x-required-scopes"]
        assert str(status) in operation["responses"]
        if model:
            assert operation["requestBody"]["content"]["application/json"]["schema"][
                "$ref"
            ].endswith("/" + model.__name__)
            assert any(
                x["name"].lower() == "idempotency-key" and x["required"]
                for x in operation["parameters"]
            )


@pytest.mark.parametrize("operation", NEW_OPERATIONS, ids=lambda op: op[0] + " " + op[1])
def test_every_new_route_requires_auth_and_scope(client, tenant_factory, operation):
    import re

    method, path, scope, model, status = operation
    path = re.sub(r"\{[^}]+\}", str(uuid4()), path)
    _, _, restricted = tenant_factory(scopes={"identity:read"})
    options = {"json": {}} if model else {}
    assert client.request(method, path, **options).status_code == 401
    assert client.request(method, path, headers=restricted, **options).status_code == 403
