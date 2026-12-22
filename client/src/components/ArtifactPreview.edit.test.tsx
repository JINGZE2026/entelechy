import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";

const previewMock = vi.fn();
const listMock = vi.fn();
const editMock = vi.fn();
const rewriteMock = vi.fn();

vi.mock("../api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../api")>();
  return {
    ...actual,
    getArtifactPreview: (...args: any[]) => previewMock(...args),
    listArtifacts: (...args: any[]) => listMock(...args),
    editArtifact: (...args: any[]) => editMock(...args),
    rewriteArtifactSlide: (...args: any[]) => rewriteMock(...args),
  };
});

import ArtifactPreview from "./ArtifactPreview";

const preview = (name: string) => ({
  name,
  ext: "pptx",
  kind: "slides",
  size: 1200,
  modified_at: 1,
  download_url: `/generated/${name}`,
  slide_count: 3,
  slides: [{ title: "旧标题", lines: ["第一点"] }],
  renderer: "structured",
});

describe("ArtifactPreview slide edit", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("saves a slide text replacement as a new version and reloads preview", async () => {
    previewMock.mockImplementation(async (name: string) => preview(name));
    listMock.mockResolvedValue({
      artifacts: [{ artifact_id: "art_1", latest_version: 2, version: { name: "deck.pptx" } }],
      count: 1,
    });
    editMock.mockResolvedValue({ artifact_id: "art_1", latest_version: 3, version: { name: "deck_v3.pptx" } });

    render(<ArtifactPreview name="deck.pptx" onClose={() => {}} />);
    await screen.findByText("旧标题");
    fireEvent.click(screen.getByRole("button", { name: /编辑本页文本/ }));
    fireEvent.change(screen.getByLabelText("幻灯片页码"), { target: { value: "2" } });
    fireEvent.change(screen.getByLabelText("查找文本"), { target: { value: "旧标题" } });
    fireEvent.change(screen.getByLabelText("替换文本"), { target: { value: "新标题" } });
    fireEvent.click(screen.getByRole("button", { name: "保存为新版本" }));

    await waitFor(() =>
      expect(editMock).toHaveBeenCalledWith("art_1", {
        operation: "replace_slide_text",
        slide_index: 2,
        find: "旧标题",
        replace: "新标题",
      }),
    );
    await waitFor(() => expect(screen.getByText(/已保存为第 3 版/)).toBeInTheDocument());
    await waitFor(() => expect(previewMock).toHaveBeenLastCalledWith("deck_v3.pptx", expect.any(AbortSignal)));
  });

  it("shows a validation error when find text is empty", async () => {
    previewMock.mockResolvedValue(preview("deck.pptx"));
    render(<ArtifactPreview name="deck.pptx" onClose={() => {}} />);
    await screen.findByText("旧标题");
    fireEvent.click(screen.getByRole("button", { name: /编辑本页文本/ }));
    fireEvent.click(screen.getByRole("button", { name: "保存为新版本" }));
    await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent("请输入要查找的文本"));
    expect(editMock).not.toHaveBeenCalled();
  });

  it("AI rewrites a slide via rewrite endpoint and reloads preview", async () => {
    previewMock.mockImplementation(async (name: string) => preview(name));
    listMock.mockResolvedValue({
      artifacts: [{ artifact_id: "art_1", latest_version: 2, version: { name: "deck.pptx" } }],
      count: 1,
    });
    rewriteMock.mockResolvedValue({ artifact_id: "art_1", latest_version: 4, version: { name: "deck_v4.pptx" } });
    render(<ArtifactPreview name="deck.pptx" onClose={() => {}} />);
    await screen.findByText("旧标题");
    fireEvent.click(screen.getByRole("button", { name: /AI 改写本页/ }));
    fireEvent.change(screen.getByLabelText("幻灯片页码"), { target: { value: "1" } });
    fireEvent.change(screen.getByLabelText("改写要求"), { target: { value: "更精炼" } });
    fireEvent.click(screen.getByRole("button", { name: "AI 改写并保存新版本" }));
    await waitFor(() =>
      expect(rewriteMock).toHaveBeenCalledWith("art_1", { slide_index: 1, instruction: "更精炼" }),
    );
    await waitFor(() => expect(screen.getByText(/AI 已改写为第 4 版/)).toBeInTheDocument());
    await waitFor(() => expect(previewMock).toHaveBeenLastCalledWith("deck_v4.pptx", expect.any(AbortSignal)));
  });
});
