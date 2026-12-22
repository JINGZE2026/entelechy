import { describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import ErrorBoundary from "./ErrorBoundary";

function Bomb({ explode }: { explode: boolean }) {
  if (explode) throw new Error("render boom");
  return <div>恢复正常</div>;
}

describe("ErrorBoundary", () => {
  it("shows the fallback UI instead of a blank screen and recovers on retry", async () => {
    const spy = vi.spyOn(console, "error").mockImplementation(() => {});
    let explode = true;
    const Wrapper = () => <Bomb explode={explode} />;
    render(
      <ErrorBoundary>
        <Wrapper />
      </ErrorBoundary>
    );

    expect(screen.getByText("界面遇到问题")).toBeInTheDocument();
    expect(screen.getByText("render boom")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "重新加载" })).toBeInTheDocument();

    explode = false;
    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: "重试渲染" }));
    expect(screen.getByText("恢复正常")).toBeInTheDocument();
    spy.mockRestore();
  });
});
