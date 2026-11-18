"""Start/stop the isolated, persistent two-application browser acceptance stack."""

import argparse
import base64
import json
import os
import secrets
import signal
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONTENTO = ROOT.parent / "contento-sso"
LOCAL = ROOT / ".local-integration"
PYTHON = ROOT / ".venv/bin/python"
sys.path.insert(0, str(ROOT))
os.umask(0o077)


def state():
    LOCAL.mkdir(mode=0o700, exist_ok=True)
    path = LOCAL / "state.json"
    if path.exists():
        return json.loads(path.read_text())
    result = {
        "core_url": "http://localhost:8088",
        "contento_url": "http://localhost:4318",
        "api_url": "http://localhost:4319",
        "db_password": secrets.token_hex(24),
        "jwt_secret": secrets.token_hex(32),
        "pepper": secrets.token_hex(32),
        "encryption": base64.urlsafe_b64encode(secrets.token_bytes(32)).decode(),
        "fingerprint": base64.urlsafe_b64encode(secrets.token_bytes(32)).decode(),
        "s3_key": secrets.token_hex(24),
        "users": [
            {
                "id": "local-core-owner",
                "email": "owner@contento.local.test",
                "name": "Локальный владелец",
                "password": secrets.token_urlsafe(15),
            },
            {
                "id": "local-core-reader",
                "email": "reader@contento.local.test",
                "name": "Локальный наблюдатель",
                "password": secrets.token_urlsafe(15),
            },
        ],
        "workspaces": [
            {"id": "local-core-workspace-a", "name": "Автомост — пилот A"},
            {"id": "local-core-workspace-b", "name": "Автомост — пилот B"},
        ],
    }
    path.write_text(json.dumps(result, ensure_ascii=False, indent=2))
    return result


def environments(cfg):
    base = {
        key: os.environ[key]
        for key in ("PATH", "HOME", "TMPDIR", "LANG", "LC_ALL", "USER", "SHELL", "PNPM_HOME")
        if key in os.environ
    }
    base["NODE_OPTIONS"] = "--max-old-space-size=6144"
    base["NEXT_TELEMETRY_DISABLED"] = "1"
    password = cfg["db_password"]
    database = f"postgresql://integration:{password}@127.0.0.1:55440/"
    api = {
        **base,
        "DATABASE_URL": database + "contento_local_sso",
        "REDIS_URL": "redis://127.0.0.1:56389/1",
        "JWT_SECRET": cfg["jwt_secret"],
        "PORT": "4319",
        "API_BIND_HOST": "127.0.0.1",
        "BACKGROUND_WORKERS_ENABLED": "false",
        "CORS_ORIGIN": cfg["contento_url"],
        "WEB_URL": cfg["contento_url"],
        "WEB_BASE_URL": cfg["contento_url"],
        "OAUTH_ISSUER_URL": cfg["api_url"],
        "MCP_PUBLIC_URL": cfg["api_url"] + "/mcp",
        "OAUTH_ALLOW_LOOPBACK_HTTP": "true",
        "PUBLISHING_CORE_CLIENT_ID": cfg["core_url"] + "/client.json",
        "PUBLISHING_CORE_REDIRECT_URI": cfg["core_url"] + "/auth/contento/callback",
        "PUBLISHING_CORE_ALLOW_LOOPBACK_HTTP": "true",
        "CONTENTO_LOCAL_FIXTURE": str(LOCAL / "state.json"),
    }
    core = {
        **base,
        "DATABASE_URL": database.replace("postgresql://", "postgresql+psycopg://")
        + "publishing_local_sso",
        "API_KEY_PEPPER": cfg["pepper"],
        "COOKIE_ENCRYPTION_KEY": cfg["encryption"],
        "IMPORT_FINGERPRINT_KEY": cfg["fingerprint"],
        "REDIS_URL": "redis://127.0.0.1:56389/0",
        "S3_ENDPOINT": "http://127.0.0.1:59000",
        "S3_ACCESS_KEY": "local-integration",
        "S3_SECRET_KEY": cfg["s3_key"],
        "S3_BUCKET": "publishing-local-integration",
        "ENABLE_DOCS": "true",
        "CONTENTO_SSO_ENABLED": "true",
        "CONTENTO_ISSUER": cfg["api_url"],
        "CONTENTO_RESOURCE": cfg["api_url"] + "/mcp",
        "CONTENTO_CLIENT_ID": cfg["core_url"] + "/client.json",
        "PUBLIC_ORIGIN": cfg["core_url"],
        "SSO_ALLOW_LOOPBACK_HTTP": "true",
        "SERVICE_LOGIN_ENABLED": "false",
    }
    web = {**base, "NEXT_PUBLIC_API_URL": cfg["api_url"]}
    return base, api, core, web


def compose(cfg, *arguments):
    env = environments(cfg)[0]
    for name in ("DOCKER_HOST", "DOCKER_CONFIG"):
        if name in os.environ:
            env[name] = os.environ[name]
    desktop = Path.home() / ".docker/run/docker.sock"
    if "DOCKER_HOST" not in env and desktop.exists():
        env["DOCKER_HOST"] = "unix://" + str(desktop)
    env["LOCAL_DB_PASSWORD"] = cfg["db_password"]
    run(
        ["docker", "compose", "-f", str(ROOT / "infra/local-integration.compose.yaml"), *arguments],
        ROOT,
        env,
    )


def run(arguments, directory, env):
    with (LOCAL / "setup.log").open("a") as log:
        result = subprocess.run(
            [str(a) for a in arguments], cwd=directory, env=env, stdout=log, stderr=log
        )
    if result.returncode:
        raise RuntimeError(f"Setup command failed; see {LOCAL / 'setup.log'}")


def process_identity(pid):
    return subprocess.run(
        ["ps", "-p", str(pid), "-o", "lstart=,command="], text=True, capture_output=True
    ).stdout.strip()


def stop_apps():
    path = LOCAL / "processes.json"
    if not path.exists():
        return
    for item in json.loads(path.read_text()).values():
        if item["identity"] and process_identity(item["pid"]) == item["identity"]:
            try:
                os.killpg(item["pid"], signal.SIGTERM)
            except ProcessLookupError:
                pass
    path.unlink()
    time.sleep(2)


def wait_for(url, timeout=120):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=8) as response:
                if response.status == 200:
                    return
        except (OSError, ValueError):
            time.sleep(1)
    raise RuntimeError(f"Not ready: {url}; inspect local application logs")


def seed_core(cfg, env):
    os.environ.update(env)
    from sqlalchemy import select
    from sqlalchemy.orm import Session

    from core.access_admin import create_workspace, grant_user
    from core.auth import SCOPES
    from core.db import make_engine
    from core.schema import user_grants, workspace_bindings

    with Session(make_engine()) as db, db.begin():
        for index, workspace in enumerate(cfg["workspaces"]):
            org = db.scalar(
                select(workspace_bindings.c.organization_id).where(
                    workspace_bindings.c.workspace_id == workspace["id"]
                )
            )
            if org is None:
                org = create_workspace(db, workspace["id"], workspace["name"])
            for user in cfg["users"][:1] if index == 0 else cfg["users"]:
                scopes = (
                    SCOPES
                    if user == cfg["users"][0]
                    else {"identity:read", "accounts:read", "personas:read", "resources:read"}
                )
                exists = db.scalar(
                    select(user_grants.c.id).where(
                        user_grants.c.organization_id == org,
                        user_grants.c.contento_user_id == user["id"],
                    )
                )
                if not exists:
                    grant_user(db, workspace["id"], user["id"], scopes)


def up(cfg):
    if not PYTHON.exists() or not (CONTENTO / "node_modules").exists():
        raise RuntimeError(
            "Install the Core .venv and Contento dependencies first; see the local stack guide."
        )
    stop_apps()
    for port in (8088, 4318, 4319):
        with socket.socket() as probe:
            try:
                probe.bind(("127.0.0.1", port))
            except OSError:
                raise RuntimeError(
                    f"Port {port} is occupied by another process; it was not stopped."
                ) from None
    base, api, core, web = environments(cfg)
    print("Starting isolated PostgreSQL, Redis and local S3 mock...", flush=True)
    compose(cfg, "up", "-d", "--wait")
    import psycopg

    with psycopg.connect(api["DATABASE_URL"], autocommit=True) as db:
        if not db.execute(
            "SELECT 1 FROM pg_database WHERE datname = 'publishing_local_sso'"
        ).fetchone():
            db.execute("CREATE DATABASE publishing_local_sso")
    print("Preparing schemas and persistent synthetic fixtures...", flush=True)
    run(
        ["pnpm", "--filter", "@contento/db", "exec", "prisma", "db", "push", "--skip-generate"],
        CONTENTO,
        api,
    )
    run(
        ["pnpm", "exec", "tsx", "src/scripts/seed-publishing-core-local.ts"],
        CONTENTO / "apps/api",
        api,
    )
    run([PYTHON, "-m", "alembic", "upgrade", "head"], ROOT, core)
    run([PYTHON, "-m", "core.cli", "seed"], ROOT, core)
    seed_core(cfg, core)
    credentials = ["Только локальный стенд. Эти пользователи отсутствуют в рабочем Contento."]
    for user in cfg["users"]:
        credentials += ["", user["name"], "Логин: " + user["email"], "Пароль: " + user["password"]]
    (LOCAL / "credentials.txt").write_text("\n".join(credentials) + "\n")
    print("Building Core UI and starting both applications...", flush=True)
    run(["npm", "run", "build"], ROOT, base)
    specs = {
        "contento-api": (["pnpm", "exec", "tsx", "src/index.ts"], CONTENTO / "apps/api", api),
        "contento-web": (
            ["pnpm", "exec", "next", "dev", "--hostname", "localhost", "--port", "4318"],
            CONTENTO / "apps/web",
            web,
        ),
        "publishing-core": (
            [
                str(PYTHON),
                "-m",
                "uvicorn",
                "api.main:app",
                "--host",
                "127.0.0.1",
                "--port",
                "8088",
                "--no-access-log",
                "--no-proxy-headers",
            ],
            ROOT,
            core,
        ),
    }
    processes = {}
    for name, (args, directory, env) in specs.items():
        with (LOCAL / (name + ".log")).open("a") as log:
            process = subprocess.Popen(
                args,
                cwd=directory,
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=log,
                start_new_session=True,
            )
        time.sleep(0.2)
        processes[name] = {"pid": process.pid, "identity": process_identity(process.pid)}
        (LOCAL / "processes.json").write_text(json.dumps(processes, indent=2))
    wait_for(cfg["api_url"] + "/.well-known/oauth-authorization-server")
    wait_for(cfg["core_url"] + "/health/ready")
    wait_for(cfg["contento_url"] + "/sign-in")
    print("Ready: " + cfg["core_url"], flush=True)
    print("Contento: " + cfg["contento_url"])
    print("Private demo credentials: " + str(LOCAL / "credentials.txt"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("up", "down", "status"))
    args = parser.parse_args()
    cfg = state()
    if args.command == "up":
        up(cfg)
    elif args.command == "down":
        stop_apps()
        compose(cfg, "stop")
        print("Local stack stopped; databases, keys and demo accounts preserved.")
    else:
        for name, url in (
            ("Core", cfg["core_url"] + "/health/ready"),
            ("Contento API", cfg["api_url"] + "/.well-known/oauth-authorization-server"),
            ("Contento UI", cfg["contento_url"] + "/sign-in"),
        ):
            try:
                wait_for(url, timeout=3)
                print(name + ": ready")
            except RuntimeError:
                print(name + ": not ready")


if __name__ == "__main__":
    main()
