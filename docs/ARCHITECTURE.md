# Architecture

NetWatch AI watches the PC it runs on and the local network around it. It is one Python process, one SQLite file and a React dashboard.

```text
Browser (React, hash routes)
  | pages and /api (session cookie)     | /ws/telemetry (single-use ticket)
FastAPI, one process, one worker
  |- Middleware: security headers -> rate limit -> sign-in -> origin check
  |- Collectors (threads)
  |    system 1 s, network 1 s, ping 5 s, connections 5 s, devices 60 s, packets 2 s windows
  |- Storage worker (thread), every 2 s:
  |    sample -> SQLite -> threat rules -> alerts -> health score -> live stream
  |- Supervisor (thread), every 10 s: restarts workers whose thread has died,
  |    and replaces a hung CPU or network sampler (bounded)
  `- Sign-in state in memory, or in Redis
SQLite (WAL mode), beside it a lock file
```

In development the Vite server hosts the pages on port 5173 and forwards `/api` and `/ws`. In production the backend serves the built files itself. Setup is in [DEPLOYMENT.md](DEPLOYMENT.md).

## Where things are

| Path | Contents |
| --- | --- |
| `backend/main.py` | App, middleware, start and stop order |
| `backend/run.py` | Launcher: address, HTTPS, proxy settings |
| `backend/core/` | Configuration, security, sign-in state, instance lock, dashboard files |
| `backend/collectors/` | Read the operating system. No database access |
| `backend/services/` | Store results, judge alerts, answer queries, send live data |
| `backend/detection/` | Threat and connectivity rules |
| `backend/database/` | Models, queries, migrations |
| `backend/tools/` | Backup and restore |
| `frontend/src/hooks/useTelemetry.ts` | The live stream and its connection state |
| `frontend/src/hooks/useApiData.ts` | Every other data load: timeouts, cancelling, refresh |

## Why one process

Throughput comes from the difference between two counter readings, and alerts and threat rules remember recent samples. Two processes would each keep half of that and write overlapping rows. `core/instance_lock.py` takes an operating-system lock on `<database>.lock` before anything else starts.

## When something fails

The rule is that old or missing data must look old or missing.

| Failure | What happens | What the user sees |
| --- | --- | --- |
| The database cannot be written | The write gives up after 1.5 s. Live readings continue with `storage_ok: false`. Alerts are not judged, because they live in the database | A banner: readings aren't being saved |
| A collector cannot read the system | It reports `STALE` or an unknown value, never zero or the previous value as current. Unreadable network counters also raise an alert and lower the health score | "No reading", or a notice on that page |
| The network adapter changes | Packet capture checks every 30 s and reopens on the new one | A short gap |
| A worker thread dies | The supervisor restarts it and counts it in `/api/health/detailed` | A short gap |
| The CPU or network sampler hangs | After 10 s without a pass the supervisor starts a replacement, at most once a minute and never while an earlier replaced thread still runs. `/api/health/ready` answers 503 while their readings are old | "No reading", then recovery |
| Sampling stops but the server answers | Samples carry their age | Delayed after 4.5 s, stopped after 9 s |
| The live connection goes silent | The browser replaces it after 20 s | The same, then recovery |
| The server cannot be reached | Retries after 1, 2, 4, 8, then every 10 s | A countdown |
| One page or chart crashes | An error boundary contains it | The rest keeps working |
| A migration fails | It is rolled back and startup stops | The log says why |

Start order: lock, storage worker (which prepares the database), collectors, supervisor. Stopping runs in reverse, then closes the database so its log is folded into the main file. A failed start stops whatever had started.

## Data

| Table | Rows | Kept |
| --- | --- | --- |
| `system_metrics`, `network_metrics`, `protocol_metrics` | One every 2 s | 7 days |
| `interface_metrics` | One per active adapter every 2 s | 7 days |
| `latency_metrics` | One per ping probe | 7 days |
| `alerts`, `devices` | One per alert or device | Always |

`TELEMETRY_RETENTION_DAYS` changes the limit. Expired rows are removed hourly in batches of 5,000, for at most about a second per tick, so a large backlog never blocks sampling.

Reports and charts are calculated inside SQLite. Rows are stored in time order, so a time window is read as one block instead of row by row through an index.

To change the schema, edit `models.py`, add a repeatable step to `migrations.py` and raise `SCHEMA_VERSION`. Prefer optional columns, so the previous version can still run on the updated database.

## Live stream

Each message is a full sample, so a client needs no history to catch up. `age_seconds` says how old it was when sent. The first message is marked `snapshot`. Clients that take longer than 1.5 s to accept a message are disconnected. Access is checked again before every message, so signing out ends the stream.

## Security

The operator key is exchanged once for an HttpOnly cookie. Requests that change something must come from a listed origin. API answers are never cached, and the dashboard may load scripts, styles and fonts only from its own address.
