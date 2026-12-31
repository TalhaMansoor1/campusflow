"""Presentation layer: REST API + minimal web UI (stdlib http.server).

Interface specification (also documented in the report)
-------------------------------------------------------
GET    /                              web UI (HTML)
GET    /api/health                    -> {"status": "ok"}
GET    /api/resources                 -> [resource, ...]
GET    /api/resources?available_from=ISO&available_to=ISO
POST   /api/users                     {role,name,email,...} -> user (201)
POST   /api/resources                 {actor_id,type,name,building,capacity}
POST   /api/bookings                  {user_id,resource_id,start,end,people,
                                       purpose,join_waitlist} -> booking
GET    /api/bookings?user_id=...      -> [booking, ...]
POST   /api/bookings/{id}/cancel      {actor_id}
POST   /api/bookings/{id}/check-in    {actor_id}
GET    /api/bookings/{id}/calendar.ics  iCalendar export
GET    /api/recommendations?start=&end=&people=&features=a,b&quiet=1
GET    /api/analytics                 -> usage summary

Errors are JSON: {"error": "..."} with 400 (validation/conflict),
403 (permission), 404 (not found). No framework is used so the project
runs with a bare ``python3`` -- the routing table below is deliberately
small and explicit.
"""
from __future__ import annotations

import json
import re
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from .adapters import IcsCalendarAdapter
from .domain import (
    CampusFlowError, ConflictError, NotFoundError, PermissionDeniedError,
    ResourceType, TimeSlot, ValidationError,
)
from .patterns import RecommendationRequest
from .services import CampusFlowApp

_WEB_UI = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<title>CampusFlow - Study Space Booking</title>
<style>body{font-family:system-ui,sans-serif;margin:2rem auto;max-width:56rem;
padding:0 1rem}h1{color:#14406b}.card{border:1px solid #ccd;border-radius:.5rem;
padding:1rem;margin:.5rem 0}button{background:#14406b;color:#fff;border:0;
padding:.5rem 1rem;border-radius:.3rem;cursor:pointer}</style></head>
<body><h1>CampusFlow</h1>
<p>University study space &amp; resource booking - Universita degli Studi
di Messina (Software Engineering project).</p>
<button onclick="load()">List resources</button>
<button onclick="analytics()">Usage analytics</button>
<div id="out"></div>
<script>
async function show(url){const r=await fetch(url);const d=await r.json();
document.getElementById('out').innerHTML='<pre>'+JSON.stringify(d,null,2)+'</pre>';}
function load(){show('/api/resources');}
function analytics(){show('/api/analytics');}
</script></body></html>"""


def _slot(start: str, end: str) -> TimeSlot:
    return TimeSlot(datetime.fromisoformat(start), datetime.fromisoformat(end))


class CampusFlowHandler(BaseHTTPRequestHandler):
    """HTTP adapter: translates requests into facade calls."""

    app: CampusFlowApp  # injected by make_server
    server_version = "CampusFlow/1.0"

    # -- helpers ---------------------------------------------------------- #
    def log_message(self, *args):  # keep test/demo output clean
        pass

    def _send(self, status: int, body, content_type="application/json"):
        payload = body if isinstance(body, (bytes, str)) else json.dumps(body)
        if isinstance(payload, str):
            payload = payload.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def _body(self) -> dict:
        length = int(self.headers.get("Content-Length") or 0)
        if not length:
            return {}
        try:
            return json.loads(self.rfile.read(length) or b"{}")
        except json.JSONDecodeError:
            raise ValidationError("Request body is not valid JSON") from None

    def _dispatch(self, method: str) -> None:
        parsed = urlparse(self.path)
        path, query = parsed.path, parse_qs(parsed.query)
        app = self.app
        try:
            if method == "GET" and path == "/":
                return self._send(200, _WEB_UI, "text/html; charset=utf-8")
            if method == "GET" and path == "/api/health":
                return self._send(200, {"status": "ok", "service": "campusflow"})
            if method == "GET" and path == "/api/resources":
                if "available_from" in query and "available_to" in query:
                    slot = _slot(query["available_from"][0],
                                 query["available_to"][0])
                    resources = app.search_available(slot)
                else:
                    resources = app.resources.list_resources()
                return self._send(200, [r.to_dict() for r in resources])
            if method == "POST" and path == "/api/users":
                data = self._body()
                user = app.users.register(
                    data["role"], data["name"], data["email"],
                    matricola=data.get("matricola", ""),
                    department=data.get("department", ""))
                return self._send(201, user.to_dict())
            if method == "POST" and path == "/api/resources":
                data = self._body()
                actor = app.users.get(data["actor_id"])
                resource = app.resources.create_resource(
                    actor, data["type"], data["name"], data["building"],
                    int(data["capacity"]), features=data.get("features", []),
                    quiet=data.get("quiet", False))
                return self._send(201, resource.to_dict())
            if method == "POST" and path == "/api/bookings":
                data = self._body()
                user = app.users.get(data["user_id"])
                booking = app.bookings.book(
                    user, data["resource_id"],
                    _slot(data["start"], data["end"]),
                    people=int(data.get("people", 1)),
                    purpose=data.get("purpose", ""),
                    join_waitlist=bool(data.get("join_waitlist", True)))
                return self._send(201, booking.to_dict())
            if method == "GET" and path == "/api/bookings":
                bookings = app.bookings.list_bookings(
                    user_id=query.get("user_id", [None])[0],
                    resource_id=query.get("resource_id", [None])[0])
                return self._send(200, [b.to_dict() for b in bookings])
            match = re.fullmatch(r"/api/bookings/([^/]+)/(cancel|check-in)", path)
            if method == "POST" and match:
                booking_id, action = match.groups()
                actor = app.users.get(self._body()["actor_id"])
                if action == "cancel":
                    booking = app.bookings.cancel(actor, booking_id)
                else:
                    booking = app.bookings.check_in(actor, booking_id)
                return self._send(200, booking.to_dict())
            match = re.fullmatch(r"/api/bookings/([^/]+)/calendar\.ics", path)
            if method == "GET" and match:
                booking = app.bookings.get(match.group(1))
                ics = IcsCalendarAdapter().export_booking(
                    booking, app.users.get(booking.user_id),
                    app.resources.get(booking.resource_id))
                return self._send(200, ics, "text/calendar; charset=utf-8")
            if method == "GET" and path == "/api/recommendations":
                slot = _slot(query["start"][0], query["end"][0])
                request = RecommendationRequest(
                    people=int(query.get("people", ["1"])[0]),
                    desired_features=frozenset(
                        query.get("features", [""])[0].split(","))
                    - {""},
                    prefer_quiet=query.get("quiet", ["0"])[0] == "1",
                    resource_type=(ResourceType(query["type"][0])
                                   if "type" in query else None))
                ranked = app.recommendations.recommend(slot, request)
                return self._send(200, [
                    {**resource.to_dict(), "score": score}
                    for resource, score in ranked])
            if method == "GET" and path == "/api/analytics":
                return self._send(200, app.analytics.summary())
            return self._send(404, {"error": f"No route for {method} {path}"})
        except NotFoundError as exc:
            return self._send(404, {"error": str(exc)})
        except PermissionDeniedError as exc:
            return self._send(403, {"error": str(exc)})
        except (ValidationError, ConflictError, KeyError, ValueError) as exc:
            return self._send(400, {"error": str(exc)})
        except CampusFlowError as exc:
            return self._send(400, {"error": str(exc)})

    def do_GET(self):
        self._dispatch("GET")

    def do_POST(self):
        self._dispatch("POST")


def make_server(app: CampusFlowApp, host: str = "127.0.0.1",
                port: int = 8000) -> ThreadingHTTPServer:
    """Threading server: concurrent requests, lock-guarded engine."""
    handler = type("BoundHandler", (CampusFlowHandler,), {"app": app})
    return ThreadingHTTPServer((host, port), handler)
