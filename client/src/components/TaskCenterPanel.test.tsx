import { afterEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import TaskCenterPanel from "./TaskCenterPanel";
import * as api from "../api";
import type { BackgroundTask } from "../types";

vi.mock("../api", () => ({
  listBackgroundTasks: vi.fn(),
  getBackgroundTask: vi.fn(),
  pauseBackgroundTask: vi.fn(),
  resumeBackgroundTask: vi.fn(),
  retryBackgroundTask: vi.fn(),
  cancelBackgroundTask: vi.fn(),
}));

function task(overrides: Partial<BackgroundTask>): BackgroundTask {
  const now = 1766700000;
  return {
    id: "root",
    session_id: "s1",
    title: "Root task",
    prompt: "root prompt",
    state: "running",
    depth: 0,
    parent_task_id: null,
    root_task_id: "root",
    created_at: now,
    finished_at: null,
    result: null,
    error: null,
    attempts: 0,
    max_retries: 1,
    priority: 0,
    depends_on: [],
    progress: null,
    current_step: null,
    updated_at: now,
    event_seq: 0,
    checkpoint_id: null,
    ...overrides,
  };
}

afterEach(() => {
  vi.clearAllMocks();
});

describe("TaskCenterPanel orchestration tree", () => {
  it("renders subagents nested under their parent with depth metadata and details", async () => {
    const tasks = [
      task({ id: "root", title: "Root task", updated_at: 300 }),
      task({
        id: "child", title: "Child task", depth: 1, parent_task_id: "root", root_task_id: "root",
        updated_at: 200, depends_on: ["root"],
      }),
      task({
        id: "grand", title: "Grand task", depth: 2, parent_task_id: "child", root_task_id: "root",
        updated_at: 100,
      }),
    ];
    vi.mocked(api.listBackgroundTasks).mockResolvedValue(tasks);
    vi.mocked(api.getBackgroundTask).mockResolvedValue({ task: tasks[1], events: [] } as any);

    render(<TaskCenterPanel onClose={() => {}} sessions={[]} onOpenSession={() => {}} />);

    const rootTitle = await screen.findByText("Root task");
    const childTitle = screen.getByText("Child task");
    const grandTitle = screen.getByText("Grand task");
    const rootRow = rootTitle.closest("article")!;
    const childRow = childTitle.closest("article")!;
    const grandRow = grandTitle.closest("article")!;

    expect(rootRow.dataset.depth).toBe("0");
    expect(childRow.dataset.depth).toBe("1");
    expect(grandRow.dataset.depth).toBe("2");
    expect(childRow.dataset.rootTask).toBe("root");
    expect(grandRow.dataset.rootTask).toBe("root");
    expect(rootRow.className).not.toContain("task-row--nested");
    expect(childRow.className).toContain("task-row--nested");
    expect(grandRow.className).toContain("task-row--nested");

    // depth-first order: root -> child -> grandchild
    expect(rootRow.compareDocumentPosition(childRow) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(childRow.compareDocumentPosition(grandRow) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();

    expect(rootRow.textContent).toContain("子任务 1 项");
    expect(childRow.textContent).toContain("层级 1");
    expect(childRow.textContent).toContain("子任务 1 项");
    expect(childRow.textContent).toContain("依赖 1 项");
    expect(grandRow.textContent).toContain("层级 2");

    // expanding child shows parent id and dependency details
    const childToggle = childRow.querySelector(".task-row__toggle") as HTMLButtonElement;
    fireEvent.click(childToggle);
    await waitFor(() => expect(api.getBackgroundTask).toHaveBeenCalledWith("child"));
    expect(await screen.findByText("父任务：root")).toBeInTheDocument();
    expect(screen.getByText("前置任务：root")).toBeInTheDocument();
  });

  it("keeps ancestor chain visible when search matches only a nested subtask", async () => {
    const tasks = [
      task({ id: "root", title: "Root task" }),
      task({ id: "child", title: "Child task", depth: 1, parent_task_id: "root", root_task_id: "root" }),
      task({ id: "other", title: "Unrelated", depth: 0, root_task_id: "other" }),
    ];
    vi.mocked(api.listBackgroundTasks).mockResolvedValue(tasks);

    render(<TaskCenterPanel onClose={() => {}} sessions={[]} onOpenSession={() => {}} />);
    await screen.findByText("Root task");

    fireEvent.change(screen.getByPlaceholderText("搜索任务、描述或 ID"), { target: { value: "Child" } });
    expect(screen.getByText("Child task")).toBeInTheDocument();
    expect(screen.getByText("Root task")).toBeInTheDocument();
    expect(screen.queryByText("Unrelated")).not.toBeInTheDocument();
  });
});
