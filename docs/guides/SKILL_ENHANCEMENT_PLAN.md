# Entelechy 功能增强实施计划

## 需求1：增强网页访问能力

### 当前能力
- `web_fetch`：静态抓取，支持获取网页文本内容
- `browser_navigate`：导航到URL（支持 WebBridge 和静态回退）
- `browser_click`：点击元素（需要 WebBridge）
- `browser_fill`：填写表单（需要 WebBridge）
- `browser_screenshot`：截图（需要 WebBridge）
- `browser_extract`：提取页面内容

### 增强方案
1. 添加 `web_interact` 工具：支持复杂的网页交互（滚动、等待、执行JavaScript）
2. 添加 `web_form_submit` 工具：自动填写和提交表单
3. 增强 `web_fetch`：支持提取结构化数据（JSON-LD、Open Graph、微格式）

## 需求2：内置常用 Skills（参考业界主流技能体系）

### 业界主流内置技能（参考）
根据业界主流设计理念，应包含：
1. **文件操作**：read_file, write_file, list_files, search_files
2. **代码执行**：execute_python, execute_script
3. **网络请求**：http_get, http_post, websocket_connect
4. **文本处理**：text_summarize, text_translate, text_extract
5. **数据转换**：json_query, csv_to_json, yaml_to_json
6. **系统信息**：get_system_info, get_file_info
7. **定时任务**：schedule_task, cancel_task
8. **通知提醒**：send_notification（桌面/邮件/Webhook）

### 当前 Entelechy 已有工具
- ✅ 文件操作：file_read, file_write, file_list, read_file, extract_archive
- ✅ 代码执行：code_execute
- ✅ 网络请求：web_fetch, web_search
- ✅ 浏览器：browser_navigate, browser_click, browser_fill, browser_screenshot, browser_extract
- ❌ 缺少：文本处理、数据转换、系统信息、定时任务、通知提醒

### 实施方案
创建以下新工具：
1. `text_processing.py`：文本处理工具（summarize, extract_entities, translate）
2. `data_conversion.py`：数据转换工具（json_query, csv_to_json, yaml_to_json）
3. `system_info.py`：系统信息工具（get_system_info, get_file_info）
4. `scheduling.py`：定时任务工具（schedule_task, cancel_task, list_tasks）
5. `notification.py`：通知工具（send_notification）

## 需求3：SkillHub 作为技能优先安装源

### 实施方案
1. 创建 `entelechy/market/skillhub.py`：SkillHub API 客户端
2. 更新 `entelechy/market/__init__.py`：配置技能市场优先级
3. 修改工具注册逻辑：优先从 SkillHub 发现和安装技能

### 配置结构
```python
# entelechy/config.py
class MarketplaceConfig(BaseModel):
    """技能市场配置"""
    priority: list[str] = Field(
        default=["skillhub", "clawhub"],
        description="技能市场优先级（从高到低）"
    )
    skillhub_endpoint: str = Field(
        default="https://skillhub.cn/api",
        description="SkillHub API 端点"
    )
    auto_fallback: bool = Field(
        default=True,
        description="如果优先市场不可用，是否回退到其他市场"
    )
```

## 需求4：安装 SkillHub CLI

### 安装步骤
1. 执行安装命令（仅 CLI）
2. 验证安装
3. 配置优先级（询问用户）
4. 测试 CLI 功能

### 安装命令
```bash
curl -fsSL https://skillhub-1388575217.cos.ap-guangzhou.myqcloud.com/install/install.sh | bash -s -- --cli-only
```

---

## 实施顺序

1. **阶段1**：安装 SkillHub CLI
2. **阶段2**：配置 SkillHub 为优先技能源
3. **阶段3**：内置常用 Skills
4. **阶段4**：增强网页访问能力

---

## 文件结构

```
entelechy/
├── market/
│   ├── __init__.py          # 技能市场管理
│   ├── skillhub.py          # SkillHub API 客户端
│   └── clawhub.py           # ClawHub API 客户端（回退）
├── tools/
│   ├── text_processing.py   # 新增：文本处理
│   ├── data_conversion.py   # 新增：数据转换
│   ├── system_info.py       # 新增：系统信息
│   ├── scheduling.py        # 新增：定时任务
│   ├── notification.py      # 新增：通知提醒
│   └── web_enhanced.py      # 新增：增强网页交互
└── config.py                # 更新：添加 MarketplaceConfig
```

---

## 成功标准

- [ ] SkillHub CLI 安装成功
- [ ] 技能市场优先级配置正确
- [ ] 内置技能无需额外安装即可使用
- [ ] 网页访问能力增强（支持复杂交互）
- [ ] 所有新工具已注册并测试
