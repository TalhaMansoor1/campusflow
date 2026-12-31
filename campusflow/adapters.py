"""Infrastructure adapters for external systems (Adapter pattern).

The domain speaks in its own terms (bookings, domain events). External
systems speak theirs (iCalendar files, e-mail, webhooks). Adapters
translate between the two so neither side depends on the other:

* :class:`IcsCalendarAdapter`  -- booking -> RFC 5545 ``.ics`` text that
  Google/Outlook/Apple calendars can import.
* :class:`NotificationAdapter` -- interface for outbound notifications;
  console (demo), e-mail-log and webhook implementations are provided.
  Real SMTP/HTTP delivery would slot in behind the same interface.
* :class:`NotificationService` -- Observer that turns domain events into
  notifications through whichever adapter is configured.
"""
from __future__ import annotations

import json
from abc import ABC, abstractmethod
from datetime import datetime, timezone

from .domain import Booking, Resource, User
from .patterns import DomainEvent, EventSubscriber


# --------------------------------------------------------------------------- #
# Calendar adapter (iCalendar / RFC 5545)
# --------------------------------------------------------------------------- #
class CalendarAdapter(ABC):
    @abstractmethod
    def export_booking(self, booking: Booking, user: User,
                       resource: Resource) -> str: ...


class IcsCalendarAdapter(CalendarAdapter):
    """Adapts a Booking to an iCalendar VEVENT document."""

    def export_booking(self, booking: Booking, user: User,
                       resource: Resource) -> str:
        fmt = "%Y%m%dT%H%M%S"
        stamp = datetime.now(timezone.utc).strftime(fmt) + "Z"
        lines = [
            "BEGIN:VCALENDAR",
            "VERSION:2.0",
            "PRODID:-//CampusFlow//Booking//EN",
            "BEGIN:VEVENT",
            f"UID:{booking.id}@campusflow.unime.it",
            f"DTSTAMP:{stamp}",
            f"DTSTART:{booking.slot.start.strftime(fmt)}",
            f"DTEND:{booking.slot.end.strftime(fmt)}",
            f"SUMMARY:CampusFlow booking: {resource.name}",
            f"LOCATION:{resource.building}",
            f"DESCRIPTION:{booking.purpose or 'Study space booking'} "
            f"({booking.people} people, booked by {user.name})",
            f"STATUS:{'CONFIRMED' if booking.status.value == 'confirmed' else 'TENTATIVE'}",
            "END:VEVENT",
            "END:VCALENDAR",
        ]
        return "\r\n".join(lines) + "\r\n"


# --------------------------------------------------------------------------- #
# Notification adapters
# --------------------------------------------------------------------------- #
class NotificationAdapter(ABC):
    """Interface every notification channel must implement."""

    @abstractmethod
    def send(self, recipient: User, subject: str, body: str) -> None: ...


class ConsoleNotificationAdapter(NotificationAdapter):
    """Prints notifications; used by the CLI demo."""

    def __init__(self) -> None:
        self.sent: list[tuple[str, str, str]] = []

    def send(self, recipient: User, subject: str, body: str) -> None:
        self.sent.append((recipient.email, subject, body))
        print(f"[notify] to={recipient.email} subject={subject!r}")


class EmailLogNotificationAdapter(NotificationAdapter):
    """Records e-mails that *would* be sent (no SMTP in this project).

    Keeping the record makes the behaviour testable and shows exactly
    where a real SMTP adapter would be plugged in.
    """

    def __init__(self) -> None:
        self.outbox: list[dict] = []

    def send(self, recipient: User, subject: str, body: str) -> None:
        self.outbox.append(
            {"to": recipient.email, "subject": subject, "body": body}
        )


class WebhookNotificationAdapter(NotificationAdapter):
    """Builds webhook payloads for an external system (chat, LMS, ...)."""

    def __init__(self, url: str = "https://example.invalid/hook") -> None:
        self.url = url
        self.payloads: list[str] = []

    def send(self, recipient: User, subject: str, body: str) -> None:
        self.payloads.append(json.dumps(
            {"url": self.url, "to": recipient.email,
             "subject": subject, "body": body}
        ))


# --------------------------------------------------------------------------- #
# Observer: domain events -> notifications
# --------------------------------------------------------------------------- #
_MESSAGES = {
    "booking.confirmed": "Your booking is confirmed",
    "booking.waitlisted": "You are on the wait list",
    "booking.promoted": "Good news: a place freed up, your booking is confirmed",
    "booking.cancelled": "Your booking was cancelled",
    "booking.no_show": "You missed your booking",
    "booking.reminder": "Reminder: your booking starts soon",
}


class NotificationService(EventSubscriber):
    """Subscribes to booking events and notifies the booking's owner.

    It needs a user lookup callable (dependency injection) so it stays
    decoupled from the repository implementation.
    """

    def __init__(self, adapter: NotificationAdapter, user_lookup) -> None:
        self._adapter = adapter
        self._user_lookup = user_lookup

    def on_event(self, event: DomainEvent) -> None:
        subject = _MESSAGES.get(event.name)
        if subject is None:
            return
        user_id = event.payload.get("user_id")
        if not user_id:
            return
        try:
            user = self._user_lookup(user_id)
        except Exception:
            return
        body = (
            f"Hello {user.name},\n\n{subject}.\n"
            f"Booking: {event.payload.get('booking_id', '-')}\n"
            f"Resource: {event.payload.get('resource_id', '-')}\n"
            f"When: {event.payload.get('slot', '-')}\n\n-- CampusFlow"
        )
        self._adapter.send(user, f"CampusFlow: {subject}", body)
