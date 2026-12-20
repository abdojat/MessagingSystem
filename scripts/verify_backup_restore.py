#!/usr/bin/env python3
"""Prove backup/restore of synthetic messages and files on disposable Compose stacks."""

from __future__ import annotations

import argparse
import base64
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
NETWORK = "drill"
PG_INIT = ["postgres", "redis", "rabbitmq"]
UPLOAD_DIR = "/data/uploads"
PASSWORD = "SyntheticRestore123!"
MESSAGE = "backup drill: message created before the backup"
ATTACHMENT = b"backup drill: attachment bytes before the backup\n"


def compose_config(image: str, marker: str) -> dict:
    key = base64.urlsafe_b64encode(secrets.token_bytes(32)).decode("ascii")
    postgres_password = secrets.token_hex(24)
    return {
        "services": {
            "postgres": {
                "image": "postgres:16",
                "environment": {
                    "POSTGRES_DB": "channels",
                    "POSTGRES_USER": "postgres",
                    "POSTGRES_PASSWORD": postgres_password,
                },
                "volumes": ["pg_data:/var/lib/postgresql/data"],
                "healthcheck": {
                    "test": ["CMD", "pg_isready", "-h", "127.0.0.1", "-U", "postgres", "-d", "channels"],
                    "interval": "2s", "timeout": "4s", "retries": 60,
                },
                "networks": [NETWORK],
            },
            "rabbitmq": {
                "image": "rabbitmq:3.13-management",
                "healthcheck": {
                    "test": ["CMD", "rabbitmq-diagnostics", "-q", "ping"],
                    "interval": "5s", "timeout": "8s", "retries": 40,
                },
                "networks": [NETWORK],
            },
            "redis": {
                "image": "redis:7",
                "healthcheck": {
                    "test": ["CMD", "redis-cli", "ping"],
                    "interval": "2s", "timeout": "4s", "retries": 60,
                },
                "networks": [NETWORK],
            },
            "backend": {
                "image": image,
                "build": {"context": str(ROOT), "dockerfile": "backend/Dockerfile"},
                "environment": {
                    "ENVIRONMENT": "test",
                    "DATABASE_URL": f"postgresql+asyncpg://postgres:{postgres_password}@postgres:5432/channels",
                    "RABBITMQ_URL": "amqp://guest:guest@rabbitmq:5672/",
                    "REDIS_URL": "redis://redis:6379/0",
                    "JWT_SECRET": secrets.token_hex(32),
                    "DATA_ENCRYPTION_ACTIVE_KEY_ID": "drill",
                    "DATA_ENCRYPTION_KEYS": json.dumps({"drill": key}),
                    "EMAIL_VERIFICATION_ENABLED": "false",
                    "UPLOADS_BASE_DIR": UPLOAD_DIR,
                    "MESSAGING_BACKUP_DRILL": marker,
                },
                "command": [
                    "sh", "-ec",
                    "alembic upgrade head && python -m app.db.bootstrap_schema && "
                    "exec uvicorn app.main:app --host 127.0.0.1 --port 8000",
                ],
                "healthcheck": {
                    "test": [
                        "CMD", "python", "-c",
                        "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/ready', timeout=3)",
                    ],
                    "interval": "3s", "timeout": "5s", "retries": 60,
                },
                "depends_on": {name: {"condition": "service_healthy"} for name in PG_INIT},
                "volumes": [f"uploads_data:{UPLOAD_DIR}"],
                "networks": [NETWORK],
            },
        },
        "volumes": {"pg_data": {}, "uploads_data": {}},
        "networks": {NETWORK: {"internal": True}},
    }


def _run(*args: str, **kwargs):
    return subprocess.run(["docker", *args], check=True, timeout=kwargs.pop("timeout", 240), **kwargs)


def _probe(mode: str) -> None:
    # Private in-container entry point. The probe never accepts an external URL.
    if not os.environ.get("MESSAGING_BACKUP_DRILL"):
        raise RuntimeError("The fixture probe must run in its disposable drill container.")

    import httpx

    with httpx.Client(base_url="http://127.0.0.1:8000/v1", timeout=20, trust_env=False) as client:
        def request(method: str, path: str, token: str | None = None, *, expected: int | None = None, **kwargs):
            headers = dict(kwargs.pop("headers", {}))
            if token:
                headers["Authorization"] = f"Bearer {token}"
            response = client.request(method, path, headers=headers, **kwargs)
            if (expected is None and not response.is_success) or (expected is not None and response.status_code != expected):
                raise RuntimeError(f"{method} {path} returned unexpected status {response.status_code}")
            return response

        def login(username: str) -> str:
            return request("POST", "/auth/login", json={
                "username_or_email": username, "password": PASSWORD,
            }).json()["access_token"]

        if mode == "seed":
            suffix = uuid4().hex[:8]
            owner, subscriber = f"restore_owner_{suffix}", f"restore_reader_{suffix}"
            outsider = f"restore_outsider_{suffix}"
            for username in (owner, subscriber, outsider):
                request("POST", "/auth/register", json={
                    "username": username, "email": f"{username}@example.com", "password": PASSWORD,
                })
            owner_token, subscriber_token = login(owner), login(subscriber)
            channel_id = request("POST", "/channels", owner_token, json={
                "name": f"Restore {suffix}", "visibility": "public", "join_mode": "open",
                "description": "Synthetic backup/restore drill",
            }).json()["id"]
            request("POST", f"/channels/{channel_id}/join", subscriber_token, json={})
            file_id = request("POST", "/uploads", owner_token, json={
                "filename": "restored.txt", "content_type": "text/plain", "size_bytes": len(ATTACHMENT),
            }).json()["file_id"]
            request("PUT", f"/uploads/{file_id}/content", owner_token,
                    headers={"Content-Type": "text/plain"}, content=ATTACHMENT)
            message_id = request("POST", f"/channels/{channel_id}/messages", owner_token, json={
                "content_text": MESSAGE, "attachments": [{"file_id": file_id}],
            }).json()["id"]
            manifest = {
                "subscriber": subscriber, "outsider": outsider, "channel_id": channel_id,
                "message_id": message_id, "file_id": file_id,
            }
        else:
            manifest = json.load(sys.stdin)
            subscriber_token = login(manifest["subscriber"])

        history = request("POST", "/sync", subscriber_token, json={
            "channels": [{"channel_id": manifest["channel_id"], "last_seen_seq_id": 0}],
            "since": None, "limit": 50,
        }).json()["messages"]
        message = next((item for item in history if item["id"] == manifest["message_id"]), None)
        if not message or message["content_text"] != MESSAGE:
            raise RuntimeError("Original message ID and text not found in subscriber REST sync")
        file_id = manifest["file_id"]
        if not any(item["file_id"] == file_id for item in (message["attachments"] or [])):
            raise RuntimeError("Original attachment ID is not associated with the recovered message")
        if request("GET", f"/uploads/{file_id}/content", subscriber_token).content != ATTACHMENT:
            raise RuntimeError("Attachment bytes differ from the original synthetic file")
        request("GET", f"/uploads/{file_id}/content", login(manifest["outsider"]), expected=403)

        if mode == "seed":
            print(json.dumps(manifest))
        else:
            print("[PASS] Restored subscriber read the original message and downloaded identical attachment bytes; outsider denied")


def run_drill() -> None:
    _run("compose", "version", timeout=20)
    run_id = uuid4().hex[:12]
    image = f"messaging-backup-drill-{run_id}:local"
    projects = [f"msg-backup-{run_id}-source", f"msg-backup-{run_id}-restore"]

    with tempfile.TemporaryDirectory(prefix="messaging-restore-") as workdir:
        path = Path(workdir)
        config = path / "compose.json"
        config.write_text(json.dumps(compose_config(image, run_id)), encoding="utf-8")
        env_file = path / "empty.env"
        env_file.touch()

        def run(project: str, *args: str, **kwargs):
            return _run("compose", "--env-file", str(env_file), "-f", str(config),
                        "--project-name", project, *args, **kwargs)

        src, dst = projects
        cleaned = True
        try:
            print("[STEP] Build and start disposable source", flush=True)
            run(src, "up", "-d", "--wait", "--wait-timeout", "200", "--build", "backend", timeout=900)
            manifest = run(src, "exec", "-T", "backend", "python", "/app/scripts/verify_backup_restore.py",
                           "--probe", "seed", stdout=subprocess.PIPE).stdout
            json.loads(manifest)  # Reject a non-JSON probe before taking a backup.
            print("[PASS] Source fixture verified through subscriber REST sync and content API", flush=True)

            print("[STEP] Stop application writes and capture PostgreSQL plus upload volume", flush=True)
            run(src, "stop", "backend")
            with (path / "database.dump").open("wb") as target:
                run(src, "exec", "-T", "postgres", "pg_dump", "--format=custom", "-U", "postgres",
                    "channels", stdout=target)
            with (path / "uploads.tar").open("wb") as target:
                run(src, "run", "--rm", "-T", "--no-deps", "--entrypoint", "tar", "backend",
                    "-C", UPLOAD_DIR, "-cf", "-", ".", stdout=target)
            if not all((path / name).stat().st_size for name in ("database.dump", "uploads.tar")):
                raise RuntimeError("Backup file was empty")

            print("[STEP] Restore into a separate project with new database and upload volumes", flush=True)
            run(src, "down", "--volumes", "--remove-orphans")
            run(dst, "up", "-d", "--wait", "--wait-timeout", "180", *PG_INIT)
            with (path / "database.dump").open("rb") as source:
                run(dst, "exec", "-T", "postgres", "pg_restore", "--single-transaction", "--exit-on-error",
                    "--no-owner", "-U", "postgres", "-d", "channels", stdin=source)
            with (path / "uploads.tar").open("rb") as source:
                run(dst, "run", "--rm", "-T", "--no-deps", "--entrypoint", "tar", "backend",
                    "-C", UPLOAD_DIR, "--no-same-owner", "-xf", "-", stdin=source)
            run(dst, "up", "-d", "--wait", "--wait-timeout", "180", "--no-build", "backend")
            run(dst, "exec", "-T", "backend", "python", "/app/scripts/verify_backup_restore.py",
                "--probe", "verify", input=manifest)
        except (RuntimeError, ValueError, subprocess.SubprocessError, OSError):
            for project in projects:
                try:
                    run(project, "logs", "--no-color", "--tail", "30", "backend", timeout=30)
                except (subprocess.SubprocessError, OSError):
                    pass
            raise
        finally:
            for project in projects:
                try:
                    run(project, "down", "--volumes", "--remove-orphans", timeout=90)
                except (subprocess.SubprocessError, OSError):
                    cleaned = False
                    print(f"[WARN] Could not clean disposable project {project}", file=sys.stderr)
            # Ignore a missing image if startup failed before a build completed.
            try:
                if _image_exists(image):
                    _run("image", "rm", image, timeout=45, stdout=subprocess.DEVNULL)
            except (subprocess.SubprocessError, OSError):
                cleaned = False
                print(f"[WARN] Could not clean disposable image {image}", file=sys.stderr)
        if not cleaned:
            raise RuntimeError("One or more disposable projects were not cleaned")


def _image_exists(image: str) -> bool:
    return subprocess.run(
        ["docker", "image", "inspect", image], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        timeout=20, check=False,
    ).returncode == 0


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--probe", choices=("seed", "verify"), help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.probe:
        _probe(args.probe)
    else:
        run_drill()


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, ValueError, subprocess.SubprocessError, OSError) as exc:
        sys.exit(f"[FAIL] {exc}")
