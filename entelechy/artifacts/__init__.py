"""产物模型、预览、局部修改与交付辅助（W11）。"""

from __future__ import annotations

from entelechy.artifacts.edit import edit_artifact, export_artifact, handoff_artifact
from entelechy.artifacts.generate import (
    create_docx_artifact,
    create_pptx_artifact,
    generate_artifact,
    normalize_citations,
)
from entelechy.artifacts.model import (
    ArtifactEditError,
    ArtifactError,
    ArtifactExportError,
    ArtifactNotFoundError,
    preview_capabilities_for,
    validate_artifact_structure,
)
from entelechy.artifacts.preview import (
    ArtifactPreviewError,
    build_artifact_preview,
    get_preview_environment,
    warm_preview_imports,
)
from entelechy.artifacts.verifier import (
    FAILURE_CATEGORIES,
    VERIFIER_VERSION,
    verify_artifact_file,
)
from entelechy.artifacts.store import ArtifactStore
from entelechy.artifacts.templates import get_template, list_templates

__all__ = [
    "ArtifactPreviewError",
    "ArtifactEditError",
    "ArtifactError",
    "ArtifactExportError",
    "ArtifactNotFoundError",
    "ArtifactStore",
    "FAILURE_CATEGORIES",
    "VERIFIER_VERSION",
    "build_artifact_preview",
    "create_docx_artifact",
    "create_pptx_artifact",
    "edit_artifact",
    "export_artifact",
    "generate_artifact",
    "get_preview_environment",
    "get_template",
    "handoff_artifact",
    "list_templates",
    "normalize_citations",
    "preview_capabilities_for",
    "validate_artifact_structure",
    "verify_artifact_file",
    "warm_preview_imports",
]
