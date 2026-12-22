"""C1: 五域执行契约（提示词资产）。

按任务类型给规划与执行注入领域纪律，内容浓缩自 ``runner_prompt.py``
既有契约，可独立迭代。规划提示引用摘要，执行上下文按 task_type 注入全文。
"""
from __future__ import annotations

CONTRACTS: dict[str, str] = {
    "research": (
        "【研究报告契约】必须真实检索：用 web_search / web_fetch / deep_research 获取可核验来源，"
        "禁止凭记忆编造事实与数字；只调用真实存在的工具名（不要自造 scholar_search 等）；"
        "检索纪律：web_search/web_fetch 合计 ≤15 次工具调用，deep_research 至多 1 次"
        "（耗时数分钟且内部已多轮检索）；取证足够后立即按用户要求格式落盘报告初稿"
        "（要求 Markdown 用 file_write 写 .md，要求 Word/HTML 用 make_docx/make_html），再用剩余预算补充；"
        "正文用 [n] 引注，文末参考文献必须对应真实检索到的来源（带 URL/DOI 与年份）；"
        "报告结构完整（背景/进展/对比分析/结论），关键 claim 与证据对齐；"
        "最终 artifact_export 导出。"
    ),
    "data": (
        "【数据分析契约】分析/统计/画图一律用 run_python_analysis（持久内核，变量跨轮保留）；"
        "传入数据路径用 input_data，代码里读 input_data.csv / input_data.xlsx；"
        "图表用 matplotlib savefig 真实落盘；结论必须有图表或统计量支撑，说明异常值处理；"
        "关键数字全文唯一口径；报告用 make_docx，图表走 sections[].images、表格用结构化 tables 参数；"
        "verified_success:false 必须按失败项修复后重新生成。"
    ),
    "app": (
        "【应用开发契约】先搭可运行骨架再迭代：可用 app_scaffold(kind=html|python-cli|flask-api) "
        "生成项目骨架，或直接分块写入（单次 file_write ≤6000 字符，先 write 后 append）；"
        "小范围修改优先用 apply_patch 按 hunk 精确改；"
        "HTML/JS 写入后按 web_verification 校验结果修复到 ok；交付前必须真实运行冒烟验证"
        "（用 app_check 执行 py_compile/pytest/node 语法/HTML 结构检查，或测试/默认参数启动/import 入口），"
        "失败按报错修复重跑直到 ok；"
        "网页用 browser_navigate + browser_extract/browser_screenshot 自检关键区块与交互后才交付。"
    ),
    "paper": (
        "【论文撰写契约】流程：检索→paper_outline 生成大纲→分节撰写→paper_build 组装 docx；"
        "只调用真实存在的工具名；"
        "检索纪律：web_search/web_fetch 合计 ≤15 次工具调用，deep_research 至多 1 次（耗时数分钟）；"
        "检索到 8–10 篇可核验文献后立即进入大纲与分节撰写（正文可先用 file_write 落盘初稿再修订），"
        "不要无限检索；结构必须完整（摘要/引言/相关工作/方法/实验与分析/结论/参考文献）；"
        "参考文献必须来自真实检索（web_search / deep_research），带 URL/DOI，禁止编造文献；"
        "正文 [n] 引注与文献列表一致；用 paper_build 传入 title/abstract/keywords/sections/references"
        "（表格走 sections[].table 的 headers/rows 参数）生成规范排版 docx，并按其返回的 "
        "citation_audit / warnings 修复后重新组装；长文分多次调用避免截断。"
    ),
    "ppt": (
        "【PPT 契约】填数据前必须先真实检索（web_search / web_fetch / deep_research）取得可核验来源，"
        "用户自带材料也要页内标注出处；封面由 make_pptx 自动生成，slides 只放内容页，"
        "总页数=1+len(slides) 严格对齐要求；版式多样（内容页≥6 时 bullets 不超过一半，"
        "按语义用 agenda/kpi/timeline/steps/cards/compare/table/chart）；"
        "每页 bullets ≤5 条、每条 ≤28 字；至少 1–2 个 chart/kpi/table 页且数字与正文一致；"
        "按返回的 design_audit / warnings 重排后再交付。"
    ),
}

# 规划提示里的摘要版（每域一行，控制规划调用 token）。
CONTRACT_SUMMARIES: dict[str, str] = {
    "research": "研究：真实检索（≤总预算1/3，deep_research 至多1次）+[n]引注+可溯源参考文献+按用户要求格式落盘报告",
    "data": "数据：run_python_analysis 持久内核+真实图表+统计支撑结论+make_docx 报告",
    "app": "应用：app_scaffold 骨架或分块写入（apply_patch 精确改）+ app_check 白名单自检（py_compile/pytest/node/HTML）+ 浏览器自检后交付",
    "paper": "论文：检索≤15次→paper_outline 大纲→分节撰写→paper_build 组装 docx（结构完整、参考文献≥8条带URL/DOI、citation_audit 通过）",
    "ppt": "PPT：先检索后制作，页数/版式/文字密度纪律，design_audit 自查",
}


def contract_for(task_type: str) -> str:
    """返回该任务类型的执行契约；未知/混合类型返回组合契约。"""
    key = str(task_type or "").strip().lower()
    if key in CONTRACTS:
        return CONTRACTS[key]
    if key == "mixed":
        return "\n".join(CONTRACTS.values())
    return ""
