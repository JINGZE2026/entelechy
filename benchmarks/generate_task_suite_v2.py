"""Generate the harder self-evolution task suite (v2, supplemental).

Two additional task families designed to break the v1 ceiling effect
(v1 baseline pass rates are 1.00 on all four families):

  E data-pipeline   : read CSV -> group by category -> per-category SUM(price)
                      and AVG(qty) with a distracting column   [multi-step]
  F composite-doc   : read TWO files (prices + discount rules) -> per-category
                      discounted totals                          [multi-file]

Both require a grounded tool chain (read + compute) and several steps, so a
plausible baseline sits below 1.00, giving the transfer/gate measurement
headroom. Every case is deterministic: expected values are precomputed here.

Usage:
    python benchmarks/generate_task_suite_v2.py --seed 0
"""
from __future__ import annotations

import argparse
import json
import random
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
DATA_DIR = HERE / "task_suite" / "data_v2"
OUT_JSONL = HERE / "task_suite" / "task_suite_v2.jsonl"

FAMILIES = ("data-pipeline", "composite-doc")
TRAIN_N = 3
TEST_N = 3


def _grounding_tools(family: str) -> list[str]:
    if family == "data-pipeline":
        return ["read_file", "file_read", "analyze_spreadsheet", "code_execute", "csv_to_json"]
    return ["read_file", "file_read", "process_document", "code_execute", "json_query"]  # composite-doc


# ---------------------------------------------------------------- family E
def gen_pipeline(path: Path, rng: random.Random) -> dict:
    cats = ["A", "B", "C"]
    rows: list[tuple[str, int, int]] = []
    for c in cats:
        for _ in range(rng.randint(2, 4)):
            rows.append((c, rng.randint(1, 100), rng.randint(1, 20)))
    lines = ["id,category,price,qty,note"]
    for i, (c, p, q) in enumerate(rows):
        lines.append(f"{i+1},{c},{p},{q},n{i}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    agg: dict[str, dict] = {}
    for c in cats:
        ps = [p for (cc, p, _) in rows if cc == c]
        qs = [q for (cc, _, q) in rows if cc == c]
        agg[c] = {"sum": sum(ps), "avg": f"{round(sum(qs) / len(qs), 2):.2f}"}
    return {"cats": cats, "agg": agg, "rows": len(rows)}


def prompt_pipeline(path: Path, expected: dict) -> dict:
    lines = []
    for c in expected["cats"]:
        a = expected["agg"][c]
        lines.append(f"CAT_{c}_SUM={a['sum']}（{c} 类 price 总和）")
        lines.append(f"CAT_{c}_AVG={a['avg']}（{c} 类 qty 平均值，保留 2 位小数）")
    req = []
    for c in expected["cats"]:
        req += [f"CAT_{c}_SUM=", f"CAT_{c}_AVG="]
    regex = r"[\s\S]*?".join(
        [rf"CAT_{c}_SUM\s*=\s*{expected['agg'][c]['sum']}\b[\s\S]*?CAT_{c}_AVG\s*=\s*{expected['agg'][c]['avg']}\b"
         for c in expected["cats"]]
    )
    return {
        "prompt": (
            f"请读取文件 {path}（CSV，首行为表头 id,category,price,qty,note；note 列为无关干扰数据，请忽略）。\n"
            "任务：按 category 分组统计。对每一类（A、B、C）：\n"
            "- 该类 price 列所有整数的总和\n"
            "- 该类 qty 列的平均值（保留 2 位小数，四舍五入）\n"
            "严格按以下格式输出（每类两行，顺序不限，不要输出其他内容）：\n"
            + "\n".join(lines) + "\n"
            "每行都必须以 CAT_ 开头，值必须来自对文件的实际统计。"
        ),
        "required_substrings": req,
        "answer_regex": regex,
        "required_tools": [],
    }


# ---------------------------------------------------------------- family F
def gen_composite(prices_path: Path, rules_path: Path, rng: random.Random) -> dict:
    cats = ["A", "B", "C"]
    discounts = {"A": round(rng.uniform(0.7, 0.9), 2), "B": round(rng.uniform(0.8, 0.95), 2),
                 "C": 1.0}
    items: dict[str, list[int]] = {c: [] for c in cats}
    for c in cats:
        for _ in range(rng.randint(2, 3)):
            items[c].append(rng.randint(10, 90))
    # prices file: item, CATEGORY, price
    p_lines = ["item,category,price"]
    idx = 1
    for c in cats:
        for pr in items[c]:
            p_lines.append(f"item{idx},{c},{pr}")
            idx += 1
    prices_path.write_text("\n".join(p_lines) + "\n", encoding="utf-8")
    # rules file: human-readable discount rules
    r_lines = []
    for c in cats:
        d = discounts[c]
        pct = int(round((1 - d) * 100))
        if pct == 0:
            r_lines.append(f"Category {c}: no discount (full price).")
        else:
            r_lines.append(f"Category {c}: {pct}% off the list price.")
    rules_path.write_text("\n".join(r_lines) + "\n", encoding="utf-8")
    expected = {}
    for c in cats:
        total = round(sum(items[c]) * discounts[c], 2)
        expected[c] = {"final": f"{total:.2f}", "discount": discounts[c]}
    return {"cats": cats, "expected": expected}


def prompt_composite(prices_path: Path, rules_path: Path, expected: dict) -> dict:
    exp = expected["expected"]
    lines = [f"CAT_{c}_FINAL={exp[c]['final']}" for c in expected["cats"]]
    req = [f"CAT_{c}_FINAL=" for c in expected["cats"]]
    regex = r"[\s\S]*?".join(
        [rf"CAT_{c}_FINAL\s*=\s*{exp[c]['final']}\b" for c in expected["cats"]]
    )
    return {
        "prompt": (
            f"请读取两个文件：商品价目表 {prices_path}（CSV，表头 item,category,price）"
            f"和折扣规则 {rules_path}（每行一条“Category X: N% off”规则）。\n"
            "任务：对每一类（A、B、C），将该类所有商品 price 相加得到原价总和，"
            "再按规则中该类折扣计算最终应付总价（折后价，保留 2 位小数，四舍五入）。\n"
            "严格按以下格式输出（每类一行，不要输出其他内容）：\n"
            + "\n".join(lines) + "\n"
            "每行都必须以 CAT_ 开头，值必须来自对两个文件的实际计算。"
        ),
        "required_substrings": req,
        "answer_regex": regex,
        "required_tools": [],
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
                if fam == "data-pipeline":
                    p = fam_dir / f"{split}-{i}.csv"
                    exp = gen_pipeline(p, rng)
                    t = prompt_pipeline(p, exp)
                else:
                    pp = fam_dir / f"{split}-{i}-prices.csv"
                    rp = fam_dir / f"{split}-{i}-rules.txt"
                    exp = gen_composite(pp, rp, rng)
                    t = prompt_composite(pp, rp, exp)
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
