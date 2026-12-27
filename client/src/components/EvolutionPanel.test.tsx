import { afterEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import EvolutionPanel from "./EvolutionPanel";

const episodes = Array.from({ length: 25 }, (_, i) => ({
  id: i + 1,
  query: `task-${i + 1}`,
  response: `answer-${i + 1} `.repeat(30),
  success: i % 2 === 0,
  created_at: "2026-12-23T10:00:00Z",
}));
void episodes;

vi.mock("../api", () => ({
  getEvolution: vi.fn().mockResolvedValue({
    ok: true,
    error: null,
    db_path: "",
    skill_dir: "",
    stats: { episodes: 25, reflections: 0, skills: 0, success_rate: 0.5 },
    episodes: Array.from({ length: 25 }, (_, i) => ({
      id: i + 1,
      query: `task-${i + 1}`,
      response: `answer-${i + 1} `.repeat(30),
      success: i % 2 === 0,
      created_at: "2026-12-23T10:00:00Z",
    })),
    reflections: [],
    skills: [],
  }),
  searchMemory: vi.fn().mockResolvedValue({
    ok: true,
    query: "",
    items: [
      { id: 101, query: "记忆问题", response: "记忆回答", success: true, created_at: "2026-12-23T10:00:00Z", score: 0, project: "default", tags: ["a"] },
    ],
  }),
  updateMemoryEpisode: vi.fn().mockResolvedValue({ ok: true, id: 1 }),
  deleteMemoryEpisode: vi.fn().mockResolvedValue(undefined),
  updateEvolutionReflection: vi.fn().mockResolvedValue({ ok: true, id: 1 }),
  deleteEvolutionReflection: vi.fn().mockResolvedValue(undefined),
  updateEvolutionSkill: vi.fn().mockResolvedValue({ ok: true, name: "s" }),
  deleteEvolutionSkill: vi.fn().mockResolvedValue(undefined),
  listExplicitMemories: vi.fn().mockResolvedValue({
    memories: [{
      id: "mem-1", kind: "preference", content: "显式偏好内容", project: "/tmp/proj",
      source: "user", status: "active", version: 1, expires_at: null,
      created_at: 1766700000, updated_at: 1766703600, deleted_at: null,
    }],
    count: 1,
  }),
  createExplicitMemory: vi.fn().mockResolvedValue({}),
  updateExplicitMemory: vi.fn().mockResolvedValue({ memory: {}, versions: [] }),
  deleteExplicitMemory: vi.fn().mockResolvedValue({ ok: true }),
  getMemoryRetentionPolicy: vi.fn().mockResolvedValue({ explicit_retention_days: 90, policy: "p" }),
  cleanupMemoryRetention: vi.fn().mockResolvedValue({ ok: true, purged: 0, tombstones: 0, expired: 0, retention_days: 90 }),
  getMemoryProjectAccess: vi.fn().mockResolvedValue({ project: "/tmp/proj", allowed: true, disabled: false }),
  setMemoryProjectAccess: vi.fn().mockResolvedValue({ project: "/tmp/proj", allowed: false, disabled: true }),
}));

afterEach(() => {
  localStorage.clear();
});

describe("EvolutionPanel", () => {
  it("paginates episodes, filters them, and supports edit + export actions", async () => {
    const createObjectURL = vi.fn(() => "blob:mock");
    const revokeObjectURL = vi.fn();
    vi.stubGlobal("URL", { ...URL, createObjectURL, revokeObjectURL });

    render(<EvolutionPanel onClose={() => {}} />);
    expect(await screen.findByText("task-1")).toBeInTheDocument();
    expect(document.querySelectorAll(".evo-card")).toHaveLength(20);
    expect(screen.getAllByText(/显示 20 \/ 25/).length).toBeGreaterThan(0);

    fireEvent.click(screen.getByRole("button", { name: /加载更多/ }));
    expect(document.querySelectorAll(".evo-card")).toHaveLength(25);
    expect(screen.getByText("task-25")).toBeInTheDocument();

    fireEvent.change(screen.getByPlaceholderText("搜索经验、反思或技能"), { target: { value: "task-7" } });
    expect(screen.getByText("task-7")).toBeInTheDocument();
    expect(document.querySelectorAll(".evo-card")).toHaveLength(1);

    fireEvent.click(screen.getByRole("button", { name: "编辑经验" }));
    expect(await screen.findByRole("dialog", { name: "编辑经验" })).toBeInTheDocument();
    fireEvent.keyDown(document, { key: "Escape" });
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "编辑经验" })).not.toBeInTheDocument());

    fireEvent.click(screen.getByRole("button", { name: /导出经验/ }));
    expect(createObjectURL).toHaveBeenCalledTimes(1);
  });

  it("explains the badge and offers edit/delete in the memory tab", async () => {
    render(<EvolutionPanel onClose={() => {}} />);
    await screen.findByText("task-1");
    expect(screen.getByLabelText("共 25 条经验记录")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /记忆/ }));
    expect(await screen.findByText("记忆问题")).toBeInTheDocument();
    expect(screen.getByText("记忆回答")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "删除" })).toBeInTheDocument();
  });

  it("switches to the explicit memory sub-tab with retention and access controls", async () => {
    render(<EvolutionPanel onClose={() => {}} />);
    await screen.findByText("task-1");
    fireEvent.click(screen.getByRole("button", { name: /记忆/ }));
    fireEvent.click(screen.getByRole("tab", { name: "显式记忆" }));
    expect(await screen.findByText("显式偏好内容")).toBeInTheDocument();
    expect(screen.getByText(/保留策略/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "新增记忆" })).toBeInTheDocument();
  });
});
