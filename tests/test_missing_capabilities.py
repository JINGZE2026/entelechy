from __future__ import annotations

from pathlib import Path

import pytest


@pytest.mark.asyncio
async def test_text_translate_uses_runtime_llm():
    from entelechy.tools.text_processing import text_translate

    class Response:
        content = "你好，世界"

    class LLM:
        async def chat(self, messages, **kwargs):
            assert "翻译为zh" in messages[-1].content
            return Response()

    result = await text_translate("Hello, world", context={"llm": LLM()})
    assert result["success"] is True
    assert result["translation"] == "你好，世界"
    assert result["method"] == "llm"


@pytest.mark.asyncio
async def test_web_extract_structured_static_selectors(monkeypatch):
    import entelechy.tools.web_enhanced as web

    class Response:
        text = '<html><title>Example</title><h1 class="title">Hello</h1><a href="/docs">Docs</a></html>'

        def raise_for_status(self):
            return None

    class Client:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def get(self, url):
            assert url == "https://example.test"
            return Response()

    import socket

    def fake_getaddrinfo(host, port, *args, **kwargs):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port or 443))]

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)
    monkeypatch.setattr(web, "_is_webbridge_available", lambda: False)
    monkeypatch.setattr(web.httpx, "AsyncClient", lambda **kwargs: Client())
    result = await web.web_extract_structured(
        {"heading": "h1.title", "links": "a"},
        context={"last_url": "https://example.test"},
    )
    assert result["success"] is True
    assert result["data"]["heading"][0]["text"] == "Hello"
    assert result["data"]["links"][0]["href"] == "/docs"


@pytest.mark.asyncio
async def test_file_processor_image_metadata_and_xml_formatting(tmp_path: Path):
    from entelechy.tools.file_processor import FileProcessor
    from PIL import Image

    image_path = tmp_path / "sample.png"
    Image.new("RGB", (4, 4), (255, 0, 0)).save(image_path)
    processor = FileProcessor(str(tmp_path / "uploads"))
    image = await processor.process_image(str(image_path))
    assert image.metadata["size"] == (4, 4)
    assert image.metadata["average_rgb"] == (255, 0, 0)
    assert "ocr_available" in image.metadata

    xml_path = tmp_path / "data.xml"
    xml_path.write_text("<root><item>value</item></root>", encoding="utf-8")
    xml = await processor.process_data(str(xml_path))
    assert "<item>value</item>" in xml.text
    assert "\n  <item>" in xml.text
