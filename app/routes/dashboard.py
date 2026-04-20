"""
Dashboard Routes
-----------------
All endpoints require a valid JWT (authenticated tenant).

GET  /dashboard/jobs                  — list jobs
POST /dashboard/jobs                  — create job
PUT  /dashboard/jobs/{job_id}         — update job
DELETE /dashboard/jobs/{job_id}       — delete job

GET  /dashboard/applicants            — list applicants (with optional job filter)
GET  /dashboard/applicants/{id}       — single applicant

GET  /dashboard/settings              — get settings
PUT  /dashboard/settings              — update WA credentials, country, welcome msg

GET  /dashboard/stats                 — summary stats
"""

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.models.tenant import Tenant, Job, Applicant, ConversationStep, Conversation
from app.services.auth import get_current_tenant

router = APIRouter()


# ── Schemas ───────────────────────────────────────────────────────────────────

class JobCreate(BaseModel):
    title: str
    department: str | None = None
    location: str | None = None
    description: str | None = None
    is_active: bool = True


class JobUpdate(JobCreate):
    pass


class SettingsUpdate(BaseModel):
    wa_phone_number_id: str | None = None
    wa_access_token: str | None = None
    wa_business_account_id: str | None = None
    hiring_country: str | None = None
    custom_welcome_message: str | None = None
    notification_email: str | None = None


# ── Jobs ──────────────────────────────────────────────────────────────────────

@router.get("/jobs")
async def list_jobs(
    tenant: Tenant = Depends(get_current_tenant),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(select(Job).where(Job.tenant_id == tenant.id))
    jobs = result.scalars().all()
    return [
        {
            "id": j.id,
            "title": j.title,
            "department": j.department,
            "location": j.location,
            "is_active": j.is_active,
            "slug": j.slug,
            "wa_link": _wa_link(tenant, j),
            "created_at": j.created_at,
        }
        for j in jobs
    ]


@router.post("/jobs", status_code=201)
async def create_job(
    body: JobCreate,
    tenant: Tenant = Depends(get_current_tenant),
    db: AsyncSession = Depends(get_db),
):
    slug = body.title.lower().replace(" ", "-")[:128]
    job  = Job(tenant_id=tenant.id, slug=slug, **body.model_dump())
    db.add(job)
    await db.flush()
    await db.commit()
    return {"id": job.id, "wa_link": _wa_link(tenant, job)}


@router.put("/jobs/{job_id}")
async def update_job(
    job_id: str,
    body: JobUpdate,
    tenant: Tenant = Depends(get_current_tenant),
    db: AsyncSession = Depends(get_db),
):
    job = await _get_job(db, job_id, tenant.id)
    for k, v in body.model_dump(exclude_none=True).items():
        setattr(job, k, v)
    await db.commit()
    return {"ok": True}


@router.delete("/jobs/{job_id}")
async def delete_job(
    job_id: str,
    tenant: Tenant = Depends(get_current_tenant),
    db: AsyncSession = Depends(get_db),
):
    job = await _get_job(db, job_id, tenant.id)
    await db.delete(job)
    await db.commit()
    return {"ok": True}


# ── Applicants ────────────────────────────────────────────────────────────────

@router.get("/applicants")
async def list_applicants(
    job_id: str | None = None,
    tenant: Tenant = Depends(get_current_tenant),
    db: AsyncSession = Depends(get_db),
):
    q = select(Applicant).where(Applicant.tenant_id == tenant.id)
    if job_id:
        q = q.where(Applicant.job_id == job_id)
    result = await db.execute(q.order_by(Applicant.submitted_at.desc()))
    applicants = result.scalars().all()
    return [
        {
            "id":              a.id,
            "first_name":      a.first_name,
            "last_name":       a.last_name,
            "email":           a.email,
            "phone_number":    a.phone_number,
            "eligible_to_work": a.eligible_to_work,
            "cv_url":          a.cv_url,
            "job_title":       a.job_title,
            "submitted_at":    a.submitted_at,
        }
        for a in applicants
    ]


@router.get("/applicants/{applicant_id}")
async def get_applicant(
    applicant_id: str,
    tenant: Tenant = Depends(get_current_tenant),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(
        select(Applicant).where(
            Applicant.id == applicant_id,
            Applicant.tenant_id == tenant.id,
        )
    )
    a = result.scalar_one_or_none()
    if not a:
        raise HTTPException(404, "Applicant not found")
    return a


# ── Settings ──────────────────────────────────────────────────────────────────

@router.get("/settings")
async def get_settings(tenant: Tenant = Depends(get_current_tenant)):
    return {
        "wa_phone_number_id":     tenant.wa_phone_number_id,
        "wa_access_token":        "***" if tenant.wa_access_token else None,
        "wa_business_account_id": tenant.wa_business_account_id,
        "hiring_country":         tenant.hiring_country,
        "custom_welcome_message": tenant.custom_welcome_message,
        "notification_email":     tenant.notification_email,
    }


@router.put("/settings")
async def update_settings(
    body: SettingsUpdate,
    tenant: Tenant = Depends(get_current_tenant),
    db: AsyncSession = Depends(get_db),
):
    for k, v in body.model_dump(exclude_none=True).items():
        setattr(tenant, k, v)
    await db.commit()
    return {"ok": True}


# ── Stats ─────────────────────────────────────────────────────────────────────

@router.get("/stats")
async def stats(
    tenant: Tenant = Depends(get_current_tenant),
    db: AsyncSession = Depends(get_db),
):
    total_applicants = (
        await db.execute(
            select(func.count()).where(Applicant.tenant_id == tenant.id)
        )
    ).scalar_one()

    total_jobs = (
        await db.execute(
            select(func.count()).where(Job.tenant_id == tenant.id, Job.is_active == True)
        )
    ).scalar_one()

    active_conversations = (
        await db.execute(
            select(func.count()).where(
                Conversation.tenant_id == tenant.id,
                Conversation.current_step.notin_(
                    [ConversationStep.completed, ConversationStep.abandoned]
                ),
            )
        )
    ).scalar_one()

    return {
        "total_applicants":      total_applicants,
        "active_jobs":           total_jobs,
        "active_conversations":  active_conversations,
        "subscription_status":   tenant.subscription_status,
    }


# ── Helpers ───────────────────────────────────────────────────────────────────

def _wa_link(tenant: Tenant, job: Job) -> str:
    """Generate the wa.me deep link with pre-filled message."""
    import urllib.parse
    msg = f"I consider myself as a {job.title}"
    encoded = urllib.parse.quote(msg)
    # Uses tenant's own WhatsApp number if configured, else a placeholder
    number = tenant.wa_phone_number_id or "YOUR_WA_NUMBER"
    return f"https://wa.me/{number}?text={encoded}"


async def _get_job(db: AsyncSession, job_id: str, tenant_id: str) -> Job:
    result = await db.execute(
        select(Job).where(Job.id == job_id, Job.tenant_id == tenant_id)
    )
    job = result.scalar_one_or_none()
    if not job:
        raise HTTPException(404, "Job not found")
    return job