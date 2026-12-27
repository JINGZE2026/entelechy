import type React from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import SettingsPanel from "./SettingsPanel";
import * as api from "../api";

vi.mock("../api", () => ({
  getLLMConfig: vi.fn(),
  getProxyQuota: vi.fn(),
  getDaemonStatus: vi.fn(),
  getTelemetrySettings: vi.fn(),
  listTelemetryEvents: vi.fn(),
  setTelemetryEnabled: vi.fn(),
  clearTelemetryEvents: vi.fn(),
}));

const disabledSettings: api.TelemetrySettings = {
  enabled: false,
  anonymous_id: null,
  local_only: true,
  buffer_limit: 200,
  event_count: 0,
  updated_at: null,
  app_version: "1.29.0",
};

const enabledSettings: api.TelemetrySettings = {
  ...disabledSettings,
  enabled: true,
  anonymous_id: "anon-123456",
  event_count: 1,
  updated_at: 1766700000,
};

function renderPanel(overrides: Partial<React.ComponentProps<typeof SettingsPanel>> = {}) {
  return render(
    <SettingsPanel
      onClose={() => {}}
      config={null}
      models={[]}
      theme="dark"
      onSetTheme={() => {}}
      onSelectModel={() => {}}
      onSaveConfig={() => {}}
      onRefreshConfig={() => {}}
      apiBase="http://127.0.0.1:18755"
      currentVersion="1.29.0"
      latestVersion={null}
      onCheckUpdate={() => {}}
      {...overrides}
    />,
  );
}

afterEach(() => {
  vi.clearAllMocks();
});

function setupMocks() {
  vi.mocked(api.getLLMConfig).mockResolvedValue({} as any);
  vi.mocked(api.getProxyQuota).mockResolvedValue({} as any);
  vi.mocked(api.getDaemonStatus).mockResolvedValue({} as any);
  vi.mocked(api.getTelemetrySettings).mockResolvedValue(disabledSettings);
  vi.mocked(api.listTelemetryEvents)
    .mockResolvedValueOnce({ events: [], settings: disabledSettings })
    .mockResolvedValue({
      events: [
        {
          kind: "crash", ts: 1766700000, app_version: "1.29.0", os: "Darwin",
          error_type: "TypeError", message: "boom",
        },
      ],
      settings: enabledSettings,
    });
  vi.mocked(api.setTelemetryEnabled).mockResolvedValue(enabledSettings);
  vi.mocked(api.clearTelemetryEvents).mockResolvedValue({ ok: true, removed: 1 });
}

describe("SettingsPanel privacy telemetry", () => {
  it("opts in explicitly, shows sanitized local events and can clear them", async () => {
    setupMocks();
    renderPanel();

    fireEvent.click(screen.getByRole("tab", { name: "服务与高级" }));
    const toggle = await screen.findByRole("switch", { name: "开启或关闭诊断遥测" });
    expect(toggle).toHaveAttribute("aria-checked", "false");
    expect(toggle).toHaveTextContent("已关闭");
    expect(screen.queryByText("anon-123456")).not.toBeInTheDocument();

    fireEvent.click(toggle);
    await waitFor(() => expect(api.setTelemetryEnabled).toHaveBeenCalledWith(true));
    await waitFor(() => expect(toggle).toHaveAttribute("aria-checked", "true"));
    expect(await screen.findByText("anon-123456")).toBeInTheDocument();
    expect(await screen.findByText("崩溃")).toBeInTheDocument();
    expect(await screen.findByText(/TypeError · boom/)).toBeInTheDocument();
    expect(screen.getByText("1 / 200")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "清空记录" }));
    await waitFor(() => expect(api.clearTelemetryEvents).toHaveBeenCalledTimes(1));
    expect(await screen.findByText("已清空 1 条本地记录")).toBeInTheDocument();
    expect(screen.queryByText(/TypeError · boom/)).not.toBeInTheDocument();
    expect(screen.getByText("0 / 200")).toBeInTheDocument();
  });

  it("offers one-click signed update install in the about card", async () => {
    setupMocks();
    const onInstallUpdate = vi.fn();
    renderPanel({
      latestVersion: "1.30.0",
      updateInfo: {
        version: "1.30.0", current_version: "1.29.0",
        body: "Fixed several bugs", date: "2026-12-27",
      },
      onInstallUpdate,
    });
    fireEvent.click(screen.getByRole("tab", { name: "常用" }));
    expect(await screen.findByText("发现新版本 v1.30.0，已验证签名通道，可直接安装并重启。")).toBeInTheDocument();
    expect(screen.getByText("Fixed several bugs")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "立即更新" }));
    expect(onInstallUpdate).toHaveBeenCalledTimes(1);
  });
});
