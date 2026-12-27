"""Print or execute the three hero workflows from the positioning plan."""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

WORKFLOWS: dict[str, dict] = {
    "sales": {
        "title": "本地经营数据复盘（15 分钟）",
        "tasks": ["data_sales_report", "data_anomaly_report", "data_region_ranking"],
        "input": "benchmarks/fixtures/quality_v1/sales.csv",
        "deliverable": "PNG 图表 + 中文 Markdown 报告（含总额、区域差异、异常点）",
        "acceptance": "总额误差 ≤2%；提到 2025-07 / 华南 / 华东；PNG 存在；报告 ≥400 字",
        "steps": [
            "展示本地工作区与审批策略",
            "发起销售数据分析任务",
            "审批关键动作（执行代码/写文件）",
            "打开图表与报告",
            "运行 quality_eval 查看确定性验收与 token/耗时",
        ],
    },
    "code": {
        "title": "本地代码缺陷修复与测试闭环（15 分钟）",
        "tasks": ["coding_fix_add_bug", "coding_add_stats_module", "coding_fix_and_add_ops"],
        "input": "benchmarks/fixtures/quality_v1/coding_calc/",
        "deliverable": "修复后的 calc.py / 新增 stats.py，pytest 通过",
        "acceptance": "pytest 退出码 0；probe 断言通过；测试断言未被修改",
        "steps": [
            "展示失败测试",
            "Agent 规划并修改代码",
            "本地沙箱运行 pytest",
            "展示 diff 与通过结果",
            "演示暂停/恢复或拒绝危险动作",
        ],
    },
    "research": {
        "title": "本地资料研究与项目方案（15 分钟）",
        "tasks": ["research_rag_sources", "research_agent_sources", "doc_project_plan"],
        "input": "benchmarks/fixtures/quality_v1/research_sources/ 或 project_brief.md",
        "deliverable": "带 [n] 引用与链接的 Markdown 报告，或结构化 DOCX 方案",
        "acceptance": "字数/章节/引用数/链接数达标；DOCX 章节、表格、关键数字达标",
        "steps": [
            "加载本地资料（不上传）",
            "生成大纲与引用",
            "输出 DOCX/Markdown",
            "检查引用与关键数字",
            "展示记忆沉淀与下次复用",
        ],
    },
}


def selected(name: str) -> list[str]:
    if name == "all":
        return list(WORKFLOWS)
    if name not in WORKFLOWS:
        raise SystemExit(f"unknown workflow: {name}; choose from {', '.join(WORKFLOWS)} or all")
    return [name]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Entelechy hero workflow demos")
    parser.add_argument("--workflow", default="all", choices=[*WORKFLOWS, "all"])
    parser.add_argument("--list", action="store_true", help="list workflow cards (default)")
    parser.add_argument("--execute", action="store_true", help="run quality_eval for selected tasks")
    parser.add_argument("--label", default="hero-demo")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    keys = selected(args.workflow)
    if args.execute:
        task_ids: list[str] = []
        for key in keys:
            task_ids.extend(WORKFLOWS[key]["tasks"])
        cmd = [
            sys.executable,
            str(ROOT / "benchmarks" / "quality_eval.py"),
            "--label", args.label,
            "--tasks", ",".join(dict.fromkeys(task_ids)),
        ]
        return subprocess.call(cmd, cwd=str(ROOT))

    cards = {key: WORKFLOWS[key] for key in keys}
    if args.json:
        print(json.dumps(cards, ensure_ascii=False, indent=2))
        return 0
    for key, card in cards.items():
        print(f"\n== {key}: {card['title']} ==")
        print("tasks      :", ", ".join(card["tasks"]))
        print("input      :", card["input"])
        print("deliverable:", card["deliverable"])
        print("acceptance :", card["acceptance"])
        print("demo steps :")
        for i, step in enumerate(card["steps"], 1):
            print(f"  {i}. {step}")
    print("\nExecute with: python scripts/demo_hero_workflows.py --workflow sales|code|research|all --execute")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
