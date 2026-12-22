"""Code Agent — isolated git worktrees with test-gated autonomous implementation.

Mirrors the Codex-style programming-autonomy loop:

1. ``create_session`` spawns a git *worktree* on a throwaway branch so the
   agent's edits never touch the user's working tree or main branch.
2. ``run`` drives the existing ReAct agent inside that worktree (via a
   subprocess so ``cwd`` isolation is guaranteed) to implement the task.
3. ``verify`` auto-detects the project's test runner (pytest / make / npm /
   cargo / unittest) and gates the change on a green suite.
4. ``open_pr`` opens a pull request (``gh``) or returns the exact commands to
   do so, and ``ci_status`` reports checks.
5. ``cleanup`` removes the worktree and branch.

All destructive git operations are scoped to the worktree / feature branch and
never touch the base branch or ``main``. Pushes require an explicit ``open_pr``
call and a configured remote.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import shlex
import shutil
import sys
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

logger = logging.getLogger("entelechy.code")

_CODE_ROOT = Path(os.path.expanduser("~")) / ".entelechy" / "code_sessions"


@dataclass
class CodeSession:
    id: str
    repo_path: str
    task: str
    base_branch: str
    branch: str
    worktree_path: str
    status: str = "created"  # created|running|implemented|needs_llm|verified|test_failed|pr_open|failed|cleaned
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)
    log: list[str] = field(default_factory=list)
    test_result: Optional[dict] = None
    pr_url: Optional[str] = None
    pr_number: Optional[int] = None
    diff: Optional[str] = None
    error: Optional[str] = None
    repair_attempts: int = 0
    repair_context: Optional[str] = None
    diff_decisions: dict[str, str] = field(default_factory=dict)
    run_id: Optional[str] = None
    termination_reason: Optional[str] = None
    # W13b: predeclared test command, baseline vs post-change records, optional local commit
    test_command: Optional[str] = None
    baseline_test_result: Optional[dict] = None
    local_commit: Optional[dict] = None
    user_accepted: Optional[bool] = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "repo_path": self.repo_path,
            "task": self.task,
            "base_branch": self.base_branch,
            "branch": self.branch,
            "worktree_path": self.worktree_path,
            "status": self.status,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "log": list(self.log),
            "test_result": self.test_result,
            "baseline_test_result": self.baseline_test_result,
            "test_command": self.test_command,
            "pr_url": self.pr_url,
            "pr_number": self.pr_number,
            "diff": self.diff,
            "error": self.error,
            "repair_attempts": self.repair_attempts,
            "repair_context": self.repair_context,
            "diff_decisions": dict(self.diff_decisions),
            "run_id": self.run_id,
            "termination_reason": self.termination_reason,
            "local_commit": self.local_commit,
            "user_accepted": self.user_accepted,
        }


class CodeAgent:
    """Manage isolated code-implementation sessions backed by git worktrees."""

    def __init__(self, root: str | None = None) -> None:
        self.root = Path(root or _CODE_ROOT)
        self.root.mkdir(parents=True, exist_ok=True)
        self._sessions: dict[str, CodeSession] = {}
        self._lock = asyncio.Lock()

    # ------------------------------------------------------------------
    # persistence
    # ------------------------------------------------------------------
    def _path(self, sid: str) -> Path:
        return self.root / f"{sid}.json"

    def _save(self, s: CodeSession) -> None:
        s.updated_at = time.time()
        tmp = self._path(s.id).with_suffix(".tmp")
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(s.to_dict(), fh, default=str, ensure_ascii=False, indent=2)
        tmp.replace(self._path(s.id))
        self._sessions[s.id] = s

    def _load(self, sid: str) -> CodeSession | None:
        p = self._path(sid)
        if not p.exists():
            return None
        try:
            with open(p, "r", encoding="utf-8") as fh:
                d = json.load(fh)
            s = CodeSession(**{k: d[k] for k in CodeSession.__dataclass_fields__ if k in d})
            self._sessions[sid] = s
            return s
        except Exception as exc:  # noqa: BLE001
            logger.warning("failed to load session %s: %s", sid, exc)
            return None

    def list_sessions(self) -> list[CodeSession]:
        out: list[CodeSession] = []
        for p in self.root.glob("*.json"):
            s = self._load(p.stem)
            if s:
                out.append(s)
        out.sort(key=lambda x: x.created_at, reverse=True)
        return out

    def get(self, sid: str) -> CodeSession | None:
        return self._sessions.get(sid) or self._load(sid)

    def get_diff(self, sid: str, max_chars: int = 30000) -> dict[str, Any]:
        """Return the full git diff of the session's worktree vs its base.

        Includes a parsed per-file change summary (name, added, removed) plus
        the raw unified diff (truncated) for the workbench detail view.
        """
        s = self.get(sid)
        if s is None:
            return {"ok": False, "error": f"会话不存在：{sid}"}
        if not s.worktree_path or not os.path.isdir(s.worktree_path):
            return {"ok": False, "error": "工作树不存在（可能已清理）"}
        import subprocess

        try:
            # Diff the session's worktree against the BASE branch (covers both
            # committed work and uncommitted edits made by the impl subprocess).
            base = s.base_branch or "main"
            proc = subprocess.run(
                ["git", "diff", f"{base}...HEAD"],
                cwd=s.worktree_path,
                capture_output=True,
                text=True,
                timeout=30,
            )
            raw = proc.stdout or ""
            if not raw.strip():
                # No commits yet vs base — fall back to working-tree changes.
                proc = subprocess.run(
                    ["git", "diff", "HEAD"],
                    cwd=s.worktree_path,
                    capture_output=True,
                    text=True,
                    timeout=30,
                )
                raw = proc.stdout or ""
            # Include untracked new files so diff review can accept/reject them.
            untracked = subprocess.run(
                ["git", "ls-files", "--others", "--exclude-standard"],
                cwd=s.worktree_path,
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
            ).stdout.splitlines()
            for rel in untracked:
                rel = rel.strip()
                if not rel or rel.startswith(".entelechy-worktrees/"):
                    continue
                if f" b/{rel}\n" in raw or f"diff --git a/{rel} " in raw:
                    continue
                candidate = Path(s.worktree_path) / rel
                try:
                    content = candidate.read_text(encoding="utf-8")[:50000]
                except (OSError, UnicodeDecodeError):
                    continue
                lines = "\n".join("+" + line for line in content.splitlines())
                raw += (
                    f"diff --git a/{rel} b/{rel}\nnew file mode 100644\n"
                    f"--- /dev/null\n+++ b/{rel}\n@@ -0,0 +1,{max(1, len(content.splitlines()))} @@\n"
                    + lines + "\n"
                )
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": f"读取 diff 失败：{exc}"}

        files: list[dict[str, Any]] = []
        import re as _re

        for m in _re.finditer(r"^diff --git a/(.*?) b/.*$", raw, _re.M):
            name = m.group(1)
            # Count +/- lines in the hunks that follow this file header.
            added = removed = 0
            for ln in raw[m.end() :].splitlines()[:4000]:
                if ln.startswith("diff --git"):
                    break
                if ln.startswith("+++ ") or ln.startswith("--- "):
                    continue
                if ln.startswith("+"):
                    added += 1
                elif ln.startswith("-"):
                    removed += 1
            files.append({
                "name": name,
                "added": added,
                "removed": removed,
                "decision": s.diff_decisions.get(name),
            })

        return {
            "ok": True,
            "branch": s.branch,
            "files": files,
            "raw": raw[:max_chars],
            "truncated": len(raw) > max_chars,
        }

    # ------------------------------------------------------------------
    # lifecycle
    # ------------------------------------------------------------------
    async def create_session(
        self,
        repo_path: str,
        task: str,
        base_branch: str = "main",
        name: str | None = None,
        test_command: str | None = None,
    ) -> CodeSession:
        repo = Path(repo_path).resolve()
        if not (repo / ".git").exists():
            raise ValueError(f"不是 git 仓库：{repo}")
        normalized_command = (str(test_command).strip() or None) if test_command is not None else None
        if normalized_command:
            _parse_test_command(normalized_command, cwd=str(repo))
        sid = name or ("code-" + uuid.uuid4().hex[:8])
        if self._path(sid).exists():
            raise ValueError(f"会话 id 已存在：{sid}")
        branch = f"entelechy/{sid}"
        # Place the worktree INSIDE the repo so it shares the project's
        # .venv / node_modules / config (standard Codex-style layout). It stays
        # untracked and is removed on cleanup.
        wt = Path(repo) / ".entelechy-worktrees" / sid
        if wt.exists():
            raise ValueError(f"工作树目录已存在：{wt}")

        proc = await asyncio.create_subprocess_exec(
            "git", "worktree", "add", "-b", branch, str(wt), base_branch,
            cwd=str(repo),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
        out, _ = await proc.communicate()
        if proc.returncode != 0:
            raise RuntimeError("git worktree 创建失败：" + out.decode("utf-8", "replace")[:500])

        s = CodeSession(
            id=sid,
            repo_path=str(repo),
            task=task,
            base_branch=base_branch,
            branch=branch,
            worktree_path=str(wt),
            test_command=normalized_command,
        )
        self._save(s)
        logger.info("code session %s created (worktree %s, branch %s)", sid, wt, branch)
        return s

    async def run(
        self, sid: str, timeout: int = 600, max_fix_attempts: int = 2
    ) -> CodeSession:
        s = self.get(sid)
        if s is None:
            raise KeyError(sid)
        s.status = "running"
        s.log.append(f"[{_ts()}] 开始实现任务…")
        self._save(s)

        # Quick LLM reachability probe so we don't spawn a heavy subprocess that
        # will just hang on a missing API key.
        if not await _llm_available():
            s.status = "needs_llm"
            s.termination_reason = "needs_llm"
            s.error = "未检测到可用的 LLM（请先配置 API Key：设置 → 模型）。可在工作树内手动修改后直接 verify / open_pr。"
            s.log.append(f"[{_ts()}] {s.error}")
            self._save(s)
            # still report test status of the base so the user sees the baseline
            await self.verify(sid)
            return s

        max_fix_attempts = max(0, min(int(max_fix_attempts), 5))
        previous_fingerprint = _worktree_fingerprint(s)
        for attempt in range(max_fix_attempts + 1):
            if attempt:
                s.repair_attempts = attempt
                failure = (s.test_result or {}).get("output") or (s.test_result or {}).get("message", "")
                s.repair_context = str(failure)[-6000:]
                s.status = "running"
                s.error = None
                s.log.append(f"[{_ts()}] 测试失败，开始自动修复第 {attempt}/{max_fix_attempts} 轮…")
                self._save(s)

            proc: asyncio.subprocess.Process | None = None
            try:
                env = dict(os.environ)
                proc = await asyncio.create_subprocess_exec(
                    _implementation_python(s.worktree_path), "-m", "entelechy.code.impl_runner", str(self._path(sid)),
                    cwd=str(s.worktree_path),
                    env=env,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.STDOUT,
                )
                out, _ = await asyncio.wait_for(proc.communicate(), timeout=timeout)
                s = self._load(sid) or s
                s.log.append(out.decode("utf-8", "replace")[:4000])
                current_fingerprint = _worktree_fingerprint(s)
                if proc.returncode != 0 and s.status not in ("implemented",):
                    s.status = "failed"
                    s.error = s.error or f"实现子进程退出码 {proc.returncode}"
                    s.termination_reason = s.termination_reason or "runner_failed"
                elif s.status == "implemented" and current_fingerprint == previous_fingerprint:
                    s.status = "failed"
                    s.termination_reason = "no_changes"
                    s.error = (
                        "实现进程结束，但工作树没有产生任何新修改"
                        if attempt else "实现进程结束，但工作树没有产生任何可交付修改"
                    )
                    s.log.append(f"[{_ts()}] {s.error}")
                self._save(s)
            except asyncio.TimeoutError:
                if proc is not None and proc.returncode is None:
                    proc.terminate()
                    try:
                        await asyncio.wait_for(proc.wait(), timeout=3)
                    except asyncio.TimeoutError:
                        proc.kill()
                        await proc.wait()
                s.status = "failed"
                s.termination_reason = "timeout"
                s.error = f"实现超时（>{timeout}s）"
                s.log.append(f"[{_ts()}] {s.error}")
                self._save(s)
            except Exception as exc:  # noqa: BLE001
                s.status = "failed"
                s.termination_reason = "runner_failed"
                s.error = str(exc)
                self._save(s)

            if s.status == "failed":
                break
            test_result = await self.verify(sid)
            s = self.get(sid) or s
            if test_result.get("success"):
                s.repair_context = None
                s.termination_reason = "verified"
                self._save(s)
                break
            if attempt >= max_fix_attempts:
                analysis = test_result.get("failure_analysis") or {}
                new_failures = analysis.get("new_failures") or []
                existing_failures = analysis.get("existing_failures") or []
                s.termination_reason = _classify_failure_termination(analysis)
                if new_failures:
                    s.error = (
                        f"测试在 {attempt + 1} 轮实现/修复后仍未通过；新增失败: "
                        + ", ".join(str(x) for x in new_failures[:5])
                    )
                elif existing_failures or analysis.get("baseline_failed"):
                    s.error = (
                        f"测试在 {attempt + 1} 轮实现/修复后仍未通过；原有失败仍未修复: "
                        + ", ".join(str(x) for x in (existing_failures or analysis.get("baseline_failed") or [])[:5])
                    )
                else:
                    s.error = f"测试在 {attempt + 1} 轮实现/修复后仍未通过"
                self._save(s)
                break
            previous_fingerprint = _worktree_fingerprint(s)

        # Preserve baseline visibility when implementation could not start.
        if s.status in ("failed", "needs_llm") and s.test_result is None:
            await self.verify(sid)
        s = self.get(sid) or s
        if not s.termination_reason:
            s.termination_reason = {
                "verified": "verified",
                "test_failed": "test_failed",
                "needs_llm": "needs_llm",
                "failed": "runner_failed",
            }.get(s.status, s.status)
            self._save(s)
        return s

    async def _run_tests_in(
        self,
        s: CodeSession,
        cmd: list[str] | None,
        *,
        cwd: str,
        phase: str,
        timeout: int = 300,
    ) -> dict[str, Any]:
        if cmd is None:
            return {
                "ran": False,
                "success": False,
                "phase": phase,
                "message": "未检测到测试框架，也未声明测试命令（pytest/make/npm/cargo/unittest）",
            }
        try:
            env = dict(os.environ)
            # Avoid stale .pyc across rapid baseline/post-change edit rounds.
            env["PYTHONDONTWRITEBYTECODE"] = "1"
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                cwd=cwd,
                env=env,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT,
            )
            out, _ = await asyncio.wait_for(proc.communicate(), timeout=timeout)
            text = out.decode("utf-8", "replace")
            passed = proc.returncode == 0
            failed_tests = _parse_failed_tests(text)
            return {
                "ran": True,
                "success": passed,
                "phase": phase,
                "declared": bool(s.test_command),
                "exit_code": proc.returncode,
                "command": " ".join(cmd),
                "output": text[-4000:],
                "failed_tests": failed_tests,
                "failed_count": len(failed_tests),
                "worktree_fingerprint": _worktree_fingerprint(s),
                "finished_at": time.time(),
            }
        except asyncio.TimeoutError:
            return {
                "ran": True,
                "success": False,
                "phase": phase,
                "exit_code": -1,
                "command": " ".join(cmd),
                "message": f"测试超时（>{timeout}s）",
                "failed_tests": [],
            }
        except Exception as exc:  # noqa: BLE001
            return {
                "ran": True,
                "success": False,
                "phase": phase,
                "exit_code": -1,
                "command": " ".join(cmd),
                "message": str(exc),
                "failed_tests": [],
            }

    async def verify_baseline(self, sid: str, timeout: int = 300) -> dict[str, Any]:
        """Run the declared/detected test suite on the base branch in a clean temp worktree."""
        s = self.get(sid)
        if s is None:
            raise KeyError(sid)
        try:
            cmd = _resolve_test_command(s, s.worktree_path)
        except ValueError as exc:
            res = {"ran": False, "success": False, "phase": "baseline", "message": f"测试命令被拒绝：{exc}"}
            s.baseline_test_result = res
            self._save(s)
            return res
        if cmd is None:
            res = await self._run_tests_in(s, None, cwd=str(s.worktree_path), phase="baseline", timeout=timeout)
            s.baseline_test_result = res
            self._save(s)
            return res
        base_wt = Path(s.repo_path) / ".entelechy-worktrees" / f".baseline-{s.id}-{uuid.uuid4().hex[:6]}"
        added = await _git(
            ["worktree", "add", "--detach", str(base_wt), s.base_branch or "main"],
            cwd=str(s.repo_path),
        )
        if not added.get("success"):
            res = {"ran": False, "success": False, "phase": "baseline", "message": f"无法创建基线工作树：{added.get('stdout', '')[:300]}"}
            s.baseline_test_result = res
            self._save(s)
            return res
        try:
            res = await self._run_tests_in(s, cmd, cwd=str(base_wt), phase="baseline", timeout=timeout)
            res["base_path"] = str(base_wt)
        finally:
            await _git(["worktree", "remove", "--force", str(base_wt)], cwd=str(s.repo_path))
            if base_wt.exists():
                shutil.rmtree(base_wt, ignore_errors=True)
        s.baseline_test_result = res
        s.log.append(
            f"[{_ts()}] 基线测试：{'通过' if res.get('success') else '未通过'}"
            + (f"（失败 {len(res.get('failed_tests') or [])} 项）" if res.get("failed_tests") else "")
        )
        self._save(s)
        return res

    async def verify(self, sid: str) -> dict[str, Any]:
        s = self.get(sid)
        if s is None:
            raise KeyError(sid)
        try:
            cmd = _resolve_test_command(s, s.worktree_path)
            command_error = None
        except ValueError as exc:
            cmd = None
            command_error = str(exc)
        if command_error:
            res: dict[str, Any] = {
                "ran": False,
                "success": False,
                "phase": "post_change",
                "message": f"测试命令被拒绝：{command_error}",
                "failed_tests": [],
                "failure_analysis": _failure_analysis(s.baseline_test_result, "", False),
            }
        else:
            res = await self._run_tests_in(s, cmd, cwd=str(s.worktree_path), phase="post_change")
            analysis = _failure_analysis(
                s.baseline_test_result,
                res.get("output", "") + "\n" + res.get("message", ""),
                bool(res.get("success")),
            )
            res["failure_analysis"] = analysis
            res["new_failures"] = analysis["new_failures"]
            res["existing_failures"] = analysis["existing_failures"]
            res["has_new_failures"] = analysis["has_new_failures"]

        s.test_result = res
        if s.status not in ("failed", "needs_llm", "cleaned"):
            if res.get("success"):
                s.status = "verified"
                s.termination_reason = "verified"
            else:
                s.status = "test_failed"
                s.termination_reason = _classify_failure_termination(res.get("failure_analysis") or {})
        self._save(s)
        return res

    async def open_pr(
        self, sid: str, title: str | None = None, body: str | None = None
    ) -> dict[str, Any]:
        s = self.get(sid)
        if s is None:
            raise KeyError(sid)

        if not s.test_result or not s.test_result.get("ran"):
            return {
                "success": False,
                "message": "尚未运行测试验证；必须先 verify，才能创建 PR。",
            }
        if not s.test_result.get("success") or s.status != "verified":
            return {
                "success": False,
                "message": "测试门禁未通过；修复失败测试并重新 verify 后才能创建 PR。",
            }
        verified_fingerprint = s.test_result.get("worktree_fingerprint")
        current_fingerprint = _worktree_fingerprint(s)
        if not verified_fingerprint or verified_fingerprint != current_fingerprint:
            return {
                "success": False,
                "message": "工作树在最近一次验证后发生变化；请重新 verify。",
            }
        if not _has_deliverable_changes(s):
            return {
                "success": False,
                "message": "相对基础分支没有可交付修改，拒绝创建空 PR。",
            }

        # Does the repo have a remote?
        remote = await _git_output(["remote", "get-url", "origin"], cwd=str(s.repo_path))
        if not remote:
            return {
                "success": False,
                "message": "仓库未配置 remote 'origin'，无法推送。",
                "commands": [
                    f"cd {s.worktree_path}",
                    "git remote add origin <你的远程仓库 URL>",
                    "git add -A",
                    f"git commit -m \"{_safe_commit_subject(title or s.task)}\"",
                    f"git push -u origin {s.branch}",
                    "gh pr create --title \"<标题>\" --body \"<说明>\"",
                ],
            }

        gh = shutil.which("gh")
        if gh is None:
            return {
                "success": False,
                "message": "未安装 GitHub CLI（gh）。已为你准备好命令，手动执行即可开 PR。",
                "commands": [
                    f"cd {s.worktree_path}",
                    "git add -A",
                    f"git commit -m \"{_safe_commit_subject(title or s.task)}\"",
                    f"git push -u origin {s.branch}",
                    f"gh pr create --title \"{title or s.task[:50]}\" --body \"自动生成：{s.task}\" --base {s.base_branch}",
                ],
            }

        # The implementation runner may leave valid changes uncommitted. Stage
        # and commit only after the verified fingerprint gate above, otherwise
        # ``git push`` would create an empty PR while local edits stayed behind.
        status = await _git_output(["status", "--porcelain"], cwd=str(s.worktree_path))
        if status:
            added = await _git(["add", "-A"], cwd=str(s.worktree_path))
            if not added["success"]:
                return {"success": False, "message": "暂存修改失败：" + added["stdout"][:300]}
            committed = await _git(
                ["commit", "-m", _safe_commit_subject(title or s.task)],
                cwd=str(s.worktree_path),
            )
            if not committed["success"]:
                return {"success": False, "message": "提交修改失败：" + committed["stdout"][:500]}

        # Ensure the branch is pushed, then open the PR.
        push = await _git(["push", "-u", "origin", s.branch], cwd=str(s.worktree_path))
        if not push["success"]:
            return {"success": False, "message": "推送分支失败：" + push["stderr"][:300]}
        proc = await asyncio.create_subprocess_exec(
            gh, "pr", "create",
            "--title", title or s.task[:60],
            "--body", body or f"由 Entelechy Code Agent 自动生成。\n\n任务：{s.task}",
            "--base", s.base_branch,
            cwd=str(s.worktree_path),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
        out, _ = await proc.communicate()
        text = out.decode("utf-8", "replace")
        # gh prints the PR URL on success
        url = None
        for line in text.splitlines():
            if line.startswith("http"):
                url = line.strip()
                break
        if proc.returncode == 0 and url:
            s.pr_url = url
            s.pr_number = _extract_pr_number(url)
            s.status = "pr_open"
            self._save(s)
            return {"success": True, "url": url, "pr_number": s.pr_number}
        return {"success": False, "message": text[:500]}

    async def ci_status(self, sid: str) -> dict[str, Any]:
        s = self.get(sid)
        if s is None:
            raise KeyError(sid)
        if s.pr_number is None:
            return {"available": False, "message": "尚未开 PR，无 CI 状态。"}
        gh = shutil.which("gh")
        if gh is None:
            return {"available": False, "message": "未安装 gh CLI，无法读取 CI。"}
        proc = await asyncio.create_subprocess_exec(
            gh, "pr", "checks", str(s.pr_number),
            cwd=str(s.repo_path),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
        out, _ = await proc.communicate()
        return {"available": True, "raw": out.decode("utf-8", "replace")[:3000]}

    async def cleanup(self, sid: str) -> dict[str, Any]:
        s = self.get(sid)
        if s is None:
            raise KeyError(sid)
        repo = s.repo_path
        # Remove the worktree
        await _git(["worktree", "remove", "--force", s.worktree_path], cwd=repo)
        # Delete the feature branch (local)
        await _git(["branch", "-D", s.branch], cwd=repo)
        # Best-effort: also prune the remote branch if it was pushed
        await _git(["push", "origin", "--delete", s.branch], cwd=repo)
        try:
            if Path(s.worktree_path).exists():
                shutil.rmtree(s.worktree_path, ignore_errors=True)
        except Exception:  # noqa: BLE001
            pass
        s.status = "cleaned"
        self._save(s)
        # Remove the session file too
        try:
            self._path(sid).unlink(missing_ok=True)
        except Exception:  # noqa: BLE001
            pass
        self._sessions.pop(sid, None)
        return {"success": True, "message": f"会话 {sid} 已清理"}

    async def reset(self, sid: str) -> dict[str, Any]:
        """Discard changes in an isolated worktree while keeping the session.

        This is intentionally scoped to the session worktree and branch. The
        base checkout is never touched, so a user can safely review and undo a
        generated change before running the implementation again.
        """
        s = self.get(sid)
        if s is None:
            raise KeyError(sid)
        if not s.worktree_path or not os.path.isdir(s.worktree_path):
            return {"success": False, "message": "工作树不存在（可能已清理）"}
        await _git(["reset", "--hard", s.base_branch or "main"], cwd=s.worktree_path)
        await _git(["clean", "-fd"], cwd=s.worktree_path)
        s.status = "created"
        s.test_result = None
        s.diff = None
        s.error = None
        s.repair_attempts = 0
        s.repair_context = None
        s.log.append(f"[{_ts()}] 已撤销工作树中的全部修改，回到 {s.base_branch or 'main'}")
        self._save(s)
        return {"success": True, "message": "已撤销全部修改，工作树已恢复到基线"}

    async def decide_diff_file(self, sid: str, file: str, decision: str) -> dict[str, Any]:
        """Accept, reject, or locally undo one changed file in the worktree."""
        s = self.get(sid)
        if s is None:
            raise KeyError(sid)
        rel = Path(file)
        if not file or rel.is_absolute() or ".." in rel.parts:
            raise ValueError("文件路径必须是工作树内的相对路径")
        if decision not in {"accept", "reject", "undo"}:
            raise ValueError("decision 必须是 accept、reject 或 undo")
        root = Path(s.worktree_path).resolve()
        target = (root / rel).resolve()
        if root not in target.parents:
            raise ValueError("文件路径超出工作树范围")
        if decision in {"reject", "undo"}:
            base = s.base_branch or "main"
            exists_in_base = await _git(["cat-file", "-e", f"{base}:{file}"], cwd=s.worktree_path)
            if exists_in_base.get("success"):
                restore = await _git(
                    ["restore", "--source", base, "--staged", "--worktree", "--", file],
                    cwd=s.worktree_path,
                )
                if not restore.get("success"):
                    await _git(["restore", "--source", base, "--", file], cwd=s.worktree_path)
            else:
                # New/untracked file: unstage if needed then remove from worktree.
                await _git(["rm", "--cached", "--ignore-unmatch", "--", file], cwd=s.worktree_path)
                if target.exists() or target.is_symlink():
                    target.unlink()
        s.diff_decisions[file] = decision
        self._save(s)
        labels = {"accept": "已接受文件变更", "reject": "已拒绝并还原文件", "undo": "已局部撤销文件变更"}
        return {"success": True, "file": file, "decision": decision, "message": labels[decision]}

    async def commit_local(
        self, sid: str, message: str | None = None
    ) -> dict[str, Any]:
        """Optionally commit accepted changes on the session branch (local only, never push/PR)."""
        s = self.get(sid)
        if s is None:
            raise KeyError(sid)
        if not s.worktree_path or not os.path.isdir(s.worktree_path):
            return {"success": False, "message": "工作树不存在（可能已清理）"}
        status = await _git_output(["status", "--porcelain"], cwd=s.worktree_path)
        if not status:
            return {"success": False, "message": "没有可本地提交的变更"}
        added = await _git(["add", "-A"], cwd=s.worktree_path)
        if not added.get("success"):
            return {"success": False, "message": "暂存修改失败：" + added.get("stdout", "")[:300]}
        staged = await _git_output(["diff", "--cached", "--name-only"], cwd=s.worktree_path)
        if not staged:
            return {"success": False, "message": "没有可本地提交的变更"}
        subject = _safe_commit_subject(message or s.task)
        committed = await _git(["commit", "-m", subject], cwd=s.worktree_path)
        if not committed.get("success"):
            return {"success": False, "message": "本地提交失败：" + committed.get("stdout", "")[:500]}
        sha = await _git_output(["rev-parse", "HEAD"], cwd=s.worktree_path)
        files = [line for line in staged.splitlines() if line.strip()]
        s.local_commit = {
            "sha": sha,
            "branch": s.branch,
            "message": subject,
            "files": files,
            "created_at": time.time(),
            "note": "仅本地提交，未 push、未创建 PR",
        }
        s.log.append(f"[{_ts()}] 已本地提交 {sha[:10]}（{len(files)} 个文件，未 push）")
        self._save(s)
        return {
            "success": True,
            "commit": sha,
            "branch": s.branch,
            "files": files,
            "message": "已本地提交（未 push、未创建 PR）",
        }

    async def accept_session(self, sid: str, accepted: bool = True) -> dict[str, Any]:
        """Record explicit user acceptance for a code session (never set by verify)."""
        s = self.get(sid)
        if s is None:
            raise KeyError(sid)
        s.user_accepted = bool(accepted)
        self._save(s)
        return {"success": True, "session_id": sid, "user_accepted": s.user_accepted}


# ----------------------------------------------------------------------
# helpers
# ----------------------------------------------------------------------
def _ts() -> str:
    return time.strftime("%H:%M:%S")


_ALLOWED_TEST_BINARIES = {
    "python", "python3", "pytest", "npm", "npx", "yarn", "pnpm",
    "cargo", "go", "make", "node", "deno", "bun",
}
_TEST_META_CHARS = set(";|&`$><\n\r")


def _parse_test_command(raw: str | list[str] | None, *, cwd: str | None = None) -> list[str] | None:
    """Parse and restrict a predeclared test command (W13b).

    Rejects shell metacharacters and non-test-runner executables; commands are
    always executed directly via execve without a shell.
    """
    if raw is None:
        return None
    if isinstance(raw, (list, tuple)):
        args = [str(a) for a in raw if str(a) != ""]
        for arg in args:
            if any(ch in arg for ch in ("\n", "\r", "\x00")):
                raise ValueError("测试命令参数包含控制字符")
    else:
        text = str(raw).strip()
        if not text:
            return None
        if any(ch in text for ch in _TEST_META_CHARS):
            raise ValueError("测试命令包含不允许的 shell 元字符（; | & ` $ > < 或换行），请使用预声明命令")
        try:
            args = shlex.split(text)
        except ValueError as exc:
            raise ValueError(f"测试命令解析失败：{exc}") from exc
    if not args:
        return None
    executable = args[0]
    base = os.path.basename(executable).lower()
    if base.startswith("python"):
        allowed = True
    else:
        allowed = base in _ALLOWED_TEST_BINARIES
    if not allowed:
        raise ValueError(f"测试命令不在允许列表中：{executable}（仅允许测试运行器）")
    if "/" in executable and not os.path.isabs(executable) and cwd:
        args = [str((Path(cwd) / executable).resolve()), *args[1:]]
    return args


def _resolve_test_command(session: CodeSession, cwd: str | None = None) -> list[str] | None:
    if session.test_command:
        return _parse_test_command(session.test_command, cwd=cwd or session.worktree_path)
    detected = _detect_test_cmd(cwd or session.worktree_path)
    if not detected:
        return None
    return _parse_test_command(detected, cwd=cwd or session.worktree_path)


def _parse_failed_tests(output: str) -> list[str]:
    """Extract failed test identifiers from pytest/unittest output."""
    failed: set[str] = set()
    for line in (output or "").splitlines():
        line = line.strip()
        if line.startswith("FAILED") or line.startswith("ERROR"):
            m = re.match(r"^(?:FAILED|ERROR)\s+(\S+)", line)
            if m:
                token = m.group(1).rstrip(":")
                if token.startswith("(") or token.startswith("-"):
                    continue  # e.g. FAILED (failures=2) summary line
                if "::" in token or token.endswith(".py") or "/" in token:
                    failed.add(token)
            continue
        m = re.match(r"^(?:FAIL|ERROR):\s+([^\s(]+)\s*(?:\(([^)]+)\))?", line)
        if m:
            method = m.group(1)
            qualified = (m.group(2) or "").strip()
            if qualified:
                # Verbose unittest already includes the method in the qualname.
                label = qualified if qualified.endswith(f".{method}") else f"{qualified}.{method}"
            else:
                label = method
            failed.add(label)
    return sorted(failed)


def _failure_analysis(
    baseline: dict | None,
    post_output: str,
    post_success: bool,
) -> dict[str, Any]:
    post_failed = set(_parse_failed_tests(post_output))
    baseline_failed = set((baseline or {}).get("failed_tests") or [])
    baseline_available = bool(baseline and baseline.get("ran"))
    if baseline_available:
        new_failures = sorted(post_failed - baseline_failed)
        existing_failures = sorted(post_failed & baseline_failed)
        fixed_failures = sorted(baseline_failed - post_failed)
    else:
        # Without a baseline we must not label any failure as "pre-existing".
        new_failures = sorted(post_failed) if post_failed else ([] if post_success else ["<unparsed>"])
        existing_failures = []
        fixed_failures = []
    return {
        "baseline_available": baseline_available,
        "baseline_failed": sorted(baseline_failed),
        "post_failed": sorted(post_failed),
        "new_failures": new_failures,
        "existing_failures": existing_failures,
        "fixed_failures": fixed_failures,
        "has_new_failures": bool(new_failures),
    }


def _classify_failure_termination(analysis: dict[str, Any]) -> str:
    if analysis.get("new_failures"):
        return "test_failed"
    if analysis.get("existing_failures") or analysis.get("baseline_failed"):
        return "baseline_failures_remaining"
    return "test_failed"


def _implementation_python(worktree: str) -> str:
    """Pick the interpreter used to spawn ``entelechy.code.impl_runner``.

    In a frozen desktop sidecar ``sys.executable`` is the sidecar binary, not a
    Python interpreter; fall back to the project venv / system Python then.
    """
    exe = Path(sys.executable)
    if not getattr(sys, "frozen", False) and exe.name.lower().startswith("python"):
        return str(exe)
    env_py = os.getenv("ENTELECHY_PYTHON")
    if env_py and Path(env_py).is_file():
        return env_py
    return _find_python(worktree)


def _find_python(wt: str) -> str:
    """Pick the interpreter that should run project tests.

    Prefer a project-local virtualenv (walk up from the worktree so a venv at
    the repo root is found even when the worktree lives in a subdir) so the
    user's dependencies are available; fall back to the system ``python3`` (NOT
    the frozen sidecar binary, which lacks user packages). Last resort:
    ``sys.executable``.
    """
    p = Path(wt).resolve()
    cur = p
    for _ in range(4):
        for name in (".venv", "venv"):
            for binname in ("python", "python3"):
                cand = cur / name / "bin" / binname
                if cand.exists():
                    return str(cand)
        if cur.parent == cur:
            break
        cur = cur.parent
    return shutil.which("python3") or sys.executable


def _detect_test_cmd(wt: str) -> list[str] | None:
    p = Path(wt)
    py = _find_python(wt)
    if (p / "pytest.ini").exists() or (p / "pyproject.toml").exists() or (p / "setup.py").exists() \
            or list(p.glob("test_*.py")) or (p / "tests").is_dir() or list(p.glob("tests/**/*.py")):
        return [py, "-m", "pytest", "-q"]
    if (p / "package.json").exists():
        return ["npm", "test"]
    if (p / "Cargo.toml").exists():
        return ["cargo", "test"]
    if (p / "Makefile").exists():
        return ["make", "test"]
    if list(p.glob("test_*.py")) or list(p.glob("*_test.py")):
        return [py, "-m", "unittest", "discover", "-v"]
    return None


def _worktree_fingerprint(session: CodeSession) -> str:
    """Fingerprint HEAD plus every tracked/untracked working-tree change.

    PR creation compares this value with the fingerprint captured by
    ``verify``. This closes the test-then-modify gap and includes untracked
    files, which plain ``git diff`` omits.
    """
    import subprocess

    wt = Path(session.worktree_path)
    digest = hashlib.sha256()
    try:
        head = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=wt, capture_output=True,
            text=True, timeout=10, check=False,
        ).stdout.strip()
        digest.update(head.encode())
        diff = subprocess.run(
            ["git", "diff", "--binary", "HEAD"], cwd=wt,
            capture_output=True, timeout=30, check=False,
        ).stdout
        digest.update(diff)
        untracked = subprocess.run(
            ["git", "ls-files", "--others", "--exclude-standard", "-z"],
            cwd=wt, capture_output=True, timeout=15, check=False,
        ).stdout
        digest.update(untracked)
        for raw_path in sorted(p for p in untracked.split(b"\0") if p):
            rel = raw_path.decode("utf-8", "surrogateescape")
            path = wt / rel
            digest.update(rel.encode("utf-8", "surrogateescape"))
            if path.is_file() and not path.is_symlink():
                try:
                    with path.open("rb") as fh:
                        while chunk := fh.read(1024 * 1024):
                            digest.update(chunk)
                except OSError:
                    digest.update(b"<unreadable>")
            elif path.is_symlink():
                digest.update(os.readlink(path).encode("utf-8", "surrogateescape"))
    except Exception as exc:  # noqa: BLE001
        logger.warning("worktree fingerprint failed for %s: %s", session.id, exc)
        digest.update(f"error:{type(exc).__name__}:{exc}".encode())
    return digest.hexdigest()


def _has_deliverable_changes(session: CodeSession) -> bool:
    """Return whether the branch or working tree differs from its base."""
    import subprocess

    try:
        commits = subprocess.run(
            ["git", "rev-list", "--count", f"{session.base_branch}..HEAD"],
            cwd=session.worktree_path, capture_output=True, text=True,
            timeout=10, check=False,
        )
        if commits.returncode == 0 and int(commits.stdout.strip() or "0") > 0:
            return True
        status = subprocess.run(
            ["git", "status", "--porcelain=v1"], cwd=session.worktree_path,
            capture_output=True, text=True, timeout=10, check=False,
        )
        return status.returncode == 0 and bool(status.stdout.strip())
    except Exception:  # noqa: BLE001
        return False


def _safe_commit_subject(value: str) -> str:
    """Make a single-line, shell-neutral commit subject for git arguments."""
    subject = " ".join((value or "Entelechy implementation").split())
    return subject[:72] or "Entelechy implementation"


async def _git(args: list[str], cwd: str) -> dict[str, Any]:
    try:
        proc = await asyncio.create_subprocess_exec(
            "git", *args,
            cwd=cwd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
        out, _ = await proc.communicate()
        return {
            "success": proc.returncode == 0,
            "stdout": out.decode("utf-8", "replace").strip(),
            "stderr": "",
            "exit_code": proc.returncode,
        }
    except Exception as exc:  # noqa: BLE001
        return {"success": False, "stdout": "", "stderr": str(exc), "exit_code": -1}


async def _git_output(args: list[str], cwd: str) -> str:
    r = await _git(args, cwd)
    return r.get("stdout", "") if r.get("success") else ""


async def _llm_available() -> bool:
    """Cheap probe: can we build an adapter and get a 1-token reply?"""
    try:
        from entelechy.config import AgentConfig
        from entelechy.models.llm_adapter import create_adapter, Message

        cfg = AgentConfig.load_default()
        adapter = create_adapter(cfg)
        if adapter is None:
            return False
        try:
            resp = await asyncio.wait_for(
                adapter.chat([Message(role="user", content="ping")], max_tokens=16, temperature=0),
                timeout=30,
            )
            # Reasoning models may spend all probe tokens on reasoning_content
            # and return empty content; a successful completion still proves
            # the endpoint/credential works.
            return resp is not None
        except Exception:  # noqa: BLE001
            return False
    except Exception:  # noqa: BLE001
        return False


def _extract_pr_number(url: str) -> int | None:
    # github.com/owner/repo/pull/123
    import re

    m = re.search(r"/pull/(\d+)", url)
    return int(m.group(1)) if m else None


_agent_singleton: "CodeAgent | None" = None


def get_code_agent() -> CodeAgent:
    global _agent_singleton
    if _agent_singleton is None:
        _agent_singleton = CodeAgent()
    return _agent_singleton
