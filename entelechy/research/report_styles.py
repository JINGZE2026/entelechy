"""C12: 研究报告风格模板（按任务措辞自动选择结构/语气/呈现纪律）。"""
from __future__ import annotations

STYLES: dict[str, dict[str, str]] = {
    "academic": {
        "label": "学术综述",
        "guidance": (
            "【报告风格：学术综述】用严谨学术语气；结构：摘要式引言 → 概念与方法脉络 → "
            "代表性工作分类对比（可用表格）→ 关键证据与局限 → 开放问题与展望 → 参考文献；"
            "每个论断标注 [n]，明确区分“已证实/存在争议/待验证”。"
        ),
    },
    "executive": {
        "label": "高管决策简报",
        "guidance": (
            "【报告风格：高管决策简报】先结论后论证：开篇给 3-5 条核心要点（含关键数字），"
            "再按“现状/关键发现/风险/建议行动”展开；每节开头加粗一句话结论；"
            "控制篇幅、少术语，关键数字标注来源 [n]。"
        ),
    },
    "consulting": {
        "label": "咨询式深度分析",
        "guidance": (
            "【报告风格：咨询式深度分析】采用 MECE 结构：核心问题 → 分析框架 → 分维度洞察"
            "（市场/竞争/技术/落地）→ 对比表 → 战略建议与实施路线图；"
            "每个洞察配数据或案例证据 [n]，给出可执行建议。"
        ),
    },
    "brief": {
        "label": "要点简报",
        "guidance": (
            "【报告风格：要点简报】精炼要点式：一句话结论 + 关键要点列表（每条含数据）+ "
            "参考来源；全文控制在必要长度内，避免冗长铺陈。"
        ),
    },
    "default": {
        "label": "标准研究报告",
        "guidance": (
            "【报告风格：标准研究报告】结构：背景与范围 → 技术/行业进展 → 代表性方案对比 → "
            "挑战与开放问题 → 结论与建议 → 参考文献；关键论断带 [n] 引注并与来源对齐。"
        ),
    },
}

_STYLE_KEYWORDS: list[tuple[str, tuple[str, ...]]] = [
    ("executive", ("高管", "管理层", "董事会", "决策层", "executive", "board", "ceo", "cfo")),
    ("consulting", ("咨询", "战略", "诊断", "咨询报告", "consulting", "strategy")),
    ("brief", ("简报", "摘要", "速览", "一页纸", "brief", "summary", "tl;dr")),
    ("academic", ("学术", "综述", "文献", "论文", "期刊", "academic", "survey", "literature")),
]


def style_for_task(task_text: str) -> str:
    """Pick a report style from task wording (default: standard research report)."""
    text = str(task_text or "").lower()
    for style, keywords in _STYLE_KEYWORDS:
        if any(k.lower() in text for k in keywords):
            return style
    return "default"


def render_style_guidance(style: str) -> str:
    key = str(style or "default").strip().lower()
    entry = STYLES.get(key) or STYLES["default"]
    return entry["guidance"]


def style_label(style: str) -> str:
    entry = STYLES.get(str(style or "default").strip().lower()) or STYLES["default"]
    return entry["label"]
