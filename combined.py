"""Add the JS sub-application without changing upstream routes or source."""
from contextlib import asynccontextmanager

from fastapi import FastAPI

from companion import app as js_app
from main import app as upstream_app


def combine(upstream: FastAPI, javascript: FastAPI) -> FastAPI:
    upstream_lifespan = upstream.router.lifespan_context

    @asynccontextmanager
    async def lifespan(app):
        # Mounted ASGI apps do not receive lifespan events automatically.
        async with upstream_lifespan(app):
            async with javascript.router.lifespan_context(javascript):
                yield

    upstream.router.lifespan_context = lifespan
    upstream.mount("/js", javascript)
    return upstream


app = combine(upstream_app, js_app)
