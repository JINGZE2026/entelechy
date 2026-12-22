"""Generate the deterministic self-evolution task suite (v1).

Four task families, each with train/test splits, every case deterministic:
the input files are generated here with known values, so the expected answer
is precomputable and scored exactly (substring + regex), independent of the LLM.

Families:
  A data-analysis  : CSV -> rows / mean(price) / max(price)   [read + compute]
  B doc-extraction : markdown doc -> TITLE / DATE / PRICE / QTY [read + extract]
  C text-numbers   : passage -> NUM_COUNT / NUM_SUM / MAX_NUM  [parse numbers]
  D code-solve     : code_execute -> RESULT (sum of squares)   [write + run code]

Usage:
    python benchmarks/generate_task_suite.py --seed 0
"""
from __future__ import annotations

import argparse
import json
import random
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
DATA_DIR = HERE / "task_suite" / "data"
OUT_JSONL = HERE / "task_suite" / "task_suite_v1.jsonl"

FAMILIES = ("data-analysis", "doc-extraction", "text-numbers", "code-solve")
TRAIN_N = 3
TEST_N = 3


def _rand_round(x: float, nd: int = 2) -> float:
    return round(x + 1e-9, nd)


def _grounding_tools(family: str) -> list[str]:
    """Tools whose use is required for a grounded (non-hallucinated) answer."""
    if family == "data-analysis":
        return ["read_file", "analyze_spreadsheet", "file_read", "code_execute", "csv_to_json"]
    if family == "doc-extraction":
        return ["read_file", "file_read", "process_document", "code_execute"]
    if family == "text-numbers":
        return ["code_execute", "text_extract_keywords", "read_file"]
    return ["code_execute"]  # code-solve


# ---------------------------------------------------------------- family A
def gen_csv(path: Path, seed: int, rng: random.Random) -> dict:
    rows = rng.randint(6, 12)
    prices = [rng.randint(1, 100) for _ in range(rows)]  # integers -> exact sums
    qtys = [rng.randint(1, 50) for _ in range(rows)]
    cats = [rng.choice(["A", "B", "C"]) for _ in range(rows)]
    lines = ["id,category,price,qty"]
    for i in range(rows):
        lines.append(f"{i+1},{cats[i]},{prices[i]},{qtys[i]}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return {"rows": rows, "sum_price": sum(prices), "max_price": max(prices)}


def prompt_a(path: Path, expected: dict) -> dict:
    return {
        "prompt": (
            f"请读取文件 {path}（CSV，首行为表头 id,category,price,qty）。统计并严格按以下格式输出：\n"
            f"ROWS={expected['rows']}（数据行数）\n"
            f"SUM={expected['sum_price']}（price 列所有整数的总和）\n"
            f"MAX={expected['max_price']}（price 最大值）\n"
            "三行都要以 ROWS= / SUM= / MAX= 开头，不要输出其他内容。"
        ),
        "required_substrings": ["ROWS=", "SUM=", "MAX="],
        "answer_regex": (
            rf"ROWS\s*=\s*{expected['rows']}\b[\s\S]*?SUM\s*=\s*{expected['sum_price']}\b"
            rf"[\s\S]*?MAX\s*=\s*{expected['max_price']}\b"
        ),
        "required_tools": [],
    }


# ---------------------------------------------------------------- family B
def gen_doc(path: Path, seed: int, rng: random.Random) -> dict:
    title = f"Report-{rng.randint(100, 999)}"
    date = f"2026-{rng.randint(1, 12):02d}-{rng.randint(1, 28):02d}"
    price = f"{rng.randint(10, 99)}.{rng.randint(0, 9)}{rng.randint(0, 9)}"
    qty = rng.randint(1, 20)
    body = (
        f"# {title}\n\n"
        f"- Author: Zhang San\n"
        f"- Date: {date}\n\n"
        f"## Summary\n"
        f"The unit price is {price} CNY and the stock quantity is {qty} units.\n"
        f"## Notes\nThis is a benchmark document generated for field extraction.\n"
    )
    path.write_text(body, encoding="utf-8")
    return {"title": title, "date": date, "price": price, "qty": qty}


def prompt_b(path: Path, expected: dict) -> dict:
    return {
        "prompt": (
            f"请读取文件 {path}（Markdown 文档）。提取并严格按以下格式输出：\n"
            f"TITLE={expected['title']}\n"
            f"DATE={expected['date']}\n"
            f"PRICE={expected['price']}\n"
            f"QTY={expected['qty']}\n"
            "四行都要以 TITLE= / DATE= / PRICE= / QTY= 开头，不要输出其他内容。"
        ),
        "required_substrings": ["TITLE=", "DATE=", "PRICE=", "QTY="],
        "answer_regex": (
            rf"TITLE\s*=\s*{expected['title']}[\s\S]*?DATE\s*=\s*{expected['date']}"
            rf"[\s\S]*?PRICE\s*=\s*{expected['price']}[\s\S]*?QTY\s*=\s*{expected['qty']}"
        ),
        "required_tools": [],
    }


# ---------------------------------------------------------------- family C
def gen_text(path: Path, rng: random.Random) -> dict:
    nums = [rng.randint(1, 99) for _ in range(rng.randint(5, 9))]
    # Passage contains ONLY the target integers (no day/price counters), so the
    # "all integers appearing" spec is unambiguous.
    listing = ", ".join(str(n) for n in nums)
    passage = (
        "Quarterly sales report. The recorded daily figures (in units) were "
        f"{listing} respectively. All figures are whole numbers; ignore any "
        "non-numeric words in this report."
    )
    path.write_text(passage, encoding="utf-8")
    return {
        "passage": passage,
        "count": len(nums),
        "sum": sum(nums),
        "max": max(nums),
    }


def prompt_c(path: Path, expected: dict) -> dict:
    return {
        "prompt": (
            f"请读取文件 {path}（纯文本报告）。提取其中所有出现的整数，并严格按格式输出：\n"
            f"NUM_COUNT={expected['count']}（出现的整数个数）\n"
            f"NUM_SUM={expected['sum']}（这些整数的总和）\n"
            f"MAX_NUM={expected['max']}（最大整数）\n"
            "三行都要以 NUM_COUNT= / NUM_SUM= / MAX_NUM= 开头，不要输出其他内容。"
        ),
        "required_substrings": ["NUM_COUNT=", "NUM_SUM=", "MAX_NUM="],
        "answer_regex": (
            rf"NUM_COUNT\s*=\s*{expected['count']}\b[\s\S]*?NUM_SUM\s*=\s*{expected['sum']}\b"
            rf"[\s\S]*?MAX_NUM\s*=\s*{expected['max']}\b"
        ),
        "required_tools": [],
    }


# ---------------------------------------------------------------- family D
def solve(n: int) -> int:
    return n * (n + 1) * (2 * n + 1) // 6


def gen_code(rng: random.Random) -> dict:
    n = rng.randint(4, 20)
    return {"n": n, "result": solve(n)}


def prompt_d(expected: dict) -> dict:
    return {
        "prompt": (
            f"使用 code_execute 工具运行 Python，计算 1 到 {expected['n']}（含）所有整数的平方和。"
            f"严格按格式输出：\nRESULT={expected['result']}\n"
            "以 RESULT= 开头，不要输出其他内容。"
        ),
        "required_substrings": ["RESULT="],
        "answer_regex": rf"RESULT\s*=\s*{expected['result']}\b",
        "required_tools": ["code_execute"],
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", type=int, default=0)
    args = ap.parse_args()
    rng = random.Random(args.seed)
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    records: list[dict] = []

    for fam in FAMILIES:
        fam_dir = DATA_DIR / fam
        fam_dir.mkdir(parents=True, exist_ok=True)
        for split, n in (("train", TRAIN_N), ("test", TEST_N)):
            for i in range(1, n + 1):
                case_id = f"{fam}/{split}-{i}"
                if fam == "data-analysis":
                    p = fam_dir / f"{split}-{i}.csv"
                    exp = gen_csv(p, args.seed, rng)
                    t = prompt_a(p, exp)
                elif fam == "doc-extraction":
                    p = fam_dir / f"{split}-{i}.md"
                    exp = gen_doc(p, args.seed, rng)
                    t = prompt_b(p, exp)
                elif fam == "text-numbers":
                    p = fam_dir / f"{split}-{i}.txt"
                    exp = gen_text(p, rng)
                    t = prompt_c(p, exp)
                else:
                    exp = gen_code(rng)
                    t = prompt_d(exp)
                records.append({
                    "id": case_id,
                    "prompt": t["prompt"],
                    "category": fam,
                    "mode": "agent",
                    "required_substrings": t["required_substrings"],
                    "forbidden_substrings": [],
                    "answer_regex": t["answer_regex"],
                    "required_tools": t["required_tools"],
                    "forbidden_tools": [],
                    "max_iterations": 15,
                    "timeout_seconds": 240.0,
                    "metadata": {"family": fam, "split": split, "expected": exp,
                                 "grounding_tools": _grounding_tools(fam)},
                })

    OUT_JSONL.parent.mkdir(parents=True, exist_ok=True)
    with OUT_JSONL.open("w", encoding="utf-8") as f:
        for r in records:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    print(f"wrote {len(records)} cases -> {OUT_JSONL}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
