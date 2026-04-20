"""
Database models.

Tenant      — a paying customer (a company using the bot)
Job         — a vacancy belonging to a tenant
Conversation— an active WhatsApp conversation (state machine)
Applicant   — completed application collected by the bot
"""

import uuid
from datetime import datetime
from enum import Enum as PyEnum

from sqlalchemy import (
    String, Text, Integer, Boolean, DateTime, Enum,
    ForeignKey, JSON, func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


def _uuid() -> str:
    return str(uuid.uuid4())


# ── Tenant ────────────────────────────────────────────────────────────────────

class TenantStatus(str, PyEnum):
    active    = "active"
    trialing  = "trialing"
    past_due  = "past_due"
    cancelled = "cancelled"


class Tenant(Base):
    __tablename__ = "tenants"

    id: Mapped[str]  = mapped_column(String(36), primary_key=True, default=_uuid)
    name: Mapped[str]             = mapped_column(String(255), nullable=False)
    email: Mapped[str]            = mapped_column(String(255), unique=True, nullable=False)
    hashed_password: Mapped[str]  = mapped_column(String(255), nullable=False)

    # WhatsApp credentials (tenant supplies their own after subscribing)
    wa_phone_number_id: Mapped[str | None] = mapped_column(String(64))
    wa_access_token: Mapped[str | None]    = mapped_column(Text)
    wa_business_account_id: Mapped[str | None] = mapped_column(String(64))

    # Stripe
    stripe_customer_id: Mapped[str | None]     = mapped_column(String(64), unique=True)
    stripe_subscription_id: Mapped[str | None] = mapped_column(String(64), unique=True)
    subscription_status: Mapped[TenantStatus]  = mapped_column(
        Enum(TenantStatus), default=TenantStatus.trialing
    )
    trial_ends_at: Mapped[datetime | None]     = mapped_column(DateTime)
    current_period_end: Mapped[datetime | None]= mapped_column(DateTime)

    # Settings
    company_logo_url: Mapped[str | None]         = mapped_column(String(512))
    notification_email: Mapped[str | None]       = mapped_column(String(255))
    hiring_country: Mapped[str]                  = mapped_column(String(64), default="United Kingdom")
    custom_welcome_message: Mapped[str | None]   = mapped_column(Text)

    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    jobs: Mapped[list["Job"]]              = relationship("Job", back_populates="tenant", cascade="all, delete")
    conversations: Mapped[list["Conversation"]] = relationship("Conversation", back_populates="tenant")
    applicants: Mapped[list["Applicant"]]  = relationship("Applicant", back_populates="tenant")


# ── Job ───────────────────────────────────────────────────────────────────────

class Job(Base):
    __tablename__ = "jobs"

    id: Mapped[str]        = mapped_column(String(36), primary_key=True, default=_uuid)
    tenant_id: Mapped[str] = mapped_column(String(36), ForeignKey("tenants.id"), nullable=False)

    title: Mapped[str]         = mapped_column(String(255), nullable=False)
    department: Mapped[str | None] = mapped_column(String(128))
    location: Mapped[str | None]   = mapped_column(String(128))
    description: Mapped[str | None]= mapped_column(Text)
    is_active: Mapped[bool]        = mapped_column(Boolean, default=True)

    # Slug used in the WhatsApp deep-link pre-fill
    slug: Mapped[str] = mapped_column(String(128), nullable=False)

    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)

    tenant: Mapped["Tenant"]         = relationship("Tenant", back_populates="jobs")
    applicants: Mapped[list["Applicant"]] = relationship("Applicant", back_populates="job")


# ── Conversation ──────────────────────────────────────────────────────────────

class ConversationStep(str, PyEnum):
    initiated    = "initiated"    # user sent opening message; bot said hello
    first_name   = "first_name"
    last_name    = "last_name"
    email        = "email"
    eligibility  = "eligibility"
    cv_upload    = "cv_upload"
    completed    = "completed"
    abandoned    = "abandoned"


class Conversation(Base):
    __tablename__ = "conversations"

    id: Mapped[str]        = mapped_column(String(36), primary_key=True, default=_uuid)
    tenant_id: Mapped[str] = mapped_column(String(36), ForeignKey("tenants.id"), nullable=False)

    wa_phone_number: Mapped[str]  = mapped_column(String(32), nullable=False)  # applicant's number
    wa_message_id: Mapped[str | None] = mapped_column(String(128))              # last inbound msg id

    job_title: Mapped[str | None]  = mapped_column(String(255))
    current_step: Mapped[ConversationStep] = mapped_column(
        Enum(ConversationStep), default=ConversationStep.initiated
    )

    # Partial data collected so far
    collected: Mapped[dict] = mapped_column(JSON, default=dict)

    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    tenant: Mapped["Tenant"] = relationship("Tenant", back_populates="conversations")


# ── Applicant ─────────────────────────────────────────────────────────────────

class Applicant(Base):
    __tablename__ = "applicants"

    id: Mapped[str]        = mapped_column(String(36), primary_key=True, default=_uuid)
    tenant_id: Mapped[str] = mapped_column(String(36), ForeignKey("tenants.id"), nullable=False)
    job_id: Mapped[str | None] = mapped_column(String(36), ForeignKey("jobs.id"))

    first_name: Mapped[str | None]   = mapped_column(String(128))
    last_name: Mapped[str | None]    = mapped_column(String(128))
    email: Mapped[str | None]        = mapped_column(String(255))
    phone_number: Mapped[str]        = mapped_column(String(32), nullable=False)
    eligible_to_work: Mapped[bool | None] = mapped_column(Boolean)
    cv_url: Mapped[str | None]       = mapped_column(String(512))   # file path or link
    job_title: Mapped[str | None]    = mapped_column(String(255))

    submitted_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)

    tenant: Mapped["Tenant"] = relationship("Tenant", back_populates="applicants")
    job: Mapped["Job | None"]  = relationship("Job",    back_populates="applicants")