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
