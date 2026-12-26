import hashlib
import hmac
import json
import random
import time
from datetime import timedelta
from django.conf import settings
from django.contrib.auth.hashers import make_password, check_password
from django.db import IntegrityError, transaction, close_old_connections
from django.http import StreamingHttpResponse
from django.utils import timezone
from rest_framework.decorators import api_view, permission_classes, authentication_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from . import serializers as s
from .auth import token_for, require_role, self_or_admin, order_access
from .errors import fail
from .models import Actor, Order, Offer, Event, PaymentEvent
from .services import (digest, order_json, locked_order, change_status, emit, snapshot,
                       accept_offer)


def validate(cls, data):
    serializer = cls(data=data)
    serializer.is_valid(raise_exception=True)
    return serializer.validated_data


def get_order(order_id):
    try:
        return Order.objects.get(pk=order_id)
    except Order.DoesNotExist:
        fail(404, "not_found", "Order not found")


@api_view(["GET"])
@authentication_classes([])
@permission_classes([AllowAny])
def health(request):
    from django.db import connection
    with connection.cursor() as cursor:
        cursor.execute("SELECT 1")
    return Response({"status": "ok"})


@api_view(["POST"])
@authentication_classes([])
@permission_classes([AllowAny])
def register(request):
    data = validate(s.Register, request.data)
    try:
        actor = Actor.objects.create(username=data["username"], password_hash=make_password(data["password"]), role="customer")
    except IntegrityError:
        fail(409, "username_exists", "Username is already registered")
    return Response({"id": actor.id, "token": token_for(actor)}, status=201)


@api_view(["POST"])
@authentication_classes([])
@permission_classes([AllowAny])
def login(request):
    data = validate(s.Login, request.data)
    actor = Actor.objects.filter(username=data["username"]).first()
    if not actor or not check_password(data["password"], actor.password_hash):
        fail(401, "invalid_credentials", "Invalid username or password")
    return Response({"id": actor.id, "token": token_for(actor), "role": actor.role})


@api_view(["POST"])
def orders(request):
    require_role(request.user, "customer", "admin")
    key = request.headers.get("Idempotency-Key", "")
    if not key or len(key) > 200:
        fail(400, "idempotency_key_required", "Provide an Idempotency-Key of at most 200 characters")
    data = validate(s.CreateOrder, request.data)
    customer_id = data.get("customer_id", request.user.id)
    if request.user.role == "customer" and customer_id != request.user.id:
        fail(403, "forbidden", "Cannot order for another customer")
    fingerprint = digest(data)
    with transaction.atomic():
        if not Actor.objects.filter(pk=customer_id, role="customer").exists():
            fail(404, "not_found", "Customer not found")
        if not Actor.objects.filter(pk=data["restaurant_id"], role="restaurant").exists():
            fail(404, "not_found", "Restaurant not found")
        existing = Order.objects.filter(customer_id=customer_id, idempotency_key=key).first()
        if existing:
            if existing.request_hash != fingerprint:
                fail(409, "idempotency_conflict", "Key was used with a different request")
            return Response(order_json(existing))
        loc = data["delivery_location"]
        # get_or_create handles simultaneous inserts using the unique constraint.
        order, created = Order.objects.get_or_create(customer_id=customer_id, idempotency_key=key,
            defaults={"restaurant_id": data["restaurant_id"], "items": data["items"],
                      "total": sum(i["quantity"] * i["unit_price"] for i in data["items"]),
                      "delivery_lat": loc["lat"], "delivery_lng": loc["lng"], "request_hash": fingerprint})
        if order.request_hash != fingerprint:
            fail(409, "idempotency_conflict", "Key was used with a different request")
        if created:
            emit(order)
    return Response(order_json(order), status=201 if created else 200)


@api_view(["GET"])
def order_detail(request, order_id):
    order = get_order(order_id)
    order_access(request.user, order)
    return Response(order_json(order))


@api_view(["POST"])
def order_status(request, order_id):
    status = validate(s.StatusChange, request.data)["status"]
    with transaction.atomic():
        order = locked_order(order_id)
        order_access(request.user, order)
        role = request.user.role
        permitted = (role == "admin" or
            (role == "restaurant" and status in ["ACCEPTED", "READY", "CANCELLED"]) or
            (role == "rider" and status in ["PICKED_UP", "DELIVERED"]) or
            (role == "customer" and status == "CANCELLED" and order.status in ["PLACED", "ACCEPTED"]))
        if not permitted:
            fail(403, "forbidden", "Role cannot perform this transition")
        change_status(order, status)
    return Response(order_json(order))


@api_view(["POST"])
def location(request, rider_id):
    self_or_admin(request.user, rider_id, "rider")
    loc = validate(s.Coordinates, request.data)
    with transaction.atomic():
        try:
            rider = Actor.objects.select_for_update().get(pk=rider_id, role="rider")
        except Actor.DoesNotExist:
            fail(404, "not_found", "Rider not found")
        rider.lat, rider.lng, rider.location_at = loc["lat"], loc["lng"], timezone.now()
        rider.save(update_fields=["lat", "lng", "location_at"])
    # Release the rider lock before acquiring order locks, matching dispatch lock order.
    order_ids = list(Order.objects.filter(rider_id=rider_id, status__in=["READY", "PICKED_UP"])
                     .values_list("id", flat=True))
    for order_id in order_ids:
        with transaction.atomic():
            order = locked_order(order_id)
            if order.rider_id == rider_id and order.status in ["READY", "PICKED_UP"]:
                emit(order)
    return Response({"id": rider_id, "location": loc, "at": rider.location_at.isoformat()})


@api_view(["GET"])
def offers(request, rider_id):
    self_or_admin(request.user, rider_id, "rider")
    if not Actor.objects.filter(pk=rider_id, role="rider").exists():
        fail(404, "not_found", "Rider not found")
    rows = Offer.objects.filter(rider_id=rider_id, state="PENDING", expires_at__gt=timezone.now())
    return Response({"offers": [{"offer_id": o.id, "order_id": o.order_id} for o in rows]})


@api_view(["POST"])
def accept(request, rider_id, offer_id):
    self_or_admin(request.user, rider_id, "rider")
    with transaction.atomic():
        order = accept_offer(rider_id, offer_id)
    return Response(order_json(order))


@api_view(["POST"])
@authentication_classes([])
@permission_classes([AllowAny])
def webhook(request):
    raw = request.body
    if not settings.PAYMENT_SECRET:
        fail(503, "payment_unconfigured", "Payment webhook is not configured")
    try:
        parts = dict(p.split("=", 1) for p in request.headers.get("X-Signature", "").split(","))
        timestamp = int(parts["t"])
        signature = parts["v1"]
        expected = hmac.new(settings.PAYMENT_SECRET.encode(), str(timestamp).encode() + b"." + raw, hashlib.sha256).hexdigest()
        valid = abs(time.time() - timestamp) <= 300 and hmac.compare_digest(expected, signature)
    except (KeyError, ValueError):
        valid = False
    if not valid:
        fail(401, "invalid_signature", "Invalid or expired webhook signature")
    data = validate(s.PaymentEnvelope, request.data)
    body_hash = hashlib.sha256(raw).hexdigest()
    try:
        with transaction.atomic():
            order = locked_order(data["data"]["order_id"])
            if PaymentEvent.objects.filter(pk=data["id"]).exists():
                fail(409, "replayed_event", "Payment event was already processed")
            if order.total != data["data"]["amount"]:
                fail(409, "amount_mismatch", "Payment amount does not match order total")
            if order.status == "CANCELLED":
                fail(409, "order_cancelled", "Order has been cancelled")
            PaymentEvent.objects.create(id=data["id"], order=order, body_hash=body_hash)
            order.paid = True
            order.save(update_fields=["paid"])
    except IntegrityError:
        fail(409, "replayed_event", "Payment event was already processed")
    return Response({"received": True})


@api_view(["GET"])
def track(request, order_id):
    order = get_order(order_id)
    order_access(request.user, order)
    last = request.headers.get("Last-Event-ID")
    if last is not None and (not last.isdigit() or len(last) > 18):
        fail(400, "invalid_event_id", "Last-Event-ID must be an integer")
    def stream():
        cursor = int(last) if last else 0
        if not last:
            cursor = Event.objects.filter(order_id=order_id).order_by("-id").values_list("id", flat=True).first() or 0
            yield "event: snapshot\ndata: " + json.dumps(snapshot(get_order(order_id))) + "\n\n"
        try:
            while True:
                close_old_connections()
                rows = list(Event.objects.filter(order_id=order_id, id__gt=cursor).order_by("id")[:100])
                for event in rows:
                    cursor = event.id
                    yield f"id: {cursor}\nevent: tracking\ndata: {json.dumps(event.payload)}\n\n"
                if not rows:
                    yield ": keepalive\n\n"
                    time.sleep(1)
        finally:
            close_old_connections()
    response = StreamingHttpResponse(stream(), content_type="text/event-stream")
    response["Cache-Control"] = "no-cache"
    response["X-Accel-Buffering"] = "no"
    return response


@api_view(["POST"])
@authentication_classes([])
@permission_classes([AllowAny])
def eval_actors(request):
    if not settings.EVAL_ENABLED:
        fail(404, "not_found", "Evaluation hooks are disabled")
    data = validate(s.EvalActors, request.data)
    result = {"riders": [], "restaurants": [], "customers": []}
    with transaction.atomic():
        for plural, role in [("riders", "rider"), ("restaurants", "restaurant"), ("customers", "customer")]:
            for _ in range(data[plural]):
                near = data["near"]
                actor = Actor.objects.create(role=role, lat=near["lat"], lng=near["lng"],
                    location_at=timezone.now(), capacity=data["rider_capacity"] if role == "rider" else 1)
                entry = {"id": actor.id, "token": token_for(actor)}
                if role == "rider":
                    entry["capacity"] = actor.capacity
                result[plural].append(entry)
    return Response(result, status=201)


@api_view(["POST"])
def support(request):
    from .support import answer
    data = validate(s.Ask, request.data)
    order = get_order(data["order_id"])
    order_access(request.user, order)
    return Response(answer(order.id, data["question"]))


@api_view(["GET"])
def delays(request):
    from .support import delay_reason
    require_role(request.user, "admin")
    rows = Order.objects.exclude(status__in=["DELIVERED", "CANCELLED"]).order_by("created_at")[:500]
    return Response({"orders": [{"order_id": o.id, "reason": delay_reason(o)} for o in rows]})
