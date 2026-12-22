from __future__ import annotations

import json

import pytest


@pytest.mark.asyncio
async def test_ilink_file_upload_encrypts_posts_and_sends(monkeypatch, tmp_path):
    from entelechy.gateway.wechat_gateway import WeChatGateway

    payload = b"entelechy iLink media" * 3
    source = tmp_path / "report.txt"
    source.write_bytes(payload)
    calls: list[tuple[str, dict]] = []

    class Response:
        def __init__(self, text: str, status_code: int = 200, headers: dict | None = None):
            self.text = text
            self.status_code = status_code
            self.headers = headers or {}

        def raise_for_status(self):
            if self.status_code >= 400:
                raise RuntimeError(f"HTTP {self.status_code}")

    class Client:
        def __init__(self, **kwargs):
            self.kwargs = kwargs

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def post(self, url, **kwargs):
            calls.append((url, kwargs))
            if url.endswith("/getuploadurl"):
                return Response(json.dumps({"ret": 0, "upload_param": "signed-param"}))
            if "/c2c/upload?" in url:
                assert kwargs["headers"]["Content-Type"] == "application/octet-stream"
                assert len(kwargs["content"]) % 16 == 0
                return Response("", headers={"x-encrypted-param": "download-param"})
            if url.endswith("/sendmessage"):
                body = json.loads(kwargs["data"])
                assert body["msg"]["to_user_id"] == "user@example"
                assert body["msg"]["item_list"][0]["type"] == 4
                assert body["msg"]["item_list"][0]["file_item"]["file_name"] == "report.txt"
                assert body["msg"]["item_list"][0]["file_item"]["media"]["encrypt_query_param"] == "download-param"
                return Response(json.dumps({"ret": 0, "errcode": 0}))
            raise AssertionError(f"unexpected URL: {url}")

    monkeypatch.setattr("entelechy.gateway.wechat_gateway.httpx.AsyncClient", Client)
    gateway = WeChatGateway(
        ilink_account_id="bot@example",
        ilink_token="token",
        ilink_base_url="https://ilink.test",
    )
    gateway._ilink_context_tokens["user@example"] = "context"

    result = await gateway._ilink_send_file(str(source), recipient_id="user@example")

    assert result is not None
    assert result["rawsize"] == len(payload)
    assert result["filesize"] == ((len(payload) + 1 + 15) // 16) * 16
    assert calls[0][0] == "https://ilink.test/ilink/bot/getuploadurl"
    assert "/c2c/upload?encrypted_query_param=signed-param&filekey=" in calls[1][0]
    assert calls[2][0] == "https://ilink.test/ilink/bot/sendmessage"
