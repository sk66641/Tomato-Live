# Tomato Live

Async food-delivery order dispatch and tracking API built with FastAPI, SQLAlchemy,
PostgreSQL, and Redis. The deployment target is Python 3.12+, PostgreSQL 16, and
Redis 7.

## Architecture

The repository separates the application into two folders:

- `backend/`: FastAPI API, worker, migrations, tests, and Python configuration
- `frontend/`: Vite/React console

```mermaid
flowchart LR
  Client --> API[FastAPI API]
  API --> PG[(PostgreSQL)]
  API --> Redis[(Redis: GEO, queue, Pub/Sub, rate limits)]
  Redis --> Worker[Dispatch / expiry / offline worker]
  Worker --> PG
  Worker --> Rider
  Redis --> SSE[SSE tracking subscribers]
```

The API persists orders, state transitions, idempotency records, webhook event
deduplication, and audit events in PostgreSQL. Redis holds ephemeral rider
locations, dispatch jobs, rider assignments, and tracking messages. The worker
is a separate service in Compose; set `RUN_EMBEDDED_WORKER=true` to run it in
the API process for a single-service deployment.

## Quickstart

```sh
cp backend/.env.example backend/.env
docker compose up --build
```

The local Compose API container applies database migrations before starting.
The production Docker image applies migrations before starting the API, and
seeds the demo dataset first when `DEMO_MODE=true`. For a Render Docker web
service, use `python -m app.entrypoint` as the Start Command (or leave it blank
to use the Dockerfile default). For the demo service, if a Pre-Deploy Command
is configured, set it to
`python -m alembic upgrade head && python -m app.seed_demo` and set the Start
Command to `python -m app.main` instead. A failed migration or demo seed
prevents the API and its database-dependent background workers from starting.

Alembic reads the same `active_database_url` as the API, so `DEMO_MODE=true`
selects `DEMO_DATABASE_URL` when set and otherwise uses `DATABASE_URL`. Keep
the Render environment variables for the migration and API commands identical.
`alembic upgrade head` applies only unapplied revisions; it does not drop
existing tables or data.

The API is available at `http://localhost:8000`; OpenAPI docs are at `/docs`.
The API root and `/health` endpoint return service status and can be used for
Render health checks.
The local frontend is the sandbox console. Run it with
`docker compose --profile frontend up --build`, or start Vite with
`cd frontend && npm install && npm run dev`.

## Production setup

The production frontend image builds static assets and serves them with
unprivileged Nginx. Build it with public frontend configuration:

```sh
docker build -t tomato-live-frontend \
  --build-arg VITE_API_BASE_URL=https://api.example.com \
  --build-arg VITE_SUPABASE_URL=https://your-project.supabase.co \
  --build-arg VITE_SUPABASE_ANON_KEY=your-public-anon-key \
  ./frontend
```

Build the production API image with:

```sh
docker build -t tomato-live-backend ./backend
```

The Supabase anon key is public; do not put Supabase service-role credentials,
Razorpay secrets, or database credentials in frontend build variables.
Configure the backend with `APP_ENV=staging` and Razorpay test credentials
first. `APP_ENV=production` requires live Razorpay keys. Both environments
require PostgreSQL, non-local Redis, explicit HTTPS CORS origins, rate limiting
enabled, and evaluation hooks/bypass disabled. Production also disables
interactive API documentation. The API listens on `PORT` when supplied by the
hosting platform.
The API container defaults to `APP_ENV=production`; local Compose explicitly
uses development settings.

Set `SUPABASE_URL` to the project URL. The API validates Supabase access tokens
against the project's JWKS and requires the `authenticated` audience. Every
authenticated user has Customer access. Approved operational roles are stored
in the signed `app_metadata.tomato_roles` claim; the legacy
`app_metadata.tomato_role` claim remains supported. Users cannot grant
themselves Restaurant, Delivery Partner, or Admin access through the frontend
or `user_metadata`.

Users apply for Restaurant or Delivery Partner access from the workspace
selection screen. Administrators review applications in Administrator tools.
Approval creates/associates the existing profile using the applicant's Supabase
user ID and grants the role through the Supabase Admin API. Set
`SUPABASE_SERVICE_ROLE_KEY` on the backend only; it is required to approve
applications and must never be exposed to frontend build variables. Apply the
`0003_workspace_applications` database migration before deploying this flow.
Workspace switching keeps the same Supabase session. The frontend remembers
the current choice for the browser session and sends it as `X-Tomato-Workspace`;
the API accepts it only when the verified token contains that server-granted
role.

If `GET /api/me` returns `401`, check that the backend `SUPABASE_URL` and
frontend `VITE_SUPABASE_URL` point to the same Supabase project, then sign out
and sign in again to get a fresh access token. A `403` when choosing an
operational workspace means it has not been approved for that user. Roles in
`user_metadata` and provider metadata never grant workspace access.

### Google sign-in

In Google Cloud Console, create an OAuth client ID for a web application. In
Supabase Dashboard, enable Google under **Authentication → Providers → Google**
and enter the Google client ID and client secret. Add the Supabase callback URI
shown in that provider's setup to the Google OAuth client's authorized redirect
URIs; it has the form
`https://<project-ref>.supabase.co/auth/v1/callback`.

In **Authentication → URL Configuration**, add each frontend origin to the
redirect URL allow list, including the production frontend origin and any local
development origin. The frontend redirects back to its current origin after Google authentication.
Google OAuth users receive Customer access immediately; operational roles
require an approved application.

Razorpay orders are created by the backend from database menu prices in INR.
The current amount is the menu subtotal; delivery fees, taxes, and discounts
are not modeled yet.
Configure `RAZORPAY_KEY_ID`, `RAZORPAY_KEY_SECRET`, and
`RAZORPAY_WEBHOOK_SECRET` as backend secrets. Set the Razorpay webhook URL to
`/api/payments/webhook` and subscribe to `payment.captured` and `order.paid`.
The backend verifies the raw request body signature and deduplicates using
`X-Razorpay-Event-Id`; only a verified webhook marks an order paid.

After an admin user has the `admin` role claim, use the admin UI to add
restaurants, menu items, and rider profiles. Restaurant and rider IDs must be
the corresponding Supabase user UUIDs. Every authenticated user can use the
Customer workspace; Restaurant and Delivery Partner workspaces require an
approved application. Customers can browse available menu items, place orders,
and pay through Razorpay Checkout.

### Open evaluation mode

`DEMO_MODE` is off by default. To offer public evaluation, run a separate API
deployment with `DEMO_MODE=true`. If `DATABASE_URL` and `REDIS_URL` already
point exclusively to demo services, leave `DEMO_DATABASE_URL` and
`DEMO_REDIS_URL` blank or set both overrides to those same URLs. Otherwise,
set both demo override URLs to dedicated demo services, distinct from the
normal database and Redis URLs. Never point demo mode at production data or Redis.
Outside development, the active database must be PostgreSQL and active Redis
must be remote. Demo-mode application traffic, migrations, and the worker use
the selected active URLs.

On the demo deployment:

1. Keep Supabase authentication configured as usual. Every verified signed-in
   user can select Customer, Restaurant, Delivery Partner, or Administrator;
   this does not change Supabase metadata or grant roles on the production API.
2. Set `DEMO_MODE=true`. Leave both demo override URLs blank or set them equal
   to the existing URLs when those services are already dedicated to demo.
   Otherwise configure both overrides with isolated demo URLs. Keep
   `SUPABASE_SERVICE_ROLE_KEY` unset.
3. Before starting the API, apply migrations and seed the isolated dataset:

   ```sh
   cd backend
   alembic upgrade head
   python -m app.seed_demo
   ```

4. Build the frontend with `VITE_API_BASE_URL` pointing to this demo API. Keep
   Supabase public URL/anon-key configuration as usual. Do not send live
   Razorpay credentials to the demo deployment.

The seed command is idempotent and only runs when demo mode is enabled. It
creates synthetic restaurants, menus, and a delivery partner. Demo orders are
marked as demo transactions; checkout is completed internally without Razorpay
or a charge. External payment webhooks and external support AI providers are
disabled in demo mode. No user email or Supabase subject is stored in the demo
user registry; it stores a keyed identifier for demo administration.
Each signed-in account receives a separate synthetic customer identity and
order history, while the seeded restaurant and delivery partner are shared so
participants can exercise the same end-to-end operational workflow.

To turn demo mode off, set `DEMO_MODE=false` and restart the API. The normal
database, Redis, payment configuration, verified app-metadata role checks,
ownership rules, and onboarding/approval flows remain in effect. Keep the
demo deployment and its URLs separate from the production deployment.

#### Render troubleshooting

An API log ending in `OSError: [Errno 101] Network is unreachable` during
`asyncpg` connection setup means the configured PostgreSQL host cannot be
reached from that API service; it is not an authentication-token error. In
demo mode, the API, migrations, and demo-user registry use `DEMO_DATABASE_URL`
when set, otherwise `DATABASE_URL`; Redis follows the same override/fallback
rule. Check that the API and its PostgreSQL and Redis services are in the same
Render workspace and region, and use their **Internal** connection URLs. If
they cannot share Render's private network, use the database's **External**
URL and verify its access controls.

Set `CORS_ORIGINS` to the exact deployed frontend origin, for example
`https://your-frontend.onrender.com`, then redeploy the API. In the browser,
`GET /api/me` should return `"demo_mode": true` and synthetic workspace IDs.
If a Restaurant or Delivery Partner request still uses a real Supabase UUID
instead of the seeded demo profile ID, the browser is reaching an API with demo
mode disabled or a stale frontend build; do not fix that by granting a real
production role.

For production builds, set `VITE_API_BASE_URL`,
`VITE_SUPABASE_URL`, and `VITE_SUPABASE_ANON_KEY` at build time. The frontend
refuses production builds without those values; only HTTPS API URLs or `/` for
same-origin API routing are accepted.
Tests use an in-memory SQLite database for fast service-level verification:

```sh
cd backend
pip install -e '.[test]'
pytest
```

In development, local evaluation tokens are enabled only when
`ENABLE_EVAL_HOOKS=true`. Staging and production use Supabase JWT verification.

The moving-rider/payment/dispatch simulator is
`cd backend && python scripts/simulate.py`.
For local webhook demonstrations only, `VITE_WEBHOOK_SECRET` may be set in
`frontend/.env.local` and must match the backend `WEBHOOK_SECRET`. This legacy
simulator is development-only; never use its secret as a production payment
flow.

## Environment

| Variable | Purpose |
|---|---|
| `DATABASE_URL` | Async SQLAlchemy DSN; production uses `postgresql+asyncpg` |
| `REDIS_URL` | Redis connection URL |
| `DEMO_MODE` | Enables the isolated open-evaluation environment; defaults to `false` |
| `DEMO_DATABASE_URL` / `DEMO_REDIS_URL` | Optional paired overrides; both blank reuses `DATABASE_URL` and `REDIS_URL` |
| `APP_ENV` | `development`, `staging`, or `production`; non-development modes validate deployment settings |
| `SUPABASE_URL` | Supabase project URL used for JWKS token verification |
| `SUPABASE_JWT_AUDIENCE` | Expected JWT audience (default `authenticated`) |
| `SUPABASE_SERVICE_ROLE_KEY` | Backend-only key for approved workspace role updates |
| `RAZORPAY_KEY_ID` / `RAZORPAY_KEY_SECRET` | Backend credentials for creating INR payment orders |
| `RAZORPAY_WEBHOOK_SECRET` | Razorpay webhook HMAC secret |
| `JWT_SECRET` / `JWT_ALGORITHM` | Local development evaluation-token signing only |
| `WEBHOOK_SECRET` | Local development webhook simulator only |
| `OPENAI_API_KEY` / `GEMINI_API_KEY` | Optional support assistant provider credentials |
| `ENABLE_EVAL_HOOKS` | Enables `/api/eval/actors` |
| `RUN_EMBEDDED_WORKER` | Runs queue and sweeper loops inside the API |
| `CORS_ORIGINS` | Comma-separated browser origins allowed by the API |
| `RATE_LIMIT_ENABLED` | Enables Redis sliding-window request limits |
| `RATE_LIMIT_EVAL_BYPASS` | Bypasses rate limiting for eval routes |
| `RATE_LIMIT_DEFAULT`, `RATE_LIMIT_ORDERS`, `RATE_LIMIT_WEBHOOK`, `RATE_LIMIT_RIDERS` | Per-route window ceilings |
| `RATE_LIMIT_WINDOW_SECONDS` | Sliding-window duration in seconds |

## Tracking and dispatch invariants

`GET /api/orders/{id}/track` sends a `snapshot` immediately, then Redis Pub/Sub
events (`location_update`, `status_update`, `eta_update`) and 15-second
keepalive comments. EventSource clients may pass their JWT as `?token=...`.

Double assignment is prevented by locking the order row before locking rider
and offer rows during acceptance, plus the partial unique index on accepted
offers. Rider capacity is checked and incremented in that same transaction.
Offers expire after 30 seconds; late acceptance returns `OFFER_EXPIRED` and
requeues a still-unassigned ready order.

Ready orders are indexed in Redis GEO and retried when a nearby rider reports a
location. The worker periodically reconciles ready, unassigned orders against
PostgreSQL so a lost Redis queue item is recovered after a worker restart or
Redis interruption. An active offer prevents duplicate dispatch attempts.

Location writes go to Redis in a single pipeline (`GEOADD`, alive TTL, location
hash and supply-cell counters) and do not write each heartbeat to PostgreSQL.
Active order ETA updates are published to the order tracking channel.

## API outline

- `GET /api/me` returns the verified Supabase user ID, selected role, and
  server-granted roles.
- With `DEMO_MODE=true`, `/api/me` returns synthetic workspace identities and
  any authenticated user can select all four workspaces; `/api/admin/demo-users`
  manages access to demo participants only.
- `GET /api/workspace-applications/mine` and the restaurant/rider `POST`
  application endpoints support onboarding.
- `/api/admin/workspace-applications` lets admins review and approve/reject
  workspace applications.
- `POST /api/orders` requires an `Idempotency-Key` and customer JWT. In
  staging/production, send menu item IDs and quantities; the server calculates
  the INR subtotal from its catalog.
- `GET /api/orders` returns orders visible to the authenticated role.
- `GET /restaurants` and `/restaurants/{id}/menu` list restaurants and available items.
- Restaurant owners can update only their own profile and menu; owner identity
  is bound to the approved Supabase user ID.
- `POST /api/admin/restaurants`, `/api/admin/restaurants/{id}/menu`, and
  `PATCH /api/admin/menu/{id}` manage restaurants and server-priced menus.
- `POST /api/admin/riders` provisions a rider profile for a Supabase user ID.
- `POST /api/orders/{id}/status` applies the explicit order state machine.
- `POST /api/riders/{id}/location`, `/offers`, and `/offers/{offer_id}/accept`
  support rider operations.
- `POST /api/payments/orders` creates a Razorpay order for an authenticated
  customer's server-priced order.
- `POST /api/payments/webhook` verifies Razorpay raw-body HMAC signatures,
  deduplicates events, and checks the captured INR amount against the order.
- `POST /api/support/ask` returns live order facts and a persisted delay reason.
- `GET /api/zones/surge?lat=...&lng=...` returns local demand/supply estimates.

Every API error uses `{"error":{"code":"...","message":"...","details":null}}`.
