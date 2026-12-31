"""Unit tests: domain rules, state machine, patterns. (FR-3, FR-6)"""
import unittest
from datetime import datetime, timedelta

from campusflow.domain import (
    Booking, BookingStatus, InvalidTransitionError, TimeSlot,
    ValidationError,
)
from campusflow.patterns import (
    AppConfig, AuditLog, CapacityFitStrategy, DomainEvent, EventBus,
    FeatureMatchStrategy, FirstComeFirstServedPolicy, RecommendationRequest,
    ResourceFactory, RolePriorityPolicy, UserFactory,
)

DAY = datetime(2027, 1, 11)  # a Monday, safely in the future


def slot(hour, hours=1):
    start = DAY.replace(hour=hour)
    return TimeSlot(start, start + timedelta(hours=hours))


class TimeSlotTests(unittest.TestCase):
    def test_overlapping_slots(self):
        self.assertTrue(slot(10, 2).overlaps(slot(11, 2)))

    def test_adjacent_slots_do_not_overlap(self):
        # Half-open intervals: 10-11 and 11-12 can coexist.
        self.assertFalse(slot(10).overlaps(slot(11)))
        self.assertFalse(slot(11).overlaps(slot(10)))

    def test_contained_slot_overlaps(self):
        self.assertTrue(slot(9, 4).overlaps(slot(10)))

    def test_invalid_slot_rejected(self):
        with self.assertRaises(ValidationError):
            TimeSlot(DAY, DAY)

    def test_duration_and_contains(self):
        s = slot(10, 2)
        self.assertEqual(s.duration, timedelta(hours=2))
        self.assertTrue(s.contains(DAY.replace(hour=11)))
        self.assertFalse(s.contains(DAY.replace(hour=12)))


class BookingStateMachineTests(unittest.TestCase):
    def make_booking(self):
        return Booking(id="b1", user_id="u1", resource_id="r1", slot=slot(10))

    def test_happy_path_life_cycle(self):
        booking = self.make_booking()
        booking.transition_to(BookingStatus.CONFIRMED)
        booking.transition_to(BookingStatus.CHECKED_IN)
        booking.transition_to(BookingStatus.COMPLETED)
        self.assertEqual(booking.status, BookingStatus.COMPLETED)
        self.assertTrue(booking.state.is_terminal())
        self.assertEqual(len(booking.history), 3)

    def test_waitlist_path(self):
        booking = self.make_booking()
        booking.transition_to(BookingStatus.WAITLISTED)
        booking.transition_to(BookingStatus.CONFIRMED)
        self.assertEqual(booking.status, BookingStatus.CONFIRMED)

    def test_illegal_transition_rejected(self):
        booking = self.make_booking()
        with self.assertRaises(InvalidTransitionError):
            booking.transition_to(BookingStatus.COMPLETED)
        booking.transition_to(BookingStatus.CANCELLED)
        with self.assertRaises(InvalidTransitionError):
            booking.transition_to(BookingStatus.CONFIRMED)

    def test_blocking_states(self):
        booking = self.make_booking()
        booking.transition_to(BookingStatus.WAITLISTED)
        self.assertFalse(booking.blocks(slot(10)))  # wait list does not block
        booking.transition_to(BookingStatus.CONFIRMED)
        self.assertTrue(booking.blocks(slot(10)))
        self.assertFalse(booking.blocks(slot(12)))


class UserAndResourcePolymorphismTests(unittest.TestCase):
    def test_role_limits_differ_polymorphically(self):
        student = UserFactory.create("student", "S", "s@x.example")
        staff = UserFactory.create("staff", "P", "p@x.example")
        admin = UserFactory.create("admin", "A", "a@x.example")
        self.assertLess(student.max_active_bookings(),
                        staff.max_active_bookings())
        self.assertLess(staff.max_active_bookings(),
                        admin.max_active_bookings())
        self.assertTrue(admin.can_manage_resources())
        self.assertFalse(student.can_manage_resources())
        self.assertGreater(staff.priority(), student.priority())

    def test_factory_rejects_unknown_role_and_bad_email(self):
        with self.assertRaises(ValidationError):
            UserFactory.create("superuser", "X", "x@x.example")
        with self.assertRaises(ValidationError):
            UserFactory.create("student", "X", "not-an-email")

    def test_resource_types_and_capacity(self):
        room = ResourceFactory.create("study_room", "A1", "Library", 4,
                                      quiet=True)
        self.assertIn("quiet", room.describe())
        self.assertTrue(room.fits(4))
        self.assertFalse(room.fits(5))
        with self.assertRaises(ValidationError):
            room.fits(0)
        with self.assertRaises(ValidationError):
            ResourceFactory.create("spaceship", "X", "Y", 1)


class PatternTests(unittest.TestCase):
    def test_singleton_config(self):
        AppConfig.reset_for_tests()
        first, second = AppConfig(), AppConfig()
        self.assertIs(first, second)
        AppConfig.reset_for_tests()

    def test_event_bus_observer_isolation(self):
        bus = EventBus()
        audit = AuditLog()

        class Exploding:
            def on_event(self, event):
                raise RuntimeError("boom")

        bus.subscribe_all(Exploding())
        bus.subscribe_all(audit)
        bus.publish(DomainEvent("booking.confirmed", {}))
        self.assertEqual(audit.names(), ["booking.confirmed"])
        self.assertEqual(len(bus.errors), 1)  # failure recorded, not raised

    def test_priority_policies(self):
        student = UserFactory.create("student", "S", "s@x.example")
        staff = UserFactory.create("staff", "P", "p@x.example")
        early = Booking(id="b1", user_id=student.id, resource_id="r",
                        slot=slot(10), created_seq=1)
        late = Booking(id="b2", user_id=staff.id, resource_id="r",
                       slot=slot(10), created_seq=2)
        fifo = FirstComeFirstServedPolicy()
        self.assertGreater(fifo.score(student, early), fifo.score(staff, late))
        role = RolePriorityPolicy()
        self.assertGreater(role.score(staff, late), role.score(student, early))

    def test_recommendation_strategies(self):
        small = ResourceFactory.create("study_room", "Small", "Lib", 4,
                                       features=["whiteboard"], quiet=True)
        big = ResourceFactory.create("study_room", "Big", "Lib", 12,
                                     features=["projector"])
        request = RecommendationRequest(
            people=3, desired_features=frozenset({"whiteboard"}),
            prefer_quiet=True)
        fit = CapacityFitStrategy()
        self.assertGreater(fit.score(small, request), fit.score(big, request))
        features = FeatureMatchStrategy()
        self.assertGreater(features.score(small, request),
                           features.score(big, request))
        too_small = RecommendationRequest(people=20)
        self.assertEqual(fit.score(big, too_small), float("-inf"))


if __name__ == "__main__":
    unittest.main()
