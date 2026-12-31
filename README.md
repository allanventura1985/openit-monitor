# OpenIT Monitor

A free, local-first infrastructure reachability monitor for IT administrators, home labs and small businesses. OpenIT Monitor is an independent MIT-licensed project.

## v0.2.0 — preview

- Add, edit, pause or remove up to 100 authorized IPv4 devices.
- Device category summaries and status/category/search filters, including PCs and printers.
- Automatic ICMP checks (8 concurrent); choose 5, 10, 30 or 60 seconds between completed rounds. Default: 30 seconds.
- Atomic CSV import: header `name,address,category`; duplicate addresses rejected.
- Latency chart (latest 120 checks; stores up to 300 samples per device).
- Optional browser sound when a previously online device becomes unreachable while the dashboard is open; enable with Sound off/on. Not a background notification.
- Persistent SQLite device records, settings and last 5,000 status events.
- Local browser interface; no cloud account or paid service required.

## Upgrade from v0.1.0 (Windows)

1. Stop the monitoring CMD server with Ctrl+C.
2. Copy the existing `data` folder to a safe private backup location outside the repository.
3. Extract the update archive in a temporary folder. Copy the included files and folders into the existing OpenIT Monitor installation folder; replace matching source files. **Do not overwrite, rename or delete `data` or `.venv`.**
4. Double-click `Start_Monitor.bat` or start with the existing command below.
5. Open/reload http://127.0.0.1:8000 (Ctrl+F5), confirm your devices and history remain and test the new features.

The database is migrated automatically on startup. If you need to roll back, stop the server, restore the backup and use the previous source version. Keep real device data out of public commits.

## Quick start (Windows)

Install Python 3.11 or newer. Download or clone this repository. You may double-click Start_Monitor.bat, or open PowerShell in its folder:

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

The application creates `data/monitor.sqlite3` in the working directory by default. Stop the application before copying the database for backup. Deleting a device deletes its history. Changing the IP address clears the device latency samples, but keeps recorded event labels. Events from v0.1 use the name and address stored at migration time. Set `OPENIT_DB` to use an alternative database path. Never commit real monitoring data.

Only check devices you own or are authorized to monitor. An unreachable result means no usable ICMP echo reply, not necessarily that the device is down; firewalls may block ICMP. Missing ping tooling or known permission failures are shown as unknown. CCTV video, SNMP, disk, CPU, authentication and remote access are not implemented. This preview is intended for a single local operator. Do not expose it to the internet or a shared network. Run one worker only.

## Development

```sh
python -m pip install -r requirements-dev.txt
python -m unittest discover -s tests -v
```

Tests use a temporary database and a simulated probe. Real device checks should also be verified on your operating system.

## Roadmap

- v0.2: device editing, check settings, maintenance, importing, latency history (implemented)
- v0.3: downtime intervals, configurable retention and notification improvements
- v0.4: report export
- v0.5: optional service and server health monitoring
- v1.0: stability and security review

Contributions and feedback are welcome via GitHub issues and pull requests. See CONTRIBUTING.md and SECURITY.md. Licensed under MIT; see LICENSE.
