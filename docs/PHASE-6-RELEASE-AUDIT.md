# Phase 6, Stage 1: release audit

Date: 23 December 2026. Commit audited: `31580f2` on `main` (the merge of PR #11).

This audit is read-only. No source code was changed. Tests ran on temporary databases only. The live database was not opened, and its checksum was the same before and after. `backend/.env` exists but was not read.

## Summary

No Critical findings. Two High findings, neither of them a code defect in the security controls:

1. The launchers use the live database inside a OneDrive folder whenever `NETWATCH_DATABASE_URL` is unset. That is how the database was written on 16 December.
2. There is no evidence yet of real-world accuracy or sustained operation. The longest measured run is 8.5 minutes. The inbound threat rules have only seen made-up packets.

The security design holds up under review. Authentication fails closed. Every non-health route needs sign-in. Sessions and WebSocket tickets are well built, and the dependency audits are clean. The remaining security findings are Medium or below. Most of them concern the development launcher, or protection depth against an attacker who can already reach the API.

**Stage 1 verdict: not yet releasable.** That follows from H1 and H2, not from broken controls. Stages 3 to 6 are the planned way to close them.

| Severity | Count |
| --- | --- |
| Critical | 0 |
| High | 2 |
| Medium | 9 |
| Low | 11 |
| Informational | 9 |

## Baseline

| Item | Result |
| --- | --- |
| Branch | `main`, level with `origin/main` at `31580f2` |
| Working tree | Clean except the local-only files: `.claude/launch.json` and five docs in `docs/` |
| Live database `backend/database/netwatch.db` | md5 `2c018e8b…4e51`, unchanged during the audit. Last written 16 Dec 22:24 |
| Backups | `netwatch-backup-20261216.db` and `backups/netwatch-20261219-163038.db` present, untouched |
| Backend tests | 397 passed in 46 s, with 1 deprecation warning |
| Frontend type-check | Pass |
| Frontend lint | 0 errors, 2 warnings, the same as before (`AuthModal.tsx:47`, `useTelemetry.ts:359`) |
| Frontend tests | 1 failure out of 78 on the first run, then 7 runs with 78 of 78 passing. See M7 |
| Frontend build | Pass. JS 298.52 kB, gzip 91.90 kB |
| `npm audit` | 0 vulnerabilities |
| `pip-audit` on `backend/constraints.txt` | No known vulnerabilities |
| `pip-audit` on the whole virtual environment | No known vulnerabilities |
| Browser tests (Playwright) | Not run in this stage. 8 of 8 passed at the end of Phase 5 |

## How this audit was done

- I read the documentation, configuration, launchers, CI workflow, entry point, middleware, auth routes, health endpoints, supervisor, database session, migrations, backup tool and health score.
- An independent read-only security review covered `backend/core`, `backend/api`, the broadcaster, the launchers, `vite.config.ts` and CI. I checked its main claims against the code: `isdigit()` in `alert_repository.py`, the missing Host and HSTS handling, the missing WebSocket size limit, and the Vite proxy.
- A second review, of reliability, could not start because its agent definition requests a model that is not available. Reliability was reviewed by hand instead, and less deeply. That gap is noted under Limits.
- Detection rules were reviewed against `docs/DETECTION-ENGINE.md` and `backend/core/config.py`. No threshold was changed.

## Findings

Each finding is marked **Confirmed** (seen in code or in a run) or **Suspected** (needs a runtime test).

### High

**H1. Launchers fall back to the live database in a OneDrive folder.** Confirmed.
- Evidence: `config.py` `_database_url()` returns `sqlite:///{BASE_DIR}/database/netwatch.db` when `NETWATCH_DATABASE_URL` is unset. `run_backend.bat`, `run_production.bat` and `start_servers.bat` set nothing. The repository is under `OneDrive\Desktop`. `docs/DATABASE-ACTIVITY-INVESTIGATION.md` records a `start_servers.bat` launch on 16 Dec at 22:14 that wrote to this file.
- Risk: development, demos and production share one file. OneDrive can lock or copy it mid-write. Any Phase 6 rehearsal started with these scripts would break the rule never to touch the live database. A startup warning exists (`main.py:128`), but nothing stops it.
- Already in place: tests and previews are protected by `NETWATCH_REQUIRE_DATABASE_URL` and pytest detection.
- Recommendation: development launchers should refuse to start without an explicit database, or default to a development database outside the source folder. Production should name its database in `backend/.env`, as the deployment guide already says. Move the live database out of OneDrive, following `DEPLOYMENT.md`, using a fresh backup.

**H2. No evidence yet of real-world accuracy or sustained operation.** Confirmed.
- Evidence: `docs/TESTING.md`: "The longest measured run for this release was 8 minutes". The Phase 4 rehearsal ran 8.5 minutes. Inbound scan, flood and SYN rules were tested with made-up packets only (`DETECTION-ENGINE.md`, `DEVELOPMENT-STATUS.md`). Threat limits were set from one PC. False positives were watched for 13 minutes before the review fixes, and only a few minutes after.
- Risk: false-positive and false-negative rates, detection latency, memory growth over days, and database growth are all unmeasured.
- Recommendation: Stages 4 and 5. They need an isolated test network that you authorise, and a machine that can run for 24 to 72 hours.

### Medium

**M1. The LAN development setup sends the operator key in clear text.** Confirmed.
`run_frontend.bat` starts Vite with `--host 0.0.0.0`, and `start_servers.bat` says "Share http://%LAN_IP%:5173 with devices on your Wi-Fi". The proxy is plain HTTP (`vite.config.ts`), and the `Secure` cookie flag stays off on HTTP. Anyone on the Wi-Fi who can capture traffic can read the key from `POST /api/auth/session`. The README Quick Start recommends this script.
*Recommendation:* bind Vite to localhost by default. Point LAN use to `run_production.bat` with HTTPS, or print a clear warning when the LAN option is used.

**M2. Header-key guesses never trigger the lockout, and TOTP covers only browser sign-in.** Confirmed.
`X-NetWatch-Key` works on every route without TOTP (`security.py:427`). Lockout runs only in `create_session` (`auth.py:168`). Header guesses are limited only by the 120-per-minute rate limit per IP. The key length is warned about (`main.py:107`) but never enforced. With a `token_urlsafe(32)` key this is not practical to exploit; with a short key it is.
*Recommendation:* count failed header-key checks toward the lockout. Refuse to start in production with a key under 20 characters. State that TOTP does not cover automation keys.

**M3. Readiness ignores dead collectors, and two samplers are not supervised.** Confirmed.
`/api/health/ready` checks only that samples are being stored (`health.py`). The system and network samplers start at import and are not in the supervisor (`supervisor.py`, `health.py:_worker_states`). Their loops catch exceptions, so dying is unlikely, but they would not be restarted if they did. A hung but alive thread is reported as `stale` in `/api/health/detailed` and never restarted ("A thread that hangs cannot be restarted").
*Recommendation:* decide what readiness should mean. Bring the two samplers under the supervisor. Treat a stale worker as restartable where that is safe. Verify in Stage 5.

**M4. Alerts and devices are kept forever.** Confirmed (documented).
Telemetry is pruned after 7 days. Alerts and devices are not (`ARCHITECTURE.md`, `DEVELOPMENT-STATUS.md`). Growth depends on alert volume, which is unknown until Stage 5.
*Recommendation:* measure in Stage 5. A retention rule deletes records, so it needs your approval.

**M5. Backups are manual, and the scheduled task and reverse proxy were never run.** Confirmed (documented).
Backup and restore are tested (`test_backup_restore.py`, the Phase 4 rehearsal). Nothing schedules backups. The Task Scheduler commands were syntax-checked only, and the nginx block was not tested (`DEPLOYMENT.md`).
*Recommendation:* Stage 6 rehearsal. Document a scheduled backup task with retention and periodic `verify`.

**M6. Latency rules and the health score still judge single probes.** Confirmed (documented).
High latency and stale probe data use per-tick rules, so one slow probe can raise an alert. The health score drops for one lost ping (`health_score_service.py:62-76`, `DETECTION-ENGINE.md`). This is an accuracy issue for the score.
*Recommendation:* measure the effect in Stage 4. Changing it alters alert behaviour, so it needs evidence and your approval.

**M7. The intermittent frontend test failure was seen again.** Confirmed, cause unknown.
On the first, cold run, 1 of 78 tests failed: 30 s in total, 68 % of it environment setup. The next 7 runs passed. I cut the output with `tail`, so **the failing test's name was not captured**. That is my error, and the exact mistake `TESTING.md` warns against. In Phase 5, a cold first run timed out once in `app.test.tsx` ("keeps old readings…", 10.6 s against a 10 s limit). That test is a plausible match, but unconfirmed.
*Recommendation:* in Stage 3, run the suite cold with full output saved, name the test, then fix the cause or the timeout. An unexplained failure in CI erodes trust in the gate.

**M8. Telemetry accuracy has not been measured against ground truth.** Confirmed.
Throughput, loss and latency come from psutil counters and ping probes. Tests prove the arithmetic and the stale handling, not agreement with an independent measurement.
*Recommendation:* Stage 4, comparing against a known traffic generator such as iperf3, and against a `ping` run alongside, on the test network.

**M9. LAN users of the development server probably cannot use the live stream or actions.** Suspected.
Their origin `http://<LAN-IP>:5173` is not in the default `CORS_ORIGINS`, so operators are pushed to widen CORS by hand. This is noted in the README. It needs a runtime check.

### Low

| ID | Finding | Evidence | Recommendation |
| --- | --- | --- | --- |
| L1 | Auth routes skip the origin check. A page on another port of the same host or LAN IP counts as same-site, so it can sign everyone out with `POST /api/auth/logout-all` | `main.py:252`, `main.py:61-64`, `auth.py:245` | Apply the origin check to state-changing `/api/auth/*` routes |
| L2 | No Host-header allow-list. DNS rebinding can read public endpoints and spend local sign-in attempts | No `TrustedHostMiddleware` in `main.py` | Add a Host allow-list |
| L3 | A local process can fake `X-Forwarded-For` through the trusted 127.0.0.1 proxy and avoid the per-IP lockout | `config.py` `TRUSTED_PROXIES`, `run.py` `proxy_headers=True` | Enable a global attempt cap by default |
| L4 | One signed-in client can take all 20 WebSocket slots. Inbound frames are not size-limited (uvicorn default 16 MiB) | `broadcaster.py:53`, no `ws_max_size` in `run.py` | Cap sockets per session and set a small frame limit |
| L5 | An alert id with Unicode digits, such as `²`, passes `isdigit()` and then fails `int()`, giving a 500 | `alert_repository.py:135`, `156` | Use `isascii() and isdigit()` and cap the length |
| L6 | No HSTS header, even with TLS on | `main.py:301-316` | Send HSTS when serving HTTPS |
| L7 | CI actions are pinned to tags, not commit SHAs. `pipx run pip-audit` is unpinned | `ci.yml` | Pin to SHAs and pin pip-audit's version |
| L8 | The virtual environment holds unpinned leftovers: scikit-learn, numpy, scipy, joblib, threadpoolctl, cloudpickle, narwhals, typing_extensions | `pip freeze` compared with `constraints.txt` | Recreate the venv from constraints before the rehearsal |
| L9 | `run_frontend.bat` runs `npm install`, not `npm ci`, so it can drift from the lockfile | `run_frontend.bat` | Use `npm ci` |
| L10 | Many numeric settings are parsed with a bare `int()` and no range check. For example `WS_MAX_CLIENTS=0` is accepted | `config.py:__init__` | Validate the ranges at startup |
| L11 | Free-text filters have no length limit. `%` and `_` act as wildcards. Queries are parameterised, so this is not SQL injection | `devices.py`, `alerts.py`, `connections.py`, `device_repository.py:38` | Add `max_length` and use enums |

### Informational

- I1. API docs are public in development: on by default, unauthenticated, bound to localhost. Off and 404 in production.
- I2. Sessions last a fixed 8 hours with no idle timeout.
- I3. Keys in `NETWATCH_API_KEY_PREVIOUS` never expire.
- I4. When Redis is unreachable, state falls back to memory with a log line only. Redis is untested.
- I5. Public `/api/health` shows the version, telemetry state and uptime.
- I6. Starlette deprecation warning: "Using `httpx` with `starlette.testclient` is deprecated". Harmless now, but a future upgrade will need it handled.
- I7. The two lint warnings remain.
- I8. Phase 5 UI items are still open: phone tables scroll sideways inside their panels, charts have no text alternatives, there are no shared table or segmented-control components, and screen readers, Firefox and Safari are untested. These are the Stage 2 scope.
- I9. Linux is untested beyond the frontend checks.

## Positive findings (verified in code)

- **Fail-closed access.** Without a key every request is refused (`main.py:267`), and production refuses to start (`main.py:153`).
- **Every API route needs sign-in** except `/api/health` and `/api/health/ready`, which expose only coarse status. Operator actions also have a route-level dependency.
- **Constant-time comparisons** for the key, token signatures and TOTP codes.
- **Sessions:** HMAC-signed with separate keys per purpose, a server-side nonce, sign-out that revokes the exact session, and sign-out everywhere that bumps a generation. Rotating the key or restarting signs everyone out.
- **Cookies:** HttpOnly, SameSite=Strict by default, and Secure detected automatically. The frontend never stores the key.
- **Sign-in lockout:** checked and recorded under one lock. Counted per device cookie, per IP and per IPv6 /64.
- **TOTP:** each code is accepted once.
- **WebSocket:** origin checked first. Tickets are single-use and expire after 30 s. Access is rechecked on every broadcast and message, and sign-out closes live sockets. Slow clients are dropped after 1.5 s.
- **Headers:** a strict CSP on the API and dashboard, `nosniff`, `DENY`, `no-referrer`, and `no-store` on API responses. CORS lists explicit origins with no wildcard.
- **Transport:** the backend binds to 127.0.0.1 by default. It warns about a network bind without TLS and refuses half a TLS setup. It runs a single worker.
- **Database:** WAL with a 10 s busy timeout. Migrations run in one `BEGIN IMMEDIATE` transaction and roll back on failure. A newer schema is left untouched. An OS-level instance lock stops a second process.
- **Backup tool:** runs `integrity_check` before a backup counts as done. It refuses to restore while NetWatch runs, keeps the replaced database, and `--keep` removes only its own files.
- **CI:** read-only permissions, no `pull_request_target`, no secrets, lockfile installs, and a weekly dependency audit.
- **System health and security status are separate**, as you required in Phase 5. The health score has no threat deduction (`health_score_service.py`).

## Detection rules and alert lifecycle

The rules, limits and lifecycle in `docs/DETECTION-ENGINE.md` match `config.py`.

- Packet loss: 10 % / 25 % over 12 probes, clearing below 5 %. Unreachable: 2 probes in a row.
- Threat limits: scan 15 ports, sweep 25 hosts, 100 new connections, 20 failures, 20 / 100 Mbps, ICMP 50/s, DNS 200/s, SYN 200/s, a baseline factor of 5, clear after 120 s, escalate after 300 s.
- Gaps (M4, M6, H2): no field-measured false-positive rate. Baselines and the hourly alert budget reset on restart. Slow scans under 15 ports a minute are missed by design.

No threshold change is recommended without Stage 4 data.

## Deployment blockers and technical debt

| Blocker | Closed by |
| --- | --- |
| H1, a shared live database in OneDrive | A launcher change, plus moving the database (needs your approval) |
| H2, no field or sustained evidence | Stages 4 and 5 |
| Scheduled task, nginx, Linux never run | Stage 6, or recorded as unverified |
| M7, unexplained test failure | Stage 3 |

Debt that does not block release: L1 to L11, I1 to I9, and the Phase 5 UI items (Stage 2).

## Proposed remediation plan

Nothing below has been started. Each item that changes code waits for your approval.

| Priority | Item | Stage | Change type |
| --- | --- | --- | --- |
| 1 | H1: development launchers refuse to start without an explicit database, or use a development database outside the source folder | 3 | Launcher scripts and possibly `config.py`. No API change |
| 1 | H1: move the live database out of OneDrive using backup and restore | 3 | Operational. **You** run it, or approve it explicitly |
| 2 | M7: name and fix the intermittent frontend test | 3 | Test or test timeout only |
| 2 | M1: Vite binds to localhost by default, with LAN use through HTTPS production mode | 3 | Launcher and docs |
| 2 | M2: lock out on failed header keys, and enforce a minimum key length in production | 3 | Backend auth. Behaviour change |
| 3 | M3: supervise the system and network samplers, and define readiness | 3 | Backend reliability |
| 3 | L1, L2, L4, L5, L6: origin check on auth routes, Host allow-list, WebSocket limits, id parsing, HSTS | 3 | Backend hardening |
| 3 | L7 to L10: pin CI, recreate the venv, use `npm ci`, validate settings | 3 | Tooling |
| 4 | Stage 2 UI: phone tables, chart text alternatives, keyboard and screen-reader pass | 2 | Frontend only |
| 5 | M8, M6, H2: controlled network validation | 4 | Needs an isolated network you authorise |
| 5 | H2, M3, M4: 24 to 72 hour run on a temporary database | 5 | Measurement only |
| 6 | M5: deployment rehearsal (HTTPS, scheduled task, backup, restore, rollback, nginx if available) | 6 | Measurement, with no public exposure |

## What I need from you to continue

- Approval of the priorities above, and of which Stage 3 fixes to make.
- For Stage 4: a test network that you control and authorise, such as a separate router or a host-only virtual network, plus a second device or VM to generate traffic. I will not scan or flood any network you have not named.
- For Stage 5: a machine that can stay on for 24 to 72 hours. Port 8000 on this PC is in use by another project's server, so runs will use another port.
- For H1: whether you want to move the live database yourself, or have me prepare the exact commands.

## Limits of this audit

- The reliability review was manual, because its agent could not start. Collector internals (`packets.py`, `device_discovery.py`, `latency.py`) were not read line by line.
- No server was started. Nothing marked Suspected was tested at runtime.
- Browser tests were not run in this stage.
- No screen reader, Firefox, Safari, Redis, reverse proxy or Linux testing was done.
