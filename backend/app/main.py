from collections.abc import Callable
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.orm import Session

from app.core.auth_router import router as auth_router
from app.core.config import get_settings
from app.core.database import Base, SessionLocal, engine
from app.governance.router import router as governance_router
from app.mcp_server.server import BearerTokenMcpMiddleware, create_dbt_mcp_server
from app.mcp_server.token_router import router as mcp_token_router
from app.metadata_catalog.router import router as dbt_router
from app.models import entities  # noqa: F401
from app.portal.router import router as portal_router
from app.superset_bridge.router import router as superset_router


def create_app(
    *,
    session_factory: Callable[[], Session] = SessionLocal,
    init_db: bool = True,
) -> FastAPI:
    settings = get_settings()
    mcp_server = create_dbt_mcp_server(session_factory=session_factory)
    mcp_http_app = mcp_server.http_app(path="/")

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if init_db:
            Base.metadata.create_all(bind=engine)
        async with mcp_http_app.lifespan(app):
            yield

    app = FastAPI(
        title=settings.app_name,
        version="0.2.0",
        lifespan=lifespan,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.include_router(auth_router)
    app.include_router(dbt_router)
    app.include_router(superset_router)
    app.include_router(governance_router)
    app.include_router(portal_router)
    app.include_router(mcp_token_router)

    # Mount remote Streamable HTTP dbt MCP Server with per-user Bearer auth
    app.mount("/mcp", BearerTokenMcpMiddleware(mcp_http_app, session_factory=session_factory))

    @app.get("/api/v1/health", tags=["system"])
    def health():
        return {"status": "ok", "service": "octopus-backend", "version": "0.3.0"}

    return app


app = create_app()
