"""Render the UML diagrams to PNG with matplotlib.

PlantUML sources (.puml, same directory) are the canonical model;
this script produces readable PNG renderings of the same diagrams
without needing a PlantUML/Graphviz installation.
Run: python3 docs/render_diagrams.py
"""
from __future__ import annotations

import os

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import Ellipse, FancyBboxPatch

OUT = os.path.dirname(os.path.abspath(__file__)) + "/diagrams"
BLUE, LIGHT, GREY = "#14406b", "#dce9f5", "#f2f2f2"


def canvas(title, w=12, h=7.5):
    fig, ax = plt.subplots(figsize=(w, h))
    ax.set_xlim(0, 100)
    ax.set_ylim(0, 100)
    ax.axis("off")
    ax.set_title(title, fontsize=15, fontweight="bold", color=BLUE, pad=14)
    return fig, ax


def box(ax, x, y, w, h, text, fc=LIGHT, fs=9, bold_first=False):
    ax.add_patch(FancyBboxPatch(
        (x - w / 2, y - h / 2), w, h,
        boxstyle="round,pad=0.4,rounding_size=1.2",
        fc=fc, ec=BLUE, lw=1.4))
    ax.text(x, y, text, ha="center", va="center", fontsize=fs,
            fontweight="bold" if bold_first else "normal")


def ellipse(ax, x, y, w, h, text, fs=9):
    ax.add_patch(Ellipse((x, y), w, h, fc="white", ec=BLUE, lw=1.4))
    ax.text(x, y, text, ha="center", va="center", fontsize=fs)


def arrow(ax, x1, y1, x2, y2, label="", style="-", rad=0.0, fs=8):
    ax.annotate("", xy=(x2, y2), xytext=(x1, y1),
                arrowprops=dict(arrowstyle="->", color=BLUE, lw=1.3,
                                linestyle=style,
                                connectionstyle=f"arc3,rad={rad}"))
    if label:
        ax.text((x1 + x2) / 2, (y1 + y2) / 2 + 1.6, label, ha="center",
                fontsize=fs, style="italic", color="#333333")


def save(fig, name):
    fig.tight_layout()
    fig.savefig(os.path.join(OUT, name), dpi=170, bbox_inches="tight")
    plt.close(fig)
    print("wrote", name)


def use_case():
    fig, ax = canvas("CampusFlow — Use Case Diagram")
    for x, y, label in [(10, 78, "Student"), (10, 50, "Staff"),
                        (10, 20, "Admin")]:
        box(ax, x, y, 15, 9, label, fc="white", bold_first=True)
    ax.add_patch(plt.Rectangle((30, 6), 64, 88, fill=False, ec=BLUE, lw=1.6))
    ax.text(62, 91, "CampusFlow", ha="center", fontsize=11, color=BLUE,
            fontweight="bold")
    cases = [(48, 80, "UC-1 Search\nresources"), (76, 80, "UC-2 Book\nresource"),
             (48, 62, "UC-6 Get\nrecommendations"),
             (76, 62, "UC-3 Join\nwait list"),
             (48, 44, "UC-4 Cancel\nbooking"),
             (76, 44, "UC-5 Check in /\ncomplete"),
             (48, 26, "UC-7 Manage resources\n& maintenance"),
             (76, 26, "UC-8 View\nanalytics"),
             (62, 12, "Notifications / .ics export")]
    for x, y, label in cases:
        ellipse(ax, x, y, 25, 13, label)
    for y in (80, 62, 44):
        arrow(ax, 18, 78, 36, y)
    for y in (80, 62, 44):
        arrow(ax, 18, 50, 36, y)
    arrow(ax, 18, 20, 36, 26)
    arrow(ax, 18, 20, 64, 26)
    arrow(ax, 76, 73, 76, 69, "<<extend>> slot taken", style="--")
    save(fig, "use-case.png")


def class_diagram():
    fig, ax = canvas("CampusFlow — Class Diagram (domain + patterns)", 13, 8)
    box(ax, 15, 86, 21, 11, "«abstract» User\nrole, limits, priority()")
    for x, label in [(5, "Student"), (15, "StaffMember"), (25, "Admin")]:
        box(ax, x, 70, 9.5, 8, label, fc="white", fs=8)
        arrow(ax, x, 74, 15, 80)
    box(ax, 50, 86, 21, 11, "«abstract» Resource\ncapacity, features, fits()")
    for x, label in [(39, "StudyRoom"), (50, "LabSeat"), (61, "Equipment")]:
        box(ax, x, 70, 10.5, 8, label, fc="white", fs=8)
        arrow(ax, x, 74, 50, 80)
    box(ax, 84, 86, 20, 11, "Booking\ntransition_to()\nblocks(slot)")
    box(ax, 84, 68, 20, 9, "TimeSlot «value object»\noverlaps()")
    box(ax, 64, 50, 27, 10, "«abstract» BookingState\nallowed_next()  [State]")
    for i, label in enumerate(["Pending", "Waitlisted", "Confirmed",
                               "CheckedIn", "Completed", "Cancelled",
                               "NoShow", "Expired"]):
        x = 8 + i * 12
        box(ax, x, 34, 10.5, 7, label, fc=GREY, fs=7.5)
        arrow(ax, x, 38, 64, 45)
    arrow(ax, 26, 88, 74, 88, "1 makes *")
    arrow(ax, 61, 84, 74, 84, "1 booked in *")
    arrow(ax, 84, 80, 84, 73, "has")
    arrow(ax, 78, 82, 70, 55, "current state")
    box(ax, 18, 16, 30, 10, "EventBus + EventSubscriber\n[Observer]", fc=LIGHT)
    box(ax, 52, 16, 30, 10, "PriorityPolicy /\nRecommendationStrategy [Strategy]")
    box(ax, 84, 16, 24, 10, "AppConfig [Singleton]\nFactories [Factory]")
    save(fig, "class.png")


def sequence():
    fig, ax = canvas("CampusFlow — Sequence: booking, wait list, promotion",
                     13, 8)
    actors = [(8, "Student"), (26, "REST API"), (44, "Facade"),
              (62, "BookingService"), (80, "Repositories"), (94, "EventBus +\nNotifications")]
    for x, label in actors:
        box(ax, x, 92, 15, 9, label, fc="white", fs=8)
        ax.plot([x, x], [8, 87], color=BLUE, lw=1, linestyle=":")
    steps = [
        (8, 26, 82, "POST /api/bookings"),
        (26, 44, 76, "bookings.book(...)"),
        (44, 62, 70, "book(user, resource, slot)"),
        (62, 80, 64, "get resource, list bookings"),
        (62, 62, 57, "lock + validate + conflicts?"),
        (62, 80, 50, "add(booking CONFIRMED / WAITLISTED)"),
        (62, 94, 43, "publish(booking.confirmed / .waitlisted)"),
        (94, 8, 36, "e-mail notification",),
        (62, 26, 29, "booking JSON (201)"),
        (8, 62, 20, "later: cancel -> CANCELLED, promote wait list (PriorityPolicy)"),
        (62, 94, 13, "publish(booking.promoted) -> notify"),
    ]
    for x1, x2, y, label in steps:
        if x1 == x2:
            ax.annotate("", xy=(x1 + 4, y - 2), xytext=(x1, y),
                        arrowprops=dict(arrowstyle="->", color=BLUE,
                                        connectionstyle="arc3,rad=0.6"))
            ax.text(x1 + 7, y, label, fontsize=8.5, va="center")
        else:
            arrow(ax, x1, y, x2, y)
            ax.text((x1 + x2) / 2, y + 1.8, label, ha="center", fontsize=8.5)
    save(fig, "sequence-booking.png")


def state():
    fig, ax = canvas("CampusFlow — Booking Life Cycle (State pattern)", 13, 7)
    states = [(14, 72, "PENDING"), (40, 86, "CONFIRMED"),
              (40, 54, "WAITLISTED"), (66, 86, "CHECKED_IN"),
              (88, 86, "COMPLETED"), (66, 54, "NO_SHOW"),
              (88, 54, "CANCELLED"), (88, 26, "EXPIRED")]
    for x, y, label in states:
        box(ax, x, y, 19, 10, label, fc=LIGHT if label in
            ("PENDING", "CONFIRMED", "CHECKED_IN") else "white", fs=9)
    arrow(ax, 2, 72, 4, 72)
    ax.text(2, 76, "book()", fontsize=8)
    arrow(ax, 22, 76, 31, 83, "slot free")
    arrow(ax, 22, 68, 31, 58, "slot taken")
    arrow(ax, 40, 59, 40, 81, "promoted")
    arrow(ax, 50, 86, 56, 86, "check-in")
    arrow(ax, 76, 86, 79, 86, "finish")
    arrow(ax, 48, 81, 60, 59, "grace elapsed")
    arrow(ax, 50, 82, 79, 58, "cancel")
    arrow(ax, 48, 50, 79, 30, "slot passed")
    ax.text(50, 8, "Blocking states (occupy the resource): "
            "PENDING, CONFIRMED, CHECKED_IN.   "
            "Terminal: COMPLETED, CANCELLED, NO_SHOW, EXPIRED.",
            ha="center", fontsize=10, style="italic")
    save(fig, "state-booking.png")


def activity():
    fig, ax = canvas("CampusFlow — Activity: booking process", 11, 8.5)
    steps = [
        (50, 92, "Search resources\n(type, capacity, features, slot)"),
        (50, 79, "Filter catalogue + check availability"),
        (50, 66, "Suitable resource free?"),
        (50, 53, "Submit request; validate rules\n(hours, duration, capacity, limits)"),
        (50, 39, "Conflict?"),
        (28, 24, "CONFIRMED\nnotify user"),
        (72, 24, "WAITLISTED\nnotify user"),
        (50, 10, "Cancel -> wait-list promotion"),
    ]
    for x, y, label in steps:
        if "?" in label:
            ax.add_patch(plt.Polygon(
                [(x, y + 6), (x + 17, y), (x, y - 6), (x - 17, y)],
                closed=True, fc="#fff3cd", ec=BLUE, lw=1.4))
            ax.text(x, y, label, ha="center", va="center", fontsize=9)
        else:
            box(ax, x, y, 42, 10, label, fs=9)
    for (x1, y1, _), (x2, y2, _) in zip(steps, steps[1:5]):
        arrow(ax, x1, y1 - 5, x2, y2 + 6)
    arrow(ax, 42, 35, 30, 30, "no")
    arrow(ax, 58, 35, 70, 30, "yes")
    arrow(ax, 28, 19, 44, 14)
    arrow(ax, 72, 19, 56, 14)
    ax.text(83, 66, "no -> recommendations\n(Strategy ranking)", fontsize=9,
            style="italic")
    arrow(ax, 67, 66, 78, 66)
    save(fig, "activity-booking.png")


def component():
    fig, ax = canvas("CampusFlow — Component Diagram", 13, 8)
    layers = [
        (88, "Presentation", [(28, "REST API + Web UI\napi.py"),
                              (72, "CLI\ncli.py")]),
        (68, "Application services (SOA-style)",
         [(16, "UserService"), (36, "ResourceService"),
          (56, "BookingService\n(engine)"), (76, "Analytics +\nRecommendation")]),
        (48, "Domain", [(28, "Entities + state machine\ndomain.py"),
                        (72, "Patterns: Observer, Strategy,\nFactory, Singleton")]),
        (26, "Infrastructure (replaceable components)",
         [(16, "RepositorySet\nin-memory / JSON / SQLite"),
          (44, "Calendar adapter (.ics)"),
          (68, "Notification adapters"),
          (88, "EventBus")]),
    ]
    for y, title, comps in layers:
        ax.add_patch(plt.Rectangle((3, y - 9), 94, 18, fill=False,
                                   ec=BLUE, lw=1.4))
        ax.text(5, y + 6.5, title, fontsize=10, color=BLUE,
                fontweight="bold")
        for x, label in comps:
            box(ax, x, y - 1, 22 if len(comps) < 4 else 18, 11, label,
                fc=LIGHT, fs=8.5)
    box(ax, 50, 79, 30, 7, "CampusFlowApp [Facade]", fc="#fff3cd")
    for x in (28, 72):
        arrow(ax, x, 82, 50, 80)
    for x in (16, 36, 56, 76):
        arrow(ax, 50, 75, x, 73)
    arrow(ax, 56, 62, 88, 32, "publish events", rad=0.15)
    arrow(ax, 36, 62, 16, 32, "repositories", rad=-0.1)
    ax.text(50, 6, "Dependencies point downwards only; "
            "persistence and notification channels are plug-in components.",
            ha="center", fontsize=10, style="italic")
    save(fig, "component.png")


def deployment():
    fig, ax = canvas("CampusFlow — Deployment Diagram", 12, 7.5)
    box(ax, 16, 74, 28, 20, "Student / Staff device\n\nBrowser\nCalendar app (.ics)",
        fc="white")
    ax.add_patch(plt.Rectangle((38, 18), 58, 72, fill=False, ec=BLUE, lw=1.6))
    ax.text(67, 87, "Docker host (university server / cloud VM)",
            ha="center", fontsize=11, color=BLUE, fontweight="bold")
    box(ax, 67, 70, 46, 18,
        "Container: campusflow (python:3.12-slim)\n"
        "ThreadingHTTPServer :8000\nReminderWorker thread", fc=LIGHT)
    box(ax, 52, 42, 30, 14, "Volume: campusflow-data\nSQLite file", fc=GREY)
    box(ax, 84, 42, 22, 14, "E-mail / webhook\nadapter", fc=GREY)
    arrow(ax, 30, 74, 44, 72, "HTTPS / JSON")
    arrow(ax, 58, 61, 53, 50, "repository")
    arrow(ax, 76, 61, 83, 50, "notify")
    ax.text(67, 26, "CI (GitHub Actions): compile -> 49 tests -> "
            "smoke demo -> docker build\nIaC: Dockerfile + docker-compose.yml",
            ha="center", fontsize=10, style="italic")
    save(fig, "deployment.png")


if __name__ == "__main__":
    os.makedirs(OUT, exist_ok=True)
    use_case()
    class_diagram()
    sequence()
    state()
    activity()
    component()
    deployment()
