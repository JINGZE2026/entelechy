"""Generate the harder task suite v3 (dirty-data + multi-file, supplemental).

v2 (data-pipeline, composite-doc) still saturated at 1.00 baseline on the
evaluated models: multi-step *clean* tasks are solved outright by current
frontier models. v3 targets the failure modes clean tasks do not contain:

  G dirty-pipeline  : a dirty CSV with comment lines (#), missing-value rows
                      (N/A / empty), and a distracting column; the agent must
                      decide which rows are valid before aggregating.
  H multi-file-join : THREE files (orders + prices + conditional rules) must be
                      read, joined, and combined with per-category discounts and
                      a tax condition; amount parsing (with $ / decimal) and
                      cross-file matching are part of the difficulty.

Both require a grounded multi-step tool chain *and* data judgement, so baseline
pass rates are expected well below 1.00, giving the gate/transfer measurement
headroom. Every case is deterministic with precomputed golden answers.

Usage:
    python benchmarks/generate_task_suite_v3.py --seed 0
"""
from __future__ import annotations

import argparse
import json
import random
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
DATA_DIR = HERE / "task_suite" / "data_v3"
OUT_JSONL = HERE / "task_suite" / "task_suite_v3.jsonl"

FAMILIES = ("dirty-pipeline", "multi-file-join")
TRAIN_N = 3
TEST_N = 3


def _grounding_tools(family: str) -> list[str]:
    if family == "dirty-pipeline":
        return ["read_file", "file_read", "analyze_spreadsheet", "code_execute", "csv_to_json"]
    return ["read_file", "file_read", "process_document", "code_execute", "json_query"]


# ---------------------------------------------------------------- family G
def gen_dirty_pipeline(path: Path, rng: random.Random) -> dict:
    cats = ["A", "B", "C"]
    valid: dict[str, list[tuple[int, int]]] = {c: [] for c in cats}   # (price, qty)
    lines = ["# monthly sales report", "id,category,price,qty,note"]
    idx = 1
    for c in cats:
        for _ in range(rng.randint(2, 3)):
            p = rng.randint(5, 60)
            q = rng.randint(1, 8)
            valid[c].append((p, q))
            lines.append(f"{idx},{c},{p},{q},n{idx}")
            idx += 1
        # inject one dirty row per category: either a missing price, a missing
        # qty, or a N/A value (always invalid -> must be skipped)
        kind = rng.choice(["na_price", "empty_qty", "na_qty"])
        if kind == "na_price":
            lines.append(f"{idx},{c},N/A,{rng.randint(1, 8)},n{idx}")
        elif kind == "empty_qty":
            lines.append(f"{idx},{c},{rng.randint(5, 60)},,n{idx}")
        else:
            lines.append(f"{idx},{c},{rng.randint(5, 60)},N/A,n{idx}")
        idx += 1
    # a couple of comment lines interleaved
    out: list[str] = []
    for i, l in enumerate(lines):
        out.append(l)
        if i in (2, 6):
            out.append("# weekend batch (ignore)")
    path.write_text("\n".join(out) + "\n", encoding="utf-8")
    agg: dict[str, dict] = {}
    for c in cats:
        ps = [p for (p, _) in valid[c]]
        qs = [q for (_, q) in valid[c]]
        agg[c] = {"sum": sum(ps), "avg": f"{round(sum(qs) / len(qs), 2):.2f}"}
    return {"cats": cats, "agg": agg, "valid_rows": sum(len(v) for v in valid.values()),
            "total_rows": idx - 1}


def prompt_dirty_pipeline(path: Path, expected: dict) -> dict:
    lines = []
    for c in expected["cats"]:
        a = expected["agg"][c]
        lines.append(f"CAT_{c}_SUM={a['sum']}（{c} 类有效行 price 总和）")
        lines.append(f"CAT_{c}_AVG={a['avg']}（{c} 类有效行 qty 平均值，保留 2 位小数）")
    req = []
    for c in expected["cats"]:
        req += [f"CAT_{c}_SUM=", f"CAT_{c}_AVG="]
    regex = r"[\s\S]*?".join(
        [rf"CAT_{c}_SUM\s*=\s*{expected['agg'][c]['sum']}\b[\s\S]*?CAT_{c}_AVG\s*=\s*{expected['agg'][c]['avg']}\b"
         for c in expected["cats"]]
    )
    return {
        "prompt": (
            f"请读取文件 {path}（CSV）。该文件包含脏数据，规则如下：\n"
            "- 以 # 开头的行是注释行，必须忽略\n"
            "- price 或 qty 列为 N/A 或为空的行是无效行，必须忽略\n"
            "- note 列是无关干扰数据，请忽略\n"
            f"任务：对每一类（A、B、C），只统计【有效行】：\n"
            "- 该类有效行 price 列所有整数的总和\n"
            "- 该类有效行 qty 列的平均值（保留 2 位小数，四舍五入）\n"
            "严格按以下格式输出（每类两行，顺序不限，不要输出其他内容）：\n"
            + "\n".join(lines) + "\n"
            "每行都必须以 CAT_ 开头，值必须来自对文件的实际统计。"
        ),
        "required_substrings": req,
        "answer_regex": regex,
        "required_tools": [],
    }


# ---------------------------------------------------------------- family H
def gen_multi_file_join(o_path: Path, p_path: Path, r_path: Path, rng: random.Random) -> dict:
    # 3 items: two in category A (20% off), one in category B (no discount)
    cats = {"item1": "A", "item2": "A", "item3": "B"}
    prices = {"item1": rng.randint(8, 40) + rng.choice([0.5, 0.0]), "item2": rng.randint(8, 40) + 0.0,
              "item3": rng.randint(4, 20) + rng.choice([0.5, 0.0])}
    qtys = {"item1": rng.randint(1, 4), "item2": rng.randint(1, 3), "item3": rng.randint(1, 5)}
    discount = {"A": 0.8, "B": 1.0}
    tax_threshold = 20.0
    tax_rate = 0.05

    # orders.csv
    o_lines = ["item_id,qty"]
    for it in ["item1", "item2", "item3"]:
        o_lines.append(f"{it},{qtys[it]}")
    o_path.write_text("\n".join(o_lines) + "\n", encoding="utf-8")
    # prices.md (messy formatting with $)
    p_lines = ["Price list (all prices in USD):"]
    for it in ["item1", "item2", "item3"]:
        p_lines.append(f"- {it}: ${prices[it]:.2f}")
    p_path.write_text("\n".join(p_lines) + "\n", encoding="utf-8")
    # rules.txt
    r_lines = [
        "Rules:",
        "Category A (item1, item2): 20% off the list price.",
        "Category B (item3): no discount.",
        "Any item whose line total (qty x price, BEFORE discount) exceeds $20 "
        f"pays {int(tax_rate * 100)}% tax on its discounted total; others pay no tax.",
    ]
    r_path.write_text("\n".join(r_lines) + "\n", encoding="utf-8")

    totals = []
    for it in ["item1", "item2", "item3"]:
        subtotal = qtys[it] * prices[it]
        after_discount = round(subtotal * discount[cats[it]], 2)
        if subtotal > tax_threshold:
            after_discount = round(after_discount * (1 + tax_rate), 2)
        totals.append(after_discount)
    grand = round(sum(totals), 2)
    return {"items": list(cats.keys()), "totals": totals, "grand": f"{grand:.2f}"}


def prompt_multi_file_join(o_path: Path, p_path: Path, r_path: Path, expected: dict) -> dict:
    g = expected["grand"]
    return {
        "prompt": (
            f"请读取三个文件：订单 {o_path}（CSV：item_id,qty）、价目表 {p_path}"
            f"（每行一条 “- itemN: $XX.XX”）、规则 {r_path}。\n"
            "任务：\n"
            "1. 对每个商品，用订单中的 qty 乘以价目表中的单价得到行小计（单价已含 $ 符号）\n"
            "2. 按规则应用折扣（Category A 打 8 折，Category B 无折扣）\n"
            "3. 行小计（折扣前）超过 $20 的商品，对其折后价加 5% 税；未超过则不加税\n"
            "4. 将所有商品最终应付金额相加，得到订单总金额\n"
            "严格按以下格式输出（只输出一行，不要输出其他内容）：\n"
            f"TOTAL={g}\n"
            "TOTAL= 后必须是保留 2 位小数的总金额数字。"
        ),
        "required_substrings": [f"TOTAL={g}"],
        "answer_regex": rf"TOTAL\s*=\s*{g}\b",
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
                if fam == "dirty-pipeline":
                    p = fam_dir / f"{split}-{i}.csv"
                    exp = gen_dirty_pipeline(p, rng)
                    t = prompt_dirty_pipeline(p, exp)
                else:
                    op = fam_dir / f"{split}-{i}-orders.csv"
                    pp = fam_dir / f"{split}-{i}-prices.md"
                    rp = fam_dir / f"{split}-{i}-rules.txt"
                    exp = gen_multi_file_join(op, pp, rp, rng)
                    t = prompt_multi_file_join(op, pp, rp, exp)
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
