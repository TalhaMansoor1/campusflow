"""System / acceptance tests mapped to use cases UC-1..UC-8.

Each test is a user-level scenario (validation: "are we building the
right product?"), complementing the unit/integration suites
(verification: "are we building the product right?").
"""
import unittest
from datetime import datetime, timedelta

from campusflow.adapters import IcsCalendarAdapter
from campusflow.app import ReminderWorker, build_app, seed_demo
from campusflow.domain import BookingStatus, TimeSlot
from campusflow.patterns import RecommendationRequest

NOW = datetime(2027, 1, 11, 8, 0)


def slot(hour, hours=2):
    start = NOW.replace(hour=hour, minute=0)
    return TimeSlot(start, start + timedelta(hours=hours))


class AcceptanceScenarios(unittest.TestCase):
    def setUp(self):
        self.app = build_app()
        self.people = seed_demo(self.app)

    def test_uc1_student_books_quiet_room_for_revision(self):
        student = self.people["student"]
        ranked = self.app.recommendations.recommend(
            slot(14), RecommendationRequest(people=2, prefer_quiet=True))
        room, _score = ranked[0]
        booking = self.app.bookings.book(
            student, room.id, slot(14), people=2,
            purpose="Exam revision", now=NOW)
        self.assertEqual(booking.status, BookingStatus.CONFIRMED)
        ics = IcsCalendarAdapter().export_booking(booking, student, room)
        self.assertIn("Exam revision", ics)

    def test_uc2_group_waitlists_and_is_promoted(self):
        room = self.people["resources"][1]
        first = self.app.bookings.book(
            self.people["student"], room.id, slot(10), people=6, now=NOW)
        waiting = self.app.bookings.book(
            self.people["student2"], room.id, slot(10), people=6, now=NOW)
        self.assertEqual(waiting.status, BookingStatus.WAITLISTED)
        self.app.bookings.cancel(self.people["student"], first.id, now=NOW)
        self.assertEqual(self.app.bookings.get(waiting.id).status,
                         BookingStatus.CONFIRMED)
        subjects = [m["subject"]
                    for m in self.app.notification_adapter.outbox]
        self.assertTrue(any("wait list" in s.lower() for s in subjects))
        self.assertTrue(any("freed up" in s.lower() for s in subjects))

    def test_uc3_staff_books_lab_for_teaching(self):
        lab = self.people["resources"][3]
        booking = self.app.bookings.book(
            self.people["staff"], lab.id, slot(9, 3), people=20,
            purpose="SE laboratory session", now=NOW)
        self.assertEqual(booking.status, BookingStatus.CONFIRMED)

    def test_uc4_admin_adds_resource_and_maintenance(self):
        admin = self.people["admin"]
        room = self.app.resources.create_resource(
            admin, "study_room", "Room D4", "Library", 6,
            features=["whiteboard"])
        self.app.resources.add_maintenance(admin, room.id, slot(10),
                                           reason="Cleaning")
        self.assertFalse(self.app.bookings.is_available(room.id, slot(10)))
        self.assertTrue(self.app.bookings.is_available(room.id, slot(14)))

    def test_uc5_no_show_releases_room(self):
        room = self.people["resources"][0]
        booking = self.app.bookings.book(
            self.people["student"], room.id, slot(10), people=2, now=NOW)
        worker = ReminderWorker(self.app)
        result = worker.run_once(now=NOW.replace(hour=10, minute=30))
        self.assertEqual([b.id for b in result["no_shows"]], [booking.id])
        self.assertTrue(self.app.bookings.is_available(room.id, slot(11)))

    def test_uc6_reminder_before_booking(self):
        room = self.people["resources"][0]
        self.app.bookings.book(self.people["student"], room.id, slot(10),
                               people=2, now=NOW)
        worker = ReminderWorker(self.app)
        result = worker.run_once(now=NOW.replace(hour=9, minute=30))
        self.assertEqual(len(result["reminders"]), 1)
        # Second sweep does not remind twice.
        result = worker.run_once(now=NOW.replace(hour=9, minute=45))
        self.assertEqual(result["reminders"], [])

    def test_uc7_admin_reads_analytics(self):
        room = self.people["resources"][1]
        self.app.bookings.book(self.people["student"], room.id, slot(10),
                               people=5, now=NOW)
        summary = self.app.analytics.summary()
        self.assertEqual(summary["bookings_per_resource"][room.id], 1)
        utilisation = self.app.analytics.resource_utilisation(room.id, NOW)
        self.assertGreater(utilisation, 0)
        self.assertLessEqual(utilisation, 1)

    def test_uc8_equipment_booking(self):
        projector = self.people["resources"][4]
        booking = self.app.bookings.book(
            self.people["staff"], projector.id, slot(11, 1), people=1,
            purpose="Lecture", now=NOW)
        self.assertEqual(booking.status, BookingStatus.CONFIRMED)


if __name__ == "__main__":
    unittest.main()
