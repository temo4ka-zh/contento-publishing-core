"""Create local-only credentials without printing them or overwriting existing files."""

import base64
import os
import secrets
from pathlib import Path

path = Path(".env")
values = {
    "POSTGRES_PASSWORD": secrets.token_hex(24),
    "API_KEY_PEPPER": secrets.token_hex(32),
    "S3_ACCESS_KEY": "pub_" + secrets.token_hex(8),
    "S3_SECRET_KEY": secrets.token_hex(32),
    "GATEWAY_PORT": "8087",
    "IMPORT_FINGERPRINT_KEY": base64.urlsafe_b64encode(secrets.token_bytes(32)).decode(),
    "COOKIE_ENCRYPTION_KEY": base64.urlsafe_b64encode(secrets.token_bytes(32)).decode(),
}
try:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
except FileExistsError:
    # Add new key material only; existing encryption and fingerprint keys are preserved.
    path.chmod(0o600)
    present = {line.split("=", 1)[0] for line in path.read_text().splitlines()}
    missing = [
        name for name in ("COOKIE_ENCRYPTION_KEY", "IMPORT_FINGERPRINT_KEY") if name not in present
    ]
    if missing:
        with path.open("a") as handle:
            handle.write("\n" + "\n".join(name + "=" + values[name] for name in missing) + "\n")
        print("Added missing stage 1/A keys; existing credentials preserved.")
    else:
        print(".env already exists; preserved.")
else:
    with os.fdopen(fd, "w") as handle:
        handle.write("\n".join(f"{k}={v}" for k, v in values.items()) + "\n")
    print("Created private .env. Do not commit it.")
