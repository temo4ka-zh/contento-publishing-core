"""Explicitly update the reviewed contract snapshot; tests never rewrite it."""

import argparse
import json
import os
from pathlib import Path


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args()
    # Building schemas never opens connections and needs no real credentials.
    for name, value in {
        "DATABASE_URL": "postgresql+psycopg://unused",
        "API_KEY_PEPPER": "x" * 32,
        "S3_ACCESS_KEY": "unused",
        "S3_SECRET_KEY": "unused",
    }.items():
        os.environ.setdefault(name, value)
    from api.main import app

    serialized = json.dumps(app.openapi(), ensure_ascii=False, indent=2) + "\n"
    path = Path("docs/openapi.yaml")
    if args.write:
        path.write_text(serialized)
        print("Updated explicit OpenAPI snapshot. Review its diff.")
    elif path.read_text() != serialized:
        raise SystemExit("OpenAPI differs; review the contract before --write.")
    else:
        print("OpenAPI matches reviewed snapshot.")


if __name__ == "__main__":
    main()
