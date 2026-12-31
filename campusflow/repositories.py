"""Infrastructure layer: persistence behind Repository interfaces.

Repository pattern
------------------
Application services depend only on the abstract ``Repository`` interface,
never on a storage technology. Three interchangeable implementations are
provided -- in-memory (tests/demo), JSON file and SQLite -- demonstrating
that persistence is a replaceable component (CBSE/reuse), not the focus
of the system. Swapping one for another requires no service changes;
the integration tests prove this by running the same scenario against
all three.
"""
from __future__ import annotations

import json
import sqlite3
import threading
from abc import ABC, abstractmethod
from pathlib import Path

from .domain import Booking, NotFoundError, Resource, User
from .patterns import ResourceFactory, UserFactory


class Repository(ABC):
    """Generic repository interface (add/get/list/remove)."""

    @abstractmethod
    def add(self, entity) -> None: ...

    @abstractmethod
    def get(self, entity_id: str): ...

    @abstractmethod
    def list_all(self) -> list: ...

    @abstractmethod
    def remove(self, entity_id: str) -> None: ...

    def find(self, predicate) -> list:
        return [e for e in self.list_all() if predicate(e)]


class InMemoryRepository(Repository):
    """Dictionary-backed repository; thread-safe via a re-entrant lock."""

    def __init__(self) -> None:
        self._items: dict[str, object] = {}
        self._lock = threading.RLock()

    def add(self, entity) -> None:
        with self._lock:
            self._items[entity.id] = entity

    def get(self, entity_id: str):
        with self._lock:
            try:
                return self._items[entity_id]
            except KeyError:
                raise NotFoundError(f"No entity with id {entity_id}") from None

    def list_all(self) -> list:
        with self._lock:
            return list(self._items.values())

    def remove(self, entity_id: str) -> None:
        with self._lock:
            if entity_id not in self._items:
                raise NotFoundError(f"No entity with id {entity_id}")
            del self._items[entity_id]


# --------------------------------------------------------------------------- #
# (De)serialisation helpers -- entities <-> plain dicts
# --------------------------------------------------------------------------- #
def user_from_dict(data: dict) -> User:
    return UserFactory.create(
        data["role"], data["name"], data["email"], id=data["id"],
        matricola=data.get("matricola", ""),
        department=data.get("department", ""),
    )


def resource_from_dict(data: dict) -> Resource:
    resource = ResourceFactory.create(
        data["type"], data["name"], data["building"], data["capacity"],
        features=data.get("features", []), id=data["id"],
        quiet=data.get("quiet", False), asset_tag=data.get("asset_tag", ""),
    )
    from .domain import MaintenanceWindow
    resource.maintenance = [
        MaintenanceWindow.from_dict(w) for w in data.get("maintenance", [])
    ]
    return resource


_SERIALISERS = {
    "users": (lambda u: u.to_dict(), user_from_dict),
    "resources": (lambda r: r.to_dict(), resource_from_dict),
    "bookings": (lambda b: b.to_dict(), Booking.from_dict),
}


class JsonRepository(Repository):
    """Repository persisted to a single JSON file (one collection)."""

    def __init__(self, path: str | Path, collection: str) -> None:
        self._path = Path(path)
        self._collection = collection
        self._to_dict, self._from_dict = _SERIALISERS[collection]
        self._lock = threading.RLock()
        self._items: dict[str, object] = {}
        self._load()

    def _load(self) -> None:
        if self._path.exists():
            data = json.loads(self._path.read_text(encoding="utf-8") or "{}")
            for raw in data.get(self._collection, []):
                entity = self._from_dict(raw)
                self._items[entity.id] = entity

    def _save(self) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        data = {}
        if self._path.exists():
            data = json.loads(self._path.read_text(encoding="utf-8") or "{}")
        data[self._collection] = [self._to_dict(e) for e in self._items.values()]
        self._path.write_text(json.dumps(data, indent=2), encoding="utf-8")

    def add(self, entity) -> None:
        with self._lock:
            self._items[entity.id] = entity
            self._save()

    def get(self, entity_id: str):
        with self._lock:
            if entity_id not in self._items:
                raise NotFoundError(f"No entity with id {entity_id}")
            return self._items[entity_id]

    def list_all(self) -> list:
        with self._lock:
            return list(self._items.values())

    def remove(self, entity_id: str) -> None:
        with self._lock:
            if entity_id not in self._items:
                raise NotFoundError(f"No entity with id {entity_id}")
            del self._items[entity_id]
            self._save()


class SqliteRepository(Repository):
    """Repository persisted to SQLite (one table per collection).

    Entities are stored as JSON documents keyed by id. This is a
    deliberate design choice for this project: the course focus is
    complex architecture, "no focus on DB", so the schema stays trivial
    while the repository boundary remains fully honoured.
    """

    def __init__(self, path: str | Path, collection: str) -> None:
        self._collection = collection
        self._to_dict, self._from_dict = _SERIALISERS[collection]
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(path), check_same_thread=False)
        self._conn.execute(
            f"CREATE TABLE IF NOT EXISTS {collection} "
            "(id TEXT PRIMARY KEY, document TEXT NOT NULL)"
        )
        self._conn.commit()

    def add(self, entity) -> None:
        with self._lock:
            self._conn.execute(
                f"INSERT OR REPLACE INTO {self._collection} (id, document) "
                "VALUES (?, ?)",
                (entity.id, json.dumps(self._to_dict(entity))),
            )
            self._conn.commit()

    def get(self, entity_id: str):
        with self._lock:
            row = self._conn.execute(
                f"SELECT document FROM {self._collection} WHERE id = ?",
                (entity_id,),
            ).fetchone()
            if row is None:
                raise NotFoundError(f"No entity with id {entity_id}")
            return self._from_dict(json.loads(row[0]))

    def list_all(self) -> list:
        with self._lock:
            rows = self._conn.execute(
                f"SELECT document FROM {self._collection}"
            ).fetchall()
            return [self._from_dict(json.loads(r[0])) for r in rows]

    def remove(self, entity_id: str) -> None:
        with self._lock:
            cursor = self._conn.execute(
                f"DELETE FROM {self._collection} WHERE id = ?", (entity_id,)
            )
            self._conn.commit()
            if cursor.rowcount == 0:
                raise NotFoundError(f"No entity with id {entity_id}")


class RepositorySet:
    """Bundle of the three repositories the application needs.

    Constructed through factory class-methods so the composition root
    (``app.build_app``) chooses the persistence technology in one line.
    """

    def __init__(self, users: Repository, resources: Repository,
                 bookings: Repository) -> None:
        self.users = users
        self.resources = resources
        self.bookings = bookings

    @classmethod
    def in_memory(cls) -> "RepositorySet":
        return cls(InMemoryRepository(), InMemoryRepository(),
                   InMemoryRepository())

    @classmethod
    def json_file(cls, path: str | Path) -> "RepositorySet":
        return cls(JsonRepository(path, "users"),
                   JsonRepository(path, "resources"),
                   JsonRepository(path, "bookings"))

    @classmethod
    def sqlite(cls, path: str | Path) -> "RepositorySet":
        return cls(SqliteRepository(path, "users"),
                   SqliteRepository(path, "resources"),
                   SqliteRepository(path, "bookings"))
