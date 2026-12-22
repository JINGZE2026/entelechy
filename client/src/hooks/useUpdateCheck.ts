import { useCallback, useEffect, useState } from "react";
import { invoke } from "@tauri-apps/api/core";
import * as api from "../api";
import { logIgnored } from "../lib/log";

type Notify = (message: string, kind?: "ok" | "err" | "info") => void;

/** Release label (native metadata when available) and GitHub release check. */
export function useUpdateCheck(notify: Notify) {
  const [currentVersion, setCurrentVersion] = useState<string>(__APP_VERSION__);
  const [latestVersion, setLatestVersion] = useState<string | null>(null);
  const [checkingUpdate, setCheckingUpdate] = useState(false);

  useEffect(() => {
    if (!api.isTauri()) return;
    invoke<string>("get_app_version")
      .then((version) => {
        if (version && /^\d+\.\d+\.\d+$/.test(version)) setCurrentVersion(version);
      })
      .catch((err) => logIgnored("get_app_version", err));
  }, []);

  const checkUpdate = useCallback(async () => {
    if (checkingUpdate) return;
    setCheckingUpdate(true);
    const controller = new AbortController();
    const timer = window.setTimeout(() => controller.abort(), 8000);
    try {
      const r = await fetch("https://api.github.com/repos/entelechy-ai/entelechy/releases/latest", {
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
      if (tag && tag !== currentVersion) notify("发现新版本 v" + tag, "info");
      else notify("已是最新版本", "ok");
    } catch (err: any) {
      if (err?.name === "AbortError") notify("检查更新超时，请稍后重试", "err");
      else notify("无法检查更新（离线）", "err");
    } finally {
      window.clearTimeout(timer);
      setCheckingUpdate(false);
    }
  }, [checkingUpdate, currentVersion, notify]);

  return { currentVersion, latestVersion, checkingUpdate, checkUpdate };
}
