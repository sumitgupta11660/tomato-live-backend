import hashlib
import hmac
import json
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from unittest import skipUnless
from django.db import connection, close_old_connections, connections, transaction
from django.test import TestCase, TransactionTestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient
from .auth import token_for
from .models import Actor, Order, Offer, Job, Event
from .services import dispatch_order, expire_offer, accept_offer
from .management.commands.dispatch_worker import run_one
from .errors import Problem


def actor(role, lat=12.97, lng=77.59, capacity=1):
    return Actor.objects.create(role=role, lat=lat, lng=lng, capacity=capacity, location_at=timezone.now())


def client_for(a):
    c = APIClient()
    c.credentials(HTTP_AUTHORIZATION="Bearer " + token_for(a))
    return c


def payload(restaurant):
    return {"restaurant_id": restaurant.id, "items": [{"name": "Meal", "quantity": 2, "unit_price": 2500}],
            "delivery_location": {"lat": 12.98, "lng": 77.60}}


def ready_order(customer, restaurant, key):
    return Order.objects.create(customer=customer, restaurant=restaurant, total=5000, paid=True,
        status="READY", items=[], delivery_lat=12.98, delivery_lng=77.60, idempotency_key=key, request_hash=key)


@override_settings(PAYMENT_SECRET="test-secret", EVAL_ENABLED=True)
class ApiTests(TransactionTestCase):
    def setUp(self):
        self.customer = actor("customer")
        self.restaurant = actor("restaurant")
        self.rider = actor("rider", capacity=2)
        self.c = client_for(self.customer)
        self.r = client_for(self.restaurant)
        self.d = client_for(self.rider)

    def create(self, key="key"):
        return self.c.post("/api/orders", payload(self.restaurant), format="json", HTTP_IDEMPOTENCY_KEY=key)

    def pay(self, order_id, event_id="evt1", amount=5000, secret="test-secret"):
        raw = json.dumps({"id": event_id, "type": "payment.succeeded",
                          "data": {"order_id": order_id, "amount": amount}}).encode()
        t = str(int(time.time()))
        sig = hmac.new(secret.encode(), t.encode()+b"."+raw, hashlib.sha256).hexdigest()
        return APIClient().post("/api/payments/webhook", raw, content_type="application/json",
                                HTTP_X_SIGNATURE=f"t={t},v1={sig}")

    def test_idempotency_roles_payment_and_state(self):
        res = self.create()
        self.assertEqual(res.status_code, 201)
        oid = res.data["id"]
        self.assertEqual(self.create().data["id"], oid)
        changed = payload(self.restaurant)
        changed["items"][0]["quantity"] = 3
        self.assertEqual(self.c.post("/api/orders", changed, format="json", HTTP_IDEMPOTENCY_KEY="key").status_code, 409)
        url = f"/api/orders/{oid}/status"
        self.assertEqual(self.r.post(url, {"status": "ACCEPTED"}, format="json").status_code, 409)
        self.assertEqual(self.pay(oid, secret="forged").status_code, 401)
        self.assertEqual(self.pay(oid, amount=1).status_code, 409)
        self.assertEqual(self.pay(oid).status_code, 200)
        self.assertEqual(self.pay(oid).status_code, 409)
        self.assertEqual(self.r.post(url, {"status": "DELIVERED"}, format="json").status_code, 403)
        self.assertEqual(self.r.post(url, {"status": "ACCEPTED"}, format="json").status_code, 200)
        self.assertEqual(self.r.post(url, {"status": "READY"}, format="json").status_code, 200)
        self.assertFalse(Offer.objects.exists())
        self.assertTrue(run_one())
        offer = Offer.objects.get(order_id=oid)
        accept = f"/api/riders/{self.rider.id}/offers/{offer.id}/accept"
        self.assertEqual(self.d.post(accept).status_code, 200)
        self.assertEqual(self.d.post(accept).status_code, 409)
        self.assertEqual(self.d.post(url, {"status": "PICKED_UP"}, format="json").status_code, 200)
        self.assertEqual(self.d.post(url, {"status": "DELIVERED"}, format="json").status_code, 200)
        self.rider.refresh_from_db()
        self.assertEqual(self.rider.reserved, 0)

    def test_tracking_support_and_access(self):
        order = ready_order(self.customer, self.restaurant, "track")
        with transaction.atomic():
            dispatch_order(order.id)
            offer = Offer.objects.get(order=order)
            accept_offer(self.rider.id, offer.id)
        response = self.d.post(f"/api/riders/{self.rider.id}/location", {"lat": 12.971, "lng": 77.591}, format="json")
        self.assertEqual(response.status_code, 200)
        self.assertTrue(Event.objects.filter(order=order).exists())
        stream = self.c.get(f"/api/orders/{order.id}/track")
        self.assertEqual(stream["Content-Type"], "text/event-stream")
        self.assertIn(b"eta_seconds", next(iter(stream.streaming_content)))
        stream.close()
        ask = self.c.post("/api/support/ask", {"order_id": order.id, "question": "Why is it late?"}, format="json")
        self.assertEqual(ask.data["tools"]["get_order_tracking"]["status"], "READY")
        self.assertIn("get_delay_reason", ask.data["tools"])
        stranger = client_for(actor("customer"))
        self.assertEqual(stranger.get(f"/api/orders/{order.id}").status_code, 403)
        self.assertEqual(self.c.post(f"/api/riders/{self.rider.id}/location", {"lat": 1, "lng": 1}, format="json").status_code, 403)

    def test_expiry_reassign_and_offline(self):
        second = actor("rider", lat=12.971)
        order = ready_order(self.customer, self.restaurant, "expiry")
        with transaction.atomic():
            dispatch_order(order.id)
        offer = Offer.objects.get(order=order)
        self.assertEqual(offer.rider_id, self.rider.id)
        Offer.objects.filter(pk=offer.id).update(expires_at=timezone.now()-timedelta(seconds=1))
        with transaction.atomic(), self.assertRaises(Problem):
            accept_offer(self.rider.id, offer.id)
        with transaction.atomic():
            expire_offer(offer.id)
            dispatch_order(order.id)
        new_offer = Offer.objects.get(order=order, state="PENDING")
        self.assertEqual(new_offer.rider_id, second.id)
        self.rider.refresh_from_db()
        self.assertEqual(self.rider.reserved, 0)
        Actor.objects.filter(pk=self.rider.id).update(location_at=timezone.now()-timedelta(seconds=61))
        Actor.objects.filter(pk=second.id).update(location_at=timezone.now()-timedelta(seconds=61))
        other = ready_order(self.customer, self.restaurant, "offline")
        with transaction.atomic():
            dispatch_order(other.id)
        self.assertFalse(Offer.objects.filter(order=other).exists())

    def test_eval_and_validation(self):
        response = APIClient().post("/api/eval/actors", {"riders": 2, "restaurants": 1, "customers": 1,
            "near": {"lat": 12.9, "lng": 77.5}, "rider_capacity": 2}, format="json")
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.data["riders"][0]["capacity"], 2)
        self.assertEqual(self.d.post(f"/api/riders/{self.rider.id}/location", {"lat": 99, "lng": 0}, format="json").status_code, 400)
        self.assertEqual(APIClient().get("/openapi.json").json()["openapi"], "3.0.3")
        self.assertEqual(APIClient().get(f"/api/orders/{self.customer.id}").status_code, 401)

    def test_cancel_releases_reservation(self):
        order = ready_order(self.customer, self.restaurant, "cancel")
        with transaction.atomic():
            dispatch_order(order.id)
        response = self.r.post(f"/api/orders/{order.id}/status", {"status": "CANCELLED"}, format="json")
        self.assertEqual(response.status_code, 200)
        self.rider.refresh_from_db()
        self.assertEqual(self.rider.reserved, 0)
        self.assertEqual(Offer.objects.get(order=order).state, "CANCELLED")


@skipUnless(connection.vendor == "postgresql", "Requires PostgreSQL row locks")
class DispatchRaceTests(TransactionTestCase):
    def test_parallel_dispatch_respects_capacity_and_single_offer(self):
        customer, restaurant = actor("customer"), actor("restaurant")
        riders = [actor("rider", lat=12.97+i*0.0001, capacity=2) for i in range(5)]
        orders = [ready_order(customer, restaurant, str(i)) for i in range(30)]
        def dispatch(oid):
            close_old_connections()
            try:
                with transaction.atomic():
                    dispatch_order(oid)
            finally:
                connections.close_all()
        with ThreadPoolExecutor(max_workers=12) as pool:
            list(pool.map(dispatch, [o.id for o in orders] * 2))
        self.assertLessEqual(Offer.objects.filter(state="PENDING").count(), 10)
        for rider in riders:
            rider.refresh_from_db()
            self.assertLessEqual(rider.reserved, rider.capacity)
            self.assertEqual(rider.reserved, Offer.objects.filter(rider=rider, state="PENDING").count())
        self.assertEqual(Offer.objects.filter(state="PENDING").values("order").distinct().count(),
                         Offer.objects.filter(state="PENDING").count())

    def test_parallel_accept_only_one_wins(self):
        customer, restaurant, rider = actor("customer"), actor("restaurant"), actor("rider")
        order = ready_order(customer, restaurant, "accept-race")
        with transaction.atomic():
            dispatch_order(order.id)
        offer = Offer.objects.get(order=order)
        def accept_once(_):
            close_old_connections()
            try:
                with transaction.atomic():
                    accept_offer(rider.id, offer.id)
                return True
            except Problem:
                return False
            finally:
                connections.close_all()
        with ThreadPoolExecutor(max_workers=8) as pool:
            self.assertEqual(sum(pool.map(accept_once, range(8))), 1)
