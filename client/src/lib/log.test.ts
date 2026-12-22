import { describe, expect, it, vi } from "vitest";
import { logIgnored } from "./log";

describe("logIgnored", () => {
  it("writes contextual debug logs instead of swallowing errors", () => {
    const spy = vi.spyOn(console, "debug").mockImplementation(() => {});
    const err = new Error("boom");
    logIgnored("scope", err);
    expect(spy).toHaveBeenCalledWith("[entelechy] ignored error (scope)", err);
    spy.mockRestore();
  });
});
