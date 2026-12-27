import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import AutomationsPanel from "./AutomationsPanel";

vi.mock("../api", () => ({
  getAutomations: vi.fn().mockResolvedValue({
    count: 1,
    automations: [
      {
        id: "a1",
        name: "每日简报",
        prompt: "整理今天的日程",
        schedule_type: "daily",
        hour: 9,
        minute: 0,
        enabled: true,
        notify: true,
        notify_channel: "feishu",
        next_run_iso: new Date(Date.now() + 3600_000).toISOString(),
        last_run_iso: new Date(Date.now() - 600_000).toISOString(),
        last_status: "error",
        runs: [{ run_at: new Date().toISOString(), status: "error", output: "", error: "模型未配置" }],
      },
    ],
  }),
  getGatewayStatus: vi.fn().mockResolvedValue({
    channels: { feishu: { id: "feishu", label: "飞书", bound: true, enabled: true } },
    default: "feishu",
  }),
  getConfig: vi.fn().mockResolvedValue({
    llm: { provider: "kimi", model: "kimi-k3", base_url: "", temperature: 0.2, max_tokens: 2048 },
    memory: {}, evolution: {}, tools: {},
  }),
  createAutomation: vi.fn().mockResolvedValue({}),
  toggleAutomation: vi.fn().mockResolvedValue({}),
  runAutomationNow: vi.fn().mockResolvedValue({}),
  deleteAutomation: vi.fn().mockResolvedValue(undefined),
}));

afterEach(() => {
  cleanup();
  localStorage.clear();
});

describe("AutomationsPanel", () => {
  it("lists existing tasks first with model, timezone, failure reason and confirm delete", async () => {
    render(<AutomationsPanel onClose={() => {}} />);
    expect(await screen.findByText("每日简报")).toBeInTheDocument();
    expect(screen.getByText("我的定时任务")).toBeInTheDocument();
    expect(screen.getByText(/模型：kimi\/kimi-k3/)).toBeInTheDocument();
    expect(screen.getByText(/时区：/)).toBeInTheDocument();
    expect(screen.getByText(/失败原因：模型未配置/)).toBeInTheDocument();
    expect(screen.getByText(/通知渠道：飞书/)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /删除/ }));
    expect(await screen.findByRole("alertdialog")).toHaveTextContent("每日简报");
  });

  it("opens the form, shows the real model + timezone, and closes on Escape", async () => {
    render(<AutomationsPanel onClose={() => {}} />);
    await screen.findByText("每日简报");
    fireEvent.click(screen.getByRole("button", { name: /新建/ }));
    const dialog = await screen.findByRole("dialog");
    expect(dialog).toHaveTextContent("执行模型");
    expect(dialog).toHaveTextContent("kimi / kimi-k3");
    expect(dialog).toHaveTextContent("时区");
    expect(dialog).toHaveTextContent("暂不支持自定义 Cron 表达式");
    fireEvent.keyDown(document, { key: "Escape" });
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  });

  it("keeps templates behind a toggle when tasks already exist", async () => {
    const { container } = render(<AutomationsPanel onClose={() => {}} />);
    await screen.findByText("每日简报");
    await waitFor(() => expect(container.querySelector(".auto-templates-toggle")).toBeTruthy());
    const gridOpen = () => container.querySelector(".auto-recommend-grid") !== null;
    const initialOpen = gridOpen();
    fireEvent.click(container.querySelector(".auto-templates-toggle") as HTMLButtonElement);
    await waitFor(() => {
      const toggleNow = container.querySelector(".auto-templates-toggle") as HTMLButtonElement;
      expect(gridOpen()).toBe(!initialOpen);
      expect(toggleNow.getAttribute("aria-expanded")).toBe(String(!initialOpen));
    });
    if (!initialOpen) {
      expect(screen.getByText("工作周报")).toBeInTheDocument();
    }
  });
});
