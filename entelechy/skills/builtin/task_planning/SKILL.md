# Task Planning Skill

## Level 1 — Trigger Conditions

Use this skill when the user's request involves:
- Complex multi-step tasks (复杂, multi-step, complicated)
- Breaking down large goals (分解, break down, 拆分)
- Project planning or roadmapping (规划, plan, roadmap)
- Workflow design (流程, workflow, process)
- Task delegation or parallelization (分配, delegate, parallel)
- Estimating effort or time (估算, estimate, 时间)
- Identifying dependencies (依赖, dependency, prerequisite)

**Keywords (Chinese):** 计划, 规划, 步骤, 分解, 拆分, 流程, 任务, 依赖, 并行, 顺序, 估算, 时间线
**Keywords (English):** plan, planning, steps, break down, decompose, workflow, task, dependency, parallel, sequence, estimate, timeline, roadmap

## Level 2 — Execution Steps

### Step 1: Goal Clarification
1. Understand the user's ultimate objective
2. Identify constraints (time, resources, tools available)
3. Determine success criteria
4. Clarify ambiguous requirements

### Step 2: Task Decomposition
Break the goal into atomic steps:
1. Identify major phases or milestones
2. Break each phase into actionable steps
3. Ensure each step is:
   - Specific: clearly defined action
   - Measurable: can verify completion
   - Achievable: can be done with available tools
   - Relevant: contributes to the goal
   - Time-bounded: has estimated duration

### Step 3: Dependency Analysis
Map relationships between steps:
1. Identify prerequisites (what must be done first)
2. Identify parallelizable steps (can run simultaneously)
3. Identify conditional steps (depend on outcomes)
4. Build dependency graph or list

### Step 4: Resource Assignment
For each step, determine:
1. Required tools or skills
2. Input data needed
3. Expected output
4. Potential risks or blockers

### Step 5: Plan Presentation
Present the plan in a structured format:
1. Overview: goal and expected outcome
2. Steps: numbered list with descriptions
3. Dependencies: which steps depend on which
4. Timeline: estimated duration for each step
5. Risk mitigation: how to handle common failures

## Level 3 — Examples & Edge Cases

### Example 1: Simple Task Breakdown
**User:** "帮我计划一下如何分析这个数据集"
**Execution:**
1. Understand dataset location and format
2. Plan: Load → Inspect → Clean → Analyze → Visualize → Report
3. Assign tools for each step
4. Present plan with estimated time

### Example 2: Complex Project Planning
**User:** "规划一个完整的网站爬虫项目"
**Execution:**
1. Break into phases: Design → Implementation → Testing → Deployment
2. Each phase has multiple steps
3. Identify dependencies (can't test before implementation)
4. Note parallel opportunities (design docs while setting up env)

### Example 3: Research Task Planning
**User:** "帮我规划如何调研中亚电商市场"
**Execution:**
1. Identify information sources
2. Plan: Search → Fetch → Analyze → Synthesize → Report
3. Note which searches can be parallel
4. Plan for data validation and cross-referencing

### Edge Case 1: Unclear Requirements
**Handling:**
- Ask clarifying questions
- Provide template plan with placeholders
- Suggest iterative planning (plan first step, then next)

### Edge Case 2: Overly Ambitious Scope
**Handling:**
- Identify MVP (minimum viable plan)
- Suggest phased approach
- Note resource constraints
- Prioritize steps by impact

### Edge Case 3: Circular Dependencies
**Handling:**
- Detect cycles in dependency graph
- Suggest breaking cycles by:
  - Combining interdependent steps
  - Adding intermediate deliverables
  - Reordering or restructuring

### Edge Case 4: Dynamic/Conditional Plans
**Handling:**
- Build decision trees instead of linear plans
- Identify decision points and branches
- Plan for rollback strategies
- Include validation checkpoints

### Edge Case 5: Time-Constrained Planning
**Handling:**
- Prioritize steps by value/effort ratio
- Identify critical path
- Suggest what can be skipped or simplified
- Plan for incremental delivery

## Tools Used
- `planner` (internal) — LLM-based task decomposition
- `dag` — DAG task orchestration for parallel execution
- `code_execute` — Validate plan feasibility with code

## Output Format
```
## 任务规划

### 目标
[Clear statement of the goal]

### 执行计划

#### 阶段 1: [Phase Name] (预计 [X] 分钟)
1. **[Step 1]** — [Description]
   - 输入: [required input]
   - 输出: [expected output]
   - 工具: [tools needed]

2. **[Step 2]** — [Description]
   - 依赖: [depends on step X]
   - ...

#### 阶段 2: [Phase Name] (预计 [X] 分钟)
...

### 依赖关系
```
[Step A] → [Step B]
[Step C] → [Step D]
[Step E] (可并行)
```

### 风险与应对
| 风险 | 可能性 | 应对措施 |
|------|--------|----------|
| [Risk 1] | 高/中/低 | [Mitigation] |

### 成功标准
- [Criterion 1]
- [Criterion 2]
```
