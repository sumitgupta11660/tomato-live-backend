"""Exercise the public API with moving riders and a stream of orders."""
import argparse
import concurrent.futures
import json
import math
import os
import random
import time
import urllib.error
import urllib.request
import uuid
from .mock_payment import send_payment


def call(base, path, token=None, data=None, headers=None):
    h = {"Content-Type": "application/json", **(headers or {})}
    if token:
        h["Authorization"] = "Bearer " + token
    req = urllib.request.Request(base+path, data=json.dumps(data).encode() if data is not None else None, headers=h)
    with urllib.request.urlopen(req, timeout=20) as response:
        return json.load(response)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default="http://localhost:8000")
    parser.add_argument("--orders", type=int, default=200)
    parser.add_argument("--riders", type=int, default=100)
    parser.add_argument("--seconds", type=int, default=120)
    args = parser.parse_args()
    base = args.url.rstrip("/")
    secret = os.getenv("PAYMENT_SECRET")
    if not secret:
        parser.error("Set PAYMENT_SECRET to match the server")
    near = {"lat": 12.9716, "lng": 77.5946}
    actors = call(base, "/api/eval/actors", data={"riders": args.riders, "restaurants": 1,
        "customers": 1, "near": near, "rider_capacity": 2})
    riders, restaurant, customer = actors["riders"], actors["restaurants"][0], actors["customers"][0]
    rng = random.Random(42)
    positions = [(near["lat"]+rng.uniform(-.008, .008), near["lng"]+rng.uniform(-.008, .008)) for _ in riders]
    def ping(i, tick):
        lat, lng = positions[i]
        loc = {"lat": lat+.0003*math.sin(tick+i), "lng": lng+.0003*math.cos(tick+i)}
        call(base, f"/api/riders/{riders[i]['id']}/location", riders[i]["token"], loc)
    def create(_):
        order = call(base, "/api/orders", customer["token"], {"restaurant_id": restaurant["id"],
            "items": [{"name": "Tomato meal", "quantity": 1, "unit_price": 2500}],
            "delivery_location": {"lat": near["lat"]+.01, "lng": near["lng"]+.01}},
            {"Idempotency-Key": str(uuid.uuid4())})
        send_payment(base, order["id"], order["total"], secret)
        for status in ("ACCEPTED", "READY"):
            call(base, f"/api/orders/{order['id']}/status", restaurant["token"], {"status": status})
        return order["id"]
    accepted = {}
    delivered = set()
    def poll(rider):
        offers = call(base, f"/api/riders/{rider['id']}/offers", rider["token"])["offers"]
        result = []
        for offer in offers:
            try:
                call(base, f"/api/riders/{rider['id']}/offers/{offer['offer_id']}/accept", rider["token"], {})
                result.append((offer["order_id"], rider))
            except urllib.error.HTTPError as exc:
                if exc.code != 409:
                    raise
        return result
    def finish(pair):
        oid, rider = pair
        for status in ("PICKED_UP", "DELIVERED"):
            call(base, f"/api/orders/{oid}/status", rider["token"], {"status": status})
        return oid
    with concurrent.futures.ThreadPoolExecutor(max_workers=32) as pool:
        list(pool.map(lambda i: ping(i, 0), range(len(riders))))
        ids = set(pool.map(create, range(args.orders)))
        start = time.monotonic()
        next_ping = start
        while time.monotonic()-start < args.seconds and delivered != ids:
            now = time.monotonic()
            if now >= next_ping:
                list(pool.map(lambda i: ping(i, int(now-start)), range(len(riders))))
                next_ping = now+5
            for batch in pool.map(poll, riders):
                for oid, rider in batch:
                    if oid in accepted and accepted[oid][0]["id"] != rider["id"]:
                        raise RuntimeError("Double assignment detected")
                    accepted[oid] = (rider, time.monotonic())
            due = [(oid, rider) for oid, (rider, at) in accepted.items()
                   if oid not in delivered and time.monotonic()-at >= 3]
            delivered.update(pool.map(finish, due))
            print(f"created={len(ids)} accepted={len(accepted)} delivered={len(delivered)}", flush=True)
            time.sleep(1)
    if delivered != ids:
        raise SystemExit(f"{len(ids-delivered)} orders remain unfinished")


if __name__ == "__main__":
    main()
