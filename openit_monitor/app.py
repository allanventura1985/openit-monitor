"""Local-first infrastructure monitoring web application."""
import asyncio
import csv
import io
import logging
import ipaddress
import os
import platform
import re
import shutil
import sqlite3
import subprocess
from contextlib import asynccontextmanager, contextmanager
from datetime import datetime, timezone
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, ValidationError, field_validator
from starlette.middleware.trustedhost import TrustedHostMiddleware

CATEGORIES = ("CCTV", "Access point", "Router", "Server", "Internet", "PC / Workstation", "Printer", "Other")
STATIC = Path(__file__).parent / "static"
INTERVAL = 30
INTERVALS = (5, 10, 30, 60)
MAX_DEVICES = 100
LOG = logging.getLogger(__name__)


class Device(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    address: str = Field(min_length=1, max_length=45)
    category: str = "Other"

    @field_validator("name")
    @classmethod
    def clean_name(cls, value):
        if not value.strip():
            raise ValueError("Name is required")
        return value.strip()

    @field_validator("address")
    @classmethod
    def valid_address(cls, value):
        address = ipaddress.ip_address(value.strip())
        if address.version != 4 or address.is_multicast or address.is_unspecified or str(address) == "255.255.255.255":
            raise ValueError("Enter a unicast IPv4 address")
        return str(address)

    @field_validator("category")
    @classmethod
    def valid_category(cls, value):
        if value not in CATEGORIES:
            raise ValueError("Invalid category")
        return value


class Settings(BaseModel):
    interval: int

    @field_validator("interval")
    @classmethod
    def valid_interval(cls, value):
        if value not in INTERVALS:
            raise ValueError("Choose 5, 10, 30 or 60 seconds")
        return value


class ImportCSV(BaseModel):
    csv_text: str = Field(min_length=1, max_length=50000)


class Maintenance(BaseModel):
    paused: bool


@contextmanager
def database(path):
    connection = sqlite3.connect(path, timeout=10)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    try:
        with connection:
            yield connection
    finally:
        connection.close()


def initialize(path):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with database(path) as db:
        db.executescript("""
        CREATE TABLE IF NOT EXISTS devices (
          id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL,
          address TEXT UNIQUE NOT NULL, category TEXT NOT NULL,
          status TEXT NOT NULL DEFAULT 'pending', latency REAL, checked_at TEXT
        );
        CREATE TABLE IF NOT EXISTS events (
          id INTEGER PRIMARY KEY, device_id INTEGER NOT NULL REFERENCES devices(id) ON DELETE CASCADE,
          status TEXT NOT NULL, at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS samples (
          id INTEGER PRIMARY KEY, device_id INTEGER NOT NULL REFERENCES devices(id) ON DELETE CASCADE,
          at TEXT NOT NULL, status TEXT NOT NULL, latency REAL
        );
        CREATE INDEX IF NOT EXISTS samples_device_id ON samples(device_id,id);
        CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value INTEGER NOT NULL);
        INSERT OR IGNORE INTO settings(key,value) VALUES('interval',30);
        """)
        columns = {row["name"] for row in db.execute("PRAGMA table_info(devices)")}
        event_columns = {row["name"] for row in db.execute("PRAGMA table_info(events)")}
        if "device_name" not in event_columns:
            db.execute("ALTER TABLE events ADD COLUMN device_name TEXT")
            db.execute("ALTER TABLE events ADD COLUMN device_address TEXT")
            db.execute("UPDATE events SET device_name=(SELECT name FROM devices WHERE id=events.device_id), device_address=(SELECT address FROM devices WHERE id=events.device_id)")
        if "paused" not in columns:
            db.execute("ALTER TABLE devices ADD COLUMN paused INTEGER NOT NULL DEFAULT 0")
        if "revision" not in columns:
            db.execute("ALTER TABLE devices ADD COLUMN revision INTEGER NOT NULL DEFAULT 0")


def ping(address):
    """Return online/offline/unknown and ICMP round-trip time, when available."""
    executable = shutil.which("ping")
    if not executable:
        return "unknown", None
    args = [executable, "-n", "1", "-w", "1500", address] if platform.system() == "Windows" else [executable, "-c", "1", address]
    try:
        result = subprocess.run(args, capture_output=True, text=True, errors="replace", timeout=4, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if platform.system() == "Windows" else 0, env={**os.environ, "LC_ALL": "C"})
    except subprocess.TimeoutExpired:
        return "offline", None
    except OSError:
        return "unknown", None
    output = result.stdout + result.stderr
    if re.search(r"permission|not permitted|access denied|general failure", output, re.I):
        return "unknown", None
    match = re.search(r"time\s*([=<])\s*([0-9.]+)\s*ms", output, re.I)
    # Windows ping can exit zero on destination-unreachable replies.
    if result.returncode == 0 and (match or re.search(r"ttl[=\s]", output, re.I)):
        return "online", float(match.group(2)) if match else None
    return ("offline" if result.returncode in (0, 1) else "unknown"), None


def now_utc():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def add_event(db, device_id, status, now):
    db.execute("INSERT INTO events(device_id,status,at,device_name,device_address) SELECT id,?,?,name,address FROM devices WHERE id=?", (status,now,device_id))
    db.execute("DELETE FROM events WHERE id NOT IN (SELECT id FROM events ORDER BY id DESC LIMIT 5000)")


def record(path, device_id, status, latency, revision=0):
    now = now_utc()
    with database(path) as db:
        db.execute("BEGIN IMMEDIATE")
        old = db.execute("SELECT status,paused,revision FROM devices WHERE id=?", (device_id,)).fetchone()
        if old is None or old["paused"] or old["revision"] != revision:
            return
        db.execute("UPDATE devices SET status=?,latency=?,checked_at=? WHERE id=?", (status, latency, now, device_id))
        if old["status"] != status:
            add_event(db, device_id, status, now)
        db.execute("INSERT INTO samples(device_id,at,status,latency) VALUES(?,?,?,?)", (device_id, now, status, latency))
        db.execute("DELETE FROM samples WHERE device_id=? AND id < COALESCE((SELECT id FROM samples WHERE device_id=? ORDER BY id DESC LIMIT 1 OFFSET 299),0)", (device_id,device_id))



def create_app(db_path=None, probe=ping, auto_monitor=True):
    path = Path(db_path or os.environ.get("OPENIT_DB", "data/monitor.sqlite3"))

    async def scan(app):
        async with app.state.scan_lock:
            with database(path) as db:
                rows = list(db.execute("SELECT id,address,revision FROM devices WHERE paused=0"))
            semaphore = asyncio.Semaphore(8)

            async def check(row):
                async with semaphore:
                    try:
                        status, latency = await asyncio.to_thread(probe, row["address"])
                    except Exception:
                        LOG.exception("Probe failed for device %s", row["id"])
                        status, latency = "unknown", None
                    record(path, row["id"], status, latency, row["revision"])

            await asyncio.gather(*(check(row) for row in rows))

    async def monitor(app):
        while True:
            try:
                await scan(app)
            except Exception:
                LOG.exception("Monitoring round failed")
            with database(path) as db:
                interval = db.execute("SELECT value FROM settings WHERE key='interval'").fetchone()[0]
            await asyncio.sleep(interval if interval in INTERVALS else INTERVAL)

    @asynccontextmanager
    async def lifespan(app):
        initialize(path)
        app.state.scan_lock = asyncio.Lock()
        task = asyncio.create_task(monitor(app)) if auto_monitor else None
        try:
            yield
        finally:
            if task:
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass

    app = FastAPI(title="OpenIT Monitor", version="0.2.0", lifespan=lifespan)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1", "testserver"])
    app.mount("/static", StaticFiles(directory=STATIC), name="static")

    @app.middleware("http")
    async def local_write_guard(request: Request, call_next):
        from fastapi.responses import JSONResponse
        if request.method not in ("GET", "HEAD", "OPTIONS") and request.headers.get("X-OpenIT-Local") != "1":
            return JSONResponse({"detail": "Local request header required"}, status_code=403)
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.get("/")
    def index():
        return FileResponse(STATIC / "index.html")

    @app.get("/api/devices")
    def devices():
        with database(path) as db:
            return [dict(row) for row in db.execute("SELECT * FROM devices ORDER BY name COLLATE NOCASE")]

    @app.post("/api/devices", status_code=201)
    def add(device: Device):
        with database(path) as db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT count(*) FROM devices").fetchone()[0] >= MAX_DEVICES:
                raise HTTPException(409, "Maximum 100 devices")
            try:
                cursor = db.execute("INSERT INTO devices(name,address,category) VALUES(?,?,?)", (device.name, device.address, device.category))
            except sqlite3.IntegrityError:
                raise HTTPException(409, "Address already monitored")
            return {"id": cursor.lastrowid}

    @app.post("/api/devices/import", status_code=201)
    def import_devices(payload: ImportCSV):
        reader = csv.DictReader(io.StringIO(payload.csv_text.lstrip("\ufeff")), strict=True)
        entries = []
        try:
            if reader.fieldnames != ["name", "address", "category"]:
                raise HTTPException(422, "CSV header must be name,address,category")
            for row in reader:
                if None in row or any(value is None for value in row.values()):
                    raise HTTPException(422, f"Invalid columns on line {reader.line_num}")
                try:
                    entries.append(Device(**{key: value.strip() for key, value in row.items()}))
                except ValidationError:
                    raise HTTPException(422, f"Invalid device on line {reader.line_num}") from None
                if len(entries) > MAX_DEVICES:
                    raise HTTPException(409, "Maximum 100 devices")
        except csv.Error:
            raise HTTPException(422, "Invalid CSV format") from None
        if not entries:
            raise HTTPException(422, "CSV has no devices")
        with database(path) as db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT count(*) FROM devices").fetchone()[0] + len(entries) > MAX_DEVICES:
                raise HTTPException(409, "Maximum 100 devices")
            try:
                db.executemany("INSERT INTO devices(name,address,category) VALUES(?,?,?)", [(d.name,d.address,d.category) for d in entries])
            except sqlite3.IntegrityError:
                raise HTTPException(409, "Duplicate address; no devices imported") from None
        return {"imported": len(entries)}

    @app.put("/api/devices/{device_id}")
    def edit(device_id: int, device: Device):
        with database(path) as db:
            db.execute("BEGIN IMMEDIATE")
            old = db.execute("SELECT * FROM devices WHERE id=?", (device_id,)).fetchone()
            if not old:
                raise HTTPException(404, "Device not found")
            try:
                if old["address"] != device.address:
                    db.execute("UPDATE devices SET name=?,address=?,category=?,status=?,latency=NULL,checked_at=NULL,revision=revision+1 WHERE id=?", (device.name,device.address,device.category,"maintenance" if old["paused"] else "pending",device_id))
                    # Old latency belongs to a different endpoint. Keep historical events with the old address.
                    db.execute("DELETE FROM samples WHERE device_id=?", (device_id,))
                else:
                    db.execute("UPDATE devices SET name=?,category=? WHERE id=?", (device.name,device.category,device_id))
            except sqlite3.IntegrityError:
                raise HTTPException(409, "Address already monitored") from None
        return {"updated": True}

    @app.put("/api/devices/{device_id}/maintenance")
    def maintenance(device_id: int, payload: Maintenance):
        with database(path) as db:
            db.execute("BEGIN IMMEDIATE")
            old = db.execute("SELECT paused FROM devices WHERE id=?", (device_id,)).fetchone()
            if not old:
                raise HTTPException(404, "Device not found")
            if bool(old["paused"]) != payload.paused:
                status = "maintenance" if payload.paused else "pending"
                db.execute("UPDATE devices SET paused=?,status=?,latency=NULL,checked_at=NULL,revision=revision+1 WHERE id=?", (int(payload.paused),status,device_id))
                add_event(db,device_id,status,now_utc())
        return {"paused": payload.paused}

    @app.get("/api/devices/{device_id}/history")
    def history(device_id: int):
        with database(path) as db:
            if not db.execute("SELECT id FROM devices WHERE id=?", (device_id,)).fetchone():
                raise HTTPException(404,"Device not found")
            rows = db.execute("SELECT at,status,latency FROM samples WHERE device_id=? ORDER BY id DESC LIMIT 120",(device_id,)).fetchall()
            return [dict(row) for row in reversed(rows)]

    @app.get("/api/settings")
    def get_settings():
        with database(path) as db:
            return {"interval": db.execute("SELECT value FROM settings WHERE key='interval'").fetchone()[0]}

    @app.put("/api/settings")
    def set_settings(settings: Settings):
        with database(path) as db:
            db.execute("UPDATE settings SET value=? WHERE key='interval'",(settings.interval,))
        return {"interval": settings.interval}

    @app.delete("/api/devices/{device_id}")
    def remove(device_id: int):
        with database(path) as db:
            if not db.execute("DELETE FROM devices WHERE id=?", (device_id,)).rowcount:
                raise HTTPException(404, "Device not found")
        return {"removed": True}

    @app.get("/api/events")
    def events():
        with database(path) as db:
            return [dict(row) for row in db.execute("SELECT e.at,e.status,COALESCE(e.device_name,d.name) AS name,COALESCE(e.device_address,d.address) AS address FROM events e JOIN devices d ON d.id=e.device_id ORDER BY e.id DESC LIMIT 100")]

    @app.post("/api/scan")
    async def scan_now():
        if app.state.scan_lock.locked():
            raise HTTPException(409, "A check is already running")
        await scan(app)
        return {"completed": True}

    return app


app = create_app()
