"""Read-only support tools. The response is rendered from tool results."""
import json
import os
import urllib.request
from django.utils import timezone
from .models import Order
from .services import snapshot


def delay_reason(order):
    age = (timezone.now() - order.updated_at).total_seconds()
    if order.status in ("DELIVERED", "CANCELLED"):
        return "completed" if order.status == "DELIVERED" else "cancelled"
    if not order.paid:
        return "awaiting_payment"
    if order.status == "PLACED":
        return "restaurant_acceptance_overdue" if age > 300 else "awaiting_restaurant"
    if order.status == "ACCEPTED":
        return "preparation_overdue" if age > 1200 else "preparing"
    if order.status == "READY":
        if not order.rider_id:
            return "dispatch_overdue" if age > 120 else "awaiting_rider"
        if not order.rider.location_at or (timezone.now()-order.rider.location_at).total_seconds() >= 60:
            return "rider_location_stale"
        return "rider_heading_to_pickup"
    if order.status == "PICKED_UP":
        return "delivery_overdue" if age > 1800 else "en_route"
    return "unknown"


def get_order_tracking(order_id):
    order = Order.objects.select_related("rider", "restaurant").get(pk=order_id)
    return snapshot(order)


def get_delay_reason(order_id):
    order = Order.objects.select_related("rider").get(pk=order_id)
    return {"reason": delay_reason(order)}


TOOLS = {"get_order_tracking": get_order_tracking, "get_delay_reason": get_delay_reason}


def select_tools(question):
    # Optional OpenAI-compatible tool selection. Order IDs are injected server-side.
    endpoint = os.getenv("SUPPORT_MODEL_URL")
    key = os.getenv("SUPPORT_MODEL_KEY")
    model = os.getenv("SUPPORT_MODEL")
    if endpoint and key and model:
        definitions = [{"type": "function", "function": {
            "name": name, "description": description,
            "parameters": {"type": "object", "properties": {}, "additionalProperties": False}
        }} for name, description in [
            ("get_order_tracking", "Read current order status, rider location and ETA"),
            ("get_delay_reason", "Read the classified reason for a potential delay")]]
        payload = {"model": model, "messages": [
            {"role": "system", "content": "Choose tools to answer the order question. Call the relevant tools."},
            {"role": "user", "content": question}], "tools": definitions, "tool_choice": "required"}
        req = urllib.request.Request(endpoint, data=json.dumps(payload).encode(), headers={
            "Authorization": "Bearer " + key, "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=8) as response:
                calls = json.load(response)["choices"][0]["message"]["tool_calls"]
            names = [c["function"]["name"] for c in calls if c["function"]["name"] in TOOLS]
            if names:
                return list(dict.fromkeys(["get_order_tracking"] + names))
        except (OSError, ValueError, KeyError, IndexError, TypeError):
            pass
    q = question.lower()
    return ["get_order_tracking", "get_delay_reason"] if any(
        word in q for word in ("late", "delay", "why", "overdue")) else ["get_order_tracking"]


def answer(order_id, question):
    names = select_tools(question)
    results = {name: TOOLS[name](order_id) for name in names}
    tracking = results["get_order_tracking"]
    message = f"Your order status is {tracking['status']}."
    if tracking["eta_seconds"] is not None:
        message += f" Estimated time remaining is {tracking['eta_seconds']} seconds."
    if "get_delay_reason" in results:
        reason = results["get_delay_reason"]["reason"].replace("_", " ")
        message += f" Current operational classification is {reason}."
    return {"answer": message, "tools": results}
