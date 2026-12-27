"""W87 / P1 实时感（对标 Trae）：token 流式输出、工具行计时、侧栏运行态。"""
from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace

from entelechy.core.model_gateway import (
    AdapterModelGateway,
    FallbackModelGateway,
    ModelCallError,
)
from entelechy.core.run_events import LegacyEventAdapter
from entelechy.models.llm_adapter import LLMResponse, ReactStreamChunk, ToolCall

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "client" / "src"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


class _StreamAdapter:
    def __init__(self, chunks):
        self.cfg = SimpleNamespace(temperature=0.2, max_tokens=1024, model="fake-model")
        self.chunks = chunks

    async def chat(self, messages, stream_react=False, tools=None, **kwargs):
        if not stream_react:
            return LLMResponse(content="非流式", model="fake-model")
        async def gen():
            for chunk in self.chunks:
                yield chunk
        return gen()


def test_adapter_gateway_streams_text_and_tool_calls():
    async def run():
        adapter = _StreamAdapter([
            ReactStreamChunk(text="你好"),
            ReactStreamChunk(text="，世界"),
            ReactStreamChunk(
                text="",
                tool_calls=[ToolCall(id="c1", name="make_pptx", arguments='{"filename": "a"}')],
                finish_reason="tool_calls",
            ),
        ])
        gateway = AdapterModelGateway(adapter)
        deltas: list[str] = []

        async def on_delta(text: str) -> None:
            deltas.append(text)

        resp = await gateway.complete_stream([], tools=[], on_delta=on_delta)
        assert deltas == ["你好", "，世界"]
        assert resp.content == "你好，世界"
        assert resp.finish_reason == "tool_calls"
        assert len(resp.tool_calls) == 1
        assert resp.tool_calls[0].name == "make_pptx"
        assert resp.tool_calls[0].parsed_arguments == {"filename": "a"}

    asyncio.run(run())


def test_adapter_gateway_falls_back_when_adapter_cannot_stream():
    class _NoStreamAdapter:
        cfg = SimpleNamespace(temperature=0.2, max_tokens=512, model="plain")

        async def chat(self, messages, stream_react=False, tools=None, **kwargs):
            if stream_react:
                raise TypeError("unexpected keyword argument 'stream_react'")
            return LLMResponse(content="完整回答", model="plain", usage={"total_tokens": 3})

    async def run():
        gateway = AdapterModelGateway(_NoStreamAdapter())
        deltas: list[str] = []
        resp = await gateway.complete_stream([], tools=[], on_delta=deltas.append)
        assert resp.content == "完整回答"
        assert deltas == []

    asyncio.run(run())


def test_adapter_gateway_empty_stream_falls_back_to_non_streaming():
    class _EmptyStreamAdapter:
        cfg = SimpleNamespace(temperature=0.2, max_tokens=512, model="thinking")

        async def chat(self, messages, stream_react=False, tools=None, **kwargs):
            if stream_react:
                async def gen():
                    if False:  # pragma: no cover - keeps this an async generator
                        yield ReactStreamChunk()
                return gen()
            return LLMResponse(content="思考后的回答", model="thinking")

    async def run():
        gateway = AdapterModelGateway(_EmptyStreamAdapter())
        resp = await gateway.complete_stream([], tools=[])
        assert resp.content == "思考后的回答"

    asyncio.run(run())


def test_fallback_gateway_switches_only_before_first_delta():
    class _PrimaryFailsMidStream:
        def __init__(self):
            self.emitted = False

        async def complete(self, messages, tools=None, **kwargs):
            raise ModelCallError("complete should not be called", retryable=False)

        async def complete_stream(self, messages, tools=None, *, on_delta=None, **kwargs):
            await on_delta("半截")
            self.emitted = True
            raise ModelCallError("stream dropped", retryable=True)

    class _FallbackStreams:
        async def complete(self, messages, tools=None, **kwargs):
            return SimpleNamespace(content="备用", tool_calls=[], usage={}, model="fb")

        async def complete_stream(self, messages, tools=None, *, on_delta=None, **kwargs):
            await on_delta("备用")
            return SimpleNamespace(content="备用", tool_calls=[], usage={}, model="fb")

    class _PrimaryFailsEarly:
        async def complete(self, messages, tools=None, **kwargs):
            raise ModelCallError("primary down", retryable=True)

        async def complete_stream(self, messages, tools=None, *, on_delta=None, **kwargs):
            raise ModelCallError("primary down", retryable=True)

    async def run():
        collected: list[str] = []
        chain = FallbackModelGateway(_PrimaryFailsMidStream(), [_FallbackStreams()])
        try:
            await chain.complete_stream([], tools=[], on_delta=collected.append)
            raise AssertionError("must not fall back after partial output")
        except ModelCallError:
            pass
        assert collected == ["半截"]

        collected.clear()
        chain2 = FallbackModelGateway(_PrimaryFailsEarly(), [_FallbackStreams()])
        resp = await chain2.complete_stream([], tools=[], on_delta=collected.append)
        assert collected == ["备用"]
        assert resp.fallback_from == "primary"

    asyncio.run(run())


def test_legacy_adapter_accumulates_and_resets_answer_deltas():
    adapter = LegacyEventAdapter()
    first = adapter.feed({"run_id": "r1", "seq": 1, "type": "answer.delta", "payload": {"delta": "你好"}})
    second = adapter.feed({"run_id": "r1", "seq": 2, "type": "answer.delta", "payload": {"delta": "，世界"}})
    assert first[0]["type"] == "answer" and first[0]["content"] == "你好"
    assert second[0]["content"] == "你好，世界"
    # 新一轮模型调用（model.response）后草稿缓冲清空，不拼接上一轮文本。
    adapter.feed({"run_id": "r1", "seq": 3, "type": "model.response", "payload": {"tool_call_count": 1}})
    third = adapter.feed({"run_id": "r1", "seq": 4, "type": "answer.delta", "payload": {"delta": "新草稿"}})
    assert third[0]["content"] == "新草稿"


def test_backend_and_frontend_realtime_wiring():
    runner = _read(ROOT / "entelechy" / "core" / "runner.py")
    assert 'getattr(self.gateway, "complete_stream", None)' in runner
    assert 'self.store.append_event(run_id, "answer.delta", {"delta": delta})' in runner
    assert "async def on_delta(text: str) -> None:" in runner

    gateway = _read(ROOT / "entelechy" / "core" / "model_gateway.py")
    assert "async def complete_stream(" in gateway
    assert "stream_react=True" in gateway
    assert "await _emit_delta(on_delta, text)" in gateway

    events = _read(ROOT / "entelechy" / "core" / "run_events.py")
    assert 'if event_type in {"content.delta", "answer.delta"}:' in events
    assert "self._answer_buffers[run_id] = \"\"" in events

    api_server = _read(ROOT / "entelechy" / "api_server.py")
    api_server += _read(ROOT / "entelechy" / "api_runs_goals_routes.py")
    active_idx = api_server.index('@app.get("/runs/active")')
    detail_idx = api_server.index('@app.get("/runs/{run_id}")')
    assert active_idx < detail_idx, "/runs/active must be declared before /runs/{run_id}"

    api_ts = _read(SRC / "api.ts")
    assert "export const getActiveRuns" in api_ts
    assert "/runs/active" in api_ts

    app = _read(SRC / "App.tsx")
    assert "const [activeRuns, setActiveRuns] = useState<api.ActiveRun[]>([]);" in app
    assert "const refreshActiveRuns = useCallback(async () => {" in app
    assert "runningSessionIds={activeRuns" in app

    sidebar = _read(SRC / "components" / "Sidebar.tsx")
    assert "runningSessionIds?: string[]" in sidebar
    assert 'className="session__running"' in sidebar
    assert 'tr("sidebar.session.running")' in sidebar

    stream = _read(SRC / "components" / "ActivityStream.tsx")
    assert "function RunningTimer(" in stream
    assert 'className="act-row__timer"' in stream
    assert 'tf("act.row.runningFor", { seconds })' in stream

    entry = _read(SRC / "styles.css")
    assert entry.index('@import "./styles/16-realtime.css";') > entry.index('@import "./styles/15-taskflow.css";')
    css = _read(SRC / "styles" / "16-realtime.css")
    assert "P1 实时感" in css
    assert "!important" not in css
    assert "html[data-theme][data-theme] .act-row__timer {" in css
    assert "html[data-theme][data-theme] .session__running {" in css
    assert "html[data-theme][data-theme] .caret {" in css

    strings = _read(SRC / "i18n" / "strings.ts")
    assert '"act.row.runningFor": "进行中 {seconds}s"' in strings
    assert '"act.row.runningFor": "Running {seconds}s"' in strings
    assert '"sidebar.session.running": "执行中"' in strings
    assert '"sidebar.session.running": "Running"' in strings
