"""Create local-only credentials without printing them or overwriting existing files."""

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
}
try:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
except FileExistsError:
    print(".env already exists; preserved.")
else:
    with os.fdopen(fd, "w") as handle:
        handle.write("\n".join(f"{k}={v}" for k, v in values.items()) + "\n")
    print("Created private .env. Do not commit it.")
