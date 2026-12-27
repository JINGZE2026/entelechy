import { afterEach, describe, expect, it, vi } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import ErrorBoundary from "./ErrorBoundary";
import * as api from "../api";

vi.mock("../api", () => ({
  getTelemetrySettings: vi.fn(),
  reportTelemetryCrash: vi.fn(),
}));

function Bomb({ explode }: { explode: boolean }) {
  if (explode) throw new Error("render boom");
  return <div>恢复正常</div>;
}

afterEach(() => {
  vi.clearAllMocks();
});

describe("ErrorBoundary", () => {
  it("shows the fallback UI instead of a blank screen and recovers on retry", async () => {
    const spy = vi.spyOn(console, "error").mockImplementation(() => {});
    vi.mocked(api.getTelemetrySettings).mockResolvedValue({
      enabled: false, anonymous_id: null, local_only: true, buffer_limit: 200,
      event_count: 0, updated_at: null, app_version: "1.29.0",
    });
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
    await waitFor(() => expect(api.getTelemetrySettings).toHaveBeenCalled());
    expect(api.reportTelemetryCrash).not.toHaveBeenCalled();

    explode = false;
    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: "重试渲染" }));
    expect(screen.getByText("恢复正常")).toBeInTheDocument();
    spy.mockRestore();
  });

  it("reports sanitized crashes only when telemetry is explicitly enabled", async () => {
    const spy = vi.spyOn(console, "error").mockImplementation(() => {});
    vi.mocked(api.getTelemetrySettings).mockResolvedValue({
      enabled: true, anonymous_id: "anon-1", local_only: true, buffer_limit: 200,
      event_count: 0, updated_at: 1766700000, app_version: "1.29.0",
    });
    vi.mocked(api.reportTelemetryCrash).mockResolvedValue({ recorded: true });
    render(
      <ErrorBoundary>
        <Bomb explode={true} />
      </ErrorBoundary>
    );
    await waitFor(() => expect(api.reportTelemetryCrash).toHaveBeenCalledTimes(1));
    const payload = vi.mocked(api.reportTelemetryCrash).mock.calls[0][0];
    expect(payload.error_type).toBe("Error");
    expect(payload.message).toBe("render boom");
    expect(payload.source).toBe("frontend");
    expect(payload.component).toBe("ErrorBoundary");
    spy.mockRestore();
  });
});
