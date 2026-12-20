from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import AutomationLog


def record_audit_log(
    db: Session,
    *,
    action: str,
    status: str,
    customer_id: int | None = None,
    tool_name: str | None = None,
    details: str | None = None,
) -> AutomationLog:
    log_entry = AutomationLog(
        customer_id=customer_id,
        action=action,
        tool_name=tool_name,
        status=status,
        details=details,
    )
    db.add(log_entry)
    db.commit()
    db.refresh(log_entry)
    return log_entry


def list_audit_logs(
    db: Session,
    *,
    offset: int = 0,
    limit: int = 100,
) -> list[AutomationLog]:
    statement = (
        select(AutomationLog)
        .order_by(AutomationLog.log_id.desc())
        .offset(offset)
        .limit(limit)
    )
    return list(db.scalars(statement).all())
