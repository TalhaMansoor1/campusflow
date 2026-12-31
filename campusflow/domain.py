"""Domain layer: entities, value objects and business rules.

Object-oriented concepts demonstrated here
-------------------------------------------
* Abstraction   -- ``User``, ``Resource`` and ``BookingState`` are abstract
  base classes (ABCs); clients program against their interfaces.
* Inheritance   -- ``Student``/``StaffMember``/``Admin`` specialise ``User``;
  ``StudyRoom``/``LabSeat``/``Equipment`` specialise ``Resource``.
* Polymorphism  -- each user type defines its own booking limit and priority;
  each resource type defines its own capacity rules and description.
* Encapsulation -- entity state is private by convention and only changed
  through validated methods (e.g. ``Booking.transition_to``).
* Composition   -- a ``Booking`` *has a* ``TimeSlot`` and a ``BookingState``;
  a ``Resource`` *has* maintenance windows.
* State pattern -- the booking life cycle is modelled with one class per
  state; each state knows which transitions it allows.
"""
from __future__ import annotations

import itertools
import uuid
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import Enum


# --------------------------------------------------------------------------- #
# Exceptions (domain-level error hierarchy)
# --------------------------------------------------------------------------- #
class CampusFlowError(Exception):
    """Base class for all expected, domain-level failures."""


class ValidationError(CampusFlowError):
    """Input violates a domain rule (bad interval, capacity, ...)."""


class NotFoundError(CampusFlowError):
    """A referenced entity does not exist."""


class PermissionDeniedError(CampusFlowError):
    """The actor's role does not allow the operation."""


class ConflictError(CampusFlowError):
    """The requested time slot conflicts with an existing booking."""


class InvalidTransitionError(CampusFlowError):
    """The booking life cycle does not allow this state change."""


def new_id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:8]}"


# --------------------------------------------------------------------------- #
# Enumerations
# --------------------------------------------------------------------------- #
class Role(Enum):
    STUDENT = "student"
    STAFF = "staff"
    ADMIN = "admin"


class ResourceType(Enum):
    STUDY_ROOM = "study_room"
    LAB_SEAT = "lab_seat"
    EQUIPMENT = "equipment"


class BookingStatus(Enum):
    PENDING = "pending"
    WAITLISTED = "waitlisted"
    CONFIRMED = "confirmed"
    CHECKED_IN = "checked_in"
    COMPLETED = "completed"
    CANCELLED = "cancelled"
    NO_SHOW = "no_show"
    EXPIRED = "expired"


#: Statuses that occupy a resource and therefore block overlapping bookings.
BLOCKING_STATUSES = frozenset(
    {BookingStatus.PENDING, BookingStatus.CONFIRMED, BookingStatus.CHECKED_IN}
)


# --------------------------------------------------------------------------- #
# Value object: TimeSlot
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class TimeSlot:
    """Immutable value object: a half-open interval [start, end).

    Half-open semantics mean a booking ending at 10:00 and another starting
    at 10:00 do *not* conflict -- the standard convention for scheduling.
    """

    start: datetime
    end: datetime

    def __post_init__(self) -> None:
        if self.end <= self.start:
            raise ValidationError("Time slot end must be after its start")

    @property
    def duration(self) -> timedelta:
        return self.end - self.start

    def overlaps(self, other: "TimeSlot") -> bool:
        """Classic interval-overlap test: start < other.end and vice versa."""
        return self.start < other.end and other.start < self.end

    def contains(self, moment: datetime) -> bool:
        return self.start <= moment < self.end

    def to_dict(self) -> dict:
        return {"start": self.start.isoformat(), "end": self.end.isoformat()}

    @classmethod
    def from_dict(cls, data: dict) -> "TimeSlot":
        return cls(
            start=datetime.fromisoformat(data["start"]),
            end=datetime.fromisoformat(data["end"]),
        )


# --------------------------------------------------------------------------- #
# Users (inheritance + polymorphism)
# --------------------------------------------------------------------------- #
@dataclass
class User(ABC):
    """Abstract user. Subclasses define booking privileges polymorphically."""

    id: str
    name: str
    email: str

    @property
    @abstractmethod
    def role(self) -> Role: ...

    @abstractmethod
    def max_active_bookings(self) -> int:
        """How many simultaneous active bookings this user type may hold."""

    @abstractmethod
    def max_booking_hours(self) -> float:
        """Longest single booking this user type may make."""

    def priority(self) -> int:
        """Wait-list priority; higher is served first. Overridden by staff."""
        return 0

    def can_manage_resources(self) -> bool:
        return False

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "name": self.name,
            "email": self.email,
            "role": self.role.value,
        }


@dataclass
class Student(User):
    matricola: str = ""

    @property
    def role(self) -> Role:
        return Role.STUDENT

    def max_active_bookings(self) -> int:
        return 3

    def max_booking_hours(self) -> float:
        return 4.0

    def to_dict(self) -> dict:
        return {**super().to_dict(), "matricola": self.matricola}


@dataclass
class StaffMember(User):
    department: str = ""

    @property
    def role(self) -> Role:
        return Role.STAFF

    def max_active_bookings(self) -> int:
        return 10

    def max_booking_hours(self) -> float:
        return 8.0

    def priority(self) -> int:
        return 10

    def to_dict(self) -> dict:
        return {**super().to_dict(), "department": self.department}


@dataclass
class Admin(StaffMember):
    @property
    def role(self) -> Role:
        return Role.ADMIN

    def max_active_bookings(self) -> int:
        return 50

    def max_booking_hours(self) -> float:
        return 24.0

    def priority(self) -> int:
        return 20

    def can_manage_resources(self) -> bool:
        return True


# --------------------------------------------------------------------------- #
# Resources (inheritance + composition with maintenance windows)
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class MaintenanceWindow:
    slot: TimeSlot
    reason: str = "maintenance"

    def to_dict(self) -> dict:
        return {"slot": self.slot.to_dict(), "reason": self.reason}

    @classmethod
    def from_dict(cls, data: dict) -> "MaintenanceWindow":
        return cls(slot=TimeSlot.from_dict(data["slot"]), reason=data["reason"])


@dataclass
class Resource(ABC):
    """Abstract bookable resource (room, lab seat, equipment item)."""

    id: str
    name: str
    building: str
    capacity: int
    features: frozenset = frozenset()
    maintenance: list = field(default_factory=list)

    @property
    @abstractmethod
    def resource_type(self) -> ResourceType: ...

    @abstractmethod
    def describe(self) -> str: ...

    def fits(self, people: int) -> bool:
        if people < 1:
            raise ValidationError("A booking needs at least one person")
        return people <= self.capacity

    def is_under_maintenance(self, slot: TimeSlot) -> bool:
        return any(w.slot.overlaps(slot) for w in self.maintenance)

    def add_maintenance(self, window: MaintenanceWindow) -> None:
        self.maintenance.append(window)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "name": self.name,
            "building": self.building,
            "capacity": self.capacity,
            "type": self.resource_type.value,
            "features": sorted(self.features),
            "description": self.describe(),
            "maintenance": [w.to_dict() for w in self.maintenance],
        }


@dataclass
class StudyRoom(Resource):
    quiet: bool = False

    @property
    def resource_type(self) -> ResourceType:
        return ResourceType.STUDY_ROOM

    def describe(self) -> str:
        kind = "quiet study room" if self.quiet else "group study room"
        return f"{kind} for up to {self.capacity} people in {self.building}"

    def to_dict(self) -> dict:
        return {**super().to_dict(), "quiet": self.quiet}


@dataclass
class LabSeat(Resource):
    lab_name: str = ""

    @property
    def resource_type(self) -> ResourceType:
        return ResourceType.LAB_SEAT

    def describe(self) -> str:
        return f"seat in {self.lab_name or self.building} (capacity {self.capacity})"

    def fits(self, people: int) -> bool:
        # A lab seat is booked by exactly the number of seats it represents.
        if people < 1:
            raise ValidationError("A booking needs at least one person")
        return people <= self.capacity


@dataclass
class Equipment(Resource):
    asset_tag: str = ""

    @property
    def resource_type(self) -> ResourceType:
        return ResourceType.EQUIPMENT

    def describe(self) -> str:
        return f"equipment {self.asset_tag or self.name} kept in {self.building}"

    def to_dict(self) -> dict:
        return {**super().to_dict(), "asset_tag": self.asset_tag}


# --------------------------------------------------------------------------- #
# Booking life cycle -- State pattern
# --------------------------------------------------------------------------- #
class BookingState(ABC):
    """One class per booking state; each knows its legal successors."""

    status: BookingStatus

    @abstractmethod
    def allowed_next(self) -> frozenset: ...

    def can_transition_to(self, target: BookingStatus) -> bool:
        return target in self.allowed_next()

    def is_blocking(self) -> bool:
        return self.status in BLOCKING_STATUSES

    def is_terminal(self) -> bool:
        return not self.allowed_next()


class PendingState(BookingState):
    status = BookingStatus.PENDING

    def allowed_next(self):
        return frozenset(
            {BookingStatus.CONFIRMED, BookingStatus.WAITLISTED,
             BookingStatus.CANCELLED, BookingStatus.EXPIRED}
        )


class WaitlistedState(BookingState):
    status = BookingStatus.WAITLISTED

    def allowed_next(self):
        return frozenset(
            {BookingStatus.CONFIRMED, BookingStatus.CANCELLED,
             BookingStatus.EXPIRED}
        )


class ConfirmedState(BookingState):
    status = BookingStatus.CONFIRMED

    def allowed_next(self):
        return frozenset(
            {BookingStatus.CHECKED_IN, BookingStatus.CANCELLED,
             BookingStatus.NO_SHOW}
        )


class CheckedInState(BookingState):
    status = BookingStatus.CHECKED_IN

    def allowed_next(self):
        return frozenset({BookingStatus.COMPLETED})


class CompletedState(BookingState):
    status = BookingStatus.COMPLETED

    def allowed_next(self):
        return frozenset()


class CancelledState(BookingState):
    status = BookingStatus.CANCELLED

    def allowed_next(self):
        return frozenset()


class NoShowState(BookingState):
    status = BookingStatus.NO_SHOW

    def allowed_next(self):
        return frozenset()


class ExpiredState(BookingState):
    status = BookingStatus.EXPIRED

    def allowed_next(self):
        return frozenset()


_STATE_CLASSES = {
    cls.status: cls
    for cls in (
        PendingState, WaitlistedState, ConfirmedState, CheckedInState,
        CompletedState, CancelledState, NoShowState, ExpiredState,
    )
}


def state_for(status: BookingStatus) -> BookingState:
    """Factory function mapping a status enum to its State object."""
    return _STATE_CLASSES[status]()


# --------------------------------------------------------------------------- #
# Booking entity
# --------------------------------------------------------------------------- #
_counter = itertools.count(1)


@dataclass
class Booking:
    """A reservation of one resource by one user for one time slot."""

    id: str
    user_id: str
    resource_id: str
    slot: TimeSlot
    people: int = 1
    purpose: str = ""
    created_seq: int = field(default_factory=lambda: next(_counter))
    _state: BookingState = field(default_factory=PendingState, repr=False)
    history: list = field(default_factory=list)

    @property
    def status(self) -> BookingStatus:
        return self._state.status

    @property
    def state(self) -> BookingState:
        return self._state

    def transition_to(self, target: BookingStatus, at: datetime | None = None) -> None:
        """Move through the life cycle, rejecting illegal transitions."""
        if not self._state.can_transition_to(target):
            raise InvalidTransitionError(
                f"Booking {self.id}: {self.status.value} -> {target.value} "
                "is not allowed"
            )
        previous = self.status
        self._state = state_for(target)
        self.history.append(
            {
                "from": previous.value,
                "to": target.value,
                "at": (at or datetime.now()).isoformat(),
            }
        )

    def overlaps(self, slot: TimeSlot) -> bool:
        return self.slot.overlaps(slot)

    def blocks(self, slot: TimeSlot) -> bool:
        """True if this booking occupies the resource during ``slot``."""
        return self._state.is_blocking() and self.overlaps(slot)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "user_id": self.user_id,
            "resource_id": self.resource_id,
            "slot": self.slot.to_dict(),
            "people": self.people,
            "purpose": self.purpose,
            "status": self.status.value,
            "history": list(self.history),
        }

    @classmethod
    def from_dict(cls, data: dict) -> "Booking":
        booking = cls(
            id=data["id"],
            user_id=data["user_id"],
            resource_id=data["resource_id"],
            slot=TimeSlot.from_dict(data["slot"]),
            people=data.get("people", 1),
            purpose=data.get("purpose", ""),
        )
        booking._state = state_for(BookingStatus(data["status"]))
        booking.history = list(data.get("history", []))
        return booking
