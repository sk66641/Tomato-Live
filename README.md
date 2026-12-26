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
The production Docker image does not run migrations at startup; run
`cd backend && alembic upgrade head` once as a release step before starting
the API.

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
against the project's JWKS and requires the `authenticated` audience. Users
without an `app_metadata.tomato_role` are treated as customers; explicitly
assign `restaurant`, `rider`, or `admin` using a trusted server-side Supabase
Admin API process or auth hook. Never let users set elevated roles in
`user_metadata` or from the browser. A role change takes effect after the user
refreshes their token or signs in again.

If `GET /api/me` returns `401`, check that the backend `SUPABASE_URL` and
frontend `VITE_SUPABASE_URL` point to the same Supabase project, then sign out
and sign in again to get a fresh access token. A `403` indicates the token has
an unsupported explicit `tomato_role`; correct it through a trusted
server-side process. `user_metadata` and the Supabase user's `provider`
metadata do not assign an application role.

### Google sign-in

In Google Cloud Console, create an OAuth client ID for a web application. In
Supabase Dashboard, enable Google under **Authentication → Providers → Google**
and enter the Google client ID and client secret. Add the Supabase callback URI
shown in that provider's setup to the Google OAuth client's authorized redirect
URIs; it has the form
`https://<project-ref>.supabase.co/auth/v1/callback`.

In **Authentication → URL Configuration**, add each frontend origin to the
redirect URL allow list, including the production frontend origin and any local
development origin. The frontend redirects back to its current origin after
Google authentication. Google OAuth users without an explicitly assigned role receive
the default customer role; restaurant, rider, and admin roles still require
trusted server-side assignment.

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
the corresponding Supabase user UUIDs. Customers can then browse available
menu items, place orders, and pay through Razorpay Checkout. New signups must
be assigned a server-managed application role before they can use the API.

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
| `APP_ENV` | `development`, `staging`, or `production`; non-development modes validate deployment settings |
| `SUPABASE_URL` | Supabase project URL used for JWKS token verification |
| `SUPABASE_JWT_AUDIENCE` | Expected JWT audience (default `authenticated`) |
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

- `GET /api/me` returns the verified Supabase user ID and server-managed role.
- `POST /api/orders` requires an `Idempotency-Key` and customer JWT. In
  staging/production, send menu item IDs and quantities; the server calculates
  the INR subtotal from its catalog.
- `GET /api/orders` returns orders visible to the authenticated role.
- `GET /api/restaurants` and `/api/restaurants/{id}/menu` list restaurants and available items.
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
