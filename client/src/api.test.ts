import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError, decideApproval, getHealth } from "./api";

function jsonResponse(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("api resilience", () => {
  it("retries transient 503 twice before succeeding on GET", async () => {
    const fetchMock = vi
      .fn<typeof fetch>()
      .mockResolvedValueOnce(jsonResponse(503, { detail: "unavailable" }))
      .mockResolvedValueOnce(jsonResponse(503, { detail: "unavailable" }))
      .mockResolvedValueOnce(jsonResponse(200, { status: "healthy" }));
    vi.stubGlobal("fetch", fetchMock);

    const health = await getHealth();
    expect(health).toEqual({ status: "healthy" });
    expect(fetchMock).toHaveBeenCalledTimes(3);
  });

  it("does not retry non-transient GET errors and normalizes them to ApiError", async () => {
    const fetchMock = vi.fn<typeof fetch>().mockResolvedValue(jsonResponse(404, { detail: "nope" }));
    vi.stubGlobal("fetch", fetchMock);

    await expect(getHealth()).rejects.toMatchObject({ name: "ApiError", kind: "http", status: 404 });
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("never retries POST mutations (side effects must not replay)", async () => {
    const fetchMock = vi.fn<typeof fetch>().mockResolvedValue(jsonResponse(503, { detail: "unavailable" }));
    vi.stubGlobal("fetch", fetchMock);

    await expect(decideApproval("apr_1", "denied")).rejects.toBeInstanceOf(ApiError);
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });
});
