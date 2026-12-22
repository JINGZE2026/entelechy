"""SQLite-backed Artifact version store (W11).

`artifacts` tracks one logical deliverable; `artifact_versions` stores each
immutable version with hash, lineage, preview capabilities and validation
status.  The database defaults to the unified Entelechy DB (entelechy.db).
"""
from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from entelechy.config import get_data_paths
from entelechy.artifacts.model import (
    ArtifactNotFoundError,
    mime_for_name,
    preview_capabilities_for,
    resolve_generated_name,
    sha256_file,
    uri_for_name,
    validate_artifact_structure,
)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS artifacts (
    artifact_id TEXT PRIMARY KEY,
    title TEXT NOT NULL DEFAULT '',
    kind TEXT NOT NULL DEFAULT '',
    latest_version INTEGER NOT NULL DEFAULT 1,
    source_run_id TEXT,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    metadata_json TEXT NOT NULL DEFAULT '{}'
);
CREATE TABLE IF NOT EXISTS artifact_versions (
    artifact_id TEXT NOT NULL,
    version INTEGER NOT NULL,
    name TEXT NOT NULL,
    uri TEXT NOT NULL,
    mime TEXT NOT NULL,
    size INTEGER NOT NULL DEFAULT 0,
    content_hash TEXT NOT NULL,
    source_run_id TEXT,
    lineage_json TEXT NOT NULL DEFAULT '{}',
    preview_capabilities_json TEXT NOT NULL DEFAULT '{}',
    validation_status TEXT NOT NULL DEFAULT 'unverified',
    validation_meta_json TEXT NOT NULL DEFAULT '{}',
    created_at REAL NOT NULL,
    PRIMARY KEY (artifact_id, version)
);
CREATE INDEX IF NOT EXISTS idx_artifact_versions_name ON artifact_versions(name);
CREATE INDEX IF NOT EXISTS idx_artifacts_updated ON artifacts(updated_at DESC);
CREATE TABLE IF NOT EXISTS verification_results (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    artifact_id TEXT NOT NULL,
    version INTEGER NOT NULL,
    verifier_version TEXT NOT NULL DEFAULT '1.0',
    verdict TEXT NOT NULL,
    verified_success INTEGER NOT NULL DEFAULT 0,
    checks_json TEXT NOT NULL DEFAULT '[]',
    failure_categories_json TEXT NOT NULL DEFAULT '[]',
    summary_json TEXT NOT NULL DEFAULT '{}',
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_verifications_artifact ON verification_results(artifact_id, version, id DESC);
CREATE TABLE IF NOT EXISTS user_acceptance (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    artifact_id TEXT NOT NULL,
    version INTEGER NOT NULL,
    accepted INTEGER NOT NULL,
    accepted_by TEXT,
    note TEXT,
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_acceptance_artifact ON user_acceptance(artifact_id, version, id DESC);
"""


def _loads(raw: str | None) -> dict[str, Any]:
    if not raw:
        return {}
    try:
        value = json.loads(raw)
        return value if isinstance(value, dict) else {}
    except (ValueError, TypeError):
        return {}


class ArtifactStore:
    def __init__(self, db_path: str | Path | None = None):
        self.db_path = Path(db_path or get_data_paths().db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=30000")
        return conn

    def _init_schema(self) -> None:
        with self._lock:
            conn = self._connect()
            try:
                conn.executescript(_SCHEMA)
                conn.commit()
            finally:
                conn.close()

    # ------------------------------------------------------------------
    # Serialization
    # ------------------------------------------------------------------

    def _version_dict(self, row: sqlite3.Row) -> dict[str, Any]:
        return {
            "version": int(row["version"]),
            "name": row["name"],
            "uri": row["uri"],
            "mime": row["mime"],
            "size": int(row["size"] or 0),
            "content_hash": row["content_hash"],
            "source_run_id": row["source_run_id"],
            "lineage": _loads(row["lineage_json"]),
            "preview_capabilities": _loads(row["preview_capabilities_json"]),
            "validation_status": row["validation_status"],
            "validation_meta": _loads(row["validation_meta_json"]),
            "created_at": row["created_at"],
        }

    def _artifact_dict(
        self,
        conn: sqlite3.Connection,
        artifact_row: sqlite3.Row,
        *,
        include_versions: bool = True,
    ) -> dict[str, Any]:
        artifact_id = artifact_row["artifact_id"]
        version_rows = conn.execute(
            "SELECT * FROM artifact_versions WHERE artifact_id = ? ORDER BY version ASC",
            (artifact_id,),
        ).fetchall()
        versions = [self._version_dict(row) for row in version_rows]
        latest = next(
            (v for v in versions if v["version"] == int(artifact_row["latest_version"])),
            versions[-1] if versions else None,
        ) or {}
        latest_version = int(artifact_row["latest_version"])
        verification_row = conn.execute(
            "SELECT * FROM verification_results WHERE artifact_id = ? AND version = ? "
            "ORDER BY id DESC LIMIT 1",
            (artifact_id, latest_version),
        ).fetchone()
        acceptance_row = conn.execute(
            "SELECT * FROM user_acceptance WHERE artifact_id = ? AND version = ? "
            "ORDER BY id DESC LIMIT 1",
            (artifact_id, latest_version),
        ).fetchone()
        verification = None
        if verification_row is not None:
            verification = {
                "id": verification_row["id"],
                "version": int(verification_row["version"]),
                "verifier_version": verification_row["verifier_version"],
                "verdict": verification_row["verdict"],
                "verified_success": bool(verification_row["verified_success"]),
                "checks": json.loads(verification_row["checks_json"] or "[]"),
                "failure_categories": json.loads(verification_row["failure_categories_json"] or "[]"),
                "summary": _loads(verification_row["summary_json"]),
                "created_at": verification_row["created_at"],
            }
        acceptance = None
        if acceptance_row is not None:
            acceptance = {
                "id": acceptance_row["id"],
                "version": int(acceptance_row["version"]),
                "accepted": bool(acceptance_row["accepted"]),
                "accepted_by": acceptance_row["accepted_by"],
                "note": acceptance_row["note"],
                "created_at": acceptance_row["created_at"],
            }
        data: dict[str, Any] = {
            "artifact_id": artifact_id,
            "title": artifact_row["title"],
            "kind": artifact_row["kind"],
            "latest_version": latest_version,
            "source_run_id": artifact_row["source_run_id"],
            "created_at": artifact_row["created_at"],
            "updated_at": artifact_row["updated_at"],
            "metadata": _loads(artifact_row["metadata_json"]),
            "version": latest,
            # verified_success and user_ accepted are deliberately separate:
            # the former comes only from the independent verifier, the latter
            # only from an explicit user acceptance record.
            "verification": verification,
            "verified_success": bool(verification and verification["verified_success"]),
            "acceptance": acceptance,
            "user_accepted": bool(acceptance["accepted"]) if acceptance is not None else None,
        }
        # Top-level aliases make consumer code simple while keeping `version`.
        for key in (
            "name", "uri", "mime", "size", "content_hash", "lineage",
            "preview_capabilities", "validation_status", "validation_meta",
        ):
            data[key] = latest.get(key)
        if include_versions:
            data["versions"] = versions
        return data

    # ------------------------------------------------------------------
    # Writes
    # ------------------------------------------------------------------

    def _insert_version(
        self,
        conn: sqlite3.Connection,
        artifact_id: str,
        version: int,
        name: str,
        *,
        source_run_id: str | None,
        lineage: dict[str, Any] | None,
    ) -> None:
        path = resolve_generated_name(name)
        validation_status, validation_meta = validate_artifact_structure(path)
        now = time.time()
        conn.execute(
            """
            INSERT INTO artifact_versions (
                artifact_id, version, name, uri, mime, size, content_hash,
                source_run_id, lineage_json, preview_capabilities_json,
                validation_status, validation_meta_json, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                artifact_id,
                version,
                name,
                uri_for_name(name),
                mime_for_name(name),
                path.stat().st_size,
                sha256_file(path),
                source_run_id,
                json.dumps(lineage or {}, ensure_ascii=False),
                json.dumps(preview_capabilities_for(name), ensure_ascii=False),
                validation_status,
                json.dumps(validation_meta, ensure_ascii=False),
                now,
            ),
        )

    def create_artifact(
        self,
        *,
        title: str,
        name: str,
        kind: str | None = None,
        source_run_id: str | None = None,
        lineage: dict[str, Any] | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        path = resolve_generated_name(name)
        artifact_id = f"art_{uuid.uuid4().hex[:16]}"
        now = time.time()
        kind_value = kind or (path.suffix.lower().lstrip(".") or "file")
        lineage_value = {
            "parent_version": None,
            "operation": "create",
            "source_run_id": source_run_id,
            **(lineage or {}),
        }
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO artifacts (
                        artifact_id, title, kind, latest_version, source_run_id,
                        created_at, updated_at, metadata_json
                    ) VALUES (?, ?, ?, 1, ?, ?, ?, ?)
                    """,
                    (
                        artifact_id,
                        title or path.stem,
                        kind_value,
                        source_run_id,
                        now,
                        now,
                        json.dumps(metadata or {}, ensure_ascii=False),
                    ),
                )
                self._insert_version(
                    conn,
                    artifact_id,
                    1,
                    name,
                    source_run_id=source_run_id,
                    lineage=lineage_value,
                )
                conn.commit()
            finally:
                conn.close()
        return self.get_artifact(artifact_id)

    def add_version(
        self,
        artifact_id: str,
        *,
        name: str,
        source_run_id: str | None = None,
        lineage: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        path = resolve_generated_name(name)
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    "SELECT * FROM artifacts WHERE artifact_id = ?", (artifact_id,)
                ).fetchone()
                if row is None:
                    raise ArtifactNotFoundError(artifact_id)
                new_version = int(row["latest_version"]) + 1
                lineage_value = {
                    "parent_version": int(row["latest_version"]),
                    "source_run_id": source_run_id or row["source_run_id"],
                    "operation": "edit",
                    **(lineage or {}),
                }
                self._insert_version(
                    conn,
                    artifact_id,
                    new_version,
                    name,
                    source_run_id=source_run_id or row["source_run_id"],
                    lineage=lineage_value,
                )
                conn.execute(
                    "UPDATE artifacts SET latest_version = ?, updated_at = ?, "
                    "source_run_id = COALESCE(?, source_run_id) WHERE artifact_id = ?",
                    (new_version, time.time(), source_run_id, artifact_id),
                )
                conn.commit()
            finally:
                conn.close()
        return self.get_artifact(artifact_id)

    # ------------------------------------------------------------------
    # Reads
    # ------------------------------------------------------------------

    def get_artifact(self, artifact_id: str, *, include_versions: bool = True) -> dict[str, Any]:
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT * FROM artifacts WHERE artifact_id = ?", (artifact_id,)
            ).fetchone()
            if row is None:
                raise ArtifactNotFoundError(artifact_id)
            return self._artifact_dict(conn, row, include_versions=include_versions)
        finally:
            conn.close()

    def get_version(self, artifact_id: str, version: int) -> dict[str, Any]:
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT * FROM artifact_versions WHERE artifact_id = ? AND version = ?",
                (artifact_id, int(version)),
            ).fetchone()
            if row is None:
                raise ArtifactNotFoundError(f"{artifact_id}@v{version}")
            return self._version_dict(row)
        finally:
            conn.close()

    def list_artifacts(
        self,
        *,
        limit: int = 50,
        source_run_id: str | None = None,
        include_versions: bool = False,
    ) -> list[dict[str, Any]]:
        conn = self._connect()
        try:
            if source_run_id:
                rows = conn.execute(
                    "SELECT * FROM artifacts WHERE source_run_id = ? ORDER BY updated_at DESC LIMIT ?",
                    (source_run_id, max(1, int(limit))),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM artifacts ORDER BY updated_at DESC LIMIT ?",
                    (max(1, int(limit)),),
                ).fetchall()
            return [self._artifact_dict(conn, row, include_versions=include_versions) for row in rows]
        finally:
            conn.close()

    def find_by_name(self, name: str) -> dict[str, Any] | None:
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT artifact_id FROM artifact_versions WHERE name = ? ORDER BY created_at DESC LIMIT 1",
                (name,),
            ).fetchone()
            if row is None:
                return None
            artifact_row = conn.execute(
                "SELECT * FROM artifacts WHERE artifact_id = ?", (row["artifact_id"],)
            ).fetchone()
            if artifact_row is None:
                return None
            return self._artifact_dict(conn, artifact_row, include_versions=True)
        finally:
            conn.close()

    def adopt_generated_file(
        self,
        name: str,
        *,
        source_run_id: str | None = None,
        title: str | None = None,
    ) -> dict[str, Any]:
        """Register an existing generated file as an artifact (idempotent by name)."""
        path = resolve_generated_name(name)
        existing = self.find_by_name(name)
        if existing is not None:
            return existing
        return self.create_artifact(
            title=title or path.stem,
            name=name,
            kind=path.suffix.lower().lstrip(".") or "file",
            source_run_id=source_run_id,
            lineage={"operation": "adopt", "template": None, "source_run_id": source_run_id},
        )

    # ------------------------------------------------------------------
    # Verification results and explicit user acceptance (W12)
    # ------------------------------------------------------------------

    def record_verification(
        self,
        artifact_id: str,
        result: dict[str, Any],
        *,
        version: int | None = None,
    ) -> dict[str, Any]:
        artifact = self.get_artifact(artifact_id, include_versions=False)
        target_version = int(version if version is not None else artifact["latest_version"])
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute(
                    """
                    INSERT INTO verification_results (
                        artifact_id, version, verifier_version, verdict,
                        verified_success, checks_json, failure_categories_json,
                        summary_json, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        artifact_id,
                        target_version,
                        str(result.get("verifier_version") or "1.0"),
                        str(result.get("verdict") or "fail"),
                        1 if result.get("verified_success") else 0,
                        json.dumps(result.get("checks") or [], ensure_ascii=False),
                        json.dumps(result.get("failure_categories") or [], ensure_ascii=False),
                        json.dumps(result.get("summary") or {}, ensure_ascii=False),
                        time.time(),
                    ),
                )
                record_id = int(cur.lastrowid)
                conn.commit()
            finally:
                conn.close()
        return {
            "id": record_id,
            "artifact_id": artifact_id,
            "version": target_version,
            **result,
        }

    def get_verification(self, artifact_id: str, *, version: int | None = None) -> dict[str, Any] | None:
        artifact = self.get_artifact(artifact_id, include_versions=False)
        target_version = int(version if version is not None else artifact["latest_version"])
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT * FROM verification_results WHERE artifact_id = ? AND version = ? "
                "ORDER BY id DESC LIMIT 1",
                (artifact_id, target_version),
            ).fetchone()
        finally:
            conn.close()
        if row is None:
            return None
        return {
            "id": row["id"],
            "artifact_id": artifact_id,
            "version": int(row["version"]),
            "verifier_version": row["verifier_version"],
            "verdict": row["verdict"],
            "verified_success": bool(row["verified_success"]),
            "checks": json.loads(row["checks_json"] or "[]"),
            "failure_categories": json.loads(row["failure_categories_json"] or "[]"),
            "summary": _loads(row["summary_json"]),
            "created_at": row["created_at"],
        }

    def record_user_acceptance(
        self,
        artifact_id: str,
        *,
        accepted: bool,
        accepted_by: str | None = "local-user",
        note: str | None = None,
        version: int | None = None,
    ) -> dict[str, Any]:
        artifact = self.get_artifact(artifact_id, include_versions=False)
        target_version = int(version if version is not None else artifact["latest_version"])
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute(
                    "INSERT INTO user_acceptance (artifact_id, version, accepted, accepted_by, note, created_at) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (artifact_id, target_version, 1 if accepted else 0, accepted_by, note, time.time()),
                )
                record_id = int(cur.lastrowid)
                conn.commit()
            finally:
                conn.close()
        return {
            "id": record_id,
            "artifact_id": artifact_id,
            "version": target_version,
            "accepted": bool(accepted),
            "accepted_by": accepted_by,
            "note": note,
        }

    def get_acceptance(self, artifact_id: str, *, version: int | None = None) -> dict[str, Any] | None:
        artifact = self.get_artifact(artifact_id, include_versions=False)
        target_version = int(version if version is not None else artifact["latest_version"])
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT * FROM user_acceptance WHERE artifact_id = ? AND version = ? "
                "ORDER BY id DESC LIMIT 1",
                (artifact_id, target_version),
            ).fetchone()
        finally:
            conn.close()
        if row is None:
            return None
        return {
            "id": row["id"],
            "artifact_id": artifact_id,
            "version": int(row["version"]),
            "accepted": bool(row["accepted"]),
            "accepted_by": row["accepted_by"],
            "note": row["note"],
            "created_at": row["created_at"],
        }
