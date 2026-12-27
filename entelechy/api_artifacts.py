"""Artifact HTTP routes extracted from the FastAPI app factory."""
from __future__ import annotations

import asyncio
import json
import logging
import re
from typing import Any, Callable

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse

from entelechy.artifacts import ArtifactPreviewError, build_artifact_preview

logger = logging.getLogger(__name__)


def _artifact_error(exc: Exception) -> JSONResponse:
    return JSONResponse(
        status_code=getattr(exc, "status", 400),
        content={
            "error": getattr(exc, "message", str(exc)),
            "code": getattr(exc, "code", "artifact_error"),
        },
    )


async def read_json_body(request: Request, *, required: bool = False) -> dict[str, Any]:
    try:
        data = await request.json()
    except Exception:
        if required:
            raise HTTPException(status_code=400, detail="JSON body is required")
        return {}
    if not isinstance(data, dict):
        raise HTTPException(status_code=400, detail="JSON object body is required")
    return data


def register_artifact_routes(
    app: FastAPI,
    *,
    get_artifact_store: Callable[[], Any],
    is_loopback_client: Callable[[Request], bool],
) -> None:
    """Attach artifact preview/CRUD/edit/verify routes to ``app``."""

    @app.get("/artifacts/preview")
    async def artifact_preview(name: str):
        """Return a renderable preview manifest for a generated artifact."""
        try:
            return await asyncio.to_thread(build_artifact_preview, name)
        except ArtifactPreviewError as exc:
            return JSONResponse(
                status_code=exc.status,
                content={"error": exc.message, "code": exc.code},
            )
        except Exception as exc:  # pragma: no cover - 防御性兜底
            logger.warning("artifact preview failed for %s: %s", name, exc)
            return JSONResponse(
                status_code=500,
                content={"error": "预览生成失败，请下载查看", "code": "preview_error"},
            )

    @app.get("/artifacts/templates")
    async def artifact_templates(kind: str | None = None):
        """List built-in DOCX / PPTX templates (W11)."""
        from entelechy.artifacts.templates import list_templates

        templates = list_templates(kind)
        return {"templates": templates, "count": len(templates)}

    @app.get("/artifacts/environment")
    async def artifact_environment():
        """Report LibreOffice / QuickLook availability for office preview (W12)."""
        from entelechy.artifacts.preview import get_preview_environment

        return get_preview_environment()

    @app.get("/artifacts")
    async def artifact_list(limit: int = 50, source_run_id: str | None = None):
        """List artifact deliverables ordered by most recently updated."""
        from entelechy.artifacts.model import ArtifactError

        try:
            store = get_artifact_store()
            items = store.list_artifacts(
                limit=max(1, min(200, int(limit or 50))),
                source_run_id=source_run_id,
            )
        except ArtifactError as exc:
            return _artifact_error(exc)
        return {"artifacts": items, "count": len(items)}

    @app.post("/artifacts/generate")
    async def artifact_generate(request: Request):
        """Generate a versioned DOCX/PPTX artifact from structured spec + template."""
        if not is_loopback_client(request):
            raise HTTPException(status_code=403, detail="artifact generation requires a local client")
        from entelechy.artifacts.generate import generate_artifact
        from entelechy.artifacts.model import ArtifactError

        data = await read_json_body(request, required=True)
        kind = str(data.get("kind") or "").strip().lower()
        nested = data.get("spec")
        meta_keys = {"kind", "template", "source_run_id", "source_files", "filename", "spec"}
        spec = nested if isinstance(nested, dict) else {k: v for k, v in data.items() if k not in meta_keys}
        try:
            artifact = await asyncio.to_thread(
                generate_artifact,
                kind,
                spec,
                template=data.get("template"),
                store=get_artifact_store(),
                source_run_id=data.get("source_run_id"),
                source_files=list(data.get("source_files") or []),
                filename=data.get("filename"),
            )
        except ArtifactError as exc:
            return _artifact_error(exc)
        return artifact

    @app.post("/artifacts/adopt")
    async def artifact_adopt(request: Request):
        """Register an existing generated file as a versioned artifact (idempotent)."""
        from entelechy.artifacts.model import ArtifactError

        data = await read_json_body(request, required=True)
        name = str(data.get("name") or "").strip()
        try:
            artifact = await asyncio.to_thread(
                get_artifact_store().adopt_generated_file,
                name,
                source_run_id=data.get("source_run_id"),
                title=data.get("title"),
            )
        except ArtifactError as exc:
            return _artifact_error(exc)
        return artifact

    @app.get("/artifacts/{artifact_id}")
    async def artifact_detail(artifact_id: str):
        """Return one artifact with its current version and lineage chain."""
        from entelechy.artifacts.model import ArtifactError

        try:
            return await asyncio.to_thread(get_artifact_store().get_artifact, artifact_id)
        except ArtifactError as exc:
            return _artifact_error(exc)

    @app.post("/artifacts/{artifact_id}/edit")
    async def artifact_edit(artifact_id: str, request: Request):
        """Apply a partial paragraph/slide edit; always creates a new version."""
        if not is_loopback_client(request):
            raise HTTPException(status_code=403, detail="artifact edits require a local client")
        from entelechy.artifacts.edit import edit_artifact
        from entelechy.artifacts.model import ArtifactError

        payload = await read_json_body(request, required=True)
        try:
            updated = await asyncio.to_thread(
                edit_artifact, artifact_id, payload, store=get_artifact_store()
            )
        except ArtifactError as exc:
            return _artifact_error(exc)
        return updated

    @app.post("/artifacts/{artifact_id}/rewrite")
    async def artifact_rewrite_slide(artifact_id: str, request: Request):
        """AI rewrite one PPTX slide (title + bullets) into a new immutable version."""
        if not is_loopback_client(request):
            raise HTTPException(status_code=403, detail="artifact edits require a local client")
        from entelechy.artifacts.edit import extract_pptx_slide, upgrade_pptx_slide
        from entelechy.artifacts.model import ArtifactError
        from entelechy.config import AgentConfig
        from entelechy.models.llm_adapter import Message, create_adapter

        payload = await read_json_body(request, required=True)
        try:
            slide_index = int(payload.get("slide_index") or 1)
            instruction = str(
                payload.get("instruction") or "精简表达、突出结论与关键数据，保持中文专业汇报风格"
            ).strip()[:500]
            store = get_artifact_store()
            info = await asyncio.to_thread(extract_pptx_slide, artifact_id, slide_index, store=store)
        except ArtifactError as exc:
            return _artifact_error(exc)
        except (TypeError, ValueError):
            raise HTTPException(status_code=400, detail="slide_index must be an integer")

        prompt = (
            "你是专业的演示文稿编辑。请按用户要求重写下面这一页 PowerPoint 的文字。\n"
            f"改写要求：{instruction}\n"
            f"原始标题：{info.get('title') or '（无）'}\n"
            "原始正文：\n" + "\n".join(f"- {ln}" for ln in (info.get("lines") or [])) + "\n\n"
            "输出严格 JSON（不要 Markdown 代码块/解释）："
            '{"title":"新的标题（不超过28个字）","bullets":["要点1","要点2","要点3"]}\n'
            "要求：bullets 3-6 条，每条不超过 45 个字，事实/数字不得编造，保留原意。"
        )
        cfg = AgentConfig.load_default()
        llm = create_adapter(cfg)
        try:
            kwargs: dict[str, Any] = {"temperature": 0.4, "max_tokens": 1500, "reasoning_effort": "low"}
            try:
                try:
                    resp = await llm.chat([Message(role="user", content=prompt)], **kwargs)
                except TypeError:
                    kwargs.pop("reasoning_effort", None)
                    resp = await llm.chat([Message(role="user", content=prompt)], **kwargs)
            except Exception as exc:
                logger.warning("artifact slide rewrite LLM failed: %s", exc)
                raise HTTPException(status_code=502, detail=f"AI 改写失败: {exc}") from exc
        finally:
            try:
                await llm.close()
            except Exception:
                pass

        raw = (getattr(resp, "content", "") or "").strip()
        raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw, flags=re.S).strip()
        match = re.search(r"\{[\s\S]*\}", raw)
        parsed: dict[str, Any] = {}
        if match:
            try:
                parsed = json.loads(match.group(0))
            except Exception:
                parsed = {}
        title = str(parsed.get("title") or "").strip()[:60]
        raw_bullets = parsed.get("bullets")
        bullets = (
            [str(b).strip() for b in raw_bullets if str(b).strip()][:6]
            if isinstance(raw_bullets, list) else []
        )
        if not title and not bullets:
            raise HTTPException(status_code=502, detail="AI 改写结果格式无效，请重试")
        try:
            return await asyncio.to_thread(
                upgrade_pptx_slide,
                artifact_id,
                slide_index,
                title=title or str(info.get("title") or ""),
                bullets=bullets or list(info.get("lines") or [])[:6],
                instruction=instruction,
                store=store,
            )
        except ArtifactError as exc:
            return _artifact_error(exc)

    @app.post("/artifacts/{artifact_id}/export")
    async def artifact_export(artifact_id: str, request: Request):
        """Export the current artifact version to a local file."""
        if not is_loopback_client(request):
            raise HTTPException(status_code=403, detail="artifact export requires a local client")
        from entelechy.artifacts.edit import export_artifact
        from entelechy.artifacts.model import ArtifactError

        payload = await read_json_body(request, required=False)
        try:
            result = await asyncio.to_thread(
                export_artifact,
                artifact_id,
                target_dir=payload.get("target_dir"),
                filename=payload.get("filename"),
                overwrite=bool(payload.get("overwrite", False)),
                format=payload.get("format"),
                store=get_artifact_store(),
            )
        except ArtifactError as exc:
            return _artifact_error(exc)
        return result

    @app.post("/artifacts/{artifact_id}/handoff")
    async def artifact_handoff(artifact_id: str, request: Request):
        """Hand complex edits to the OS external editor (dry_run skips launching)."""
        from entelechy.artifacts.edit import handoff_artifact
        from entelechy.artifacts.model import ArtifactError

        payload = await read_json_body(request, required=False)
        dry_run = bool(payload.get("dry_run", False))
        if not dry_run and not is_loopback_client(request):
            raise HTTPException(status_code=403, detail="external editor handoff requires a local client")
        try:
            result = await asyncio.to_thread(
                handoff_artifact, artifact_id, dry_run=dry_run, store=get_artifact_store()
            )
        except ArtifactError as exc:
            return _artifact_error(exc)
        return result

    @app.post("/artifacts/{artifact_id}/verify")
    async def artifact_verify(artifact_id: str, request: Request):
        """Run the independent verifier and persist verified_success separately (W12)."""
        if not is_loopback_client(request):
            raise HTTPException(status_code=403, detail="artifact verification requires a local client")
        from entelechy.artifacts.model import ArtifactError
        from entelechy.artifacts.verifier import verify_artifact_file

        payload = await read_json_body(request, required=False)
        try:
            store = get_artifact_store()
            artifact = await asyncio.to_thread(store.get_artifact, artifact_id)
            lineage = artifact.get("lineage") or {}
            expected_citations = payload.get("expected_citations")
            if expected_citations is None:
                expected_citations = lineage.get("citations") or None
            constraints = payload.get("constraints") if isinstance(payload.get("constraints"), dict) else {}
            result = await asyncio.to_thread(
                verify_artifact_file,
                artifact["name"],
                constraints=constraints,
                expected_citations=expected_citations,
                expected_numbers=payload.get("expected_numbers"),
                source_text=payload.get("source_text"),
                strict_numbers=bool(payload.get("strict_numbers", False)),
                exported_path=payload.get("exported_path"),
            )
            recorded = await asyncio.to_thread(
                store.record_verification, artifact_id, result, version=artifact["latest_version"]
            )
            detail = await asyncio.to_thread(store.get_artifact, artifact_id)
            return {
                "ok": True,
                "artifact_id": artifact_id,
                "version": artifact["latest_version"],
                "verified_success": bool(result["verified_success"]),
                "verification": recorded,
                "artifact": detail,
            }
        except ArtifactError as exc:
            return _artifact_error(exc)

    @app.post("/artifacts/{artifact_id}/accept")
    async def artifact_accept(artifact_id: str, request: Request):
        """Record explicit user acceptance; never changes verified_success (W12)."""
        if not is_loopback_client(request):
            raise HTTPException(status_code=403, detail="artifact acceptance requires a local client")
        from entelechy.artifacts.model import ArtifactError

        payload = await read_json_body(request, required=False)
        accepted = bool(payload.get("accepted", True))
        version = payload.get("version")
        if version is not None:
            try:
                version = int(version)
            except (TypeError, ValueError):
                raise HTTPException(status_code=400, detail="version must be an integer")
        try:
            record = await asyncio.to_thread(
                get_artifact_store().record_user_acceptance,
                artifact_id,
                accepted=accepted,
                accepted_by=str(payload.get("accepted_by") or "local-user"),
                note=payload.get("note"),
                version=version,
            )
        except ArtifactError as exc:
            return _artifact_error(exc)
        return {
            "ok": True,
            "artifact_id": artifact_id,
            "version": record["version"],
            "user_accepted": accepted,
            "acceptance": record,
        }
