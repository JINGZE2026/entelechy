"""C1: 意图拆解引擎 — 结构化任务计划。

把用户一句话任务拆成带验收标准的里程碑计划（JSON Plan），供 native
Runner 注入执行上下文、驱动 plan_update 汇报与收尾验收门。

设计约束（升级计划 v3.1 §9.1）：
- 单次无工具模型调用，temperature 0.2 / max_tokens 2048 / 60s 超时；
- 手工结构校验（不引新依赖），解析失败重试一次；
- 再失败返回 None → Runner 降级为现行自由执行，绝不阻塞任务。
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from entelechy.core.model_gateway import normalize_response
from entelechy.core.planner_contracts import CONTRACT_SUMMARIES, contract_for
from entelechy.models.llm_adapter import Message

logger = logging.getLogger(__name__)

TASK_TYPES = ("research", "data", "app", "paper", "ppt", "mixed", "general")
MILESTONE_STATUSES = ("pending", "done", "blocked", "skipped")

_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)```", re.DOTALL)


@dataclass
class Milestone:
    id: str
    title: str
    actions: list[str] = field(default_factory=list)
    deliverables: list[str] = field(default_factory=list)
    acceptance: list[str] = field(default_factory=list)
    status: str = "pending"
    evidence: str = ""


@dataclass
class Plan:
    task_type: str
    goal: str
    milestones: list[Milestone] = field(default_factory=list)
    deliverables: list[dict[str, Any]] = field(default_factory=list)
    assumptions: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def milestone(self, milestone_id: str) -> Milestone | None:
        for m in self.milestones:
            if m.id == milestone_id:
                return m
        return None

    def summary(self, gaps: list[str] | None = None) -> dict[str, Any]:
        done = sum(1 for m in self.milestones if m.status in {"done", "skipped"})
        return {
            "task_type": self.task_type,
            "goal": self.goal,
            "milestones_total": len(self.milestones),
            "milestones_done": done,
            "milestones": [
                {"id": m.id, "title": m.title, "status": m.status}
                for m in self.milestones
            ],
            "unmet": list(gaps or []),
        }


def _str_list(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    return [str(v).strip() for v in value if str(v).strip()]


def _strip_fences(raw: str) -> str:
    text = str(raw or "").strip()
    match = _FENCE_RE.search(text)
    if match:
        text = match.group(1).strip()
    # 模型偶尔在 JSON 前后带说明文字：截取首个 { 到末个 }。
    start, end = text.find("{"), text.rfind("}")
    if start >= 0 and end > start:
        text = text[start:end + 1]
    return text


def parse_plan(raw: str, *, max_milestones: int = 7) -> Plan:
    """解析并校验模型输出的 JSON Plan；非法结构抛 ValueError。"""
    text = _strip_fences(raw)
    try:
        data = json.loads(text)
    except (json.JSONDecodeError, TypeError) as exc:
        raise ValueError(f"plan JSON 解析失败: {exc}") from exc
    if not isinstance(data, dict):
        raise ValueError("plan 必须是 JSON 对象")
    goal = str(data.get("goal") or "").strip()
    if not goal:
        raise ValueError("plan.goal 不能为空")
    task_type = str(data.get("task_type") or "").strip().lower()
    if task_type not in TASK_TYPES:
        task_type = "general"
    raw_milestones = data.get("milestones")
    if not isinstance(raw_milestones, list) or not raw_milestones:
        raise ValueError("plan.milestones 必须是非空数组")
    milestones: list[Milestone] = []
    for idx, item in enumerate(raw_milestones[:max(1, int(max_milestones))], start=1):
        if not isinstance(item, dict):
            raise ValueError(f"milestones[{idx - 1}] 必须是对象")
        title = str(item.get("title") or "").strip()
        if not title:
            raise ValueError(f"milestones[{idx - 1}].title 不能为空")
        mid = str(item.get("id") or f"m{idx}").strip() or f"m{idx}"
        milestones.append(Milestone(
            id=mid,
            title=title,
            actions=_str_list(item.get("actions")),
            deliverables=_str_list(item.get("deliverables")),
            acceptance=_str_list(item.get("acceptance")),
        ))
    deliverables: list[dict[str, Any]] = []
    for item in data.get("deliverables") or []:
        if isinstance(item, dict) and str(item.get("name") or "").strip():
            deliverables.append({
                "name": str(item["name"]).strip(),
                "kind": str(item.get("kind") or "").strip(),
                "path_hint": str(item.get("path_hint") or "").strip(),
            })
        elif isinstance(item, str) and item.strip():
            deliverables.append({"name": item.strip(), "kind": "", "path_hint": ""})
    return Plan(
        task_type=task_type,
        goal=goal,
        milestones=milestones,
        deliverables=deliverables,
        assumptions=_str_list(data.get("assumptions")),
    )


def plan_from_dict(data: dict[str, Any]) -> Plan | None:
    """从 run.plan_created 事件 payload 宽松重建计划（resume 恢复用）。"""
    try:
        milestones = [
            Milestone(
                id=str(m.get("id") or f"m{i}"),
                title=str(m.get("title") or ""),
                actions=_str_list(m.get("actions")),
                deliverables=_str_list(m.get("deliverables")),
                acceptance=_str_list(m.get("acceptance")),
                status=str(m.get("status") or "pending"),
                evidence=str(m.get("evidence") or ""),
            )
            for i, m in enumerate(data.get("milestones") or [], start=1)
            if isinstance(m, dict) and str(m.get("title") or "").strip()
        ]
        if not milestones:
            return None
        return Plan(
            task_type=str(data.get("task_type") or "general"),
            goal=str(data.get("goal") or ""),
            milestones=milestones,
            deliverables=[d for d in (data.get("deliverables") or []) if isinstance(d, dict)],
            assumptions=_str_list(data.get("assumptions")),
        )
    except Exception:  # noqa: BLE001
        return None


PLAN_UPDATE_TOOL_SCHEMA: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "plan_update",
        "description": (
            "汇报执行计划中某个里程碑的最新状态。每完成一个里程碑立即调用；"
            "只读无副作用，不需要用户审批。不要用它代替实际工作。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "milestone_id": {
                    "type": "string",
                    "description": "计划中的里程碑 id（如 m1）",
                },
                "status": {
                    "type": "string",
                    "enum": ["done", "blocked", "skipped"],
                    "description": "done=已完成并满足验收；blocked=受阻无法完成；skipped=确认无需执行",
                },
                "evidence": {
                    "type": "string",
                    "description": "完成证据：产物真实路径/测试输出摘要/关键数字（简短）",
                },
            },
            "required": ["milestone_id", "status"],
        },
    },
}

_PLAN_SYSTEM_PROMPT = """你是任务规划器。把用户任务拆解为可执行、可验收的结构化计划。
只输出一个 JSON 对象，不要输出任何其他文字、解释或 markdown 围栏。

JSON 结构：
{
  "task_type": "research|data|app|paper|ppt|mixed|general",
  "goal": "一句话重述用户目标（含关键约束，如页数/字数/格式）",
  "milestones": [
    {"id": "m1", "title": "里程碑标题", "actions": ["具体动作，含工具名"],
     "deliverables": ["该步产物"], "acceptance": ["可判定的验收标准"]}
  ],
  "deliverables": [{"name": "最终交付物名", "kind": "docx|pptx|xlsx|html|code|report", "path_hint": "工作区内相对路径"}],
  "assumptions": ["必要时列出的合理假设"]
}

要求：
- 里程碑 3–7 个，按执行顺序排列，覆盖从准备到最终交付的全过程；
- 验收标准必须可判定（文件存在/章节齐全/测试通过/页数达标等），不要写“质量好”这类模糊标准；
- actions 里的工具名必须严格取自用户消息中的【可用工具】清单，严禁自造不存在的工具名
  （如 scholar_search、search_arxiv 之类一律禁止）；
- 预算纪律（见【预算】）：检索/取证类动作合计不超过总工具预算的 1/3，并在对应里程碑的
  验收里写明次数上限；deep_research 耗时长且内部已多轮检索，整个计划至多安排 1 次；
  先产出完整初稿，再用剩余预算补充证据与修订；
- 用户指定了文件名/格式时，deliverables.path_hint 必须与之一致；未指定时给出明确文件名，
  执行时必须按该文件名落盘；
- 涉及事实/数据的任务必须包含真实检索或真实计算步骤，禁止编造；
- 各域纪律摘要：
""" + "\n".join(f"- {s}" for s in CONTRACT_SUMMARIES.values())


async def generate_plan(
    gateway: Any,
    task_text: str,
    *,
    workspace: str = "",
    tool_profile: str = "core",
    timeout: float = 60.0,
    max_milestones: int = 7,
    available_tools: Sequence[str] | None = None,
    max_tool_calls: int = 50,
    max_iterations: int = 15,
    on_usage: Callable[[Any], None] | None = None,
) -> Plan | None:
    """单次无工具规划调用；解析失败重试一次，再失败返回 None（静默降级）。"""
    tool_cap = max(1, int(max_tool_calls))
    retrieval_cap = max(4, tool_cap // 3)
    lines = [
        f"【工作区】{workspace or '(未指定)'}",
        f"【工具画像】{tool_profile}",
        f"【预算】总工具调用上限约 {tool_cap} 次，模型轮次上限 {max(1, int(max_iterations))} 轮；"
        f"检索/取证类工具调用合计不超过 {retrieval_cap} 次。",
    ]
    names = [str(n).strip() for n in (available_tools or []) if str(n).strip()]
    if names:
        lines.append("【可用工具】" + "、".join(names))
        lines.append("（actions 中的工具名只能取自该清单；不要调用清单之外的任何工具名）")
    lines.append(f"【用户任务】{task_text}")
    user_content = "\n".join(lines)
    messages = [
        Message(role="system", content=_PLAN_SYSTEM_PROMPT),
        Message(role="user", content=user_content),
    ]
    last_error = ""
    for attempt in range(2):
        if attempt and last_error:
            messages.append(Message(
                role="user",
                content=f"上次输出无法解析（{last_error}）。请重新只输出符合结构要求的 JSON 对象。",
            ))
        try:
            if hasattr(gateway, "light_complete"):
                coro = gateway.light_complete(messages, None, temperature=0.2, max_tokens=2048)
            elif hasattr(gateway, "complete"):
                coro = gateway.complete(messages, None, temperature=0.2, max_tokens=2048)
            else:
                coro = gateway(messages, None)
            resp = normalize_response(await asyncio.wait_for(coro, timeout=max(5.0, float(timeout))))
            if on_usage is not None:
                try:
                    on_usage(resp)
                except Exception:  # noqa: BLE001
                    pass
        except Exception as exc:  # noqa: BLE001
            logger.info("task planning call failed (%s); falling back to free execution", exc)
            return None
        try:
            return parse_plan(resp.content or "", max_milestones=max_milestones)
        except ValueError as exc:
            last_error = str(exc)[:200]
            logger.info("task plan parse failed (attempt %d): %s", attempt + 1, last_error)
    return None


def render_plan_markdown(plan: Plan) -> str:
    """计划的可读 markdown（存 Artifact/前端展示/执行上下文共用）。"""
    lines = [
        f"# 执行计划（{plan.task_type}）",
        f"目标：{plan.goal}",
        "",
        "## 里程碑",
    ]
    for m in plan.milestones:
        lines.append(f"- **{m.id} {m.title}**")
        if m.actions:
            lines.append(f"  - 动作：{'；'.join(m.actions)}")
        if m.acceptance:
            lines.append(f"  - 验收：{'；'.join(m.acceptance)}")
        if m.deliverables:
            lines.append(f"  - 产物：{'；'.join(m.deliverables)}")
    if plan.deliverables:
        lines.append("")
        lines.append("## 最终交付物")
        for d in plan.deliverables:
            hint = f"（{d['path_hint']}）" if d.get("path_hint") else ""
            lines.append(f"- {d.get('name')}{hint}")
    if plan.assumptions:
        lines.append("")
        lines.append("## 假设")
        lines.extend(f"- {a}" for a in plan.assumptions)
    return "\n".join(lines)


def render_plan_status(plan: Plan) -> str:
    """当前里程碑状态的紧凑一行式摘要（每轮模型调用可见）。"""
    marks = {"pending": "待办", "done": "已完成", "blocked": "受阻", "skipped": "跳过"}
    parts = [f"{m.id}={marks.get(m.status, m.status)}" for m in plan.milestones]
    return "当前里程碑状态：" + "，".join(parts)


def plan_gaps(plan: Plan, *, workspace: str = "") -> list[str]:
    """收尾验收：未完成的里程碑 + 工作区内不存在的交付物 path_hint。"""
    gaps: list[str] = []
    for m in plan.milestones:
        if m.status not in {"done", "skipped"}:
            gaps.append(f"里程碑 {m.id}「{m.title}」状态为 {m.status}（验收：{'；'.join(m.acceptance) or m.title}）")
    ws = Path(workspace) if workspace else None
    for d in plan.deliverables:
        hint = str(d.get("path_hint") or "").strip()
        if not hint:
            continue
        if _deliverable_exists(hint, ws):
            continue
        gaps.append(f"交付物「{d.get('name')}」未见文件 {hint}")
    return gaps


def _deliverable_exists(hint: str, ws: Path | None) -> bool:
    p = Path(hint)
    if p.is_absolute():
        return p.exists()
    if ws is None:
        return False
    if (ws / p).exists():
        return True
    # path_hint 是规划猜测，实际文件名可能不同：按 basename 在工作区浅层查找。
    name = p.name
    if not name:
        return False
    if (ws / name).exists():
        return True
    try:
        for child in ws.iterdir():
            if child.is_dir() and (child / name).exists():
                return True
    except OSError:
        pass
    return False


def plan_static_context(plan: Plan, *, style: str = "") -> str:
    """稳定不变的计划/契约部分，放在消息前缀以最大化提示缓存命中。"""
    parts = [
        render_plan_markdown(plan),
        "",
        "执行纪律：按里程碑顺序推进；每完成一个里程碑立即调用 plan_update 汇报"
        "（milestone_id/status/evidence，evidence 给真实路径或验证输出）；"
        "只调用工具清单中真实存在的工具名，不要自造 scholar_search 之类不存在的工具；"
        "交付物必须严格按「最终交付物」给出的文件名/路径落盘；"
        "检索/取证类调用控制在预算的 1/3 内，达到后立即转入产出（先完成初稿再补充）；"
        "发现计划不合理时可调整执行方式，但收尾前必须让每个里程碑达到 done/skipped 或如实说明受阻原因；"
        "全部里程碑完成并核对验收标准后再给最终回答。",
    ]
    contract = contract_for(plan.task_type)
    if contract:
        parts.extend(["", contract])
    if style and plan.task_type in {"research", "paper"}:
        from entelechy.research.report_styles import render_style_guidance

        parts.extend(["", render_style_guidance(style)])
    return "\n".join(parts)


def plan_dynamic_context(plan: Plan, *, budget_note: str = "") -> str:
    """每轮变化的里程碑状态与预算提示，必须放在 transcript 末尾。"""
    parts = [render_plan_status(plan)]
    if budget_note:
        parts.extend(["", budget_note])
    return "\n".join(parts)


def plan_execution_context(plan: Plan, *, budget_note: str = "", style: str = "") -> str:
    """注入执行上下文的系统消息：计划全文 + 当前状态 + 域契约 + 汇报纪律。"""
    return (
        plan_static_context(plan, style=style)
        + "\n\n"
        + plan_dynamic_context(plan, budget_note=budget_note)
    )
