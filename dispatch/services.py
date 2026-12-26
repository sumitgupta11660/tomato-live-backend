import hashlib
import json
import math
from datetime import timedelta
from django.conf import settings
from django.db import connection, transaction
from django.db.models import F
from django.utils import timezone
from .models import Actor, Order, Offer, Job, Event
from .errors import fail

EARTH_KM = 6371.0088


def distance(lat1, lng1, lat2, lng2):
    a, b = math.radians(lat1), math.radians(lat2)
    dlat, dlng = b - a, math.radians(lng2 - lng1)
    h = math.sin(dlat / 2) ** 2 + math.cos(a) * math.cos(b) * math.sin(dlng / 2) ** 2
    return 2 * EARTH_KM * math.asin(min(1, math.sqrt(h)))


def digest(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def enqueue(kind, target, when=None):
    Job.objects.create(kind=kind, target=target, run_at=when or timezone.now())


def snapshot(order):
    rider = order.rider if order.rider_id else None
    location = None
    eta = None
    if rider and rider.lat is not None:
        location = {"lat": rider.lat, "lng": rider.lng, "at": rider.location_at.isoformat() if rider.location_at else None}
        if rider.location_at and timezone.now() - rider.location_at < timedelta(seconds=settings.OFFLINE_SECONDS):
            if order.status == "PICKED_UP":
                target = (order.delivery_lat, order.delivery_lng)
                extra = 0
            elif order.status == "READY":
                restaurant = order.restaurant
                target = (restaurant.lat, restaurant.lng)
                extra = 120 + (distance(*target, order.delivery_lat, order.delivery_lng) / 18 * 3600
                               if target[0] is not None and target[1] is not None else 0)
            else:
                target, extra = (None, None), 0
            if target[0] is not None and target[1] is not None:
                eta = math.ceil(distance(rider.lat, rider.lng, *target) / 18 * 3600 + extra)
            elif order.status == "READY":
                eta = None
    return {"order_id": order.id, "status": order.status, "rider_id": order.rider_id,
            "location": location, "eta_seconds": eta}


def emit(order):
    Event.objects.create(order=order, payload=snapshot(order))


def order_json(order):
    return {"id": order.id, "status": order.status, "total": order.total, "paid": order.paid,
            "customer_id": order.customer_id, "restaurant_id": order.restaurant_id,
            "rider_id": order.rider_id, "items": order.items,
            "delivery_location": {"lat": order.delivery_lat, "lng": order.delivery_lng},
            "created_at": order.created_at.isoformat(), "updated_at": order.updated_at.isoformat()}


def locked_order(order_id):
    try:
        return Order.objects.select_for_update().get(pk=order_id)
    except Order.DoesNotExist:
        fail(404, "not_found", "Order not found")


def release(rider_id):
    rider = Actor.objects.select_for_update().get(pk=rider_id)
    if rider.reserved <= 0:
        raise RuntimeError("Reservation counter underflow")
    rider.reserved -= 1
    rider.save(update_fields=["reserved"])


def change_status(order, new_status):
    allowed = {"PLACED": {"ACCEPTED", "CANCELLED"}, "ACCEPTED": {"READY", "CANCELLED"},
               "READY": {"PICKED_UP", "CANCELLED"}, "PICKED_UP": {"DELIVERED"}}
    if new_status not in allowed.get(order.status, set()):
        fail(409, "illegal_transition", f"Cannot move {order.status} to {new_status}")
    if new_status == "ACCEPTED" and not order.paid:
        fail(409, "payment_required", "Payment must succeed before acceptance")
    if new_status == "PICKED_UP" and not order.rider_id:
        fail(409, "rider_required", "A rider must accept first")
    if new_status == "CANCELLED":
        for offer in Offer.objects.filter(order=order, state="PENDING"):
            release(offer.rider_id)
            offer.state = "CANCELLED"
            offer.save(update_fields=["state"])
        if order.rider_id:
            release(order.rider_id)
            Offer.objects.filter(order=order, state="ACCEPTED").update(state="CANCELLED")
            order.rider_id = None
    if new_status == "DELIVERED":
        release(order.rider_id)
        Offer.objects.filter(order=order, state="ACCEPTED").update(state="COMPLETED")
    order.status = new_status
    order.updated_at = timezone.now()
    order.save()
    emit(order)
    if new_status == "READY":
        enqueue("dispatch", order.id)


def nearby(order, now):
    restaurant = order.restaurant
    if restaurant.lat is None or restaurant.lng is None:
        return []
    lat, lng = restaurant.lat, restaurant.lng
    radius = settings.DISPATCH_RADIUS_KM
    delta_lat = math.degrees(radius / EARTH_KM)
    # Longitude bounds become unbounded near the poles or across the date line.
    ratio = math.sin(radius / EARTH_KM) / max(0.000001, math.cos(math.radians(lat)))
    delta_lng = 180 if ratio >= 1 else math.degrees(math.asin(ratio))
    qs = Actor.objects.filter(role="rider", location_at__gte=now - timedelta(seconds=settings.OFFLINE_SECONDS),
                              reserved__lt=F("capacity"), lat__isnull=False, lng__isnull=False,
                              lat__gte=lat-delta_lat, lat__lte=lat+delta_lat)
    if delta_lng < 180 and -180 <= lng-delta_lng and lng+delta_lng <= 180:
        if connection.vendor == "postgresql":
            # Matches the GiST expression index installed by migration 0002.
            qs = qs.extra(where=["point(lng, lat) <@ box(point(%s,%s),point(%s,%s))"],
                          params=[lng-delta_lng, lat-delta_lat, lng+delta_lng, lat+delta_lat])
        else:
            qs = qs.filter(lng__gte=lng-delta_lng, lng__lte=lng+delta_lng)
    recent = Offer.objects.filter(order=order, created_at__gte=now-timedelta(minutes=2)).values("rider_id")
    qs = qs.exclude(id__in=recent)
    ranked = [(distance(lat, lng, r.lat, r.lng), r.id) for r in qs.only("id", "lat", "lng")]
    return [rid for d, rid in sorted(ranked) if d <= radius]


def dispatch_order(order_id):
    # Caller owns a transaction. All mutations acquire order before rider locks.
    order = locked_order(order_id)
    if order.status != "READY" or order.rider_id or not order.paid:
        return
    if Offer.objects.filter(order=order, state="PENDING").exists():
        return
    now = timezone.now()
    for rider_id in nearby(order, now):
        rider = Actor.objects.select_for_update(skip_locked=connection.vendor == "postgresql").filter(
            pk=rider_id, reserved__lt=F("capacity"),
            location_at__gte=now-timedelta(seconds=settings.OFFLINE_SECONDS)).first()
        if not rider:
            continue
        # Location may have changed between ranking and locking.
        if distance(order.restaurant.lat, order.restaurant.lng, rider.lat, rider.lng) > settings.DISPATCH_RADIUS_KM:
            continue
        rider.reserved += 1
        rider.save(update_fields=["reserved"])
        expiry = now + timedelta(seconds=settings.OFFER_SECONDS)
        offer = Offer.objects.create(order=order, rider=rider, expires_at=expiry)
        enqueue("expire", offer.id, expiry)
        return
    enqueue("dispatch", order.id, now + timedelta(seconds=2))


def expire_offer(offer_id):
    ref = Offer.objects.filter(pk=offer_id).values("order_id").first()
    if not ref:
        return
    order = locked_order(ref["order_id"])
    offer = Offer.objects.get(pk=offer_id)
    if offer.state != "PENDING" or offer.expires_at > timezone.now():
        return
    release(offer.rider_id)
    offer.state = "EXPIRED"
    offer.save(update_fields=["state"])
    if order.status == "READY" and not order.rider_id:
        enqueue("dispatch", order.id)


def accept_offer(rider_id, offer_id):
    ref = Offer.objects.filter(pk=offer_id, rider_id=rider_id).values("order_id").first()
    if not ref:
        fail(404, "not_found", "Offer not found")
    order = locked_order(ref["order_id"])
    rider = Actor.objects.select_for_update().get(pk=rider_id)
    offer = Offer.objects.get(pk=offer_id)
    if offer.state != "PENDING" or offer.expires_at <= timezone.now():
        fail(409, "offer_expired", "Offer is no longer available")
    if order.status != "READY" or order.rider_id or not order.paid:
        fail(409, "offer_unavailable", "Order is no longer available")
    if not rider.location_at or timezone.now()-rider.location_at >= timedelta(seconds=settings.OFFLINE_SECONDS):
        fail(409, "rider_offline", "Rider location is stale")
    offer.state = "ACCEPTED"
    offer.save(update_fields=["state"])
    order.rider_id = rider_id
    order.updated_at = timezone.now()
    order.save(update_fields=["rider_id", "updated_at"])
    emit(order)
    return order
