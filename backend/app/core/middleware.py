import time
import uuid

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.config import settings
from app.core.logging import get_logger

logger = get_logger(__name__)


class RequestIDMiddleware:
    """Pure ASGI middleware assigning a unique UUID4 X-Request-ID header."""

    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request_id = str(uuid.uuid4())
        scope.setdefault("state", {})["request_id"] = request_id

        async def send_wrapper(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers["X-Request-ID"] = request_id
            await send(message)

        await self.app(scope, receive, send_wrapper)


class RequestLoggingMiddleware:
    """Pure ASGI middleware recording X-Process-Time and audit logs."""

    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        start_time = time.time()
        request_id = scope.get("state", {}).get("request_id", "N/A")
        method = scope.get("method", "")
        path = scope.get("path", "")

        logger.info(f"[{request_id}] Started {method} {path}")

        async def send_wrapper(message: Message) -> None:
            if message["type"] == "http.response.start":
                process_time = time.time() - start_time
                headers = MutableHeaders(scope=message)
                headers["X-Process-Time"] = str(process_time)
                logger.info(
                    f"[{request_id}] Finished {method} {path} "
                    f"Status: {message.get('status')} "
                    f"Duration: {process_time:.4f}s"
                )
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        except Exception as e:
            process_time = time.time() - start_time
            logger.error(
                f"[{request_id}] Failed {method} {path} "
                f"Duration: {process_time:.4f}s - Error: {e!s}",
                exc_info=True,
            )
            raise


def register_middlewares(app: FastAPI):
    """Register all middlewares on the FastAPI application.

    Middleware execution order is bottom-to-top (last added runs first),
    so CORSMiddleware is added last to run outermost and ensure that all
    responses (including 4xx/5xx error responses) always have proper CORS headers.
    """
    # GZip response compression middleware (reduces payload transfer latency)
    app.add_middleware(GZipMiddleware, minimum_size=500)

    # Audit & Process time logging middleware
    app.add_middleware(RequestLoggingMiddleware)

    # Request ID middleware (assigns request ID before logging)
    app.add_middleware(RequestIDMiddleware)

    # CORS Middleware (outermost, added last to wrap all responses)
    origins = [str(origin) for origin in settings.BACKEND_CORS_ORIGINS]
    app.add_middleware(
        CORSMiddleware,
        allow_origins=origins,
        allow_origin_regex=r"^https?://.*",
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
