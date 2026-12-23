# Phase 6: proposal for Priority 1 (database safety) and Priority 2 (collector reliability)

Date: 23 December 2026. Base: `main` at `31580f2`. This is a proposal. No code has been changed, and the live database has not been touched.

## Priority 1: database safety

### What I found

| # | Entry point | Database it uses today | Evidence |
| --- | --- | --- | --- |
| 1 | `start_servers.bat` → `run_backend.bat` (development) | The live file `backend/database/netwatch.db`, unless `NETWATCH_DATABASE_URL` is set | Neither script sets it. `config.py` `_database_url()` falls back to `BASE_DIR/database/netwatch.db`. This launcher wrote to the live file on 16 Dec 22:14 |
| 2 | `run_production.bat` (production) | The same live file, unless `backend/.env` names another | Sets only `NETWATCH_ENV=production` |
| 3 | Task Scheduler entry in `DEPLOYMENT.md` | The same, through `backend/.env` | Runs `python -m backend.run` |
| 4 | pytest | Temporary database. Refuses to run without one | `conftest.py`, plus the `"pytest" in sys.modules` guard |
| 5 | Browser tests (`frontend/e2e/server.py`) | Temporary database, in production mode | Sets `NETWATCH_DATABASE_URL` to a temporary folder |
| 6 | Preview (`.claude/launch.json`, local only) | `%TEMP%\netwatch-preview`, guarded | Sets the URL and `NETWATCH_REQUIRE_DATABASE_URL=1` |
| 7 | Scripts that pytest skips but that can be run directly | `smoke_phase9`, `test_phase8_exitgate` and `test_collector_isolated` are isolated. `test_phase9_exitgate` needs a named database | Covered by `test_database_guard.py` |
| 8 | **Direct-run scripts with no guard** | The live file, read-only | `audit_packet_totals_snapshot.py`, `audit_protocol_query_plan.py`, `benchmark_protocol_index.py`, `check_query_plans.py`, `investigate_packet_discrepancy.py` (through `analytics_service._raw_conn`, opened read-only), and `smoke_phase8.py` (imports the app). `test_phase10_exitgate.py` and `test_phase11_exitgate.py` import backend modules with no guard |
| 9 | `backend/tools/database.py` (backup, verify, restore) | Whatever `settings.DATABASE_URL` resolves to | It does not print which database it acts on before acting |

**A trap in the obvious fix.** The deployment guide says to put the new path in `backend/.env`. But the development launchers read that same file. After a move, `start_servers.bat` would write to the new live database just as it writes to the old one today. Moving the file alone does not separate development from production.

### Proposed change

**1. Choose the database by role.** In `backend/core/config.py` `_database_url()`, which already receives the environment:

| Context | Database |
| --- | --- |
| Production (`NETWATCH_ENV=production`) | `NETWATCH_DATABASE_URL`, else the built-in default. **Unchanged.** |
| Tests and previews (pytest, or `NETWATCH_REQUIRE_DATABASE_URL=1`) | `NETWATCH_DATABASE_URL` is required. **Unchanged.** |
| Development (everything else) | `NETWATCH_DEV_DATABASE_URL`, else `%LOCALAPPDATA%\NetWatch\dev\netwatch-dev.db` (Linux: `~/.local/share/netwatch/dev/`). `NETWATCH_DATABASE_URL` is **ignored** in development |
| Development safety check | Development refuses to start if its database resolves to the same file as the production default, or as `NETWATCH_DATABASE_URL` |

This keeps production behaviour as it is and leaves the test and preview guards as they are. Development can no longer reach the production file, whether through a default, `backend/.env`, or a copied setting.

**2. Log the database at startup.** One line, for example: "Database: development, C:\Users\…\netwatch-dev.db". For non-SQLite URLs, the password is masked.

**3. Launchers.**
- `run_backend.bat` sets `NETWATCH_ENV=development` explicitly, so a stray `NETWATCH_ENV=production` in `backend/.env` cannot turn a development run into production.
- `run_production.bat` is unchanged. It already sets production.
- Both print where the database is, using the log line above.

**4. Backup tool.**
- It prints the database it will act on before acting.
- It gains `--database PATH`, to name a file explicitly.
- `restore` refuses the implicit development database unless `--database` is given, so a restore in a development shell cannot surprise anyone.
- `backup` and `verify` are unchanged otherwise.

**5. Direct-run scripts.**
- Add `use_temporary_database()` before the first backend import in `smoke_phase8.py`, `test_phase10_exitgate.py` and `test_phase11_exitgate.py`. They work on made-up data.
- The five analysis scripts in row 8 exist to read real data. Add `NETWATCH_REQUIRE_DATABASE_URL=1` before their imports, so they refuse unless a database is named.
- Change `test_database_guard.py` from a fixed list to a scan of every non-collected script in `backend/tests` that imports `backend`. Each must isolate or set the guard first, so a future script without a guard fails CI.
- `test_retention_isolated.py` writes `test_retention_temp.db` into the working folder. Move that into a temporary folder.

**6. Docs.** Update `README.md`, `DEPLOYMENT.md`, `TESTING.md` and `.env.example`, and add a short table of which database each launcher uses.

### Regression tests to add (all on temporary paths)

- Development ignores `NETWATCH_DATABASE_URL` and uses the development database.
- Development refuses when its database equals the production default or `NETWATCH_DATABASE_URL`.
- Production still uses `NETWATCH_DATABASE_URL`, and still uses the built-in default when it is unset.
- The existing test and preview guards still refuse.
- `backup --database` acts on the named file, and `restore` refuses the implicit development database.
- Every direct-run script isolates itself or sets the guard before importing the backend.

### Decision needed from you

**Which launcher runs your real monitoring?** On 16 December, `start_servers.bat` (development) wrote to the live file. If you have been using the development launcher as your real monitor, then after this change it will start on an empty development database. Your history stays where it is and is used only by `run_production.bat` or the scheduled task. That is the intended separation, but you should know it before it happens.

Options:
- **A (recommended).** Real monitoring always uses `run_production.bat` or the scheduled task. Development gets its own database.
- **B.** Development refuses to start until a database is named, instead of creating one automatically.

## Priority 2: collector reliability

### What I found

| # | Problem | Evidence |
| --- | --- | --- |
| 1 | **The network sampler can die on its first sample.** The first `_sample_once()` runs before the `try` | `network.py` `_background_sampler` |
| 2 | **The system (CPU) sampler swallows errors without a log line** | `system.py:57`, a bare `except Exception: time.sleep(1.0)` |
| 3 | **Neither sampler is supervised.** Both start at import in `__init__` and expose `_sampler_thread`, not the `start()`, `_is_running` and `_thread` the supervisor needs | `supervisor.py`; `test_reliability.py:306` lists exactly five supervised workers |
| 4 | **Readiness looks only at storage.** If the CPU or network sampler dies, storage keeps saving samples with empty values, so `/api/health/ready` still answers 200 | `health.py` `get_readiness` |
| 5 | **A stalled CPU sampler is not reported as stale.** `_worker_states` checks network, latency, connections and packets for staleness, not system | `health.py` `_worker_states` |
| 6 | **A hung thread is never replaced.** It is reported as `stale` but never restarted ("A thread that hangs cannot be restarted") | `supervisor.py` docstring |

### Proposed change

**1. Give the two samplers a worker interface.** Add `start()`, `stop()`, `_is_running` and `_thread` to `SystemCollector` and `NetworkCollector`, keeping `_sampler_thread` as an alias.
- They still start when the module is imported, so the many tests and services that read them immediately keep working.
- The first network sample moves inside the `try`.
- The CPU loop logs the first failure and the recovery, as the network loop already does.

**2. Supervise them.** Add `system` and `network` to the supervisor's workers, and update `test_every_background_worker_is_supervised`.

**3. Replace a hung sampler.** Each sampler loop carries a generation number. When the supervisor finds a sampler alive but stale for longer than its stale limit (CPU 10 s, network 10 s), it bumps the generation and starts a fresh thread. The old thread exits as soon as its blocking call returns, because its generation no longer matches. A Python thread cannot be killed, so a permanently stuck call leaves one idle thread behind. Replacements are capped at one per minute per sampler, so a broken system call cannot pile up threads. Restarts are counted in `worker_restarts`, as today.

This applies only to the two simple samplers. The other workers (storage, latency, devices, connections, packets) keep today's behaviour: a dead thread is restarted, a stale one is reported. Replacing those is riskier, because they hold sockets, captures and database sessions, and nothing shows it is needed yet.

**4. Readiness covers the required collectors.** `/api/health/ready` answers 200 only when all three hold:
- storage is `LIVE`
- the system sampler is running and fresh
- the network sampler is running and fresh

The body stays `{"status": "ready" | "not_ready"}`, so the public contract and its "no details" test are unchanged. Latency, devices, connections and packets do not affect readiness. An unreachable ping target, missing Npcap, or a quiet LAN is a monitoring result, not an unready server. They stay visible in `/api/health/detailed`. Details stay behind sign-in.

**5. Stale CPU.** Add `system` to the stale checks in `_worker_states`, so `/api/health/detailed` shows `stale` and `degraded` for it too.

### Regression tests to add

All tests use fake or patched collectors and temporary databases, and no real network.

- The network sampler survives an error on its first sample, and logs it.
- The CPU sampler logs its first failure and its recovery.
- The supervisor restarts a dead system or network sampler and counts it.
- The supervisor replaces a hung sampler. The old thread exits once unblocked. Replacement is limited to once a minute.
- Readiness returns 503 when the system or network sampler is dead or stale while storage is `LIVE`, and 200 when all three are fine.
- Readiness ignores a stale latency, device, connection or packet collector.
- `/api/health/detailed` reports a stale CPU sampler.
- Each fix is undone once to confirm its test fails, as `TESTING.md` asks.

### Not changed

Detection thresholds, alert rules, API response shapes, the WebSocket, the frontend and the database schema all stay as they are.

## Live database move (procedure only, not run)

**Rehearsed on 23 December 2026** in Windows PowerShell 5.1.26100 on a scratch copy of the app with a synthetic database (50 devices, 20 alerts, un-checkpointed write-ahead log): all 24 checks passed, including both rollbacks. It was rehearsed again on the merged `main` the same day with 33 checks, which also cover integrity and checksums after each rollback. That second rehearsal found that the "after the new database has collected data" rollback failed as first written: its backup and restore commands were refused because step 8 had cleared `NETWATCH_ENV`. They now name the database with `--database`, and the corrected commands were tested on scratch data.

A review of that fix led to four more corrections, also tested on scratch data in Windows PowerShell 5.1:
- Step 9 compares the logged path, which uses forward slashes, with `$New`, and starts NetWatch in a window of its own.
- Step 8 edits `backend/.env` without losing a missing final newline, the encoding or the line endings, and leaves exactly one `NETWATCH_ENV`.
- Steps 3 and 5 name their databases.

Every command from steps 0 to 9 and both rollbacks was then run as written, in separate clean PowerShell sessions with no `NETWATCH_*` variables set. All checks passed. The step 8 commands also passed 32 scratch `.env` variants: with and without a byte-order mark, CRLF and LF, with and without a final newline, and zero, one or several `NETWATCH_ENV` lines. The real move has not been run.

Run these in PowerShell from the project folder. The new location is `C:\ProgramData\NetWatch`, as recommended in `DEPLOYMENT.md`. The old file is never changed, moved or deleted. It stays as the rollback copy.

Priority 1 is merged, so the development launchers ignore the `backend/.env` line that step 8 adds.

### 0. Settings for this session

```powershell
$Old = (Resolve-Path backend\database\netwatch.db).Path
$OldUrl = "sqlite:///" + ($Old -replace '\\','/')
$NewDir = "C:\ProgramData\NetWatch"
$New = "$NewDir\netwatch.db"
$NewUrl = "sqlite:///C:/ProgramData/NetWatch/netwatch.db"
$Work = "$NewDir\migration"
```

### 1. Stop NetWatch

Stop it with Ctrl+C in its window. If the scheduled task exists:

```powershell
Stop-ScheduledTask -TaskName "NetWatch AI" -ErrorAction SilentlyContinue
```

Check what is still running. Port 8000 on this PC belongs to another project's server, so **stop only NetWatch processes from this folder**:

```powershell
Get-CimInstance Win32_Process -Filter "Name='python.exe'" | Where-Object { $_.CommandLine -match 'backend\.(run|main)' } | Select-Object ProcessId, ExecutablePath, CommandLine | Format-List
```

Each running NetWatch shows as two `python.exe` lines: the virtual environment's launcher and the interpreter it starts. Stopping the launcher stops both. The restore in step 5 also refuses while any process holds the database lock, so a missed process is caught there (rehearsed: exit code 1, database unchanged).

### 2. Fingerprint the old file

```powershell
Get-ChildItem "$Old*" | Select-Object Name, Length, LastWriteTime
```

```powershell
$OldHash = (Get-FileHash $Old -Algorithm SHA256).Hash; $OldHash
```

If `netwatch.db-wal` is larger than 0 bytes, that is fine. The backup in step 3 includes it.

### 3. Verified backup

```powershell
New-Item -ItemType Directory -Force $Work | Out-Null
```

```powershell
venv\Scripts\python -m backend.tools.database backup --to $Work --database $Old
```

It first prints `Database: <path> (named with --database)`, which must be `$Old`. Naming the file makes the command independent of `backend/.env` and of this window's environment. `--keep` is not used, so nothing is deleted. The tool runs an integrity check before it reports success.

```powershell
$Backup = (Get-ChildItem $Work -Filter "netwatch-*.db" | Sort-Object Name | Select-Object -Last 1).FullName; $Backup
```

### 4. Check the backup and the original

```powershell
venv\Scripts\python -m backend.tools.database verify $Backup
```

```powershell
venv\Scripts\python -m backend.tools.database verify $Old
```

The row counts for each table must be identical. `verify` opens files read-only.

Content checksum. This is the same SQL dump of both files, hashed, and must match. The doubled single quotes are deliberate: Windows PowerShell 5.1 strips double quotes from arguments to native programs. This line was tested on a scratch database.

```powershell
$Dump = 'import hashlib,sqlite3,sys,pathlib; c=sqlite3.connect(pathlib.Path(sys.argv[1]).resolve().as_uri()+''?mode=ro'',uri=True); h=hashlib.sha256(); [h.update(l.encode()) for l in c.iterdump()]; print(h.hexdigest())'
```

```powershell
venv\Scripts\python -c $Dump $Old; venv\Scripts\python -c $Dump $Backup
```

### 5. Restore into the new location

```powershell
New-Item -ItemType Directory -Force $NewDir | Out-Null
```

```powershell
venv\Scripts\python -m backend.tools.database restore $Backup --database $New
```

It first prints `Database: <path> (named with --database)`, which must be `$New`. No environment variable from an earlier step is involved, so this also works in a new window once step 0 has been run again.

### 6. Verify the new file

```powershell
venv\Scripts\python -m backend.tools.database verify $New
```

```powershell
venv\Scripts\python -c $Dump $New
```

The row counts and the dump hash must equal those from step 4.

```powershell
(Get-FileHash $Old -Algorithm SHA256).Hash -eq $OldHash
```

That must print `True`: the old file is untouched.

### 7. Restrict access (PowerShell as administrator)

```powershell
icacls $NewDir /inheritance:r /grant:r "${env:USERDOMAIN}\${env:USERNAME}:(OI)(CI)F" "SYSTEM:(OI)(CI)F" "Administrators:(OI)(CI)F"
```

If the scheduled task runs as SYSTEM, it already has access.

### 8. Point production at the new file

These commands change `backend/.env` without printing any of its values. They keep its encoding (UTF-8, with or without a byte-order mark), its line endings and every other setting, including the API key. They write through .NET instead of `Add-Content`, because `Add-Content` always writes Windows line endings and does not check how the file ends.

First check the file's format:

```powershell
$EnvPath = (Resolve-Path backend\.env).Path; $Bytes = [IO.File]::ReadAllBytes($EnvPath); $NL = if ($Bytes -contains 13) { "`r`n" } else { "`n" }
```

```powershell
"UTF-16 (must be False): " + ($Bytes.Length -ge 2 -and (($Bytes[0] -eq 0xFF -and $Bytes[1] -eq 0xFE) -or ($Bytes[0] -eq 0xFE -and $Bytes[1] -eq 0xFF))); "Ends with a newline: " + ($Bytes.Length -eq 0 -or $Bytes[-1] -eq 10)
```

If the first line prints `True`, stop: save the file as UTF-8 in an editor and start step 8 again. If `Ends with a newline` prints `False`, add one now. Without it, the next line would be joined onto the last setting:

```powershell
[IO.File]::AppendAllText($EnvPath, $NL)
```

Check whether the file already names a database. This prints a count only:

```powershell
(Select-String -Path $EnvPath -Pattern '^\s*(export\s+)?NETWATCH_DATABASE_URL\s*=').Count
```

If it prints `0`, add the new one. The line ending matches the rest of the file:

```powershell
[IO.File]::AppendAllText($EnvPath, "NETWATCH_DATABASE_URL=$NewUrl$NL")
```

If it prints `1` or more, edit the file by hand so that exactly one `NETWATCH_DATABASE_URL` line remains, holding the new URL.

**Only if the scheduled task will start NetWatch.** `run_production.bat` sets production mode itself, but the task runs `python -m backend.run` directly and refuses to start unless `backend/.env` says `NETWATCH_ENV=production`.

The command below works the same whether the file has no `NETWATCH_ENV` line, one, or several. It removes every line that sets it, in any form (`NETWATCH_ENV=…`, `export NETWATCH_ENV=…`, with spaces or quotes), then adds a single `NETWATCH_ENV=production` at the end. Commented-out lines and all other lines stay as they are, in order. Trailing blank lines at the end of the file are dropped. If an existing line holds a value you may want back, print those lines first. They hold no secret:

```powershell
Select-String -Path $EnvPath -Pattern '^\s*(export\s+)?NETWATCH_ENV\s*='
```

Then set production mode:

```powershell
$Bytes = [IO.File]::ReadAllBytes($EnvPath); $Bom = $Bytes.Length -ge 3 -and $Bytes[0] -eq 0xEF -and $Bytes[1] -eq 0xBB -and $Bytes[2] -eq 0xBF; $Skip = if ($Bom) { 3 } else { 0 }
$Text = [Text.Encoding]::UTF8.GetString($Bytes, $Skip, $Bytes.Length - $Skip); $NL = if ($Text.Contains("`r`n")) { "`r`n" } else { "`n" }
$Lines = @($Text -split '\r?\n' | Where-Object { $_ -notmatch '^\s*(export\s+)?NETWATCH_ENV\s*=' }); while ($Lines.Count -gt 0 -and $Lines[-1] -eq '') { $Lines = @($Lines | Select-Object -First ($Lines.Count - 1)) }
[IO.File]::WriteAllText($EnvPath, (($Lines + 'NETWATCH_ENV=production') -join $NL) + $NL, (New-Object Text.UTF8Encoding $Bom))
```

Check the result. Both counts must print `1`:

```powershell
(Select-String -Path $EnvPath -Pattern '^\s*(export\s+)?NETWATCH_ENV\s*=').Count; (Select-String -Path $EnvPath -Pattern '^NETWATCH_ENV=production$').Count
```

`run_backend.bat` and `start_servers.bat` still start in development, because the launcher's own setting wins over `backend/.env`. A plain `python -m backend.run`, and the backup tool in a plain shell, now act on the production database. That is what the task needs.

Make sure this window sets no database override. The server started in step 9 inherits this window's environment, and an override there would win over `backend/.env`:

```powershell
Remove-Item Env:NETWATCH_DATABASE_URL, Env:NETWATCH_ENV -ErrorAction SilentlyContinue
```

### 9. Start and check

Start NetWatch in a window of its own, so this window stays free and keeps the session's settings for the checks below:

```powershell
Start-Process -FilePath (Resolve-Path .\run_production.bat).Path -WorkingDirectory (Get-Location).Path
```

Read two lines in the new window:

- `Database (production): C:/ProgramData/NetWatch/netwatch.db`. The log writes the path with forward slashes, as it appears in the database URL.
- `Uvicorn running on http://…:PORT`. That port is the one to check. It is 8000 unless `NETWATCH_PORT` is set.

The log must no longer show the OneDrive warning.

Compare the logged database with the one this procedure created. Paste the path exactly as the log shows it, between the single quotes:

```powershell
$Logged = 'C:/ProgramData/NetWatch/netwatch.db'
```

```powershell
[IO.Path]::GetFullPath($Logged) -eq [IO.Path]::GetFullPath($New)
```

It must print `True`. The comparison accepts forward or back slashes and any letter case, because Windows treats those as the same file. Any other file prints `False`. In that case NetWatch opened the wrong database: close its window and follow the rollback "before anything new was written".

Port 8000 on this PC also belongs to another project's server, so first confirm that this NetWatch owns the port. Set `$Port` to the port from the log:

```powershell
$Port = 8000
```

```powershell
Get-NetTCPConnection -LocalPort $Port -State Listen | ForEach-Object { (Get-CimInstance Win32_Process -Filter "ProcessId=$($_.OwningProcess)").CommandLine }
```

It must show `-m backend.run`. If it shows `uvicorn backend.app.main:app` or anything else, the readiness check below would ask the wrong server. Stop and free the port, or set `NETWATCH_PORT` in `backend/.env` to a free port.

Then, in this window (use `https://` and `--cacert` if TLS is on):

```powershell
curl.exe -s -o NUL -w "%{http_code}" "http://127.0.0.1:$Port/api/health/ready"
```

Expect `200` within about 10 seconds.

```powershell
(Get-FileHash $Old -Algorithm SHA256).Hash -eq $OldHash
```

That must still print `True`, which proves nothing writes to the old file.

### 10. Afterwards

- Keep the old file and `$Work` unchanged for at least 14 days.
- Take a first backup of the new location to another disk.
- Delete nothing without a separate decision.

### Rollback

**Before anything new was written,** for example if a check failed:
1. Stop NetWatch.
2. Remove the `NETWATCH_DATABASE_URL` line from `backend/.env` (rehearsed command):
   ```powershell
   (Get-Content backend\.env) | Where-Object { $_ -notmatch '^\s*NETWATCH_DATABASE_URL\s*=' } | Set-Content backend\.env -Encoding utf8
   ```
3. Start NetWatch.

The old file was never changed, so this is complete.

**After the new database has collected data you want to keep:**

Both commands name their database with `--database`, so they work in any shell, whatever `backend/.env` and the session say. Each prints `Database: <path> (named with --database)` before it acts. If this is a new PowerShell window, run step 0 and the `$Dump` line from step 4 again first.

1. Stop NetWatch.
2. Back up the new file:
   ```powershell
   venv\Scripts\python -m backend.tools.database backup --to $Work --database $New
   ```
   ```powershell
   $Back = (Get-ChildItem $Work -Filter "netwatch-*.db" | Sort-Object Name | Select-Object -Last 1).FullName; $Back
   ```
3. Restore that backup into the old location. This refuses while anything still holds the old file's lock.
   ```powershell
   venv\Scripts\python -m backend.tools.database restore $Back --database $Old
   ```
   The tool keeps the replaced file as `netwatch-before-restore-….db`.
4. Check the result. The row counts and the dump hash must match:
   ```powershell
   venv\Scripts\python -m backend.tools.database verify $Old; venv\Scripts\python -m backend.tools.database verify $Back
   ```
   ```powershell
   venv\Scripts\python -c $Dump $Old; venv\Scripts\python -c $Dump $Back
   ```
5. Revert `backend/.env` with the command above. If you set `NETWATCH_ENV=production` in step 8 for the scheduled task, leave it: production then runs on the old file.
6. Start NetWatch, and check its log names the old file.

## Order of work, once approved

1. Priority 1 code, tests and docs.
2. Priority 2 code and tests.
3. The full checks: backend tests, frontend type-check, lint, tests and build, and the browser tests.
4. A report, then your decision on committing.
5. You run, or explicitly approve, the database move.
6. Only then Priority 3 and 4, then the sustained run.
