# Cab Booking Platform

Cab Booking Platform is a full-stack ride-booking demo with rider and driver workflows, live location updates, fare estimates, Stripe payment authorization, and ride history.

## Architecture and local setup

- `frontend/` is a Next.js App Router application.
- `backend/` is a FastAPI service using SQLAlchemy, Alembic, PostgreSQL/PostGIS, Redis, and Stripe.
- The frontend talks to the API over HTTP and authenticated WebSockets. Redis supports driver location/presence and cross-worker event delivery; PostgreSQL stores application records.
- `docker compose up --build` starts the database, Redis, API, and frontend. It runs database migrations when the API container starts.

Use Python 3.12+, Node.js, npm, and Docker Compose. Copy `.env.example` to `.env` and set Stripe test keys for payment testing; Stripe is not needed for non-payment flows. `OSRM_URL` is optional: without it, fare estimates use the configured local distance fallback.

```powershell
Copy-Item .env.example .env
# Set STRIPE_SECRET_KEY, STRIPE_WEBHOOK_SECRET, and NEXT_PUBLIC_STRIPE_PUBLISHABLE_KEY in .env for card testing.
docker compose up --build
```

The Compose database is published on `localhost:5434`, Redis on `localhost:6379`, the API on `localhost:8000`, and the frontend on `localhost:3000`. `.env.example` lists the backend and browser-facing configuration; `NEXT_PUBLIC_*` values are embedded at frontend build time, so rebuild after changing them.

## Phase 1: Verify the stack

```powershell
docker compose ps
curl http://localhost:8000/health
docker compose exec db psql -U postgres -d cab_booking -c "\dt"
docker compose exec db psql -U postgres -d cab_booking -c "\d rides"
```

## Phase 2: Authentication and driver profiles

The API provides:

- `POST /api/auth/register`, `POST /api/auth/login`, and `POST /api/auth/refresh`
- `GET /api/auth/me` for the authenticated active user
- `POST /api/drivers/profile`, `GET /api/drivers/profile/me`, and `PATCH /api/drivers/profile/me`

Passwords use Argon2 with hashing and verification offloaded from the event loop. Access tokens are short-lived JWTs; refresh tokens are stored by token ID and rotated once per refresh. Driver profile endpoints require the `DRIVER` role, and clients cannot set verification or online status through profile writes.

Run migrations and integration tests against a dedicated PostgreSQL/PostGIS test database:

```powershell
$env:DATABASE_URL = "postgresql+asyncpg://postgres:postgres@localhost:5434/cab_booking_test"
$env:TEST_DATABASE_URL = $env:DATABASE_URL
$env:TEST_REDIS_URL = "redis://localhost:6379/1"
$env:JWT_SECRET_KEY = "use-a-local-test-secret-at-least-32-characters"
docker compose up -d --wait db redis
docker compose exec db createdb -U postgres cab_booking_test
Set-Location backend
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
.\.venv\Scripts\python.exe -m alembic upgrade head
.\.venv\Scripts\python.exe -m pytest -q
```

The tests use an outer database transaction and roll it back after each test. Their Redis fixture flushes database 1 before and after each test, so reserve that Redis database for testing. Do not point `TEST_DATABASE_URL` at a database containing data you need to preserve.

## Phase 3: fares and live driver locations

The API also provides:

- `POST /api/rides/estimate` for an OSRM road distance, duration, and GeoJSON route when `OSRM_URL` is configured; otherwise it falls back to Haversine distance adjusted by `ROAD_FACTOR` and `AVG_SPEED_KMH`. Fares use `BASE_FARE`, `PER_KM_RATE`, `PER_MINUTE_RATE`, `MINIMUM_FARE`, and `FARE_CURRENCY`.
- `POST /api/drivers/availability` to set a verified driver's online status; the initial GPS coordinates are optional.
- `POST /api/drivers/location` to refresh Redis GEO coordinates and the presence heartbeat; PostGIS location snapshots are throttled by `DRIVER_LOCATION_DB_SYNC_SECONDS`.
- `GET /api/drivers/nearby?lat=...&lng=...` for distance-sorted online drivers with fresh heartbeat keys.

Redis stores GPS points as `(longitude, latitude)`. Nearby queries remove GEO and availability members whose per-driver heartbeat key has expired. The pytest fixture uses Redis database 1 and flushes it before and after each integration test; keep that database reserved for tests.

## Phase 5: payment authorization and capture

Ride requests create a `PENDING_PAYMENT` ride and a Stripe PaymentIntent configured for manual capture. The rider confirms the PaymentIntent using the returned `client_secret`; only after Stripe's `payment_intent.amount_capturable_updated` webhook is verified does the ride transition to `REQUESTED` and become available for driver acceptance. Webhook event IDs are persisted to prevent duplicate processing. Completion captures the authorization, while eligible rider cancellations release it; a driver cancellation before trip start requeues the ride. `OFFER_TIMEOUT_SECS` controls how long an offer batch remains open before a subsequent active-ride poll dispatches to unoffered nearby drivers.

Configure `STRIPE_SECRET_KEY`, `STRIPE_WEBHOOK_SECRET`, and `STRIPE_CURRENCY` in `.env`. Register `POST /api/webhooks/stripe` as a Stripe webhook endpoint and subscribe it to `payment_intent.amount_capturable_updated`, `payment_intent.payment_failed`, and `payment_intent.canceled`. The webhook must be delivered with its original request body and `Stripe-Signature` header for signature verification. Payment summaries are available to ride participants at `GET /api/rides/{ride_id}/payment`.

## Phase 6: real-time ride updates

Authenticated clients connect to `/ws/driver?token=<access-token>` or `/ws/rider?token=<access-token>`. WebSocket messages use a `type`, UTC `timestamp`, and `payload` envelope. Connections receive `connection.ready` with their active ride snapshot; Redis Pub/Sub carries driver offers, accepted-ride details, GPS updates, and ride status changes between application workers. Driver sockets accept `driver.location_update` and `ping` messages.

## Phase 7: frontend and full-stack demo

The Next.js App Router application is in `frontend/`. It provides role-based rider and driver dashboards, Leaflet/OpenStreetMap pin selection and live driver markers, Stripe PaymentElement authorization, reconnecting authenticated WebSockets, a driver trip simulator, history/receipt views, and ride ratings.

### Run the complete stack with Docker Compose

```powershell
Copy-Item .env.example .env
# Set STRIPE_SECRET_KEY, STRIPE_WEBHOOK_SECRET, and NEXT_PUBLIC_STRIPE_PUBLISHABLE_KEY in .env for card testing.
docker compose up --build
```

Open `http://localhost:3000`; the API health check is at `http://localhost:8000/health`. Compose publishes its PostGIS database on host port `5434` to avoid colliding with local PostgreSQL on `5432` and the Phase 2 test database on `5433`. Compose waits for PostGIS and Redis before starting the API, then waits for API health before starting the frontend. The public API and WebSocket URLs are build arguments because Next.js embeds `NEXT_PUBLIC_*` values into the browser bundle. Change these values and rebuild the frontend if the browser reaches the stack at a different host.

Use your Stripe test keys for local payment testing. In a separate terminal, install and authenticate the Stripe CLI, then forward Stripe's signed webhooks to the API:

```powershell
stripe listen --forward-to localhost:8000/api/webhooks/stripe
```

Copy the `whsec_...` secret printed by `stripe listen` into `STRIPE_WEBHOOK_SECRET`, then restart the backend. Use Stripe's documented test card in the checkout form; an authorization remains a hold until the driver completes the ride.

### Run the frontend outside Docker

```powershell
Copy-Item frontend/.env.example frontend/.env.local
Set-Location frontend
npm ci
npm run dev
```

Set the `NEXT_PUBLIC_API_URL`, `NEXT_PUBLIC_WS_URL`, and `NEXT_PUBLIC_STRIPE_PUBLISHABLE_KEY` values in `frontend/.env.local`. The backend must allow the frontend origin through `CORS_ORIGINS` (comma-separated origins; default includes localhost ports 3000).

### Frontend checks

```powershell
Set-Location frontend
npm ci
npm run lint
npm run typecheck
npm run build
```

### Backend checks and offline migration generation

From `backend/`, use the project virtual environment created above:

```powershell
.\.venv\Scripts\python.exe -m compileall -q app alembic tests
.\.venv\Scripts\python.exe -m pip check
.\.venv\Scripts\python.exe -m alembic upgrade head --sql
```

The app's location pins are selected on the map and are not geocoded addresses. Driver availability requires a verified driver account to receive offers. In this MVP, newly created driver profiles currently default to verified; implement an actual verification/approval process before production use. Never use the example database password or development JWT secret in a public deployment.
