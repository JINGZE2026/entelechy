"""`python -m entelechy.proxy` 启动入口。"""

from __future__ import annotations

import uvicorn

from .server import create_proxy_app
from .settings import load_settings


def main() -> None:
    settings = load_settings()
    uvicorn.run(
        create_proxy_app(settings),
        host=settings.host,
        port=settings.port,
        log_level="info",
    )


if __name__ == "__main__":
    main()
