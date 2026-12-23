"""Optional username and password for the whole site (HTTP Basic), for opening AI Trader from a phone.

Turned on only when AI_TRADER_PASSWORD is set (AI_TRADER_USER defaults to "trader"). The browser asks
for them once and then remembers them. /health stays open for the Docker health check, and the PAPER
API keeps its own OIDC Bearer tokens: a request to /api/paper/* with a Bearer token is left to that
check, which fails closed.
"""
from __future__ import annotations

import base64
import binascii
import hmac

OPEN_PATHS = ("/health",)
REALM = 'Basic realm="AI Trader", charset="UTF-8"'


class SitePasswordMiddleware:
    def __init__(self, app, *, username: str, password: str):
        if len(password) < 8:
            raise ValueError("AI_TRADER_PASSWORD debe tener al menos 8 caracteres")
        self.app = app
        self._expected = f"{username}:{password}".encode("utf-8")

    def _allowed(self, scope) -> bool:
        path = scope.get("path", "")
        if path in OPEN_PATHS:
            return True
        header = dict(scope.get("headers") or []).get(b"authorization", b"")
        scheme, _, value = header.partition(b" ")
        if scheme.lower() == b"bearer" and path.startswith("/api/paper/"):
            return True
        if scheme.lower() != b"basic":
            return False
        try:
            given = base64.b64decode(value.strip(), validate=True)
        except (binascii.Error, ValueError):
            return False
        return hmac.compare_digest(given, self._expected)

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or self._allowed(scope):
            await self.app(scope, receive, send)
            return
        body = "Hace falta usuario y contraseña de AI Trader.".encode("utf-8")
        await send({"type": "http.response.start", "status": 401, "headers": [
            (b"www-authenticate", REALM.encode()), (b"content-type", b"text/plain; charset=utf-8"),
            (b"content-length", str(len(body)).encode()), (b"cache-control", b"no-store"),
        ]})
        await send({"type": "http.response.body", "body": body})
