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
    "COOKIE_ENCRYPTION_KEY": base64.urlsafe_b64encode(secrets.token_bytes(32)).decode(),
}
try:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
except FileExistsError:
    # Add only the new key; never replace existing credentials or encryption keys.
    path.chmod(0o600)
    if not any(line.startswith("COOKIE_ENCRYPTION_KEY=") for line in path.read_text().splitlines()):
        with path.open("a") as handle:
            handle.write("\nCOOKIE_ENCRYPTION_KEY=" + values["COOKIE_ENCRYPTION_KEY"] + "\n")
        print("Added cookie encryption key; existing credentials preserved.")
    else:
        print(".env already exists; preserved.")
else:
    with os.fdopen(fd, "w") as handle:
        handle.write("\n".join(f"{k}={v}" for k, v in values.items()) + "\n")
    print("Created private .env. Do not commit it.")
