import { afterEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { McpActionCard } from "./CapabilityActions";
import * as api from "../api";

vi.mock("../api", () => ({
  getMcpServers: vi.fn(),
  getMcpOAuthStatus: vi.fn(),
  startMcpOAuth: vi.fn(),
  refreshMcpOAuth: vi.fn(),
  refreshMcpServer: vi.fn(),
  addMcpServer: vi.fn(),
  removeMcpServer: vi.fn(),
  tauriInvoke: vi.fn(),
  isTauri: vi.fn(() => true),
}));

const server = {
  name: "remote",
  transport: "http",
  url: "https://mcp.example.com",
  connected: false,
  tool_count: 0,
  configured: true,
  tools: [],
};

afterEach(() => {
  vi.clearAllMocks();
});

describe("McpActionCard OAuth", () => {
  it("starts the PKCE flow, opens the browser and refreshes authorization state", async () => {
    vi.mocked(api.getMcpServers).mockResolvedValue([server]);
    vi.mocked(api.getMcpOAuthStatus)
      .mockResolvedValueOnce({
        server: "remote", authorized: false, expires_at: null, expired: false,
        configured: true, oauth_configured: true,
      })
      .mockResolvedValue({
        server: "remote", authorized: true, expires_at: 1999999999, expired: false,
        has_refresh_token: true, configured: true, oauth_configured: true,
      });
    vi.mocked(api.startMcpOAuth).mockResolvedValue({
      authorization_url: "https://auth.example.com/authorize?state=abc",
      state: "abc",
      redirect_uri: "http://127.0.0.1:18755/mcp/oauth/callback",
      expires_in: 600,
    });
    vi.mocked(api.tauriInvoke).mockResolvedValue(undefined);
    const notify = vi.fn();

    const { container } = render(<McpActionCard notify={notify} />);
    fireEvent.click(container.querySelector(".capability-card__hit") as HTMLButtonElement);

    expect(await screen.findByText("remote")).toBeInTheDocument();
    expect(await screen.findByText("未授权")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "OAuth 授权 remote" }));
    await waitFor(() => expect(api.startMcpOAuth).toHaveBeenCalledWith("remote"));
    await waitFor(() => expect(api.tauriInvoke).toHaveBeenCalledWith("open_external_url", {
      url: "https://auth.example.com/authorize?state=abc",
    }));
    const authUrl = await screen.findByLabelText("授权链接");
    expect(authUrl).toHaveValue("https://auth.example.com/authorize?state=abc");
    expect(notify).toHaveBeenCalledWith({
      ok: true,
      text: "已在浏览器打开授权页面，完成后点击「刷新授权状态」",
    });

    fireEvent.click(screen.getByRole("button", { name: "刷新授权状态 remote" }));
    await waitFor(() => expect(api.getMcpOAuthStatus).toHaveBeenCalledTimes(3));
    expect(await screen.findByText("已授权")).toBeInTheDocument();
    await waitFor(() => expect(notify).toHaveBeenCalledWith({ ok: true, text: "remote 授权成功" }));
    expect(screen.getByRole("button", { name: "刷新令牌 remote" })).toBeInTheDocument();
    expect(screen.queryByLabelText("授权链接")).not.toBeInTheDocument();
  });
});
