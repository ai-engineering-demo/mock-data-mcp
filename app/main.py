"""One ASGI app serving REST + MCP (SPEC 3.1, 3.4 main.py).

Composition verified in stage 2 (verified_facts B.1): FastAPI lifespan enters the MCP session
manager (a mounted app's lifespan never runs), REST routes are registered first, and the MCP
Streamable HTTP app is mounted at "/" so its endpoint stays at /mcp.

Run: .venv/bin/python -m app.main
"""

import contextlib
import logging
import sys
from collections.abc import AsyncGenerator

import uvicorn
from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError

from app import db, rest
from app.config import settings
from app.mcp_server import create_mcp_server

# Inside the container; compose publishes the port on 127.0.0.1 only (G2).
LISTEN_HOST = "0.0.0.0"
LOG_FORMAT = "%(asctime)s %(levelname)s %(name)s %(message)s"


def create_app() -> FastAPI:
    """Build the combined app; each call creates its own MCP server instance."""
    mcp_server = create_mcp_server()
    # Keep the default DNS-rebinding guard: no custom transport_security (SPEC 3.4).
    mcp_app = mcp_server.streamable_http_app()

    @contextlib.asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncGenerator[None]:
        db.get_connection()  # pin the database once at startup; a load error stops the start
        async with mcp_server.session_manager.run():
            yield

    app = FastAPI(title="Mock Data Platform", lifespan=lifespan)
    app.add_exception_handler(RequestValidationError, rest.request_validation_error)
    app.add_middleware(rest.RequestStartMiddleware)
    app.include_router(rest.router)
    app.mount("/", mcp_app)
    return app


app = create_app()


def main() -> None:
    # force=True: MCPServer.__init__ already called basicConfig (INFO, stderr) at import time,
    # so a plain basicConfig here would be ignored (verified_facts A.3).
    logging.basicConfig(level=settings.log_level, stream=sys.stdout, format=LOG_FORMAT, force=True)
    uvicorn.run(app, host=LISTEN_HOST, port=settings.mock_port, log_level=settings.log_level.lower())


if __name__ == "__main__":
    main()
