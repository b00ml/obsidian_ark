"""Connection security: Bearer token on every request, Host / Origin allow-list.

The allow-list is enforced by the MCP SDK's own transport security (we hand it explicit
settings, so its localhost-only defaults never apply). Only the token check is ours.

Credential redaction also lives here: both host layers (Core's own responses and the
agent's logs and traces) must never echo a key that the environment holds.
"""

import hmac
import os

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


SENSITIVE_ENV_PARTS = ("KEY", "TOKEN", "SECRET", "PASSWORD", "AUTH", "CREDENTIAL", "API")
DROPPED_KEYS = ("authorization", "cookie", "set-cookie", "x-api-key")


def collect_env_credentials() -> dict[str, str]:
    """Collect credential values from environment variables.

    Returns dict mapping value -> env var name, for redaction. Read per call: the vault
    `.env` is loaded into the environment after the process started.
    """
    credentials: dict[str, str] = {}
    for key, value in os.environ.items():
        # Check if env var name suggests it contains a credential
        if any(pattern in key.upper() for pattern in SENSITIVE_ENV_PARTS):
            if value and len(value) > 4:  # Skip empty or trivial values
                credentials[value] = key
    return credentials


def redact(value):
    """Redact credentials from a value (recursively for dicts/lists).

    A credential value found inside a string is replaced by `$ENV_NAME`; authorization
    headers are dropped entirely, never echoed.
    """
    if isinstance(value, dict):
        result = {}
        for k, v in value.items():
            # Skip Authorization headers entirely
            if str(k).lower() in DROPPED_KEYS:
                continue
            result[k] = redact(v)
        return result
    elif isinstance(value, list):
        return [redact(item) for item in value]
    elif isinstance(value, str):
        # Replace credential values with env var placeholders
        redacted = value
        for cred_value, env_name in collect_env_credentials().items():
            if cred_value in redacted:
                redacted = redacted.replace(cred_value, f"${env_name}")
        return redacted
    else:
        return value


#: One failure's detail line never exceeds this many characters, in any host layer.
DETAIL_CAP = 300


def redacted_detail(exc: BaseException) -> str:
    """The redacted, capped one-line story of a failure.

    Shared by every layer that names a failed model call for a human — the connectivity
    probe's verdicts and the failover chain's switch records — so both either keep a
    credential out of the message or neither does, and neither scrolls forever.
    """
    return redact(f"{type(exc).__name__}: {exc}")[:DETAIL_CAP]
