"""
Bot State Machine
-----------------
Handles the full WhatsApp conversation lifecycle for one applicant.

Flow:
  INITIATED → first_name → last_name → email → eligibility → cv_upload → COMPLETED

Each step:
  1. Receives the user's text/media message
  2. Validates + stores the answer
  3. Asks the next question (or closes the conversation)
"""

import logging
import re
from typing import Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.tenant import Conversation, ConversationStep, Applicant, Tenant, Job
from app.services.whatsapp_api import WhatsAppClient

logger = logging.getLogger(__name__)

# ── Helpers ───────────────────────────────────────────────────────────────────

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _is_valid_email(v: str) -> bool:
    return bool(_EMAIL_RE.match(v.strip()))


def _title_from_opener(text: str) -> Optional[str]:
    """
    Extract job title from the pre-filled opener:
      'I consider myself as a Senior Frontend Engineer'
      'I consider myself as Senior Frontend Engineer'
    """
    lower = text.lower()
    for prefix in ("i consider myself as a ", "i consider myself as "):
        if lower.startswith(prefix):
            return text[len(prefix):].strip()
    return None


# ── State machine ─────────────────────────────────────────────────────────────

class BotStateMachine:
    """
    Manages one conversation identified by (tenant_id, wa_phone_number).
    """

    def __init__(self, tenant: Tenant, db: AsyncSession):
        self.tenant = tenant
        self.db = db
        self.wa = WhatsAppClient(
            phone_number_id=tenant.wa_phone_number_id,
            access_token=tenant.wa_access_token,
        )

    # ── Public entry point ────────────────────────────────────────────────────

    async def handle_message(
        self,
        from_number: str,
        message_text: str,
        media_url: Optional[str] = None,
    ) -> None:
        """
        Called by the webhook for every inbound WhatsApp message.
        Looks up (or creates) the conversation and dispatches to the right step.
        """
        conv = await self._get_or_create_conversation(from_number, message_text)

        if conv.current_step == ConversationStep.completed:
            await self.wa.send_text(
                from_number,
                "✅ Your application has already been submitted. "
                "Our team will be in touch soon!",
            )
            return

        if conv.current_step == ConversationStep.abandoned:
            # Allow restart
            conv.current_step = ConversationStep.initiated
            conv.collected = {}

        step = conv.current_step
        text = message_text.strip() if message_text else ""

        try:
            if step == ConversationStep.initiated:
                await self._step_initiated(conv, text)

            elif step == ConversationStep.first_name:
                await self._step_first_name(conv, text)

            elif step == ConversationStep.last_name:
                await self._step_last_name(conv, text)

            elif step == ConversationStep.email:
                await self._step_email(conv, text)

            elif step == ConversationStep.eligibility:
                await self._step_eligibility(conv, text)

            elif step == ConversationStep.cv_upload:
                await self._step_cv(conv, text, media_url)

        except Exception as exc:
            logger.exception("Error in step %s for %s: %s", step, from_number, exc)
            await self.wa.send_text(
                from_number,
                "⚠️ Something went wrong on our end. Please try again in a moment.",
            )

        await self.db.commit()

    # ── Step handlers ─────────────────────────────────────────────────────────

    async def _step_initiated(self, conv: Conversation, text: str) -> None:
        """User just sent the pre-filled opener. Greet and ask for first name."""
        job_title = _title_from_opener(text)
        if job_title:
            conv.job_title = job_title
        else:
            # Fallback — still proceed
            conv.job_title = text[:128] if text else "the open role"

        welcome = (
            self.tenant.custom_welcome_message
            or f"👋 Hi! Thanks for your interest in *{conv.job_title}* at *{self.tenant.name}*.\n\n"
               "I'm going to ask you a few quick questions to complete your application. "
               "It'll only take 2 minutes!\n\n"
               "Let's start — what's your *first name*?"
        )
        await self.wa.send_text(conv.wa_phone_number, welcome)
        conv.current_step = ConversationStep.first_name

    async def _step_first_name(self, conv: Conversation, text: str) -> None:
        if not text or len(text) < 2:
            await self.wa.send_text(conv.wa_phone_number, "Please enter a valid first name.")
            return

        conv.collected = {**conv.collected, "first_name": text.title()}
        await self.wa.send_text(
            conv.wa_phone_number,
            f"Nice to meet you, *{text.title()}*! 😊\n\nWhat's your *last name*?",
        )
        conv.current_step = ConversationStep.last_name

    async def _step_last_name(self, conv: Conversation, text: str) -> None:
        if not text or len(text) < 2:
            await self.wa.send_text(conv.wa_phone_number, "Please enter a valid last name.")
            return

        conv.collected = {**conv.collected, "last_name": text.title()}
        first = conv.collected.get("first_name", "")
        await self.wa.send_text(
            conv.wa_phone_number,
            f"Got it, *{first} {text.title()}*.\n\nWhat's your *email address*? 📧",
        )
        conv.current_step = ConversationStep.email

    async def _step_email(self, conv: Conversation, text: str) -> None:
        if not _is_valid_email(text):
            await self.wa.send_text(
                conv.wa_phone_number,
                "That doesn't look like a valid email. "
                "Please try again (e.g. jane@example.com).",
            )
            return

        conv.collected = {**conv.collected, "email": text.lower().strip()}
        country = self.tenant.hiring_country or "the country"
        await self.wa.send_buttons(
            conv.wa_phone_number,
            body=f"Are you *legally eligible to work in {country}*? 🌍",
            buttons=[
                {"id": "eligible_yes", "title": "✅ Yes, I am"},
                {"id": "eligible_no",  "title": "🛂 I need a visa"},
            ],
        )
        conv.current_step = ConversationStep.eligibility

    async def _step_eligibility(self, conv: Conversation, text: str) -> None:
        lower = text.lower()
        if any(k in lower for k in ("yes", "eligible", "✅", "1", "eligible_yes")):
            eligible = True
            reply = "Great! ✅"
        elif any(k in lower for k in ("no", "visa", "🛂", "2", "eligible_no")):
            eligible = False
            reply = "Understood — we'll note that you may need a visa. 📋"
        else:
            await self.wa.send_text(
                conv.wa_phone_number,
                "Please reply *Yes* or *No* (or tap one of the buttons above).",
            )
            return

        conv.collected = {**conv.collected, "eligible": eligible}
        await self.wa.send_text(
            conv.wa_phone_number,
            f"{reply}\n\nAlmost done! Please share your *CV*. "
            "You can send it as a PDF/Word document, or paste a link "
            "(LinkedIn profile, Google Drive, Dropbox, etc.) 📄",
        )
        conv.current_step = ConversationStep.cv_upload

    async def _step_cv(
        self,
        conv: Conversation,
        text: str,
        media_url: Optional[str],
    ) -> None:
        cv_ref: Optional[str] = None

        if media_url:
            # WhatsApp sent a document — store the media URL/ID
            cv_ref = media_url
        elif text and ("http" in text or "linkedin" in text.lower()):
            cv_ref = text.strip()
        elif text and len(text) > 5:
            # Treat any non-trivial text as a link/description
            cv_ref = text.strip()

        if not cv_ref:
            await self.wa.send_text(
                conv.wa_phone_number,
                "Please send your CV as a document or paste a link to it.",
            )
            return

        conv.collected = {**conv.collected, "cv": cv_ref}

        # Save completed applicant record
        await self._save_applicant(conv)
        conv.current_step = ConversationStep.completed

        first = conv.collected.get("first_name", "there")
        await self.wa.send_text(
            conv.wa_phone_number,
            f"🎉 All done, *{first}*! Your application for *{conv.job_title}* has been submitted.\n\n"
            f"Our team will review it and contact you at {conv.collected.get('email', 'your email')} "
            "within 3–5 business days.\n\nGood luck! 🍀",
        )

    # ── Persistence ───────────────────────────────────────────────────────────

    async def _get_or_create_conversation(
        self,
        from_number: str,
        first_message: str,
    ) -> Conversation:
        result = await self.db.execute(
            select(Conversation).where(
                Conversation.tenant_id == self.tenant.id,
                Conversation.wa_phone_number == from_number,
                Conversation.current_step.notin_(
                    [ConversationStep.completed, ConversationStep.abandoned]
                ),
            )
        )
        conv = result.scalar_one_or_none()

        if conv is None:
            conv = Conversation(
                tenant_id=self.tenant.id,
                wa_phone_number=from_number,
                current_step=ConversationStep.initiated,
                collected={},
            )
            self.db.add(conv)
            await self.db.flush()

        return conv

    async def _save_applicant(self, conv: Conversation) -> Applicant:
        d = conv.collected
        eligible_raw = d.get("eligible")

        # Try to resolve the Job FK
        job_id: Optional[str] = None
        if conv.job_title:
            result = await self.db.execute(
                select(Job).where(
                    Job.tenant_id == self.tenant.id,
                    Job.title.ilike(f"%{conv.job_title}%"),
                    Job.is_active == True,
                )
            )
            job = result.scalar_one_or_none()
            if job:
                job_id = job.id

        applicant = Applicant(
            tenant_id=self.tenant.id,
            job_id=job_id,
            first_name=d.get("first_name"),
            last_name=d.get("last_name"),
            email=d.get("email"),
            phone_number=conv.wa_phone_number,
            eligible_to_work=eligible_raw if isinstance(eligible_raw, bool) else None,
            cv_url=d.get("cv"),
            job_title=conv.job_title,
        )
        self.db.add(applicant)
        await self.db.flush()

        logger.info(
            "New applicant saved: %s %s <%s> for '%s' (tenant %s)",
            applicant.first_name,
            applicant.last_name,
            applicant.email,
            conv.job_title,
            self.tenant.id,
        )
        return applicant