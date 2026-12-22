# Workflow Design Skill

## Level 1 — Trigger Conditions

Use this skill when the user's request involves:
- Designing multi-step workflows (工作流, workflow, 流程设计)
- Orchestrating tasks with dependencies (依赖, dependency, DAG, 拓扑)
- Parallel task execution (并行, parallel, concurrent)
- Retry and error handling strategies (重试, retry, 容错, 错误处理)
- Pausing and resuming long processes (暂停, resume, 中断恢复)
- Building task pipelines (管道, pipeline, 串联)
- Complex multi-tool orchestration (多工具编排, multi-tool)
- Batch processing with controlled concurrency (批量, batch, 限流)

**Keywords (Chinese):** 工作流, 流程, 依赖, 并行, 串联, 管道, 重试, 容错, 暂停, 恢复, DAG, 编排
**Keywords (English):** workflow, pipeline, dependency, parallel, serial, retry, fault-tolerant, pause, resume, DAG, orchestrate

## Level 2 — Execution Steps

### Step 1: Workflow Design
1. Identify all tasks and their relationships
2. Map dependencies: which tasks must complete before others can start
3. Detect potential cycles (DAG validation with DFS)
4. Determine parallelizable groups
5. Choose failure strategy:
   - FAIL_FAST: Stop all on first failure
   - CONTINUE: Run remaining tasks, collect all errors
   - SKIP_DOWNSTREAM: Skip dependent tasks of failed one

### Step 2: Build WorkflowSpec
```python
spec = WorkflowSpec(
    name="...",
    description="...",
    tasks=[
        TaskNode(task_id="step1", handler=fn1, handler_name="fn1", dependencies=[]),
        TaskNode(task_id="step2", handler=fn2, handler_name="fn2", dependencies=["step1"]),
        TaskNode(task_id="step3", handler=fn3, handler_name="fn3", dependencies=["step1"]),  # parallel with step2
    ],
    on_failure=OnFailure.CONTINUE,
    max_parallel=5,
    timeout_s=300,
)
```

### Step 3: Create and Execute
1. `workflow_id = workflow_engine.create(spec)`
2. `result = await workflow_engine.execute(workflow_id, context={...})`
3. result is WorkflowResult: status, task_results, duration_s, error

### Step 4: Monitor and Control
- `workflow_engine.get_status(workflow_id)` - Check progress
- `workflow_engine.pause(workflow_id)` - Pause mid-execution
- `workflow_engine.resume(workflow_id)` - Resume paused workflow
- `workflow_engine.cancel(workflow_id)` - Cancel running workflow
- `workflow_engine.list_workflows()` - List all workflows

### Step 5: Handle Results
- Check each TaskResult: status (SUCCESS/FAILED/SKIPPED), output, error, duration_s
- For FAILED tasks, inspect error and retry if appropriate
- Aggregate outputs from all tasks

## Level 3 — Examples & Edge Cases

### Example 1: Data Pipeline
**User:** "设计一个数据清洗流程：读取->校验->清洗->分析->导出"
**Execution:**
1. Build 5-step WorkflowSpec with sequential dependencies
2. Execute, each step feeds output to next
3. If validation fails, SKIP_DOWNSTREAM skips cleaning/analysis/export

### Example 2: Parallel Research
**User:** "同时调研三个市场，然后汇总"
**Execution:**
1. 3 research tasks with no mutual dependencies (parallel)
1. 1 synthesis task depending on all 3 (sequential after)
2. max_parallel=3 for concurrent execution

### Example 3: Long Process with Pause
**User:** "跑一个长时间训练流程，可能需要暂停检查"
**Execution:**
1. Create workflow with checkpoint-capable tasks
2. Execute, user can pause() at any time
3. Inspect intermediate results, then resume()

### Edge Case 1: Cycle Detected
**Handling:** WorkflowEngine raises error on DAG creation, suggest removing circular dependency

### Edge Case 2: Task Timeout
**Handling:** Task marked FAILED, downstream handling depends on on_failure strategy

### Edge Case 3: Workflow Engine Not Available
**Handling:** Execute tasks sequentially as fallback, inform user that parallel/retry features require WorkflowEngine

## Tools Used
- `workflow_engine.create(spec)` - Create workflow from spec
- `workflow_engine.execute(workflow_id, context)` - Execute workflow
- `workflow_engine.pause/resume/cancel()` - Lifecycle control
- `workflow_engine.get_status(workflow_id)` - Monitor progress
- WorkflowSpec, TaskNode, OnFailure - Spec building blocks
