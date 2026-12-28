"""P1 observability dashboard, cache persistence and budget guardrails."""
from __future__ import annotations

import json

from fastapi.testclient import TestClient

from entelechy import api_server
from entelechy.config import AgentConfig
from entelechy.core.budget_guard import budget_settings, budget_status, check_run_budget
from entelechy.core.cost_tracker import CostTracker
from entelechy.core.observability_center import build_observability_summary
from entelechy.core.run_store import RunStore
from entelechy.core.runner import AgentRuntimePolicy
from entelechy.core.token_meter import TokenMeter


def _tracker(tmp_path, records):
    tracker = CostTracker(persist_path=tmp_path / "costs.jsonl", persist_interval=1)
    for rec in records:
        tracker.record(
            rec.get("model", "deepseek-flash"), rec["prompt"], rec["completion"],
            session_id=rec.get("session", "s1"),
            cache_hit_tokens=rec.get("hit", 0), cache_miss_tokens=rec.get("miss", 0),
        )
    return tracker


def test_cost_tracker_cache_summary_and_deduplicated_persistence(tmp_path):
    tracker = _tracker(tmp_path, [
        {"prompt": 1000, "completion": 100, "hit": 800, "miss": 200},
        {"prompt": 500, "completion": 50, "hit": 100, "miss": 400},
    ])
    summary = tracker.summary()
    assert summary.total_calls == 2
    assert summary.cache_hit_tokens == 900
    assert summary.cache_miss_tokens == 600
    assert summary.cache_hit_rate == 0.6
    assert summary.total_cost_usd > 0
    model = summary.by_model["deepseek-flash"]
    assert model["cache_hit_tokens"] == 900 and model["cache_miss_tokens"] == 600

    path = tmp_path / "costs.jsonl"
    lines = [json.loads(line) for line in path.read_bytes().decode("utf-8").splitlines() if line.strip()]
    assert len(lines) == 2
    assert lines[0]["cache_hit_tokens"] == 800
    reloaded = CostTracker(persist_path=path, persist_interval=1)
    assert reloaded.total_calls == 2
    assert reloaded.summary().cache_hit_tokens == 900
    reloaded.record("deepseek-flash", 100, 10, cache_hit_tokens=50, cache_miss_tokens=50)
    reloaded2 = CostTracker(persist_path=path, persist_interval=1)
    assert reloaded2.total_calls == 3


def test_budget_config_guardrail_warn_block_and_daily_limits(tmp_path, monkeypatch):
    cfg = AgentConfig(
        daily_cost_usd=0.02,
        daily_token_limit=10000,
        budget_action="block",
        budget_warn_ratio=0.8,
        max_cost_usd=1.0,
    )
    policy = AgentRuntimePolicy.from_config(cfg)
    assert policy.daily_cost_usd == 0.02
    assert policy.daily_token_limit == 10000
    assert policy.budget_action == "block"
    settings = budget_settings(cfg)
    assert settings["daily_cost_usd"] == 0.02 and settings["budget_warn_ratio"] == 0.8

    tracker = _tracker(tmp_path, [{"prompt": 5000000, "completion": 1000000}])
    spent = tracker.summary().total_cost_usd
    assert spent > 0.02
    status = budget_status(cfg, tracker=tracker)
    assert status["status"] == "block" and "daily_cost_usd" in status["reasons"]
    block_cfg = AgentConfig(daily_cost_usd=spent * 0.9, budget_action="block")
    block_status = budget_status(block_cfg, tracker=tracker)
    assert block_status["status"] == "block" and "daily_cost_usd" in block_status["reasons"]
    meter = TokenMeter()
    err = check_run_budget(AgentRuntimePolicy.from_config(block_cfg), meter, tracker=tracker)
    assert err is not None and err[1] == "daily_cost_usd"

    warn_cfg = AgentConfig(daily_cost_usd=spent * 0.9, budget_action="warn")
    warn_policy = AgentRuntimePolicy.from_config(warn_cfg)
    assert budget_status(warn_cfg, tracker=tracker)["status"] == "warn"
    assert check_run_budget(warn_policy, meter, tracker=tracker) is None
    # near-limit warn ratio is also exposed before exceeding
    near_cfg = AgentConfig(daily_cost_usd=spent * 1.1, budget_action="warn", budget_warn_ratio=0.8)
    assert budget_status(near_cfg, tracker=tracker)["status"] == "warn"

    # per-run token budget still uses TokenMeter.budget_error
    meter.record_usage({"prompt_tokens": 2000, "completion_tokens": 100, "total_tokens": 2100})
    run_policy = AgentRuntimePolicy(max_total_tokens=1000)
    err2 = check_run_budget(run_policy, meter, tracker=tracker)
    assert err2 is not None and err2[1] == "max_total_tokens"


def test_observability_summary_aggregates_cost_cache_budget_and_runs(tmp_path):
    store = RunStore(tmp_path / "entelechy.db")
    run = store.create_run(session_id="s1", kind="native_agent", spec={"task": "分析销售数据"})
    store.claim_run(run["run_id"], "w1")
    store.append_event(run["run_id"], "run.progress", {
        "iteration": 3, "total_tokens": 1200, "cost_usd": 0.012,
        "cache_hit_tokens": 900, "cache_miss_tokens": 100, "cache_hit_rate": 0.9,
    })
    tracker = _tracker(tmp_path, [{"prompt": 1000, "completion": 200, "hit": 800, "miss": 200}])
    cfg = AgentConfig(daily_cost_usd=1.0, daily_token_limit=100000)
    summary = build_observability_summary(store, tracker, cfg)
    assert summary["cost"]["total"]["total_tokens"] == 1200
    assert summary["cost"]["today"]["cache_hit_rate"] == 0.8
    assert summary["budget"]["status"] == "ok"
    assert summary["runs"]["by_status"].get("running") == 1
    recent = summary["runs"]["recent"][0]
    assert recent["run_id"] == run["run_id"]
    assert recent["total_tokens"] == 1200 and recent["cache_hit_rate"] == 0.9
    assert recent["iterations"] == 3
    assert summary["scorecards"]["count"] >= 0


def test_observability_and_budget_http_endpoints(tmp_path, monkeypatch):
    cfg = AgentConfig()
    cfg.memory.db_path = str(tmp_path / "entelechy.db")
    cfg.daily_cost_usd = 3.0
    monkeypatch.setattr(api_server, "_is_loopback_client", lambda request: True)
    app = api_server.create_app()
    with TestClient(app) as client:
        api_server._api_state["config"] = cfg
        resp = client.get("/observability/summary")
        assert resp.status_code == 200
        body = resp.json()
        assert {"generated_at", "cost", "budget", "runs", "scorecards"} <= set(body)
        assert body["budget"]["limits"]["daily_cost_usd"] == 3.0

        before = client.get("/config/budget").json()
        assert before["settings"]["daily_cost_usd"] == 3.0
        updated = client.post("/config/budget", json={
            "daily_cost_usd": 1.5, "daily_token_limit": 50000, "budget_action": "block",
        })
        assert updated.status_code == 200, updated.text
        assert updated.json()["settings"]["daily_cost_usd"] == 1.5
        assert api_server._api_state["config"].budget_action == "block"
        assert client.post("/config/budget", json={"budget_action": "bogus"}).status_code == 422

        monkeypatch.setattr(api_server, "_is_loopback_client", lambda request: False)
        assert client.post("/config/budget", json={"daily_cost_usd": 1}).status_code == 403
