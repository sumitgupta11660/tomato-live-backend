from django.urls import path
from django.views.generic import RedirectView
from dispatch import views, docs

urlpatterns = [
    path("", RedirectView.as_view(url="/docs", permanent=False)),
    path("docs", docs.docs),
    path("openapi.json", docs.schema),
    path("health", views.health),
    path("api/auth/register", views.register),
    path("api/auth/login", views.login),
    path("api/orders", views.orders),
    path("api/orders/<str:order_id>", views.order_detail),
    path("api/orders/<str:order_id>/status", views.order_status),
    path("api/orders/<str:order_id>/track", views.track),
    path("api/riders/<str:rider_id>/location", views.location),
    path("api/riders/<str:rider_id>/offers", views.offers),
    path("api/riders/<str:rider_id>/offers/<str:offer_id>/accept", views.accept),
    path("api/payments/webhook", views.webhook),
    path("api/support/ask", views.support),
    path("api/ops/delays", views.delays),
    path("api/eval/actors", views.eval_actors),
]
