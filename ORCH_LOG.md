# ORCH_LOG — OpenBelfry Local Container

Date: 2026-12-21 (UTC/local times as noted)

## 1. Inspection (read-only)

Inspected the real OpenBelfry code to derive exact configuration and seeding behavior:

- Local checkout: `/home/ivan/openbelfry/server` (branch `feat/ai-guardrail`, read-only; nothing
  modified).
- Upstream build target: `https://github.com/open-belfry/server.git` branch `main`, commit
  `f36a4d9b6ec1935301db2854f20e2d7f61aab44d` (cloned to `/tmp/belfry-remote-main` for inspection;
  note it differs from the local feature branch, so the entrypoint targets upstream `main` APIs).
- Read: `services/onboarding/belfry_onboarding/{settings,register,mailer,mail,discovery,app,core,steward,stewards,console,connect,passlogin,mypass,apps,pages,setup,signerguard,dbcheck}.py`,
  `services/onboarding/{pyproject.toml,Dockerfile}`, `services/signer/{src/main.rs,src/api.rs,src/keys.rs,src/vault.rs,Dockerfile}`,
  and upstream infra compose/manage scripts.

Key findings used in the build:

- Pure local mode needs `REGISTER=belfry`, `SIGNER=belfry`, `PASS_SIGNIN=belfry`,
  `SIGNER_TOKEN` (>= 16 chars), `PASS_PAGE_SECRET` (console session signing), `HOOK_TOKEN`
  (required setting), and `REGISTER_PATH` on a writable local disk.
- Outgoing mail (`Mailer`) uses `SMTP_HOST`, `SMTP_PORT`, `SMTP_ENCRYPTION` (`none`),
  `SMTP_USER`, `MAIL_FROM`; an empty `SMTP_HOST` or `mailpit` counts as "no provider".
- `belfry-signer` needs `SIGNER_LISTEN`, `SIGNER_DB`, `SIGNER_TOKEN_FILE`,
  `SIGNER_MASTER_KEY_FILE` (32 random bytes base64), `CUSTODY_SEED_FILE` (64 hex),
  `BUNKER_RELAYS`, `BUNKER_PUBLIC_RELAYS`; `/health` returns 200 even when the bunker is
  disconnected (`status: degraded`).
- Admin seeding: `steward.add_steward(svc, email, name)` -> `steward_pass` -> register
  `belfry_steward_pass` -> `core.activate_free_pass` -> signer preload (derives key from
  custody seed) -> active pass + `belfry_steward=True` on the partner.
- Single-origin detail: with `CONSOLE_URL=http://127.0.0.1:8180`, upstream `console.map_host`
  rewrites non-allow-listed paths (including `/health`) to `/console/...` when the Host
  matches. Added a runtime-only shim (`shim/sitecustomize.py`, active only in the uvicorn
  process) that exempts `/health`; upstream source is untouched.
- `GET /connect/authorize` enforces PKCE S256 with a `code_challenge` >= 43 chars; the sample
  URL with `code_challenge=test` intentionally returns HTTP 400 with a valid HTML error page.

## 2. Files created

- `Dockerfile` — multi-stage: `rust:1.93-slim-bookworm` clones upstream ref, builds
  `belfry-signer` (`cargo build --release --locked`); `python:3.12-slim` installs
  `git` + `curl`, installs upstream `services/onboarding` with `pip install --no-cache-dir .`,
  copies `content/`, `brand/`, `skills/`, the signer binary, `entrypoint.py` and the shim;
  creates writable `/data` and `/app` owned `1000:0`; `USER 1000:0`; `EXPOSE 8100`;
  `HEALTHCHECK` on `http://127.0.0.1:8100/health`; `ENTRYPOINT ["python3", "/app/entrypoint.py"]`.
- `Containerfile` — symlink to `Dockerfile` (Podman auto-discovery).
- `entrypoint.py` — dirs + persistent secrets; local `aiosmtpd` sink on `127.0.0.1:2525` saving
  mails to `/data/dev-mail` and printing recipient/subject/6-digit code; starts signer on
  `127.0.0.1:8200` and waits for `/health`; configures local onboarding env; seeds admin via
  belfry_onboarding's own API in a `--seed` child; starts uvicorn on `0.0.0.0:8100 --http h11`
  and waits for `/health`; prints startup banner; forwards SIGTERM/SIGINT to children.
- `shim/sitecustomize.py` — keeps `/health` un-rewritten on the single local origin.
- `compose.yaml` — service `belfry`, `container_name: openbelfry-local`, build `.` (with
  `build.network: host`), ports `8180:8100`, env `BELFRY_PORT=8180`,
  `BELFRY_ADMIN_EMAIL=dev@belfry.local`, volume `belfry-data:/data`,
  `restart: unless-stopped`, healthcheck on `127.0.0.1:8100/health`.
- `run.sh` — executable helper (Docker/Podman auto-detect) with `up|down|logs|status|reset`.
- `.dockerignore`, `.gitignore`.
- `README.md` — quick start, single-container commands, URLs, sign-in instructions,
  configuration, companion app pointers, how it works, limitations.

## 3. Build

Command (first attempt):

```
docker compose up -d --build
```

Result: failed in the base-image package install step because the Docker bridge container
namespace could not reach the host's DNS resolver (`nameserver 100.100.100.100`, Tailscale
MagicDNS): `Temporary failure resolving 'deb.debian.org'`. Verified host networking resolves
correctly (`docker run --network host ... getent hosts deb.debian.org` OK).

Mitigation: added `build.network: host` in `compose.yaml` (valid Compose spec for the build's
RUN instructions; works with Docker and Podman).

Command (second attempt):

```
docker compose up -d --build
```

Result: success.

- Image: `openbelfry-local:latest`, size `569MB`, image id `15c0d15c1797`
- Container: `openbelfry-local`, user `1000:0`
- Upstream cloned during build: `open-belfry/server` `main` (`f36a4d9b6ec1935301db2854f20e2d7f61aab44d`)
- Startup logs confirmed:
  - local dev SMTP sink listening on `127.0.0.1:2525`
  - `belfry-signer up listen=127.0.0.1:8200 seed="unlocked"`
  - `[seed] Created local admin dev@belfry.local (Local Admin) — pass 1 active`
  - `Uvicorn running on http://0.0.0.0:8100`
  - startup banner printed with all local URLs
- Docker health status: `healthy`; `docker inspect`: `status=running health=healthy user=1000:0`

## 4. Verification

All checks run against the live container on port 8180.

| # | Check | Command | Result |
| --- | --- | --- | --- |
| 1 | Health | `curl -fsS http://127.0.0.1:8180/health` | HTTP 200, `{"status":"ok"}` |
| 2 | Discovery | `curl -fsS http://127.0.0.1:8180/.well-known/belfry.json` | HTTP 200, valid JSON (`name: OpenBelfry Local`, `domain: localhost`, `console: http://127.0.0.1:8180`, `sign_in.connect.authorize: http://127.0.0.1:8180/connect/authorize`, `api.base: http://127.0.0.1:8180/api/v1`, `mail.from: noreply@belfry.local`) |
| 3 | Home | `curl -fsS http://127.0.0.1:8180/` | HTTP 200, `text/html` |
| 4 | Authorize (spec URL) | `/connect/authorize?client_id=test&redirect_uri=http://127.0.0.1:43123/callback&response_type=code&code_challenge=test&code_challenge_method=S256` | HTTP 400 with valid HTML error page (upstream PKCE check requires a >=43-char challenge; `code_challenge=test` is 4 chars) |
| 4b | Authorize (valid S256 PKCE) | same URL with 43-char base64url challenge | HTTP 200, `text/html` sign-in page |
| 5 | Console | `GET /console` | HTTP 200 HTML |
| 6 | Apps | `GET /apps` | HTTP 200 HTML |
| 7 | Login | `GET /login` -> `/me/login` | 303 -> HTTP 200 login page |

### Real sign-in code flow (local SMTP sink + seeded admin)

1. `GET /login` (cookie jar) → `GET /me/login` → extracted `flow` + `csrf`.
2. `POST /me/login/send` with `{"email":"dev@belfry.local"}` → HTTP 200 `{"to":"dev@belfry.local"}`.
3. Container logs printed the captured mail:
   - To: `dev@belfry.local`
   - Subject: `606226 is your OpenBelfry Local code`
   - `>>> 6-DIGIT CODE: 606226 <<<`
   - saved to `/data/dev-mail/20261221T221951652943Z-b0370e.eml`
4. `POST /me/login/verify` with code `606226` → HTTP 200 `{"next":"in","to":"/"}` and set
   `belfry_console` session cookie.
5. `GET /console` with session → HTTP 200 admin console HTML (contains `Local Admin`,
   `dev@belfry.local`, `Members`, `Status`).
6. `GET /apps` with session → HTTP 200 Apps admin page.

### Restart / persistence

- `docker compose restart` → container returned to `healthy`.
- Logs after restart: `[seed] Register already initialised (admins: dev@belfry.local)` (no
  duplicate admin), signer came back with the same account, clean shutdown was logged
  (`[entrypoint] shutting down...` / `Application shutdown complete`).
- `curl -fsS http://127.0.0.1:8180/health` → `{"status":"ok"}`.
- `./run.sh status` reported `healthy` and HTTP 200 for `/health`, `/.well-known/belfry.json`,
  `/`, `/console`, `/apps`.

## 5. Final state

- Container `openbelfry-local` left running on port 8180 (`0.0.0.0:8180->8100/tcp`), healthy.
- Existing running containers and tmux session `openbelfry-hq` were not touched.
- Repository initialized on branch `main` and committed (see `git log`).

Known notes carried into `README.md`:

- No community/bunker Nostr relay is bundled; `/health` and local sign-in/console/apps page
  work, while relay-backed app approvals (kind 8550/8551/8552) require a relay.
- `/connect/authorize` with `code_challenge=test` returns the upstream PKCE validation HTML
  error (400); a valid 43+ char S256 challenge returns 200.
