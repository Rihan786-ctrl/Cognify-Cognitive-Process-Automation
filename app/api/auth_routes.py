from uuid import uuid4
from secrets import token_urlsafe

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import get_auth_settings
from app.core.dependencies import get_current_customer
from app.core.security import create_access_token, hash_password, verify_password
from app.database import get_db
from app.models import Customer, CustomerCredential, CustomerRole
from app.schemas import AuthProfile, RegisterRequest, RegisterResponse, TokenResponse


router = APIRouter(tags=["Authentication"])
_DUMMY_PASSWORD_HASH = hash_password(token_urlsafe(32))


@router.post(
    "/auth/register",
    response_model=RegisterResponse,
    status_code=status.HTTP_201_CREATED,
)
def register_customer(
    request: RegisterRequest,
    db: Session = Depends(get_db),
) -> RegisterResponse:
    email = request.email.strip().casefold()
    existing_customer_id = db.scalar(
        select(Customer.id).where(func.lower(Customer.email) == email)
    )
    if existing_customer_id is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this email already exists.",
        )

    customer = Customer(
        customer_number=f"CUS-{uuid4().hex[:16].upper()}",
        name=request.name.strip(),
        email=email,
    )
    db.add(customer)
    try:
        db.flush()
        db.add(
            CustomerCredential(
                customer_id=customer.id,
                password_hash=hash_password(request.password),
                role=CustomerRole.CUSTOMER,
            )
        )
        db.commit()
    except IntegrityError as error:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this email already exists.",
        ) from error

    db.refresh(customer)
    return RegisterResponse(
        customer_id=customer.id,
        name=customer.name,
        email=customer.email,
        message="Registration successful.",
    )


@router.post("/auth/token", response_model=TokenResponse)
def issue_access_token(
    form_data: OAuth2PasswordRequestForm = Depends(),
    db: Session = Depends(get_db),
) -> TokenResponse:
    email = form_data.username.strip().casefold()
    customer = db.scalar(
        select(Customer).where(func.lower(Customer.email) == email)
    )
    credential = (
        db.scalar(
            select(CustomerCredential).where(
                CustomerCredential.customer_id == customer.id
            )
        )
        if customer is not None
        else None
    )
    password_hash = (
        credential.password_hash
        if credential is not None
        else _DUMMY_PASSWORD_HASH
    )
    password_is_valid = verify_password(form_data.password, password_hash)
    if customer is None or credential is None or not password_is_valid:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect email or password.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    settings = get_auth_settings()
    return TokenResponse(
        access_token=create_access_token(customer.id),
        expires_in=settings.access_token_expire_minutes * 60,
    )


@router.get("/auth/me", response_model=AuthProfile)
def get_my_profile(
    current_customer: Customer = Depends(get_current_customer),
) -> AuthProfile:
    return AuthProfile(
        customer_id=current_customer.id,
        name=current_customer.name,
        email=current_customer.email,
    )
