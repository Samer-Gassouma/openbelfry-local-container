#!/usr/bin/env python3
"""OpenBelfry local container entrypoint.

Boots a complete, zero-config local OpenBelfry instance in one container:

  1. prepares /data (secrets, register, signer, dev-mail, setup, theme, apps)
  2. generates persistent local secrets on first boot
  3. starts the built-in local dev SMTP sink on 127.0.0.1:2525 (aiosmtpd); every mail
     is saved to /data/dev-mail and its recipient, subject and 6-digit code are printed
  4. starts belfry-signer on 127.0.0.1:8200 (SQLite + custody seed)
  5. configures belfry-onboarding for pure local mode (REGISTER=belfry, SIGNER=belfry,
     PASS_SIGNIN=belfry, local SMTP, no Odoo/Authentik/Keycast/relay)
  6. seeds the SQLite register on first boot with a local admin member via
     belfry_onboarding's own steward/register API
  7. starts uvicorn belfry_onboarding.app:app --host 0.0.0.0 --port 8100 --http h11
     and forwards SIGTERM/SIGINT to all child processes

`--seed` is an internal mode: the main process re-executes this file with --seed
so the seeding runs with the same environment in a short-lived process.
"""

from __future__ import annotations

import base64
import email
import email.policy
import html
import os
import re
import secrets
import signal
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

DATA_DIR = Path(os.environ.get("BELFRY_DATA_DIR", "/data"))
SECRETS_DIR = DATA_DIR / "secrets"
REGISTER_DIR = DATA_DIR / "register"
SIGNER_DIR = DATA_DIR / "signer"
DEV_MAIL_DIR = DATA_DIR / "dev-mail"
SETUP_DIR = DATA_DIR / "setup"
THEME_DIR = DATA_DIR / "theme"
APPS_DIR = DATA_DIR / "apps"

SMTP_HOST = "127.0.0.1"
SMTP_PORT = 2525
SIGNER_HOST = "127.0.0.1"
SIGNER_PORT = 8200
UVICORN_HOST = "0.0.0.0"
UVICORN_PORT = 8100

SIGNER_BINARY = "/usr/local/bin/belfry-signer"
BUNKER_RELAY = "ws://127.0.0.1:3080"

PRINT_LOCK = threading.Lock()


# ── filesystem & secrets ────────────────────────────────────────────────────────────────────
def ensure_dirs() -> None:
    for folder in (
        DATA_DIR,
        SECRETS_DIR,
        REGISTER_DIR,
        SIGNER_DIR,
        DEV_MAIL_DIR,
        SETUP_DIR,
        THEME_DIR,
        APPS_DIR,
    ):
        try:
            folder.mkdir(parents=True, exist_ok=True)
        except PermissionError:
            # The image creates these owned by 1000:0; a fresh volume normally inherits that.
            # If an operator mounted a root-owned directory, let the error surface clearly.
            raise SystemExit(
                f"OpenBelfry local: cannot create data directory {folder}. "
                "Make sure the /data volume is writable by UID 1000 / GID 0."
            )


def ensure_secret(name: str, factory) -> str:
    path = SECRETS_DIR / name
    if path.is_file():
        value = path.read_text(encoding="utf-8").strip()
        if value:
            return value
    value = factory()
    tmp = path.with_name(f".{name}.tmp")
    tmp.write_text(value + "\n", encoding="utf-8")
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    os.replace(tmp, path)
    return value


def clean_secret_files() -> None:
    # Remove leftover temp files from an interrupted first boot.
    for stale in SECRETS_DIR.glob(".*.tmp"):
        try:
            stale.unlink()
        except OSError:
            pass


# ── local dev SMTP sink ─────────────────────────────────────────────────────────────────────
def _message_text(msg) -> str:
    try:
        part = msg.get_body(preferencelist=("plain", "html"))
        if part is not None:
            text = part.get_content()
            if isinstance(text, bytes):
                text = text.decode("utf-8", "replace")
            if part.get_content_type() == "text/html":
                text = re.sub(r"(?is)<(script|style)\b.*?</\1>", "", text)
                text = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</li>|</h\d>", "\n", text)
                text = re.sub(r"<[^>]+>", "", text)
                text = html.unescape(text)
            return text
    except Exception:
        pass
    # Fallback: walk the parts
    for part in msg.walk():
        if part.is_multipart():
            continue
        try:
            if part.get_content_type() == "text/plain":
                text = part.get_content()
                if isinstance(text, bytes):
                    text = text.decode("utf-8", "replace")
                return text
        except Exception:
            continue
    return ""


def _find_code(subject: str, body: str) -> str:
    """Find the 6-digit verification code (subject first, then body, then '123 456')."""
    for text in (subject or "", body or ""):
        if not text:
            continue
        m = re.search(r"(?<!\d)(\d{6})(?!\d)", text)
        if m:
            return m.group(1)
        m = re.search(r"(?<!\d)(\d{3})[  ](\d{3})(?!\d)", text)
        if m:
            return m.group(1) + m.group(2)
    return ""


class DevMailHandler:
    """aiosmtpd handler: accepts any mail, saves it, prints code prominently."""

    async def handle_DATA(self, server, session, envelope):  # noqa: N802 (aiosmtpd API)
        try:
            raw = envelope.content
            if isinstance(raw, str):
                raw = raw.encode("utf-8", "replace")
            raw = bytes(raw or b"")
            stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
            path = DEV_MAIL_DIR / f"{stamp}-{secrets.token_hex(3)}.eml"
            path.write_bytes(raw)

            msg = email.message_from_bytes(raw, policy=email.policy.default)
            subject = str(msg.get("Subject", "") or "").strip()
            rcpts = list(envelope.rcpt_tos or [])
            to = ", ".join(rcpts) or str(msg.get("To", "") or "").strip()
            frm = str(msg.get("From", "") or "").strip()
            body = _message_text(msg)
            code = _find_code(subject, body)

            with PRINT_LOCK:
                print("\n" + "=" * 68, flush=True)
                print("  LOCAL DEV MAIL  (OpenBelfry local SMTP code catcher)", flush=True)
                print(f"  To:      {to}", flush=True)
                print(f"  From:    {frm}", flush=True)
                print(f"  Subject: {subject}", flush=True)
                if code:
                    print(f"  >>> 6-DIGIT CODE: {code} <<<", flush=True)
                else:
                    print("  (no 6-digit code in this message)", flush=True)
                print(f"  Saved:   {path}", flush=True)
                print("=" * 68 + "\n", flush=True)
        except Exception as exc:  # noqa: BLE001 — never reject a mail because the log failed
            with PRINT_LOCK:
                print(f"[dev-smtp] failed to record a message: {exc!r}", flush=True)
        return "250 Message accepted for delivery"


def start_dev_smtp():
    from aiosmtpd.controller import Controller

    controller = Controller(
        DevMailHandler(),
        hostname=SMTP_HOST,
        port=SMTP_PORT,
        ready_timeout=5.0,
        auth_required=False,
        auth_require_tls=False,
        enable_SMTPUTF8=True,
        data_size_limit=30_000_000,
    )
    controller.start()
    return controller


# ── environment wiring ──────────────────────────────────────────────────────────────────────
def configure_environment() -> dict[str, str]:
    host = os.environ.get("BELFRY_HOST", "127.0.0.1").strip() or "127.0.0.1"
    port = os.environ.get("BELFRY_PORT", "8180").strip() or "8180"
    public_url = (
        os.environ.get("ONBOARDING_PUBLIC_URL", "").strip().rstrip("/")
        or f"http://{host}:{port}"
    )
    domain = os.environ.get("BELFRY_DOMAIN", "localhost").strip() or "localhost"
    admin_email = (
        os.environ.get("BELFRY_ADMIN_EMAIL", "dev@belfry.local").strip() or "dev@belfry.local"
    )
    admin_name = os.environ.get("BELFRY_ADMIN_NAME", "Local Admin").strip() or "Local Admin"
    mail_from = (
        os.environ.get("BELFRY_MAIL_FROM", "noreply@belfry.local").strip()
        or "noreply@belfry.local"
    )
    community_name = (
        os.environ.get("BELFRY_COMMUNITY_NAME", "OpenBelfry Local").strip()
        or "OpenBelfry Local"
    )

    signer_token = ensure_secret("signer_token", lambda: secrets.token_hex(32))
    ensure_secret(
        "signer_master_key",
        lambda: base64.b64encode(secrets.token_bytes(32)).decode("ascii"),
    )
    ensure_secret("custody-seed", lambda: secrets.token_hex(32))
    session_secret = ensure_secret("session_secret", lambda: secrets.token_hex(32))
    hook_token = ensure_secret("hook_token", lambda: secrets.token_hex(32))

    env = os.environ
    env.update(
        {
            # Pure local register + own signer
            "REGISTER": "belfry",
            "REGISTER_PATH": str(REGISTER_DIR / "register.sqlite"),
            "SIGNER": "belfry",
            "SIGNER_URL": f"http://{SIGNER_HOST}:{SIGNER_PORT}",
            "SIGNER_TOKEN": signer_token,
            "PASS_SIGNIN": "belfry",
            # One local origin for UI, console, discovery and APIs
            "PUBLIC_URL": public_url,
            "ONBOARDING_PUBLIC_URL": public_url,
            "CONSOLE_URL": public_url,
            "NIP05_DOMAIN": domain,
            "BELFRY_DOMAIN": domain,
            "SITE_URL": "",
            # Mail
            "MAIL_FROM": mail_from,
            "SMTP_HOST": SMTP_HOST,
            "SMTP_PORT": str(SMTP_PORT),
            "SMTP_ENCRYPTION": "none",
            "SMTP_USER": "",
            "SMTP_PASSWORD": "",
            "MAIL_IN": "0",
            "MAILCHECK": "0",
            "AVATARS": "0",
            # Session signing / hooks
            "PASS_PAGE_SECRET": session_secret,
            "STEWARD_SESSION_SECRET": session_secret,
            "HOOK_TOKEN": hook_token,
            # Local-only: no optional external services
            "OSV_APPS": "0",
            "EXTRA_APPS": "",
            "IMAP": "0",
            "DEVICE_LISTS": "0",
            "OUTSIDE_MESSAGES": "0",
            "RELAY_URL": "",
            "COMMUNITY_RELAY_URL": "",
            "SESSION_RELAY_URL": "",
            "GROUPS_API_URL": "",
            "GROUPS_RELAY_URL": "",
            "GIT_MEMBERS_PATH": "",
            "GIT_PUBLIC_URL": "",
            "ISSUER_URL": "",
            "VERIFIER_URL": "",
            "MINT_URL": "",
            "ODOO_URL": "",
            "ODOO_API_KEY": "",
            "AUTHENTIK_URL": "",
            "AUTHENTIK_TOKEN": "",
            "KEYCAST_URL": "",
            "KEYCAST_ADMIN_TOKEN": "",
            "KEYCAST_SERVICE_TOKEN": "",
            "PUSH_GATEWAY_URL": "http://127.0.0.1:9",
            "HOMEPAGE_BLOSSOM_URL": "http://127.0.0.1:9",
            "HOMEPAGE_UPLOAD_URL": "http://127.0.0.1:9",
            "BELFRY_NSEC": "",
            "BUNKER_PUBLIC_RELAYS": BUNKER_RELAY,
            # Data dirs
            "SETUP_DIR": str(SETUP_DIR),
            "THEME_DIR": str(THEME_DIR),
            "APPS_DIR": str(APPS_DIR),
            # Local development conveniences
            "COMMUNITY_NAME": community_name,
            "API_CORS_ORIGINS": env.get("API_CORS_ORIGINS", "*"),
            "LOG_LEVEL": env.get("LOG_LEVEL", "info"),
            "PYTHONUNBUFFERED": "1",
        }
    )

    # Point pages/brand/skills at the copied upstream assets when present (the image has them).
    if Path("/app/content").is_dir():
        env["CONTENT_DIR"] = "/app/content"
    if Path("/app/brand").is_dir():
        env["BRAND_DIR"] = "/app/brand"
    if Path("/app/skills").is_dir():
        env["SKILLS_DIR"] = "/app/skills"

    env["BELFRY_ADMIN_EMAIL"] = admin_email
    env["BELFRY_ADMIN_NAME"] = admin_name
    env["BELFRY_RESOLVED_PUBLIC_URL"] = public_url
    return env


# ── child processes ─────────────────────────────────────────────────────────────────────────
def start_signer(env: dict[str, str]) -> subprocess.Popen:
    signer_env = dict(env)
    signer_env.update(
        {
            "SIGNER_LISTEN": f"{SIGNER_HOST}:{SIGNER_PORT}",
            "SIGNER_DB": str(SIGNER_DIR / "signer.sqlite3"),
            "SIGNER_TOKEN_FILE": str(SECRETS_DIR / "signer_token"),
            "SIGNER_MASTER_KEY_FILE": str(SECRETS_DIR / "signer_master_key"),
            "CUSTODY_SEED_FILE": str(SECRETS_DIR / "custody-seed"),
            "BUNKER_RELAYS": BUNKER_RELAY,
            "BUNKER_PUBLIC_RELAYS": BUNKER_RELAY,
            "SIGNER_OWN_DOMAIN": env.get("BELFRY_DOMAIN", "localhost"),
            "RUST_LOG": env.get("RUST_LOG", "info"),
        }
    )
    return subprocess.Popen([SIGNER_BINARY], env=signer_env)


def http_ok(url: str, timeout: float = 2.0) -> bool:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as response:
            return 200 <= response.status < 300
    except (urllib.error.URLError, OSError, ValueError):
        return False


def wait_for_http(
    url: str, proc: subprocess.Popen, name: str, timeout: float = 120.0
) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            raise RuntimeError(f"{name} exited early with status {proc.returncode}")
        if http_ok(url):
            return
        time.sleep(0.25)
    raise RuntimeError(f"{name} did not become healthy at {url} within {int(timeout)}s")


# ── seeding ─────────────────────────────────────────────────────────────────────────────────
def seed_register() -> int:
    """Seed the SQLite register with the default admin on first boot (idempotent)."""
    import logging

    logging.basicConfig(
        level=str(os.environ.get("LOG_LEVEL", "info")).upper(),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    admin_email = os.environ.get("BELFRY_ADMIN_EMAIL", "dev@belfry.local").strip()
    admin_name = os.environ.get("BELFRY_ADMIN_NAME", "Local Admin").strip()

    from belfry_onboarding import steward, stewards
    from belfry_onboarding.app import build_services
    from belfry_onboarding.settings import Settings

    settings = Settings()
    svc = build_services(settings)

    partners = svc.odoo.search_read("res.partner", [], ["id"], limit=1)
    passes = svc.odoo.search_read("belfry.pass", [], ["id"], limit=1)
    admins = stewards.emails(svc)

    if not partners and not passes:
        result = steward.add_steward(svc, admin_email, admin_name)
        pass_info = result["pass"]
        print(
            f"[seed] Created local admin {admin_email} ({admin_name}) — "
            f"pass {pass_info['pass_id']} {pass_info['state']}",
            flush=True,
        )
        return 0

    if not admins:
        result = steward.add_steward(svc, admin_email, admin_name)
        pass_info = result["pass"]
        print(
            f"[seed] Register had no admin; created {admin_email} ({admin_name}) — "
            f"pass {pass_info['pass_id']} {pass_info['state']}",
            flush=True,
        )
        return 0

    print(
        f"[seed] Register already initialised (admins: {', '.join(sorted(admins))})",
        flush=True,
    )
    return 0


def run_seed(env: dict[str, str]) -> None:
    seed_env = dict(env)
    seed_env.pop("BELFRY_LOCAL_UVICORN_SHIM", None)
    cwd = "/app" if Path("/app").is_dir() else None
    result = subprocess.run(
        [sys.executable, os.path.abspath(__file__), "--seed"],
        env=seed_env,
        cwd=cwd,
    )
    if result.returncode != 0:
        raise RuntimeError(f"register seeding failed (exit {result.returncode})")


# ── banner & lifecycle ──────────────────────────────────────────────────────────────────────
def print_banner(env: dict[str, str]) -> None:
    public = env.get("BELFRY_RESOLVED_PUBLIC_URL", "http://127.0.0.1:8180")
    admin = env.get("BELFRY_ADMIN_EMAIL", "dev@belfry.local")
    lines = [
        "",
        "=" * 68,
        "  OpenBelfry Local is ready",
        "=" * 68,
        f"  Home:            {public}/",
        f"  Discovery:       {public}/.well-known/belfry.json",
        f"  Sign in:         {public}/connect/authorize",
        f"  Admin Console:   {public}/console",
        f"  Apps Approval:   {public}/apps",
        f"  Health:          {public}/health",
        "",
        f"  Default local admin: {admin}",
        "  Sign-in codes are printed in the container logs:",
        "    docker logs -f openbelfry-local   (or: podman logs -f openbelfry-local)",
        f"  Dev SMTP sink:   {SMTP_HOST}:{SMTP_PORT} -> {DEV_MAIL_DIR}",
        f"  Data volume:     {DATA_DIR}",
        "=" * 68,
        "",
    ]
    with PRINT_LOCK:
        print("\n".join(lines), flush=True)


def stop_processes(procs: list[subprocess.Popen]) -> None:
    for proc in procs:
        if proc.poll() is None:
            try:
                proc.terminate()
            except OSError:
                pass
    deadline = time.monotonic() + 10.0
    for proc in procs:
        if proc.poll() is not None:
            continue
        remaining = max(0.1, deadline - time.monotonic())
        try:
            proc.wait(timeout=remaining)
        except subprocess.TimeoutExpired:
            try:
                proc.kill()
                proc.wait(timeout=2.0)
            except (OSError, subprocess.TimeoutExpired):
                pass


def main() -> int:
    if len(sys.argv) > 1 and sys.argv[1] == "--seed":
        return seed_register()

    ensure_dirs()
    clean_secret_files()
    env = configure_environment()

    controller = None
    signer_proc = None
    uvicorn_proc = None
    procs: list[subprocess.Popen] = []

    stopping = threading.Event()

    def on_signal(signum, _frame):
        stopping.set()

    signal.signal(signal.SIGTERM, on_signal)
    signal.signal(signal.SIGINT, on_signal)

    try:
        controller = start_dev_smtp()
        print(
            f"[entrypoint] local dev SMTP sink listening on {SMTP_HOST}:{SMTP_PORT} "
            f"(messages saved to {DEV_MAIL_DIR})",
            flush=True,
        )

        signer_proc = start_signer(env)
        procs.append(signer_proc)
        wait_for_http(
            f"http://{SIGNER_HOST}:{SIGNER_PORT}/health", signer_proc, "belfry-signer"
        )
        print("[entrypoint] belfry-signer is healthy on 127.0.0.1:8200", flush=True)

        run_seed(env)

        uvicorn_env = dict(env)
        uvicorn_env["BELFRY_LOCAL_UVICORN_SHIM"] = "1"
        uvicorn_cmd = [
            sys.executable,
            "-m",
            "uvicorn",
            "belfry_onboarding.app:app",
            "--host",
            UVICORN_HOST,
            "--port",
            str(UVICORN_PORT),
            "--http",
            "h11",
        ]
        cwd = "/app" if Path("/app").is_dir() else None
        uvicorn_proc = subprocess.Popen(uvicorn_cmd, env=uvicorn_env, cwd=cwd)
        procs.append(uvicorn_proc)
        wait_for_http(
            f"http://127.0.0.1:{UVICORN_PORT}/health", uvicorn_proc, "belfry-onboarding"
        )

        print_banner(env)

        while not stopping.is_set():
            if uvicorn_proc.poll() is not None:
                print(
                    f"[entrypoint] uvicorn exited with status {uvicorn_proc.returncode}",
                    flush=True,
                )
                return uvicorn_proc.returncode or 1
            if signer_proc.poll() is not None:
                print(
                    f"[entrypoint] belfry-signer exited with status {signer_proc.returncode}",
                    flush=True,
                )
                return signer_proc.returncode or 1
            time.sleep(0.2)

        print("[entrypoint] shutting down...", flush=True)
        return 0
    except Exception as exc:  # noqa: BLE001 — log and exit non-zero so the runtime restarts
        print(f"[entrypoint] fatal: {exc}", file=sys.stderr, flush=True)
        return 1
    finally:
        stop_processes(procs)
        if controller is not None:
            try:
                controller.stop()
            except Exception:
                pass


if __name__ == "__main__":
    sys.exit(main())
