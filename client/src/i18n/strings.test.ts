import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { createElement } from "react";
import { act, render, screen } from "@testing-library/react";
import {
  DEFAULT_LOCALE,
  LOCALE_OPTIONS,
  LOCALE_STORAGE_KEY,
  enUS,
  getLocale,
  initLocale,
  localeTag,
  setLocale,
  t,
  tf,
  useLocale,
  zhCN,
} from "./strings";
import type { StringKey } from "./strings";

function placeholders(s: string): string[] {
  return (s.match(/\{(\w+)\}/g) || []).sort();
}

describe("zh-CN strings", () => {
  beforeEach(() => setLocale("zh-CN"));

  it("serves stable copy for migrated shells", () => {
    expect(t("settings.title")).toBe("设置");
    expect(t("rail.chat.label")).toBe("新建任务");
    expect(t("settings.tab.service")).toBe("服务与高级");
    expect(t("topbar.conn.offline")).toBe("后端未连接");
    expect(t("sidebar.newTask")).toBe("新建任务");
    expect(t("sidebar.nav.tasks")).toBe("工作台");
    expect(t("sidebar.nav2.automations")).toBe("定时任务");
    expect(t("sidebar.nav2.capabilities")).toBe("能力中心");
    expect(t("sidebar.nav2.library")).toBe("记忆中心");
    expect(t("sidebar.history.recent")).toBe("最近");
    expect(t("sidebar.account.signIn")).toBe("登录 / 注册");
    expect(t("sidebar.account.local")).toBe("本地模式 · 隐私优先");
    expect(t("chat.aiDisclaimer")).toBe("AI 生成可能有误 请核实");
    expect(t("splash.starting")).toBe("正在启动本地智能体服务…");
    expect(Object.keys(zhCN).length).toBeGreaterThanOrEqual(250);
  });

  it("interpolates placeholders and keeps unknown ones", () => {
    expect(tf("topbar.conn.error", { error: "boom" })).toBe("连接错误：boom（点击重试）");
    expect(tf("topbar.conn.error", {})).toBe("连接错误：{error}（点击重试）");
    expect(tf("app.approval.pending", { count: 2 })).toBe("待审批任务（2）");
  });
});

describe("en-US dictionary", () => {
  beforeEach(() => setLocale("zh-CN"));
  afterEach(() => {
    setLocale("zh-CN");
    localStorage.clear();
  });

  it("covers exactly the same keys as zh-CN with non-empty copy", () => {
    const zhKeys = Object.keys(zhCN).sort();
    const enKeys = Object.keys(enUS).sort();
    expect(enKeys).toEqual(zhKeys);
    for (const key of zhKeys as StringKey[]) {
      expect(enUS[key].trim().length, `empty en-US value for ${key}`).toBeGreaterThan(0);
    }
  });

  it("keeps the same placeholder names as zh-CN for every key", () => {
    for (const key of Object.keys(zhCN) as StringKey[]) {
      expect(placeholders(enUS[key]), `placeholder mismatch for ${key}`).toEqual(placeholders(zhCN[key]));
    }
  });

  it("switches lookup, interpolation and Intl tag at runtime", () => {
    expect(getLocale()).toBe("zh-CN");
    setLocale("en-US");
    expect(getLocale()).toBe("en-US");
    expect(localeTag()).toBe("en-US");
    expect(t("settings.title")).toBe("Settings");
    expect(t("rail.chat.label")).toBe("New task");
    expect(tf("terminal.exitCode", { code: 3 })).toBe("Exit code 3");
    expect(tf("terminal.exitCode", {})).toBe("Exit code {code}");
    setLocale("zh-CN");
    expect(t("settings.title")).toBe("设置");
    expect(localeTag()).toBe("zh-CN");
  });

  it("persists the choice, syncs <html lang>, and restores it on init", () => {
    setLocale("en-US");
    expect(localStorage.getItem(LOCALE_STORAGE_KEY)).toBe("en-US");
    expect(document.documentElement.lang).toBe("en-US");

    // Simulate a cold start: module state resets to default, storage keeps the choice.
    setLocale(DEFAULT_LOCALE);
    expect(document.documentElement.lang).toBe("zh-CN");
    localStorage.setItem(LOCALE_STORAGE_KEY, "en-US");
    expect(initLocale()).toBe("en-US");
    expect(document.documentElement.lang).toBe("en-US");

    // Unknown / corrupted values fall back to zh-CN.
    localStorage.setItem(LOCALE_STORAGE_KEY, "fr-FR");
    expect(initLocale()).toBe("zh-CN");
    expect(document.documentElement.lang).toBe("zh-CN");
  });

  it("exposes both locale options for the settings switcher", () => {
    expect(LOCALE_OPTIONS.map((o) => o.id)).toEqual(["zh-CN", "en-US"]);
    expect(LOCALE_OPTIONS.map((o) => o.label)).toEqual(["简体中文", "English"]);
  });

  it("re-renders subscribers through useLocale when the locale changes", () => {
    function Probe() {
      useLocale();
      return createElement("span", { "data-testid": "title" }, t("settings.title"));
    }
    render(createElement(Probe));
    expect(screen.getByTestId("title").textContent).toBe("设置");
    act(() => setLocale("en-US"));
    expect(screen.getByTestId("title").textContent).toBe("Settings");
    act(() => setLocale("zh-CN"));
    expect(screen.getByTestId("title").textContent).toBe("设置");
  });
});
