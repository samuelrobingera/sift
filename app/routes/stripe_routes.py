"""
Stripe Billing Routes
----------------------
POST /billing/checkout         — Create a Stripe Checkout session (new subscriber)
POST /billing/portal           — Customer portal (manage / cancel subscription)
GET  /billing/success          — Post-payment redirect landing page
GET  /billing/cancel           — Cancelled checkout landing page
POST /billing/webhook          — Stripe webhook (subscription events)
"""

import logging
from datetime import datetime, timezone

import stripe
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, EmailStr
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.database import get_db
from app.models.tenant import Tenant, TenantStatus
from app.services.auth import get_current_tenant, hash_password

stripe.api_key = settings.stripe_secret_key

logger = logging.getLogger(__name__)
router = APIRouter()


# ── Schemas ───────────────────────────────────────────────────────────────────

class CheckoutRequest(BaseModel):
    company_name: str
    email: EmailStr
    password: str
    plan: str = "monthly"   # "monthly" | "annual"


# ── Checkout ──────────────────────────────────────────────────────────────────

@router.post("/checkout")
async def create_checkout(body: CheckoutRequest, db: AsyncSession = Depends(get_db)):
    """
    1. Create (or retrieve) a Tenant account.
    2. Create a Stripe Customer.
    3. Create a Stripe Checkout Session.
    4. Return the checkout URL — front-end redirects the user there.
    """
    # Check for existing email
    existing = await db.execute(select(Tenant).where(Tenant.email == body.email))
    tenant = existing.scalar_one_or_none()

    if tenant and tenant.subscription_status == TenantStatus.active:
        raise HTTPException(400, "An active account with this email already exists.")

    # Create tenant if needed
    if not tenant:
        tenant = Tenant(
            name=body.company_name,
            email=body.email,
            hashed_password=hash_password(body.password),
            subscription_status=TenantStatus.trialing,
        )
        db.add(tenant)
        await db.flush()

    # Create Stripe customer
    if not tenant.stripe_customer_id:
        customer = stripe.Customer.create(
            email=body.email,
            name=body.company_name,
            metadata={"tenant_id": tenant.id},
        )
        tenant.stripe_customer_id = customer.id

    # Pick the right price
    price_id = (
        settings.stripe_annual_price_id
        if body.plan == "annual"
        else settings.stripe_monthly_price_id
    )

    session = stripe.checkout.Session.create(
        customer=tenant.stripe_customer_id,
        payment_method_types=["card"],
        mode="subscription",
        line_items=[{"price": price_id, "quantity": 1}],
        subscription_data={
            "trial_period_days": 14,
            "metadata": {"tenant_id": tenant.id},
        },
        success_url=f"{settings.base_url}/billing/success?session_id={{CHECKOUT_SESSION_ID}}",
        cancel_url=f"{settings.base_url}/billing/cancel",
        metadata={"tenant_id": tenant.id},
    )

    await db.commit()
    return {"checkout_url": session.url, "session_id": session.id}


# ── Customer portal ───────────────────────────────────────────────────────────

@router.post("/portal")
async def customer_portal(
    tenant: Tenant = Depends(get_current_tenant),
):
    """Return a Stripe Customer Portal URL so tenants can self-serve."""
    if not tenant.stripe_customer_id:
        raise HTTPException(400, "No billing account found.")

    session = stripe.billing_portal.Session.create(
        customer=tenant.stripe_customer_id,
        return_url=f"{settings.base_url}/dashboard",
    )
    return {"portal_url": session.url}


# ── Redirect pages ────────────────────────────────────────────────────────────

@router.get("/success")
async def checkout_success(session_id: str):
    return {
        "message": "Payment successful! Your account will be activated within seconds.",
        "next": f"{settings.base_url}/dashboard",
    }


@router.get("/cancel")
async def checkout_cancel():
    return {"message": "Checkout cancelled. No charge was made."}


# ── Stripe Webhook ────────────────────────────────────────────────────────────

@router.post("/webhook")
async def stripe_webhook(request: Request, db: AsyncSession = Depends(get_db)):
    """
    Listens for Stripe events and keeps subscription status in sync.

    Important events handled:
      - checkout.session.completed       → activate trial
      - customer.subscription.updated    → sync status / period end
      - customer.subscription.deleted    → cancel
      - invoice.payment_succeeded        → renew active
      - invoice.payment_failed           → mark past_due
    """
    payload   = await request.body()
    sig_header = request.headers.get("stripe-signature", "")

    try:
        event = stripe.Webhook.construct_event(
            payload, sig_header, settings.stripe_webhook_secret
        )
    except stripe.error.SignatureVerificationError:
        logger.warning("Stripe webhook signature verification failed.")
        raise HTTPException(400, "Invalid signature")

    event_type = event["type"]
    data_obj   = event["data"]["object"]

    logger.info("Stripe event: %s", event_type)

    tenant = await _resolve_tenant(db, data_obj)
    if not tenant:
        # Could be a Stripe test event — just acknowledge
        return Response(status_code=200)

    # ── Handle events ─────────────────────────────────────────────────────────

    if event_type == "checkout.session.completed":
        sub_id = data_obj.get("subscription")
        if sub_id:
            tenant.stripe_subscription_id = sub_id
        tenant.subscription_status = TenantStatus.trialing

    elif event_type in ("customer.subscription.updated", "customer.subscription.created"):
        _sync_subscription(tenant, data_obj)

    elif event_type == "customer.subscription.deleted":
        tenant.subscription_status = TenantStatus.cancelled
        tenant.stripe_subscription_id = None

    elif event_type == "invoice.payment_succeeded":
        tenant.subscription_status = TenantStatus.active
        sub_id = data_obj.get("subscription")
        if sub_id and not tenant.stripe_subscription_id:
            tenant.stripe_subscription_id = sub_id

    elif event_type == "invoice.payment_failed":
        tenant.subscription_status = TenantStatus.past_due

    await db.commit()
    return Response(status_code=200)


# ── Helpers ───────────────────────────────────────────────────────────────────

def _sync_subscription(tenant: Tenant, sub: dict) -> None:
    """Map Stripe subscription fields onto the Tenant model."""
    status_map = {
        "active":   TenantStatus.active,
        "trialing": TenantStatus.trialing,
        "past_due": TenantStatus.past_due,
        "canceled": TenantStatus.cancelled,
        "unpaid":   TenantStatus.past_due,
    }
    stripe_status = sub.get("status", "active")
    tenant.subscription_status = status_map.get(stripe_status, TenantStatus.active)

    period_end = sub.get("current_period_end")
    if period_end:
        tenant.current_period_end = datetime.fromtimestamp(period_end, tz=timezone.utc)

    trial_end = sub.get("trial_end")
    if trial_end:
        tenant.trial_ends_at = datetime.fromtimestamp(trial_end, tz=timezone.utc)


async def _resolve_tenant(db: AsyncSession, obj: dict) -> Tenant | None:
    """Try to find the tenant from Stripe object metadata or customer ID."""
    # 1. Metadata tenant_id (most reliable)
    metadata   = obj.get("metadata") or {}
    tenant_id  = metadata.get("tenant_id")

    # 2. Subscription metadata
    sub_meta   = (obj.get("subscription_details") or {}).get("metadata") or {}
    tenant_id  = tenant_id or sub_meta.get("tenant_id")

    if tenant_id:
        result = await db.execute(select(Tenant).where(Tenant.id == tenant_id))
        return result.scalar_one_or_none()

    # 3. Fall back to Stripe customer ID
    customer_id = obj.get("customer")
    if customer_id:
        result = await db.execute(select(Tenant).where(Tenant.stripe_customer_id == customer_id))
        return result.scalar_one_or_none()

    return None