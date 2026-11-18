from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from fixtures.providers.mock import create_app


@pytest.fixture
def client():
    with TestClient(create_app()) as client:
        yield client


@pytest.mark.parametrize(
    "provider,success", [("sms", "delivered"), ("profile", "ready"), ("content-review", "reviewed")]
)
@pytest.mark.parametrize("scenario", ["success", "rejected", "timeout"])
def test_provider_lifecycle(client, provider, success, scenario):
    base = f"/fixtures/{provider}/jobs"
    body = {"request_id": str(uuid4()), "scenario": scenario}
    path = base + "/" + body["request_id"]
    assert client.get(path).status_code == 404
    pending = client.post(base, json=body).json()
    assert pending["state"] == "pending" and pending["synthetic"]
    assert client.get(path).json() == pending
    end = client.post(path + "/advance").json()
    assert (
        end["state"] == {"success": success, "rejected": "rejected", "timeout": "unknown"}[scenario]
    )
    assert bool(end["evidence"]) == (scenario == "success")
    assert client.get(path).json() == client.post(path + "/advance").json() == end
    assert client.post(base, json=body).json() == end


def test_racing_replays_and_conflicting_command(client):
    request_id = str(uuid4())
    path = "/fixtures/profile/jobs"
    with ThreadPoolExecutor(max_workers=3) as pool:
        results = list(
            pool.map(lambda _: client.post(path, json={"request_id": request_id}).json(), range(3))
        )
    assert all(row == results[0] for row in results)
    conflict = client.post(path, json={"request_id": request_id, "scenario": "timeout"})
    assert (
        conflict.status_code == 409 and conflict.json()["error"]["code"] == "E_IDEMPOTENCY_CONFLICT"
    )
    assert client.get("/fixtures/sms/jobs/" + request_id).status_code == 404


@pytest.mark.parametrize("provider", ["sms", "profile", "content-review"])
def test_reject_arbitrary_inputs(client, provider):
    r = client.post(
        f"/fixtures/{provider}/jobs",
        json={"request_id": str(uuid4()), "target": "private-input-example"},
    )
    assert r.status_code == 422 and "private-input-example" not in r.text


def test_graph_media_ref_resolves_to_exact_local_bytes(client):
    graph = client.get("/graph/posts/fixture-post").json()
    assert graph["id"] == "fixture-post"
    assert graph["media_url"].startswith("/cdn/")
    cover = client.get(graph["media_url"])
    assert cover.headers["content-type"] == "image/png"
    assert cover.content.startswith(b"\x89PNG\r\n\x1a\n")
    assert cover.headers["etag"] == '"' + sha256(cover.content).hexdigest() + '"'


@pytest.mark.parametrize("path", ["/graph/posts/fixture-post", "/cdn/fixture-cover.png"])
def test_read_failures_are_distinct(client, path):
    missing = client.get(path, params={"scenario": "missing"})
    late = client.get(path, params={"scenario": "timeout"})
    assert missing.status_code == client.get(path + "-absent").status_code == 404
    assert late.status_code == 504 and late.json()["error"]["code"] == "E_FIXTURE_TIMEOUT"
