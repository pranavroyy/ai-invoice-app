from contextlib import asynccontextmanager
import logging

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError

from app.api.health import router as health_router
from app.api.invoices import router as invoices_router
from app.core.config import get_settings
from app.db.session import ensure_database_ready

logger = logging.getLogger(__name__)


@asynccontextmanager
async def _lifespan(application: FastAPI):
    override = application.dependency_overrides.get(get_settings)
    settings = override() if override is not None else get_settings()
    ensure_database_ready(settings.resolved_database_url)
    yield


def create_app() -> FastAPI:
    """Create and configure the FastAPI application instance."""
    settings = get_settings()

    application = FastAPI(
        title=settings.app_name,
        debug=settings.debug,
        lifespan=_lifespan,
    )

    @application.exception_handler(SQLAlchemyError)
    async def _sqlalchemy_exception_handler(
        _request: Request,
        exc: SQLAlchemyError,
    ) -> JSONResponse:
        logger.exception("Database operation failed: %s", type(exc).__name__)
        return JSONResponse(
            status_code=500,
            content={"detail": "A database error occurred while processing your request."},
        )

    application.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_origin_regex=r"^https://ai-invoice-f69f(-[a-z0-9-]+)?\.vercel\.app$",
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    application.include_router(health_router)
    application.include_router(invoices_router)
    return application


app = create_app()
