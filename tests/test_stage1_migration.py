import copy
import json

from cryptography.fernet import Fernet
from sqlalchemy import select
from sqlalchemy.orm import Session

from core.config import settings
from core.schema import organizations
from core.secrets import provider, rotate
from tests.legacy_migration import ACCOUNT, BODY, IDEM, ORG, REF, RESPONSE, TOKEN
from tests.stage1_helpers import mutate


def test_0003_import_replay_and_old_cookie_survive_rotation(client, engine, monkeypatch):
    h = {"Authorization": f"Bearer {TOKEN}"}
    assert mutate(client, h, "/v1/accounts/import", BODY, key=IDEM).json() == RESPONSE
    with monkeypatch.context() as m:
        m.setenv("SECRET_ACTIVE_KEY_ID", "rotation")
        m.setenv("SECRET_KEYRING_JSON", json.dumps({"rotation": Fernet.generate_key().decode()}))
        settings.cache_clear()
        with Session(engine) as s, s.begin():
            s.execute(select(organizations.c.id).where(organizations.c.id == ORG).with_for_update())
            assert rotate(s, ORG) == 1
        with Session(engine) as s:
            assert (
                provider.read(s, ORG, REF, "account_cookies")[0]["value"]
                == "legacy-synthetic-cookie"
            )
        replay = mutate(client, h, "/v1/accounts/import", BODY, key=IDEM)
        assert replay.status_code == 201 and replay.json() == RESPONSE
        changed = copy.deepcopy(BODY)
        changed["items"][0]["cookies"][0]["value"] = "altered-legacy-cookie"
        assert mutate(client, h, "/v1/accounts/import", changed, key=IDEM).status_code == 409
    settings.cache_clear()
    metadata = client.get(f"/v1/accounts/{ACCOUNT}", headers=h).json()
    assert metadata["status"] == "needs_attention" and metadata["persona_confirmed_at"] is None
