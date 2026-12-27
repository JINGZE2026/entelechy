import { afterEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import ExplicitMemoryPane from "./ExplicitMemoryPane";
import * as api from "../api";

const memory = {
  id: "mem-1",
  kind: "preference",
  content: "部署偏好：使用蓝色主题",
  project: "/tmp/project-alpha",
  source: "user",
  status: "active",
  version: 2,
  expires_at: null,
  created_at: 1766700000,
  updated_at: 1766703600,
  deleted_at: null,
};

vi.mock("../api", () => ({
  listExplicitMemories: vi.fn(),
  createExplicitMemory: vi.fn(),
  updateExplicitMemory: vi.fn(),
  deleteExplicitMemory: vi.fn(),
  getMemoryRetentionPolicy: vi.fn(),
  cleanupMemoryRetention: vi.fn(),
  getMemoryProjectAccess: vi.fn(),
  setMemoryProjectAccess: vi.fn(),
}));

function setupMocks() {
  vi.mocked(api.listExplicitMemories).mockResolvedValue({ memories: [memory], count: 1 });
  vi.mocked(api.createExplicitMemory).mockResolvedValue({ ...memory, id: "mem-new" });
  vi.mocked(api.updateExplicitMemory).mockResolvedValue({ memory, versions: [] });
  vi.mocked(api.deleteExplicitMemory).mockResolvedValue({ ok: true });
  vi.mocked(api.getMemoryRetentionPolicy).mockResolvedValue({
    explicit_retention_days: 90,
    policy: "purge after 90 days",
  });
  vi.mocked(api.cleanupMemoryRetention).mockResolvedValue({
    ok: true,
    purged: 2,
    tombstones: 1,
    expired: 1,
    retention_days: 30,
  });
  vi.mocked(api.getMemoryProjectAccess).mockResolvedValue({
    project: "/tmp/project-alpha",
    allowed: true,
    disabled: false,
  });
  vi.mocked(api.setMemoryProjectAccess).mockResolvedValue({
    project: "/tmp/project-alpha",
    allowed: false,
    disabled: true,
  });
}

afterEach(() => {
  vi.clearAllMocks();
});

describe("ExplicitMemoryPane", () => {
  it("lists explicit memories with retention policy and supports create/edit/delete/hard-delete", async () => {
    setupMocks();
    const onToast = vi.fn();
    render(<ExplicitMemoryPane onToast={onToast} />);

    expect(await screen.findByText("部署偏好：使用蓝色主题")).toBeInTheDocument();
    expect(await screen.findByText(/保留策略：已删除与过期记忆保留 90 天/)).toBeInTheDocument();
    expect(screen.getByText(/共 1 条显式记忆/)).toBeInTheDocument();
    expect(api.listExplicitMemories).toHaveBeenCalledWith({
      project: undefined, kind: undefined, includeDeleted: false,
    });

    // tombstone delete requires confirmation
    fireEvent.click(screen.getAllByRole("button", { name: "删除" })[0]);
    let dialog = await screen.findByRole("alertdialog");
    fireEvent.click(within(dialog).getByRole("button", { name: "删除" }));
    await waitFor(() => expect(api.deleteExplicitMemory).toHaveBeenCalledWith("mem-1", false));
    expect(onToast).toHaveBeenCalledWith(true, "记忆已删除");

    // hard delete requires confirmation and passes hard=true
    fireEvent.click(screen.getAllByRole("button", { name: "彻底删除" })[0]);
    dialog = await screen.findByRole("alertdialog");
    expect(dialog).toHaveTextContent("不可恢复");
    fireEvent.click(within(dialog).getByRole("button", { name: "彻底删除" }));
    await waitFor(() => expect(api.deleteExplicitMemory).toHaveBeenCalledWith("mem-1", true));
    expect(onToast).toHaveBeenCalledWith(true, "记忆已彻底删除");

    // create new memory through modal
    fireEvent.click(screen.getByRole("button", { name: "新增记忆" }));
    const editDialog = await screen.findByRole("dialog", { name: "新增显式记忆" });
    fireEvent.change(within(editDialog).getByLabelText("记忆内容"), { target: { value: "回答保持简洁" } });
    fireEvent.click(within(editDialog).getByRole("button", { name: "保存" }));
    await waitFor(() =>
      expect(api.createExplicitMemory).toHaveBeenCalledWith({
        kind: "preference", content: "回答保持简洁", project: "*",
      })
    );
    expect(onToast).toHaveBeenCalledWith(true, "显式记忆已保存");
  });

  it("runs retention cleanup and toggles project access authorization", async () => {
    setupMocks();
    const onToast = vi.fn();
    render(<ExplicitMemoryPane onToast={onToast} />);
    await screen.findByText("部署偏好：使用蓝色主题");

    fireEvent.change(screen.getByLabelText("清理超过天数"), { target: { value: "30" } });
    fireEvent.click(screen.getByRole("button", { name: "立即清理" }));
    const dialog = await screen.findByRole("alertdialog");
    expect(dialog).toHaveTextContent("超过 30 天");
    fireEvent.click(within(dialog).getByRole("button", { name: "确认清理" }));
    await waitFor(() => expect(api.cleanupMemoryRetention).toHaveBeenCalledWith(30));
    expect(onToast).toHaveBeenCalledWith(true, "已清理 2 条记忆");

    fireEvent.change(screen.getByLabelText("项目路径"), { target: { value: "/tmp/project-alpha" } });
    const accessBtn = await screen.findByRole("button", { name: "本项目记忆已允许注入" });
    fireEvent.click(accessBtn);
    await waitFor(() =>
      expect(api.setMemoryProjectAccess).toHaveBeenCalledWith("/tmp/project-alpha", false)
    );
    expect(await screen.findByRole("button", { name: "本项目记忆已禁止注入" })).toBeInTheDocument();
    expect(onToast).toHaveBeenCalledWith(true, "项目访问授权已更新");
  });
});
