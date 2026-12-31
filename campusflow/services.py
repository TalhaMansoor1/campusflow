"""Application layer: use-case services with SOA-style boundaries.

Each service exposes a small, explicit interface (its public methods)
and owns one capability, mirroring a service-oriented decomposition:

* :class:`UserService`          -- registration and lookup of users
* :class:`ResourceService`      -- catalogue, search, maintenance windows
* :class:`BookingService`       -- the booking engine: conflict detection,
  wait lists, life-cycle transitions, no-show handling
* :class:`AnalyticsService`     -- usage statistics for administrators
* :class:`RecommendationService`-- ranked resource suggestions (Strategy)

:class:`CampusFlowApp` is a Facade: presentation code (REST API, CLI,
web UI) talks to one object instead of wiring services together itself.

Concurrency: ``BookingService`` serialises mutations with a lock, so two
simultaneous requests for the same slot cannot both succeed -- the
classic check-then-act race is closed by holding the lock across the
conflict check and the insert.
"""
from __future__ import annotations

import threading
from collections import Counter
from datetime import datetime, timedelta

from .domain import (
    BLOCKING_STATUSES, Booking, BookingStatus, ConflictError,
    MaintenanceWindow, NotFoundError, PermissionDeniedError, Resource,
    TimeSlot, User, ValidationError, new_id,
)
from .patterns import (
    AppConfig, AuditLog, BalancedRecommendationStrategy, DomainEvent,
    EventBus, PriorityPolicy, RecommendationRequest,
    RecommendationStrategy, ResourceFactory, RolePriorityPolicy,
    UserFactory,
)
from .repositories import RepositorySet


def _event(name: str, booking: Booking) -> DomainEvent:
    return DomainEvent(name, {
        "booking_id": booking.id,
        "user_id": booking.user_id,
        "resource_id": booking.resource_id,
        "slot": f"{booking.slot.start.isoformat()}..{booking.slot.end.isoformat()}",
        "status": booking.status.value,
    })


# --------------------------------------------------------------------------- #
# User service
# --------------------------------------------------------------------------- #
class UserService:
    def __init__(self, repos: RepositorySet) -> None:
        self._repos = repos

    def register(self, role: str, name: str, email: str, **extra) -> User:
        if any(u.email == email for u in self._repos.users.list_all()):
            raise ValidationError(f"E-mail already registered: {email}")
        user = UserFactory.create(role, name, email, **extra)
        self._repos.users.add(user)
        return user

    def get(self, user_id: str) -> User:
        return self._repos.users.get(user_id)

    def list_users(self) -> list[User]:
        return self._repos.users.list_all()


# --------------------------------------------------------------------------- #
# Resource service
# --------------------------------------------------------------------------- #
class ResourceService:
    def __init__(self, repos: RepositorySet, bus: EventBus) -> None:
        self._repos = repos
        self._bus = bus

    def create_resource(self, actor: User, resource_type: str, name: str,
                        building: str, capacity: int, features=(),
                        **extra) -> Resource:
        self._require_admin(actor)
        resource = ResourceFactory.create(
            resource_type, name, building, capacity, features, **extra)
        self._repos.resources.add(resource)
        self._bus.publish(DomainEvent("resource.created",
                                      {"resource_id": resource.id}))
        return resource

    def get(self, resource_id: str) -> Resource:
        return self._repos.resources.get(resource_id)

    def list_resources(self) -> list[Resource]:
        return self._repos.resources.list_all()

    def search(self, *, resource_type: str | None = None,
               building: str | None = None, min_capacity: int = 1,
               features=(), available_during: TimeSlot | None = None,
               bookings: list[Booking] | None = None) -> list[Resource]:
        """Filter the catalogue; optionally only resources free in a slot."""
        wanted = set(features)
        result = []
        for resource in self.list_resources():
            if resource_type and resource.resource_type.value != resource_type:
                continue
            if building and resource.building.lower() != building.lower():
                continue
            if resource.capacity < min_capacity:
                continue
            if not wanted.issubset(resource.features):
                continue
            if available_during is not None:
                if resource.is_under_maintenance(available_during):
                    continue
                if bookings is not None and any(
                    b.resource_id == resource.id and b.blocks(available_during)
                    for b in bookings
                ):
                    continue
            result.append(resource)
        return result

    def add_maintenance(self, actor: User, resource_id: str, slot: TimeSlot,
                        reason: str = "maintenance") -> Resource:
        self._require_admin(actor)
        resource = self.get(resource_id)
        resource.add_maintenance(MaintenanceWindow(slot=slot, reason=reason))
        self._repos.resources.add(resource)  # persist mutation
        self._bus.publish(DomainEvent(
            "resource.maintenance",
            {"resource_id": resource_id, "reason": reason}))
        return resource

    @staticmethod
    def _require_admin(actor: User) -> None:
        if not actor.can_manage_resources():
            raise PermissionDeniedError(
                f"{actor.name} ({actor.role.value}) cannot manage resources")


# --------------------------------------------------------------------------- #
# Booking engine
# --------------------------------------------------------------------------- #
class BookingService:
    """Conflict detection, wait lists and the booking life cycle.

    Conflict detection algorithm: for the requested resource, collect
    bookings in a blocking state and test interval overlap
    (``start < other.end and other.start < end``). With *n* bookings on
    the resource this is O(n); bookings are grouped by resource first,
    so unrelated resources cost nothing. The report discusses indexing
    options if *n* grows (interval trees, database exclusion ranges).
    """

    def __init__(self, repos: RepositorySet, bus: EventBus,
                 config: AppConfig | None = None,
                 priority_policy: PriorityPolicy | None = None) -> None:
        self._repos = repos
        self._bus = bus
        self._config = config or AppConfig()
        self._policy = priority_policy or RolePriorityPolicy()
        self._lock = threading.RLock()

    # -- queries ---------------------------------------------------------- #
    def get(self, booking_id: str) -> Booking:
        return self._repos.bookings.get(booking_id)

    def list_bookings(self, *, user_id: str | None = None,
                      resource_id: str | None = None,
                      status: BookingStatus | None = None) -> list[Booking]:
        result = self._repos.bookings.list_all()
        if user_id:
            result = [b for b in result if b.user_id == user_id]
        if resource_id:
            result = [b for b in result if b.resource_id == resource_id]
        if status:
            result = [b for b in result if b.status is status]
        return sorted(result, key=lambda b: (b.slot.start, b.created_seq))

    def conflicts(self, resource_id: str, slot: TimeSlot,
                  ignore_booking_id: str | None = None) -> list[Booking]:
        """All blocking bookings on this resource overlapping ``slot``."""
        return [
            b for b in self._repos.bookings.list_all()
            if b.resource_id == resource_id
            and b.id != ignore_booking_id
            and b.blocks(slot)
        ]

    def is_available(self, resource_id: str, slot: TimeSlot) -> bool:
        resource = self._repos.resources.get(resource_id)
        return (not resource.is_under_maintenance(slot)
                and not self.conflicts(resource_id, slot))

    # -- commands --------------------------------------------------------- #
    def book(self, user: User, resource_id: str, slot: TimeSlot,
             people: int = 1, purpose: str = "",
             join_waitlist: bool = True,
             now: datetime | None = None) -> Booking:
        """Create a booking, or wait-list it if the slot is taken."""
        now = now or datetime.now()
        with self._lock:  # close the check-then-act race
            resource = self._repos.resources.get(resource_id)
            self._validate_request(user, resource, slot, people, now)

            booking = Booking(id=new_id("bkg"), user_id=user.id,
                              resource_id=resource_id, slot=slot,
                              people=people, purpose=purpose)
            if resource.is_under_maintenance(slot):
                raise ConflictError(
                    f"{resource.name} is under maintenance during that slot")
            if self.conflicts(resource_id, slot):
                if not join_waitlist:
                    raise ConflictError(
                        f"{resource.name} is already booked during that slot")
                booking.transition_to(BookingStatus.WAITLISTED, at=now)
                self._repos.bookings.add(booking)
                self._bus.publish(_event("booking.waitlisted", booking))
                return booking
            booking.transition_to(BookingStatus.CONFIRMED, at=now)
            self._repos.bookings.add(booking)
            self._bus.publish(_event("booking.confirmed", booking))
            return booking

    def cancel(self, actor: User, booking_id: str,
               now: datetime | None = None) -> Booking:
        now = now or datetime.now()
        with self._lock:
            booking = self.get(booking_id)
            self._require_owner_or_admin(actor, booking)
            was_blocking = booking.status in BLOCKING_STATUSES
            booking.transition_to(BookingStatus.CANCELLED, at=now)
            self._repos.bookings.add(booking)
            self._bus.publish(_event("booking.cancelled", booking))
            if was_blocking:
                self._promote_waitlist(booking.resource_id, now)
            return booking

    def check_in(self, actor: User, booking_id: str,
                 now: datetime | None = None) -> Booking:
        now = now or datetime.now()
        with self._lock:
            booking = self.get(booking_id)
            self._require_owner_or_admin(actor, booking)
            if not (booking.slot.start - timedelta(minutes=15)
                    <= now < booking.slot.end):
                raise ValidationError(
                    "Check-in is only possible from 15 minutes before "
                    "the booking starts until it ends")
            booking.transition_to(BookingStatus.CHECKED_IN, at=now)
            self._repos.bookings.add(booking)
            self._bus.publish(_event("booking.checked_in", booking))
            return booking

    def complete(self, actor: User, booking_id: str,
                 now: datetime | None = None) -> Booking:
        now = now or datetime.now()
        with self._lock:
            booking = self.get(booking_id)
            self._require_owner_or_admin(actor, booking)
            booking.transition_to(BookingStatus.COMPLETED, at=now)
            self._repos.bookings.add(booking)
            self._bus.publish(_event("booking.completed", booking))
            return booking

    def sweep_no_shows(self, now: datetime | None = None) -> list[Booking]:
        """Mark confirmed bookings whose owner never arrived as no-show.

        Run periodically by the reminder worker thread (see app.py);
        freed slots immediately promote the wait list.
        """
        now = now or datetime.now()
        grace = timedelta(minutes=self._config.no_show_grace_minutes)
        swept = []
        with self._lock:
            for booking in self.list_bookings(status=BookingStatus.CONFIRMED):
                if booking.slot.start + grace <= now < booking.slot.end:
                    booking.transition_to(BookingStatus.NO_SHOW, at=now)
                    self._repos.bookings.add(booking)
                    self._bus.publish(_event("booking.no_show", booking))
                    swept.append(booking)
                    self._promote_waitlist(booking.resource_id, now)
        return swept

    def upcoming_reminders(self, now: datetime,
                           within: timedelta = timedelta(hours=1)) -> list[Booking]:
        return [
            b for b in self.list_bookings(status=BookingStatus.CONFIRMED)
            if now <= b.slot.start <= now + within
        ]

    # -- internals -------------------------------------------------------- #
    def _validate_request(self, user: User, resource: Resource,
                          slot: TimeSlot, people: int, now: datetime) -> None:
        if slot.start < now:
            raise ValidationError("Cannot book a slot in the past")
        if slot.start.hour < self._config.opening_hour or \
                slot.end.hour > self._config.closing_hour or \
                (slot.end.hour == self._config.closing_hour
                 and slot.end.minute > 0):
            raise ValidationError(
                f"Bookings are allowed between {self._config.opening_hour}:00 "
                f"and {self._config.closing_hour}:00")
        hours = slot.duration.total_seconds() / 3600
        if hours > user.max_booking_hours():
            raise ValidationError(
                f"{user.role.value} bookings are limited to "
                f"{user.max_booking_hours()} hours")
        if not resource.fits(people):
            raise ValidationError(
                f"{resource.name} fits {resource.capacity} people, "
                f"not {people}")
        active = [
            b for b in self.list_bookings(user_id=user.id)
            if b.status in BLOCKING_STATUSES and b.slot.end > now
        ]
        if len(active) >= user.max_active_bookings():
            raise ValidationError(
                f"{user.name} already holds {len(active)} active bookings "
                f"(limit {user.max_active_bookings()})")

    def _promote_waitlist(self, resource_id: str, now: datetime) -> None:
        """Promote wait-listed bookings that now fit, best score first.

        The PriorityPolicy strategy decides the order (role priority by
        default, FIFO available). Promotion re-checks conflicts, because
        a promoted booking may itself block the next candidate.
        """
        waiting = self.list_bookings(resource_id=resource_id,
                                     status=BookingStatus.WAITLISTED)
        scored = []
        for booking in waiting:
            if booking.slot.end <= now:
                booking.transition_to(BookingStatus.EXPIRED, at=now)
                self._repos.bookings.add(booking)
                continue
            try:
                owner = self._repos.users.get(booking.user_id)
            except NotFoundError:
                continue
            scored.append((self._policy.score(owner, booking), booking))
        for _score, booking in sorted(scored, key=lambda pair: pair[0],
                                      reverse=True):
            if not self.conflicts(resource_id, booking.slot,
                                  ignore_booking_id=booking.id):
                booking.transition_to(BookingStatus.CONFIRMED, at=now)
                self._repos.bookings.add(booking)
                self._bus.publish(_event("booking.promoted", booking))

    @staticmethod
    def _require_owner_or_admin(actor: User, booking: Booking) -> None:
        if actor.id != booking.user_id and not actor.can_manage_resources():
            raise PermissionDeniedError(
                "Only the booking owner or an admin can do this")


# --------------------------------------------------------------------------- #
# Analytics service
# --------------------------------------------------------------------------- #
class AnalyticsService:
    """Usage statistics computed from booking history (read-only)."""

    def __init__(self, repos: RepositorySet) -> None:
        self._repos = repos

    def summary(self) -> dict:
        bookings = self._repos.bookings.list_all()
        by_status = Counter(b.status.value for b in bookings)
        by_resource = Counter(b.resource_id for b in bookings)
        booked_hours = sum(
            b.slot.duration.total_seconds() / 3600
            for b in bookings
            if b.status in (BookingStatus.CONFIRMED, BookingStatus.CHECKED_IN,
                            BookingStatus.COMPLETED)
        )
        peak_hours = Counter(b.slot.start.hour for b in bookings)
        return {
            "total_bookings": len(bookings),
            "by_status": dict(by_status),
            "bookings_per_resource": dict(by_resource),
            "booked_hours": round(booked_hours, 2),
            "peak_start_hours": dict(sorted(peak_hours.items())),
            "cancellation_rate": round(
                by_status.get("cancelled", 0) / len(bookings), 3
            ) if bookings else 0.0,
            "no_show_rate": round(
                by_status.get("no_show", 0) / len(bookings), 3
            ) if bookings else 0.0,
        }

    def resource_utilisation(self, resource_id: str,
                             day_start: datetime) -> float:
        """Fraction of opening hours booked on a given day (0..1)."""
        config = AppConfig()
        opening = day_start.replace(hour=config.opening_hour, minute=0,
                                    second=0, microsecond=0)
        closing = day_start.replace(hour=config.closing_hour, minute=0,
                                    second=0, microsecond=0)
        total = (closing - opening).total_seconds()
        used = 0.0
        for booking in self._repos.bookings.list_all():
            if booking.resource_id != resource_id:
                continue
            if booking.status not in BLOCKING_STATUSES | {BookingStatus.COMPLETED}:
                continue
            start = max(booking.slot.start, opening)
            end = min(booking.slot.end, closing)
            if end > start:
                used += (end - start).total_seconds()
        return round(used / total, 3) if total else 0.0


# --------------------------------------------------------------------------- #
# Recommendation service
# --------------------------------------------------------------------------- #
class RecommendationService:
    """Ranks free resources for a request using a Strategy."""

    def __init__(self, repos: RepositorySet, booking_service: BookingService,
                 strategy: RecommendationStrategy | None = None) -> None:
        self._repos = repos
        self._bookings = booking_service
        self._strategy = strategy or BalancedRecommendationStrategy()

    def recommend(self, slot: TimeSlot, request: RecommendationRequest,
                  limit: int = 5) -> list[tuple[Resource, float]]:
        candidates = []
        for resource in self._repos.resources.list_all():
            if request.resource_type and \
                    resource.resource_type is not request.resource_type:
                continue
            if not self._bookings.is_available(resource.id, slot):
                continue
            score = self._strategy.score(resource, request)
            if score != float("-inf"):
                candidates.append((resource, score))
        candidates.sort(key=lambda pair: pair[1], reverse=True)
        return candidates[:limit]


# --------------------------------------------------------------------------- #
# Facade
# --------------------------------------------------------------------------- #
class CampusFlowApp:
    """Facade pattern: one entry point composing all services.

    Presentation layers depend on this facade (and the domain types it
    returns), never on repositories or wiring details.
    """

    def __init__(self, repos: RepositorySet,
                 priority_policy: PriorityPolicy | None = None) -> None:
        self.repos = repos
        self.bus = EventBus()
        self.audit = AuditLog()
        self.bus.subscribe_all(self.audit)
        self.users = UserService(repos)
        self.resources = ResourceService(repos, self.bus)
        self.bookings = BookingService(repos, self.bus,
                                       priority_policy=priority_policy)
        self.analytics = AnalyticsService(repos)
        self.recommendations = RecommendationService(repos, self.bookings)

    # Convenience pass-throughs used by API/CLI --------------------------- #
    def search_available(self, slot: TimeSlot, **filters) -> list[Resource]:
        return self.resources.search(
            available_during=slot,
            bookings=self.repos.bookings.list_all(), **filters)
