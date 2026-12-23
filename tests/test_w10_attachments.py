"""W10 attachment ingestion, context budget and API integration tests."""
from __future__ import annotations

import hashlib
import json
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from entelechy.config import AgentConfig
from entelechy.core.attachments import (
    AttachmentManifest,
    build_attachment_context,
    ingest_file,
    model_supports_vision,
    resolve_upload,
    retrieve_chunks,
)
from entelechy.core.result import AgentResult
from entelechy.models.llm_adapter import LLMResponse, Message


# ---------------------------------------------------------------------------
# Sample attachment builders
# ---------------------------------------------------------------------------


def _make_pdf(path: Path, text: str) -> None:
    import pymupdf

    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 72), text)
    doc.save(str(path))
    doc.close()


def _make_docx(path: Path, paragraph: str, table_rows: list[list[str]] | None = None) -> None:
    from docx import Document

    doc = Document()
    doc.add_paragraph(paragraph)
    if table_rows:
        table = doc.add_table(rows=len(table_rows), cols=len(table_rows[0]))
        for r_idx, row in enumerate(table_rows):
            for c_idx, value in enumerate(row):
                table.rows[r_idx].cells[c_idx].text = value
    doc.save(str(path))


def _make_pptx(path: Path, text: str) -> None:
    from pptx import Presentation

    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[1])
    slide.shapes.title.text = text
    prs.save(str(path))


def _make_xlsx(path: Path, sheet_name: str, rows: list[list[object]]) -> None:
    import openpyxl

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = sheet_name
    for row in rows:
        ws.append(row)
    wb.save(str(path))


def _make_png(path: Path, text_metadata: str) -> None:
    from PIL import Image, PngImagePlugin

    img = Image.new("RGB", (24, 24), (10, 120, 200))
    info = PngImagePlugin.PngInfo()
    info.add_text("Description", text_metadata)
    img.save(str(path), pnginfo=info)


def _upload(client: TestClient, path: Path, name: str | None = None, mime: str = "application/octet-stream") -> dict:
    name = name or path.name
    payload = path.read_bytes()
    response = client.post("/upload", files={"file": (name, payload, mime)})
    assert response.status_code == 200, response.text
    return response.json()


def _parse_sse(text: str) -> list[dict]:
    events: list[dict] = []
    for block in text.split("\n\n"):
        for line in block.splitlines():
            if line.startswith("data:"):
                try:
                    events.append(json.loads(line[5:].strip()))
                except json.JSONDecodeError:
                    pass
    return events


# ---------------------------------------------------------------------------
# Manifest parsing (PDF / DOCX / PPTX / XLSX / PNG)
# ---------------------------------------------------------------------------


class TestAttachmentManifests:
    def test_parse_mixed_office_and_image_formats_with_provenance(self, tmp_path):
        pdf_path = tmp_path / "report.pdf"
        _make_pdf(pdf_path, "PDF-KEY-7711 budget 42.5")
        docx_path = tmp_path / "memo.docx"
        _make_docx(docx_path, "DOCX-KEY-8822 revenue 3200", [["Region", "EMEA"], ["Score", "91"]])
        pptx_path = tmp_path / "deck.pptx"
        _make_pptx(pptx_path, "PPTX-KEY-9933 launch 77")
        xlsx_path = tmp_path / "sheet.xlsx"
        _make_xlsx(xlsx_path, "Budget", [["item", "amount"], ["XLSX-KEY-1122", 4242.5]])
        png_path = tmp_path / "chart.png"
        _make_png(png_path, "PNG-KEY-5151 amount 88")

        expectations = {
            pdf_path: ("pdf", "application/pdf", "PDF-KEY-7711", "page:1"),
            docx_path: ("docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document", "DOCX-KEY-8822", "paragraph:1"),
            pptx_path: ("pptx", "application/vnd.openxmlformats-officedocument.presentationml.presentation", "PPTX-KEY-9933", "slide:1"),
            xlsx_path: ("xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "XLSX-KEY-1122", "sheet:Budget"),
            png_path: ("image", "image/png", "PNG-KEY-5151", "image:1#metadata"),
        }
        for path, (kind, mime, keyword, source_ref) in expectations.items():
            manifest = ingest_file(path)
            assert manifest.kind == kind, path
            assert manifest.mime_type == mime, path
            assert manifest.status == "parsed", (path, manifest.failure_reason)
            assert manifest.confidence > 0
            assert manifest.untrusted is True
            assert manifest.sha256 == hashlib.sha256(path.read_bytes()).hexdigest()
            assert manifest.size == path.stat().st_size
            assert any(source_ref in ref for ref in manifest.sources), (path, manifest.sources)
            assert any(keyword in chunk.text for chunk in manifest.chunks), keyword
            public = manifest.public_dict()
            assert public["manifest_version"] == 1
            assert public["sources"] == manifest.sources
            assert "chunks" not in public

        # Numbers and table provenance must survive.
        docx_manifest = ingest_file(docx_path)
        assert any("table:1" == ref for ref in docx_manifest.sources)
        assert any("EMEA" in chunk.text and "91" in chunk.text for chunk in docx_manifest.chunks)
        xlsx_manifest = ingest_file(xlsx_path)
        assert any("4242.5" in chunk.text for chunk in xlsx_manifest.chunks)
        png_manifest = ingest_file(png_path)
        assert png_manifest.vision_block_available is True
        assert png_manifest.vision_url.startswith("data:image/png;base64,")

    def test_corrupt_and_missing_files_degrade_explicitly(self, tmp_path):
        bad_pdf = tmp_path / "broken.pdf"
        bad_pdf.write_bytes(b"%PDF-1.4 not really a pdf")
        manifest = ingest_file(bad_pdf)
        assert manifest.status == "failed"
        assert manifest.failure_reason
        assert manifest.confidence == 0.0

        uploads = tmp_path / "uploads"
        uploads.mkdir()
        bad_pdf_copy = uploads / "deadbeef_broken.pdf"
        bad_pdf_copy.write_bytes(bad_pdf.read_bytes())
        ctx = build_attachment_context(["deadbeef", "missing123"], query="", uploads_dir=uploads, model="deepseek-chat")
        assert [m.status for m in ctx.manifests] == ["failed", "failed"]
        assert "解析失败" in ctx.text
        assert "degraded_notice" in ctx.text
        assert "broken.pdf" in ctx.text
        assert "附件不存在或 file_id 非法" in ctx.text
        assert '<attachments untrusted="true"' in ctx.text

    def test_resolve_upload_rejects_traversal(self, tmp_path):
        uploads = tmp_path / "uploads"
        uploads.mkdir()
        (uploads / "abc123_note.txt").write_text("hi", encoding="utf-8")
        assert resolve_upload(uploads, "abc123") == (uploads / "abc123_note.txt").resolve()
        assert resolve_upload(uploads, "../abc123") is None
        assert resolve_upload(uploads, "a/b") is None
        assert resolve_upload(uploads, "nope") is None

    def test_vision_capability_and_context_degrade_or_blocks(self, tmp_path):
        uploads = tmp_path / "uploads"
        uploads.mkdir()
        png = tmp_path / "pic.png"
        _make_png(png, "PNG-META-7777")
        (uploads / "img001_pic.png").write_bytes(png.read_bytes())

        assert model_supports_vision("gpt-4o-mini") is True
        assert model_supports_vision("qwen2.5-vl-7b") is True
        assert model_supports_vision("deepseek-chat") is False

        vision_ctx = build_attachment_context(
            ["img001"], query="PNG-META-7777", uploads_dir=uploads, model="gpt-4o-mini", provider="openai"
        )
        assert len(vision_ctx.vision_blocks) == 1
        block = vision_ctx.vision_blocks[0]
        assert block["type"] == "image_url"
        assert block["image_url"]["url"].startswith("data:image/png;base64,")
        assert "PNG-META-7777" in vision_ctx.text
        assert "vision_block: included" in vision_ctx.text
        composed = vision_ctx.model_content("看这张图")
        assert isinstance(composed, list)
        assert composed[0]["type"] == "text"
        assert "看这张图" in composed[0]["text"]

        text_ctx = build_attachment_context(
            ["img001"], query="PNG-META-7777", uploads_dir=uploads, model="deepseek-chat", provider="deepseek"
        )
        assert text_ctx.vision_blocks == []
        assert isinstance(text_ctx.model_content("看这张图"), str)
        assert "vision_degraded" in text_ctx.text
        assert "当前模型不支持视觉输入" in text_ctx.text
        assert "PNG-META-7777" in text_ctx.text

    def test_large_attachment_chunks_respect_budget_and_retrieve_on_demand(self, tmp_path):
        uploads = tmp_path / "uploads"
        uploads.mkdir()
        path = tmp_path / "long.docx"
        from docx import Document

        doc = Document()
        for i in range(40):
            doc.add_paragraph(f"Filler paragraph {i}: " + ("lorem ipsum dolor sit amet " * 8))
        doc.add_paragraph("UNIQUE-TARGET-9090 appears only near the end of this document.")
        doc.save(str(path))
        (uploads / "long001_long.docx").write_bytes(path.read_bytes())

        ctx = build_attachment_context(
            ["long001"],
            query="UNIQUE-TARGET-9090",
            uploads_dir=uploads,
            budget_chars=1800,
            model="deepseek-chat",
        )
        assert ctx.total_chunks > len(ctx.selected_chunks)
        assert ctx.omitted_chunks > 0
        assert "UNIQUE-TARGET-9090" in ctx.text
        assert "已省略" in ctx.text
        assert ctx.omitted_refs
        manifest = ctx.manifests[0]
        top = retrieve_chunks([manifest], "UNIQUE-TARGET-9090", limit=1)
        assert len(top) == 1
        assert "UNIQUE-TARGET-9090" in top[0].text
        assert top[0].source_ref.startswith("paragraph:")


# ---------------------------------------------------------------------------
# API integration: /chat, /task, /task/stream consume file_ids
# ---------------------------------------------------------------------------


class _CaptureAdapter:
    def __init__(self, reply: str = "附件已收到"):
        self.reply = reply
        self.messages_seen: list[list[Message]] = []

    async def chat(self, messages, tools=None, **kwargs):
        self.messages_seen.append(list(messages))
        return LLMResponse(content=self.reply)


class _FakeChatAgent:
    def __init__(self):
        self.calls: list[dict] = []

    async def chat_stream(self, user_input, *, attachment_context=None, attachment_blocks=None):
        self.calls.append(
            {"user_input": user_input, "attachment_context": attachment_context, "attachment_blocks": attachment_blocks}
        )
        yield "chat-answer"


class _FakeTaskAgent:
    def __init__(self):
        self.calls: list[dict] = []
        self.use_native_tools = True
        self.tracer = SimpleNamespace(to_dict=lambda: {"trace_id": "t1", "spans": []})

    async def run_with_tools(self, user_input, *, attachment_context=None, attachment_blocks=None):
        self.calls.append(
            {"user_input": user_input, "attachment_context": attachment_context, "attachment_blocks": attachment_blocks}
        )
        return AgentResult(answer="task-answer", iterations=1, tool_calls=[], trace=[])


@pytest.fixture()
def api_client(monkeypatch):
    from entelechy import api_server

    async def _noop_summary(*args, **kwargs):
        return None

    monkeypatch.setattr(api_server, "_schedule_session_summary", _noop_summary)
    with TestClient(api_server.create_app()) as client:
        yield client, api_server


class TestAttachmentApiIntegration:
    def _upload_mixed(self, client: TestClient, tmp_path: Path) -> dict[str, str]:
        files = {
            "pdf": (tmp_path / "report.pdf", "report.pdf", "application/pdf"),
            "docx": (tmp_path / "memo.docx", "memo.docx", "application/octet-stream"),
            "pptx": (tmp_path / "deck.pptx", "deck.pptx", "application/octet-stream"),
            "xlsx": (tmp_path / "sheet.xlsx", "sheet.xlsx", "application/octet-stream"),
            "png": (tmp_path / "chart.png", "chart.png", "image/png"),
        }
        _make_pdf(files["pdf"][0], "PDF-KEY-7711 budget 42.5")
        _make_docx(files["docx"][0], "DOCX-KEY-8822 revenue 3200", [["Region", "EMEA"], ["Score", "91"]])
        _make_pptx(files["pptx"][0], "PPTX-KEY-9933 launch 77")
        _make_xlsx(files["xlsx"][0], "Budget", [["item", "amount"], ["XLSX-KEY-1122", 4242.5]])
        _make_png(files["png"][0], "PNG-KEY-5151 amount 88")
        ids: dict[str, str] = {}
        for key, (path, name, mime) in files.items():
            payload = _upload(client, path, name, mime)
            ids[key] = payload["file_id"]
            assert payload["sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()
        return ids

    def test_upload_and_attachment_query_endpoints(self, api_client, tmp_path):
        client, _api = api_client
        pdf = tmp_path / "report.pdf"
        _make_pdf(pdf, "PDF-KEY-7711 budget 42.5")
        uploaded = _upload(client, pdf, "report.pdf", "application/pdf")
        assert uploaded["mime_type"] == "application/pdf"

        manifest = client.get(f"/attachments/{uploaded['file_id']}").json()
        assert manifest["kind"] == "pdf"
        assert manifest["status"] == "parsed"
        assert manifest["untrusted"] is True
        assert "page:1" in manifest["sources"]
        assert manifest["sha256"] == hashlib.sha256(pdf.read_bytes()).hexdigest()

        chunks = client.get(f"/attachments/{uploaded['file_id']}/chunks", params={"query": "PDF-KEY-7711", "limit": 1}).json()
        assert chunks["count"] == 1
        assert "PDF-KEY-7711" in chunks["chunks"][0]["text"]
        assert chunks["chunks"][0]["source_ref"] == "page:1"

        assert client.get("/attachments/notfound123").status_code == 404

    def test_task_stream_consumes_file_ids_into_model_message(self, api_client, tmp_path):
        client, api_server = api_client
        ids = self._upload_mixed(client, tmp_path)
        session_id = f"w10-stream-{uuid.uuid4().hex[:6]}"
        cfg = api_server._api_state["config"]
        cfg.llm.model = "gpt-4o-mini"
        cfg.llm.provider = "openai"
        cfg.attachment_budget_chars = 12000
        adapter = _CaptureAdapter()
        fake_agent = SimpleNamespace(
            config=cfg,
            llm=adapter,
            executor=SimpleNamespace(registry=None, config=cfg),
            session_workspace=None,
        )
        api_server._api_state["agents"][session_id] = fake_agent
        ws = tmp_path / "workspace"
        ws.mkdir()

        response = client.post(
            "/task/stream",
            json={
                "task": "请总结附件中的关键数字",
                "session_id": session_id,
                "folder": str(ws),
                "file_ids": [ids["pdf"], ids["docx"], ids["pptx"], ids["xlsx"], ids["png"]],
            },
        )
        assert response.status_code == 200, response.text
        events = _parse_sse(response.text)
        assert events[-1]["type"] == "done" and events[-1]["status"] == "succeeded", events[-3:]
        run_id = events[-1]["run_id"]

        assert adapter.messages_seen, "model was never called"
        user_message = next(m for m in adapter.messages_seen[0] if m.role == "user")
        assert isinstance(user_message.content, list)
        text_block = user_message.content[0]
        assert text_block["type"] == "text"
        text = text_block["text"]
        for expected in [
            "PDF-KEY-7711", "42.5", "DOCX-KEY-8822", "3200", "PPTX-KEY-9933", "77",
            "XLSX-KEY-1122", "4242.5", "PNG-KEY-5151", "88",
            "page:1", "paragraph:1", "table:1", "slide:1", "sheet:Budget", "image:1#metadata",
            '<attachments untrusted="true"', "UNTRUSTED ATTACHMENT DATA",
        ]:
            assert expected in text, expected
        image_blocks = [b for b in user_message.content if b.get("type") == "image_url"]
        assert len(image_blocks) == 1
        assert image_blocks[0]["image_url"]["url"].startswith("data:image/png;base64,")
        assert "请总结附件中的关键数字" in text

        # Raw attachment content must not leak into persisted transcript or specs.
        detail = client.get(f"/runs/{run_id}").json()
        transcript_user = next(m for m in detail["transcript"] if m["role"] == "user")
        assert transcript_user["content"] == "请总结附件中的关键数字"
        assert detail["run"]["spec"]["file_ids"] == [ids["pdf"], ids["docx"], ids["pptx"], ids["xlsx"], ids["png"]]
        assert len(detail["run"]["spec"]["attachments"]) == 5

    def test_task_stream_non_vision_model_degrades_image_explicitly(self, api_client, tmp_path):
        client, api_server = api_client
        ids = self._upload_mixed(client, tmp_path)
        session_id = f"w10-novision-{uuid.uuid4().hex[:6]}"
        cfg = api_server._api_state["config"]
        cfg.llm.model = "deepseek-chat"
        cfg.llm.provider = "deepseek"
        cfg.attachment_budget_chars = 12000
        adapter = _CaptureAdapter()
        api_server._api_state["agents"][session_id] = SimpleNamespace(
            config=cfg,
            llm=adapter,
            executor=SimpleNamespace(registry=None, config=cfg),
            session_workspace=None,
        )
        response = client.post(
            "/task/stream",
            json={
                "task": "看看这张图",
                "session_id": session_id,
                "folder": str(tmp_path),
                "file_ids": [ids["png"]],
            },
        )
        assert response.status_code == 200
        events = _parse_sse(response.text)
        assert events[-1]["status"] == "succeeded"
        user_message = next(m for m in adapter.messages_seen[0] if m.role == "user")
        assert isinstance(user_message.content, str)
        assert "vision_degraded" in user_message.content
        assert "当前模型不支持视觉输入" in user_message.content
        assert "PNG-KEY-5151" in user_message.content

    def test_chat_and_task_consume_file_ids_without_polluting_sessions(self, api_client, tmp_path):
        client, api_server = api_client
        ids = self._upload_mixed(client, tmp_path)
        cfg = api_server._api_state["config"]
        cfg.llm.model = "gpt-4o-mini"
        cfg.llm.provider = "openai"

        # /chat
        chat_agent = _FakeChatAgent()
        chat_sid = api_server._api_state["session_mgr"].create_session(title="w10-chat", project="default", folder="")
        api_server._api_state["agents"][chat_sid] = chat_agent
        resp = client.post(
            "/chat",
            json={"message": "请阅读报告", "session_id": chat_sid, "stream": False, "file_ids": [ids["pdf"]]},
        )
        assert resp.status_code == 200
        assert resp.json()["answer"] == "chat-answer"
        call = chat_agent.calls[-1]
        assert call["user_input"] == "请阅读报告"
        assert "PDF-KEY-7711" in call["attachment_context"]
        assert "<attachments untrusted=\"true\"" in call["attachment_context"]
        session_messages = client.get(f"/sessions/{chat_sid}").json()
        assert session_messages[0]["role"] == "user"
        assert session_messages[0]["content"] == "请阅读报告"

        # /task
        task_agent = _FakeTaskAgent()
        task_sid = api_server._api_state["session_mgr"].create_session(title="w10-task", project="default", folder="")
        api_server._api_state["agents"][task_sid] = task_agent
        resp = client.post(
            "/task",
            json={"task": "请分析图片", "session_id": task_sid, "file_ids": [ids["png"]]},
        )
        assert resp.status_code == 200
        assert resp.json()["answer"] == "task-answer"
        call = task_agent.calls[-1]
        assert call["user_input"] == "请分析图片"
        assert "PNG-KEY-5151" in call["attachment_context"]
        assert call["attachment_blocks"] and call["attachment_blocks"][0]["type"] == "image_url"
        session_messages = client.get(f"/sessions/{task_sid}").json()
        assert session_messages[0]["content"] == "请分析图片"


# ---------------------------------------------------------------------------
# Real ReActAgent: model sees attachment data, memory/history stay clean
# ---------------------------------------------------------------------------


class _FakeAgentLLM:
    def __init__(self):
        self.messages_seen: list[list[Message]] = []

    def trim_messages(self, messages, max_tokens=None):
        return messages

    async def chat(self, messages, stream=False, **kwargs):
        self.messages_seen.append(list(messages))
        if stream:
            async def _gen():
                yield "stream-answer"
            return _gen()
        return LLMResponse(content="Final Answer: done")


class TestAgentMemoryBoundary:
    @pytest.mark.asyncio
    async def test_chat_stream_injects_attachments_into_model_only(self, tmp_path):
        from entelechy.legacy.agent import ReActAgent

        cfg = AgentConfig()
        cfg.memory.db_path = str(tmp_path / "memory.db")
        agent = ReActAgent(cfg, memory=None)
        fake_llm = _FakeAgentLLM()
        agent.llm = fake_llm

        chunks = [
            chunk
            async for chunk in agent.chat_stream(
                "请总结附件",
                attachment_context="<attachments>SECRET-CHAT-123</attachments>",
                attachment_blocks=[{"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}}],
            )
        ]
        assert "".join(chunks) == "stream-answer"
        user_msg = next(m for m in fake_llm.messages_seen[-1] if m.role == "user")
        assert isinstance(user_msg.content, list)
        assert "SECRET-CHAT-123" in user_msg.content[0]["text"]
        assert user_msg.content[1]["type"] == "image_url"
        # Conversation history keeps only the clean user input.
        history_text = " ".join(str(m.content) for m in agent._conversation_history)
        assert "请总结附件" in history_text
        assert "SECRET-CHAT-123" not in history_text

    @pytest.mark.asyncio
    async def test_run_with_tools_keeps_episode_query_and_history_clean(self, tmp_path):
        from entelechy.legacy.agent import ReActAgent

        cfg = AgentConfig()
        cfg.memory.db_path = str(tmp_path / "memory.db")
        agent = ReActAgent(cfg, memory=None)
        fake_llm = _FakeAgentLLM()
        agent.llm = fake_llm
        agent.compressor.should_compress = lambda messages: False  # type: ignore[method-assign]
        agent._schedule_auto_evolution = lambda *args, **kwargs: None  # type: ignore[method-assign]
        recorded_queries: list[str] = []

        async def _capture_episode(query, answer, trace, success):
            recorded_queries.append(query)
            return 1

        agent._record_episode = _capture_episode  # type: ignore[method-assign]
        result = await agent.run_with_tools(
            "请分析附件",
            attachment_context="<attachments>SECRET-TASK-456</attachments>",
        )
        assert result.answer
        user_msg = next(m for m in fake_llm.messages_seen[-1] if m.role == "user")
        assert "SECRET-TASK-456" in user_msg.content
        assert recorded_queries == ["请分析附件"]
        history_text = " ".join(str(m.content) for m in agent._conversation_history)
        assert "请分析附件" in history_text
        assert "SECRET-TASK-456" not in history_text
