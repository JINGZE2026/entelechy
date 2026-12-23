"""Model-callable W11/W12 artifact tools: generate, edit, verify, export, handoff.

These wrap the existing ArtifactStore / generate / edit / independent verifier
pipeline so the agent can drive versioned deliverables and receive a structured
``verified_success`` signal instead of relying on free-form text claims.
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)


def _store():
    from entelechy.artifacts.store import ArtifactStore

    return ArtifactStore()


def _error(exc: Exception) -> dict[str, Any]:
    return {
        "success": False,
        "error": getattr(exc, "message", str(exc)),
        "code": getattr(exc, "code", "artifact_error"),
    }


def _run_id(context: dict[str, Any] | None) -> str | None:
    value = (context or {}).get("run_id")
    return str(value) if value else None


async def artifact_list(limit: int = 20, context: dict[str, Any] | None = None) -> dict[str, Any]:
    """List recent versioned deliverables with verification/acceptance state."""
    try:
        items = _store().list_artifacts(limit=max(1, min(100, int(limit or 20))))
    except Exception as exc:  # noqa: BLE001
        return _error(exc)
    compact = [
        {
            "artifact_id": item.get("artifact_id"),
            "title": item.get("title"),
            "kind": item.get("kind"),
            "latest_version": item.get("latest_version"),
            "name": item.get("name"),
            "uri": item.get("uri"),
            "verified_success": item.get("verified_success"),
            "user_accepted": item.get("user_accepted"),
            "source_run_id": item.get("source_run_id"),
        }
        for item in items
    ]
    return {"success": True, "artifacts": compact, "count": len(compact)}


def _auto_spec(
    filename: str, context: dict[str, Any] | None
) -> tuple[dict[str, Any], list[str]]:
    """B1: derive verifier spec from the user's task text, if available.

    Only office deliverables (docx/pptx/xlsx) get auto constraints/numbers —
    web pages are verified by the browser preflight instead.  Returns empty
    values when the context carries no task text or nothing was derivable.
    """
    task_text = str((context or {}).get("task_text") or "")
    kind = filename.rsplit(".", 1)[-1].lower() if "." in str(filename) else ""
    if not task_text or kind not in {"docx", "pptx", "xlsx"}:
        return {}, []
    try:
        from entelechy.core.deliverable_spec import (
            derive_constraints,
            derive_expected_numbers,
        )

        return derive_constraints(task_text, kind), derive_expected_numbers(task_text)
    except Exception:  # noqa: BLE001
        logger.debug("auto verification spec derivation failed", exc_info=True)
        return {}, []


async def artifact_verify(
    artifact_id: str = "",
    expected_citations: list[str] | None = None,
    expected_numbers: list[Any] | None = None,
    source_text: str | None = None,
    strict_numbers: bool = False,
    constraints: dict[str, Any] | None = None,
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Run the independent verifier and persist the recorded verification."""
    from entelechy.artifacts.verifier import verify_artifact_file

    try:
        store = _store()
        artifact = store.get_artifact(str(artifact_id or ""))
        lineage = artifact.get("lineage") or {}
        citations = expected_citations
        if citations is None:
            citations = lineage.get("citations") or None
        auto_constraints, auto_numbers = _auto_spec(str(artifact.get("name") or ""), context)
        from entelechy.core.deliverable_spec import merge_constraints, merge_numbers

        result = verify_artifact_file(
            artifact["name"],
            constraints=merge_constraints(
                constraints if isinstance(constraints, dict) else {}, auto_constraints
            ),
            expected_citations=citations,
            expected_numbers=merge_numbers(expected_numbers, auto_numbers),
            source_text=source_text,
            strict_numbers=bool(strict_numbers),
        )
        recorded = store.record_verification(
            artifact["artifact_id"], result, version=artifact["latest_version"]
        )
    except Exception as exc:  # noqa: BLE001
        return _error(exc)
    return {
        "success": True,
        "artifact_id": artifact["artifact_id"],
        "version": artifact["latest_version"],
        "name": artifact["name"],
        "verifier_version": result.get("verifier_version"),
        "verdict": result.get("verdict"),
        "verified_success": bool(result.get("verified_success")),
        "verified_success_recorded": bool(recorded.get("verified_success")),
        "checks": result.get("checks") or [],
        "failure_categories": result.get("failure_categories") or [],
        "summary": result.get("summary") or {},
    }


async def artifact_generate(
    kind: str = "",
    spec: dict[str, Any] | None = None,
    template: str | None = None,
    source_files: list[str] | None = None,
    filename: str | None = None,
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Generate a versioned DOCX/PPTX artifact from structured spec + template."""
    from entelechy.artifacts.generate import generate_artifact

    try:
        artifact = generate_artifact(
            str(kind or ""),
            dict(spec or {}),
            template=template,
            store=_store(),
            source_run_id=_run_id(context),
            source_files=list(source_files or []),
            filename=filename,
        )
    except Exception as exc:  # noqa: BLE001
        return _error(exc)
    return {"success": True, **artifact}


async def artifact_edit(
    artifact_id: str = "",
    operation: str | None = None,
    paragraph_index: int | None = None,
    find: str | None = None,
    replace: str | None = None,
    text: str | None = None,
    slide_index: int | None = None,
    shape_index: int | None = None,
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Apply a partial DOCX/PPTX edit; always produces a new immutable version."""
    from entelechy.artifacts.edit import edit_artifact

    payload: dict[str, Any] = {}
    for key, value in (
        ("operation", operation),
        ("paragraph_index", paragraph_index),
        ("find", find),
        ("replace", replace),
        ("text", text),
        ("slide_index", slide_index),
        ("shape_index", shape_index),
    ):
        if value is not None:
            payload[key] = value
    if _run_id(context):
        payload["source_run_id"] = _run_id(context)
    try:
        updated = edit_artifact(str(artifact_id or ""), payload, store=_store())
    except Exception as exc:  # noqa: BLE001
        return _error(exc)
    return {"success": True, **updated}


async def artifact_verify(
    artifact_id: str = "",
    expected_citations: list[str] | None = None,
    expected_numbers: list[Any] | None = None,
    source_text: str | None = None,
    strict_numbers: bool = False,
    constraints: dict[str, Any] | None = None,
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Run the independent verifier and persist the recorded verification."""
    from entelechy.artifacts.verifier import verify_artifact_file

    try:
        store = _store()
        artifact = store.get_artifact(str(artifact_id or ""))
        lineage = artifact.get("lineage") or {}
        citations = expected_citations
        if citations is None:
            citations = lineage.get("citations") or None
        result = verify_artifact_file(
            artifact["name"],
            constraints=constraints if isinstance(constraints, dict) else {},
            expected_citations=citations,
            expected_numbers=expected_numbers,
            source_text=source_text,
            strict_numbers=bool(strict_numbers),
        )
        recorded = store.record_verification(
            artifact["artifact_id"], result, version=artifact["latest_version"]
        )
    except Exception as exc:  # noqa: BLE001
        return _error(exc)
    return {
        "success": True,
        "artifact_id": artifact["artifact_id"],
        "version": artifact["latest_version"],
        "name": artifact["name"],
        "verifier_version": result.get("verifier_version"),
        "verdict": result.get("verdict"),
        "verified_success": bool(result.get("verified_success")),
        "verified_success_recorded": bool(recorded.get("verified_success")),
        "checks": result.get("checks") or [],
        "failure_categories": result.get("failure_categories") or [],
        "summary": result.get("summary") or {},
    }


def _workspace_root(context: dict[str, Any] | None) -> Path | None:
    raw = (context or {}).get("workspace")
    if not raw:
        return None
    try:
        return Path(str(raw)).expanduser().resolve()
    except OSError:
        return None


async def artifact_export(
    artifact_id: str = "",
    filename: str | None = None,
    overwrite: bool = False,
    target_dir: str | None = None,
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Export the current artifact version to a file inside the workspace."""
    from entelechy.artifacts.edit import export_artifact

    from entelechy.config import default_workspace_dir

    workspace = _workspace_root(context)
    unusable_workspace = workspace is None or workspace == Path(workspace.anchor)
    if unusable_workspace:
        # No real workspace (e.g. legacy workspace="/" under launchd): export
        # into the app-managed default folder instead of rejecting with
        # invalid_target_dir for every retry.
        dest_dir = default_workspace_dir()
        target_dir = None
    else:
        dest_dir = workspace
        if target_dir:
            candidate = Path(str(target_dir)).expanduser()
            if not candidate.is_absolute() and workspace is not None:
                candidate = workspace / candidate
            try:
                resolved = candidate.resolve()
            except OSError as exc:
                return {"success": False, "error": f"非法导出目录: {exc}", "code": "invalid_target_dir"}
            if resolved == Path(resolved.anchor):
                resolved = default_workspace_dir()
            if workspace is not None and resolved != workspace and workspace not in resolved.parents:
                return {
                    "success": False,
                    "error": "导出目录必须在当前工作区内",
                    "code": "invalid_target_dir",
                }
            dest_dir = resolved
    try:
        result = export_artifact(
            str(artifact_id or ""),
            target_dir=str(dest_dir) if dest_dir is not None else None,
            filename=filename,
            overwrite=bool(overwrite),
            store=_store(),
        )
    except Exception as exc:  # noqa: BLE001
        err = _error(exc)
        if err.get("code") == "conflict":
            err["hint"] = (
                "目标文件已存在：如需覆盖请重新调用 artifact_export 并传 overwrite=true；"
                "否则换一个 filename。不要改用 shell cp，也不要用 /workspace/... 路径去读取验证。"
            )
        return err
    payload = {"success": True, **result}
    payload["path_note"] = (
        "path 是导出文件的真实绝对路径；回复用户请原样引用（或相对工作区的文件名），"
        "不要改写为 /workspace/... 等虚拟路径。导出已返回路径与 hash，无需再用 shell/read_file 验证。"
    )
    return payload


async def artifact_handoff(
    artifact_id: str = "",
    dry_run: bool = False,
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Hand a complex edit off to the OS default external editor."""
    from entelechy.artifacts.edit import handoff_artifact

    try:
        result = handoff_artifact(str(artifact_id or ""), dry_run=bool(dry_run), store=_store())
    except Exception as exc:  # noqa: BLE001
        return _error(exc)
    return {"success": bool(result.get("ok")), **result}


def attach_office_verification(
    result: dict[str, Any],
    *,
    context: dict[str, Any] | None = None,
    constraints: dict[str, Any] | None = None,
    expected_citations: list[str] | None = None,
    expected_numbers: list[Any] | None = None,
    source_text: str | None = None,
    strict_numbers: bool = False,
) -> dict[str, Any]:
    """Adopt a legacy make_* output into ArtifactStore and run the W12 verifier.

    The generated file keeps its legacy link fields, while ``artifact_id``,
    ``verification`` and ``verified_success`` make runtime validation explicit
    instead of relying on the generator's own success flag.
    """
    if not isinstance(result, dict) or not result.get("success") or not result.get("filename"):
        return result
    filename = str(result["filename"])
    try:
        from entelechy.artifacts.model import sha256_file
        from entelechy.artifacts.verifier import verify_artifact_file

        store = _store()
        artifact = store.find_by_name(filename)
        if artifact is None:
            artifact = store.adopt_generated_file(filename, source_run_id=_run_id(context))
        else:
            latest = store.get_version(artifact["artifact_id"], int(artifact["latest_version"]))
            from entelechy.artifacts.model import resolve_generated_name

            current_hash = sha256_file(resolve_generated_name(filename))
            if latest.get("content_hash") != current_hash:
                artifact = store.add_version(
                    artifact["artifact_id"],
                    name=filename,
                    source_run_id=_run_id(context),
                    lineage={"operation": "regenerate"},
                )
        from entelechy.core.deliverable_spec import merge_constraints, merge_numbers

        auto_constraints, auto_numbers = _auto_spec(filename, context)
        merged_constraints = merge_constraints(
            constraints if isinstance(constraints, dict) else {}, auto_constraints
        )
        merged_numbers = merge_numbers(expected_numbers, auto_numbers)
        verification = verify_artifact_file(
            filename,
            constraints=merged_constraints,
            expected_citations=expected_citations,
            expected_numbers=merged_numbers,
            source_text=source_text,
            strict_numbers=bool(strict_numbers),
        )
        recorded = store.record_verification(
            artifact["artifact_id"], verification, version=artifact["latest_version"]
        )
        enriched = dict(result)
        enriched.update({
            "artifact_id": artifact["artifact_id"],
            "artifact_version": artifact["latest_version"],
            "verified_success": bool(verification.get("verified_success")),
            "verification": {
                "verifier_version": verification.get("verifier_version"),
                "verdict": verification.get("verdict"),
                "verified_success": bool(verification.get("verified_success")),
                "checks": verification.get("checks") or [],
                "failure_categories": verification.get("failure_categories") or [],
                "applied_constraints": merged_constraints,
                "applied_expected_numbers": merged_numbers or [],
            },
            "verification_record_id": recorded.get("id"),
        })
        if not verification.get("verified_success"):
            categories = ", ".join(verification.get("failure_categories") or []) or "verification_failed"
            if verification.get("verdict") == "warning":
                # 非阻塞校验提示：产物已可用，不应诱导模型反复重试并重复触发授权。
                enriched["warning"] = f"校验提示（非阻塞，可直接交付，无需重复生成）：{categories}。"
            else:
                enriched["warning"] = f"独立验证未通过（{categories}）；请修正后重试或调用 artifact_verify 核查。"
        return enriched
    except Exception as exc:  # noqa: BLE001
        logger.warning("office runtime verification failed for %s: %s", filename, exc)
        enriched = dict(result)
        enriched["verified_success"] = False
        enriched["verification_error"] = f"{type(exc).__name__}: {exc}"
        return enriched
