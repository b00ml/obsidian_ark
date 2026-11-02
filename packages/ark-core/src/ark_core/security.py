"""Connection security: Bearer token on every request, Host / Origin allow-list.

The allow-list is enforced by the MCP SDK's own transport security (we hand it explicit
settings, so its localhost-only defaults never apply). Only the token check is ours.
"""

import hmac

from mcp.server.transport_security import TransportSecuritySettings
from starlette.responses import PlainTextResponse
from starlette.types import ASGIApp, Receive, Scope, Send

DEFAULT_HOSTS = ("localhost", "127.0.0.1")
OBSIDIAN_ORIGIN = "app://obsidian.md"


def transport_security(extra_hosts: tuple[str, ...]) -> TransportSecuritySettings:
    hosts = [*DEFAULT_HOSTS, *extra_hosts]
    return TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=[h for name in hosts for h in (name, f"{name}:*")],
        allowed_origins=[
            o for name in hosts for scheme in ("http", "https") for o in (f"{scheme}://{name}", f"{scheme}://{name}:*")
        ]
        + [OBSIDIAN_ORIGIN],
    )


class BearerAuthMiddleware:
    def __init__(self, app: ASGIApp, token: str):
        self.app = app
        self.token = token.encode()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and not self._authorized(scope):
            response = PlainTextResponse("Unauthorized", status_code=401, headers={"WWW-Authenticate": "Bearer"})
            return await response(scope, receive, send)
        await self.app(scope, receive, send)

    def _authorized(self, scope: Scope) -> bool:
        for name, value in scope["headers"]:
            if name == b"authorization":
                scheme, _, credential = value.partition(b" ")
                return scheme.lower() == b"bearer" and hmac.compare_digest(credential, self.token)
        return False
