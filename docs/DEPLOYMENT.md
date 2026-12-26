# Deployment guide

How to run NetWatch AI for real use on one Windows PC, and how to update, back up and recover it. Linux notes are at the end.

Commands are for PowerShell, run from the project folder. `[tested]` marks procedures that were run while writing this guide.

## How it runs in production

One Python process does everything: it collects data, stores it in SQLite, and serves both the API and the built dashboard on one address. No second web server is needed.

- **One process per database.** A second one refuses to start with "Another NetWatch process (PID …) is already using this database". The lock disappears with the process, even after a crash.
- **One instance per PC.** NetWatch reports on the PC it runs on.
- **Never use `uvicorn --workers`.** Start it with `python -m backend.run` or `run_production.bat`. The plain `uvicorn` command ignores the HTTPS and proxy settings.

Development is different: `start_servers.bat` runs the Vite development server on plain HTTP, on this PC only unless it is started with `--lan`. Do not use it for production.

## Install [tested]

You need Python 3.12 and Node.js 22. Node is used only to build the dashboard.

```powershell
python -m venv venv
```

```powershell
venv\Scripts\python -m pip install -r backend/requirements.txt -c backend/constraints.txt
```

```powershell
npm --prefix frontend ci
```

```powershell
npm --prefix frontend run build
```

`constraints.txt` holds the exact versions that were tested together.

## Configure

Put settings in `backend/.env`. [.env.example](../.env.example) lists all of them with explanations. Real environment variables win over the file.

| Setting | Production value |
| --- | --- |
| `NETWATCH_ENV` | `production`. `run_production.bat` sets it. Turns on the dashboard, turns off the API documentation pages, and refuses to start without a key |
| `NETWATCH_API_KEY` | Required. Create one with `venv\Scripts\python -c "import secrets; print(secrets.token_urlsafe(32))"` |
| `NETWATCH_DATABASE_URL` | A folder that is not synced, e.g. `sqlite:///C:/ProgramData/NetWatch/netwatch.db` |
| `NETWATCH_HOST` | `127.0.0.1` for this PC only, `0.0.0.0` for other devices too. The second needs HTTPS: production refuses to start on a network address without it, unless `NETWATCH_ALLOW_PLAINTEXT_NETWORK=1` is set |
| `NETWATCH_SSL_CERTFILE`, `NETWATCH_SSL_KEYFILE` | Set both or neither. With only one, NetWatch refuses to start |
| `NETWATCH_CORS_ORIGINS` | Every address you open the dashboard at, e.g. `https://192.168.1.20:8000,https://localhost:8000`. Without it, a browser at that address cannot sign in or receive live data |
| `NETWATCH_TOTP_SECRET` | Optional second factor |

### Which database each way of starting uses

| Started with | Kind | Database |
| --- | --- | --- |
| `run_production.bat`, the "NetWatch AI" sign-in task, or the SYSTEM task with `NETWATCH_ENV=production` | Production | `NETWATCH_DATABASE_URL`, else `backend/database/netwatch.db` |
| `start_servers.bat` or `run_backend.bat` | Development | `NETWATCH_DEV_DATABASE_URL`, else `%LOCALAPPDATA%\NetWatch\dev\netwatch-dev.db`. Never the production database: it refuses to start on that file |
| `python -m backend.run` with neither setting | Development | Refuses to start until `NETWATCH_DEV_DATABASE_URL` is set |
| Tests, browser tests, previews | Test | A temporary file named in `NETWATCH_DATABASE_URL`. Refuses to start without one |

The log names the database at startup, for example `Database (production): C:\ProgramData\NetWatch\netwatch.db`.

**Keep the database out of OneDrive.** Syncing can lock the file or copy it in the middle of a write. NetWatch logs a warning at startup when the path contains "OneDrive". To move an existing database, make a backup, change the setting, then restore the backup (see below).

Expect about 600 MB for seven days of samples on a PC with five network adapters. `TELEMETRY_RETENTION_DAYS` changes how long samples are kept.

## HTTPS [tested]

Without HTTPS, anyone on the same network can read the operator key. `openssl` comes with Git for Windows. Replace the address with this PC's own:

```powershell
openssl req -x509 -newkey rsa:2048 -nodes -days 365 -keyout netwatch-key.pem -out netwatch-cert.pem -subj "/CN=netwatch" -addext "subjectAltName=DNS:localhost,IP:127.0.0.1,IP:192.168.1.20"
```

Store both files outside the project folder, readable only by the account that runs NetWatch. Browsers warn about a certificate you made yourself until each device trusts it. On Windows, import `netwatch-cert.pem` into "Trusted Root Certification Authorities". Never share the key file.

To let other devices connect, allow the port on private networks (PowerShell as administrator):

```powershell
New-NetFirewallRule -DisplayName "NetWatch AI" -Direction Inbound -Protocol TCP -LocalPort 8000 -Action Allow -Profile Private
```

## Start

```powershell
.\run_production.bat
```

Packet capture needs Npcap or an administrator window. Everything else works without it.

### Start at sign-in, and back up daily [tested]

Task Scheduler is built in and needs no extra software. These two tasks run as your own account, with no administrator rights and no change to `backend/.env`:

- **NetWatch AI** starts `run_production.bat` when you sign in, in a hidden window. It tries again every 15 minutes, so NetWatch is back within 15 minutes if it stops. A running NetWatch is left alone. Its log goes to `C:\ProgramData\NetWatch\logs\netwatch.log`, and the log of the run before is kept as `netwatch-previous.log`.
- **NetWatch AI backup** makes a checked backup every day at 03:00, or as soon as possible after a missed run, into `C:\ProgramData\NetWatch\backups`, and keeps the newest 7. Its log goes to `C:\ProgramData\NetWatch\logs\backup.log`.

Run this from the project folder in an ordinary PowerShell window. Project paths with spaces are not supported by these commands.

```powershell
$Repo = (Get-Location).Path; $Data = "C:\ProgramData\NetWatch"; $Logs = "$Data\logs"; $Backups = "$Data\backups"
New-Item -ItemType Directory -Force $Logs, $Backups | Out-Null
$User = "$env:USERDOMAIN\$env:USERNAME"
$Principal = New-ScheduledTaskPrincipal -UserId $User -LogonType Interactive -RunLevel Limited

$run = "move /y $Logs\netwatch.log $Logs\netwatch-previous.log >nul 2>&1 & $Repo\run_production.bat < NUL > $Logs\netwatch.log 2>&1"
$action = New-ScheduledTaskAction -Execute "conhost.exe" -Argument "--headless cmd.exe /c $run" -WorkingDirectory $Repo
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $User
$trigger.Repetition = (New-ScheduledTaskTrigger -Once -At "00:00" -RepetitionInterval (New-TimeSpan -Minutes 15)).Repetition
$settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -ExecutionTimeLimit ([TimeSpan]::Zero) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1)
Register-ScheduledTask -TaskName "NetWatch AI" -Action $action -Trigger $trigger -Settings $settings -Principal $Principal | Out-Null

$backup = "$Repo\venv\Scripts\python.exe -m backend.tools.database --database $Data\netwatch.db backup --to $Backups --keep 7 > $Logs\backup.log 2>&1"
$action = New-ScheduledTaskAction -Execute "conhost.exe" -Argument "--headless cmd.exe /c $backup" -WorkingDirectory $Repo
$trigger = New-ScheduledTaskTrigger -Daily -At "03:00"
$settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Hours 4) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable
Register-ScheduledTask -TaskName "NetWatch AI backup" -Action $action -Trigger $trigger -Settings $settings -Principal $Principal | Out-Null
```

Start NetWatch now, without signing out and in again:

```powershell
Start-ScheduledTask -TaskName "NetWatch AI"
```

**Stopping NetWatch** (before a restore or an update). `Stop-ScheduledTask` alone is not enough: it ends the hidden window, but NetWatch keeps running. Pause the task, so it does not start NetWatch again, then end NetWatch:

```powershell
Disable-ScheduledTask -TaskName "NetWatch AI" | Out-Null
Get-CimInstance Win32_Process -Filter "Name='python.exe'" | Where-Object { $_.CommandLine -match 'venv\\Scripts\\python\.exe.*backend\.run' } | ForEach-Object { taskkill.exe /PID $_.ProcessId /T /F }
```

Recent writes are in the database's log file and are kept. Start it again afterwards:

```powershell
Enable-ScheduledTask -TaskName "NetWatch AI" | Out-Null; Start-ScheduledTask -TaskName "NetWatch AI"
```

Limits:
- NetWatch runs only while you are signed in. Signing out stops it, and nothing runs before the first sign-in after a restart.
- `conhost --headless` hides the window. It works on Windows 11 but is not documented by Microsoft. If it stops working, remove `conhost.exe --headless` from the action, so that `cmd.exe` runs in a visible window.
- The backup runs only while you are signed in, and catches up after the next sign-in.
- The backup's time limit counts time spent in sleep or standby. 4 hours lets a backup that standby interrupted finish when the PC wakes, instead of being recorded as terminated (`0x41306`). A backup that is really stuck is still stopped, and the next day's run is not held up.
- Both tasks keep everything on this disk. Copy `C:\ProgramData\NetWatch\backups` to another disk or computer as well.

Packet capture needs Npcap. These tasks do not run as administrator.

### Start before sign-in (not tested)

To run NetWatch from boot, before anyone signs in, register it as SYSTEM instead. Run as administrator:

```powershell
$folder = (Get-Location).Path
$action = New-ScheduledTaskAction -Execute "$folder\venv\Scripts\python.exe" -Argument "-m backend.run" -WorkingDirectory $folder
$trigger = New-ScheduledTaskTrigger -AtStartup
$settings = New-ScheduledTaskSettingsSet -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) -ExecutionTimeLimit ([TimeSpan]::Zero) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
Register-ScheduledTask -TaskName "NetWatch AI" -Action $action -Trigger $trigger -Settings $settings -User "SYSTEM" -RunLevel Highest
```

Set `NETWATCH_ENV=production` in `backend/.env` for this, because the task does not use the batch file. A plain `python -m backend.run`, and the backup tool in a plain shell, then act on the production database. SYSTEM has full control of the PC, so only administrators may be able to change the project folder, the virtual environment and `backend/.env`. Keep the project folder out of OneDrive, or set it to "Always keep on this device", because SYSTEM cannot download files that OneDrive has moved to the cloud. These commands were checked for valid syntax but the task was not registered during testing.

## Check that it works [tested]

| Address | Sign-in | Meaning |
| --- | --- | --- |
| `/api/health` | No | The process answers. Always 200 |
| `/api/health/ready` | No | 200 only while samples are being stored and the CPU and network readings are current, else 503. Ping, devices, connections and packet capture do not count. Use this after an update or restore |
| `/api/health/detailed` | Yes | Database, each collector, and how often workers were restarted |

`telemetry_status` is `STOPPED`, `WARMING_UP`, `LIVE`, or `STALE` when no sample was stored for 15 seconds. Collectors are `running`, `stale` (alive but without recent results), `failed` or `stopped`.

```powershell
curl.exe https://localhost:8000/api/health/ready --cacert netwatch-cert.pem
```

## Back up and restore [tested]

A backup is safe while NetWatch runs. It is checked before it counts as done. The daily task above does this automatically.

```powershell
venv\Scripts\python -m backend.tools.database --database C:\ProgramData\NetWatch\netwatch.db backup --to D:\NetWatchBackups --keep 7
```

The tool first prints the database it reads, for example `Database: C:\ProgramData\NetWatch\netwatch.db (named with --database)`. Name the file with `--database`, as above: `backend/.env` usually says `development`, and without `--database` the tool then refuses. Where `NETWATCH_ENV=production` applies, it may be left out. A network share works as the target too. `--keep 7` removes the oldest backups this tool made, and never any other file. Without `--to`, backups go to a `backups` folder beside the database. Keep a copy on another disk.

Check an old backup at any time:

```powershell
venv\Scripts\python -m backend.tools.database verify D:\NetWatchBackups\netwatch-20260101-030000.db
```

To restore, stop NetWatch first (with the scheduled task, see "Stopping NetWatch" above). The tool refuses while it runs.

```powershell
venv\Scripts\python -m backend.tools.database --database C:\ProgramData\NetWatch\netwatch.db restore D:\NetWatchBackups\netwatch-20260101-030000.db
```

The previous database is kept beside the new one as `netwatch-before-restore-….db`. Restoring that file undoes the restore. Delete it once everything works. The backup file itself is not changed.

Backups contain your device list, addresses and alerts. Protect them like the database. `backend/.env` and the certificate are not included, so keep a separate copy of those.

## Update

1. Make a backup.
2. Note the current version: `git rev-parse --short HEAD`.
3. Stop NetWatch with Ctrl+C or by stopping the task. It finishes within about 15 seconds, or longer if the database is locked.
4. Get the new version: `git pull`.
5. Repeat the install commands for Python packages and the dashboard.
6. Start NetWatch and check `/api/health/ready`.

Database changes are applied at startup, in one step that either completes or changes nothing. If it fails, NetWatch stops and logs the reason. Restarting signs everyone out.

## Roll back [tested]

1. Stop NetWatch.
2. `git checkout` the version you noted.
3. Repeat the install commands.
4. Start it and check `/api/health/ready`.

The version before this one runs on the updated database, so the backup is needed only if data was damaged. A newer database opened by older code is left unchanged.

## Problems

| Symptom | Cause and fix |
| --- | --- |
| "Another NetWatch process … is already using this database" | It is already running, perhaps from the scheduled task. Stop that one (see "Stopping NetWatch") |
| NetWatch stopped | Read `C:\ProgramData\NetWatch\logs\netwatch.log`, or `netwatch-previous.log` if it was started again since. The sign-in task starts it again within 15 minutes |
| The API works but there is no dashboard | It was not built. Run the two `npm` commands, then restart |
| Sign-in fails with "CSRF check failed: request origin not allowed", or signed in but "Sign in to see live data" | The address is missing from `NETWATCH_CORS_ORIGINS` |
| "Refusing to listen on … without HTTPS in production" | `NETWATCH_HOST` is a network address and HTTPS is off. Set `NETWATCH_SSL_CERTFILE` and `NETWATCH_SSL_KEYFILE`, or keep `NETWATCH_HOST=127.0.0.1` |
| "New readings aren't being saved" | The database cannot be written. Check free disk space, permissions and the log. Live values continue, history and alerts are paused |
| "Migration failed … No changes were kept" | Read the error above it. The database is unchanged, so the previous version still works |
| Protocols says "Permission required" | Install Npcap or run as administrator |

### Change the operator key

1. Put the old key in `NETWATCH_API_KEY_PREVIOUS` and a new one in `NETWATCH_API_KEY`, then restart.
2. Update scripts that send the key, then clear `NETWATCH_API_KEY_PREVIOUS` and restart again.

If the key may have leaked, skip the first step and replace it directly.

## Behind a reverse proxy

Optional, for example to use an existing certificate setup. Keep `NETWATCH_HOST=127.0.0.1`, and let the proxy forward everything:

```nginx
location / {
    proxy_pass http://127.0.0.1:8000;
    proxy_http_version 1.1;
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto $scheme;
    proxy_set_header Upgrade $http_upgrade;
    proxy_set_header Connection "upgrade";
    proxy_read_timeout 3600s;
}
```

Set `NETWATCH_COOKIE_SECURE=true` and list the public address in `NETWATCH_CORS_ORIGINS`. Sign-in limits use the client address the proxy reports. If the proxy runs on another machine, set `NETWATCH_TRUSTED_PROXIES` to its address, and never to a range that includes users' devices. This setup was not tested for this release.

## Linux

The code supports Linux, but only Windows is tested. The install steps are the same, with `venv/bin/python`. A minimal systemd unit:

```ini
[Unit]
Description=NetWatch AI
After=network-online.target

[Service]
User=netwatch
WorkingDirectory=/opt/netwatch
EnvironmentFile=/etc/netwatch.env
ExecStart=/opt/netwatch/venv/bin/python -m backend.run
Restart=on-failure
NoNewPrivileges=true
ProtectSystem=strict
ReadWritePaths=/var/lib/netwatch
PrivateTmp=true

[Install]
WantedBy=multi-user.target
```

Make `/etc/netwatch.env` readable only by root, and point `NETWATCH_DATABASE_URL` at `/var/lib/netwatch`. Packet capture uses Windows raw sockets or Npcap, so expect "Permission required" for protocol data.
