import { describe, expect, it } from "vitest";
import { render, screen } from "@testing-library/react";
import ComputerToolCard from "./ComputerToolCard";

describe("ComputerToolCard", () => {
  it("shows the inline screenshot and page meta for screen_capture", () => {
    render(
      <ComputerToolCard
        name="screen_capture"
        args={{}}
        result={JSON.stringify({
          success: true,
          screenshot_url: "/generated/screen_1.png",
          width: 1470,
          height: 956,
          frontmost_app: { name: "Finder", pid: 10 },
        })}
        status="ok"
      />,
    );
    expect(screen.getByText("截取电脑屏幕")).toBeInTheDocument();
    expect(screen.getByText(/1470×956/)).toBeInTheDocument();
    const img = document.querySelector(".computer-card-shot img") as HTMLImageElement | null;
    expect(img).not.toBeNull();
    expect(img!.getAttribute("src")).toContain("/generated/screen_1.png");
  });

  it("renders indexed accessibility elements from ui_inspect", () => {
    render(
      <ComputerToolCard
        name="ui_inspect"
        args={{}}
        result={JSON.stringify({
          success: true,
          total_elements: 2,
          elements: [
            { index: 0, role: "AXWindow", title: "备忘录", bounds: { x: 0, y: 0, width: 800, height: 600 } },
            { index: 1, role: "AXButton", title: "保存", bounds: { x: 700, y: 10, width: 60, height: 30 } },
          ],
        })}
        status="ok"
      />,
    );
    expect(screen.getByText("读取界面元素")).toBeInTheDocument();
    expect(screen.getByText("2 个界面元素")).toBeInTheDocument();
    expect(screen.getByText("AXButton")).toBeInTheDocument();
    expect(screen.getByText("保存")).toBeInTheDocument();
    expect(screen.getByText("#1")).toBeInTheDocument();
  });

  it("surfaces permission errors instead of a fake success", () => {
    render(
      <ComputerToolCard
        name="ui_action"
        args={{ index: 0, action: "press" }}
        result={JSON.stringify({ success: false, error: "缺少辅助功能权限" })}
        status="ok"
      />,
    );
    expect(screen.getByText(/失败/)).toBeInTheDocument();
    expect(screen.getByText(/缺少辅助功能权限/)).toBeInTheDocument();
  });
});
