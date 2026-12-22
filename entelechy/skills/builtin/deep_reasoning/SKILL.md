# Deep Reasoning Skill

## Level 1 — Trigger Conditions

Use this skill when the user's request involves:
- Complex analysis requiring deep thought (深度分析, deep analysis, 深入)
- Multi-step reasoning chains (推理, reasoning, 逻辑链)
- Tasks requiring verification before answering (验证, verify, double check)
- Planning before execution (先规划再执行, plan then execute)
- Reflecting on and improving previous answers (反思, reflect, improve)
- Mathematical or logical proofs (证明, proof, 推导)
- Comparing multiple hypotheses (假设检验, hypothesis, 对比分析)
- Tasks where a wrong answer is costly (高风险, high stakes, critical)

**Keywords (Chinese):** 深度, 深入, 推理, 反思, 验证, 证明, 规划, 假设, 逻辑, 严谨, 高风险
**Keywords (English):** deep, reasoning, reflect, verify, proof, plan, hypothesis, logic, rigorous, critical, think

## Level 2 — Execution Steps

### Step 1: Mode Selection
Choose the appropriate ThinkMode based on task nature:
- **QUICK:** Simple factual questions, straightforward tasks
- **DEEP:** Complex analysis requiring two-round verification
  - Round 1: Initial reasoning and answer generation
  - Round 2: Self-critique and verification, refine if needed
- **PLAN_EXECUTE:** Tasks requiring structured planning before action
  - Phase 1: Generate step-by-step plan
  - Phase 2: Execute each step, adapting as needed
- **REFLECT:** Improve on previous outputs
  - Analyze shortcomings, generate improvements

Use `reasoning_engine.suggest_mode(query)` for automatic mode recommendation.

### Step 2: Execute Reasoning (DEEP mode example)
1. `result = await reasoning_engine.think(query, mode=ThinkMode.DEEP, context=...)`
2. The engine performs:
   - First pass: Generate initial reasoning and answer
   - Second pass: Critique the first answer, check for errors
   - Merge: Produce verified final answer
3. Return `result.output` with confidence level

### Step 3: Execute Planning (PLAN_EXECUTE mode)
1. `plan = await reasoning_engine.think(query, mode=ThinkMode.PLAN_EXECUTE, context=...)`
2. The engine generates:
   - Ordered list of steps with dependencies
   - Expected output of each step
   - Risk assessment per step
3. Execute steps sequentially, feeding results forward
4. Adapt plan if intermediate results change assumptions

### Step 4: Execute Reflection (REFLECT mode)
1. `improved = await reasoning_engine.think(query, mode=ThinkMode.REFLECT, context=previous_output)`
2. The engine:
   - Identifies weaknesses in previous output
   - Generates specific improvements
   - Produces enhanced version

### Step 5: Present Results
- Show reasoning chain (not just final answer)
- Indicate mode used and why
- Note confidence level and any caveats
- If DEEP mode found issues in first pass, mention what was corrected

## Level 3 — Examples & Edge Cases

### Example 1: Deep Analysis
**User:** "深入分析这个经济模型的有效性"
**Execution:**
1. suggest_mode() returns DEEP (complex analysis)
2. think(query, mode=DEEP)
3. First pass: analyze model structure and assumptions
4. Second pass: verify reasoning, check for logical gaps
5. Present verified analysis with confidence level

### Example 2: Plan Then Execute
**User:** "帮我设计并实现一个数据清洗流程"
**Execution:**
1. suggest_mode() returns PLAN_EXECUTE
2. think(query, mode=PLAN_EXECUTE)
3. Phase 1: Generate plan (inspect -> profile -> clean -> validate)
4. Phase 2: Execute each step, adapt if data surprises arise

### Example 3: Reflect and Improve
**User:** "上次的报告不够深入，重新分析一下"
**Execution:**
1. think(query, mode=REFLECT, context=previous_report)
2. Identify shallow sections, missing perspectives
3. Produce improved version with deeper analysis

### Edge Case 1: Reasoning Engine Not Available
**Handling:** Fall back to standard LLM generation, inform user that deep reasoning requires ReasoningEngine initialization

### Edge Case 2: First Pass Contradicts Second Pass
**Handling:** Present both perspectives, explain the discrepancy, recommend which to trust based on evidence

### Edge Case 3: Planning Reveals Infeasibility
**Handling:** Report infeasible steps, suggest alternatives, ask user to adjust constraints

### Edge Case 4: Timeout During Deep Reasoning
**Handling:** Return partial results from completed passes, note which verification steps were skipped

## Tools Used
- `reasoning_engine.think()` - Core reasoning with 4 modes
- `reasoning_engine.suggest_mode()` - Automatic mode recommendation
- ThinkMode enum: QUICK, DEEP, PLAN_EXECUTE, REFLECT
