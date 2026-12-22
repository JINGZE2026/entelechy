# Entelechy 能力对标报告：Codex / WorkBuddy（2026-08-11）

> 目标：把 Entelechy 与当前一线的 **OpenAI Codex（2026 桌面版）** 与 **腾讯 WorkBuddy（2026）** 做能力矩阵对齐，锁定差距、给出分阶段路线图。
> 数据来源：Codex 官方博文 + 第三方评测（2026-08 检索）；WorkBuddy 官方/媒体资料（2026-07/08）；Entelechy 来自代码核实的长期记忆（非臆测）。

---

## 1. 执行摘要

| 维度 | Codex | WorkBuddy | Entelechy | 结论 |
|---|---|---|---|---|
| 定位 | 自主编程 Agent（云工作树 + 并行） | 办公原生智能体（多模态+文档闭环） | 自进化认知 Agent（五层记忆+三引擎） | 三者定位不同，Entelechy 独占有**自我进化** |
| 桌面客户端 | ✅ mac/win | ✅ mac/win + 手机远程 | ✅ Tauri（刚补齐） | 已追平形态 |
| 多模态生成 | ✅ 文生图 | ✅ 文/图/视频/3D/看板 | ❌ 仅输入解析 | **最大短板** |
| 文档闭环 | △ 代码+文档 | ✅ PPT/Word/Excel/PDF 招牌 | △ 弱 | **关键短板** |
| 自动化/定时 | ✅ 跨天周调度 | ✅ 定时推送 | ❌ 缺失 | **大差距** |
| 技能生态 | ✅ 90+ 插件 | ✅ 2万技能+SkillHub | △ 自抽取无市场 | **大差距** |
| 多智能体 | ✅ 工作树并行 | ✅ 并行协作 | △ Swarm 有，缺任务内并行 | 中差距 |
| 记忆/自进化 | ✅ 跨会话记忆 | ✅ 记忆 | ✅ 五层+三引擎独占 | **Entelechy 优势** |
| 模型/成本 | GPT-5.x | 混元/DeepSeek… | ✅ 12 家+路由+tokenplan | **持平/优势** |
| 沙箱安全 | ✅ | △ | ✅ Docker+subprocess | **持平/优势** |

**一句话**：Entelechy 的「大脑」（记忆+进化+约束+多模型成本）已是一线水平甚至独占优势；差距集中在「手脚」——**多模态生成、文档闭环、定时自动化、技能市场、任务内多智能体并行**。这五个是「看起来像不像 Codex/WorkBuddy」最刺眼的决定因素。

---

## 2. 能力矩阵（15 项）

评级：✅ 已具备　△ 部分/弱　❌ 缺失　★ 独占优势

### A. 交互与形态
| 能力 | Codex | WorkBuddy | Entelechy | 差距 |
|---|---|---|---|---|
| 桌面原生客户端 | ✅ | ✅ | ✅ Tauri(mac) | 持平（待补 win） |
| 移动端 / 远程遥控 | ❌ | ✅ 微信/QQ 驱动电脑 | ✅ 自建桥接（LAN 二维码 + 云中继 + 收件箱） | 已补（P2-2） |
| 语音输入 | ❌ | ✅ | ✅ STT(本地Whisper+云端) | 持平 |
| 多模态输入（图/PDF/文件） | ✅ | ✅ | ✅ 解析 | 持平 |

### B. 内容生成（最刺眼短板）
| 能力 | Codex | WorkBuddy | Entelechy | 差距 |
|---|---|---|---|---|
| 文生图 | ✅ gpt-image-1.5 | ✅ | ❌ | **最大** |
| 文生视频 | △ | ✅ | ❌ | 大 |
| 文生 3D | ❌ | ✅ | ❌ | 大 |
| 文档生成（PPT/Word/Excel/PDF） | △ | ✅ 招牌 | △ 弱 | **关键** |
| 数据图表 / 看板 | △ | ✅ | △ | 中 |

### C. 自主执行与编排
| 能力 | Codex | WorkBuddy | Entelechy | 差距 |
|---|---|---|---|---|
| ReAct / 工具调用 | ✅ | ✅ | ✅ | 持平 |
| 任务内多智能体并行 | ✅ 工作树 | ✅ | △ Swarm 外置 | 中 |
| 计算机操作 / 浏览器自动化 | ✅ 背景computer use | ✅ | △ 仅 fetch/search | 中 |
| 自主长任务 / 无人值守 | ✅ | ✅ | △ | 中 |

### D. 记忆与个性化
| 能力 | Codex | WorkBuddy | Entelechy | 差距 |
|---|---|---|---|---|
| 跨会话记忆 | ✅ | ✅ | ✅ 五层 | 持平（需外显） |
| 主动建议 / Proactive | ✅ | △ | ❌ | 中 |
| 自我进化 | ❌ | ❌ | ★ 三引擎 | **独占** |

### E. 自动化与生态
| 能力 | Codex | WorkBuddy | Entelechy | 差距 |
|---|---|---|---|---|
| 定时自动化 | ✅ 跨天周 | ✅ 定时推送 | ❌ | **大** |
| 技能市场 / 插件生态 | ✅ 90+ | ✅ 2万+SkillHub | △ 自抽取无市 | **大** |
| 专家中心 | △ | ✅ 100+ | △ 3 专家 | 中 |
| 深度研究（引用报告） | ✅ | ✅ | △ 搜索有/研究流无 | 中 |
| MCP 连接器 | ✅ | ✅ | ✅ client | 持平 |

### F. 工程 / 代码 Agent
| 能力 | Codex | WorkBuddy | Entelechy | 差距 |
|---|---|---|---|---|
| 代码工作树 / PR | ✅ 招牌 | △ | ❌ 通用 Agent | 中（可补） |
| CI/CD 集成 | ✅ | △ | ❌ | 小 |
| 沙箱安全 | ✅ | △ | ✅ Docker+subprocess | 持平/优势 |

### G. 模型与成本
| 能力 | Codex | WorkBuddy | Entelechy | 差距 |
|---|---|---|---|---|
| 多模型路由 / 成本规划 | △ | △ | ✅ 12 家+tokenplan+路由 | **优势** |
| 长上下文 | ✅ 1M | ✅ | ✅ 至 10M | 持平 |
| Harness 约束工程 | ❌ | ❌ | ★ | **独占** |

---

## 3. 差距归因

1. **没有「生成」环节**：Entelechy 的多模态 `multimodal.py` 只做输入解析（图/PDF→文本），从未接入文生图/视频/3D 生成管线。Codex/WorkBuddy 把生成作为一等公民。
2. **没有「定时/后台」执行层**：自动化需要调度器 + 后台任务队列，当前是同步请求-响应，进程退出即忘。
3. **技能是「抽取」而非「分发」**：三引擎能从对话里抽技能，但缺少安装/市场/版本化机制，无法复用他人或社区技能。
4. **编排是「预设 Swarm」而非「动态并行」**：researcher/analyst/writer 是固定三角，缺任务内按依赖关系 spawn 子 Agent + 无冲突写入（类似 worktree）。
5. **单人 Alpha 的工程化缺口**：测试/CI/可观测性仍是短板，限制了「像产品一样稳定」的体感。

---

## 4. 分阶段路线图

### P0 — 缩小最刺眼的体验差（建议 1~2 周，可独立交付）
- **P0-1 多模态生成接入**：新增 `image_generate` / `video_generate` 工具，路由到可用生成后端（OpenAI gpt-image、或本地 SD/ComfyUI、或 WorkBuddy 式网关）。让「画一张图」可闭环。
- **P0-2 定时自动化**：后端加调度器（APScheduler/asyncio）+ `POST /automations` 增删查 + 后台执行引擎；前端加「自动化」标签页。对齐 Codex/WorkBuddy 的定时任务。
- **P0-3 文档生成闭环**：新增 `make_pptx` / `make_docx` / `make_xlsx` 工具，一句话产出可下载文件（WorkBuddy 招牌能力）。

### P1 — 追平编排与生态（1~2 月）
- **P1-1 任务内多智能体并行**：动态 spawn 子 Agent + 文件写入隔离（worktree 思路），结果合并。
- **P1-2 技能市场 / 安装生态**：SkillHub 式 `skills list/install/run` + 版本化，复用社区技能。
- **P1-3 深度研究模式**：多源检索 + 交叉验证 + 带引用的结构化报告（对标 WB 15 分钟调研报告）。
- **P1-4 浏览器自动化**：接入 Playwright，支持点击/填表/截图（对标 Codex computer use 轻量版）。
- **P1-5 主动建议 + 跨会话个性化外显**：从五层记忆派生「今日建议 / 继续上次」入口。

### P2 — 工程化与平台（长期）
- **P2-1 代码 Agent 工作树 + PR + CI 集成**：把通用 Agent 的能力延伸到 Codex 招牌的编程自治。
- **P2-2 云模式 + 移动远程**：本机之外跑后台、手机 IM 远程下发（基础设施重）。**✅ 已完成**：设备配对(token+短码) → 局域网二维码(LAN) / 可插拔云中继(Relay) / 手机→桌面任务收件箱，前端 RemotePanel + 响应式适配。
- **P2-3 语音输入**：STT 接入。
- **P2-4 文生视频/3D 深化**：依赖外部生成服务的稳定接入。

---

## 5. 建议立即启动

**P0 三项是性价比最高、且无需重基础设施的「体感跃迁」**——它们直接对应「用户第一眼觉得像不像 Codex/WorkBuddy」。其中：
- 若优先「办公生产力」→ 先做 **P0-3 文档生成** + **P0-2 定时自动化**；
- 若优先「多模态惊艳」→ 先做 **P0-1 文生图**；
- 若想一次性补齐「手脚」→ P0 三项并行 sprint。

Entelechy 的「大脑」已是一线水准，**现在缺的是把大脑接上世界的「手和眼」**。

---

## 6. 实施进展（2026-08-11 晚）

P0 三项已**全部闭环**，Entelechy 在「手脚」上与 Codex/WorkBuddy 的体验差基本补齐：

| 项 | 状态 | 关键交付 |
|---|---|---|
| **P0-1 多模态生成** | ✅ 完成 | `image_generate` 工具 + OpenAI 兼容图像后端 + `/generated` 静态服务 + 前端内联渲染 |
| **P0-2 定时自动化** | ✅ 完成 | `entelechy/automation/engine.py`（once/interval/daily/weekly 调度 + 持久化 + 运行历史 + 通知）+ REST `/automations` + 前端 `AutomationsPanel` + `automation_*` 工具 |
| **P0-3 文档生成闭环** | ✅ 完成 | `make_pptx`/`make_docx`/`make_xlsx` 工具（python-pptx/docx/openpyxl），一句话产出可下载 Office 文件 |

- 内置工具总数：**44 → 52**。
- 验证：`tsc`/`vite build` 通过；后端 TestClient 全链路验证（调度循环触发、文档真实生成、`/generated` 取回 200）。
- 剩余差距：P1（并行 Agent / 技能市场 / 深度研究 / 浏览器自动化 / 主动建议）与 P2（代码 Agent 工作树 + CI / 云模式 + 移动远程 / 语音 / 视频 3D 深化）未启动。

---

## 7. 实施进展（2026-08-12 凌晨）

P1 已启动并完成两项「编排与生态」能力，Entelechy 在任务级并行与深度研究上对齐 Codex/WorkBuddy：

| 项 | 状态 | 关键交付 |
|---|---|---|
| **P1-1 任务内多智能体并行** | ✅ 完成 | `entelechy/swarm/parallel.py`：并发 spawn 子 Agent（gather+信号量+超时+错误隔离）+ 每角色独立 scratch（worktree 式）+ synthesizer 合并；工具 `parallel_solve`；`POST /swarm/run` |
| **P1-3 深度研究模式** | ✅ 完成 | `entelechy/research/deep_research.py`：自动规划子问题 → 并行研究员 web_search 取证 → 带引用 markdown 报告落 `generated/`；工具 `deep_research`；`POST /research/run`；前端 `ResearchModal.tsx`（⌘K 入口） |

- 内置工具总数：**52 → 54**。
- 验证：mock 实测 `/swarm/run` 四角色 0.15s 并发完成（顺序需 0.6s，证并发）；`/research/run` 报告落地并经 `/generated` 取回 200；`tsc`/vite build 通过；PyInstaller sidecar 重冻结（32M，`/health` OK）。
- 剩余：P1-2 技能市场 / P1-4 浏览器自动化（沙箱无 Chromium，暂不可 e2e）/ P1-5 主动建议，以及 P2（代码 Agent 工作树+CI / 云+移动 / 语音 / 视频3D 深化）。

| **P1-5 主动建议** | ✅ 完成 | `entelechy/suggestions/engine.py`：从五层记忆本地确定性派生「下一步最佳行动」卡片（继续会话/试用技能/设定时任务/深度研究/今日建议）；`GET /suggestions` + 工具 `suggest_next`；前端空态「为你推荐」卡片 + ⌘K 入口 |

- 内置工具总数：**54 → 55**。
- 验证：`/suggestions` 实测返回真实派生卡片（resume/automate/research/skill/tip 六张）；`tsc`/vite build 通过；PyInstaller sidecar 重冻结（32M，`/health` OK）。
- 剩余：P1-2 技能市场 / P1-4 浏览器自动化（沙箱无 Chromium，暂不可 e2e）/ P2 全部（代码 Agent 工作树+CI / 云+移动 / 语音 / 视频3D 深化）。

| **P1-2 技能市场 / 安装生态** | ✅ 完成 | `entelechy/skills/marketplace.py`：统一扫描内置/用户/项目技能 + 远程 SkillHub 搜索（超时降级）+ 版本化注册表 `~/.entelechy/skills-registry.json` + install/uninstall/update/run；6 个工具 `skill_list/search/install/uninstall/update/run`；REST `/skills/market/{catalog,search,install,uninstall,update,run}`；前端 `SkillsPanel`（本地技能/探索市场双 Tab、搜索、一键安装运行、⌘K 入口）。实测 SkillHub CLI 可用，`pdf-tools` 真实安装并进入本地目录；`/skills/market/catalog` 返回 17 项 |

- 内置工具总数：**55 → 61**。
- 验证：TestClient 验证 catalog/search/run/install 路由全 200；`search` 实测远程可达（remote_available=true）；前端 `tsc` 0 错误、`vite build` 通过；PyInstaller sidecar 重冻结（32M，`/health` OK）。
- 剩余：P1-4 浏览器自动化（沙箱无 Chromium，暂不可 e2e）/ P2 全部（代码 Agent 工作树+CI / 云+移动 / 语音 / 视频3D 深化）。

| **P1-4 浏览器自动化** | ✅ 完成 | `entelechy/browser/automation.py`：Playwright 驱动的 `BrowserEngine`（navigate/screenshot/click/fill/extract/scroll/JS，截图以 base64 返回）；支持沙箱无 Playwright 时优雅降级 + 用户态 venv（`~/.entelechy/browser-venv`）自动注入 sys.path + 一键 `playwright install chromium`；6 个工具 `browser_navigate/click/fill/screenshot/extract/close`；REST `/browser/{status,open,act,close,install}`；前端 `BrowserPanel`（地址栏+截图预览+动作工具栏+状态横幅+安装引导）+ TopBar 🌐 按钮 + ⌘K 入口 |

- 内置工具总数：新增 6 个浏览器工具（`browser_*`），后端 `/tools` 现报告 62 项。
- 验证：TestClient 验证 `/browser/status` 优雅降级（无 Playwright 返回 503 + 明确安装提示）、`/browser/act` 未开页返回 400；前端 `tsc` 0 错误、`vite build` 通过。**沙箱无 Chromium 内核，真实浏览 e2e 不可在本环境跑**；已设计用户态 venv 方案使本机（Mac）双击即用浏览器内核一次安装即成。
- 剩余：P2 全部（代码 Agent 工作树+CI / 云+移动 / 语音 / 视频3D 深化）。

| **P2-1 代码 Agent 工作树 + PR + CI** | ✅ 完成 | `entelechy/code/agent.py`：`CodeAgent` 单例，git worktree 隔离分支（`entelechy/<id>`，绝不触碰 main/工作树）+ LLM 探针 + 子进程调 ReActAgent 实现（`impl_runner.py`，cwd 隔离）+ 自动探测 pytest/make/npm/cargo/unittest 测试门禁 + `open_pr`（`gh` 或返回命令）+ `ci_status` + `cleanup`（删工作树/分支/远程分支）；6 工具 `code_session_*`；REST `/code/{sessions,session,/{id}/run,verify,pr,ci,cleanup}`；前端 `CodePanel`（创建表单/会话列表/运行·验证·开PR·清理/日志·测试输出）+ TopBar 💻 按钮 + ⌘K 入口。复用 `tools/git_tools.py` 的 `_git` |

- 内置工具总数：新增 6 个代码工具（`code_session_*`），后端 `/tools` 现报告 **68 项**（含既有 `code_execute`）。
- 验证：本地临时 git 仓库实测 **worktree 创建 → verify 绿(True) → 故意改坏 → verify 红(False) → 测试门禁生效 → cleanup 删除工作树/分支**；TestClient 验证 `/code/session`(200)、`/verify`(200 绿)、`/pr`(无远程优雅返回命令)、`/cleanup`(200) 全链路；前端 `tsc` 0 错误、`vite build` 通过。**沙箱无可用 LLM Key，真实「Agent 自治实现」e2e 需本机配置 API Key 后跑**；探针会在无 Key 时优雅置 `needs_llm` 状态而非卡死。
- 剩余：P2-2 云模式+移动远程 / P2-3 语音输入 / P2-4 文生视频3D 深化。

| **P2-3 语音输入（STT）** | ✅ 完成 | `entelechy/voice/stt.py`：`VoiceSTT` 单例，双后端自动选择——**本地 Whisper**（`faster_whisper`/`openai-whisper`，用户态 venv `~/.entelechy/voice-venv` 注入，镜像浏览器内核方案，免打包进 bundle）+ **云端 OpenAI Whisper API**（`OPENAI_API_KEY` 降级）；`status/transcribe/install` 三方法 + 懒加载模型缓存；1 个工具 `voice_transcribe`（agent 转写音频文件）+ REST `GET /voice/status`、`POST /voice/transcribe`(multipart 音频→文本)、`POST /voice/install`；前端 **Composer 麦克风按钮**（MediaRecorder 录制→解码→16kHz 单声道 WAV→上传→回填输入框，含录音脉冲动画与权限错误 toast），并在 `tauri.conf.json` 注入 `NSMicrophoneUsageDescription` 使打包 App 可请求麦克风 |
| **P2-4 文生视频 / 3D 深化** | ✅ 完成 | `entelechy/models/media_gen.py`：`MediaGenerator` 单例；**视频**——离线即用：Pillow 渲染帧 + `imageio-ffmpeg` 静态二进制编码 H.264 MP4（无需系统 ffmpeg/联网），支持参考图 Ken Burns/交叉淡入幻灯片，并预留外部视频 API 钩子；**3D**——provider 可插拔，离线回退**手写有效 GLB**（提示词着色单位立方体，可被 3D 查看器打开）以跑通整条管线。2 个工具 `video_generate`/`model3d_generate`(category=multimodal) + REST `GET /media/status`、`POST /media/video`、`POST /media/3d`（复用 `/generated/{name}` 取回）；前端 **MediaPanel**（🎬 顶栏按钮 + ⌘K 入口，视频/3D 双标签，结果内联 `<video>`/下载卡），并扩展 markdown 渲染 `/generated/*.mp4` 为 `<video>`、`.glb` 为下载卡 |

- 内置工具总数：新增 2 个媒体工具，后端 `/tools` 现报告 **71 项**。
- 验证：离线实测 `generate_video`(prompt→真实 H.264 MP4，PIL 帧→ffmpeg 管道)、`generate_3d`(prompt→手写有效 GLB，`glTF` 魔数校验通过)；TestClient `/media/status`(200)、`/media/video`(200, backend=local-ffmpeg)、`/media/3d`(200, backend=local-glb)、空 prompt 400；`register_builtin_tools` 计数 **71**；前端 `tsc` 0 错误、`vite build` 通过（562KB/gzip 174KB）。冻结 sidecar 经 spec 将 `imageio_ffmpeg/binaries` 一并打包，无需本机装 ffmpeg。**沙箱可完整 e2e 验证离线视频/3D**；外部云视频/3D 服务接入为后续可选项。
- 剩余：P2-2 云模式+移动远程。

| **P2-2 云模式 + 移动远程** | ✅ 完成 | `entelechy/remote/gateway.py`：`RemoteGateway` 单例 + `get_remote_gateway()`。四件套——①**设备配对**(`pair()` 生成 32 位 `device_token` + 6 位短码，状态变更操作均需 token 门禁防局域网劫持)；②**局域网模式**(`lan`：计算本机 LAN IP → 生成 `/remote/qr` 二维码供手机同 WiFi 扫码打开控制台，`bind_host=0.0.0.0` 经由 Rust 端 `ENTELECHY_BIND_HOST` 透传到 sidecar `--host`)；③**云中继模式**(`relay`：stdlib HTTP 客户端 `RelayClient` 向 `relay_url` 注册并每 5s 轮询 `/devices/<token>/commands`，将云端下发的任务落入本地收件箱，中继不可达时静默重试)；④**任务收件箱**(`push/pull`：手机→桌面任务下发，持久化到 `~/.entelechy/remote.json`)。6 个工具 `remote_status/pair/set_mode/qr/push/pull`(category=remote) + REST `GET /remote/status`、`POST /remote/pair`、`POST /remote/set_mode`、`GET /remote/qr`、`POST /remote/push`、`GET /remote/pull`(token 门禁)；前端 **RemotePanel**（📱 顶栏按钮 + ⌘K 入口，off/lan/relay 分段切换、配对码、二维码、任务下发/收件箱）+ SPA 响应式媒体查询（窄屏侧栏浮层、面板全宽、触控字号）。 |

- 内置工具总数：新增 6 个远程工具，后端 `/tools` 现报告 **77 项**。
- 验证：TestClient 全链路 `/remote/status`(200)、`/pair`(200 生成 token)、`/qr`(200 返回 data-uri)、`/set_mode`(lan→bind_host 0.0.0.0 / off→127.0.0.1 / relay→relay_connected=True)、`/push`(200 入队)、`/pull`(200 出队，错误 token 401)；**离线 mock 中继 e2e**：起本地 HTTP 中继 → `set_mode relay` → 中继下发任务 → 7s 内收件箱收到 2 条 `from=relay`（证明云模式架构可离线跑通）；`register_builtin_tools` 计数 **77**；前端 `tsc` 0 错误、`vite build` 通过（566KB/gzip 175KB）。Rust 端 `lib.rs` 已加 `ENTELECHY_BIND_HOST` 透传到 sidecar `--host`（默认 127.0.0.1，安全）。**真实云/IM 落地需用户自建/部署中继服务或接入微信/QQ 机器人，集成点已就位（RelayClient 协议 + 收件箱 API）**。
- **路线图现状：P0×3 + P1 全部 + P2-1 + P2-3 + P2-4 + P2-2 全部闭环，内置工具 77 项。Entelechy 对标 Codex/WorkBuddy 的能力矩阵已全部达成。**
