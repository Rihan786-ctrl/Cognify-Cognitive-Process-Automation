import logging

from fastapi import Request, status
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import DBAPIError, SQLAlchemyError
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.core.exceptions import (
    CognifyException,
    ResourceNotFoundError,
    ServiceUnavailableError,
)


logger = logging.getLogger(__name__)


def _request_headers(request: Request) -> dict[str, str]:
    request_id = getattr(request.state, "request_id", None)
    if request_id is None:
        return {}
    return {"X-Request-ID": request_id}


async def cognify_exception_handler(
    request: Request,
    error: CognifyException,
) -> JSONResponse:
    logger.warning(
        "Application exception",
        extra={"error_type": type(error).__name__},
    )
    if isinstance(error, ServiceUnavailableError):
        status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        detail = "A required service is temporarily unavailable."
    elif isinstance(error, ResourceNotFoundError):
        status_code = status.HTTP_404_NOT_FOUND
        detail = "The requested resource was not found."
    else:
        status_code = status.HTTP_500_INTERNAL_SERVER_ERROR
        detail = "An unexpected error occurred."
    return JSONResponse(
        status_code=status_code,
        content={"detail": detail},
        headers=_request_headers(request),
    )


async def validation_exception_handler(
    request: Request,
    error: RequestValidationError,
) -> JSONResponse:
    details = [
        {
            "loc": item.get("loc", ()),
            "msg": item.get("msg", "Invalid value."),
            "type": item.get("type", "value_error"),
        }
        for item in error.errors()
    ]
    logger.info(
        "Request validation failed",
        extra={
            "path": request.url.path,
            "status_code": status.HTTP_422_UNPROCESSABLE_CONTENT,
            "error_count": len(details),
        },
    )
    return JSONResponse(
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        content={"detail": jsonable_encoder(details)},
        headers=_request_headers(request),
    )


async def http_exception_handler(
    request: Request,
    error: StarletteHTTPException,
) -> JSONResponse:
    logger.info(
        "HTTP request rejected",
        extra={
            "path": request.url.path,
            "status_code": error.status_code,
        },
    )
    headers = dict(error.headers or {})
    headers.update(_request_headers(request))
    return JSONResponse(
        status_code=error.status_code,
        content={"detail": jsonable_encoder(error.detail)},
        headers=headers,
    )


async def database_exception_handler(
    request: Request,
    error: SQLAlchemyError,
) -> JSONResponse:
    unavailable = isinstance(error, DBAPIError) and error.connection_invalidated
    status_code = (
        status.HTTP_503_SERVICE_UNAVAILABLE
        if unavailable
        else status.HTTP_500_INTERNAL_SERVER_ERROR
    )
    detail = (
        "The database is temporarily unavailable."
        if unavailable
        else "A database operation failed."
    )
    logger.error(
        "Database operation failed",
        extra={"error_type": type(error).__name__},
    )
    return JSONResponse(
        status_code=status_code,
        content={"detail": detail},
        headers=_request_headers(request),
    )


async def general_exception_handler(
    request: Request,
    error: Exception,
) -> JSONResponse:
    if not getattr(request.state, "exception_logged", False):
        logger.error(
            "Unhandled application exception",
            extra={
                "error_type": type(error).__name__,
                "request_id": getattr(request.state, "request_id", "system"),
            },
        )
    return JSONResponse(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        content={"detail": "An unexpected error occurred."},
        headers=_request_headers(request),
    )
