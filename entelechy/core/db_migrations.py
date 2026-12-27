"""Explicit, namespaced SQLite schema versioning shared by the stores.

Each store owns a namespace in ``entelechy_schema_migrations``. Migrations are
ordered, idempotent callables; the recorded version advances only after a
migration succeeds, so a crash mid-migration leaves the previous version and
the next startup retries. Because SQLite DDL is not fully transactional in
Python's sqlite3 module, every migration must be idempotent (IF NOT EXISTS /
guarded ALTER).

RunStore keeps its historical ``run_store_meta`` mechanism; new stores and
schema changes should use this framework.
"""
from __future__ import annotations

import sqlite3
import time
from typing import Callable

Migration = Callable[[sqlite3.Connection], None]

_META_TABLE = "entelechy_schema_migrations"


def _ensure_meta(conn: sqlite3.Connection) -> None:
    conn.execute(
        f"CREATE TABLE IF NOT EXISTS {_META_TABLE} ("
        "namespace TEXT PRIMARY KEY, version INTEGER NOT NULL, updated_at REAL NOT NULL)"
    )


def schema_version(conn: sqlite3.Connection, namespace: str) -> int:
    _ensure_meta(conn)
    row = conn.execute(
        f"SELECT version FROM {_META_TABLE} WHERE namespace = ?", (namespace,)
    ).fetchone()
    return int(row[0]) if row else 0


def apply_migrations(
    conn: sqlite3.Connection, namespace: str, migrations: list[Migration]
) -> int:
    """Apply every migration newer than the recorded version; return the version."""
    _ensure_meta(conn)
    current = schema_version(conn, namespace)
    target = len(migrations)
    for index in range(current, target):
        migrations[index](conn)
        conn.execute(
            f"INSERT INTO {_META_TABLE}(namespace, version, updated_at) VALUES (?, ?, ?) "
            "ON CONFLICT(namespace) DO UPDATE SET version = excluded.version, "
            "updated_at = excluded.updated_at",
            (namespace, index + 1, time.time()),
        )
        conn.commit()
    return target
