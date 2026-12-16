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
Double-click [`start_servers.bat`](file:///c:/Users/navan/OneDrive/Desktop/NetWatch%20AI/start_servers.bat) or run:
```cmd
start_servers.bat
```
This automatically boots both the FastAPI backend and Vite frontend dev servers in dedicated windows.

### 1. Prerequisites
- Python 3.11+
- Node.js 18+ & npm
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
pip install -r backend/requirements.txt

# Create backend/.env with a generated operator key (required: auth is fail-closed)
python -c "import secrets; open('backend/.env','a',encoding='utf-8').write('NETWATCH_API_KEY=' + secrets.token_urlsafe(32) + '\n')"

# Run backend server
python -m backend.run
```

The generated key is printed nowhere by that command; read it back from `backend/.env` (or generate and print one with `python -c "import secrets; print(secrets.token_urlsafe(32))"`). Paste it into the dashboard's key dialog to sign in.

### 3. Frontend Setup
```bash
cd frontend
npm install
npm run dev
```
Open `http://localhost:5173` in your browser.

The backend binds to `127.0.0.1` by default. Other devices on your network can
still open the dashboard at `http://<this-PC-IP>:5173`, because the Vite dev
server proxies `/api` and `/ws` to the backend. Add that origin to
`NETWATCH_CORS_ORIGINS`: browser WebSocket handshakes and operator actions from
any origin not listed there are refused. Set `NETWATCH_HOST=0.0.0.0` only if
other machines must call the API directly.

### 4. Running Tests
```bash
pip install -r backend/requirements-dev.txt
python -m pytest backend/tests

cd frontend
npm run lint
npm run build   # includes the TypeScript type-check
```
The same checks run in GitHub Actions on every push to `main` and on pull requests.

---

## Operational Configuration

Environment variables can be set directly, via deployment scripts, or through a local `backend/.env` file (the backend loads `backend/.env`, not the repository root; see [`.env.example`](.env.example) for the template). Real process environment variables always take precedence over the file.

> **Security model — fail-closed.** Authentication is enforced in every environment. If `NETWATCH_API_KEY` is unset, all API requests and WebSocket connections are denied (HTTP 403). There is no development bypass. Only `/` and the minimal liveness probe `/api/health` are public by default; API docs (`/docs`, `/redoc`, `/openapi.json`) are public only when `NETWATCH_ENABLE_DOCS` is enabled, and are off by default in production.

The operator key is exchanged once for a signed, `HttpOnly` session cookie (`POST /api/auth/session`). JavaScript never reads or stores the key. Sessions are tracked server-side, so `DELETE /api/auth/session` revokes the exact session and `POST /api/auth/logout-all` invalidates every outstanding session immediately. Both also close the live WebSockets those sessions opened, and a WebSocket closes when its session expires. The live WebSocket authenticates with that cookie on same-origin handshakes, or with a short-lived, single-use ticket (`POST /api/auth/ws-ticket`) that is passed as `?ticket=`. The raw key is never placed in a URL, so it cannot leak through proxy or access logs. Non-browser clients may still send the `X-NetWatch-Key` header directly.

Optional hardening: set `NETWATCH_TOTP_SECRET` to require an RFC 6238 one-time code for browser logins (generate one with `python -c "from backend.core.totp import generate_secret; print(generate_secret())"`), and set `NETWATCH_REDIS_URL` when running more than one process so rate limits, tickets, session revocation, and lockouts are shared. Without Redis these stores are in-process and therefore single-worker only.

| Variable | Default | Description |
| :--- | :--- | :--- |
| `NETWATCH_ENV` | `development` | `development` or `production`. In `production` the app refuses to boot without an API key. |
| `NETWATCH_API_KEY` | *(unset — all access denied)* | Shared operator secret. Required for every API read/write and the WebSocket. The browser exchanges it for a session cookie; scripts may send it as `X-NetWatch-Key`. Generate with `python -c "import secrets; print(secrets.token_urlsafe(32))"`. |
| `NETWATCH_API_KEY_PREVIOUS` | *(empty)* | Comma-separated old key(s) accepted during rotation. Remove once clients have migrated. |
| `NETWATCH_TOTP_SECRET` | *(empty)* | Base32 TOTP secret. When set, browser logins must include a valid 6-digit code. Header-key automation is unaffected. |
| `NETWATCH_LOGIN_MAX_ATTEMPTS` | `5` | Failed browser logins before a temporary lockout. A browser that has signed in before is counted on its own; all others are counted per client IP. |
| `NETWATCH_LOGIN_LOCKOUT_SECONDS` | `900` | Lockout duration in seconds. |
| `NETWATCH_LOGIN_GLOBAL_MAX_ATTEMPTS` | `0` | Optional failed-login cap across all IPs (`0` disables it). Browsers that have signed in before are exempt. |
| `NETWATCH_REDIS_URL` | *(empty)* | Redis URL for shared rate-limit/ticket/session/lockout state. Required for multi-process deployments; falls back to in-memory (single-process) if unreachable. |
| `NETWATCH_ENABLE_DOCS` | on in dev, off in production | Serve `/docs`, `/redoc`, and `/openapi.json`. Disabled docs return 404. |
| `NETWATCH_PUBLIC_HEALTH` | `true` | Expose the minimal `/api/health` probe without authentication. Detailed diagnostics at `/api/health/detailed` always require auth. |
| `NETWATCH_DATABASE_URL` | `sqlite:///backend/database/netwatch.db` | SQLAlchemy database URL. SQLite is the supported single-node default; analytics/retention helpers currently require SQLite. |
| `NETWATCH_SSL_CERTFILE` / `NETWATCH_SSL_KEYFILE` | *(empty)* | Enable TLS on the built-in launcher when both are set. |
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
