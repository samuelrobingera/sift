# WhatsApp Hiring Bot — Backend

A multi-tenant WhatsApp recruitment bot with Stripe billing.  
Customers subscribe, configure their WhatsApp number, and their applicants are guided through a full application flow automatically.

---

## Architecture

```
Meta Cloud API  ──►  POST /webhook/whatsapp  ──►  BotStateMachine
                                                        │
                                              Saves to SQLite/Postgres
                                                        │
                                           Sends replies via WA Cloud API

Customer browser ──►  POST /billing/checkout  ──►  Stripe Checkout
Stripe events    ──►  POST /billing/webhook   ──►  Sync subscription status

Dashboard JWT    ──►  /dashboard/*            ──►  Jobs / Applicants / Settings
```

---

## Conversation Flow

```
Applicant scans QR / clicks link
        │
        ▼
Opens WhatsApp with pre-filled:
  "I consider myself as a [Job Title]"
        │
        ▼ (user hits Send)
Bot: Welcome + ask first name
Bot: Ask last name
Bot: Ask email
Bot: Eligibility buttons (Yes / Need visa)
Bot: Ask for CV (document or link)
        │
        ▼
Applicant saved to DB
Confirmation message sent
```

---

## Quick Start (Local Dev)

```bash
# 1. Clone and enter directory
git clone <repo>
cd whatsapp-hiring-bot

# 2. Create virtual environment
python -m venv venv
source venv/bin/activate        # Windows: venv\Scripts\activate

# 3. Install dependencies
pip install -r requirements.txt

# 4. Configure environment
cp .env.example .env
# Edit .env — fill in at minimum:
#   SECRET_KEY, WHATSAPP_VERIFY_TOKEN
#   WHATSAPP_DEMO_ACCESS_TOKEN, WHATSAPP_DEMO_PHONE_NUMBER_ID
#   STRIPE_SECRET_KEY, STRIPE_WEBHOOK_SECRET
#   STRIPE_MONTHLY_PRICE_ID, STRIPE_ANNUAL_PRICE_ID

# 5. Run the server
uvicorn app.main:app --reload --port 8000
```

API docs available at: http://localhost:8000/docs

---

## Exposing Localhost for Meta Webhooks (Dev)

Meta needs a public HTTPS URL. Use ngrok:

```bash
# Install ngrok: https://ngrok.com/download
ngrok http 8000
```

Copy the `https://xxxx.ngrok.io` URL.

In the Meta Developer Console:
1. Go to **WhatsApp > Configuration > Webhook**
2. Set Callback URL: `https://xxxx.ngrok.io/webhook/whatsapp`
3. Set Verify Token: same value as `WHATSAPP_VERIFY_TOKEN` in your `.env`
4. Subscribe to: `messages`

---

## Stripe Setup

### 1. Create Products & Prices

In [Stripe Dashboard](https://dashboard.stripe.com/products):

```
Product: "WhatsApp Hiring Bot"
  Price 1: £49/month  (recurring)  → copy Price ID → STRIPE_MONTHLY_PRICE_ID
  Price 2: £449/year  (recurring)  → copy Price ID → STRIPE_ANNUAL_PRICE_ID
```

### 2. Configure Webhook

In [Stripe Dashboard → Webhooks](https://dashboard.stripe.com/webhooks):

- Endpoint URL: `https://yourdomain.com/billing/webhook`
- Events to listen for:
  - `checkout.session.completed`
  - `customer.subscription.updated`
  - `customer.subscription.deleted`
  - `invoice.payment_succeeded`
  - `invoice.payment_failed`

Copy the Signing Secret → `STRIPE_WEBHOOK_SECRET`

### 3. Test Locally

```bash
# Install Stripe CLI: https://stripe.com/docs/stripe-cli
stripe listen --forward-to localhost:8000/billing/webhook

# Trigger a test payment:
stripe trigger checkout.session.completed
```

---

## Customer Onboarding Flow

### Step 1 — Customer Pays

Direct them to your signup page which calls:

```http
POST /billing/checkout
{
  "company_name": "Acme Corp",
  "email": "hr@acme.com",
  "password": "secure123",
  "plan": "monthly"
}
```

→ Returns `{ "checkout_url": "https://checkout.stripe.com/..." }`  
→ Redirect the customer to that URL  
→ After payment, Stripe fires events → account is activated automatically

### Step 2 — Customer Gets WhatsApp Business API Access

They need to set up their own WhatsApp Business API. Two options:

**Option A — Meta Cloud API (free, recommended)**
1. Go to [developers.facebook.com](https://developers.facebook.com)
2. Create an App → Add WhatsApp
3. Get: `Phone Number ID` + `Access Token`

**Option B — BSP (e.g. Twilio, 360dialog, MessageBird)**  
Easier setup, costs more per message.

### Step 3 — Customer Enters WA Credentials in Dashboard

```http
PUT /dashboard/settings
Authorization: Bearer <jwt>
{
  "wa_phone_number_id": "1234567890123",
  "wa_access_token": "EAAxxxx...",
  "hiring_country": "United Kingdom"
}
```

### Step 4 — Customer Creates Jobs

```http
POST /dashboard/jobs
Authorization: Bearer <jwt>
{
  "title": "Senior Frontend Engineer",
  "department": "Engineering",
  "location": "London, UK"
}
```

→ Returns `{ "wa_link": "https://wa.me/...", "id": "..." }`  
→ Place link on job board / print QR code

---

## API Reference

| Method | Path | Auth | Description |
|--------|------|------|-------------|
| GET  | `/health` | — | Health check |
| POST | `/auth/login` | — | Get JWT token |
| GET  | `/auth/me` | JWT | Current tenant |
| POST | `/billing/checkout` | — | Start Stripe checkout |
| POST | `/billing/portal` | JWT | Self-service portal |
| POST | `/billing/webhook` | Stripe sig | Stripe events |
| GET  | `/webhook/whatsapp` | — | Meta verification |
| POST | `/webhook/whatsapp` | — | Inbound messages |
| GET  | `/dashboard/jobs` | JWT | List jobs |
| POST | `/dashboard/jobs` | JWT | Create job |
| PUT  | `/dashboard/jobs/{id}` | JWT | Update job |
| DELETE | `/dashboard/jobs/{id}` | JWT | Delete job |
| GET  | `/dashboard/applicants` | JWT | List applicants |
| GET  | `/dashboard/applicants/{id}` | JWT | Single applicant |
| GET  | `/dashboard/settings` | JWT | Get WA settings |
| PUT  | `/dashboard/settings` | JWT | Update WA settings |
| GET  | `/dashboard/stats` | JWT | Summary metrics |

Full interactive docs: `/docs` (Swagger) or `/redoc`

---

## Production Deployment (Railway / Render / Fly.io)

### Railway (easiest)

```bash
# Install Railway CLI
npm install -g @railway/cli

railway login
railway init
railway add postgresql   # adds Postgres automatically

# Set environment variables in Railway dashboard
# Then deploy:
railway up
```

Set `DATABASE_URL` to the Railway Postgres connection string (asyncpg format):
```
postgresql+asyncpg://user:password@host:5432/railway
```

### Docker

```dockerfile
FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
```

```bash
docker build -t hiring-bot .
docker run -p 8000:8000 --env-file .env hiring-bot
```

---

## Database Migrations (Alembic)

```bash
# Initialise (first time only)
alembic init migrations

# Auto-generate migration from model changes
alembic revision --autogenerate -m "add jobs table"

# Apply migrations
alembic upgrade head
```

---

## Security Checklist Before Going Live

- [ ] Change `SECRET_KEY` to a long random string
- [ ] Use PostgreSQL in production (not SQLite)
- [ ] Set `ENVIRONMENT=production` (disables SQL echo)
- [ ] Restrict CORS origins in `app/main.py`
- [ ] Store `wa_access_token` encrypted at rest (use AWS Secrets Manager or similar)
- [ ] Enable rate limiting (e.g. `slowapi`)
- [ ] Set up HTTPS (handled by Railway/Render/Fly automatically)
- [ ] Use Stripe test keys until fully tested, then switch to live keys