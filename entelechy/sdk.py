"""P1-5: 轻量 Python SDK（薄封装本地 HTTP API，不复制内核逻辑）。

示例::

    from entelechy.sdk import EntelechyClient
    client = EntelechyClient("http://127.0.0.1:18755")
    print(client.health()["status"])
    result = client.run_task("分析这份 CSV 并给出结论", session_id="my-session")
    print(result["answer"])
"""
from __future__ import annotations

from typing import Any

DEFAULT_BASE_URL = "http://127.0.0.1:18755"


class EntelechyClient:
    """Thin synchronous client over the local Entelechy HTTP API."""

    def __init__(
        self,
        base_url: str = DEFAULT_BASE_URL,
        *,
        client: Any | None = None,
        timeout: float = 120.0,
    ) -> None:
        self.base_url = str(base_url).rstrip("/")
        self._client = client
        self.timeout = float(timeout)

    def _request(self, method: str, path: str, **kwargs: Any) -> Any:
        if self._client is not None:
            response = self._client.request(method, path, **kwargs)
            response.raise_for_status()
            return response.json()
        try:
            import httpx
        except ImportError as exc:  # pragma: no cover
            raise RuntimeError("httpx is required for EntelechyClient") from exc
        with httpx.Client(base_url=self.base_url, timeout=self.timeout) as client:
            response = client.request(method, path, **kwargs)
            response.raise_for_status()
            return response.json()

    def health(self) -> dict[str, Any]:
        return self._request("GET", "/health")

    def version(self) -> dict[str, Any]:
        return self._request("GET", "/version")

    def run_task(
        self,
        task: str,
        *,
        session_id: str | None = None,
        folder: str | None = None,
        auto_confirm: bool = False,
        file_ids: list[str] | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {"task": task, "auto_confirm": bool(auto_confirm)}
        if session_id:
            payload["session_id"] = session_id
        if folder:
            payload["folder"] = folder
        if file_ids:
            payload["file_ids"] = list(file_ids)
        return self._request("POST", "/task", json=payload)

    def chat(self, message: str, *, session_id: str | None = None, folder: str | None = None) -> dict[str, Any]:
        payload: dict[str, Any] = {"message": message, "stream": False}
        if session_id:
            payload["session_id"] = session_id
        if folder:
            payload["folder"] = folder
        return self._request("POST", "/chat", json=payload)

    def inspector(self, run_id: str, *, include_messages: bool = True) -> dict[str, Any]:
        params = {"include_messages": "true" if include_messages else "false"}
        return self._request("GET", f"/runs/{run_id}/inspector", params=params)

    def scorecards(self) -> dict[str, Any]:
        return self._request("GET", "/benchmarks/scorecards")
