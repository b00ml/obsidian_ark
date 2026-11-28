"""The deterministic contract snapshot export: one JSON file, both consumers' truth.

`python -m uv run --all-packages python -m ark_agent.contract_snapshot` rewrites
`packages/ark-agent/contract.schema.json` — the merged snapshot the backend pytest suite
byte-compares against a live export (a changed field without a re-export fails the test)
and the frontend Vitest contract gate reads (spec 3a 接缝一).

The export is offline and side-effect free: no API key, no vault state, no network. The
OpenAPI half comes from a FastAPI app built over the /v1 router with a stub config —
route registration is pure, and no endpoint body ever runs. Everything is dumped with
sorted keys, fixed indent and a trailing newline, so the bytes depend on nothing but the
contract itself: no timestamps, no package versions, no environment.
"""

from __future__ import annotations

import json
from pathlib import Path

from fastapi import FastAPI

from ark_agent.contracts import ARK_EVENT_MODELS
from ark_agent.v1 import create_router

#: Where the committed snapshot lives: the ark-agent package root, next to pyproject.
SNAPSHOT_PATH = Path(__file__).resolve().parents[2] / "contract.schema.json"

#: Fixed identity for the exported OpenAPI: the installed FastAPI's own version string
#: must not leak into the snapshot, or a dependency bump would churn the committed file.
_OPENAPI_TITLE = "Ark Agent /v1"
_OPENAPI_VERSION = "1.0.0"


def _export_config():
    """A config good enough to register the routes, without touching a vault."""
    from ark_core.config import Config

    return Config(vault=Path("."), readonly=(), host="127.0.0.1", port=0)


def build_openapi() -> dict:
    """The /v1 REST OpenAPI: every route's bound request and response models."""
    app = FastAPI(title=_OPENAPI_TITLE, version=_OPENAPI_VERSION)
    app.include_router(create_router(_export_config(), None, None))
    return app.openapi()


def sse_event_schemas() -> dict[str, dict]:
    """The ten `ark.*` SSE event payload schemas, keyed by event type."""
    return {name: model.model_json_schema() for name, model in ARK_EVENT_MODELS.items()}


def build_snapshot() -> dict:
    """The whole contract: REST OpenAPI plus the `ark.*` SSE event schemas."""
    return {"openapi": build_openapi(), "sse_events": sse_event_schemas()}


def snapshot_json() -> str:
    """The snapshot's exact bytes-as-text: sorted keys, stable indent, one trailing newline."""
    return json.dumps(build_snapshot(), ensure_ascii=False, sort_keys=True, indent=2) + "\n"


def write_snapshot(path: Path | None = None) -> Path:
    """Re-export the committed snapshot. Returns the file it wrote."""
    target = path or SNAPSHOT_PATH
    target.write_text(snapshot_json(), encoding="utf-8", newline="\n")
    return target


if __name__ == "__main__":
    print(write_snapshot())
