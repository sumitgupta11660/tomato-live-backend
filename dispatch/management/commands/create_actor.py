import getpass
from django.core.management.base import BaseCommand, CommandError
from django.contrib.auth.hashers import make_password
from django.utils import timezone
from dispatch.models import Actor
from dispatch.auth import token_for


class Command(BaseCommand):
    help = "Provision a trusted actor and print a bearer token"

    def add_arguments(self, parser):
        parser.add_argument("role", choices=["customer", "restaurant", "rider", "admin"])
        parser.add_argument("--username", required=True)
        parser.add_argument("--lat", type=float)
        parser.add_argument("--lng", type=float)
        parser.add_argument("--capacity", type=int, default=1)

    def handle(self, *args, **o):
        if (o["lat"] is None) != (o["lng"] is None) or o["capacity"] < 1:
            raise CommandError("Provide both coordinates and a positive capacity")
        if o["lat"] is not None and not (-90 <= o["lat"] <= 90 and -180 <= o["lng"] <= 180):
            raise CommandError("Invalid coordinates")
        if Actor.objects.filter(username=o["username"]).exists():
            raise CommandError("Username already exists")
        password = getpass.getpass("Password: ")
        if len(password) < 10:
            raise CommandError("Password must have at least 10 characters")
        actor = Actor.objects.create(role=o["role"], username=o["username"], password_hash=make_password(password),
            lat=o["lat"], lng=o["lng"], capacity=o["capacity"],
            location_at=timezone.now() if o["lat"] is not None else None)
        self.stdout.write(f"id={actor.id}\ntoken={token_for(actor)}")
