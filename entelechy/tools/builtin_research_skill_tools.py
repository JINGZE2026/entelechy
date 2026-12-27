"""Parallel solve, deep research, suggestions and skill marketplace tools.

Extracted from entelechy.tools.register_builtin_tools; call order preserves
the original tool registration order.
"""
from __future__ import annotations

from entelechy.tools.registry import ToolRegistry


def register_research_skill_tools(registry: ToolRegistry) -> None:
    from entelechy.tools import (
        code_session_cleanup,
        code_session_create,
        code_session_list,
        code_session_pr,
        code_session_run,
        code_session_verify,
        video_generate,
        voice_transcribe,
    )

    @registry.register(
        name="code_session_create",
        description=(
            "Create an isolated git worktree on a throwaway branch (entelechy/<id>) for a coding task. "
            "All subsequent edits live in the worktree and never touch the user's working tree or main "
            "branch. Returns the session id, branch and worktree path."
        ),
        parameters={
            "type": "object",
            "properties": {
                "repo_path": {"type": "string", "description": "Git repository root path"},
                "task": {"type": "string", "description": "What to implement"},
                "base_branch": {"type": "string", "description": "Base branch to branch from (default main)", "default": "main"},
                "name": {"type": "string", "description": "Optional session id override"},
            },
            "required": ["repo_path", "task"],
        },
        category="code",
    )
    async def _code_session_create(**kwargs):
        return await code_session_create(
            repo_path=kwargs.get("repo_path", ""),
            task=kwargs.get("task", ""),
            base_branch=kwargs.get("base_branch", "main"),
            name=kwargs.get("name", ""),
        )

    @registry.register(
        name="code_session_run",
        description=(
            "Implement the task inside the worktree using the ReAct agent, then automatically run the "
            "project's test suite. Requires a configured LLM. Returns final status and test result."
        ),
        parameters={
            "type": "object",
            "properties": {"session_id": {"type": "string", "description": "Session id"}},
            "required": ["session_id"],
        },
        category="code",
    )
    async def _code_session_run(**kwargs):
        return await code_session_run(kwargs.get("session_id", ""))

    @registry.register(
        name="code_session_verify",
        description=(
            "Run the project's test suite (pytest/make/npm/cargo/unittest, auto-detected) against the "
            "worktree and report pass/fail. Use to gate a change before opening a PR."
        ),
        parameters={
            "type": "object",
            "properties": {"session_id": {"type": "string", "description": "Session id"}},
            "required": ["session_id"],
        },
        category="code",
    )
    async def _code_session_verify(**kwargs):
        return await code_session_verify(kwargs.get("session_id", ""))

    @registry.register(
        name="code_session_pr",
        description=(
            "Open a pull request for the worktree branch using the GitHub CLI (gh). If gh is missing or "
            "there is no remote, returns the exact commands to run manually. Never force-pushes main."
        ),
        parameters={
            "type": "object",
            "properties": {
                "session_id": {"type": "string", "description": "Session id"},
                "title": {"type": "string", "description": "PR title"},
                "body": {"type": "string", "description": "PR description"},
            },
            "required": ["session_id"],
        },
        category="code",
    )
    async def _code_session_pr(**kwargs):
        return await code_session_pr(
            kwargs.get("session_id", ""), title=kwargs.get("title", ""), body=kwargs.get("body", "")
        )

    @registry.register(
        name="code_session_list",
        description="List all code sessions and their current status (created/implemented/verified/pr_open…).",
        parameters={"type": "object", "properties": {}},
        category="code",
    )
    async def _code_session_list(**kwargs):
        return await code_session_list()

    @registry.register(
        name="code_session_cleanup",
        description=(
            "Remove the worktree, delete the feature branch (and remote branch if pushed), and drop the "
            "session. Safe: only affects the session's own branch/worktree."
        ),
        parameters={
            "type": "object",
            "properties": {"session_id": {"type": "string", "description": "Session id"}},
            "required": ["session_id"],
        },
        category="code",
    )
    async def _code_session_cleanup(**kwargs):
        return await code_session_cleanup(kwargs.get("session_id", ""))

    # ---------------------------------------------------------------------------
    # Voice / Speech-to-Text Tools (P2-3)
    # ---------------------------------------------------------------------------

    @registry.register(
        name="voice_transcribe",
        description=(
            "Transcribe an audio file (wav/mp3/m4a/ogg/webm) into text using the local "
            "Whisper engine or the OpenAI cloud fallback. Use this when the user provides "
            "a voice memo / recording and wants it as text. Optionally pass a language hint."
        ),
        parameters={
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "Absolute path to the audio file to transcribe",
                },
                "language": {
                    "type": "string",
                    "description": "Optional ISO language hint, e.g. 'zh' or 'en' (empty = auto-detect)",
                },
            },
            "required": ["path"],
        },
        category="voice",
    )
    async def _voice_transcribe(**kwargs):
        return await voice_transcribe(kwargs.get("path", ""), kwargs.get("language", ""))

    # ---------------------------------------------------------------------------
    # Media generation Tools (P2-4): text-to-video + text-to-3D
    # ---------------------------------------------------------------------------

    @registry.register(
        name="video_generate",
        description=(
            "Generate a short video from a text prompt (optionally seeded by reference "
            "images). Fully offline: frames are rendered locally and encoded to MP4 via a "
            "static ffmpeg. Use for 'make a video / 生成视频 / 做个短片' requests. "
            "Returns a /generated/*.mp4 link."
        ),
        parameters={
            "type": "object",
            "properties": {
                "prompt": {
                    "type": "string",
                    "description": "画面描述（中文/英文均可）",
                },
                "images": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "可选参考图片的本地路径列表，用于做缩放平移/交叉淡入幻灯片",
                },
                "duration": {
                    "type": "number",
                    "description": "视频时长（秒），默认 5",
                },
                "fps": {
                    "type": "integer",
                    "description": "帧率，默认 24",
                },
                "style": {
                    "type": "string",
                    "description": "风格：kenburns（默认）/ pan / static",
                },
            },
            "required": ["prompt"],
        },
        category="multimodal",
    )
    async def _video_generate(**kwargs):
        return await video_generate(
            prompt=kwargs.get("prompt", ""),
            images=kwargs.get("images"),
            duration=float(kwargs.get("duration", 5.0)),
            fps=int(kwargs.get("fps", 24)),
            style=kwargs.get("style", "kenburns"),
        )
