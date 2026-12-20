import json
import logging
import traceback
from contextvars import ContextVar
from datetime import datetime, timezone
from logging.config import dictConfig


request_id_context: ContextVar[str] = ContextVar("request_id", default="system")

_SAFE_EXTRA_FIELDS = (
    "action_taken",
    "conversation_id",
    "customer_id",
    "database",
    "duration_ms",
    "error_count",
    "error_type",
    "escalation_id",
    "escalation_status",
    "intent",
    "knowledge_sources",
    "method",
    "operation",
    "path",
    "payment_status",
    "priority",
    "provider",
    "status",
    "status_code",
    "ticket_id",
    "tool_names",
)


class RequestContextFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        if not hasattr(record, "request_id"):
            setattr(record, "request_id", request_id_context.get())
        return True


class JSONFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        log_data: dict[str, object] = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "request_id": getattr(record, "request_id", "system"),
        }
        for field in _SAFE_EXTRA_FIELDS:
            value = getattr(record, field, None)
            if value is not None:
                log_data[field] = value
        if record.exc_info:
            exception_type, _, traceback_object = record.exc_info
            if exception_type is not None:
                log_data["exception_type"] = exception_type.__name__
            if traceback_object is not None:
                log_data["stack_trace"] = traceback.format_tb(traceback_object)
        return json.dumps(log_data, ensure_ascii=False, default=str)


def configure_logging() -> None:
    dictConfig(
        {
            "version": 1,
            "disable_existing_loggers": False,
            "filters": {
                "request_context": {"()": RequestContextFilter},
            },
            "formatters": {
                "json": {"()": JSONFormatter},
            },
            "handlers": {
                "console": {
                    "class": "logging.StreamHandler",
                    "stream": "ext://sys.stdout",
                    "filters": ["request_context"],
                    "formatter": "json",
                },
            },
            "root": {
                "level": "INFO",
                "handlers": ["console"],
            },
        }
    )
