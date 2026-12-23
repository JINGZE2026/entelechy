import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError, getApiBase, getHealth } from "./api";

function jsonResponse(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

beforeEach(() => {
  localStorage.clear();
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  localStorage.clear();
});

describe("getApiBase", () => {
  it("prefers an explicit localStorage override", () => {
    localStorage.setItem("entelechy_api", "http://127.0.0.1:18755/");
    expect(getApiBase()).toBe("http://127.0.0.1:18755");
  });

  it("falls back to the serving origin in a browser (no dev port)", () => {
    expect(getApiBase()).toBe(window.location.origin);
  });
});

describe("API error classification", () => {
  it("maps 403 to an actionable auth error carrying base + status", async () => {
    localStorage.setItem("entelechy_api", "http://127.0.0.1:18755");
    vi.stubGlobal("fetch", vi.fn<typeof fetch>().mockResolvedValue(jsonResponse(403, { detail: "forbidden" })));
    const err = await getHealth().catch((e) => e);
    expect(err).toBeInstanceOf(ApiError);
    expect(err.kind).toBe("auth");
    expect(err.status).toBe(403);
    expect(err.base).toBe("http://127.0.0.1:18755");
    expect(err.message).toContain("403");
  });

  it("includes the base URL in network errors", async () => {
    localStorage.setItem("entelechy_api", "http://127.0.0.1:18755");
    vi.stubGlobal("fetch", vi.fn<typeof fetch>().mockRejectedValue(new TypeError("Failed to fetch")));
    const err = await getHealth().catch((e) => e);
    expect(err).toBeInstanceOf(ApiError);
    expect(err.kind).toBe("network");
    expect(err.message).toContain("http://127.0.0.1:18755");
  });
});
