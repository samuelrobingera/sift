"""
Auth Routes
-----------
POST /auth/login    — Email + password → JWT
GET  /auth/me       — Current tenant profile
"""

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, EmailStr
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.models.tenant import Tenant
from app.services.auth import create_access_token, get_current_tenant, verify_password

router = APIRouter()


class LoginRequest(BaseModel):
    email: EmailStr
    password: str


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"


@router.post("/login", response_model=TokenResponse)
async def login(body: LoginRequest, db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(Tenant).where(Tenant.email == body.email))
    tenant = result.scalar_one_or_none()

    if not tenant or not verify_password(body.password, tenant.hashed_password):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect email or password",
        )

    token = create_access_token(tenant.id)
    return TokenResponse(access_token=token)


@router.get("/me")
async def me(tenant: Tenant = Depends(get_current_tenant)):
    return {
        "id":                  tenant.id,
        "name":                tenant.name,
        "email":               tenant.email,
        "subscription_status": tenant.subscription_status,
        "trial_ends_at":       tenant.trial_ends_at,
        "current_period_end":  tenant.current_period_end,
        "hiring_country":      tenant.hiring_country,
        "wa_configured":       bool(tenant.wa_phone_number_id and tenant.wa_access_token),
    }