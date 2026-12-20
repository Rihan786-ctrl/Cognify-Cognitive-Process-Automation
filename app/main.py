import logging
import time
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from uuid import uuid4

from fastapi import FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import sessionmaker
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.base import RequestResponseEndpoint

from app.api.auth_routes import router as auth_router
from app.core.config import get_auth_settings
from app.core.exception_handlers import (
    cognify_exception_handler,
    database_exception_handler,
    general_exception_handler,
    http_exception_handler,
    validation_exception_handler,
)
from app.core.exceptions import CognifyException
from app.core.logging_config import configure_logging, request_id_context
from app.api.routes import router
from app.database import DATABASE_URL, create_database_engine


configure_logging()
logger = logging.getLogger("app")


def create_app(database_url: str = DATABASE_URL) -> FastAPI:
    engine = create_database_engine(database_url)
    session_factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncGenerator[None, None]:
        get_auth_settings()
        yield
        engine.dispose()

    application = FastAPI(
        title="Cognify Support API",
        description="Local-first customer, payment, ticket, and conversation APIs.",
        version="0.1.0",
        lifespan=lifespan,
    )
    application.state.session_factory = session_factory
    application.state.engine = engine
    application.include_router(router, prefix="/api/v1")
    application.include_router(auth_router, prefix="/api/v1")
    application.add_exception_handler(
        CognifyException,
        cognify_exception_handler,
    )
    application.add_exception_handler(
        RequestValidationError,
        validation_exception_handler,
    )
    application.add_exception_handler(
        StarletteHTTPException,
        http_exception_handler,
    )
    application.add_exception_handler(
        SQLAlchemyError,
        database_exception_handler,
    )
    application.add_exception_handler(
        Exception,
        general_exception_handler,
    )

    @application.middleware("http")
    async def request_logging_middleware(
        request: Request,
        call_next: RequestResponseEndpoint,
    ) -> Response:
        request_id = str(uuid4())
        request.state.request_id = request_id
        token = request_id_context.set(request_id)
        started_at = time.perf_counter()
        logger.info(
            "Incoming request",
            extra={"method": request.method, "path": request.url.path},
        )
        try:
            response = await call_next(request)
        except Exception as error:
            request.state.exception_logged = True
            logger.exception(
                "Unhandled request exception",
                extra={
                    "error_type": type(error).__name__,
                    "method": request.method,
                    "path": request.url.path,
                },
            )
            raise
        else:
            response.headers["X-Request-ID"] = request_id
            logger.info(
                "Request completed",
                extra={
                    "duration_ms": round((time.perf_counter() - started_at) * 1000, 2),
                    "method": request.method,
                    "path": request.url.path,
                    "status_code": response.status_code,
                },
            )
            return response
        finally:
            request_id_context.reset(token)

    return application


app = create_app()
