"""Local-first infrastructure monitoring web application."""
import asyncio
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
from pydantic import BaseModel, Field, field_validator
from starlette.middleware.trustedhost import TrustedHostMiddleware

CATEGORIES = ("CCTV", "Access point", "Router", "Server", "Internet", "Other")
STATIC = Path(__file__).parent / "static"
INTERVAL = 30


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
        """)


def ping(address):
    """Return online/offline/unknown and ICMP round-trip time, when available."""
    executable = shutil.which("ping")
    if not executable:
        return "unknown", None
    args = [executable, "-n", "1", "-w", "1500", address] if platform.system() == "Windows" else [executable, "-c", "1", address]
    try:
        result = subprocess.run(args, capture_output=True, text=True, errors="replace", timeout=4, env={**os.environ, "LC_ALL": "C"})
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


def record(path, device_id, status, latency):
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with database(path) as db:
        old = db.execute("SELECT status FROM devices WHERE id=?", (device_id,)).fetchone()
        if old is None:
            return
        db.execute("UPDATE devices SET status=?,latency=?,checked_at=? WHERE id=?", (status, latency, now, device_id))
        if old["status"] != status:
            db.execute("INSERT INTO events(device_id,status,at) VALUES(?,?,?)", (device_id, status, now))
            db.execute("DELETE FROM events WHERE id NOT IN (SELECT id FROM events ORDER BY id DESC LIMIT 5000)")


def create_app(db_path=None, probe=ping, auto_monitor=True):
    path = Path(db_path or os.environ.get("OPENIT_DB", "data/monitor.sqlite3"))

    async def scan(app):
        async with app.state.scan_lock:
            with database(path) as db:
                rows = list(db.execute("SELECT id,address FROM devices"))
            semaphore = asyncio.Semaphore(8)

            async def check(row):
                async with semaphore:
                    status, latency = await asyncio.to_thread(probe, row["address"])
                    record(path, row["id"], status, latency)

            await asyncio.gather(*(check(row) for row in rows))

    async def monitor(app):
        while True:
            await scan(app)
            await asyncio.sleep(INTERVAL)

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

    app = FastAPI(title="OpenIT Monitor", version="0.1.0", lifespan=lifespan)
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
            if db.execute("SELECT count(*) FROM devices").fetchone()[0] >= 100:
                raise HTTPException(409, "v0.1 supports up to 100 devices")
            try:
                cursor = db.execute("INSERT INTO devices(name,address,category) VALUES(?,?,?)", (device.name, device.address, device.category))
            except sqlite3.IntegrityError:
                raise HTTPException(409, "Address already monitored")
            return {"id": cursor.lastrowid}

    @app.delete("/api/devices/{device_id}")
    def remove(device_id: int):
        with database(path) as db:
            if not db.execute("DELETE FROM devices WHERE id=?", (device_id,)).rowcount:
                raise HTTPException(404, "Device not found")
        return {"removed": True}

    @app.get("/api/events")
    def events():
        with database(path) as db:
            return [dict(row) for row in db.execute("SELECT e.at,e.status,d.name,d.address FROM events e JOIN devices d ON d.id=e.device_id ORDER BY e.id DESC LIMIT 100")]

    @app.post("/api/scan")
    async def scan_now():
        if app.state.scan_lock.locked():
            raise HTTPException(409, "A check is already running")
        await scan(app)
        return {"completed": True}

    return app


app = create_app()
