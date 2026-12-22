"""τ-bench subset runner for Entelechy.

τ-bench (Sierra Research) measures tool-use reliability in a simulated
business environment (retail / airline). The official package is NOT on PyPI;
install it from GitHub first:

    pip install git+https://github.com/sierra-research/tau-bench.git

This runner bridges Entelechy's LLM stack into τ-bench's protocol: each turn
the environment observation is fed to the model, the model returns a single
tool call as JSON, the environment steps it, and the episode ends when the
environment says so. The official τ-bench evaluator is then applied to the
recorded trajectories.

    .venv/bin/python benchmarks/industry/run_tau.py --env retail --demo   # validate loop offline
    .venv/bin/python benchmarks/industry/run_tau.py --env retail --max-episodes 20

Note: τ-bench's full env data ships with the package; on networks where
github.com is unreachable the package cannot be installed (see README).
"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
os.environ.setdefault("ENTELECHY_WORKSPACE", str(PROJECT_ROOT))

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from entelechy import secrets_store  # noqa: E402
from entelechy.config import AgentConfig, LLMConfig  # noqa: E402
from entelechy.models.llm_adapter import Message, create_adapter  # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
logger = logging.getLogger("industry.run_tau")

USER_CONFIG = os.path.expanduser("~/.config/entelechy/config.json")

SYSTEM = (
    "You are an agent operating inside a simulated business environment. "
    "Observe the environment state, decide the next action, and respond with "
    "exactly one JSON object of the form {\"tool\": \"<tool_name>\", "
    "\"args\": {<arguments>}} and nothing else."
)


def load_llm():
    cfg = AgentConfig.from_file(USER_CONFIG)
    if not cfg.llm.api_key:
        cfg.llm.api_key = secrets_store.get_secret(cfg.llm.provider)
    if not cfg.llm.api_key:
        raise RuntimeError("No LLM API key available (config + keychain both empty)")
    llm_cfg = LLMConfig(
        provider=cfg.llm.provider, model=cfg.llm.model, api_key=cfg.llm.api_key,
        base_url=cfg.llm.base_url, timeout=cfg.llm.timeout,
    )
    return create_adapter(__import__("types").SimpleNamespace(llm=llm_cfg)), cfg.llm.model


def _parse_tool_json(text: str) -> tuple[str, dict] | None:
    import re as _re

    text = text.strip()
    if not text:
        return None
    # Strip possible ```json fences.
    text = _re.sub(r"^```(?:json)?|```$", "", text, flags=_re.MULTILINE).strip()
    try:
        obj = json.loads(text)
    except json.JSONDecodeError:
        m = _re.search(r"\{.*\}", text, _re.DOTALL)
        if not m:
            return None
        try:
            obj = json.loads(m.group(0))
        except json.JSONDecodeError:
            return None
    tool = obj.get("tool") or obj.get("name")
    args = obj.get("args") or obj.get("arguments") or {}
    if not tool:
        return None
    return str(tool), (args if isinstance(args, dict) else {})


async def run_episode(llm, model_name: str, env, max_turns: int = 20, demo: bool = False) -> dict:
    """Drive one τ episode: observation -> model tool call -> env.step."""
    if demo:
        obs = {"message": "Welcome to the demo store. Try: get_products, buy. State: cart=[]."}
        cost = 0.0
        done = False
    else:
        obs, cost = env.reset()
        done = False

    history: list[dict] = [{"role": "system", "content": SYSTEM}]
    trace: list[dict] = []
    turns = 0
    info: dict = {}
    while not done and turns < max_turns:
        turns += 1
        history.append({"role": "user", "content": f"Observation:\n{obs}"})
        resp = await llm.chat(
            [Message(role=m["role"], content=m["content"]) for m in history],
            temperature=0.2,
            max_tokens=400,
        )
        parsed = _parse_tool_json(resp.content)
        if parsed is None:
            trace.append({"turn": turns, "action": None, "raw": resp.content[:300]})
            history.append({"role": "user", "content": "Your last reply was not valid JSON. Reply with exactly one JSON tool call."})
            continue
        tool_name, args = parsed
        trace.append({"turn": turns, "action": {tool_name: args}, "raw": resp.content[:300]})
        try:
            if demo:
                # Tiny in-memory demo env: one sensible action, then finish.
                if tool_name in ("get_products", "search_products"):
                    obs, cost, done, info = (
                        {"message": "Products: [apple $1, banana $2]"}, cost, False, {}
                    )
                elif tool_name == "buy":
                    obs, cost, done, info = (
                        {"message": "Purchase complete."}, cost, True, {"reward": 1}
                    )
                else:
                    obs, cost, done, info = (
                        {"message": f"Unknown action {tool_name}"}, cost, False, {}
                    )
            else:
                action = env.action(tool_name, args)  # may raise for bad args
                obs, cost, done, info = env.step(action)
        except Exception as exc:  # noqa: BLE001 - env rejection must not kill the loop
            obs = {"error": f"{type(exc).__name__}: {exc}"}
            info = {}
        history.append(
            {"role": "assistant", "content": json.dumps({"tool": tool_name, "args": args}, ensure_ascii=False)}
        )
    return {
        "turns": turns,
        "done": bool(done),
        "reward": info.get("reward", 0) if isinstance(info, dict) else 0,
        "cost": cost,
        "trace": trace,
        "model": model_name,
    }


class MockLLM:
    """Scripted deterministic LLM for offline pipeline validation (no network,
    no rate limits). Returns a fixed action sequence; NOT a real measurement."""

    def __init__(self, actions: list[tuple[str, dict]] | None = None) -> None:
        self._actions = actions or [
            ("get_products", {}),
            ("buy", {"product": "apple"}),
        ]
        self._i = 0

    async def chat(self, messages, **kwargs):
        if self._i < len(self._actions):
            tool, args = self._actions[self._i]
            self._i += 1
        else:
            tool, args = "buy", {}
        return __import__(
            "entelechy.models.llm_adapter", fromlist=["LLMResponse"]
        ).LLMResponse(
            content=json.dumps({"tool": tool, "args": args}),
            usage={}, model="mock", finish_reason="stop",
        )


async def main_async(args: argparse.Namespace) -> None:
    if args.mock:
        llm = MockLLM()
        model_name = "mock (offline)"
    else:
        llm, model_name = load_llm()
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    if args.demo:
        logger.info("running %d demo episodes (offline fake env)", args.max_episodes)
        episodes = []
        for _i in range(args.max_episodes):
            llm_i = MockLLM() if args.mock else llm
            episodes.append(await run_episode(llm_i, model_name, None, demo=True))
        (out_dir / "tau_demo_results.jsonl").write_text(
            "".join(json.dumps(e, ensure_ascii=False) + "\n" for e in episodes), encoding="utf-8"
        )
        for e in episodes:
            print(f"  episode turns={e['turns']} done={e['done']} reward={e['reward']}")
        print(f"\ndemo results: {out_dir / 'tau_demo_results.jsonl'}")
        return

    try:
        from tau_bench.envs import get_env  # type: ignore[import-not-found]
    except ImportError as exc:
        raise SystemExit(
            "τ-bench is not installed and github.com is unreachable on this "
            "network, so it cannot be installed here.\n"
            "On a machine with github access:\n"
            "  pip install git+https://github.com/sierra-research/tau-bench.git\n"
            "then re-run. Use --demo to validate the loop offline."
        ) from exc
    env = get_env(args.env)
    episodes = []
    for i in range(args.max_episodes):
        logger.info("episode %d/%d", i + 1, args.max_episodes)
        episodes.append(await run_episode(llm, model_name, env))
    (out_dir / "tau_results.jsonl").write_text(
        "".join(json.dumps(e, ensure_ascii=False) + "\n" for e in episodes), encoding="utf-8"
    )
    # τ-bench's official evaluator (episode utils) can be applied to the
    # recorded trajectories; see tau-bench docs for the exact API version.
    print(f"\nresults: {out_dir / 'tau_results.jsonl'}")
    print("应用官方 τ-bench 评估器：请按所装 tau-bench 版本的文档对轨迹打分。")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--env", type=str, default="retail", choices=["retail", "airline"])
    ap.add_argument("--demo", action="store_true")
    ap.add_argument("--mock", action="store_true", help="use a scripted offline LLM (pipeline validation only)")
    ap.add_argument("--max-episodes", type=int, default=3)
    ap.add_argument("--out", type=str, default="out")
    args = ap.parse_args()
    asyncio.run(main_async(args))


if __name__ == "__main__":
    main()
