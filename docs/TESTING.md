# Testing

Tests never use the real database, the real key or other machines. They run on temporary databases, throwaway keys and made-up readings.

## Run everything

Install once:

```powershell
venv\Scripts\python -m pip install -r backend/requirements-dev.txt -c backend/constraints.txt
```

| Check | Command | Time |
| --- | --- | --- |
| Backend | `venv\Scripts\python -m pytest backend/tests` | 60 s |
| Frontend types and build | `npm --prefix frontend run build` | 10 s |
| Frontend style | `npm --prefix frontend run lint` | 1 s |
| Frontend components and hooks | `npm --prefix frontend test` | 15 s |
| Browser | `npm --prefix frontend run test:e2e` | 45 s |

Build before the browser tests. They open the built dashboard in the Microsoft Edge that Windows includes, against the real backend in production mode on port 8765 with a temporary database.

GitHub Actions runs all of these on every pull request, and checks dependencies for known vulnerabilities there and every Monday.

## What is covered

| Area | Where |
| --- | --- |
| Sign-in, lockout, sign-out, access to every route, origin checks on changes | `test_phase13_security.py`, `test_security_hardening.py` |
| Development servers stay on this PC unless started with `--lan`; production refuses plain HTTP on the network | `test_launchers.py` (Windows), `test_production_mode.py` |
| Live stream: access, capacity, slow clients, sign-out, age of data | `test_websocket_capacity.py`, `test_security_hardening.py`, `test_reliability.py` |
| Threat and packet-loss rules | `test_detection.py`, `test_phase8_alerts.py` |
| Storage, retention, collectors, restarts, start and stop, migrations | `test_reliability.py` |
| CPU and network samplers: logged errors, restarts, bounded replacement of hung threads, readiness | `test_sampler_recovery.py` |
| Which database development, production, tests and the backup tool use | `test_database_guard.py`, `test_backup_restore.py` |
| Backup and restore, including damaged files and a running server | `test_backup_restore.py` |
| Tests, scripts and previews never fall back to the real database | `test_database_guard.py`, `test_displayed_data.py` |
| Dashboard files, launch checks, a real server process | `test_production_mode.py` |
| Reports and charts | `test_analytics_aggregation.py`, `test_phase12_analytics.py`, `test_displayed_data.py` |
| Reconnecting, stale data, gaps | `useTelemetry.test.ts` |
| Loading, errors, late answers | `useApiData.test.ts`, `pages.test.tsx` |
| Signing in, every page on phone and desktop sizes, acknowledging, a silent stream, keyboard use | `frontend/e2e/dashboard.spec.ts` |

## Not covered

- Real packet capture, and inbound scans or floods. These use made-up packets and a fake adapter.
- Redis and reverse proxies.
- Linux beyond the frontend checks, and browsers other than Edge.
- Running for days. The longest measured run for this release was 8 minutes.

## Adding tests

- `backend/tests/conftest.py` points pytest at a temporary database before anything is imported. A script that is run directly must call `use_temporary_database()` from `isolated_db.py` first.
- A script that studies a real database calls `require_named_database()` instead, and refuses to run until `NETWATCH_DATABASE_URL` names a file, ideally a copy. `test_database_guard.py` checks that every script runnable outside pytest does one or the other before importing the backend.
- Under pytest, or with `NETWATCH_REQUIRE_DATABASE_URL=1`, the backend refuses to start without `NETWATCH_DATABASE_URL` instead of using `backend/database/netwatch.db`. A script that has to read a running server's database, such as `test_phase9_exitgate.py`, needs that database named explicitly.
- In the frontend, `src/test/helpers.ts` has a fake WebSocket, a fake API and sample messages.
- After writing a test for a fix, undo the fix once and check that the test fails.

`test_phase7_latency.py::test_6_and_7…` can fail when the first background ping finishes during the test. Run it again before looking for a cause.

**Unexplained frontend failure, 19 December.** The first `npm test` run after Phase 4 was merged and checked out reported one failed test out of 59. Its name was not recorded. The suite then passed 117 times in a row:

- 14 runs straight after.
- 25 normal runs.
- 15 runs with every CPU core busy.
- 24 runs, six suites at a time.
- 30 runs with the test order shuffled.
- 9 runs with module loading slowed by up to 400 ms.

None reproduced it, and the cause is not known. It is not fixed. If a frontend test fails, keep the full `npx vitest run` output so the test can be named. Scripts named `test_*_exitgate.py` and `smoke_*.py` are older manual checks that pytest skips.
