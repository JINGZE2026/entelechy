# Human Approval Skill

## Level 1 — Trigger Conditions

Use this skill when the user's request involves:
- Requesting human approval before action (确认, approve, 审批, 确认后执行)
- Getting human feedback on output (反馈, feedback, 评价)
- Interrupting execution for human input (中断, 暂停, 等待确认)
- High-risk operations requiring confirmation (高风险, dangerous, 确认操作)
- Iterative refinement with human guidance (迭代改进, iterative refine)
- Setting approval policies (审批模式, approval mode, auto-approve)

**Keywords (Chinese):** 确认, 审批, 反馈, 中断, 暂停, 高风险, 需要确认, 等待, 迭代
**Keywords (English):** approve, confirm, feedback, interrupt, pause, risky, await, iterate, review

## Level 2 — Execution Steps

### Step 1: Check HumanCollab Availability
1. Check if `human_collab` (HumanCollabManager) is available
2. If not available, inform user that approval requires HumanCollabManager

### Step 2: Request Approval
```python
request = await human_collab.approval.request_approval(
    title="Delete files",
    description="About to delete 5 temporary files",
    action_summary="rm -rf /tmp/entelechy_*",
    risk_level="high",
)
# Request enters PENDING state, waits for handler or manual review
```
Confirmation modes:
- AUTO: Auto-approve everything
- NOTIFY: Approve but notify human
- CONFIRM: Require explicit human approval
- CONFIRM_WITH_REASON: Require approval + reason

### Step 3: Set Approval Handler
```python
def my_handler(request, approved, reason):
    if approved:
        execute_action(request)
    else:
        log_rejection(reason)

human_collab.approval.set_handler(my_handler)
```

### Step 4: Feedback Loop
```python
loop = human_collab.create_feedback_loop(
    name="report_refine",
    max_iterations=5,
    convergence_threshold=0.9,
)
# Loop runs: generate -> get feedback -> improve -> repeat until converged
```

### Step 5: Interrupt/Resume
```python
# Pause execution for human decision
human_collab.interrupt.interrupt(
    reason=InterruptReason.APPROVAL_NEEDED,
    message="Waiting for human to review results",
)

# Resume when human provides input
human_collab.interrupt.resume(resume_data={"approved": True})
```

### Step 6: Check Status
- `human_collab.approval.pending_count` - Pending approvals
- `human_collab.approval.history` - Approval history
- `human_collab.interrupt.is_paused` - Is execution paused
- `human_collab.get_status()` - Full status overview

## Level 3 — Examples & Edge Cases

### Example 1: Risk-based Approval
**User:** "删除这些临时文件（需要确认）"
**Execution:**
1. request_approval(title="Delete temp files", risk_level="high")
2. Wait for handler response
3. Execute only if approved

### Example 2: Iterative Feedback
**User:** "写一段文案，我来看看满不满意"
**Execution:**
1. create_feedback_loop(name="copywriting", max_iterations=5)
2. Generate draft -> present to user -> get feedback -> improve
3. Continue until user satisfied or convergence reached

### Example 3: Safety Interrupt
**User (during execution):** "等等，先停一下"
**Execution:**
1. interrupt(reason=HUMAN_REQUEST, message="User requested pause")
2. Wait for resume(), then continue

### Edge Case 1: No Handler Set
**Handling:** If no handler, auto-approves in AUTO/NOTIFY mode, blocks in CONFIRM mode until external action

### Edge Case 2: Approval Expired
**Handling:** check_expired() marks old requests as EXPIRED, requester should re-submit

### Edge Case 3: HumanCollab Not Available
**Handling:** Default to asking user directly in conversation, inform user that structured approval requires HumanCollabManager

## Tools Used
- `human_collab.approval.request_approval()` - Request approval
- `human_collab.approval.set_handler()` - Set approval callback
- `human_collab.create_feedback_loop()` - Iterative feedback
- `human_collab.interrupt.interrupt/resume()` - Pause/resume
- `human_collab.get_status()` - Full status
