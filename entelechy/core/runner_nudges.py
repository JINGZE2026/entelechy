"""Bounded corrective/reminder nudges injected into NativeAgentRunner turns."""
from __future__ import annotations

import re

_TRUNCATION_NUDGE = (
    "【系统提示】你上一次的输出被长度上限截断，单次内容过大。请改用分块方式继续，不要重写已完成的文件：\n"
    "1) 用 file_write 先写入文件的前半部分（骨架/结构），再用 file_write(mode=\"append\") 追加后续部分；\n"
    "2) 单次 content 控制在约 6000 字符以内；\n"
    "3) 文档类交付物优先用 make_docx / make_pptx / make_xlsx / make_html 的结构化参数，而不是把整份内容塞进一次 file_write。\n"
    "现在请继续完成任务。"
)

_FINALIZE_NUDGE = (
    "【系统提示】你上一轮没有输出任何内容，但工具调用已经执行过。请不要再调用工具，"
    "直接用中文给出最终回答：已完成的工作、每个交付物的真实绝对路径、关键数字与口径、"
    "以及仍未完成的部分（如有）。如果确实没有产出任何文件，也请明确说明原因。"
)

_PLAN_CHECKPOINT_NUDGE = (
    "【系统提示】执行计划检查点：请先用 3-6 行简要列出剩余步骤与验收标准，"
    "然后继续调用工具完成任务。不要停止，不要只输出计划。"
)

_PPT_TASK_RE = re.compile(
    r"(?i)(pptx?|幻灯片|演示文稿|演示稿|路演|slide\s*deck|slides?)"
)
_PPT_RESEARCH_SKIP_RE = re.compile(
    r"(?:无需|不用|不需要|不必|禁止).{0,8}(?:检索|搜索|联网|上网)"
    r"|(?:根据|基于|使用)(?:以上|以下|附件|给定|提供|上传).{0,6}(?:材料|数据|内容|文档|表格)"
    r"|不要使用网络|offline|no\s+search",
    re.IGNORECASE,
)
_PPT_RESEARCH_NUDGE = (
    "【系统提示】这是 PPT/演示稿任务。若主题涉及具体数据、最新事实或外部案例，先用 web_search / "
    "web_fetch 检索 1–2 次并记录来源（名称/链接/年份），禁止凭记忆编造数字；通用概念或用户已提供"
    "材料时可直接编写，不要反复检索。随后用 make_pptx 一次性提交完整演示稿（避免多轮重写），"
    "并根据返回的 design_audit / render_audit 只修正空白、溢出、缺页等明显问题后交付。"
)
_CODING_SMOKE_NUDGE = (
    "【系统提示】你修改/创建了代码文件但之后还没有运行任何验证。交付前请实际执行冒烟验证："
    "1) 运行项目测试（如 pytest / unittest / npm test）；"
    "2) 用真实命令行/导入路径跑一遍默认参数（例如不带可选参数运行 CLI、import 包并调用入口），"
    "确认不会崩溃；3) 若失败，按报错修复后重新运行，直到通过（或如实说明未通过项）。"
    "验证通过后再给出最终回答。"
)
_CODE_EXTENSIONS = (
    ".py", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".go", ".rs", ".java",
    ".kt", ".rb", ".php", ".cs", ".c", ".cc", ".cpp", ".h", ".hpp", ".sh",
    ".bash", ".zsh", ".sql", ".vue", ".svelte", ".swift",
)
_CODE_VERIFY_SIGNALS = (
    "pytest", "py.test", "unittest", "npm test", "npm run build", "npm run test",
    "yarn test", "pnpm test", "node ", "deno ", "python -m", "python3 -m",
    "python -c", "python3 -c", "python ", "python3 ", "--help", "-h",
    "cargo test", "cargo build", "go test", "go build", "mvn ", "gradle",
    "make ", "dotnet ", "tsc", "eslint", "ruff", "mypy", "flake8",
)
