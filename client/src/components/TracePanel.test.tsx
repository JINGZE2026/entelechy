import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import TracePanel from "./TracePanel";
import { setLocale } from "../i18n/strings";

const getScorecards = vi.fn();
const getRunInspector = vi.fn();
const getSessionRuns = vi.fn();
const getObservability = vi.fn();

vi.mock("../api", () => ({
  getScorecards: (...args: unknown[]) => getScorecards(...args),
  getRunInspector: (...args: unknown[]) => getRunInspector(...args),
  getSessionRuns: (...args: unknown[]) => getSessionRuns(...args),
  getObservability: (...args: unknown[]) => getObservability(...args),
  updateBudgetConfig: vi.fn(),
}));

const SCORECARDS = {
  count: 1,
  scorecards: [
    {
      label: "1.3.0",
      overall_score: 0.927,
      suite: "five-bench",
      version: "1.3.0",
      model: "deepseek-chat",
      tasks: [
        { id: "paper_rag", status: "succeeded", score: 0.91, elapsed_s: 12.3 },
        { id: "code_fix", status: "failed", score: 0.4, elapsed_s: 8.1 },
      ],
    },
  ],
};

const INSPECTOR = {
  run_id: "run_demo_123456",
  status: "succeeded",
  spec: { tool_profile: "core", task_preview: "检查轨迹" },
  summary: {
    turn_count: 2,
    tool_call_count: 1,
    tool_error_count: 0,
    total_tool_duration_ms: 420,
    event_counts: { "model.response": 2 },
    quality_passed: true,
    has_execution_report: true,
  },
  schema: { tool_count: 113, tool_names: ["file_read"], serialized_chars: 54321 },
  turns: [
    {
      iteration: 1,
      seq: 4,
      model_info: { profile: "core" },
      tool_call_count: 1,
      prompt: {
        message_count: 2,
        messages: [
          { seq: 1, role: "system", content_preview: "你是助手" },
          { seq: 2, role: "user", content_preview: "检查轨迹" },
        ],
      },
      tools: [
        {
          invocation_id: "inv1",
          tool_name: "file_read",
          status: "succeeded",
          arguments_preview: '{"path": "a.md"}',
          result_preview: "hello",
          duration_ms: 420,
        },
      ],
    },
    {
      iteration: 2,
      seq: 8,
      model_info: { profile: "core" },
      tool_call_count: 0,
      prompt: { message_count: 4, messages: [] },
      tools: [],
    },
  ],
};

const OBSERVABILITY = {
  generated_at: 0,
  window: { day_start: 0, day_end: 86400 },
  cost: {
    total: { calls: 0, prompt_tokens: 0, completion_tokens: 0, total_tokens: 0, cost_usd: 0, cache_hit_tokens: 0, cache_miss_tokens: 0, cache_hit_rate: 0, by_model: {}, by_session: {} },
    today: { calls: 0, prompt_tokens: 0, completion_tokens: 0, total_tokens: 0, cost_usd: 0, cache_hit_tokens: 0, cache_miss_tokens: 0, cache_hit_rate: 0, by_model: {}, by_session: {} },
    by_model: {},
    by_session: {},
  },
  budget: {
    status: "ok",
    reasons: [],
    today: { calls: 0, prompt_tokens: 0, completion_tokens: 0, total_tokens: 0, cost_usd: 0, cache_hit_tokens: 0, cache_miss_tokens: 0, cache_hit_rate: 0 },
    limits: { max_total_tokens: null, max_cost_usd: null, daily_cost_usd: null, daily_token_limit: null, budget_action: "warn", budget_warn_ratio: 0.8 },
    ratios: { daily_cost: 0, daily_tokens: 0 },
  },
  runs: { total: 0, by_status: {}, recent: [] },
  scorecards: { count: 0 },
};

beforeEach(() => {
  getScorecards.mockResolvedValue(SCORECARDS);
  getRunInspector.mockResolvedValue(INSPECTOR);
  getSessionRuns.mockResolvedValue({ session_id: "s1", runs: [] });
  getObservability.mockResolvedValue(OBSERVABILITY);
});

afterEach(() => {
  setLocale("zh-CN");
  vi.clearAllMocks();
});

describe("TracePanel", () => {
  it("renders scorecards and empty trace state", async () => {
    render(<TracePanel onClose={() => {}} />);
    expect(await screen.findByText("1.3.0")).toBeInTheDocument();
    expect(screen.getByText("92.7%")).toBeInTheDocument();
    expect(screen.getByText("paper_rag")).toBeInTheDocument();
    expect(screen.getByText("成功")).toBeInTheDocument();
    expect(screen.getByText("失败")).toBeInTheDocument();
    expect(screen.getByText("输入 run_id 或选择一次运行，查看逐轮轨迹")).toBeInTheDocument();
  });

  it("loads an inspector on demand and shows turns, tools and schema", async () => {
    render(<TracePanel onClose={() => {}} />);
    const input = screen.getByLabelText("Run ID");
    fireEvent.change(input, { target: { value: "run_demo_123456" } });
    fireEvent.click(screen.getByRole("button", { name: "查看轨迹" }));
    expect(await screen.findByText("第 1 轮")).toBeInTheDocument();
    expect(getRunInspector).toHaveBeenCalledWith("run_demo_123456", { includeSchema: true });
    expect(screen.getByText("通过")).toBeInTheDocument();
    expect(screen.getByText("113 个工具")).toBeInTheDocument();
    expect(screen.getByText("file_read")).toBeInTheDocument();
    expect(screen.getByText('{"path": "a.md"}')).toBeInTheDocument();
    expect(screen.getByText("hello")).toBeInTheDocument();
    expect(screen.getAllByText("耗时 420 ms").length).toBeGreaterThanOrEqual(2);
    expect(screen.getByText("本轮无工具调用")).toBeInTheDocument();

    fireEvent.click(screen.getByText("查看 Prompt 消息"));
    expect(screen.getByText("检查轨迹")).toBeInTheDocument();
  });

  it("auto-inspects the latest run of the active session", async () => {
    getSessionRuns.mockResolvedValue({
      session_id: "s1",
      runs: [{ run_id: "run_demo_123456", status: "succeeded" }],
    });
    render(<TracePanel onClose={() => {}} sessionId="s1" />);
    await waitFor(() => expect(getSessionRuns).toHaveBeenCalledWith("s1"));
    expect(await screen.findByText("第 1 轮")).toBeInTheDocument();
    expect(getRunInspector).toHaveBeenCalledWith("run_demo_123456", { includeSchema: true });
  });

  it("surfaces load errors", async () => {
    getRunInspector.mockRejectedValue(new Error("run not found"));
    render(<TracePanel onClose={() => {}} />);
    fireEvent.change(screen.getByLabelText("Run ID"), { target: { value: "missing" } });
    fireEvent.click(screen.getByRole("button", { name: "查看轨迹" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("加载失败：run not found");
  });

  it("localizes to en-US", async () => {
    setLocale("en-US");
    render(<TracePanel onClose={() => {}} />);
    expect(await screen.findByText("Trace inspector")).toBeInTheDocument();
    expect(screen.getByText("Benchmark scorecards")).toBeInTheDocument();
    expect(screen.getByText("Succeeded")).toBeInTheDocument();
  });
});
