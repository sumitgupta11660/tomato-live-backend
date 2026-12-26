import uuid
from django.db import models
from django.db.models import Q, F
from django.utils import timezone


def new_id():
    return str(uuid.uuid4())


class Actor(models.Model):
    id = models.CharField(primary_key=True, max_length=36, default=new_id, editable=False)
    role = models.CharField(max_length=16)
    username = models.CharField(max_length=150, unique=True, null=True)
    password_hash = models.CharField(max_length=256, default="!")
    lat = models.FloatField(null=True)
    lng = models.FloatField(null=True)
    location_at = models.DateTimeField(null=True)
    capacity = models.PositiveIntegerField(default=1)
    reserved = models.PositiveIntegerField(default=0)

    @property
    def is_authenticated(self):
        return True

    class Meta:
        constraints = [models.CheckConstraint(condition=Q(reserved__lte=F("capacity")), name="actor_capacity_bound")]


class Order(models.Model):
    id = models.CharField(primary_key=True, max_length=36, default=new_id, editable=False)
    customer = models.ForeignKey(Actor, on_delete=models.PROTECT, related_name="customer_orders")
    restaurant = models.ForeignKey(Actor, on_delete=models.PROTECT, related_name="restaurant_orders")
    rider = models.ForeignKey(Actor, null=True, on_delete=models.PROTECT, related_name="rider_orders")
    status = models.CharField(max_length=16, default="PLACED")
    paid = models.BooleanField(default=False)
    total = models.PositiveBigIntegerField()
    items = models.JSONField(default=list)
    delivery_lat = models.FloatField()
    delivery_lng = models.FloatField()
    idempotency_key = models.CharField(max_length=200)
    request_hash = models.CharField(max_length=64)
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(default=timezone.now)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["customer", "idempotency_key"], name="unique_customer_key")]


class Offer(models.Model):
    id = models.CharField(primary_key=True, max_length=36, default=new_id, editable=False)
    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name="offers")
    rider = models.ForeignKey(Actor, on_delete=models.PROTECT, related_name="offers")
    state = models.CharField(max_length=16, default="PENDING")
    expires_at = models.DateTimeField()
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["order"], condition=Q(state="PENDING"), name="one_pending_offer"),
            models.UniqueConstraint(fields=["order"], condition=Q(state="ACCEPTED"), name="one_accepted_offer"),
        ]


class Job(models.Model):
    kind = models.CharField(max_length=20)
    target = models.CharField(max_length=36)
    run_at = models.DateTimeField(default=timezone.now, db_index=True)
    attempts = models.PositiveIntegerField(default=0)
    last_error = models.TextField(blank=True)


class Event(models.Model):
    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name="events")
    payload = models.JSONField()
    created_at = models.DateTimeField(default=timezone.now)


class PaymentEvent(models.Model):
    id = models.CharField(primary_key=True, max_length=200)
    order = models.ForeignKey(Order, on_delete=models.PROTECT)
    body_hash = models.CharField(max_length=64)
    created_at = models.DateTimeField(default=timezone.now)
