import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import SkillsPanel from "./SkillsPanel";
import * as api from "../api";
import type { CapabilitiesConfig, CapabilitiesInventory, CapabilitiesMarket, CapabilityValue } from "../api";

vi.mock("../api", () => {
  class ApiError extends Error {
    kind: string;
    status?: number;
    path: string;
    base: string;
    constructor(message: string, kind: string, opts?: { status?: number; path?: string; base?: string }) {
      super(message);
      this.name = "ApiError";
      this.kind = kind;
      this.status = opts?.status;
      this.path = opts?.path || "";
      this.base = opts?.base || "";
    }
  }
  return {
    ApiError,
    getCapabilitiesConfig: vi.fn(),
    saveCapabilitiesConfig: vi.fn(),
    getCapabilitiesInventory: vi.fn(),
    getCapabilitiesMarket: vi.fn(),
    saveMarketKey: vi.fn(),
    getComputerStatus: vi.fn(),
    requestComputerPermissions: vi.fn(),
    getMcpServers: vi.fn(),
    addMcpServer: vi.fn(),
    removeMcpServer: vi.fn(),
    refreshMcpServer: vi.fn(),
    getGatewayStatus: vi.fn(),
    testGateway: vi.fn(),
    getSkillCatalog: vi.fn(),
    searchSkills: vi.fn(),
    runSkill: vi.fn(),
    installSkill: vi.fn(),
    uninstallSkill: vi.fn(),
  };
});

const TOOLS_FIELDS = [
  {
    key: "default_profile",
    kind: "select" as const,
    label_key: "cap.cfg.tools.defaultProfile",
    hint_key: "cap.cfg.tools.defaultProfileHint",
    options: ["core", "office", "coding", "web", "computer", "admin", "all"].map((value) => ({
      value,
      label_key: `cap.inv.profile.${value}.name`,
    })),
  },
  {
    key: "default_timeout",
    kind: "number" as const,
    label_key: "cap.cfg.tools.defaultTimeout",
    hint_key: "cap.cfg.tools.defaultTimeoutHint",
    min: 1,
    max: 3600,
    step: 1,
  },
  {
    key: "code_execute_timeout",
    kind: "number" as const,
    label_key: "cap.cfg.tools.codeExecuteTimeout",
    hint_key: "cap.cfg.tools.codeExecuteTimeoutHint",
    min: 1,
    max: 3600,
    step: 1,
  },
  {
    key: "max_profile_schema_tokens",
    kind: "number" as const,
    label_key: "cap.cfg.tools.maxSchemaTokens",
    hint_key: "cap.cfg.tools.maxSchemaTokensHint",
    min: 1000,
    max: 200000,
    step: 1000,
  },
];

const BROWSER_FIELDS = [
  {
    key: "homepage",
    kind: "text" as const,
    label_key: "cap.cfg.browser.homepage",
    hint_key: "cap.cfg.browser.homepageHint",
    placeholder: "https://example.com",
  },
  {
    key: "searchEngine",
    kind: "select" as const,
    label_key: "cap.cfg.browser.searchEngine",
    hint_key: "cap.cfg.browser.searchEngineHint",
    options: ["bing", "baidu", "google"].map((value) => ({
      value,
      label_key: `cap.cfg.opt.engine.${value}`,
    })),
  },
  {
    key: "permission",
    kind: "select" as const,
    label_key: "cap.cfg.browser.permission",
    hint_key: "cap.cfg.browser.permissionHint",
    options: ["ask", "read_only", "allow"].map((value) => ({
      value,
      label_key: `cap.cfg.opt.perm.${value}`,
    })),
  },
  {
    key: "allowDomains",
    kind: "textarea" as const,
    label_key: "cap.cfg.browser.allowDomains",
    hint_key: "cap.cfg.browser.allowDomainsHint",
  },
  {
    key: "blockDomains",
    kind: "textarea" as const,
    label_key: "cap.cfg.browser.blockDomains",
    hint_key: "cap.cfg.browser.blockDomainsHint",
  },
];

function makeConfig(overrides?: {
  revision?: string;
  tools?: Partial<Record<string, CapabilityValue>>;
  toolsOverridden?: Record<string, boolean>;
  browser?: Partial<Record<string, CapabilityValue>>;
  writable?: boolean;
}): CapabilitiesConfig {
  const toolsValues: Record<string, CapabilityValue> = {
    default_profile: "core",
    default_timeout: 600,
    code_execute_timeout: 600,
    max_profile_schema_tokens: 20000,
    ...(overrides?.tools || {}),
  };
  const toolsDefaults: Record<string, CapabilityValue> = {
    default_profile: "core",
    default_timeout: 600,
    code_execute_timeout: 600,
    max_profile_schema_tokens: 20000,
  };
  const browserValues: Record<string, CapabilityValue> = {
    homepage: "",
    searchEngine: "bing",
    permission: "ask",
    allowDomains: "",
    blockDomains: "",
    ...(overrides?.browser || {}),
  };
  const browserDefaults: Record<string, CapabilityValue> = {
    homepage: "",
    searchEngine: "bing",
    permission: "ask",
    allowDomains: "",
    blockDomains: "",
  };
  const writable = overrides?.writable ?? true;
  return {
    revision: overrides?.revision ?? "rev-1",
    writable,
    namespaces: [
      {
        id: "tools",
        title_key: "cap.cfg.ns.tools.title",
        desc_key: "cap.cfg.ns.tools.desc",
        writable,
        values: toolsValues,
        defaults: toolsDefaults,
        overridden:
          overrides?.toolsOverridden ??
          Object.fromEntries(
            Object.keys(toolsDefaults).map((key) => [key, toolsValues[key] !== toolsDefaults[key]])
          ),
        fields: TOOLS_FIELDS,
      },
      {
        id: "browser",
        title_key: "cap.cfg.ns.browser.title",
        desc_key: "cap.cfg.ns.browser.desc",
        writable,
        configured: true,
        values: browserValues,
        defaults: browserDefaults,
        overridden: Object.fromEntries(
          Object.keys(browserDefaults).map((key) => [key, browserValues[key] !== browserDefaults[key]])
        ),
        fields: BROWSER_FIELDS,
      },
    ],
  };
}

function makeInventory(): CapabilitiesInventory {
  return {
    ok: true,
    generated_at: 1,
    default_profile: "core",
    counts: { total: 6, enabled: 3, failed: 0 },
    groups: [
      {
        id: "task",
        title_key: "cap.inv.group.task",
        subtitle_key: "cap.inv.group.task.desc",
        errors: [],
        items: [
          {
            id: "profile:core",
            kind: "profile",
            group: "task",
            name: "entelechy.tools.profile.core",
            short: "core",
            status: "enabled",
            enabled: true,
            conditional: false,
            failed: false,
            source: "builtin",
            description: "",
            condition_kind: null,
            config_state: "enabled",
            runtime: "active",
            counts: { tools: 2 },
            tools: [
              { name: "read_file" },
              { name: "write_file" },
            ],
            meta: {},
          },
          {
            id: "profile:web",
            kind: "profile",
            group: "task",
            name: "entelechy.tools.profile.web",
            short: "web",
            status: "conditional",
            enabled: false,
            conditional: true,
            failed: false,
            source: "builtin",
            description: "",
            condition_kind: "intent",
            config_state: "conditional",
            runtime: "pending",
            counts: { tools: 1 },
            tools: [{ name: "web_search" }],
            meta: {},
          },
        ],
      },
      {
        id: "global",
        title_key: "cap.inv.group.global",
        subtitle_key: "cap.inv.group.global.desc",
        errors: [],
        items: [
          {
            id: "browser",
            kind: "browser",
            group: "global",
            name: "entelechy.browser",
            short: "browser",
            status: "enabled",
            enabled: true,
            conditional: false,
            failed: false,
            source: "builtin",
            description: "",
            condition_kind: null,
            config_state: "enabled",
            runtime: "active",
            meta: {
              relay_connected: true,
              relay_pending: 0,
              available: true,
              browser_installed: true,
            },
          },
          {
            id: "mcp:demo",
            kind: "mcp",
            group: "global",
            name: "mcp.demo",
            short: "demo",
            status: "enabled",
            enabled: true,
            conditional: false,
            failed: false,
            source: "mcp",
            description: "演示服务器",
            condition_kind: null,
            config_state: "enabled",
            runtime: "active",
            counts: { tools: 1 },
            tools: [{ name: "echo", prefixed: "mcp_demo_echo", description: "回声" }],
            meta: { url: "https://demo.example/mcp", transport: "http" },
          },
          {
            id: "skill:web_research",
            kind: "skill",
            group: "global",
            name: "skill.web_research",
            short: "web_research",
            status: "enabled",
            enabled: true,
            conditional: false,
            failed: false,
            source: "builtin",
            description: "",
            condition_kind: null,
            config_state: "enabled",
            runtime: "active",
            meta: {
              version: "1.0",
              has_scripts: false,
              path: "/skills/builtin/web_research",
              triggers: ["搜索", "网页"],
            },
          },
        ],
      },
    ],
  };
}

function makeMarket(configured = false): CapabilitiesMarket {
  return {
    ok: true,
    configured,
    key_hint: configured ? "sk-t...7890" : "",
    query: "",
    total: configured ? 2 : 0,
    source: configured ? "skillhub" : "local",
    note: configured ? "" : "skillhub_key_missing",
    errors: [],
    local: [
      {
        name: "web_research",
        version: "1.0",
        description: "Web Research Skill",
        author: "Entelechy",
        category: "research",
        triggers: ["搜索", "网页"],
        source: "builtin",
        path: "/skills/builtin/web_research",
        has_scripts: false,
        installed: false,
        remote_slug: "",
      },
      {
        name: "pdf_tools",
        version: "1.0",
        description: "PDF helper",
        author: "community",
        category: "office",
        triggers: [],
        source: "installed",
        path: "/skills/installed/pdf_tools",
        has_scripts: true,
        installed: true,
        remote_slug: "pdf-tools",
      },
    ],
    categories: [
      { key: "office-efficiency", label: "办公效率", label_en: "Office" },
      { key: "data-analysis", label: "数据分析", label_en: "Data analysis" },
    ],
    remote: [
      {
        slug: "pdf-helper",
        name: "PDF Helper",
        namespace: "community",
        canonical: "@community/pdf-helper",
        version: "1.2.0",
        description: "Extract text from PDF",
        category: "office-efficiency",
        category_label: "办公效率",
        author: "community",
        verified: true,
        source: "community",
        icon_url: "",
        stars: 42,
        downloads: 1200,
        tags: ["pdf", "office"],
        url: "https://skillhub.cn/skills/@community/pdf-helper",
        installed: false,
      },
      {
        slug: "sheet-ai",
        name: "Sheet AI",
        namespace: "alice",
        canonical: "@alice/sheet-ai",
        version: "0.9.1",
        description: "Analyze spreadsheets",
        category: "data-analysis",
        category_label: "数据分析",
        author: "alice",
        verified: false,
        source: "community",
        icon_url: "",
        stars: 7,
        downloads: 30,
        tags: [],
        url: "https://skillhub.cn/skills/@alice/sheet-ai",
        installed: true,
      },
    ],
  };
}

function setupDefaults() {
  vi.mocked(api.getCapabilitiesConfig).mockResolvedValue(makeConfig());
  vi.mocked(api.saveCapabilitiesConfig).mockImplementation(async (payload) => {
    const patch = payload.patch;
    return {
      ok: true,
      config: makeConfig({
        revision: `${payload.revision}-next`,
        tools: payload.namespace === "tools" ? patch : undefined,
        browser: payload.namespace === "browser" ? patch : undefined,
      }),
    };
  });
  vi.mocked(api.getCapabilitiesInventory).mockResolvedValue(makeInventory());
  vi.mocked(api.getCapabilitiesMarket).mockResolvedValue(makeMarket(false));
  vi.mocked(api.saveMarketKey).mockResolvedValue({ ok: true, configured: true, valid: true, note: "" });
  vi.mocked(api.getComputerStatus).mockResolvedValue({
    platform: "macos",
    supported: true,
    screen_recording: true,
    accessibility: false,
  });
  vi.mocked(api.requestComputerPermissions).mockResolvedValue({
    screen_recording: true,
    accessibility: true,
  });
  vi.mocked(api.getMcpServers).mockResolvedValue([
    {
      name: "demo",
      transport: "http",
      url: "https://demo.example/mcp",
      connected: true,
      tool_count: 1,
      configured: true,
      tools: [{ name: "echo", prefixed: "mcp_demo_echo", description: "回声" }],
    },
  ]);
  vi.mocked(api.addMcpServer).mockResolvedValue({ name: "feishu", connected: true, server: null });
  vi.mocked(api.removeMcpServer).mockResolvedValue({ ok: true, removed: true });
  vi.mocked(api.refreshMcpServer).mockResolvedValue({ ok: true, tools: 2 });
  vi.mocked(api.getGatewayStatus).mockResolvedValue({
    ok: true,
    default: "feishu",
    log_count: 0,
    logs: [],
    channels: {
      feishu: {
        id: "feishu",
        label: "飞书",
        icon: "send",
        desc: "飞书机器人",
        group: "office",
        bound: true,
        enabled: true,
        tested_ok: true,
      } as any,
      telegram: {
        id: "telegram",
        label: "Telegram",
        icon: "send",
        desc: "Telegram 机器人",
        group: "channel",
        bound: false,
        enabled: false,
        tested_ok: false,
      } as any,
    },
  });
  vi.mocked(api.testGateway).mockResolvedValue({ ok: true });
  vi.mocked(api.getSkillCatalog).mockResolvedValue({
    count: 2,
    skills: [
      {
        name: "web_research",
        version: "1.0",
        description: "Web Research Skill",
        author: "Entelechy",
        category: "research",
        triggers: ["搜索", "网页"],
        source: "builtin",
        path: "/skills/builtin/web_research",
        has_scripts: false,
        installed: false,
        remote_slug: "",
      } as any,
      {
        name: "pdf_tools",
        version: "1.0",
        description: "PDF helper",
        author: "community",
        category: "office",
        triggers: [],
        source: "installed",
        path: "/skills/installed/pdf_tools",
        has_scripts: true,
        installed: true,
        remote_slug: "pdf-tools",
      } as any,
    ],
  });
  vi.mocked(api.searchSkills).mockResolvedValue({
    query: "pdf",
    local: [],
    remote: [
      {
        slug: "pdf-helper",
        name: "PDF Helper",
        description: "Extract text from PDF",
        category: "office",
        installed: false,
      } as any,
    ],
    remote_available: true,
    note: "",
  });
  vi.mocked(api.runSkill).mockResolvedValue({
    success: true,
    mode: "prompt",
    name: "web_research",
    output: "",
    error: "",
    instructions: "do it",
    references: {},
  });
  vi.mocked(api.installSkill).mockResolvedValue({ success: true, message: "ok" });
  vi.mocked(api.uninstallSkill).mockResolvedValue({ success: true, message: "ok" });
}

beforeEach(() => {
  vi.clearAllMocks();
  setupDefaults();
});

afterEach(() => {
  localStorage.clear();
});


async function openRow(selector: string): Promise<HTMLElement> {
  let card: HTMLElement | null = null;
  await waitFor(() => {
    card = document.querySelector(selector) as HTMLElement | null;
    expect(card).not.toBeNull();
  });
  fireEvent.click(card!.querySelector(".capability-card__hit") as HTMLElement);
  return card!;
}

describe("CapabilityCenter installed tab", () => {
  it("renders real config namespaces and saves a staged patch with revision", async () => {
    render(<SkillsPanel onClose={() => {}} onUseSkill={() => {}} />);
    expect(await screen.findByRole("heading", { name: "内置能力配置" })).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: "已安装" })).toHaveAttribute("aria-selected", "true");
    expect(screen.getByText("浏览器策略")).toBeInTheDocument();

    await openRow('.capability-config__card[data-namespace="tools"]');
    const profile = (await screen.findByLabelText("默认工具集")) as HTMLSelectElement;
    expect(profile.value).toBe("core");
    fireEvent.change(profile, { target: { value: "coding" } });
    expect(screen.getByText("未保存")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "保存" }));
    await waitFor(() =>
      expect(api.saveCapabilitiesConfig).toHaveBeenCalledWith({
        namespace: "tools",
        patch: { default_profile: "coding" },
        revision: "rev-1",
      })
    );
    expect(await screen.findByText("能力配置已保存")).toBeInTheDocument();
    await waitFor(() => expect(screen.queryByText("未保存")).not.toBeInTheDocument());
    expect((screen.getByLabelText("默认工具集") as HTMLSelectElement).value).toBe("coding");
  });

  it("shows overridden badges and restores defaults into the draft", async () => {
    vi.mocked(api.getCapabilitiesConfig).mockResolvedValue(
      makeConfig({ tools: { default_profile: "web" }, toolsOverridden: { default_profile: true } })
    );
    render(<SkillsPanel onClose={() => {}} onUseSkill={() => {}} />);
    expect(await screen.findByText(/已覆盖/)).toBeInTheDocument();
    await openRow('.capability-config__card[data-namespace="tools"]');
    expect((screen.getByLabelText("默认工具集") as HTMLSelectElement).value).toBe("web");

    fireEvent.click(screen.getAllByRole("button", { name: "恢复默认" })[0]);
    expect((screen.getByLabelText("默认工具集") as HTMLSelectElement).value).toBe("core");
    fireEvent.click(screen.getByRole("button", { name: "保存" }));
    await waitFor(() =>
      expect(api.saveCapabilitiesConfig).toHaveBeenCalledWith({
        namespace: "tools",
        patch: { default_profile: "core" },
        revision: "rev-1",
      })
    );
  });

  it("discards staged edits without calling the backend", async () => {
    render(<SkillsPanel onClose={() => {}} onUseSkill={() => {}} />);
    await openRow('.capability-config__card[data-namespace="tools"]');
    const timeout = (await screen.findByLabelText("默认工具超时（秒）")) as HTMLInputElement;
    fireEvent.change(timeout, { target: { value: "120" } });
    expect(screen.getByText("未保存")).toBeInTheDocument();
    const discard = screen
      .getAllByRole("button", { name: "放弃修改" })
      .find((button) => !(button as HTMLButtonElement).disabled) as HTMLElement;
    fireEvent.click(discard);
    expect(timeout.value).toBe("600");
    expect(screen.queryByText("未保存")).not.toBeInTheDocument();
    expect(api.saveCapabilitiesConfig).not.toHaveBeenCalled();
  });

  it("validates numeric ranges locally before saving", async () => {
    render(<SkillsPanel onClose={() => {}} onUseSkill={() => {}} />);
    await openRow('.capability-config__card[data-namespace="tools"]');
    const timeout = (await screen.findByLabelText("默认工具超时（秒）")) as HTMLInputElement;
    fireEvent.change(timeout, { target: { value: "0" } });
    fireEvent.click(screen.getByRole("button", { name: "保存" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("填写的内容不符合要求：默认工具超时（秒）");
    expect(api.saveCapabilitiesConfig).not.toHaveBeenCalled();
  });

  it("keeps the draft and reports the conflict when the revision is stale", async () => {
    vi.mocked(api.saveCapabilitiesConfig).mockRejectedValueOnce(
      new api.ApiError("conflict", "http", { status: 409 })
    );
    render(<SkillsPanel onClose={() => {}} onUseSkill={() => {}} />);
    await openRow('.capability-config__card[data-namespace="tools"]');
    const profile = (await screen.findByLabelText("默认工具集")) as HTMLSelectElement;
    fireEvent.change(profile, { target: { value: "all" } });
    fireEvent.click(screen.getByRole("button", { name: "保存" }));
    expect(await screen.findByText("设置已在其他位置更新。请放弃修改后重试。")).toBeInTheDocument();
    expect((screen.getByLabelText("默认工具集") as HTMLSelectElement).value).toBe("all");
    await waitFor(() => expect(api.getCapabilitiesConfig).toHaveBeenCalledTimes(2));
    expect(screen.getByText("未保存")).toBeInTheDocument();
  });

  it("shows a load error with retry when config cannot be fetched", async () => {
    vi.mocked(api.getCapabilitiesConfig).mockRejectedValueOnce(new Error("network down"));
    render(<SkillsPanel onClose={() => {}} onUseSkill={() => {}} />);
    expect(await screen.findByText("network down")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "重试" }));
    await openRow('.capability-config__card[data-namespace="tools"]');
    expect(await screen.findByLabelText("默认工具集")).toBeInTheDocument();
  });

  it("lists grouped capabilities, expands details, and filters with search + Escape", async () => {
    render(<SkillsPanel onClose={() => {}} onUseSkill={() => {}} />);
    expect(await screen.findByText("任务能力")).toBeInTheDocument();
    expect(screen.getByText("全局能力")).toBeInTheDocument();
    expect(screen.getByText("核心工具集")).toBeInTheDocument();
    expect(screen.getByText("条件启用")).toBeInTheDocument();

    const browserCard = screen.getByText("浏览器中继").closest(".capability-inv__card") as HTMLElement;
    fireEvent.click(browserCard.querySelector(".capability-card__hit") as HTMLElement);
    await waitFor(() => expect(browserCard.querySelector(".capability-inv__details")).not.toBeNull());
    const browserDetails = browserCard.querySelector(".capability-inv__details") as HTMLElement;
    expect(browserDetails).toHaveTextContent("完整名称");
    expect(browserDetails).toHaveTextContent("entelechy.browser");
    expect(browserDetails).toHaveTextContent("桌面中继");
    expect(browserDetails).toHaveTextContent("已连接");
    expect(browserDetails).toHaveTextContent("就绪");

    const skillCard = screen.getByText("网络研究").closest(".capability-inv__card") as HTMLElement;
    fireEvent.click(skillCard.querySelector(".capability-card__hit") as HTMLElement);
    const skillDetails = skillCard.querySelector(".capability-inv__details") as HTMLElement;
    expect(skillDetails).toHaveTextContent("仅提示词");
    expect(skillDetails).toHaveTextContent("/skills/builtin/web_research");
    expect(skillDetails).toHaveTextContent("搜索");

    const search = screen.getByLabelText("搜索能力列表");
    fireEvent.change(search, { target: { value: "mcp" } });
    expect(screen.queryByText("核心工具集")).not.toBeInTheDocument();
    expect(screen.getByText("demo")).toBeInTheDocument();

    fireEvent.keyDown(document, { key: "Escape" });
    await waitFor(() => expect((screen.getByLabelText("搜索能力列表") as HTMLInputElement).value).toBe(""));
    expect(screen.getByText("核心工具集")).toBeInTheDocument();
  });

  it("filters the capability list by kind chip", async () => {
    render(<SkillsPanel onClose={() => {}} onUseSkill={() => {}} />);
    expect(await screen.findByText("任务能力")).toBeInTheDocument();
    const chips = document.querySelector(".capability-inv__chips-bar") as HTMLElement;
    fireEvent.click(within(chips).getByRole("button", { name: /^技能/ }));
    expect(screen.queryByText("核心工具集")).not.toBeInTheDocument();
    expect(screen.getByText("网络研究")).toBeInTheDocument();
    fireEvent.click(within(chips).getByRole("button", { name: /^全部/ }));
    expect(screen.getByText("核心工具集")).toBeInTheDocument();
  });

  it("shows an empty result state for unmatched searches", async () => {
    render(<SkillsPanel onClose={() => {}} onUseSkill={() => {}} />);
    await screen.findByText("任务能力");
    fireEvent.change(screen.getByLabelText("搜索能力列表"), { target: { value: "zzz-nope" } });
    expect(await screen.findByText("没有匹配的能力")).toBeInTheDocument();
  });

  it("surfaces inventory errors and retries", async () => {
    vi.mocked(api.getCapabilitiesInventory).mockRejectedValueOnce(new Error("inventory broke"));
    render(<SkillsPanel onClose={() => {}} onUseSkill={() => {}} />);
    expect(await screen.findByText("inventory broke")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "重试" }));
    expect(await screen.findByText("任务能力")).toBeInTheDocument();
  });
});

describe("CapabilityCenter action rows", () => {
  it("refreshes, adds and removes MCP servers with confirmation", async () => {
    render(<SkillsPanel onClose={() => {}} onUseSkill={() => {}} />);
    await waitFor(() =>
      expect(document.querySelector('[data-action="mcp"] .capability-summary')).not.toBeNull()
    );
    const card = await openRow('[data-action="mcp"]');
    expect(await within(card).findByText("demo")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "刷新 demo" }));
    await waitFor(() => expect(api.refreshMcpServer).toHaveBeenCalledWith("demo"));

    fireEvent.click(screen.getByRole("button", { name: "添加服务器" }));
    fireEvent.change(screen.getByLabelText("名称，例如 feishu"), { target: { value: "feishu" } });
    fireEvent.change(screen.getByLabelText("服务器地址，例如 http://127.0.0.1:3100"), {
      target: { value: "http://127.0.0.1:3100" },
    });
    fireEvent.click(screen.getByRole("button", { name: "添加" }));
    await waitFor(() =>
      expect(api.addMcpServer).toHaveBeenCalledWith({ name: "feishu", url: "http://127.0.0.1:3100" })
    );

    fireEvent.click(screen.getByRole("button", { name: "移除 demo" }));
    expect(await screen.findByText("移除 MCP 服务器")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "确认移除" }));
    await waitFor(() => expect(api.removeMcpServer).toHaveBeenCalledWith("demo"));
  });

  it("tests gateway channels and opens the gateway configuration", async () => {
    const onOpenGateway = vi.fn();
    render(<SkillsPanel onClose={() => {}} onUseSkill={() => {}} onOpenGateway={onOpenGateway} />);
    await waitFor(() =>
      expect(document.querySelector('[data-action="gateway"] .capability-summary')).not.toBeNull()
    );
    const card = await openRow('[data-action="gateway"]');
    expect(await within(card).findByText("飞书机器人")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "测试 飞书" }));
    await waitFor(() => expect(api.testGateway).toHaveBeenCalledWith("feishu"));
    expect(await screen.findByText("飞书 连接正常")).toBeInTheDocument();

    fireEvent.click(screen.getAllByRole("button", { name: "去配置" })[0]);
    expect(onOpenGateway).toHaveBeenCalled();
  });

  it("lists local skills, runs them, and installs from the market", async () => {
    const onUseSkill = vi.fn();
    render(<SkillsPanel onClose={() => {}} onUseSkill={onUseSkill} />);
    await waitFor(() =>
      expect(document.querySelector('[data-action="skills"] .capability-summary')).not.toBeNull()
    );
    const card = await openRow('[data-action="skills"]');
    const scope = within(card);
    expect(await scope.findByText("网络研究")).toBeInTheDocument();
    expect(scope.getByText("PDF helper")).toBeInTheDocument();

    fireEvent.click(scope.getByRole("button", { name: "运行技能 网络研究" }));
    await waitFor(() => expect(api.runSkill).toHaveBeenCalledWith("web_research"));
    await waitFor(() => expect(onUseSkill).toHaveBeenCalledWith("web_research"));

    fireEvent.click(scope.getByRole("button", { name: "探索市场" }));
    fireEvent.change(scope.getByLabelText("搜索技能"), { target: { value: "pdf" } });
    await waitFor(() => expect(api.searchSkills).toHaveBeenCalledWith("pdf", 20));
    expect(await scope.findByText("PDF Helper")).toBeInTheDocument();
    fireEvent.click(scope.getByRole("button", { name: "安装 PDF Helper" }));
    await waitFor(() => expect(api.installSkill).toHaveBeenCalledWith("pdf-helper"));
  });

  it("requests computer-use permissions and reports the result", async () => {
    vi.mocked(api.getComputerStatus)
      .mockResolvedValueOnce({ platform: "macos", supported: true, screen_recording: true, accessibility: false })
      .mockResolvedValue({ platform: "macos", supported: true, screen_recording: true, accessibility: true });
    render(<SkillsPanel onClose={() => {}} onUseSkill={() => {}} />);
    await waitFor(() =>
      expect(document.querySelector('[data-action="computer"] .capability-status')).not.toBeNull()
    );
    const card = await openRow('[data-action="computer"]');
    await waitFor(() => expect(card.querySelectorAll(".capability-pill").length).toBe(2));
    const pills = Array.from(card.querySelectorAll(".capability-pill")).map((el) => el.textContent || "");
    expect(pills[0]).toContain("屏幕录制");
    expect(pills[0]).toContain("已授权");
    expect(pills[1]).toContain("辅助功能");
    expect(pills[1]).toContain("未授权");
    fireEvent.click(screen.getByRole("button", { name: "请求权限" }));
    await waitFor(() => expect(api.requestComputerPermissions).toHaveBeenCalledWith(false));
    await waitFor(() => expect(card.querySelectorAll(".capability-pill.ok").length).toBe(2));
  });
});

describe("CapabilityCenter market tab", () => {
  it("shows the public SkillHub catalog without a key and without local/gateway sub-tabs", async () => {
    render(<SkillsPanel onClose={() => {}} onUseSkill={() => {}} />);
    fireEvent.click(await screen.findByRole("tab", { name: "技能市场" }));

    expect(await screen.findByText("PDF Helper")).toBeInTheDocument();
    expect(screen.getByText("Sheet AI")).toBeInTheDocument();
    expect(screen.queryByLabelText("SkillHub API Key")).not.toBeInTheDocument();
    expect(screen.queryByRole("tab", { name: "本地技能" })).not.toBeInTheDocument();
    expect(screen.queryByRole("tab", { name: "消息网关" })).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: "打开 SkillHub" })).toHaveAttribute("href", "https://skillhub.cn");
    expect(screen.getByRole("link", { name: "在 SkillHub 查看 PDF Helper" })).toHaveAttribute(
      "href",
      "https://skillhub.cn/skills/@community/pdf-helper"
    );
  });

  it("loads a large catalog (300) from the public directory", async () => {
    render(<SkillsPanel onClose={() => {}} onUseSkill={() => {}} />);
    fireEvent.click(await screen.findByRole("tab", { name: "技能市场" }));
    await waitFor(() => expect(api.getCapabilitiesMarket).toHaveBeenCalledWith("", 300));
  });

  it("uses a single add-plugin button that jumps straight to the market", async () => {
    render(<SkillsPanel onClose={() => {}} onUseSkill={() => {}} />);
    fireEvent.click(await screen.findByRole("button", { name: "添加插件" }));
    expect(await screen.findByLabelText("搜索社区技能")).toBeInTheDocument();
    expect(screen.queryByRole("menu")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "添加插件方式" })).not.toBeInTheDocument();
  });

  it("installs a remote skill with its namespace and version, then reloads", async () => {
    render(<SkillsPanel onClose={() => {}} onUseSkill={() => {}} />);
    fireEvent.click(await screen.findByRole("tab", { name: "技能市场" }));

    fireEvent.click(await screen.findByRole("button", { name: "安装 PDF Helper" }));
    await waitFor(() =>
      expect(api.installSkill).toHaveBeenCalledWith("pdf-helper", {
        namespace: "community",
        version: "1.2.0",
        name: "PDF Helper",
      })
    );
    expect(await screen.findByText("PDF Helper 安装成功")).toBeInTheDocument();
    await waitFor(() => expect(api.getCapabilitiesMarket).toHaveBeenCalledTimes(2));
  });

  it("searches remote skills and filters by category chips", async () => {
    render(<SkillsPanel onClose={() => {}} onUseSkill={() => {}} />);
    fireEvent.click(await screen.findByRole("tab", { name: "技能市场" }));
    expect(await screen.findByText("PDF Helper")).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText("搜索社区技能"), { target: { value: "pdf" } });
    await waitFor(() => expect(api.getCapabilitiesMarket).toHaveBeenCalledWith("pdf", 300), { timeout: 2500 });

    fireEvent.click(screen.getByRole("button", { name: "数据分析 (1)" }));
    expect(screen.queryByText("PDF Helper")).not.toBeInTheDocument();
    expect(screen.getByText("Sheet AI")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "全部 (2)" }));
    expect(screen.getByText("PDF Helper")).toBeInTheDocument();
  });
});
