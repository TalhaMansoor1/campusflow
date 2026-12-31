"""Integration tests: REST API over real HTTP (interface testing).

A ThreadingHTTPServer is started on an ephemeral port and exercised
with urllib, exactly as an external client would. (FR-11, NFR-3)
"""
import json
import threading
import unittest
import urllib.error
import urllib.request
from datetime import datetime, timedelta

from campusflow.api import make_server
from campusflow.app import build_app, seed_demo


class ApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = build_app()
        cls.people = seed_demo(cls.app)
        cls.server = make_server(cls.app, "127.0.0.1", 0)  # ephemeral port
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever,
                                      daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def call(self, method, path, payload=None):
        url = f"http://127.0.0.1:{self.port}{path}"
        data = json.dumps(payload).encode() if payload is not None else None
        request = urllib.request.Request(
            url, data=data, method=method,
            headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(request, timeout=5) as response:
                return response.status, response.read().decode()
        except urllib.error.HTTPError as exc:
            return exc.code, exc.read().decode()

    def test_health_and_web_ui(self):
        status, body = self.call("GET", "/api/health")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["status"], "ok")
        status, body = self.call("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn("CampusFlow", body)

    def test_list_resources(self):
        status, body = self.call("GET", "/api/resources")
        self.assertEqual(status, 200)
        self.assertEqual(len(json.loads(body)), 6)

    def test_booking_flow_over_http(self):
        student = self.people["student"]
        room = self.people["resources"][1]
        start = (datetime.now() + timedelta(days=2)).replace(
            hour=10, minute=0, second=0, microsecond=0)
        end = start + timedelta(hours=2)
        status, body = self.call("POST", "/api/bookings", {
            "user_id": student.id, "resource_id": room.id,
            "start": start.isoformat(), "end": end.isoformat(),
            "people": 5, "purpose": "API test"})
        self.assertEqual(status, 201)
        booking = json.loads(body)
        self.assertEqual(booking["status"], "confirmed")

        status, body = self.call(
            "GET", f"/api/bookings?user_id={student.id}")
        self.assertEqual(status, 200)
        self.assertTrue(any(b["id"] == booking["id"]
                            for b in json.loads(body)))

        status, body = self.call(
            "GET", f"/api/bookings/{booking['id']}/calendar.ics")
        self.assertEqual(status, 200)
        self.assertIn("BEGIN:VEVENT", body)
        self.assertIn(room.name, body)

        status, body = self.call(
            "POST", f"/api/bookings/{booking['id']}/cancel",
            {"actor_id": student.id})
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["status"], "cancelled")

    def test_error_mapping(self):
        status, _ = self.call("GET", "/api/nope")
        self.assertEqual(status, 404)
        student = self.people["student"]
        status, body = self.call("POST", "/api/resources", {
            "actor_id": student.id, "type": "study_room", "name": "X",
            "building": "Y", "capacity": 4})
        self.assertEqual(status, 403)  # students cannot manage resources
        status, body = self.call("POST", "/api/bookings", {
            "user_id": "usr-missing", "resource_id": "res-missing",
            "start": "2027-01-11T10:00:00", "end": "2027-01-11T12:00:00"})
        self.assertEqual(status, 404)

    def test_analytics_and_recommendations_endpoints(self):
        status, body = self.call("GET", "/api/analytics")
        self.assertEqual(status, 200)
        self.assertIn("total_bookings", json.loads(body))
        start = (datetime.now() + timedelta(days=3)).replace(
            hour=14, minute=0, second=0, microsecond=0)
        end = start + timedelta(hours=2)
        status, body = self.call(
            "GET", f"/api/recommendations?start={start.isoformat()}"
                   f"&end={end.isoformat()}&people=3&features=whiteboard&quiet=1")
        self.assertEqual(status, 200)
        ranked = json.loads(body)
        self.assertTrue(ranked)
        self.assertIn("score", ranked[0])


if __name__ == "__main__":
    unittest.main()
