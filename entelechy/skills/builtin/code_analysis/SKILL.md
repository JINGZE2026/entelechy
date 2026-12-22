# Code Analysis Skill

## Level 1 — Trigger Conditions

Use this skill when the user's request involves:
- Reading or understanding code files (代码, code, read file, 查看代码)
- Analyzing project structure (结构, structure, architecture)
- Code review or quality assessment (审查, review, quality)
- Finding bugs or issues (bug, 问题, 错误, error)
- Suggesting improvements or refactoring (优化, refactor, improve)
- Explaining how code works (解释, explain, how does this work)
- Comparing implementations (对比, compare implementations)
- Generating code documentation (文档, document, docstring)

**Keywords (Chinese):** 代码, 文件, 结构, 分析, 审查, 优化, 重构, bug, 错误, 解释, 文档, 项目
**Keywords (English):** code, file, structure, analyze, review, optimize, refactor, bug, error, explain, document, project

## Level 2 — Execution Steps

### Step 1: Scope Definition
Determine what needs analysis:
1. Single file vs. multiple files vs. entire project
2. Specific function/class vs. module-level vs. architecture
3. What aspect: functionality, performance, security, style?

### Step 2: File Discovery
If project path is given:
1. Use `system_info` or `shell` to list directory structure
2. Identify key files (entry points, config, core modules)
3. Read relevant files using `file_read` or `read_file`

### Step 3: Code Reading Strategy
For each file:
1. Read imports/dependencies to understand relationships
2. Read class/function signatures for API surface
3. Read implementation details for logic understanding
4. Note any TODOs, FIXMEs, or comments

### Step 4: Analysis Dimensions
Perform analysis across these dimensions:
- **Correctness:** Does the code do what it claims?
- **Efficiency:** Time/space complexity, unnecessary operations
- **Readability:** Naming, comments, structure, PEP 8 compliance
- **Maintainability:** Coupling, cohesion, test coverage
- **Security:** Input validation, injection risks, secrets exposure
- **Error Handling:** Exception handling, edge cases

### Step 5: Recommendations
Structure recommendations by priority:
1. **Critical:** Bugs, security issues, incorrect logic
2. **High:** Performance issues, missing error handling
3. **Medium:** Code style, documentation gaps
4. **Low:** Refactoring suggestions, optimizations

## Level 3 — Examples & Edge Cases

### Example 1: Single File Review
**User:** "分析一下这个Python文件"
**Execution:**
1. Read the file content
2. Analyze imports, classes, functions
3. Check for common issues (unused imports, bare except, etc.)
4. Provide structured feedback

### Example 2: Project Structure Analysis
**User:** "看看这个项目的架构"
**Execution:**
1. List directory tree
2. Identify entry points and key modules
3. Map dependency relationships
4. Assess architecture patterns (MVC, layered, etc.)

### Example 3: Bug Investigation
**User:** "这段代码为什么报错？"
**Execution:**
1. Read the problematic code
2. Read error traceback if provided
3. Trace execution flow
4. Identify root cause and suggest fix

### Edge Case 1: Very Large File
**Handling:**
- Read in chunks or focus on specific sections
- Use line numbers to reference specific areas
- Suggest breaking into smaller modules

### Edge Case 2: Binary or Non-code File
**Handling:**
- Detect file type first
- If not text/code, inform user and suggest appropriate tool
- For compiled files, suggest decompilation if relevant

### Edge Case 3: Missing Dependencies
**Handling:**
- Note which imports cannot be resolved
- Suggest installing missing packages
- Analyze what can be understood without full context

### Edge Case 4: Multiple Languages
**Handling:**
- Identify all languages used in the project
- Analyze each according to its conventions
- Note cross-language interfaces

## Tools Used
- `file_read` / `read_file` — Read code files
- `file_list` / `list_directory` — Explore project structure
- `system_info` — Get environment info
- `shell` — Run linters, tests, or git commands
- `code_execute` — Run code snippets for validation

## Output Format
```
## 代码分析报告

### 文件概览
- 文件: [filename]
- 语言: [language]
- 行数: [lines]
- 主要功能: [summary]

### 结构分析
[Classes, functions, modules overview]

### 质量评估
| 维度 | 评分 | 说明 |
|------|------|------|
| 正确性 | ★★★★☆ | ... |
| 效率 | ★★★☆☆ | ... |
| 可读性 | ★★★★☆ | ... |
| 可维护性 | ★★★☆☆ | ... |
| 安全性 | ★★★★☆ | ... |

### 发现的问题
#### 🔴 严重
- [Issue 1 with line reference]

#### 🟡 高优先级
- [Issue 2]

#### 🟢 建议
- [Suggestion 1]

### 改进建议
[Specific code examples showing improvements]
```
