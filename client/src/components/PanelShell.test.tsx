import { describe, expect, it } from "vitest";
import { render, screen } from "@testing-library/react";
import PanelShell from "./PanelShell";

describe("PanelShell", () => {
  it("renders the shared header slots and body", () => {
    const { container } = render(
      <PanelShell
        className="demo-panel"
        icon="folder"
        title="项目浏览器"
        subtitle="/tmp/ws"
        badge={3}
        extra={<span>已连接</span>}
        leading={<button type="button">关闭</button>}
        actions={<button type="button">刷新</button>}
      >
        <div>正文内容</div>
      </PanelShell>
    );

    const root = container.querySelector(".panel.demo-panel");
    expect(root).not.toBeNull();
    expect(container.querySelector(".panel-title svg")).not.toBeNull();
    const title = container.querySelector(".panel-title")?.textContent || "";
    expect(title).toContain("项目浏览器");
    expect(title).toContain("/tmp/ws");
    expect(container.querySelector(".auto-count")?.textContent).toBe("3");
    expect(screen.getByText("已连接")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "关闭" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "刷新" })).toBeInTheDocument();
    expect(screen.getByText("正文内容")).toBeInTheDocument();
  });
});
