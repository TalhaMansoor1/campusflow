"""Composition root: wires components together, seeds demo data.

Keeping construction in one place (dependency injection by hand) means
every component receives its collaborators through its constructor and
can be unit-tested with fakes/in-memory repositories.
"""
from __future__ import annotations

import threading
from datetime import datetime, timedelta

from .adapters import EmailLogNotificationAdapter, NotificationService
from .domain import TimeSlot
from .repositories import RepositorySet
from .services import CampusFlowApp


def build_app(repos: RepositorySet | None = None) -> CampusFlowApp:
    """Assemble the application with the chosen persistence component."""
    app = CampusFlowApp(repos or RepositorySet.in_memory())
    notifications = NotificationService(
        EmailLogNotificationAdapter(), user_lookup=app.users.get)
    app.bus.subscribe_all(notifications)
    app.notification_adapter = notifications._adapter  # exposed for demo/tests
    return app


def seed_demo(app: CampusFlowApp) -> dict:
    """Create a small, realistic university catalogue + demo users."""
    admin = app.users.register(
        "admin", "Ada Admin", "admin@unime.example", department="ICT Services")
    staff = app.users.register(
        "staff", "Prof. Example", "prof.example@unime.example",
        department="MIFT")
    student = app.users.register(
        "student", "Talha Mansoor Qureshi", "talha@studenti.unime.example",
        matricola="536138")
    student2 = app.users.register(
        "student", "Giulia Example", "giulia@studenti.unime.example",
        matricola="000001")

    resources = [
        app.resources.create_resource(
            admin, "study_room", "Room A1 - Quiet Study", "Library", 4,
            features=["whiteboard", "power"], quiet=True),
        app.resources.create_resource(
            admin, "study_room", "Room B2 - Project Room", "MIFT Building", 8,
            features=["projector", "whiteboard", "power"]),
        app.resources.create_resource(
            admin, "study_room", "Room C3 - Seminar Room", "MIFT Building", 12,
            features=["projector", "video-conference", "power"]),
        app.resources.create_resource(
            admin, "lab_seat", "CS Lab Seat Row 1", "MIFT Building", 20,
            features=["workstation", "power"], lab_name="Computer Science Lab"),
        app.resources.create_resource(
            admin, "equipment", "Portable Projector P-01", "Library", 1,
            features=["hdmi"], asset_tag="P-01"),
        app.resources.create_resource(
            admin, "equipment", "VR Headset V-02", "MIFT Building", 1,
            features=["vr"], asset_tag="V-02"),
    ]
    return {"admin": admin, "staff": staff, "student": student,
            "student2": student2, "resources": resources}


class ReminderWorker(threading.Thread):
    """Background thread: no-show sweep + booking reminders.

    Demonstrates multithreading with a clean shutdown protocol
    (``threading.Event`` + join) instead of a daemon that dies silently.
    """

    def __init__(self, app: CampusFlowApp, interval_seconds: float = 60.0):
        super().__init__(name="campusflow-reminders", daemon=True)
        self._app = app
        self._interval = interval_seconds
        self._stop_event = threading.Event()
        self._reminded: set[str] = set()

    def stop(self) -> None:
        self._stop_event.set()

    def run_once(self, now: datetime | None = None) -> dict:
        now = now or datetime.now()
        swept = self._app.bookings.sweep_no_shows(now)
        reminded = []
        for booking in self._app.bookings.upcoming_reminders(now):
            if booking.id not in self._reminded:
                self._reminded.add(booking.id)
                from .services import _event
                self._app.bus.publish(_event("booking.reminder", booking))
                reminded.append(booking)
        return {"no_shows": swept, "reminders": reminded}

    def run(self) -> None:  # pragma: no cover - timing loop
        while not self._stop_event.wait(self._interval):
            self.run_once()


def demo_scenario(app: CampusFlowApp) -> list[str]:
    """Scripted end-to-end scenario used by the CLI ``demo`` command."""
    people = seed_demo(app)
    student, student2 = people["student"], people["student2"]
    room = people["resources"][1]  # Project Room
    tomorrow = (datetime.now() + timedelta(days=1)).replace(
        hour=10, minute=0, second=0, microsecond=0)
    slot = TimeSlot(tomorrow, tomorrow + timedelta(hours=2))
    log = [f"Seeded {len(people['resources'])} resources and 4 users."]

    booking = app.bookings.book(student, room.id, slot, people=5,
                                purpose="Software Engineering group work")
    log.append(f"{student.name} booked {room.name}: {booking.status.value}")

    waiting = app.bookings.book(student2, room.id, slot, people=4,
                                purpose="Exam revision")
    log.append(f"{student2.name} requested the same slot: "
               f"{waiting.status.value} (wait list)")

    app.bookings.cancel(student, booking.id)
    promoted = app.bookings.get(waiting.id)
    log.append(f"After cancellation, wait-listed booking is now: "
               f"{promoted.status.value}")

    summary = app.analytics.summary()
    log.append(f"Analytics: {summary['total_bookings']} bookings, "
               f"{summary['booked_hours']} booked hours, "
               f"statuses={summary['by_status']}")
    return log
