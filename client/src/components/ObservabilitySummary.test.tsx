import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import ObservabilitySummary from "./ObservabilitySummary";

const getObservability = vi.fn();
const updateBudgetConfig = vi.fn();

vi.mock("../api", () => ({
  getObservability: (...args: unknown[]) => getObservability(...args),
  updateBudgetConfig: (...args: unknown[]) => updateBudgetConfig(...args),
}));

const summary = {
  generated_at: 100,
  window: { day_start: 0, day_end: 86400 },
  cost: {
    total: { calls: 3, prompt_tokens: 700, completion_tokens: 200, total_tokens: 900, cost_usd: 0.01, cache_hit_tokens: 600, cache_miss_tokens: 100, cache_hit_rate: 0.857, by_model: { "deepseek-flash": { total_tokens: 900, cost_usd: 0.01 } }, by_session: {} },
    today: { calls: 3, prompt_tokens: 700, completion_tokens: 200, total_tokens: 900, cost_usd: 0.01, cache_hit_tokens: 600, cache_miss_tokens: 100, cache_hit_rate: 0.861, by_model: {}, by_session: {} },
    by_model: { "deepseek-flash": { total_tokens: 900, cost_usd: 0.01 } },
    by_session: {},
  },
  budget: {
    status: "ok",
    reasons: [],
    today: { calls: 3, prompt_tokens: 700, completion_tokens: 200, total_tokens: 900, cost_usd: 0.01, cache_hit_tokens: 600, cache_miss_tokens: 100, cache_hit_rate: 0.861 },
    limits: { max_total_tokens: null, max_cost_usd: null, daily_cost_usd: 5, daily_token_limit: 100000, budget_action: "warn" as const, budget_warn_ratio: 0.8 },
    ratios: { daily_cost: 0.002, daily_tokens: 0.009 },
  },
  runs: { total: 2, by_status: { succeeded: 2 }, recent: [{ run_id: "run_abcdef123456", status: "succeeded", total_tokens: 900, cost_usd: 0.01, cache_hit_rate: 0.861, iterations: 2 }] },
  scorecards: { count: 0 },
};

beforeEach(() => {
  getObservability.mockResolvedValue(summary);
  updateBudgetConfig.mockResolvedValue({ ok: true, settings: summary.budget.limits, status: summary.budget });
});

afterEach(() => vi.clearAllMocks());

describe("ObservabilitySummary", () => {
  it("renders KPI/budget dashboard and saves budget guardrails", async () => {
    render(<ObservabilitySummary />);
    expect(await screen.findByText("运行观测与预算")).toBeInTheDocument();
    expect(screen.getByText("86.1%")).toBeInTheDocument();
    expect(screen.getByText("正常")).toBeInTheDocument();
    expect(screen.getByText("deepseek-flash")).toBeInTheDocument();

    const costInput = screen.getByLabelText("每日费用上限 (USD)");
    fireEvent.change(costInput, { target: { value: "2.5" } });
    fireEvent.click(screen.getByRole("button", { name: "保存预算设置" }));
    await waitFor(() => expect(updateBudgetConfig).toHaveBeenCalled());
    expect(updateBudgetConfig.mock.calls[0][0]).toMatchObject({
      daily_cost_usd: 2.5,
      daily_token_limit: 100000,
      budget_action: "warn",
    });
  });
});
