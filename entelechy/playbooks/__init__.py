"""Task playbooks and briefs for deliverable-oriented execution.

This is the first Phase B slice: a small, typed contract that turns a user
request into a task brief and a phase checklist.  It intentionally reuses the
existing ``deliverable_spec`` derivation instead of creating a parallel
constraint parser.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class PlaybookPhase:
    id: str
    title: str
    instruction: str
    exit_checks: tuple[str, ...] = ()


@dataclass(frozen=True)
class TaskBrief:
    task_type: str
    goal: str
    deliverables: tuple[str, ...] = ()
    constraints: dict[str, Any] = field(default_factory=dict)
    required_sections: tuple[str, ...] = ()
    expected_numbers: tuple[str, ...] = ()
    source_files: tuple[str, ...] = ()
    assumptions: tuple[str, ...] = ()


@dataclass(frozen=True)
class Playbook:
    id: str
    task_type: str
    description: str
    keywords: tuple[str, ...]
    phases: tuple[PlaybookPhase, ...]
    deliverable_kind: str = ""

    def build_brief(self, task_text: str) -> TaskBrief:
        from entelechy.core.deliverable_spec import (
            derive_constraints,
            derive_expected_numbers,
        )

        text = str(task_text or "").strip()
        constraints: dict[str, Any] = {}
        if self.deliverable_kind:
            constraints = derive_constraints(text, self.deliverable_kind)
        required = list(constraints.get("required_sections") or [])
        if self.task_type == "ppt" and not required:
            known = (
                "封面", "目录", "背景", "现状", "问题", "目标", "方案",
                "产品", "产品线", "市场", "市场销售", "财务", "财务数据",
                "经营数据", "数据", "风险", "总结", "结论", "下一步",
            )
            required = [word for word in known if word in text]
        source_files = tuple(dict.fromkeys(re.findall(
            r"[A-Za-z0-9_./\-\u4e00-\u9fff]+\.(?:csv|xlsx|xls|docx|pptx|pdf|md|txt|json)",
            text,
        )))[:8]
        assumptions: list[str] = []
        if self.task_type == "ppt" and not (
            constraints.get("min_slides") or constraints.get("max_slides")
        ):
            assumptions.append("页数未指定时默认 8-12 页内容页（封面由工具自动生成）")
        return TaskBrief(
            task_type=self.task_type,
            goal=text[:400],
            deliverables=(self.deliverable_kind,) if self.deliverable_kind else (),
            constraints=dict(constraints),
            required_sections=tuple(required[:12]),
            expected_numbers=tuple(derive_expected_numbers(text)[:12]),
            source_files=source_files,
            assumptions=tuple(assumptions),
        )


def _phase(id: str, title: str, instruction: str, *checks: str) -> PlaybookPhase:
    return PlaybookPhase(id, title, instruction, checks)


PPT_PLAYBOOK = Playbook(
    id="ppt",
    task_type="ppt",
    description="演示文稿：先定叙事结构，再生成并做渲染/版式验收。",
    keywords=("ppt", "pptx", "幻灯片", "演示文稿", "演示稿", "路演", "slide deck"),
    deliverable_kind="pptx",
    phases=(
        _phase(
            "brief", "明确 brief",
            "确认页数、指定章节、数据源、受众和关键数字；能从任务/附件推导的直接推导，不反复提问。",
            "页数范围明确", "指定章节/数据源明确",
        ),
        _phase(
            "outline", "先写叙事大纲",
            "先列页级大纲：每页标题、核心观点、版式和证据；不要在结构未定时整份重生成。",
            "内容页覆盖全部指定章节", "有数据/图表页规划",
        ),
        _phase(
            "generate", "生成演示稿",
            "用 make_pptx 结构化参数一次生成完整稿；优先 chart/kpi/table/cards/timeline 等版式，不要用 Word 文字墙。",
            "所有内容页真实落盘", "chart/table 等视觉页存在",
        ),
        _phase(
            "verify", "渲染与质量验收",
            "运行版式/渲染审计，核对页数、空白/溢出、文字密度、关键数字和来源；只修复失败项。",
            "页数在范围内", "无空白/明显溢出", "关键数字一致",
        ),
        _phase(
            "deliver", "交付",
            "导出并引用工具返回的真实 path；说明关键结论、来源和仍未完成项，不把未验证写成已验证。",
            "交付文件真实存在", "质量报告可读",
        ),
    ),
)

DOCUMENT_PLAYBOOK = Playbook(
    id="document",
    task_type="document",
    description="文档/报告：结构、内容、图表与导出验收。",
    keywords=("文档", "报告", "word", "docx", "项目方案", "实施方案", "说明书", "工作总结"),
    deliverable_kind="docx",
    phases=(
        _phase("brief", "明确 brief", "确认篇幅、指定章节、受众、数据源和引用要求。", "交付类型/结构明确"),
        _phase("outline", "结构大纲", "先确定标题层级和各章要点，标注需要表格/图/引用的位置。", "章节覆盖任务要求"),
        _phase("draft", "分章起草", "优先用 make_docx 结构化参数；长文分节生成，避免整篇一次塞入。", "正文完整"),
        _phase("verify", "结构与导出检查", "检查标题层级、字数、图表编号、引用和 DOCX 可解析/可导出。", "结构完整", "图表/引用一致"),
        _phase("deliver", "交付", "报告真实文件路径、结构摘要和未完成项。", "文件可打开", "路径真实"),
    ),
)

DATA_PLAYBOOK = Playbook(
    id="data",
    task_type="data",
    description="数据分析：先看数据，再算，再交叉验证数字与图表。",
    keywords=("数据分析", "csv", "excel", "xlsx", "统计", "图表", "数据清洗", "可视化", "报表"),
    phases=(
        _phase("brief", "明确分析问题", "确认数据文件、指标口径、分析问题、输出格式；先 inspect 数据再下结论。", "数据源/问题明确"),
        _phase("inspect", "理解数据", "看字段、类型、缺失/异常/样本量；记录数据字典和清洗假设。", "数据字典/清洗规则明确"),
        _phase("analyze", "计算与验证", "在沙箱中运行可复现分析；关键数字用第二遍计算/独立查询交叉核对。", "分析脚本真实运行", "关键数字可复核"),
        _phase("report", "图表与报告", "生成至少一个真实图表，报告数字与图表来自同一结果；区分相关与因果。", "图表与报告一致", "结论有证据"),
        _phase("deliver", "交付", "列出输出文件、口径、假设、限制和可复现步骤。", "文件存在", "口径/限制清楚"),
    ),
)

PAPER_PLAYBOOK = Playbook(
    id="paper",
    task_type="paper",
    description="论文：研究问题、文献证据、结构、引用核验。",
    keywords=("论文", "paper", "文献综述", "abstract", "摘要", "初稿", "研究论文"),
    deliverable_kind="docx",
    phases=(
        _phase("question", "研究问题与结构", "明确研究问题、贡献、方法、章节和篇幅。", "研究问题/章节明确"),
        _phase("evidence", "文献与证据", "建立 source ledger；只使用真实检索到的文献，记录 URL/DOI/年份。", "文献可追溯"),
        _phase("draft", "分节写作", "按摘要/引言/相关工作/方法/结果/结论/参考文献组织；观点有引注。", "章节完整", "引注覆盖主要论断"),
        _phase("verify", "引用与结构验收", "核对 [n] 与参考文献一一对应、文献真实、字数和表格要求。", "无孤立引注", "无编造文献"),
        _phase("deliver", "交付", "报告文件和未核验/限制项，不夸大研究结论。", "文件可打开", "限制说明清楚"),
    ),
)

RESEARCH_PLAYBOOK = Playbook(
    id="research",
    task_type="research",
    description="深度研究：来源台账、主张-证据、反方与引用核验。",
    keywords=("深度研究", "调研", "行业分析", "研究报告", "research", "研究进展", "技术进展"),
    phases=(
        _phase("question", "问题拆解", "拆分研究问题/时间范围/地域/关键维度，先写研究计划。", "研究范围明确"),
        _phase("sources", "来源台账", "检索并记录标题、URL/DOI、日期、类型和可信度；保留来源文件。", "来源可核验", "来源覆盖主要维度"),
        _phase("synthesis", "综合与反证", "按主题综合而非摘要拼接；标出冲突证据、反方观点和不确定性。", "有主张-证据映射", "有反方/限制"),
        _phase("verify", "引用验收", "核对每一条关键论断的引用、来源时间与链接可访问性。", "关键论断有引用", "无编造来源"),
        _phase("deliver", "交付", "报告核心结论、来源、限制和下一步。", "报告有结构", "引用可追溯"),
    ),
)

CODING_PLAYBOOK = Playbook(
    id="coding",
    task_type="coding",
    description="开发：理解仓库、小步修改、测试/构建、diff review。",
    keywords=("开发", "写代码", "代码", "修复", "bug", "重构", "函数", "pytest", "单元测试", "脚本", "cli", "api", "程序"),
    phases=(
        _phase("inspect", "理解仓库", "读相关文件/入口/测试，先给修改范围与风险；不要盲改。", "相关文件/测试已读"),
        _phase("plan", "小步计划", "列出最小修改方案、测试计划和回滚点。", "修改范围明确"),
        _phase("change", "小步修改", "优先 apply_patch/结构化编辑；一次只解决一个子问题。", "改动可 review"),
        _phase("verify", "验证", "在最后一次修改后运行测试/构建/lint/类型检查；失败按真实输出修复。", "测试真实通过", "无失败信号"),
        _phase("deliver", "交付", "给出变更摘要、测试结果、未解决问题，不把“写了代码”当成“已验证”。", "diff 摘要清楚", "验证结果真实"),
    ),
)

_PLAYBOOKS: tuple[Playbook, ...] = (
    PPT_PLAYBOOK,
    PAPER_PLAYBOOK,
    RESEARCH_PLAYBOOK,
    DATA_PLAYBOOK,
    CODING_PLAYBOOK,
    DOCUMENT_PLAYBOOK,
)


def resolve_playbook(task_text: str) -> Playbook | None:
    """Select a task playbook by a small, ordered keyword match."""
    text = str(task_text or "").lower()
    if not text.strip():
        return None
    for playbook in _PLAYBOOKS:
        if any(keyword.lower() in text for keyword in playbook.keywords):
            return playbook
    return None


def _fmt_constraints(constraints: dict[str, Any]) -> list[str]:
    labels = {
        "min_slides": "最少页数",
        "max_slides": "最多页数",
        "min_tables": "最少表格数",
        "min_paragraphs": "最少段落数",
        "min_rows": "最少行数",
        "min_citations": "最少引用数",
    }
    return [f"{labels.get(k, k)}：{v}" for k, v in constraints.items() if v is not None]


def render_brief_context(playbook: Playbook, brief: TaskBrief) -> str:
    """Compact, model-visible brief and phase contract (not a second prompt)."""
    lines = [f"【任务 Playbook：{playbook.id}】{playbook.description}"]
    lines.append(f"任务目标：{brief.goal}")
    if brief.constraints:
        lines.append("验收约束：" + "；".join(_fmt_constraints(brief.constraints)))
    if brief.required_sections:
        lines.append("指定章节/内容：" + "、".join(brief.required_sections))
    if brief.expected_numbers:
        lines.append("任务中出现的关键数字：" + "、".join(brief.expected_numbers[:8]))
    if brief.source_files:
        lines.append("引用的源文件：" + "、".join(brief.source_files))
    if brief.assumptions:
        lines.append("默认假设：" + "；".join(brief.assumptions))
    lines.append("执行阶段：")
    for idx, phase in enumerate(playbook.phases, 1):
        checks = f"（退出检查：{'；'.join(phase.exit_checks)}）" if phase.exit_checks else ""
        lines.append(f"{idx}. {phase.title}：{phase.instruction}{checks}")
    lines.append("每阶段先完成退出检查再进入下一步；硬失败只修复失败项，预算不足时如实列出未完成项。")
    return "\n".join(lines)


def build_playbook_context(task_text: str) -> str:
    """Return the prompt context for a task, or an empty string if unmatched."""
    playbook = resolve_playbook(task_text)
    if playbook is None:
        return ""
    return render_brief_context(playbook, playbook.build_brief(task_text))
