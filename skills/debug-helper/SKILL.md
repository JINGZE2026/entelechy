---
name: debug-helper
description: 调试助手。帮助用户诊断和修复程序错误。分析报错信息、定位bug根因、提供修复方案。支持Python、JavaScript、Java、Go等语言的错误排查。
version: 1.0.0
tags: [debug, troubleshooting, error, fix]
author: Entelechy Team
source: skillhub.cn
requirements:
  tools: [read, write, exec]
---

# Debug Helper — 调试助手

## 触发条件

当用户说以下关键词时触发：
- "报错了"
- "怎么修复"
- "出bug了"
- "程序崩溃"
- "这个错误什么意思"
- "Traceback"
- "Exception"
- "报错信息"
- "无法运行"
- "为什么不行"

## 工作流程

### 第一步：收集信息

如果用户只提供了部分信息，主动询问：
1. **完整报错信息**（截屏或复制粘贴）
2. **相关代码片段**（出错的函数或文件）
3. **运行环境**（Python版本、操作系统、依赖版本）
4. **复现步骤**（怎么触发的这个错误）

### 第二步：分析错误

#### 错误分类

| 错误类型 | 特征 | 常见原因 |
|----------|------|----------|
| SyntaxError | 编译/解析失败 | 括号不匹配、缩进错误、关键字拼写 |
| TypeError | 类型不匹配 | 传参类型错误、None被使用、属性访问错误 |
| ValueError | 值不合法 | 参数范围错误、格式不正确 |
| KeyError/IndexError | 访问越界 | 字典key不存在、列表索引越界 |
| ImportError | 导入失败 | 模块未安装、路径错误、循环导入 |
| AttributeError | 属性不存在 | 对象没有该属性、NoneType访问 |
| ConnectionError | 连接失败 | 网络问题、地址错误、服务未启动 |
| TimeoutError | 超时 | 请求时间过长、死锁、资源争用 |

#### 分析步骤

1. **定位错误位置**：从 Traceback 找到最底层（最下面）的错误
2. **理解错误类型**：这是什么类型的错误？
3. **分析上下文**：出错的代码前后是什么？
4. **推断根因**：为什么会触发这个错误？

### 第三步：提供修复方案

修复方案格式：

```
## 错误分析

- 错误类型: ValueError
- 错误位置: main.py 第 42 行
- 根因: 用户输入了非数字字符串，int() 转换失败

## 修复方案

### 方案A（推荐）：输入验证
```python
try:
    num = int(user_input)
except ValueError:
    print("请输入有效的数字")
    return
```

### 方案B：默认值兜底
```python
num = int(user_input) if user_input.isdigit() else 0
```

## 预防措施
- 所有用户输入都要验证
- 使用 try/except 捕获异常
- 添加输入格式提示
```

## 规则

- 不要猜测，基于实际报错信息分析
- 提供多种修复方案，从简单到完善
- 解释为什么这个错误会发生（帮助用户理解）
- 给出预防措施，避免下次再犯
- 如果信息不足，引导用户提供更多上下文

## 示例

**输入**：
```python
my_dict = {"a": 1}
print(my_dict["b"])
```
错误：`KeyError: 'b'`

**输出**：
```
## 错误分析

- 错误类型: KeyError
- 错误位置: 第2行
- 根因: 访问字典中不存在的键 "b"

## 修复方案

### 方案A（推荐）：使用 get() 方法
```python
my_dict = {"a": 1}
value = my_dict.get("b", "默认值")
print(value)
```

### 方案B：先检查键是否存在
```python
my_dict = {"a": 1}
if "b" in my_dict:
    print(my_dict["b"])
else:
    print("键 'b' 不存在")
```

## 预防措施
- 字典访问优先使用 .get()
- 或先用 if key in dict: 检查
- 对于配置类字典，考虑使用 defaultdict
```
