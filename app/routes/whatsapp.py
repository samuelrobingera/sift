"""
WhatsApp Webhook Routes
-----------------------
GET  /webhook/whatsapp  — Meta verification challenge
POST /webhook/whatsapp  — Inbound messages from Meta
"""

import logging

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.database import get_db
from app.models.tenant import Tenant, TenantStatus
from app.services.bot import BotStateMachine
from app.services.whatsapp_api import extract_inbound, WhatsAppClient

logger = logging.getLogger(__name__)
router = APIRouter()


# ── GET — Meta webhook verification ──────────────────────────────────────────

@router.get("/whatsapp")
async def verify_webhook(
    hub_mode: str       = Query(alias="hub.mode"),
    hub_challenge: str  = Query(alias="hub.challenge"),
    hub_verify_token: str = Query(alias="hub.verify_token"),
):
    """
    Meta sends a GET with hub.verify_token when you register the webhook URL.
    Respond with hub.challenge to confirm ownership.
    """
    if hub_mode == "subscribe" and hub_verify_token == settings.whatsapp_verify_token:
        logger.info("WhatsApp webhook verified successfully.")
        return Response(content=hub_challenge, media_type="text/plain")

    logger.warning("Webhook verification failed — token mismatch.")
    raise HTTPException(status_code=403, detail="Verification token mismatch")


# ── POST — Inbound messages ───────────────────────────────────────────────────

@router.post("/whatsapp")
async def receive_message(request: Request, db: AsyncSession = Depends(get_db)):
    """
    Receives all WhatsApp messages for all tenants.
    Routes each message to the correct tenant's bot by matching phone_number_id.
    Meta expects a 200 OK within 5 seconds — all heavy work is async.
    """
    try:
        payload = await request.json()
    except Exception:
        # Always return 200 to Meta — otherwise it retries aggressively
        return {"status": "invalid_json"}

    msg = extract_inbound(payload)
    if not msg:
        return {"status": "no_message"}

    phone_number_id = msg["phone_number_id"]

    # Look up the tenant by their WhatsApp phone number ID
    result = await db.execute(
        select(Tenant).where(
            Tenant.wa_phone_number_id == phone_number_id,
            Tenant.subscription_status.in_([
                TenantStatus.active,
                TenantStatus.trialing,
            ]),
        )
    )
    tenant = result.scalar_one_or_none()

    if not tenant:
        logger.warning("No active tenant found for phone_number_id=%s", phone_number_id)
        return {"status": "tenant_not_found"}

    # Mark message as read (shows blue ticks)
    wa = WhatsAppClient(
        phone_number_id=tenant.wa_phone_number_id,
        access_token=tenant.wa_access_token,
    )
    await wa.mark_as_read(msg["message_id"])

    # Resolve media URL if message contains a document
    media_url: str | None = None
    if msg.get("media_id"):
        media_url = await wa.get_media_url(msg["media_id"])

    # Run the bot state machine
    bot = BotStateMachine(tenant=tenant, db=db)
    await bot.handle_message(
        from_number=msg["from"],
        message_text=msg["text"],
        media_url=media_url,
    )

    return {"status": "ok"}