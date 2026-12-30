# Gina's Tennis World — Launch Ready Checklist

## Verified already
- Frontend production build passes with `npm run build`
- Backend Python code compiles with `python -m compileall app`
- Render/Vercel deployment config files already exist
- App architecture is already set up for FastAPI + Next.js + Stripe + email

## Remaining live setup items
### 1) Domain and hosting
- Choose final public domain, e.g. `ginastennisworld.com`
- Configure DNS records for Vercel frontend and Render backend
- Set CNAME / apex records based on provider instructions

### 2) Production database
- Create PostgreSQL database on Render / Neon / Supabase
- Copy DATABASE_URL or DB host/user/pass values
- Add to backend env vars
- Run migrations once live

### 3) Stripe
- Create Stripe account and activate a live account
- Get live secret key and publishable key
- Create Stripe webhook endpoint
- Set webhook secret in backend env
- Confirm checkout redirect URLs

### 4) Email
- Choose SendGrid or Gmail SMTP
- Add API key or Gmail app password
- Set `EMAIL_PROVIDER`, `EMAIL_FROM_ADDRESS`, `CONTACT_EMAIL`
- Test a real email send

### 5) Frontend env
- Set `BACKEND_URL` to production backend URL
- Set `NEXT_PUBLIC_STRIPE_PUBLISHABLE_KEY`
- Optional: `NEXT_PUBLIC_WS_URL`

### 6) Backend env
- `JWT_SECRET`
- `DATABASE_URL` or DB_* values
- `ENVIRONMENT=production`
- `ALLOWED_ORIGINS` with production frontend domain
- `FRONTEND_URL`
- `STRIPE_SECRET_KEY`
- `STRIPE_PUBLISHABLE_KEY`
- `STRIPE_WEBHOOK_SECRET`
- `EMAIL_PROVIDER`
- `SENDGRID_API_KEY` or `GMAIL_USER` + `GMAIL_APP_PASSWORD`
- `CONTACT_EMAIL`

## Final launch smoke tests
- Sign up / log in
- Book a class or court
- Test Stripe checkout flow
- Confirm admin dashboard updates
- Send contact form email
- Reset password flow
- Verify production domain loads over HTTPS

## What I still need from you to finish the live setup
- Final domain name
- Stripe live keys (once created)
- Production database URL
- Email method choice
- Preferred admin email / login details
- Any final copy or branding changes

## Current status
- Code: ready for deployment
- External credentials: still pending
- Deployment can proceed immediately once the services are created
