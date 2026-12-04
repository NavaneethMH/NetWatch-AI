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
- **Alert State Machine & Health Scoring:** Deterministic severity levels (`INFO`, `WARNING`, `CRITICAL`), deduplication windows, and composite network health calculations.
- **Autonomous SQLite WAL Persistence:** High-performance write-ahead logging with bounded retention and fast recovery.
- **Production-Hardened Security:** Fail-closed operator key authentication (`X-NetWatch-Key`) in every environment, authenticated WebSocket stream, per-client rate limiting, CSRF origin checks on operator actions, single-worker PID locks, and strict CORS.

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

# Run backend server
python -m uvicorn backend.main:app --host 127.0.0.1 --port 8000 --workers 1
```

### 3. Frontend Setup
```bash
cd frontend
npm install
npm run dev
```
Open `http://localhost:5173` in your browser.

---

## Operational Configuration

Environment variables can be set directly, via deployment scripts, or through a local `.env` file (see [`.env.example`](.env.example)).

> **Security model — fail-closed.** Authentication is enforced in every environment. If `NETWATCH_API_KEY` is unset, all API requests and WebSocket connections are denied (HTTP 403). There is no development bypass. Only `/api/health`, `/docs`, `/openapi.json`, and `/` are public.

| Variable | Default | Description |
| :--- | :--- | :--- |
| `NETWATCH_ENV` | `development` | `development` or `production`. In `production` the app refuses to boot without an API key. |
| `NETWATCH_API_KEY` | *(unset — all access denied)* | Shared operator secret. Required for every API read/write and the WebSocket. Send it as the `X-NetWatch-Key` header (or `?key=` on the WebSocket). Generate with `python -c "import secrets; print(secrets.token_urlsafe(32))"`. |
| `NETWATCH_CORS_ORIGINS` | `http://localhost:5173,http://127.0.0.1:5173,http://localhost:8000,http://127.0.0.1:8000` | Comma-separated list of allowed browser origins for CORS and CSRF checks. The legacy `CORS_ORIGINS` name is also accepted. Wildcards are not used. |
| `NETWATCH_RATE_LIMIT_MAX` | `120` | Max authenticated requests per client IP per window. |
| `NETWATCH_RATE_LIMIT_WINDOW` | `60` | Rate-limit window in seconds. |
| `NETWATCH_TRUST_PROXY` | `false` | Honor `X-Forwarded-For` / `X-Real-IP`. Enable only behind a trusted reverse proxy; otherwise clients could spoof their IP. |
| `WS_MAX_CLIENTS` | `20` | Maximum concurrent WebSocket clients. |

### Where the browser keeps the operator key

The web client stores the operator key in `sessionStorage` (key name `netwatch_operator_key`), not in `localStorage` or cookies. `sessionStorage` is scoped to a single tab and cleared when that tab closes, so the key does not survive across browser sessions and is never sent automatically by the browser on cross-site requests. It does persist across page reloads within the tab so the live WebSocket can reconnect without re-entry. Treat the key as a bearer credential: anyone with XSS on the page could read it, so do not embed untrusted HTML and rotate the key if a browser profile is shared or compromised.

---

## License

MIT License. Designed and engineered for high-reliability network observability.
