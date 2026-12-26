# Tomato Live

An order dispatch and live tracking backend built with Django REST Framework and PostgreSQL. The API and a separate queue consumer share one codebase. No dispatch work runs in an HTTP request.

## Run with Docker

```bash
docker compose up --build
```

Open [API documentation](http://localhost:8000/docs) or [OpenAPI JSON](http://localhost:8000/openapi.json). The development Compose configuration enables the evaluation hook and uses the requested mock webhook secret. Do not expose this configuration to the internet.

For a public deployment set a strong unique `JWT_SECRET`, `PAYMENT_SECRET`, `PGPASSWORD`, and `ALLOWED_HOSTS`, set `ENVIRONMENT=production` and `EVAL_ENABLED=false`, and place the API behind HTTPS. For an isolated evaluator deployment enable `EVAL_ENABLED=true` and set `PAYMENT_SECRET=whsec_aiopen_r2_test`. The test secret is public and must never be used for real payments. Compose provides a single-host deployment. Run migrations as a release step when deploying multiple web replicas.

## Run locally

Python 3.13 and PostgreSQL 17 are recommended.

```bash
python -m venv .venv
# Activate the environment for your shell
python -m pip install -r requirements.txt
python manage.py migrate
python manage.py runserver
# In a second terminal with the same environment
python manage.py dispatch_worker
```

Without `PGHOST`, Django uses a local SQLite file for exploration. PostgreSQL is required for the row-locking concurrency guarantees and spatial index. Set `PGHOST`, `PGPORT`, `PGDATABASE`, `PGUSER`, and `PGPASSWORD` in both terminals to use PostgreSQL. Set `PAYMENT_SECRET` and `EVAL_ENABLED=true` for evaluation. Environment variables are read from the process environment. The application does not automatically load .env files outside Compose.

## API flow

All protected endpoints require `Authorization: Bearer <JWT>`. Customers can register at `POST /api/auth/register` with `username` and `password`. Use `POST /api/auth/login` to obtain a token. Provision trusted restaurant, rider and admin accounts with the management command below. Restaurant coordinates identify the pickup point. A rider must send location pings to stay online.

```bash
python manage.py create_actor restaurant --username kitchen --lat 12.9716 --lng 77.5946
python manage.py create_actor rider --username rider1 --capacity 2
python manage.py create_actor admin --username operator
```

The command prompts for a password and prints the actor ID and a 24-hour bearer token. Store tokens securely.

1. `POST /api/orders` as a customer with an `Idempotency-Key` header and the body below. Prices and totals are integer minor currency units. The server computes the total from item quantities and unit prices. This assignment uses a mock menu, so prices are supplied by the caller. A production integration should price against a trusted restaurant catalog.

```json
{
  "restaurant_id": "<restaurant-id>",
  "items": [{"name": "Tomato meal", "quantity": 2, "unit_price": 2500}],
  "delivery_location": {"lat": 12.98, "lng": 77.60}
}
```

2. Send a signed payment event to `POST /api/payments/webhook`. The mock provider can do this with `python -m scripts.mock_payment <order-id> <total>` after setting `PAYMENT_SECRET`. The event body contains `id`, `type: payment.succeeded`, and `data` with `order_id` and `amount`. Sign the exact raw body using `X-Signature: t=<unix seconds>,v1=<hex HMAC-SHA256(secret, t + "." + raw_body)>`. Signatures older than five minutes and duplicate event IDs are rejected.
3. The restaurant posts `{"status":"ACCEPTED"}` and then `{"status":"READY"}` to `POST /api/orders/:id/status`. The worker offers the order to a nearby rider.
4. The rider posts `{"lat":12.9716,"lng":77.5946}` to `POST /api/riders/:id/location` every five seconds and polls `GET /api/riders/:id/offers`. Accept with `POST /api/riders/:id/offers/:offerId/accept`. The assigned rider posts `PICKED_UP` and `DELIVERED` to the status endpoint.
5. Customers read `GET /api/orders/:id` and stream `GET /api/orders/:id/track` with their bearer token. The stream emits a snapshot followed by numbered tracking events. Reconnect with `Last-Event-ID` to replay events. For browser clients use a fetch-based SSE client that can send Authorization headers.

```bash
curl -N -H "Authorization: Bearer $TOKEN" http://localhost:8000/api/orders/$ORDER_ID/track
```

`POST /api/support/ask` accepts `{"order_id":"...","question":"Why is it late?"}`. Read-only tools fetch tracking and delay classifications from the database. Responses are rendered from tool results. By default a local intent router selects tools. To use an OpenAI-compatible tool-calling model, set `SUPPORT_MODEL_URL` to the chat completions endpoint, `SUPPORT_MODEL_KEY`, and `SUPPORT_MODEL`. Only the question and tool definitions are sent to that provider. If it is unavailable, the local router handles the request. Admins can inspect `GET /api/ops/delays`.

Errors have the shape `{"error":{"code":"...","message":"...","details":null}}`. Repeating an order with the same customer, key and body returns the existing order. Reusing the key with a different body returns 409. Order totals and webhook amounts use the same units.

## Dispatch and tracking guarantees

- The state sequence is PLACED → ACCEPTED → READY → PICKED_UP → DELIVERED. Payment must succeed before acceptance. A customer can cancel before READY. The restaurant or admin can cancel before pickup. Cancellation releases reservations.
- READY inserts a durable job in the same transaction as the state change. Workers claim due jobs with PostgreSQL `FOR UPDATE SKIP LOCKED`. Processing and job deletion commit together. Failed jobs retry after five seconds.
- A worker locks the order, ranks fresh riders by great-circle distance within the configured radius, then locks the selected rider and rechecks capacity. A reservation is made when the offer is issued. The order and rider locks serialize competing workers. Partial unique indexes enforce one pending and one accepted offer per order. A database check bounds the reservation counter by capacity.
- An offer expires after 30 seconds. A scheduled job releases its reservation and dispatches again, excluding riders offered that order in the last two minutes. Acceptance checks the deadline while holding the order lock, so a late acceptance returns 409 even if the expiry job has not run yet. If no rider is available, dispatch retries after two seconds.
- The latest location is one row per rider. A PostgreSQL GiST index on the rider's longitude and latitude filters the search bounding box. Exact great-circle distance ranks the candidates. Riders with no ping for 60 seconds are excluded automatically. Pings update only location columns and append events for active assigned orders.
- Tracking events are durable and ordered by database ID. SSE polls for new events once per second and sends keepalives. ETA uses straight-line distance at 18 km/h with a two-minute pickup allowance before pickup. It is an estimate and does not account for traffic or road networks. A stale rider has no ETA.
- Capacity can exceed one, allowing multiple active reservations. Route optimization and surge pricing are not implemented.

The queue and event log are PostgreSQL tables. This keeps the system deployable without a separate broker. At larger scale, move the event fanout to a pub/sub service, partition or expire old event rows, and consider a dedicated location store. SSE consumes a server thread per connection in this implementation. Size the thread pool and database connection budget for the expected number of concurrent viewers. Location updates are not retained as a full historical trail.

## Evaluation and load simulation

With `EVAL_ENABLED=true`, `POST /api/eval/actors` accepts the following body and returns rider, restaurant and customer IDs and JWTs. This unauthenticated endpoint is for an isolated test environment only.

```json
{"riders":100,"restaurants":1,"customers":1,"near":{"lat":12.9716,"lng":77.5946},"rider_capacity":2}
```

Run the simulator against the running API and worker. It sends signed payments, moves riders, accepts offers and completes orders.

```bash
# Set PAYMENT_SECRET in the environment to match the server
python -m scripts.simulate --orders 200 --riders 100 --seconds 120
python -m scripts.simulate --orders 300 --riders 100 --seconds 120
```

The simulation creates orders concurrently, then tracks completion. The time limit applies to the completion phase. It detects conflicting assignments and exits nonzero if orders remain unfinished.

## Tests

```bash
python manage.py test dispatch
```

The suite covers authorization, idempotency, payment signatures and replays, state transitions, expiry, offline riders, SSE, and support. PostgreSQL additionally runs threaded dispatch and acceptance races. Set the PostgreSQL environment variables before running tests. The database user must be allowed to create the test database. CI runs the PostgreSQL suite on every push and pull request.
