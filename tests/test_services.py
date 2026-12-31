"""Integration tests: services + repositories + events.

The same booking scenario runs against all three repository
implementations (in-memory, JSON, SQLite), proving persistence is a
replaceable component. (FR-1..FR-10, NFR-4)
"""
import tempfile
import threading
import unittest
from datetime import datetime, timedelta
from pathlib import Path

from campusflow.app import build_app, seed_demo
from campusflow.domain import (
    BookingStatus, ConflictError, PermissionDeniedError, TimeSlot,
    ValidationError,
)
from campusflow.patterns import FirstComeFirstServedPolicy, RecommendationRequest
from campusflow.repositories import RepositorySet

NOW = datetime(2027, 1, 11, 8, 0)  # Monday 08:00


def slot(hour, hours=2, day_offset=0):
    start = (NOW + timedelta(days=day_offset)).replace(hour=hour, minute=0)
    return TimeSlot(start, start + timedelta(hours=hours))


class BookingServiceTests(unittest.TestCase):
    def setUp(self):
        self.app = build_app()
        self.people = seed_demo(self.app)
        self.student = self.people["student"]
        self.student2 = self.people["student2"]
        self.staff = self.people["staff"]
        self.admin = self.people["admin"]
        self.room = self.people["resources"][1]  # Project Room, cap 8

    def book(self, user=None, when=None, **kw):
        return self.app.bookings.book(
            user or self.student, self.room.id, when or slot(10),
            people=kw.pop("people", 4), now=NOW, **kw)

    def test_booking_confirmed_and_event_published(self):
        booking = self.book()
        self.assertEqual(booking.status, BookingStatus.CONFIRMED)
        self.assertIn("booking.confirmed", self.app.audit.names())
        # Notification observer reacted through the adapter.
        outbox = self.app.notification_adapter.outbox
        self.assertEqual(len(outbox), 1)
        self.assertIn("confirmed", outbox[0]["subject"].lower())

    def test_conflict_waitlists_by_default(self):
        self.book()
        waiting = self.book(user=self.student2)
        self.assertEqual(waiting.status, BookingStatus.WAITLISTED)

    def test_conflict_without_waitlist_raises(self):
        self.book()
        with self.assertRaises(ConflictError):
            self.book(user=self.student2, join_waitlist=False)

    def test_adjacent_booking_is_allowed(self):
        self.book(when=slot(10, 2))          # 10:00-12:00
        other = self.book(user=self.student2, when=slot(12, 2))
        self.assertEqual(other.status, BookingStatus.CONFIRMED)

    def test_cancellation_promotes_waitlist(self):
        first = self.book()
        waiting = self.book(user=self.student2)
        self.app.bookings.cancel(self.student, first.id, now=NOW)
        self.assertEqual(self.app.bookings.get(waiting.id).status,
                         BookingStatus.CONFIRMED)
        self.assertIn("booking.promoted", self.app.audit.names())

    def test_staff_priority_beats_earlier_student_on_waitlist(self):
        first = self.book()
        student_waiting = self.book(user=self.student2)
        staff_waiting = self.app.bookings.book(
            self.staff, self.room.id, slot(10), people=4, now=NOW)
        self.app.bookings.cancel(self.student, first.id, now=NOW)
        self.assertEqual(self.app.bookings.get(staff_waiting.id).status,
                         BookingStatus.CONFIRMED)
        self.assertEqual(self.app.bookings.get(student_waiting.id).status,
                         BookingStatus.WAITLISTED)

    def test_fifo_policy_is_interchangeable(self):
        app = build_app()
        app.bookings._policy = FirstComeFirstServedPolicy()
        people = seed_demo(app)
        room = people["resources"][1]
        first = app.bookings.book(people["student"], room.id, slot(10),
                                  people=4, now=NOW)
        student_waiting = app.bookings.book(
            people["student2"], room.id, slot(10), people=4, now=NOW)
        staff_waiting = app.bookings.book(
            people["staff"], room.id, slot(10), people=4, now=NOW)
        app.bookings.cancel(people["student"], first.id, now=NOW)
        self.assertEqual(app.bookings.get(student_waiting.id).status,
                         BookingStatus.CONFIRMED)
        self.assertEqual(app.bookings.get(staff_waiting.id).status,
                         BookingStatus.WAITLISTED)

    def test_validation_rules(self):
        with self.assertRaises(ValidationError):  # in the past
            self.app.bookings.book(self.student, self.room.id,
                                   slot(10, day_offset=-1), now=NOW)
        with self.assertRaises(ValidationError):  # too many people
            self.book(people=99)
        with self.assertRaises(ValidationError):  # student: max 4 hours
            self.book(when=slot(9, 6))
        with self.assertRaises(ValidationError):  # outside opening hours
            self.app.bookings.book(self.staff, self.room.id, slot(19, 2),
                                   people=2, now=NOW)

    def test_active_booking_limit_per_role(self):
        for day in range(3):
            self.book(when=slot(10, day_offset=day))
        with self.assertRaises(ValidationError):
            self.book(when=slot(10, day_offset=3))

    def test_only_owner_or_admin_can_cancel(self):
        booking = self.book()
        with self.assertRaises(PermissionDeniedError):
            self.app.bookings.cancel(self.student2, booking.id, now=NOW)
        cancelled = self.app.bookings.cancel(self.admin, booking.id, now=NOW)
        self.assertEqual(cancelled.status, BookingStatus.CANCELLED)

    def test_maintenance_window_blocks_booking(self):
        self.app.resources.add_maintenance(
            self.admin, self.room.id, slot(10), reason="Projector repair")
        with self.assertRaises(ConflictError):
            self.book()

    def test_student_cannot_manage_resources(self):
        with self.assertRaises(PermissionDeniedError):
            self.app.resources.create_resource(
                self.student, "study_room", "X", "Y", 4)

    def test_check_in_window_and_completion(self):
        booking = self.book()
        with self.assertRaises(ValidationError):  # too early (08:00)
            self.app.bookings.check_in(self.student, booking.id, now=NOW)
        at_start = NOW.replace(hour=10)
        self.app.bookings.check_in(self.student, booking.id, now=at_start)
        done = self.app.bookings.complete(self.student, booking.id, now=at_start)
        self.assertEqual(done.status, BookingStatus.COMPLETED)

    def test_no_show_sweep_frees_slot_and_promotes(self):
        first = self.book()
        waiting = self.book(user=self.student2)
        later = NOW.replace(hour=10, minute=20)  # past 15-min grace
        swept = self.app.bookings.sweep_no_shows(now=later)
        self.assertEqual([b.id for b in swept], [first.id])
        self.assertEqual(self.app.bookings.get(waiting.id).status,
                         BookingStatus.CONFIRMED)

    def test_search_and_recommendations(self):
        self.book()  # Project Room busy 10:00-12:00
        free = self.app.search_available(slot(10), min_capacity=4)
        self.assertNotIn(self.room.id, [r.id for r in free])
        ranked = self.app.recommendations.recommend(
            slot(14), RecommendationRequest(
                people=3, desired_features=frozenset({"whiteboard"}),
                prefer_quiet=True))
        self.assertTrue(ranked)
        self.assertEqual(ranked[0][0].name, "Room A1 - Quiet Study")

    def test_analytics_summary(self):
        booking = self.book()
        self.book(user=self.student2)  # waitlisted
        self.app.bookings.cancel(self.student, booking.id, now=NOW)
        summary = self.app.analytics.summary()
        self.assertEqual(summary["total_bookings"], 2)
        self.assertEqual(summary["by_status"]["cancelled"], 1)
        self.assertGreater(summary["booked_hours"], 0)

    def test_concurrent_requests_only_one_wins(self):
        """Threading: 10 simultaneous requests, exactly 1 confirmed."""
        users = [self.app.users.register("student", f"S{i}", f"s{i}@x.example")
                 for i in range(10)]
        results, errors = [], []

        def attempt(user):
            try:
                results.append(self.app.bookings.book(
                    user, self.room.id, slot(10), people=2, now=NOW))
            except Exception as exc:  # pragma: no cover - failure path
                errors.append(exc)

        threads = [threading.Thread(target=attempt, args=(u,)) for u in users]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(errors, [])
        confirmed = [b for b in results
                     if b.status is BookingStatus.CONFIRMED]
        waitlisted = [b for b in results
                      if b.status is BookingStatus.WAITLISTED]
        self.assertEqual(len(confirmed), 1)
        self.assertEqual(len(waitlisted), 9)


class RepositorySwapTests(unittest.TestCase):
    """Same scenario, three persistence components (CBSE/reuse proof)."""

    def run_scenario(self, repos):
        app = build_app(repos)
        people = seed_demo(app)
        room = people["resources"][0]
        booking = app.bookings.book(people["student"], room.id, slot(10),
                                    people=2, now=NOW)
        self.assertEqual(booking.status, BookingStatus.CONFIRMED)
        reloaded = app.bookings.get(booking.id)
        self.assertEqual(reloaded.status, BookingStatus.CONFIRMED)
        self.assertEqual(reloaded.slot.start.hour, 10)
        app.bookings.cancel(people["student"], booking.id, now=NOW)
        self.assertEqual(app.bookings.get(booking.id).status,
                         BookingStatus.CANCELLED)

    def test_in_memory_repository(self):
        self.run_scenario(RepositorySet.in_memory())

    def test_json_repository(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.run_scenario(RepositorySet.json_file(Path(tmp) / "data.json"))

    def test_sqlite_repository(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.run_scenario(RepositorySet.sqlite(Path(tmp) / "data.db"))


if __name__ == "__main__":
    unittest.main()
