# NetWatch AI

**Real-Time Single-Host Network Operations Center (NOC) & Observability Dashboard**

NetWatch AI is a production-conscious, low-overhead network monitoring system engineered for high-fidelity single-host telemetry, active connection auditing, LAN device discovery, and protocol rate analytics.

---

## Key Features

- **Live System & Throughput Telemetry:** Real-time host bandwidth, CPU, memory, drive metrics, and hardware adapter counters via psutil.
- **Autonomous Deterministic Latency:** Periodic non-blocking ICMP/UDP probes tracking reachability, packet loss, and jitter.
- **Real Active Connection Inspector:** Dynamic socket state mapping (TCP/UDP, IPv4/IPv6, process names, PIDs) using host socket tables without remote port scanning.
- **LAN Device Discovery:** Zero-privilege ARP table inspection and targeted subnet ICMP sweeping with MAC deduplication.
- **Packet & Protocol Analytics:** Lightweight Layer-3/4 packet metadata inspection (TCP, UDP, ICMP, DNS subsets) using Scapy (Npcap-supported) without storing payload contents.
- **Alert State Machine & Health Scoring:** Deterministic severity levels (`INFO`, `MEDIUM`, `WARNING`, `CRITICAL`), deduplication, and composite network health calculations.
- **Threat Indicators:** Rules that flag port scans, network sweeps, connection bursts and failures, unusual traffic, and SYN floods, each with evidence and the harmless causes to rule out. They mark patterns to check, not confirmed attacks.
- **Autonomous SQLite WAL Persistence:** High-performance write-ahead logging with bounded retention and fast recovery.
- **Production-Hardened Security:** Fail-closed operator key authentication in every environment, HttpOnly session cookies, single-use WebSocket tickets, authenticated telemetry stream, per-client rate limiting, CSRF origin checks on operator actions, single-worker PID locks, and strict CORS.

---

## Tech Stack

- **Backend:** Python 3.11+, FastAPI, Uvicorn, SQLAlchemy, SQLite (WAL mode), psutil, Scapy.
- **Frontend:** React 19, TypeScript, Vite, Recharts, Lucide Icons, Vanilla CSS (Geist & JetBrains Mono typography).

---

## Getting Started

### Quick Start (Windows)
Double-click [`start_servers.bat`](start_servers.bat) or run:
```cmd
start_servers.bat
```
This automatically boots both the FastAPI backend and Vite frontend dev servers in dedicated windows. Development uses its own database, `%LOCALAPPDATA%\NetWatch\dev\netwatch-dev.db`, never the production one. Real monitoring runs through `run_production.bat`.

Both servers listen on this PC only. To open the dashboard from another device, start them with `start_servers.bat --lan`. That is plain HTTP, so anyone on the same network can read the operator key when someone signs in. For other devices, prefer production mode with HTTPS ([docs/DEPLOYMENT.md](docs/DEPLOYMENT.md)).

### 1. Prerequisites
- Python 3.12
- Node.js 22 & npm
- *(Optional on Windows)* [Npcap](https://npcap.com/) for raw packet capture.

### 2. Backend Setup
```bash
# Create and activate virtual environment
python -m venv venv
# On Windows:
.\venv\Scripts\activate
# On Linux/macOS:
source venv/bin/activate

# Install dependencies
pip install -r backend/requirements.txt -c backend/constraints.txt

# Create backend/.env with a generated operator key (required: auth is fail-closed)
python -c "import secrets; open('backend/.env','a',encoding='utf-8').write('NETWATCH_API_KEY=' + secrets.token_urlsafe(32) + '\n')"

# Run backend server
python -m backend.run
```

The generated key is printed nowhere by that command; read it back from `backend/.env` (or generate and print one with `python -c "import secrets; print(secrets.token_urlsafe(32))"`). Paste it into the dashboard's key dialog to sign in.

### 3. Frontend Setup
```bash
cd frontend
npm ci
npm run dev
```
Open `http://localhost:5173` in your browser.

The backend binds to `127.0.0.1` by default, and so does the Vite dev server.
To let other devices open the dashboard at `http://<this-PC-IP>:5173`, start
`run_frontend.bat --lan` (or `npm run dev -- --host 0.0.0.0`): the Vite dev
server then proxies `/api` and `/ws` to the backend over plain HTTP. Add that
origin to `NETWATCH_CORS_ORIGINS`: sign-in, sign-out, WebSocket handshakes and
operator actions from a browser at any origin not listed there are refused.
Set `NETWATCH_HOST=0.0.0.0` only if other machines must call the API directly,
and then with HTTPS: production refuses plain HTTP on a network address unless
`NETWATCH_ALLOW_PLAINTEXT_NETWORK=1`.

### Production

`run_production.bat` serves the API and the built dashboard from one process, with HTTPS when a certificate is set. Installation, certificates, backups, updates and rollback are in the [deployment guide](docs/DEPLOYMENT.md). How the parts fit together is in [ARCHITECTURE.md](docs/ARCHITECTURE.md).

### 4. Running Tests
```bash
pip install -r backend/requirements-dev.txt -c backend/constraints.txt
python -m pytest backend/tests

cd frontend
npm run lint
npm test
npm run build      # includes the TypeScript type-check
npm run test:e2e   # needs the build and Microsoft Edge
```
The same checks run in GitHub Actions on every push to `main` and on pull requests. See [TESTING.md](docs/TESTING.md).

---

## Operational Configuration

Environment variables can be set directly, via deployment scripts, or through a local `backend/.env` file (the backend loads `backend/.env`, not the repository root; see [`.env.example`](.env.example) for the template). Real process environment variables always take precedence over the file.

> **Security model — fail-closed.** Authentication is enforced in every environment. If `NETWATCH_API_KEY` is unset, all API requests and WebSocket connections are denied (HTTP 403). There is no development bypass. Only the dashboard files and the minimal probes `/api/health` and `/api/health/ready` are public by default; API docs (`/docs`, `/redoc`, `/openapi.json`) are public only when `NETWATCH_ENABLE_DOCS` is enabled, and are off by default in production.

The operator key is exchanged once for a signed, `HttpOnly` session cookie (`POST /api/auth/session`). JavaScript never reads or stores the key. Sessions are tracked server-side, so `DELETE /api/auth/session` revokes the exact session and `POST /api/auth/logout-all` invalidates every outstanding session immediately. Both also close the live WebSockets those sessions opened, and a WebSocket closes when its session expires. The live WebSocket authenticates with that cookie on same-origin handshakes, or with a short-lived, single-use ticket (`POST /api/auth/ws-ticket`) that is passed as `?ticket=`. The raw key is never placed in a URL, so it cannot leak through proxy or access logs. Non-browser clients may still send the `X-NetWatch-Key` header directly.

Optional hardening: set `NETWATCH_TOTP_SECRET` to require an RFC 6238 one-time code for browser logins (generate one with `python -c "from backend.core.totp import generate_secret; print(generate_secret())"`), and set `NETWATCH_REDIS_URL` (needs `pip install redis`) to keep sign-ins, rate limits and lockouts across restarts. NetWatch always runs as one process per database.

| Variable | Default | Description |
| :--- | :--- | :--- |
| `NETWATCH_ENV` | `development` | `development` or `production`. In `production` the app refuses to boot without an API key. |
| `NETWATCH_API_KEY` | *(unset — all access denied)* | Shared operator secret. Required for every API read/write and the WebSocket. The browser exchanges it for a session cookie; scripts may send it as `X-NetWatch-Key`. Generate with `python -c "import secrets; print(secrets.token_urlsafe(32))"`. |
| `NETWATCH_API_KEY_PREVIOUS` | *(empty)* | Comma-separated old key(s) accepted during rotation. Remove once clients have migrated. |
| `NETWATCH_TOTP_SECRET` | *(empty)* | Base32 TOTP secret. When set, browser logins must include a valid 6-digit code. Header-key automation is unaffected. |
| `NETWATCH_LOGIN_MAX_ATTEMPTS` | `5` | Failed browser logins before a temporary lockout. A browser that has signed in before is counted on its own; all others are counted per client IP. |
| `NETWATCH_LOGIN_LOCKOUT_SECONDS` | `900` | Lockout duration in seconds. |
| `NETWATCH_LOGIN_GLOBAL_MAX_ATTEMPTS` | `0` | Optional failed-login cap across all IPs (`0` disables it). Browsers that have signed in before are exempt. |
| `NETWATCH_REDIS_URL` | *(empty)* | Optional Redis URL, so sign-ins, rate limits and lockouts survive a restart. Falls back to memory if unreachable. |
| `NETWATCH_ENABLE_DOCS` | on in dev, off in production | Serve `/docs`, `/redoc`, and `/openapi.json`. Disabled docs return 404. |
| `NETWATCH_SERVE_DASHBOARD` | off in dev, on in production | Serve the built dashboard from `frontend/dist`. |
| `NETWATCH_PUBLIC_HEALTH` | `true` | Expose the minimal `/api/health` and `/api/health/ready` probes without authentication. Detailed diagnostics at `/api/health/detailed` always require auth. |
| `NETWATCH_DEV_DATABASE_URL` | *(set by `run_backend.bat`)* | Development's own database. Development never reads `NETWATCH_DATABASE_URL`, refuses to start without this, and refuses a path that is the production database. |
| `NETWATCH_DATABASE_URL` | `sqlite:///backend/database/netwatch.db` | The production database (`NETWATCH_ENV=production`), and the temporary database of tests and previews. SQLAlchemy database URL. SQLite is the supported single-node default; analytics/retention helpers currently require SQLite. Keep it out of synced folders such as OneDrive. |
| `TELEMETRY_RETENTION_DAYS` | `7` | Days of samples to keep. Alerts and devices are always kept. |
| `NETWATCH_SSL_CERTFILE` / `NETWATCH_SSL_KEYFILE` | *(empty)* | Enable TLS on the built-in launcher. Setting only one stops the start. |
| `NETWATCH_HOST` | `127.0.0.1` | Bind address of the built-in launcher. A network address needs TLS in production. |
| `NETWATCH_ALLOW_PLAINTEXT_NETWORK` | *(off)* | Set to `1` to let production listen on a network address without TLS. Anyone on the network can then read the operator key at sign-in. |
| `NETWATCH_CORS_ORIGINS` | `http://localhost:5173,http://127.0.0.1:5173,http://localhost:8000,http://127.0.0.1:8000` | Comma-separated list of allowed browser origins for CORS and CSRF checks. The legacy `CORS_ORIGINS` name is also accepted. Wildcards are not used. Credentialed requests require explicit origins. |
| `NETWATCH_SESSION_TTL` | `28800` | Session cookie lifetime in seconds (8 hours). |
| `NETWATCH_COOKIE_SAMESITE` | `strict` | Session cookie `SameSite` policy: `strict`, `lax`, or `none`. Use `none` only with HTTPS and `NETWATCH_COOKIE_SECURE=true`. |
| `NETWATCH_COOKIE_SECURE` | *(auto)* | Force the `Secure` cookie flag. Auto-enabled for HTTPS requests when unset. |
| `NETWATCH_WS_TICKET_TTL` | `30` | Lifetime of a single-use WebSocket ticket in seconds. |
| `NETWATCH_RATE_LIMIT_MAX` | `120` | Max requests per window, counted per session for signed-in browsers and per client IP for everyone else. |
| `NETWATCH_RATE_LIMIT_WINDOW` | `60` | Rate-limit window in seconds. |
| `NETWATCH_TRUSTED_PROXIES` | `127.0.0.1` | Comma-separated proxy addresses or networks whose `X-Forwarded-For` entries are believed. The default covers a proxy on the same machine, including the Vite dev server. Each proxy must append the client address it sees. List only proxies, never a range that includes users' devices; `*` and `/0` are ignored. Applied by `python -m backend.run`, not by the `uvicorn` command. |
| `NETWATCH_TRUST_PROXY` | `false` | Honor `X-Forwarded-Proto` when deciding the `Secure` cookie flag. It no longer affects client addresses; use `NETWATCH_TRUSTED_PROXIES`. |
| `WS_MAX_CLIENTS` | `20` | Maximum concurrent WebSocket clients. |

### How the browser authenticates

The web client never stores the operator key. Entering the key in the auth dialog calls `POST /api/auth/session`, which validates it and returns a signed `HttpOnly` cookie (`netwatch_session`). All subsequent API calls send that cookie automatically (`credentials: 'include'`), and `DELETE /api/auth/session` logs out. Because the cookie is `HttpOnly`, an XSS bug cannot read it; because it is `SameSite=strict` by default, it is not attached to cross-site requests.

For the live WebSocket the client requests a short-lived ticket from `POST /api/auth/ws-ticket` and connects with `?ticket=...`. Tickets are single-use and expire after `NETWATCH_WS_TICKET_TTL` seconds, so a leaked URL is useless after one handshake. Same-origin browsers can also authenticate the handshake with the session cookie alone.

If the frontend is served from a different origin than the API, set `VITE_API_BASE_URL` and add the frontend origin to `NETWATCH_CORS_ORIGINS`; credentialed CORS and `credentials: 'include'` are already enabled.

---

## License

MIT License. Designed and engineered for high-reliability network observability.
