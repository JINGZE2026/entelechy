import { beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import TerminalTab from "./TerminalTab";
import * as api from "../../api";

vi.mock("../../api", () => ({
  getFsTree: vi.fn(),
  terminalExec: vi.fn(),
  terminalCancel: vi.fn(),
  createTerminalSession: vi.fn(),
  sendTerminalInput: vi.fn(),
  pollTerminalSession: vi.fn(),
  closeTerminalSession: vi.fn(),
}));

const baseResult = {
  ok: true,
  exec_id: "e1",
  command: "echo hi",
  cwd: "/tmp/ws",
  exit_code: 0,
  stdout: "hi\n",
  stderr: "",
  duration_ms: 12,
  timed_out: false,
  cancelled: false,
  truncated: false,
};

describe("TerminalTab", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    localStorage.clear();
  });

  it("renders the empty state with the workspace path", () => {
    render(<TerminalTab folder="/tmp/ws" />);
    expect(screen.getByText("本地命令终端")).toBeInTheDocument();
    expect(screen.getByText("/tmp/ws")).toBeInTheDocument();
  });

  it("runs a command and renders stdout with exit code", async () => {
    vi.mocked(api.terminalExec).mockResolvedValue(baseResult);
    const user = userEvent.setup();
    const { container } = render(<TerminalTab folder="/tmp/ws" />);
    const input = screen.getByLabelText("终端命令");
    await user.type(input, "echo hi{Enter}");

    expect(await screen.findByText("退出码 0")).toBeInTheDocument();
    expect(container.querySelector(".wbt-stdout")?.textContent).toBe("hi\n");
    expect(api.terminalExec).toHaveBeenCalledWith("echo hi", "/tmp/ws", 15, expect.any(String));
  });

  it("recalls the previous command with ArrowUp", async () => {
    vi.mocked(api.terminalExec).mockResolvedValue(baseResult);
    const user = userEvent.setup();
    render(<TerminalTab folder="/tmp/ws" />);
    const input = screen.getByLabelText("终端命令");
    await user.type(input, "pwd{Enter}");
    await screen.findByText("退出码 0");

    await user.keyboard("{ArrowUp}");
    expect(input).toHaveValue("pwd");
  });

  it("cancels a running command through the stop button", async () => {
    let resolveExec!: (value: Awaited<ReturnType<typeof api.terminalExec>>) => void;
    vi.mocked(api.terminalExec).mockReturnValue(
      new Promise((resolve) => {
        resolveExec = resolve;
      })
    );
    vi.mocked(api.terminalCancel).mockResolvedValue({ ok: true, cancelled: true, exec_id: "e-cancel" });
    const user = userEvent.setup();
    render(<TerminalTab folder="/tmp/ws" />);
    const input = screen.getByLabelText("终端命令");
    await user.type(input, "sleep 8{Enter}");

    const stop = await screen.findByRole("button", { name: /停止/ });
    const execId = vi.mocked(api.terminalExec).mock.calls[0][3];
    await user.click(stop);
    expect(api.terminalCancel).toHaveBeenCalledWith(execId);

    resolveExec({ ...baseResult, ok: false, exit_code: -9, stdout: "", cancelled: true });
    expect(await screen.findByText("已取消")).toBeInTheDocument();
  });

  it("opens a PTY session, streams polled output, sends input and closes it", async () => {
    vi.mocked(api.createTerminalSession).mockResolvedValue({
      session_id: "pty-1",
      cwd: "/tmp/ws",
      shell: "/bin/sh",
      exited: false,
      exit_code: null,
    });
    vi.mocked(api.pollTerminalSession).mockResolvedValue({
      session_id: "pty-1",
      alive: true,
      exited: false,
      exit_code: null,
      offset: 14,
      chunk: "hello from pty",
    });
    vi.mocked(api.sendTerminalInput).mockResolvedValue({ ok: true });
    vi.mocked(api.closeTerminalSession).mockResolvedValue({ ok: true, session_id: "pty-1" });
    const user = userEvent.setup();
    render(<TerminalTab folder="/tmp/ws" />);

    await user.click(screen.getByRole("button", { name: /交互终端/ }));
    expect(await screen.findByText("hello from pty")).toBeInTheDocument();
    expect(api.createTerminalSession).toHaveBeenCalledWith("/tmp/ws");

    const ptyInput = screen.getByLabelText("交互终端输入");
    await user.type(ptyInput, "ls{Enter}");
    expect(api.sendTerminalInput).toHaveBeenCalledWith("pty-1", "ls\r");

    await user.click(screen.getByRole("button", { name: /关闭交互/ }));
    expect(api.closeTerminalSession).toHaveBeenCalledWith("pty-1");
  });
});
