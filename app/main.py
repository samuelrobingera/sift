"""
WhatsApp Hiring Bot — Main Application
--------------------------------------
FastAPI server handling:
  - WhatsApp webhook (Meta Cloud API)
  - Stripe checkout + payment webhooks
  - Customer/tenant management
  - Bot conversation state machine
"""

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.database import init_db
from app.routes import whatsapp, stripe_routes, dashboard, auth

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("Starting up — initialising database...")
    await init_db()
    yield
    logger.info("Shutting down.")


app = FastAPI(
    title="WhatsApp Hiring Bot",
    description="Multi-tenant WhatsApp recruitment bot with Stripe billing",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],          # tighten in production
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(whatsapp.router,      prefix="/webhook",   tags=["WhatsApp"])
app.include_router(stripe_routes.router, prefix="/billing",   tags=["Billing"])
app.include_router(dashboard.router,     prefix="/dashboard", tags=["Dashboard"])
app.include_router(auth.router,          prefix="/auth",       tags=["Auth"])


@app.get("/health")
async def health():
    return {"status": "ok", "service": "whatsapp-hiring-bot"}