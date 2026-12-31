# OpenIT Monitor

A free, local-first infrastructure reachability monitor for IT administrators, home labs and small businesses. OpenIT Monitor is an independent MIT-licensed project.

## v0.1.0 — early preview

- Add or remove up to 100 IPv4 devices with network categories.
- Automatic ICMP ping rounds, eight concurrent checks, with 30 seconds between rounds.
- Dashboard with online, unreachable, pending and unknown totals, search and status filters.
- Last checked time and measured ICMP latency when available.
- SQLite persistence and recent status-change history (retained latest 5,000 changes).
- Local browser interface; no cloud account or paid service required.

## Quick start (Windows)

Install Python 3.11 or newer. Download or clone this repository, then open PowerShell in its folder:

```powershell
py -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe -m uvicorn openit_monitor.app:app --host 127.0.0.1 --port 8000
```

Open **http://127.0.0.1:8000** in your browser. Add an authorized device, or add 127.0.0.1 to check the host itself. Click Check now or wait for the next round. Keep the terminal running; Ctrl+C stops monitoring.

## Linux / macOS

Install Python 3.11+ and the system ping utility (on Linux, generally iputils-ping).

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m uvicorn openit_monitor.app:app --host 127.0.0.1 --port 8000
```

## Data and limitations

The application creates `data/monitor.sqlite3` in the working directory by default. Stop the application before copying the database for backup. Deleting a device deletes its history. Set `OPENIT_DB` to use an alternative database path. Never commit real monitoring data.

Only check devices you own or are authorized to monitor. An unreachable result means no usable ICMP echo reply, not necessarily that the device is down; firewalls may block ICMP. Missing ping tooling or known permission failures are shown as unknown. CCTV video, SNMP, disk, CPU, authentication and remote access are not implemented. This preview is intended for a single local operator. Do not expose it to the internet or a shared network. Run one worker only.

## Development

```sh
python -m pip install -r requirements-dev.txt
python -m unittest discover -s tests -v
```

Tests use a temporary database and a simulated probe. Real device checks should also be verified on your operating system.

## Roadmap

- v0.2: device editing, check settings, and configurable retention
- v0.3: downtime intervals and notifications
- v0.4: report export
- v0.5: optional service and server health monitoring
- v1.0: stability and security review

Contributions and feedback are welcome via GitHub issues and pull requests. See CONTRIBUTING.md and SECURITY.md. Licensed under MIT; see LICENSE.
