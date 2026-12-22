# Model Routing Skill

## Level 1 — Trigger Conditions

Use this skill when the user's request involves:
- Choosing the best model for a task (选模型, choose model, best model)
- Routing to different models based on task type (路由, route, 分流)
- Managing multiple LLM profiles (多模型, multi-model, 切换模型)
- Cost optimization across models (成本优化, cost control, 省钱)
- Fallback when primary model fails (降级, fallback, 备用模型)
- Comparing model outputs (对比模型, compare outputs)
- Checking model health/availability (健康检查, health check, 模型状态)

**Keywords (Chinese):** 模型路由, 切换, 多模型, 降级, 备用, 成本, 健康检查, 分流
**Keywords (English):** model routing, switch, multi-model, fallback, cost, health check, route, profile

## Level 2 — Execution Steps

### Step 1: Check ModelRouter Availability
1. Check if `model_router` is available on the agent
2. If not available, using default single-model mode
3. `model_router.get_status()` - check registered profiles

### Step 2: Register Model Profiles
```python
# Add profiles for different use cases
model_router.add_profile(ModelProfile(
    name="fast-cheap",
    provider="minimax",
    adapter=llm_adapter_1,
    context_window=32000,
    cost_per_1k_tokens=0.001,
    priority=1,
))

model_router.add_profile(ModelProfile(
    name="powerful",
    provider="openai",
    adapter=llm_adapter_2,
    context_window=128000,
    cost_per_1k_tokens=0.03,
    priority=0,  # Default
))
```

### Step 3: Route by Task Type
```python
# Automatic routing based on task type
adapter = model_router.route(task_type=TaskType.CODING)  # Routes to best for coding
adapter = model_router.route(task_type=TaskType.CREATIVE)  # Routes to best for creative
# TaskTypes: CODING, CREATIVE, ANALYSIS, CONVERSATION, TRANSLATION
```

### Step 4: Set Fallback Chain
```python
model_router.set_fallback("powerful", ["fast-cheap", "backup"])
# If "powerful" fails, try "fast-cheap", then "backup"
```

### Step 5: Cost Control
- `model_router.set_cost_limit(daily_limit_usd=10.0)` - Daily cost cap
- `model_router.get_usage_stats()` - Token usage and cost tracking
- Auto-routes to cheaper models when approaching limit

### Step 6: Health Check
- `model_router.health_check()` - Test all profiles
- `model_router.mark_unhealthy(profile_name)` - Manual unhealthy mark
- Auto-recovery: periodically re-test unhealthy profiles

## Level 3 — Examples & Edge Cases

### Example 1: Task-based Routing
**User:** "用最合适的模型来写代码"
**Execution:**
1. route(task_type=TaskType.CODING) -> selects coding-optimized model
2. Use returned adapter for generation

### Example 2: Cost Optimization
**User:** "简单问题用便宜模型，复杂的用好的"
**Execution:**
1. Register cheap + expensive profiles
2. Route: simple queries -> cheap, complex -> expensive
3. Monitor costs with get_usage_stats()

### Example 3: Fallback on Failure
**User (model A just failed):** "模型A挂了，自动切换"
**Execution:**
1. ModelRouter detects failure
2. Follows fallback chain to next available model
3. Logs the failover event

### Edge Case 1: All Models Unavailable
**Handling:** Return error with diagnostic info, suggest checking API keys and network

### Edge Case 2: Cost Limit Reached
**Handling:** Switch to cheapest available model, inform user of cost limit status

### Edge Case 3: ModelRouter Not Available
**Handling:** Use default LLMAdapter, inform user that multi-model routing requires ModelRouter

## Tools Used
- `model_router.add_profile()` - Register model profiles
- `model_router.route(task_type)` - Smart routing
- `model_router.set_fallback()` - Fallback chain
- `model_router.health_check()` - Profile health
- `model_router.get_usage_stats()` - Cost tracking
