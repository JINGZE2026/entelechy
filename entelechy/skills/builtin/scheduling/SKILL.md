# Scheduling Skill

## Level 1 — Trigger Conditions

Use this skill when the user's request involves:
- Setting up periodic tasks (定时, 定期, schedule, cron, interval)
- Running tasks at specific times (每天, 每周, 每月, daily, weekly)
- One-time delayed execution (延迟执行, run at, schedule once)
- Event-triggered actions (事件触发, on event, when)
- Managing scheduled jobs (查看任务, list jobs, pause/resume)
- Cron expression creation (cron表达式, cron job)
- Tagging and grouping jobs (标签分组, tag, group)

**Keywords (Chinese):** 定时, 定期, 调度, cron, 每天, 每周, 每月, 事件触发, 计划任务, 延迟
**Keywords (English):** schedule, cron, interval, daily, weekly, monthly, timer, periodic, event-triggered, job

## Level 2 — Execution Steps

### Step 1: Determine Trigger Type
- **CRON:** Precise time patterns (e.g., "0 9 * * 1-5" = weekdays 9am)
- **INTERVAL:** Fixed intervals (e.g., every 30 minutes)
- **ONCE:** One-time execution at specific datetime
- **EVENT:** Triggered by named events

### Step 2: Create Cron-based Job
```python
job_id = scheduler_v2.add_cron(
    name="daily_report",
    cron_expr="0 9 * * *",  # Every day at 9am
    handler=generate_report_fn
)
```
CronExpr supports: minute, hour, day, month, weekday
- Wildcards: * (every), */5 (every 5)
- Ranges: 1-5 (1 through 5)
- Lists: 1,3,5 (specific values)

### Step 3: Create Interval-based Job
```python
job_id = scheduler_v2.add_interval(
    name="health_check",
    interval_s=300,  # Every 5 minutes
    handler=check_health_fn
)
```

### Step 4: Create One-time Job
```python
job_id = scheduler_v2.add_once(
    name="deployment",
    run_at=datetime(2026, 7, 14, 2, 0),  # Run once at specific time
    handler=deploy_fn
)
```

### Step 5: Create Event-triggered Job
```python
job_id = scheduler_v2.add_event(
    name="on_data_update",
    event_name="data_changed",
    handler=process_update_fn
)
# Fire event: scheduler_v2.fire_event("data_changed", data={...})
```

### Step 6: Manage Jobs
- `scheduler_v2.pause_job(job_id)` - Temporarily stop
- `scheduler_v2.resume_job(job_id)` - Resume paused job
- `scheduler_v2.remove(job_id)` - Remove permanently
- `scheduler_v2.get_job(job_id)` - Get job details
- `scheduler_v2.jobs` - List all jobs
- `scheduler_v2.by_tag("monitoring")` - Filter by tag
- `scheduler_v2.get_history(job_id)` - Execution history

### Step 7: Start/Stop Scheduler
- `scheduler_v2.start()` - Begin scheduling loop
- `scheduler_v2.stop()` - Stop scheduling loop
- `scheduler_v2.get_status()` - Check scheduler status

## Level 3 — Examples & Edge Cases

### Example 1: Daily Report
**User:** "每天早上9点生成日报"
**Execution:**
1. add_cron(name="daily_report", cron_expr="0 9 * * *", handler=...)
2. start() scheduler
3. Job persists across restarts via JSON

### Example 2: Periodic Health Check
**User:** "每5分钟检查一次服务健康状态"
**Execution:**
1. add_interval(name="health_check", interval_s=300, handler=...)
2. Handler checks services, sends alert on failure

### Example 3: Event-driven Processing
**User:** "数据更新时自动重新计算指标"
**Execution:**
1. add_event(name="recalc", event_name="data_updated", handler=...)
2. When data changes: fire_event("data_updated", data=new_data)

### Edge Case 1: Scheduler Not Available
**Handling:** Fall back to immediate execution, inform user that scheduling requires SchedulerV2

### Edge Case 2: Invalid Cron Expression
**Handling:** SchedulerV2 validates on add_cron(), provides clear error message with cron syntax help

### Edge Case 3: Job Execution Failure
**Handling:** max_retries controls retry count, execution history tracks failures, job continues running

### Edge Case 4: Clock Drift / Timezone
**Handling:** Use UTC internally, convert to user timezone for display, note timezone in job metadata

## Tools Used
- `scheduler_v2.add_cron/add_interval/add_once/add_event()` - Create jobs
- `scheduler_v2.pause_job/resume_job/remove()` - Manage jobs
- `scheduler_v2.fire_event()` - Trigger event-based jobs
- `scheduler_v2.start/stop()` - Control scheduler
- `scheduler_v2.get_status/get_history/by_tag()` - Monitor
