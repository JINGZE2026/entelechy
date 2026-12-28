"""Harness v2: minimal per-task tool packs with compact schemas and guidance.

The full built-in catalog (80+ tools, ~15k schema tokens) is too large to send
on every model turn: it slows each call, confuses tool selection and leaves
less room for task context.  V2 resolves a task type and exposes only the
essential tools for that workflow, with shortened descriptions while keeping
parameter names/types intact.
"""
from __future__ import annotations

import copy
import json
from dataclasses import dataclass
from typing import Any

TASK_TOOL_PACKS: dict[str, tuple[str, ...]] = {
    "data": (
        "analyze_spreadsheet", "duckdb_query", "run_python_analysis",
        "ptc_run", "make_chart", "make_xlsx", "file_read", "file_write", "file_list",
    ),
    "ppt": (
        "make_pptx", "artifact_export", "artifact_list", "analyze_spreadsheet",
        "duckdb_query", "ptc_run", "file_read", "file_write",
    ),
    "document": (
        "make_docx", "make_xlsx", "artifact_export", "artifact_list",
        "analyze_spreadsheet", "ptc_run", "file_read", "file_write", "read_file",
    ),
    "paper": (
        "paper_outline", "paper_build", "web_search", "web_fetch", "ptc_run",
        "read_file", "file_read", "file_write",
    ),
    "research": (
        "deep_research", "web_search", "web_fetch", "ptc_run", "read_file",
        "file_read", "file_write",
    ),
    "coding": (
        "app_scaffold", "app_check", "apply_patch", "read_file", "file_read",
        "file_write", "file_list", "get_directory_tree", "shell_execute",
        "code_execute", "git_status", "git_diff",
    ),
    "app": (
        "app_scaffold", "app_check", "apply_patch", "read_file", "file_read",
        "file_write", "file_list", "shell_execute",
    ),
    "general": (
        "file_read", "read_file", "file_write", "file_list", "web_search",
        "web_fetch", "ptc_run", "skill_list", "skill_run", "memory_search",
        "memory_remember", "artifact_list",
    ),
}

TASK_GUIDANCE: dict[str, str] = {
    "data": (
        "【数据分析工作流】先用 analyze_spreadsheet 或 duckdb_query 查看数据结构/列名/关键汇总；"
        "用 run_python_analysis 一次完成清洗、计算和图表，确保所有关键数字来自同一计算结果；"
        "报告必须引用真实文件名/路径，交付前核对总额、区域差异与异常点；多步只读取数/校验可用 ptc_run 一次编排，减少往返。"
    ),
    "ppt": (
        "【PPT 工作流】先列页面大纲并确认页数；直接用 make_pptx 的结构化 slides 一次生成完整演示稿，"
        "多样使用 kpi/chart/table/steps/cards/timeline/compare/quote/agenda 版式，避免文字墙（每页 ≤5 条、每条 ≤28 字）；"
        "数据来自 analyze_spreadsheet/duckdb_query/ ptc_run 的实际结果；生成后用 artifact_export 导出到工作区并核对页数与关键数字。"
    ),
    "document": (
        "【文档工作流】先确定章节大纲；用 make_docx 的 sections/tables 生成真实 DOCX（标题层级、表格、关键数字齐全），"
        "避免空话和重复；读取/核对多个资料可用 ptc_run 批量完成；生成后用 artifact_export 导出到工作区并确认文件存在。"
    ),
    "paper": (
        "【论文工作流】先 paper_outline 生成章节与引用目标；用 web_search/web_fetch 获取可核验来源；"
        "逐节写作后用 paper_build 组装 DOCX，正文使用 [n] 引用并与 references 一一对应；根据 citation audit 修正警告。"
    ),
    "research": (
        "【深度研究工作流】先拆解 3–4 个子问题；使用 deep_research 或 web_search/web_fetch 收集带来源的证据；"
        "报告按章节组织，关键论断带来源链接，可用 ptc_run 汇总多条只读证据；最后核对引用完整性并输出结构化交付物。"
    ),
    "coding": (
        "【编码工作流】先读取项目结构与相关文件；修改前明确失败测试或目标行为；优先最小补丁并保留现有测试断言；"
        "修改后运行 app_check/pytest 验证，根据错误继续修复直到通过，再汇报变更与测试结果。"
    ),
    "app": (
        "【应用开发工作流】先 app_scaffold 搭建可运行项目，再实现功能；每次修改后运行 app_check 直到 ok=true；"
        "交付时给出入口文件、运行方式与验证结果。"
    ),
    "general": (
        "【通用工作流】先确认任务输入与交付物；涉及文件/网页/数据时实际调用对应工具，再基于真实结果作答。"
    ),
}


@dataclass(frozen=True)
class TaskToolPack:
    task_type: str
    names: tuple[str, ...]
    guidance: str
    schema_tokens: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "task_type": self.task_type,
            "names": list(self.names),
            "schema_tokens": self.schema_tokens,
            "guidance": self.guidance,
        }


def normalize_task_type(task_type: str | None) -> str:
    key = str(task_type or "").strip().lower()
    return key if key in TASK_TOOL_PACKS else "general"


def guidance_for(task_type: str | None) -> str:
    return TASK_GUIDANCE[normalize_task_type(task_type)]


def _truncate(text: Any, limit: int) -> str:
    value = str(text or "").strip().replace("\n", " ")
    if len(value) <= limit:
        return value
    return value[: max(0, limit - 1)].rstrip() + "…"


def compact_tool_schema(spec: Any, *, max_description: int = 260, max_param_description: int = 64) -> dict[str, Any]:
    """Return an OpenAI tool schema with shortened prose but intact types."""
    base = spec.to_openai_function() if hasattr(spec, "to_openai_function") else copy.deepcopy(spec)
    fn = dict((base or {}).get("function") or {})
    fn["description"] = _truncate(fn.get("description"), max_description)
    params = copy.deepcopy(fn.get("parameters") or {"type": "object", "properties": {}})
    props = params.get("properties")
    if isinstance(props, dict):
        for prop in props.values():
            if isinstance(prop, dict) and "description" in prop:
                prop["description"] = _truncate(prop.get("description"), max_param_description)
    fn["parameters"] = params
    return {"type": "function", "function": fn}


def estimate_tokens(schemas: list[dict[str, Any]]) -> int:
    raw = json.dumps(schemas, ensure_ascii=False, separators=(",", ":"))
    return max(1, len(raw) // 3)


def resolve_task_pack(task_type: str | None, registry: Any = None) -> TaskToolPack:
    key = normalize_task_type(task_type)
    wanted = TASK_TOOL_PACKS[key]
    names = list(wanted)
    if registry is not None:
        try:
            specs = list(registry.list_tools())
        except Exception:  # noqa: BLE001
            specs = []
        available = {str(s.name) for s in specs}
        names = [n for n in wanted if n in available]
        # Preserve runtime/custom tools (MCP, plugin, test tools) while keeping
        # the built-in catalog minimal.
        extras = [
            str(s.name) for s in specs
            if str(getattr(s, "source", "builtin")) != "builtin" and str(s.name) not in names
        ]
        names.extend(extras[:10])
        if not names:
            names = sorted(available)[:12]
    pack = TaskToolPack(task_type=key, names=tuple(dict.fromkeys(names)), guidance=TASK_GUIDANCE[key])
    if registry is not None:
        schemas = []
        for name in pack.names:
            try:
                schemas.append(compact_tool_schema(registry.get(name)))
            except Exception:  # noqa: BLE001
                continue
        pack = TaskToolPack(
            task_type=key, names=pack.names, guidance=pack.guidance,
            schema_tokens=estimate_tokens(schemas),
        )
    return pack


def pack_schemas(task_type: str | None, registry: Any) -> list[dict[str, Any]]:
    """Build compact OpenAI tool schemas for the resolved task pack."""
    if registry is None:
        return []
    pack = resolve_task_pack(task_type, registry)
    schemas: list[dict[str, Any]] = []
    for name in pack.names:
        try:
            spec = registry.get(name)
        except Exception:  # noqa: BLE001
            continue
        schemas.append(compact_tool_schema(spec))
    return schemas


def apply_v2_pack(task_type: str, context: dict[str, Any] | None, system_prompt: str) -> tuple[dict[str, Any], str]:
    """Enable v2 tool packing in a run context and append workflow guidance."""
    updated = dict(context or {})
    key = normalize_task_type(task_type)
    updated["v2_task_pack"] = True
    updated["task_type"] = key
    prompt = str(system_prompt or "")
    guidance = TASK_GUIDANCE[key]
    if guidance not in prompt:
        prompt = (prompt.rstrip() + "\n\n" + guidance).strip()
    return updated, prompt


def apply_runner_v2(task_text: str, context: dict[str, Any] | None, base_prompt: str) -> tuple[dict[str, Any], str]:
    """Infer task type from the user request and enable the v2 tool pack."""
    from entelechy.core.quality_rubric import infer_task_type

    task_type = infer_task_type(task_text)
    return apply_v2_pack(task_type, context, base_prompt)
