"""Design patterns used across CampusFlow, in one documented place.

Patterns implemented here
-------------------------
* Singleton   -- :class:`AppConfig` (one shared configuration object).
* Observer    -- :class:`EventBus`: services publish domain events,
  subscribers (notifications, audit log, analytics) react independently.
  This decouples the booking engine from its side effects.
* Strategy    -- :class:`PriorityPolicy` (who wins a wait-list place) and
  :class:`RecommendationStrategy` (how resources are ranked) are families
  of interchangeable algorithms selected at run time.
* Factory     -- :class:`UserFactory` / :class:`ResourceFactory` centralise
  object creation so callers never pick concrete classes themselves.
"""
from __future__ import annotations

import threading
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime

from .domain import (
    Admin, Equipment, LabSeat, Resource, ResourceType, Role, StaffMember,
    Student, StudyRoom, User, ValidationError, new_id,
)


# --------------------------------------------------------------------------- #
# Singleton configuration
# --------------------------------------------------------------------------- #
class AppConfig:
    """Singleton: process-wide configuration, created exactly once.

    A lock makes first creation thread-safe. ``reset_for_tests`` exists so
    the test suite can obtain a clean instance; production code never
    calls it.
    """

    _instance: "AppConfig | None" = None
    _lock = threading.Lock()

    def __new__(cls, *args, **kwargs):
        with cls._lock:
            if cls._instance is None:
                cls._instance = super().__new__(cls)
                cls._instance._initialised = False
            return cls._instance

    def __init__(self, opening_hour: int = 8, closing_hour: int = 20,
                 slot_granularity_minutes: int = 30,
                 no_show_grace_minutes: int = 15):
        if self._initialised:
            return
        self.opening_hour = opening_hour
        self.closing_hour = closing_hour
        self.slot_granularity_minutes = slot_granularity_minutes
        self.no_show_grace_minutes = no_show_grace_minutes
        self._initialised = True

    @classmethod
    def reset_for_tests(cls) -> None:
        with cls._lock:
            cls._instance = None


# --------------------------------------------------------------------------- #
# Observer / event bus
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class DomainEvent:
    """Immutable fact: something happened in the domain."""

    name: str                      # e.g. "booking.confirmed"
    payload: dict = field(default_factory=dict)
    occurred_at: datetime = field(default_factory=datetime.now)


class EventSubscriber(ABC):
    """Observer interface."""

    @abstractmethod
    def on_event(self, event: DomainEvent) -> None: ...


class EventBus:
    """Synchronous publish/subscribe hub (Observer pattern).

    Subscribers are notified in subscription order. A failing subscriber
    never breaks the publisher: its error is collected in ``errors`` --
    notifications must not be able to veto a booking.
    """

    def __init__(self) -> None:
        self._subscribers: dict[str, list[EventSubscriber]] = {}
        self.errors: list[tuple[str, Exception]] = []
        self._lock = threading.Lock()

    def subscribe(self, event_name: str, subscriber: EventSubscriber) -> None:
        with self._lock:
            self._subscribers.setdefault(event_name, []).append(subscriber)
            self._subscribers.setdefault("*", [])
            if subscriber not in self._subscribers["*"] and event_name == "*":
                pass  # "*" subscribers live only in the wildcard list

    def subscribe_all(self, subscriber: EventSubscriber) -> None:
        with self._lock:
            self._subscribers.setdefault("*", []).append(subscriber)

    def publish(self, event: DomainEvent) -> None:
        with self._lock:
            targets = list(self._subscribers.get(event.name, []))
            targets += list(self._subscribers.get("*", []))
        for subscriber in targets:
            try:
                subscriber.on_event(event)
            except Exception as exc:  # observer isolation, see docstring
                self.errors.append((event.name, exc))


class AuditLog(EventSubscriber):
    """Observer that records every event (auditability quality)."""

    def __init__(self) -> None:
        self.entries: list[DomainEvent] = []

    def on_event(self, event: DomainEvent) -> None:
        self.entries.append(event)

    def names(self) -> list[str]:
        return [e.name for e in self.entries]


# --------------------------------------------------------------------------- #
# Strategy: wait-list priority policy
# --------------------------------------------------------------------------- #
class PriorityPolicy(ABC):
    """Strategy interface: score a booking for wait-list promotion."""

    @abstractmethod
    def score(self, user: User, booking) -> tuple: ...


class FirstComeFirstServedPolicy(PriorityPolicy):
    """Fairness-first: earliest request wins, regardless of role."""

    def score(self, user: User, booking) -> tuple:
        return (-booking.created_seq,)


class RolePriorityPolicy(PriorityPolicy):
    """Staff teaching needs outrank students; FIFO breaks ties."""

    def score(self, user: User, booking) -> tuple:
        return (user.priority(), -booking.created_seq)


# --------------------------------------------------------------------------- #
# Strategy: resource recommendation
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class RecommendationRequest:
    people: int
    desired_features: frozenset = frozenset()
    prefer_quiet: bool = False
    resource_type: ResourceType | None = None


class RecommendationStrategy(ABC):
    """Strategy interface: rank candidate resources (higher is better)."""

    @abstractmethod
    def score(self, resource: Resource, request: RecommendationRequest) -> float: ...


class CapacityFitStrategy(RecommendationStrategy):
    """Prefer the smallest resource that still fits the group.

    This is a resource-efficiency policy: a couple should not occupy the
    12-seat room that a project team needs.
    """

    def score(self, resource: Resource, request: RecommendationRequest) -> float:
        if resource.capacity < request.people:
            return float("-inf")
        return 100.0 - (resource.capacity - request.people) * 5.0


class FeatureMatchStrategy(RecommendationStrategy):
    """Prefer resources offering the requested features (projector, ...)."""

    def score(self, resource: Resource, request: RecommendationRequest) -> float:
        matched = len(resource.features & request.desired_features)
        missing = len(request.desired_features - resource.features)
        quiet_bonus = 10.0 if (
            request.prefer_quiet and getattr(resource, "quiet", False)
        ) else 0.0
        return matched * 20.0 - missing * 15.0 + quiet_bonus


class BalancedRecommendationStrategy(RecommendationStrategy):
    """Composite strategy: capacity fit + feature match."""

    def __init__(self) -> None:
        self._parts = (CapacityFitStrategy(), FeatureMatchStrategy())

    def score(self, resource: Resource, request: RecommendationRequest) -> float:
        scores = [part.score(resource, request) for part in self._parts]
        if float("-inf") in scores:
            return float("-inf")
        return sum(scores)


# --------------------------------------------------------------------------- #
# Factories
# --------------------------------------------------------------------------- #
class UserFactory:
    """Factory: build the right User subclass from a role string."""

    @staticmethod
    def create(role: str, name: str, email: str, **extra) -> User:
        if not name.strip() or "@" not in email:
            raise ValidationError("A user needs a name and a valid e-mail")
        user_id = extra.pop("id", None) or new_id("usr")
        try:
            role_enum = Role(role)
        except ValueError:
            raise ValidationError(f"Unknown role: {role!r}") from None
        if role_enum is Role.STUDENT:
            return Student(id=user_id, name=name, email=email,
                           matricola=extra.get("matricola", ""))
        if role_enum is Role.STAFF:
            return StaffMember(id=user_id, name=name, email=email,
                               department=extra.get("department", ""))
        return Admin(id=user_id, name=name, email=email,
                     department=extra.get("department", ""))


class ResourceFactory:
    """Factory: build the right Resource subclass from a type string."""

    @staticmethod
    def create(resource_type: str, name: str, building: str, capacity: int,
               features=(), **extra) -> Resource:
        if capacity < 1:
            raise ValidationError("Resource capacity must be at least 1")
        resource_id = extra.pop("id", None) or new_id("res")
        common = dict(id=resource_id, name=name, building=building,
                      capacity=capacity, features=frozenset(features))
        try:
            type_enum = ResourceType(resource_type)
        except ValueError:
            raise ValidationError(
                f"Unknown resource type: {resource_type!r}") from None
        if type_enum is ResourceType.STUDY_ROOM:
            return StudyRoom(**common, quiet=bool(extra.get("quiet", False)))
        if type_enum is ResourceType.LAB_SEAT:
            return LabSeat(**common, lab_name=extra.get("lab_name", ""))
        return Equipment(**common, asset_tag=extra.get("asset_tag", ""))
