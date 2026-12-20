from fastapi import Depends, HTTPException, status
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.security import InvalidAccessToken, decode_access_token
from app.database import get_db
from app.models import Customer, CustomerCredential, CustomerRole


oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/v1/auth/token")


def _unauthorized() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid or expired authentication token.",
        headers={"WWW-Authenticate": "Bearer"},
    )


def _get_role(db: Session, customer_id: int) -> CustomerRole | None:
    statement = select(CustomerCredential.role).where(
        CustomerCredential.customer_id == customer_id
    )
    return db.scalar(statement)


def get_current_customer(
    token: str = Depends(oauth2_scheme),
    db: Session = Depends(get_db),
) -> Customer:
    try:
        subject = decode_access_token(token).get("sub")
        if not isinstance(subject, str):
            raise InvalidAccessToken
        customer_id = int(subject)
    except (InvalidAccessToken, ValueError):
        raise _unauthorized() from None

    customer = db.get(Customer, customer_id)
    if customer is None or _get_role(db, customer_id) is None:
        raise _unauthorized()
    return customer


def get_current_customer_user(
    current_customer: Customer = Depends(get_current_customer),
    db: Session = Depends(get_db),
) -> Customer:
    if _get_role(db, current_customer.id) != CustomerRole.CUSTOMER:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Customer access is required.",
        )
    return current_customer


def get_current_staff(
    current_customer: Customer = Depends(get_current_customer),
    db: Session = Depends(get_db),
) -> Customer:
    if _get_role(db, current_customer.id) not in {
        CustomerRole.AGENT,
        CustomerRole.ADMIN,
    }:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Staff access is required.",
        )
    return current_customer


def get_current_admin(
    current_customer: Customer = Depends(get_current_customer),
    db: Session = Depends(get_db),
) -> Customer:
    if _get_role(db, current_customer.id) != CustomerRole.ADMIN:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Administrator access is required.",
        )
    return current_customer
