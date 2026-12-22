import { describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";

vi.mock("../api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../api")>();
  return {
    ...actual,
    rerunResearchFacet: vi.fn(async (facet: string) => ({
      facet,
      findings: "- 补充事实 [国家统计局](https://www.stats.gov.cn/2.html)",
      sources: [{
        title: "国家统计局",
        url: "https://www.stats.gov.cn/2.html",
        quality: { tier: "official", score: 5 },
      }],
      rounds: 2,
    })),
  };
});
import ResearchCard from "./ResearchCard";

describe("ResearchCard", () => {
  it("renders verified citation badge, downloads and sourced list", () => {
    render(
      <ResearchCard
        research={{
          topic: "CPI 研究",
          facets: ["现状", "风险"],
          duration: 12.3,
          url: "/generated/report.md",
          running: false,
          reportComplete: true,
          sources: [
            {
              title: "国家统计局",
              url: "https://www.stats.gov.cn/1.html",
              quality: { tier: "official", score: 5, domain: "stats.gov.cn" },
            },
            { title: "一般来源", url: "https://example.org/a" },
          ],
          citationAudit: {
            cited_count: 2,
            verified_count: 2,
            unverified: [],
            grounded: true,
            claim_coverage: {
              total_claims: 4,
              cited_claims: 3,
              uncited_claims: 1,
              coverage: 0.75,
              sections_total: 5,
              sections_with_citations: 4,
              sections_missing_citations: ["背景"],
            },
          },
          sourceSummary: { total: 2, authoritative: 1, by_tier: { official: 1, general: 1 } },
          evidenceLedger: [{
            claim: "同比上涨 0.8%",
            section: "关键发现",
            sources: [{ title: "国家统计局", url: "https://www.stats.gov.cn/1.html", verified: true }],
          }],
          docx: { filename: "report.docx", url: "/generated/report.docx" },
          pptx: { filename: "report.pptx", url: "/generated/report.pptx" },
        }}
      />,
    );
    expect(screen.getByText(/引用核验通过 2\/2/)).toBeInTheDocument();
    expect(screen.getByText(/2 个来源/)).toBeInTheDocument();
    expect(screen.getByText(/1 个权威来源/)).toBeInTheDocument();
    expect(screen.getByText(/要点引用 3\/4/)).toBeInTheDocument();
    expect(screen.getByText(/要点引用覆盖 75%/)).toBeInTheDocument();
    expect(screen.getByText(/证据核对表（1 条要点）/)).toBeInTheDocument();
    expect(screen.getByText("同比上涨 0.8%")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /Markdown/ })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /Word/ })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /PPT/ })).toBeInTheDocument();
    expect(screen.getAllByRole("link", { name: "国家统计局" }).length).toBeGreaterThanOrEqual(2);
    expect(screen.getByText(/官方\/学术 5\/5/)).toBeInTheDocument();
  });

  it("warns when citations need review or report incomplete", () => {
    render(
      <ResearchCard
        research={{
          topic: "研究",
          facets: [],
          duration: 1,
          url: "/generated/x.md",
          reportComplete: false,
          citationAudit: { cited_count: 2, verified_count: 1, unverified: ["https://fake"], grounded: false },
        }}
      />,
    );
    expect(screen.getByText(/1 条引用待核实/)).toBeInTheDocument();
    expect(screen.getByText(/报告可能未完整生成/)).toBeInTheDocument();
  });

  it("reruns a single facet and shows supplemental findings", async () => {
    render(
      <ResearchCard
        research={{
          topic: "CPI 研究",
          facets: ["现状分析"],
          duration: 5,
          url: "/generated/r.md",
        }}
      />,
    );
    fireEvent.click(screen.getByRole("button", { name: "重跑" }));
    await waitFor(() => expect(screen.getByText(/补充研究 · 现状分析/)).toBeInTheDocument());
    expect(screen.getByText(/2 轮检索 · 1 个来源/)).toBeInTheDocument();
    expect(screen.getByText(/补充事实/)).toBeInTheDocument();
    expect(screen.getByText(/官方\/学术 5\/5/)).toBeInTheDocument();
  });
});
