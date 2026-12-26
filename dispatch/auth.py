import datetime
import jwt
from django.conf import settings
from django.utils import timezone
from rest_framework.authentication import BaseAuthentication
from rest_framework.exceptions import AuthenticationFailed
from .models import Actor
from .errors import fail


def token_for(actor):
    now = timezone.now()
    return jwt.encode({"sub": actor.id, "role": actor.role, "iss": settings.JWT_ISSUER,
                       "iat": now, "exp": now + datetime.timedelta(hours=24)},
                      settings.SECRET_KEY, algorithm="HS256")


class JWTAuthentication(BaseAuthentication):
    def authenticate_header(self, request):
        return "Bearer"

    def authenticate(self, request):
        header = request.headers.get("Authorization", "")
        if not header:
            return None
        parts = header.split()
        if len(parts) != 2 or parts[0].lower() != "bearer":
            raise AuthenticationFailed("Expected a bearer token")
        try:
            claims = jwt.decode(parts[1], settings.SECRET_KEY, algorithms=["HS256"],
                                issuer=settings.JWT_ISSUER, options={"require": ["sub", "exp", "iss"]})
            actor = Actor.objects.get(pk=claims["sub"])
            if claims.get("role") != actor.role:
                raise ValueError("Role changed")
        except (jwt.PyJWTError, Actor.DoesNotExist, ValueError):
            raise AuthenticationFailed("Invalid or expired token")
        return actor, claims


def require_role(actor, *roles):
    if actor.role not in roles:
        fail(403, "forbidden", "Role is not permitted")


def self_or_admin(actor, actor_id, role):
    if actor.role != "admin" and (actor.role != role or actor.id != actor_id):
        fail(403, "forbidden", "This resource belongs to another actor")


def order_access(actor, order):
    if actor.role == "admin" or (actor.role == "customer" and order.customer_id == actor.id) or (
        actor.role == "restaurant" and order.restaurant_id == actor.id) or (
        actor.role == "rider" and order.rider_id == actor.id):
        return
    fail(403, "forbidden", "Order is not accessible")
