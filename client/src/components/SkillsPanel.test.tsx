import { afterEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import SkillsPanel from "./SkillsPanel";

vi.mock("../api", () => ({
  getSkillCatalog: vi.fn().mockResolvedValue({
    count: 1,
    skills: [
      {
        name: "web_research",
        version: "1.0",
        description: "Web Research Skill",
        author: "Entelechy",
        category: "research",
        triggers: ["搜索", "网页"],
        source: "builtin",
        path: "/skills/builtin/web_research",
        has_scripts: false,
        installed: false,
        remote_slug: "",
      },
    ],
  }),
  getGatewayStatus: vi.fn().mockResolvedValue({ channels: {} }),
  searchSkills: vi.fn().mockResolvedValue({ query: "", local: [], remote: [], remote_available: true, note: "" }),
  runSkill: vi.fn().mockResolvedValue({ success: true, mode: "prompt", name: "web_research", output: "", error: "", instructions: "do it", references: {} }),
  installSkill: vi.fn().mockResolvedValue({ success: true, message: "ok" }),
  uninstallSkill: vi.fn().mockResolvedValue({ success: true, message: "ok" }),
  testGateway: vi.fn().mockResolvedValue({ ok: true }),
}));

afterEach(() => {
  localStorage.clear();
});

describe("SkillsPanel", () => {
  it("localizes builtin skill copy and avoids nested interactive cards", async () => {
    render(<SkillsPanel onClose={() => {}} onUseSkill={() => {}} />);
    expect(await screen.findByText("网络研究")).toBeInTheDocument();
    expect(screen.getByText(/检索网页、多源交叉验证并总结实时信息/)).toBeInTheDocument();

    const cards = document.querySelectorAll(".capability-card");
    expect(cards.length).toBeGreaterThan(0);
    cards.forEach((card) => {
      expect(card.getAttribute("role")).not.toBe("button");
      expect(card.querySelector("button button")).toBeNull();
    });
  });

  it("shows full detail metadata and closes with Escape", async () => {
    render(<SkillsPanel onClose={() => {}} onUseSkill={() => {}} />);
    await screen.findByText("网络研究");
    fireEvent.click(document.querySelector(".capability-card__hit") as HTMLElement);
    const dialog = await screen.findByRole("dialog");
    expect(dialog).toHaveTextContent("来源");
    expect(dialog).toHaveTextContent("版本");
    expect(dialog).toHaveTextContent("权限与能力");
    expect(dialog).toHaveTextContent("仅提示词，不执行本地脚本");

    fireEvent.keyDown(document, { key: "Escape" });
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  });
});
