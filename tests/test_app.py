import tempfile
import unittest
from pathlib import Path
from fastapi.testclient import TestClient
from openit_monitor.app import create_app, Device
from pydantic import ValidationError

HEADERS={"X-OpenIT-Local":"1"}

class MonitorTest(unittest.TestCase):
    def setUp(self):
        self.directory=tempfile.TemporaryDirectory()
        self.path=Path(self.directory.name)/"test.sqlite3"
        self.app=create_app(self.path, probe=lambda address: ("online", 1.25), auto_monitor=False)
        self.client=TestClient(self.app)
        self.client.__enter__()
        self.addCleanup(self.directory.cleanup)
        self.addCleanup(self.client.__exit__, None,None,None)

    def add(self, address="127.0.0.1"):
        return self.client.post("/api/devices",json={"name":"Test","address":address,"category":"Server"},headers=HEADERS)

    def test_home(self):
        self.assertEqual(self.client.get("/").status_code,200)
        self.assertEqual(self.client.get("/static/app.js").status_code,200)

    def test_lifecycle(self):
        result=self.add()
        self.assertEqual(result.status_code,201)
        device_id=result.json()["id"]
        self.assertEqual(self.client.get("/api/devices").json()[0]["status"],"pending")
        self.assertEqual(self.client.post("/api/scan",headers=HEADERS).status_code,200)
        self.assertEqual(self.client.get("/api/devices").json()[0]["latency"],1.25)
        self.assertEqual(len(self.client.get("/api/events").json()),1)
        self.client.post("/api/scan",headers=HEADERS)
        self.assertEqual(len(self.client.get("/api/events").json()),1)
        self.assertEqual(self.client.delete(f"/api/devices/{device_id}",headers=HEADERS).status_code,200)
        self.assertEqual(self.client.get("/api/events").json(),[])

    def test_duplicate_and_validation(self):
        self.assertEqual(self.add().status_code,201)
        self.assertEqual(self.add().status_code,409)
        for address in ("-n","not-an-ip","0.0.0.0","224.1.1.1","::1"):
            self.assertEqual(self.add(address).status_code,422)

    def test_request_guard(self):
        self.assertEqual(self.client.post("/api/scan").status_code,403)
        self.assertEqual(self.client.get("/",headers={"Host":"evil.example"}).status_code,400)

    def test_persistence(self):
        self.add()
        with TestClient(create_app(self.path,auto_monitor=False)) as client:
            self.assertEqual(len(client.get("/api/devices").json()),1)

    def test_edit_preserves_identity_and_old_event_address(self):
        id=self.add().json()["id"]
        self.client.post("/api/scan",headers=HEADERS)
        res=self.client.put(f"/api/devices/{id}",json={"name":"New PC","address":"127.0.0.2","category":"PC / Workstation"},headers=HEADERS)
        self.assertEqual(res.status_code,200)
        d=self.client.get("/api/devices").json()[0]
        self.assertEqual((d["id"],d["name"],d["status"]),(id,"New PC","pending"))
        self.assertEqual(self.client.get(f"/api/devices/{id}/history").json(),[])
        self.assertEqual(self.client.get("/api/events").json()[0]["address"],"127.0.0.1")

    def test_maintenance_skips_checks_and_resumes(self):
        id=self.add().json()["id"]
        self.client.put(f"/api/devices/{id}/maintenance",json={"paused":True},headers=HEADERS)
        self.client.post("/api/scan",headers=HEADERS)
        self.assertEqual(self.client.get("/api/devices").json()[0]["status"],"maintenance")
        self.assertEqual(self.client.get(f"/api/devices/{id}/history").json(),[])
        self.client.put(f"/api/devices/{id}/maintenance",json={"paused":False},headers=HEADERS)
        self.client.post("/api/scan",headers=HEADERS)
        self.assertEqual(self.client.get("/api/devices").json()[0]["status"],"online")
        self.assertEqual(len(self.client.get(f"/api/devices/{id}/history").json()),1)

    def test_csv_atomic_import(self):
        imp=lambda data:self.client.post("/api/devices/import",json={"csv_text":data},headers=HEADERS)
        self.assertEqual(imp("name,address,category\nPC 1,127.0.0.1,PC / Workstation\nPC 2,127.0.0.2,Printer").json(),{"imported":2})
        self.assertEqual(imp("name,address,category\nPC 3,127.0.0.3,Other\nDuplicate,127.0.0.1,Other").status_code,409)
        self.assertEqual(len(self.client.get("/api/devices").json()),2)
        self.assertEqual(imp("name,address,category\nBad,-n,Other").status_code,422)
        self.assertEqual(imp("name,address\nBad,127.0.0.3").status_code,422)

    def test_interval_saved(self):
        self.assertEqual(self.client.get("/api/settings").json()["interval"],30)
        self.assertEqual(self.client.put("/api/settings",json={"interval":10},headers=HEADERS).status_code,200)
        self.assertEqual(self.client.put("/api/settings",json={"interval":1},headers=HEADERS).status_code,422)
        with TestClient(create_app(self.path,auto_monitor=False)) as c:
            self.assertEqual(c.get("/api/settings").json()["interval"],10)

    def test_history_samples(self):
        id=self.add().json()["id"]
        for _ in range(3):
            self.client.post("/api/scan",headers=HEADERS)
        self.assertEqual(len(self.client.get(f"/api/devices/{id}/history").json()),3)
        self.assertEqual(len(self.client.get("/api/events").json()),1)

    def test_stale_probe_ignored(self):
        from openit_monitor.app import record
        id=self.add().json()["id"]
        self.client.put(f"/api/devices/{id}/maintenance",json={"paused":True},headers=HEADERS)
        self.client.put(f"/api/devices/{id}/maintenance",json={"paused":False},headers=HEADERS)
        record(self.path,id,"offline",None,revision=0)
        self.assertEqual(self.client.get("/api/devices").json()[0]["status"],"pending")

    def test_old_schema_migration(self):
        import sqlite3
        path=Path(self.directory.name)/"legacy.sqlite3"
        with sqlite3.connect(path) as db:
            db.executescript("""
            CREATE TABLE devices (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL,address TEXT UNIQUE NOT NULL,category TEXT NOT NULL,status TEXT NOT NULL DEFAULT 'pending',latency REAL,checked_at TEXT);
            CREATE TABLE events (id INTEGER PRIMARY KEY,device_id INTEGER NOT NULL REFERENCES devices(id) ON DELETE CASCADE,status TEXT NOT NULL,at TEXT NOT NULL);
            INSERT INTO devices(name,address,category,status,latency,checked_at) VALUES('Legacy','127.0.0.1','Router','online',5,'2026-12-31T00:00:00+00:00');
            INSERT INTO events(device_id,status,at) VALUES(1,'online','2026-12-31T00:00:00+00:00');
            """)
        for _ in range(2):
            with TestClient(create_app(path,auto_monitor=False)) as c:
                d=c.get("/api/devices").json()[0]
                self.assertEqual((d["name"],d["status"],d["paused"]),("Legacy","online",0))
                self.assertEqual(c.get("/api/events").json()[0]["address"],"127.0.0.1")
                self.assertEqual(c.get("/api/settings").json()["interval"],30)
