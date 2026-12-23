import { describe, expect, it } from "vitest";
import { approvalActionLabel, approvalImpact, buildActivity, initialNarrative, narrativeFromPlan, turnNarrative } from "./activity";
import type { Turn } from "../types";

function makeTurn(over: Partial<Turn>): Turn {
  return { id: "t1", role: "assistant", content: "", steps: [], ...over };
}

describe("activity narrative", () => {
  it("gives an immediate plan sentence by intent", () => {
    expect(initialNarrative("帮我制作一个招生ppt")).toContain("收集所需资料");
    expect(initialNarrative("做一份行业调研报告")).toContain("检索并核对公开资料");
    expect(initialNarrative("修复这个 bug 并跑测试")).toContain("梳理代码与依赖");
  });

  it("turns structured milestones into a concrete plan sentence", () => {
    expect(narrativeFromPlan({
      task_type: "research",
      goal: "g",
      milestones: [
        { id: "1", title: "收集数据", status: "pending" },
        { id: "2", title: "分析数据", status: "pending" },
        { id: "3", title: "生成 PPT", status: "pending" },
      ],
    })).toBe("我会先收集数据，再分析数据，最后生成 PPT。");
    expect(narrativeFromPlan({ task_type: "research", goal: "g", milestones: [] })).toBe("g");
    expect(turnNarrative(makeTurn({ narrative: "自定义叙述", plan: { task_type: "general", goal: "g", milestones: [{ id: "1", title: "A", status: "pending" }] } }))).toBe("自定义叙述");
  });
});

describe("buildActivity", () => {
  it("groups by phase, humanizes tools, summarizes results, annotates retries and hides raw payloads in meta", () => {
    const turn = makeTurn({
      streaming: true,
      steps: [
        { kind: "thought", text: "先搜索再抓取页面", phase: "understanding" },
        { kind: "action", tool: "web_search", args: { query: "新疆财经大学 招生简章" }, phase: "executing" },
        { kind: "observation", text: JSON.stringify({ results: [{ title: "a" }, { title: "b" }] }), phase: "executing" },
        { kind: "action", tool: "web_search", args: { query: "新疆财经大学 招生简章" }, phase: "executing" },
        { kind: "observation", text: JSON.stringify({ results: [{ title: "a" }] }), phase: "executing" },
        { kind: "action", tool: "web_fetch", args: { url: "https://www.xjufe.edu.cn/xbzs.htm" }, phase: "executing" },
        { kind: "error", text: "HTTP 404", phase: "executing" },
      ],
    });
    const { groups } = buildActivity(turn, true);
    expect(groups.map((g) => g.title)).toEqual(["理解任务", "检索与阅读资料"]);
    const rows = groups[1].rows;
    expect(rows).toHaveLength(3);
    expect(rows[0].label).toBe("搜索「新疆财经大学 招生简章」");
    expect(rows[0].meta).toBe("参考 2 篇资料");
    expect(rows[0].status).toBe("ok");
    expect(rows[1].label).toBe("搜索「新疆财经大学 招生简章」");
    expect(rows[1].meta).toBe("重试 2 · 参考 1 篇资料");
    expect(rows[2].label).toBe("读取网页 www.xjufe.edu.cn/xbzs.htm");
    expect(rows[2].status).toBe("err");
    expect(rows[2].meta).toBe("失败：目标站点 404（可换来源）");
    expect(rows[2].result).toBe("HTTP 404");
    expect(groups[1].status).toBe("err");
    expect(groups[1].done).toBe(2);
    expect(groups[1].total).toBe(3);
  });

  it("humanizes file, document, command and browser tools", () => {
    const turn = makeTurn({
      steps: [
        { kind: "action", tool: "read_file", args: { path: "/proj/notes/a.md" }, phase: "executing" },
        { kind: "observation", text: "hello world", phase: "executing" },
        { kind: "action", tool: "make_pptx", args: { path: "/out/招生计划.pptx" }, phase: "executing" },
        { kind: "observation", text: JSON.stringify({ success: true, slides: 12 }), phase: "executing" },
        { kind: "action", tool: "run_command", args: { command: "pytest -q" }, phase: "executing" },
        { kind: "observation", text: JSON.stringify({ success: true }), phase: "executing" },
        { kind: "action", tool: "browser_open", args: { url: "https://www.xjufe.edu.cn/" }, phase: "executing" },
        { kind: "observation", text: JSON.stringify({ success: true }), phase: "executing" },
      ],
    });
    const labels = buildActivity(turn, false).groups.flatMap((g) => g.rows.map((r) => [r.label, r.meta]));
    expect(labels[0]).toEqual(["读取文件 a.md", "11 字"]);
    expect(labels[1]).toEqual(["生成演示文稿 招生计划.pptx", "12 页"]);
    expect(labels[2]).toEqual(["执行命令 pytest -q", "已完成"]);
    expect(labels[3]).toEqual(["打开网页 www.xjufe.edu.cn", "已完成"]);
  });

  it("surfaces approvals in chronological order with specific impact copy", () => {
    const pending = {
      tool: "web_fetch",
      arguments: { url: "https://www.xjufe.edu.cn/xbzs.htm", max_length: 15000 },
      status: "pending" as const,
      request_id: "req-1",
      reason: "该工具将执行可能影响项目或外部环境的操作。",
    };
    const turn = makeTurn({
      steps: [{ kind: "approval", tool: "web_fetch", args: pending.arguments, request_id: "req-1", phase: "authorization" }],
      authorization: pending,
      authorizations: [pending],
    });
    const { groups, current } = buildActivity(turn, false);
    expect(groups[0].title).toBe("等待确认");
    expect(groups[0].rows[0].status).toBe("pending");
    expect(groups[0].rows[0].label).toBe("读取网页 www.xjufe.edu.cn/xbzs.htm");
    expect(current?.kind).toBe("approval");
    expect(approvalActionLabel("web_fetch", { url: "https://www.xjufe.edu.cn/" })).toBe("读取网页 www.xjufe.edu.cn");
    expect(approvalImpact("web_fetch", { url: "https://www.xjufe.edu.cn/" })).toContain("www.xjufe.edu.cn");
    expect(approvalImpact("run_command", { command: "rm -rf build" })).toContain("rm -rf build");

    const approved = makeTurn({ ...turn, authorization: { ...pending, status: "approved" }, authorizations: [{ ...pending, status: "approved" }] });
    expect(buildActivity(approved, false).groups[0].rows[0].status).toBe("ok");
  });

  it("keeps orphan observations readable instead of exposing raw JSON as the only view", () => {
    const turn = makeTurn({
      steps: [{ kind: "observation", text: JSON.stringify({ results: [1, 2, 3] }), phase: "executing" }],
    });
    const rows = buildActivity(turn, false).groups.flatMap((g) => g.rows);
    expect(rows[0].label).toBe("查看返回结果");
    expect(rows[0].meta).toBe("3 条结果");
    expect(rows[0].result).toContain("results");
  });
});
