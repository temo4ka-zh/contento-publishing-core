"""Store a development API key locally, without leaking it in terminal history."""

import argparse
import json
import os
import subprocess
from pathlib import Path

folder = Path("secrets")
folder.mkdir(mode=0o700, exist_ok=True)
parser = argparse.ArgumentParser()
parser.add_argument(
    "--stage1a", action="store_true", help="Save a separate development key with stage 1/A scopes"
)
args = parser.parse_args()
path = folder / ("stage1a-api-key.json" if args.stage1a else "local-api-key.json")
if path.exists():
    raise SystemExit("Local key file already exists; preserved. Use CLI to rotate explicitly.")
result = subprocess.run(
    [
        "docker",
        "compose",
        "exec",
        "-T",
        "gateway",
        "python",
        "-m",
        "core.cli",
        "create-key",
        "--name",
        "local-developer",
        "--scopes",
        "identity:read",
        "personas:read",
        "personas:write",
        "accounts:import",
        "accounts:read",
        "accounts:write",
        "accounts:confirm",
        "accounts:admin",
        "accounts:events",
        "accounts:transition",
        "resources:read",
        "resources:write",
        "resources:admin",
        "secrets:read",
        "secrets:write",
        "secrets:admin",
        "budgets:read",
        "budgets:write",
        "budgets:use",
    ],
    check=True,
    capture_output=True,
    text=True,
)
value = json.loads(result.stdout)
fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
with os.fdopen(fd, "w") as handle:
    json.dump(value, handle, indent=2)
print(f"Created API key; saved only in {path}. Do not share or commit it.")
