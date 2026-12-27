import { act, renderHook, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { invoke } from "@tauri-apps/api/core";
import { useUpdateCheck } from "./useUpdateCheck";
import * as api from "../api";

vi.mock("@tauri-apps/api/core", () => ({ invoke: vi.fn() }));
vi.mock("../api", () => ({ isTauri: vi.fn(() => true) }));

describe("useUpdateCheck (native updater channel)", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(api.isTauri).mockReturnValue(true);
  });

  it("uses the signed Tauri updater command and installs on demand", async () => {
    vi.mocked(invoke).mockImplementation(async (cmd: string) => {
      if (cmd === "get_app_version") return "1.29.0";
      if (cmd === "check_native_update") {
        return {
          version: "1.30.0", current_version: "1.29.0",
          body: "Release notes", date: "2026-12-27",
        };
      }
      if (cmd === "install_native_update") return true;
      return null;
    });
    const notify = vi.fn();
    const { result } = renderHook(() => useUpdateCheck(notify));
    await waitFor(() => expect(result.current.currentVersion).toBe("1.29.0"));

    await act(async () => {
      await result.current.checkUpdate();
    });
    expect(invoke).toHaveBeenCalledWith("check_native_update");
    expect(result.current.latestVersion).toBe("1.30.0");
    expect(result.current.updateInfo?.body).toBe("Release notes");
    expect(notify).toHaveBeenCalledWith("发现新版本 v1.30.0，可在设置中一键更新", "info");
    expect(result.current.checkingUpdate).toBe(false);

    await act(async () => {
      await result.current.installUpdate();
    });
    expect(invoke).toHaveBeenCalledWith("install_native_update");
    expect(result.current.installingUpdate).toBe(false);
  });

  it("falls back to the GitHub release API when the native updater is unavailable", async () => {
    vi.mocked(invoke).mockImplementation(async (cmd: string) => {
      if (cmd === "get_app_version") return "1.29.0";
      if (cmd === "check_native_update") throw new Error("updater not configured");
      return null;
    });
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      json: async () => ({ tag_name: "v1.31.0" }),
    });
    vi.stubGlobal("fetch", fetchMock);
    const notify = vi.fn();
    const { result } = renderHook(() => useUpdateCheck(notify));
    await waitFor(() => expect(result.current.currentVersion).toBe("1.29.0"));

    await act(async () => {
      await result.current.checkUpdate();
    });
    expect(fetchMock).toHaveBeenCalledWith(
      "https://api.github.com/repos/JINGZE2026/entelechy/releases/latest",
      expect.anything(),
    );
    expect(result.current.latestVersion).toBe("1.31.0");
    expect(result.current.updateInfo).toBeNull();
    vi.unstubAllGlobals();
  });
});
