# OpenBelfry Local Container

A clean, self-contained, zero-config local OpenBelfry instance in **one container**:

- real **belfry-onboarding** (FastAPI, `services/onboarding`)
- real **belfry-signer** (Rust, `services/signer`) on SQLite
- built-in **local dev SMTP sink** that catches every outgoing mail and prints the 6-digit
  sign-in codes straight to the container logs

No `.env` file, no manual secrets, no Odoo, Authentik, Keycast, Postgres, Redis or external SMTP
server needed. On first boot the entrypoint creates persistent secrets in `/data/secrets` and
seeds the SQLite register with a default admin member (`dev@belfry.local`).

Upstream code is cloned and built from
[`open-belfry/server`](https://github.com/open-belfry/server) (configurable via build args), so
the image always runs the real services.

## Quick start (one command)

### Docker

```bash
docker compose up -d --build
```

### Podman

```bash
podman compose up -d --build
```

Both use `compose.yaml` and build the image from `Dockerfile` (`Containerfile` is a symlink to
the same file, so Podman finds it automatically).

Check status / follow logs:

```bash
docker logs -f openbelfry-local      # or: podman logs -f openbelfry-local
```

Or use the helper script (auto-detects Docker or Podman):

```bash
./run.sh up       # build + start, wait until healthy
./run.sh logs     # follow logs (sign-in codes appear here)
./run.sh status   # container state + endpoint checks
./run.sh down     # stop + remove container (keeps /data volume)
./run.sh reset    # remove container + volume, then start fresh (asks to confirm)
```

### Single container without Compose

Docker:

```bash
docker build -t openbelfry-local .
docker volume create openbelfry-data
docker run -d --name openbelfry-local \
  -p 8180:8100 \
  -e BELFRY_PORT=8180 \
  -e BELFRY_ADMIN_EMAIL=dev@belfry.local \
  -v openbelfry-data:/data \
  --restart unless-stopped \
  openbelfry-local
```

Podman:

```bash
podman build -t openbelfry-local .
podman volume create openbelfry-data
podman run -d --name openbelfry-local \
  -p 8180:8100 \
  -e BELFRY_PORT=8180 \
  -e BELFRY_ADMIN_EMAIL=dev@belfry.local \
  -v openbelfry-data:/data \
  --restart unless-stopped \
  openbelfry-local
```

`BELFRY_PORT` is the **host** port used when the entrypoint builds local URLs
(`http://127.0.0.1:<BELFRY_PORT>`); keep it in sync with the `-p` mapping.

### Build args

| Arg | Default | Meaning |
| --- | --- | --- |
| `BELFRY_SERVER_REPO` | `https://github.com/open-belfry/server.git` | Upstream server repo to clone |
| `BELFRY_SERVER_REF` | `main` | Branch, tag or commit to build |

Example:

```bash
docker build --build-arg BELFRY_SERVER_REF=main -t openbelfry-local .
# or
docker compose build --build-arg BELFRY_SERVER_REF=main
```

## Default local URLs

With the default port mapping (`8180:8100`):

| What | URL |
| --- | --- |
| Home | http://127.0.0.1:8180/ |
| Discovery (`belfry.json`) | http://127.0.0.1:8180/.well-known/belfry.json |
| Sign in | http://127.0.0.1:8180/connect/authorize |
| Admin Console | http://127.0.0.1:8180/console |
| Apps Approval | http://127.0.0.1:8180/apps |
| Health | http://127.0.0.1:8180/health |
| Login page | http://127.0.0.1:8180/login |

## Sign in as the local admin

1. Open http://127.0.0.1:8180/login (or http://127.0.0.1:8180/console → **Sign in**).
2. Enter the default admin address: **`dev@belfry.local`**.
3. Grab the **6-digit code** from the container logs:

   ```bash
   docker logs -f openbelfry-local      # or: podman logs -f openbelfry-local
   ```

   Every mail is printed prominently:

   ```
   ====================================================================
     LOCAL DEV MAIL  (OpenBelfry local SMTP code catcher)
     To:      dev@belfry.local
     From:    OpenBelfry Local <noreply@belfry.local>
     Subject: 123456 is your OpenBelfry Local code
     >>> 6-DIGIT CODE: 123456 <<<
     Saved:   /data/dev-mail/20261221T221951652943Z-b0370e.eml
   ====================================================================
   ```

   Messages are also saved as `.eml` files in `/data/dev-mail` inside the container:

   ```bash
   docker exec openbelfry-local ls -lt /data/dev-mail
   docker exec openbelfry-local cat /data/dev-mail/<file>.eml
   ```

4. Enter the code. You are signed in with a console session, so `http://127.0.0.1:8180/console`
   and `http://127.0.0.1:8180/apps` show the admin views.

No SMTP server or auth is needed: the in-process `aiosmtpd` sink listens on `127.0.0.1:2525`
inside the container, accepts any message without auth/TLS, and captures the sign-in codes
(same `/me/login`, `/connect` and `belfry.key.code` flow as upstream).

## Configuration

Most people need none of these. Set them in `compose.yaml`, `-e` on `docker/podman run`, or the
environment before `up`:

| Variable | Default | Meaning |
| --- | --- | --- |
| `BELFRY_PORT` | `8180` | Host port used in generated local URLs |
| `BELFRY_HOST` | `127.0.0.1` | Host used in generated local URLs |
| `BELFRY_ADMIN_EMAIL` | `dev@belfry.local` | Default admin seeded on first boot |
| `BELFRY_ADMIN_NAME` | `Local Admin` | Display name of the default admin |
| `BELFRY_DOMAIN` | `localhost` | NIP-05 / belfry domain (`NIP05_DOMAIN`) |
| `BELFRY_COMMUNITY_NAME` | `OpenBelfry Local` | Community name shown in the UI and mails |
| `BELFRY_MAIL_FROM` | `noreply@belfry.local` | Sender of outgoing local mails |
| `API_CORS_ORIGINS` | `*` | CORS origins for `/api/*` (NIP-98 only, no cookies) |
| `LOG_LEVEL` | `info` | Python service log level |
| `RUST_LOG` | `info` | belfry-signer log level |
| `ONBOARDING_PUBLIC_URL` | `http://<BELFRY_HOST>:<BELFRY_PORT>` | Advanced override of the public URL |

The container is configured internally for pure local mode:
`REGISTER=belfry`, `SIGNER=belfry`, `PASS_SIGNIN=belfry`, `SIGNER_URL=http://127.0.0.1:8200`,
`SMTP_HOST=127.0.0.1`, `SMTP_PORT=2525`, `SMTP_ENCRYPTION=none`, local SQLite files under
`/data`, and no Odoo/Authentik/Keycast/relay/mint/issuer endpoints.

### Persistent data

A named volume `belfry-data` is mounted at `/data`:

```
/data/secrets/        signer_token, signer_master_key, custody-seed, session_secret, hook_token
/data/register/       register.sqlite (partners, passes, codes, ...)
/data/signer/         signer.sqlite3 (signer accounts / connections)
/data/dev-mail/       every captured mail as .eml
/data/setup|theme|apps
```

Secrets are generated once on first boot and reused on every restart. To start from scratch:

```bash
./run.sh reset          # or: docker compose down -v && docker compose up -d --build
```

## Pointing the companion apps at it

The local belfry advertises everything through
http://127.0.0.1:8180/.well-known/belfry.json (`sign_in.connect.authorize/token/logout`,
`api.base`, `relays.signer`, …).

### openbelfry-mcp

`openbelfry-mcp` accepts a full local URL as the belfry origin (and reads
`OPENBELFRY_DOMAIN`):

```bash
cd /home/ivan/openbelfry-dev-kit/openbelfry-mcp
OPENBELFRY_DOMAIN=http://127.0.0.1:8180 \
  node dist/cli.js setup --belfry http://127.0.0.1:8180 --write-config
```

- Discovery: `http://127.0.0.1:8180/.well-known/belfry.json`
- Browser sign-in: `http://127.0.0.1:8180/connect/authorize`
- Callback: `http://127.0.0.1:43123/callback`
- App approval page it prints: `http://127.0.0.1:8180/apps`

Sign in in the browser as `dev@belfry.local` using the code printed in the container logs
(see the relay note below about approving the app).

For manual MCP client config, pass `OPENBELFRY_DOMAIN=http://127.0.0.1:8180` in the server
environment (for example in `.mcp.json`):

```json
{
  "mcpServers": {
    "openbelfry": {
      "command": "node",
      "args": ["/home/ivan/openbelfry-dev-kit/openbelfry-mcp/dist/cli.js"],
      "env": { "OPENBELFRY_DOMAIN": "http://127.0.0.1:8180" }
    }
  }
}
```

### openbelfry-nextjs-starter

The starter currently discovers via **`https://<NEXT_PUBLIC_BELFRY_DOMAIN>/.well-known/belfry.json`**
(a bare host, optionally with port). This container serves plain HTTP on
`http://127.0.0.1:8180`, so put a local HTTPS front in front of it (or terminate TLS with your
preferred proxy) and point the starter's domain at that HTTPS host:

```bash
# Example with Caddy on https://localhost:8443 -> container http://127.0.0.1:8180
caddy reverse-proxy --from https://localhost:8443 --to http://127.0.0.1:8180
```

Then in `openbelfry-nextjs-starter/.env.local`:

```bash
NEXT_PUBLIC_BELFRY_DOMAIN=localhost:8443          # HTTPS discovery host (Caddy front)
NEXT_PUBLIC_APP_URL=http://localhost:3000         # callback: http://localhost:3000/api/auth/callback
BELFRY_CLIENT_ID=openbelfry-nextjs-starter
SESSION_SECRET=$(openssl rand -hex 32)
NEXT_PUBLIC_BELFRY_DEMO_MODE=false
```

Start it with `npm run dev` and open http://localhost:3000. Discovery returns the belfry's
connect endpoints (`http://127.0.0.1:8180/connect/authorize`, `/connect/token`), which the
starter accepts (`http` URLs are allowed for local origins), and `http://localhost:3000/api/auth/callback`
is allowed by Belfry's app identity (`http` for `localhost` / `127.0.0.1`). If Node rejects the
local HTTPS certificate, trust the Caddy/mkcert CA (`NODE_EXTRA_CA_CERTS`) for local development.

## How it works

`entrypoint.py` runs as PID 1 (as UID `1000:0`):

1. Creates `/data/secrets`, `/data/register`, `/data/signer`, `/data/dev-mail`, `/data/setup`,
   `/data/theme`, `/data/apps`.
2. Generates persistent secrets if missing: `signer_token`, `signer_master_key` (32 random
   bytes, base64 — Keycast/belfry-signer format), `custody-seed` (64 hex), `session_secret`,
   `hook_token`.
3. Starts the local dev SMTP sink (`aiosmtpd`) on `127.0.0.1:2525`.
4. Starts `/usr/local/bin/belfry-signer` on `127.0.0.1:8200` with
   `SIGNER_DB=/data/signer/signer.sqlite3`, the secret files, and
   `BUNKER_RELAYS=BUNKER_PUBLIC_RELAYS=ws://127.0.0.1:3080`; waits for `/health`.
5. Configures belfry-onboarding env for pure local mode and seeds the SQLite register on first
   boot (only if empty) with the default admin using belfry_onboarding's own
   `steward.add_steward` / register API.
6. Starts `uvicorn belfry_onboarding.app:app --host 0.0.0.0 --port 8100 --http h11`, waits for
   `/health`, prints the startup banner, and forwards `SIGTERM`/`SIGINT` cleanly to the signer
   and uvicorn.

Healthcheck (Dockerfile + compose) calls `http://127.0.0.1:8100/health` inside the container.

### Single-origin shim

Upstream expects the console host (`CONSOLE_URL`, e.g. `belfry.<domain>`) and the public host
to differ. Here both are `http://127.0.0.1:8180` so `/console`, `/apps` and
`/connect/authorize` work on one origin. When the Host matches `CONSOLE_URL`, upstream
`console.map_host` rewrites paths by prefixing `/console`; `shim/sitecustomize.py` (loaded only
in the uvicorn process via `BELFRY_LOCAL_UVICORN_SHIM=1`) exempts `/health` so the healthcheck
and `GET /health` stay 200. No upstream files are modified.

## Notes & limitations

- **Local development only.** The SMTP sink accepts unauthenticated mail on container loopback
  and the service runs over plain HTTP. Do not expose port 8180 to the internet or reuse these
  secrets outside local development.
- **No Nostr relay is bundled.** The signer points its bunker at `ws://127.0.0.1:3080` as
  configured, so its own `/health` reports the bunker as disconnected and community-relay-backed
  features (publishing accounts/app-approval events kind 8550/8551/8552, NIP-46 sessions, chat)
  are inactive. Local sign-in, code mail, the console, `/apps` page and the local register work
  immediately. To approve an app for `openbelfry-nextjs-starter` / `openbelfry-mcp` you need a
  community relay (upstream `infra/` runs one) plus `RELAY_URL`/`BELFRY_NSEC`.
- **`/connect/authorize` PKCE check.** Upstream requires `code_challenge_method=S256` with a
  `code_challenge` of at least 43 characters. A request with `code_challenge=test` gets HTTP 400
  with a valid HTML error page; a real PKCE S256 challenge gets HTTP 200 with the sign-in page.
- `compose.yaml` sets `build.network: host` so build-time `git clone` / `apt-get` / `cargo` use
  the host's DNS (needed on hosts whose container bridge cannot reach a Tailscale/corporate
  resolver). It works with Docker and Podman.
