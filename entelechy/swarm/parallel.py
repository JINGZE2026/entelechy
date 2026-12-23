"""Parallel multi-agent orchestration — task-level concurrency with isolation.

Unlike the legacy sequential :mod:`entelechy.swarm.orchestrator`, this module
spawns *multiple* specialist sub-agents **concurrently** (``asyncio.gather`` +
semaphore throttling + per-agent timeout + error isolation), gives each one an
**isolated scratch directory** (worktree-style, so their writes never collide),
then merges their outputs through a **synthesizer** step into a single coherent
answer.

This is the P1-1 deliverable from the capability benchmark.
"""
from __future__ import annotations

import asyncio
import json
import logging
import hashlib
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from entelechy.config import AgentConfig
from entelechy.generated import get_generated_dir
from entelechy.models.llm_adapter import Message, create_adapter

logger = logging.getLogger(__name__)


# Each role is a small spec: a name, a system persona, and the *slice* of the
# task it owns. Isolation is logical (prompt + per-role scratch dir), which is
# enough to avoid write collisions for text-producing sub-agents.
DEFAULT_ROLES: list[dict[str, str]] = [
    {
        "name": "researcher",
        "system": "你是研究员，擅长信息收集、检索与背景调研。",
        "task": "收集与任务相关的事实、数据与背景资料，标注关键来源。",
    },
    {
        "name": "analyst",
        "system": "你是分析师，擅长逻辑推理、数据分析与模式识别。",
        "task": "对已知信息做结构化拆解、归因与推理，识别关键变量与权衡。",
    },
    {
        "name": "writer",
        "system": "你是写手，擅长内容创作、文案与报告撰写。",
        "task": "把可用的材料组织成清晰、连贯、面向读者的文本。",
    },
    {
        "name": "critic",
        "system": "你是审查员，擅长找漏洞、纠错与提出改进。",
        "task": "检查前述视角中的逻辑漏洞、事实错误与遗漏，并给出补强建议。",
    },
]


@dataclass
class SubResult:
    role: str
    answer: str
    ok: bool
    error: str | None = None
    elapsed: float = 0.0
    artifacts: list[dict[str, Any]] = field(default_factory=list)
    attempts: int = 1


@dataclass
class SwarmResult:
    task: str
    run_dir: str
    sub_results: list[SubResult] = field(default_factory=list)
    synthesis: str = ""
    duration: float = 0.0
    recovered: bool = False
    manifest_path: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "task": self.task,
            "run_dir": self.run_dir,
            "sub_results": [s.__dict__.copy() for s in self.sub_results],
            "synthesis": self.synthesis,
            "duration": self.duration,
            "recovered": self.recovered,
            "manifest_path": self.manifest_path,
        }


class ParallelSwarm:
    """Fan-out a task across concurrent specialist sub-agents, then synthesize."""

    def __init__(self, config: AgentConfig, run_root: Path | None = None,
                 run_dir: Path | None = None) -> None:
        self.config = config
        self.llm = create_adapter(config)
        if run_dir is not None:
            self.run_dir = Path(run_dir).resolve()
        else:
            ts = time.strftime("%Y%m%d-%H%M%S")
            rid = uuid.uuid4().hex[:6]
            root = run_root or (get_generated_dir() / "swarm")
            self.run_dir = root / f"{ts}-{rid}"
        self.run_dir.mkdir(parents=True, exist_ok=True)

    async def _run_one(self, role: dict[str, str], task: str) -> SubResult:
        t0 = time.time()
        scratch = self.run_dir / role["name"]
        scratch.mkdir(parents=True, exist_ok=True)
        (scratch / ".entelechy_runtime").mkdir(parents=True, exist_ok=True)
        # Each worker receives the scratch directory as its actual runtime
        # workspace, so file tools and permissions cannot escape into siblings.
        try:
            worker_memory = self.config.memory.model_copy(
                update={"db_path": str((scratch / ".entelechy_runtime" / "memory.db").resolve())}
            )
            worker_config = self.config.model_copy(update={
                "workspace": str(scratch.resolve()), "memory": worker_memory,
            })
        except AttributeError:
            worker_config = self.config.copy(update={"workspace": str(scratch.resolve())})
        # P2-8: run each role on the native kernel (no legacy ReActAgent).
        from entelechy.core.kernel import build_kernel_services, create_runner
        from entelechy.core.run_store import RunStore
        from entelechy.core.runner import AgentRuntimePolicy
        from entelechy.core.session_runtime import build_native_runtime

        session_id = f"swarm-{role['name']}-{uuid.uuid4().hex[:6]}"
        runtime = build_native_runtime(
            worker_config,
            session_id=session_id,
            folder=str(scratch.resolve()),
            permission_mode="suggest",
        )
        prompt = (
            f"{role['system']}\n\n"
            f"## 任务背景\n同一任务「{task}」正由多个智能体并行处理不同侧面。\n\n"
            f"## 你的专属职责\n{role['task']}\n\n"
            f"请聚焦你的职责，给出完整、自洽、可直接被主编采用的结果。"
            f"如需写中间文件，请保存到：{scratch}\n"
        )
        try:
            store = RunStore(worker_config.memory.db_path)
            services = build_kernel_services(
                store=store,
                gateway=runtime.llm,
                executor=runtime.executor,
                sandbox=getattr(runtime, "sandbox", None),
            )
            runner = create_runner(
                services,
                policy=AgentRuntimePolicy.from_config(worker_config),
                worker_id=session_id,
                context={"workspace": str(scratch.resolve()), "session_id": session_id},
            )
            res = await runner.run(prompt, session_id=session_id)
            answer = getattr(res, "answer", str(res))
            if not isinstance(answer, str):
                answer = json.dumps(answer, ensure_ascii=False, default=str)
            artifacts = self._collect_artifacts(scratch)
            return SubResult(role=role["name"], answer=answer, ok=True,
                             elapsed=round(time.time() - t0, 2), artifacts=artifacts)
        except Exception as exc:  # isolation: one failure must not abort the swarm
            logger.exception("swarm role %s failed", role["name"])
            return SubResult(role=role["name"], answer="", ok=False,
                             error=str(exc), elapsed=round(time.time() - t0, 2),
                             artifacts=self._collect_artifacts(scratch))
        finally:
            close = getattr(getattr(runtime, "llm", None), "close", None)
            if callable(close):
                try:
                    await close()
                except Exception:
                    pass

    async def _synthesize(self, task: str, subs: list[SubResult]) -> str:
        parts: list[str] = []
        for s in subs:
            if s.ok:
                parts.append(f"### {s.role}\n{s.answer}")
            else:
                parts.append(f"### {s.role}\n（执行失败：{s.error}）")
            if s.artifacts:
                parts.append("产物：" + ", ".join(a["path"] for a in s.artifacts[:20]))
        prompt = (
            f"你是总编辑。下面是一组并行智能体针对同一任务「{task}」各自产出的结果。\n"
            "请综合、去重、消除矛盾，产出一份连贯、结构化、可直接使用的最终回答。\n"
            "保留关键论据与不同视角；不要逐字复述。\n\n" + "\n\n".join(parts)
        )
        try:
            resp = await self.llm.chat(
                [Message(role="user", content=prompt)],
                temperature=0.4, max_tokens=2000,
            )
            return resp.content
        except Exception as exc:
            logger.warning("synthesis failed: %s", exc)
        return "\n\n".join(parts)

    @staticmethod
    def _collect_artifacts(scratch: Path) -> list[dict[str, Any]]:
        artifacts: list[dict[str, Any]] = []
        for path in scratch.rglob("*"):
            if not path.is_file() or ".git" in path.parts or ".entelechy_runtime" in path.parts:
                continue
            try:
                stat = path.stat()
                if stat.st_size > 10 * 1024 * 1024:
                    continue
                digest = hashlib.sha256(path.read_bytes()).hexdigest()
                artifacts.append({"path": str(path.relative_to(scratch)), "size": stat.st_size, "sha256": digest})
            except OSError:
                continue
        return artifacts[:1000]

    def _write_manifest(self, result: SwarmResult) -> None:
        """Persist progress after every run so callers can inspect/retry it."""
        path = self.run_dir / "manifest.json"
        tmp = path.with_suffix(".json.tmp")
        result.manifest_path = str(path)
        tmp.write_text(json.dumps(result.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(path)

    @classmethod
    def from_manifest(cls, path: str | Path, config: AgentConfig) -> tuple["ParallelSwarm", SwarmResult]:
        """Restore a swarm run and its completed/failed role records."""
        manifest = Path(path).resolve()
        data = json.loads(manifest.read_text(encoding="utf-8"))
        swarm = cls(config, run_dir=manifest.parent)
        subs = [SubResult(**item) for item in data.get("sub_results", [])]
        result = SwarmResult(task=data.get("task", ""), run_dir=str(swarm.run_dir),
                             sub_results=subs, synthesis=data.get("synthesis", ""),
                             duration=float(data.get("duration", 0)), recovered=True,
                             manifest_path=str(manifest))
        return swarm, result

    async def run(
        self,
        task: str,
        roles: list[dict[str, str]] | None = None,
        max_concurrent: int = 4,
        timeout_per: float = 180.0,
        synthesize: bool = True,
        retry_failed: bool = False,
        previous: SwarmResult | None = None,
        on_progress=None,
    ) -> SwarmResult:
        roles = roles or DEFAULT_ROLES
        if previous is not None and retry_failed:
            failed = {s.role for s in previous.sub_results if not s.ok}
            roles = [r for r in roles if r["name"] in failed]
        semaphore = asyncio.Semaphore(max_concurrent)
        total_roles = len(roles)
        completed = 0

        async def _notify(payload: dict[str, Any]) -> None:
            if not callable(on_progress):
                return
            try:
                maybe = on_progress(payload)
                if asyncio.iscoroutine(maybe):
                    await maybe
            except Exception:  # noqa: BLE001
                pass

        async def _bounded(role: dict[str, str]) -> SubResult:
            nonlocal completed
            async with semaphore:
                await _notify({
                    "phase": "subagent_started", "role": role["name"],
                    "detail": f"子代理 {role['name']} 开始执行",
                    "done": completed, "total": total_roles,
                })
                started = time.time()
                try:
                    result = await asyncio.wait_for(
                        self._run_one(role, task), timeout=timeout_per
                    )
                except asyncio.TimeoutError:
                    result = SubResult(
                        role=role["name"], answer="", ok=False,
                        error=f"timed out after {timeout_per:.1f}s",
                        elapsed=round(time.time() - started, 2),
                    )
                except Exception as exc:
                    result = SubResult(
                        role=role["name"], answer="", ok=False,
                        error=f"{type(exc).__name__}: {exc}",
                        elapsed=round(time.time() - started, 2),
                    )
                completed += 1
                await _notify({
                    "phase": "subagent_completed", "role": result.role,
                    "detail": (
                        f"子代理 {result.role} 完成（{completed}/{total_roles}）"
                        + ("" if result.ok else "，失败：" + str(result.error or "")[:80])
                    ),
                    "done": completed, "total": total_roles, "ok": bool(result.ok),
                })
                return result

        t0 = time.time()
        subs = await asyncio.gather(*[_bounded(r) for r in roles])
        sub_results = list(subs)
        synthesis = ""
        if synthesize:
            await _notify({
                "phase": "synthesis", "detail": "正在整合子代理结果…",
                "done": completed, "total": total_roles,
            })
            synthesis = await self._synthesize(task, sub_results)
        result = SwarmResult(
            task=task,
            run_dir=str(self.run_dir),
            sub_results=sub_results,
            synthesis=synthesis,
            duration=round(time.time() - t0, 2),
            recovered=previous is not None,
        )
        self._write_manifest(result)
        return result

    async def retry_failed(self, previous: SwarmResult, *, roles: list[dict[str, str]] | None = None,
                           timeout_per: float = 180.0, synthesize: bool = True) -> SwarmResult:
        """Retry only failed roles while preserving successful role outputs."""
        role_specs = roles or DEFAULT_ROLES
        failed_names = {s.role for s in previous.sub_results if not s.ok}
        roles = [r for r in role_specs if r["name"] in failed_names]
        known_names = {r["name"] for r in roles}
        roles.extend({"name": name, "system": "", "task": ""} for name in failed_names - known_names)
        retried = await self.run(previous.task, roles=roles, timeout_per=timeout_per,
                                 synthesize=False, retry_failed=True, previous=previous)
        merged: dict[str, SubResult] = {s.role: s for s in previous.sub_results}
        merged.update({s.role: s for s in retried.sub_results})
        all_subs = list(merged.values())
        synthesis = await self._synthesize(previous.task, all_subs) if synthesize else previous.synthesis
        result = SwarmResult(task=previous.task, run_dir=str(self.run_dir), sub_results=all_subs,
                             synthesis=synthesis, duration=round(previous.duration + retried.duration, 2),
                             recovered=True)
        self._write_manifest(result)
        return result

    async def close(self) -> None:
        try:
            await self.llm.close()
        except Exception:
            pass
