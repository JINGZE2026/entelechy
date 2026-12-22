import { describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import ResearchOutlineModal from "./ResearchOutlineModal";

describe("ResearchOutlineModal", () => {
  it("edits facets and confirms the parsed list", () => {
    const onConfirm = vi.fn();
    render(
      <ResearchOutlineModal
        topic="2025年CPI走势"
        initialFacets={"现状与核心数据\n驱动因素"}
        loading={false}
        onReplan={() => {}}
        onCancel={() => {}}
        onConfirm={onConfirm}
      />,
    );
    const textarea = screen.getByLabelText("研究角度列表");
    fireEvent.change(textarea, { target: { value: "角度一\n\n角度二\n角度三" } });
    expect(screen.getByText(/共 3 个角度/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "开始研究" }));
    expect(onConfirm).toHaveBeenCalledWith(["角度一", "角度二", "角度三"]);
  });

  it("supports replan, cancel and disables empty outline", () => {
    const onReplan = vi.fn();
    const onCancel = vi.fn();
    render(
      <ResearchOutlineModal
        topic="主题"
        initialFacets="角度一"
        loading={false}
        onReplan={onReplan}
        onCancel={onCancel}
        onConfirm={() => {}}
      />,
    );
    fireEvent.click(screen.getByRole("button", { name: /重新拆解/ }));
    expect(onReplan).toHaveBeenCalledTimes(1);
    fireEvent.change(screen.getByLabelText("研究角度列表"), { target: { value: "  \n " } });
    expect(screen.getByRole("button", { name: "开始研究" })).toBeDisabled();
    fireEvent.click(screen.getByRole("button", { name: "取消" }));
    expect(onCancel).toHaveBeenCalledTimes(1);
  });

  it("shows loading state while planning", () => {
    render(
      <ResearchOutlineModal
        topic="主题"
        initialFacets=""
        loading
        error="拆解失败"
        onReplan={() => {}}
        onCancel={() => {}}
        onConfirm={() => {}}
      />,
    );
    expect(screen.getByText(/正在拆解研究角度/)).toBeInTheDocument();
    expect(screen.getByRole("alert")).toHaveTextContent("拆解失败");
    expect(screen.getByRole("button", { name: "开始研究" })).toBeDisabled();
  });
});
