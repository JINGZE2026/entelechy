import { useCallback, useEffect, useState } from "react";
import { invoke } from "@tauri-apps/api/core";
import * as api from "../api";
import { logIgnored } from "../lib/log";

type Notify = (message: string, kind?: "ok" | "err" | "info") => void;

export interface NativeUpdateInfo {
  version: string;
  current_version: string;
  body?: string | null;
  date?: string | null;
}

const RELEASE_REPO = "JINGZE2026/entelechy";

/** Release label, signed Tauri updater check, and GitHub release fallback. */
export function useUpdateCheck(notify: Notify) {
  const [currentVersion, setCurrentVersion] = useState<string>(__APP_VERSION__);
  const [latestVersion, setLatestVersion] = useState<string | null>(null);
  const [updateInfo, setUpdateInfo] = useState<NativeUpdateInfo | null>(null);
  const [checkingUpdate, setCheckingUpdate] = useState(false);
  const [installingUpdate, setInstallingUpdate] = useState(false);

  useEffect(() => {
    if (!api.isTauri()) return;
    invoke<string>("get_app_version")
      .then((version) => {
        if (version && /^\d+\.\d+\.\d+$/.test(version)) setCurrentVersion(version);
      })
      .catch((err) => logIgnored("get_app_version", err));
  }, []);

  const checkGitHubRelease = useCallback(async () => {
    const controller = new AbortController();
    const timer = window.setTimeout(() => controller.abort(), 8000);
    try {
      const r = await fetch(`https://api.github.com/repos/${RELEASE_REPO}/releases/latest`, {
        signal: controller.signal,
        headers: { Accept: "application/vnd.github+json" },
      });
      if (!r.ok) {
        notify(`检查更新失败（HTTP ${r.status}）`, "err");
        return;
      }
      const d = await r.json();
      const tag = String(d.tag_name || "").replace(/^v/, "");
      setLatestVersion(tag || null);
      setUpdateInfo(null);
      if (tag && tag !== currentVersion) notify("发现新版本 v" + tag, "info");
      else notify("已是最新版本", "ok");
    } catch (err: any) {
      if (err?.name === "AbortError") notify("检查更新超时，请稍后重试", "err");
      else notify("无法检查更新（离线）", "err");
    } finally {
      window.clearTimeout(timer);
    }
  }, [currentVersion, notify]);

  const checkUpdate = useCallback(async () => {
    if (checkingUpdate) return;
    setCheckingUpdate(true);
    try {
      if (api.isTauri()) {
        try {
          const info = await invoke<NativeUpdateInfo | null>("check_native_update");
          if (info?.version) {
            setUpdateInfo(info);
            setLatestVersion(info.version);
            notify(`发现新版本 v${info.version}，可在设置中一键更新`, "info");
          } else {
            setUpdateInfo(null);
            setLatestVersion(currentVersion);
            notify("已是最新版本", "ok");
          }
          return;
        } catch (err) {
          logIgnored("check_native_update", err);
        }
      }
      await checkGitHubRelease();
    } finally {
      setCheckingUpdate(false);
    }
  }, [checkingUpdate, currentVersion, notify, checkGitHubRelease]);

  const installUpdate = useCallback(async () => {
    if (installingUpdate || !api.isTauri()) return;
    setInstallingUpdate(true);
    try {
      const installed = await invoke<boolean>("install_native_update");
      if (!installed) notify("已是最新版本", "ok");
      // On success the native command relaunches the app, so no success toast.
    } catch (err: any) {
      notify(`更新失败：${String(err?.message || err)}`, "err");
    } finally {
      setInstallingUpdate(false);
    }
  }, [installingUpdate, notify]);

  return {
    currentVersion,
    latestVersion,
    updateInfo,
    checkingUpdate,
    installingUpdate,
    checkUpdate,
    installUpdate,
  };
}
