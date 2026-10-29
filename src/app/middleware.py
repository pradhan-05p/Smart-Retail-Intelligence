"""
ASGI middleware enforcing request-body size limits.

The limit depends on the route: the streaming CSV upload endpoint accepts up to
``MAX_UPLOAD_BYTES``, the stateless profiling uploads up to 64 MB, and every other
request (JSON bodies) up to ``MAX_REQUEST_BODY_BYTES``. Bodies are counted while
streaming, so chunked requests without Content-Length are limited too.
"""

from __future__ import annotations

import json
from typing import Iterable, Tuple

from src.ingestion.errors import UploadTooLarge


class RequestBodyTooLarge(UploadTooLarge):
    pass


class BodySizeLimitMiddleware:
    def __init__(self, app, default_limit: int, route_limits: Iterable[Tuple[str, int]]) -> None:
        self.app = app
        self.default_limit = int(default_limit)
        self.route_limits = list(route_limits)

    def _limit_for(self, path: str) -> int:
        for prefix, limit in self.route_limits:
            if path == prefix or path.startswith(prefix):
                return int(limit)
        return self.default_limit

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return
        limit = self._limit_for(scope.get("path", ""))
        for name, value in scope.get("headers") or []:
            if name == b"content-length":
                try:
                    declared = int(value)
                except ValueError:
                    await self._reject(send, 400, "Invalid Content-Length header.", "invalid_request")
                    return
                if declared > limit:
                    await self._reject(send, 413, self._message(limit), "upload_too_large")
                    return
                break

        received = 0
        started = False

        async def limited_receive():
            nonlocal received
            message = await receive()
            if message.get("type") == "http.request":
                received += len(message.get("body", b""))
                if received > limit:
                    raise RequestBodyTooLarge(self._message(limit))
            return message

        async def tracking_send(message):
            nonlocal started
            if message.get("type") == "http.response.start":
                started = True
            await send(message)

        try:
            await self.app(scope, limited_receive, tracking_send)
        except RequestBodyTooLarge as exc:
            if not started:
                await self._reject(send, 413, exc.message, "upload_too_large")

    @staticmethod
    def _message(limit: int) -> str:
        if limit >= 1024 * 1024:
            return f"Request body exceeds the {limit // (1024 * 1024)} MB limit for this endpoint."
        return f"Request body exceeds the {max(limit // 1024, 1)} KB limit for this endpoint."

    @staticmethod
    async def _reject(send, status: int, detail: str, code: str) -> None:
        body = json.dumps({"detail": detail, "code": code}).encode("utf-8")
        await send({
            "type": "http.response.start",
            "status": status,
            "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())],
        })
        await send({"type": "http.response.body", "body": body})


class OriginCheckMiddleware:
    """Reject state-changing requests sent by a page on another origin (CSRF).

    CORS does not stop "simple" cross-site POSTs (form or text/plain bodies), so a
    non-GET/HEAD/OPTIONS request that carries an Origin header must come from the app's
    own host or an allowed origin. Requests without Origin (curl, scripts, tests) pass.
    """

    SAFE = {"GET", "HEAD", "OPTIONS"}

    def __init__(self, app, allowed_origins: Iterable[str]) -> None:
        self.app = app
        self.allowed = {o.rstrip("/").lower() for o in allowed_origins}

    async def __call__(self, scope, receive, send):
        if scope.get("type") == "http" and scope.get("method", "GET") not in self.SAFE:
            headers = dict(scope.get("headers") or [])
            origin = headers.get(b"origin", b"").decode("latin-1").rstrip("/").lower()
            host = headers.get(b"host", b"").decode("latin-1").lower()
            if origin and origin.split("://", 1)[-1] != host and origin not in self.allowed:
                await BodySizeLimitMiddleware._reject(send, 403, "Cross-origin request rejected.", "forbidden_origin")
                return
        await self.app(scope, receive, send)
