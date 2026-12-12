"""The web server: a small JSON API plus the built frontend.

It runs no visitor input. The only commands it executes are the ones written
in demos.py, once, when the recordings are made. "Prøv reglerne" asks the
policy for a verdict and never runs the command.
"""

from __future__ import annotations

import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator

from ..sandbox.policy import Mode, Policy
from ..tools import default_tools
from .code import REFS, excerpt
from .store import Store

# The folder the playground pretends to be in. It need not exist.
PLAYGROUND = Path("/projekt")
TOOLS = {t.name: t for t in default_tools()}


class Check(BaseModel):
    tool: Literal["bash", "read_file", "edit_file"]
    value: str = Field(min_length=1, max_length=300)
    mode: Mode

    @field_validator("value")
    @classmethod
    def clean(cls, v: str) -> str:
        v = v.strip()
        if not v or "\x00" in v:
            raise ValueError("must contain text")
        return v


def create_app(database: Path | str, dist: Path | None = None, python: str = "python", demo_dir: Path | None = None) -> FastAPI:
    store = Store(database)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        store.open()
        store.seed(demo_dir, python)
        yield

    app = FastAPI(title="forge", docs_url="/api/docs", openapi_url="/api/openapi.json", redoc_url=None,
                  lifespan=lifespan)

    @app.middleware("http")
    async def headers(request, call_next):
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        if not request.url.path.startswith("/api/"):
            response.headers["Content-Security-Policy"] = "default-src 'self'; img-src 'self' data:; frame-ancestors 'none'"
        return response

    @app.get("/api/health")
    def health():
        store.ping()
        return {"status": "ok"}

    @app.get("/api/demos")
    def demos():
        return store.demos()

    @app.get("/api/demos/{demo_id}")
    def demo(demo_id: str):
        found = store.demo(demo_id)
        if found is None:
            raise HTTPException(404, "unknown demo")
        return found

    @app.get("/api/code/{ref}")
    def code(ref: str):
        if ref not in REFS:
            raise HTTPException(404, "unknown code reference")
        return excerpt(ref)

    @app.get("/api/policy/checks")
    def checks():
        return store.checks()

    @app.post("/api/policy/checks", status_code=201)
    def check(body: Check):
        args = {"command": body.value} if body.tool == "bash" else {"path": body.value}
        verdict = Policy(mode=body.mode).evaluate(TOOLS[body.tool], args, PLAYGROUND)
        return store.add_check(body.tool, body.value, body.mode.value, verdict.action, verdict.reason)

    @app.delete("/api/policy/checks", status_code=204)
    def clear_checks():
        store.clear_checks()
        return Response(status_code=204)

    if dist and Path(dist).is_dir():
        app.mount("/", StaticFiles(directory=dist, html=True), name="frontend")
    return app


def from_env() -> FastAPI:
    """uvicorn --factory forge.web.app:from_env"""
    dist = os.environ.get("FORGE_WEB_DIST")
    return create_app(os.environ.get("FORGE_DB", "data/forge.db"), Path(dist) if dist else None)
