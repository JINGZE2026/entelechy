---
name: code-review
description: 代码审查助手。分析代码质量、发现潜在bug、提出优化建议。支持Python、JavaScript/TypeScript、Java、Go、Rust等主流语言。可审查单个函数、整个文件或Pull Request。
version: 1.0.0
tags: [code, review, quality, refactor]
author: Entelechy Team
source: skillhub.cn
requirements:
  tools: [read, write, exec]
---

# Code Review — 代码审查助手

## 触发条件

当用户说以下关键词时触发：
- "帮我 review 这段代码"
- "看看这段代码有什么问题"
- "代码审查"
- "优化这段代码"
- "这段代码有bug吗"
- "refactor this"
- "code review"

## 工作流程

### 第一步：理解上下文

1. 识别编程语言
2. 理解代码意图和功能
3. 确定审查范围（函数级 / 文件级 / 模块级）

### 第二步：多维度审查

按以下维度逐一检查：

| 维度 | 检查内容 | 严重级别 |
|------|----------|----------|
| **正确性** | 逻辑错误、边界条件、空值处理 | 🔴 Critical |
| **安全性** | SQL注入、XSS、敏感信息泄露、硬编码密码 | 🔴 Critical |
| **性能** | 时间复杂度、空间复杂度、不必要的循环、N+1查询 | 🟠 High |
| **可读性** | 命名规范、注释质量、函数长度、嵌套深度 | 🟡 Medium |
| **可维护性** | 重复代码、魔法数字、耦合度、单一职责 | 🟡 Medium |
| **测试** | 测试覆盖、边界测试、异常测试 | 🟢 Low |

### 第三步：输出审查报告

报告格式：

```
## 代码审查报告

### 概览
- 语言: Python
- 审查范围: 函数级
- 问题总数: 5 (🔴 1, 🟠 2, 🟡 2)

### 🔴 Critical
1. [行号] 问题描述 → 修复建议

### 🟠 High
1. [行号] 问题描述 → 修复建议

### 🟡 Medium
1. [行号] 问题描述 → 修复建议

### 优化建议
- 重构建议
- 性能优化方向

### 正面反馈
- 代码中做得好的地方
```

## 规则

- 优先指出 Critical 和 High 级别问题
- 每个问题都要给出具体修复建议（不只是指出问题）
- 给出正面反馈，不只是批评
- 如果代码已经很好，直接说"代码质量很高，没有发现明显问题"
- 不提供无法验证的假设性bug

## 示例

**输入**：
```python
def get_user_data(user_id):
    query = "SELECT * FROM users WHERE id = " + user_id
    cursor.execute(query)
    return cursor.fetchall()
```

**输出**：
```
## 代码审查报告

### 🔴 Critical
- [行2] SQL注入风险：直接拼接 user_id 到 SQL 语句
  → 修复：使用参数化查询 cursor.execute("SELECT * FROM users WHERE id = ?", (user_id,))

### 🟠 High
- [行1] 缺少类型注解和文档字符串
  → 修复：添加 def get_user_data(user_id: int) -> list[dict]

### 🟡 Medium
- [行2] SELECT * 查询全部字段，效率低
  → 修复：只查询需要的字段
```
