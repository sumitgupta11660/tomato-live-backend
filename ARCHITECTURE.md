# Tomato Live architecture

## Components

The Django REST API validates JWTs, role permissions and request bodies. PostgreSQL
stores actors, orders, payment events, offers, jobs and tracking events. A separate
worker process consumes the durable job queue. On Render, a supervisor runs the
worker alongside Gunicorn in the same web service.

## Order lifecycle

An idempotency key is unique per customer. Repeated identical requests return the
existing order and conflicting requests receive a 409. A signed payment webhook
checks the raw body, timestamp, amount and event ID. The restaurant can accept
only paid orders. The legal sequence is PLACED, ACCEPTED, READY, PICKED_UP and
DELIVERED. Cancellation before pickup releases any reservation.

## Dispatch and concurrency

Moving to READY creates a job in the same database transaction. Workers claim due
jobs with PostgreSQL row locks and SKIP LOCKED. Dispatch locks the order, finds
fresh riders within the radius using a GiST bounding-box index, ranks them by
great-circle distance and locks the selected rider before reserving capacity.
Database constraints limit pending and accepted offers per order and bound the
rider's reservation count. A 30-second expiry job releases the reservation and
queues another search. Acceptance checks the deadline under the order lock.

## Tracking and support

Location pings update one rider row. Riders without a ping for 60 seconds are
excluded from dispatch. Active orders receive durable tracking events. The SSE
endpoint streams snapshots and events, with Last-Event-ID replay. ETA uses
great-circle distance and an assumed speed. Support tools read the same order
data and classify delays from status, elapsed time and rider freshness. An optional
model selects tools, while responses are rendered from their results.

## Deployment and limitations

The Render blueprint provisions PostgreSQL and a web service. The evaluation hook
is enabled for assignment testing and the webhook uses the requested test secret.
Disable the hook and rotate secrets before handling real data. Free Render
PostgreSQL expires after 30 days and free web services spin down when idle.
Production deployment needs durable paid infrastructure, monitoring, event
retention and a trusted menu pricing integration.
