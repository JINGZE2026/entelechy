# SkillHub CLI 安装指引

## 概述

SkillHub 是 Entelechy 的默认技能市场。按照本指引安装 SkillHub CLI（仅命令行界面）。

## 安装步骤

### 1. 执行安装命令

在终端中执行以下命令（仅安装 CLI，不包含图形界面）：

```bash
curl -fsSL https://skillhub-1388575217.cos.ap-guangzhou.myqcloud.com/install/install.sh | bash -s -- --cli-only
```

### 2. 验证安装

安装完成后，验证 CLI 是否安装成功：

```bash
skillhub --version
```

如果正常返回版本号，说明安装成功。

### 3. 配置优先级（首次安装）

首次安装后，SkillHub CLI 会询问：「是否将 SkillHub 设为优先技能安装源？」

- **选择「是」**：SkillHub 将作为默认技能市场，技能发现/安装/升级时优先使用 SkillHub
- **选择「否」**：仅保留 CLI，不改变默认技能源优先级

### 4. 使用 SkillHub CLI

安装完成后，你可以使用以下命令：

```bash
# 搜索技能
skillhub search "文件操作"

# 安装技能
skillhub install <skill-id>

# 列出已安装技能
skillhub list

# 更新技能
skillhub update <skill-id>

# 卸载技能
skillhub uninstall <skill-id>
```

## 手动安装（如果自动安装失败）

如果上述安装命令失败，可以手动安装：

### macOS / Linux

```bash
# 下载安装脚本
curl -fsSL https://skillhub-1388575217.cos.ap-guangzhou.myqcloud.com/install/install.sh -o install.sh

# 赋予执行权限
chmod +x install.sh

# 执行安装（仅 CLI）
./install.sh --cli-only

# 清理
rm install.sh
```

### Windows

1. 下载安装脚本：https://skillhub-1388575217.cos.ap-guangzhou.myqcloud.com/install/install.sh
2. 使用 Git Bash 或 WSL 执行安装命令

## 故障排除

### 问题1：安装命令执行失败（退出码 127）

**原因**：`curl` 命令不可用或网络不可用。

**解决方案**：
- 确保已安装 `curl`（macOS 自带，Linux 使用 `apt install curl` 或 `yum install curl`）
- 检查网络连接
- 手动下载安装脚本（见上方「手动安装」部分）

### 问题2：`skillhub` 命令找不到

**原因**：安装路径未添加到 `PATH` 环境变量。

**解决方案**：
```bash
# 查找 skillhub 安装位置
find ~ -name "skillhub" -type f 2>/dev/null

# 将安装路径添加到 PATH（示例）
export PATH="$PATH:$HOME/.skillhub/bin"
```

### 问题3：权限错误

**原因**：安装脚本需要写入系统目录。

**解决方案**：
```bash
# 使用 sudo 执行安装
curl -fsSL https://skillhub-1388575217.cos.ap-guangzhou.myqcloud.com/install/install.sh | sudo bash -s -- --cli-only
```

## 集成到 Entelechy

安装 SkillHub CLI 后，Entelechy 会自动检测到 CLI 并使用 SkillHub 作为优先技能市场。

你可以在 `entelechy/config.py` 中配置技能市场优先级：

```python
from entelechy.config import AgentConfig, MarketplaceConfig

config = AgentConfig(
    marketplace=MarketplaceConfig(
        priority=["skillhub", "clawhub"],  # SkillHub 优先
        skillhub_endpoint="https://skillhub.cn/api/v1",
        auto_fallback=True,
    )
)
```

## 验证集成

安装并配置完成后，验证 Entelechy 是否可以访问 SkillHub：

```bash
# 启动 Entelechy
entelechy chat

# 在聊天中测试
> 搜索技能：文件操作
```

如果看到技能搜索结果，说明集成成功。

## 参考资料

- SkillHub 官网：https://skillhub.cn
- SkillHub 文档：https://skillhub.cn/docs
- Entelechy 技能系统：`entelechy/market/__init__.py`
