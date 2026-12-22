---
name: git-helper
description: Git 辅助助手。帮助用户高效使用 Git 进行版本控制。支持日常操作、分支管理、冲突解决、提交规范、历史回溯等场景。适用于团队协作和个人开发。
version: 1.0.0
tags: [git, version-control, collaboration, workflow]
author: Entelechy Team
source: skillhub.cn
requirements:
  tools: [exec, read, write]
---

# Git Helper — Git 辅助助手

## 触发条件

当用户说以下关键词时触发：
- "git 怎么"
- "提交代码"
- "分支管理"
- "merge 冲突"
- "回滚"
- "撤销修改"
- "commit 规范"
- "git 问题"
- "代码合并"
- "版本控制"

## 场景分类

### 1. 日常操作
- add / commit / push / pull
- 查看状态、历史记录
- 暂存修改（stash）

### 2. 分支管理
- 创建/切换/删除分支
- 合并分支（merge / rebase）
- 分支策略（Git Flow / Trunk Based）

### 3. 冲突解决
- 识别冲突文件
- 手动解决冲突
- 合并工具推荐

### 4. 提交规范
- Conventional Commits 规范
- 提交信息模板
- 提交前检查（pre-commit）

### 5. 历史回溯
- 查看历史（log / blame）
- 回滚修改（revert / reset）
- 找回丢失的提交（reflog）

## 常用命令速查

| 操作 | 命令 |
|------|------|
| 查看状态 | `git status` |
| 添加文件 | `git add <file>` 或 `git add .` |
| 提交更改 | `git commit -m "type: description"` |
| 推送代码 | `git push origin <branch>` |
| 拉取更新 | `git pull origin <branch>` |
| 创建分支 | `git checkout -b <branch>` |
| 切换分支 | `git checkout <branch>` |
| 合并分支 | `git merge <branch>` |
| 查看历史 | `git log --oneline --graph` |
| 暂存修改 | `git stash` / `git stash pop` |
| 查看差异 | `git diff` |
| 撤销修改 | `git checkout -- <file>` |

## 提交规范（Conventional Commits）

```
<type>(<scope>): <subject>

<body>

<footer>
```

**类型（type）：**
| 类型 | 含义 | 示例 |
|------|------|------|
| feat | 新功能 | `feat: 添加用户登录功能` |
| fix | 修复bug | `fix: 修复登录态过期问题` |
| docs | 文档更新 | `docs: 更新 API 文档` |
| style | 格式调整（不影响代码逻辑） | `style: 格式化代码` |
| refactor | 重构 | `refactor: 优化数据库查询` |
| test | 测试相关 | `test: 添加单元测试` |
| chore | 构建/工具相关 | `chore: 更新依赖版本` |

## 工作流程

### 日常开发流程

```bash
# 1. 获取最新代码
git pull origin main

# 2. 创建功能分支
git checkout -b feature/login

# 3. 开发...

# 4. 提交更改
git add .
git commit -m "feat: 添加用户登录功能"

# 5. 推送到远程
git push origin feature/login

# 6. 创建 Pull Request 合并到 main
```

### 冲突解决流程

```bash
# 1. 拉取时遇到冲突
git pull origin main
# Auto-merging file.txt
# CONFLICT (content): Merge conflict in file.txt

# 2. 查看冲突文件
git status

# 3. 打开冲突文件，找到冲突标记
# <<<<<<< HEAD
# 你的修改
# =======
# 别人的修改
# >>>>>>> branch-name

# 4. 手动解决冲突，保留需要的代码

# 5. 标记冲突已解决
git add <file>

# 6. 完成合并
git commit -m "merge: 解决合并冲突"
```

## 规则

- 操作前确认当前分支
- 重要操作前先备份（创建分支或 stash）
- 不要直接修改 main/master 分支
- 提交前检查要提交的内容（git diff --cached）
- 提交信息要清晰描述做了什么
- 定期清理已合并的分支

## 示例

**输入**："我不小心把代码提交到 main 分支了，怎么撤销？"

**输出**：
```
## 解决方案

### 方案A（推荐）：使用 git revert（安全）

```bash
# 查看提交历史，找到要撤销的 commit
git log --oneline -5

# 撤销指定提交（生成新的 commit，不会丢失历史）
git revert <commit-hash>

# 推送撤销
git push origin main
```

### 方案B：使用 git reset（危险，会丢失历史）

```bash
# 本地回退到上一个提交
git reset --hard HEAD~1

# 强制推送（会覆盖远程历史，团队成员需注意）
git push --force origin main
```

**建议**：团队项目中使用方案A（revert），个人项目可以使用方案B。
```
