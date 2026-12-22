"""Auto-save run deliverables into the workspace (A3).

The v0.9.44 capability evaluation showed a recurring failure mode: the agent
finished the real work (documents rendered into the managed ``generated``
directory, versioned artifacts recorded in the ArtifactStore) but the run ended
without an ``artifact_export`` call — the file existed, the user got nothing.

This module rescues those deliverables when a run reaches a terminal state:
versioned artifacts created by the run are exported, and generated files that
the run transcript explicitly references are copied.  Files already present in
the workspace are never overwritten.
"""
from __future__ import annotations

import logging
import re
import shutil
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

_DELIVERABLE_SUFFIXES = (
    ".docx", ".pptx", ".xlsx", ".xlsm", ".pdf", ".html", ".htm",
    ".csv", ".md", ".png", ".jpg", ".jpeg", ".svg", ".zip",
)
_PATH_RE = re.compile(r"(/[^\s\"'<>|]+?\.(?:docx|pptx|xlsx|xlsm|pdf|html|htm|csv|md|png|jpg|jpeg|svg|zip))")


def _resolve_dest(workspace: Any) -> Path:
    """Resolve a writable destination directory for rescued deliverables."""
    from entelechy.config import default_workspace_dir

    if workspace:
        try:
            candidate = Path(str(workspace)).expanduser().resolve()
            if candidate != Path(candidate.anchor) and candidate.is_dir():
                return candidate
        except OSError:
            pass
    return default_workspace_dir()


def _transcript_paths(store: Any, run_id: str, generated_dir: Path) -> list[Path]:
    """Collect generated-dir files explicitly referenced by this run."""
    found: dict[str, Path] = {}
    try:
        rows = store.get_transcript(run_id)
    except Exception:  # noqa: BLE001
        return []
    for row in rows or []:
        content = str(row.get("content") or "")
        if not content:
            continue
        for match in _PATH_RE.findall(content):
            path = Path(match)
            try:
                if not path.is_absolute() or not path.exists():
                    continue
                if generated_dir not in path.resolve().parents:
                    continue
            except OSError:
                continue
            found[str(path)] = path
    return list(found.values())


def autosave_deliverables(
    store: Any,
    run_id: str,
    *,
    workspace: Any = None,
    limit: int = 20,
) -> list[str]:
    """Export/copy this run's deliverables into the workspace.

    Returns the list of absolute paths that were newly written.  Existing files
    are never overwritten, so calling this on an already-exported run is a
    no-op.
    """
    exported: list[str] = []
    dest_root = _resolve_dest(workspace)
    try:
        dest_root.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        logger.warning("autosave skipped: cannot create %s (%s)", dest_root, exc)
        return exported

    # 1) versioned artifacts produced by this run
    try:
        from entelechy.artifacts.edit import export_artifact
        from entelechy.artifacts.store import ArtifactStore

        artifact_store = ArtifactStore()
        artifacts = artifact_store.list_artifacts(source_run_id=run_id, limit=limit)
    except Exception as exc:  # noqa: BLE001
        logger.debug("autosave: artifact lookup failed for %s: %s", run_id, exc)
        artifacts = []
        artifact_store = None

    for artifact in artifacts:
        name = str(artifact.get("name") or "").strip()
        artifact_id = str(artifact.get("artifact_id") or "").strip()
        if not name or not artifact_id:
            continue
        target = dest_root / name
        if target.exists():
            continue
        try:
            export_artifact(
                artifact_id,
                target_dir=str(dest_root),
                filename=name,
                overwrite=False,
                store=artifact_store,
            )
            exported.append(str(target))
        except Exception as exc:  # noqa: BLE001
            logger.debug("autosave: export failed for %s: %s", name, exc)

    # 2) generated files referenced by the transcript but never exported
    try:
        from entelechy.generated import get_generated_dir

        generated_dir = get_generated_dir().resolve()
    except Exception as exc:  # noqa: BLE001
        logger.debug("autosave: generated dir unavailable: %s", exc)
        return exported

    for source in _transcript_paths(store, run_id, generated_dir):
        if source.suffix.lower() not in _DELIVERABLE_SUFFIXES:
            continue
        target = dest_root / source.name
        if target.exists():
            continue
        try:
            shutil.copy2(source, target)
            exported.append(str(target))
        except OSError as exc:
            logger.debug("autosave: copy failed for %s: %s", source, exc)

    if exported:
        logger.info("autosave: rescued %d deliverable(s) for run %s", len(exported), run_id)
    return exported
