from django.http import JsonResponse, HttpResponse
from rest_framework import serializers
from . import serializers as s


def field_schema(field):
    if isinstance(field, serializers.ListSerializer):
        return {"type": "array", "items": field_schema(field.child)}
    if isinstance(field, serializers.Serializer):
        return object_schema(field)
    if isinstance(field, serializers.ChoiceField):
        return {"type": "string", "enum": list(field.choices)}
    if isinstance(field, serializers.IntegerField):
        result = {"type": "integer"}
    elif isinstance(field, serializers.FloatField):
        result = {"type": "number", "format": "double"}
    else:
        result = {"type": "string"}
    for attr, key in [("min_value", "minimum"), ("max_value", "maximum"),
                      ("min_length", "minLength"), ("max_length", "maxLength")]:
        value = getattr(field, attr, None)
        if value is not None:
            result[key] = value
    return result


def object_schema(serializer):
    fields = serializer.fields
    return {"type": "object", "properties": {k: field_schema(v) for k, v in fields.items()},
            "required": [k for k, v in fields.items() if v.required]}


def schema(request):
    routes = [
        ("/api/auth/register", "post", "Register a customer", s.Register, False),
        ("/api/auth/login", "post", "Get a bearer token", s.Login, False),
        ("/api/orders", "post", "Create an order", s.CreateOrder, True),
        ("/api/orders/{order_id}", "get", "Read an order", None, True),
        ("/api/orders/{order_id}/status", "post", "Change order status", s.StatusChange, True),
        ("/api/orders/{order_id}/track", "get", "Stream tracking events using SSE", None, True),
        ("/api/riders/{rider_id}/location", "post", "Update rider location", s.Coordinates, True),
        ("/api/riders/{rider_id}/offers", "get", "List pending offers", None, True),
        ("/api/riders/{rider_id}/offers/{offer_id}/accept", "post", "Accept an offer", None, True),
        ("/api/payments/webhook", "post", "Receive a signed payment event", s.PaymentEnvelope, False),
        ("/api/support/ask", "post", "Ask grounded order support", s.Ask, True),
        ("/api/ops/delays", "get", "Classify active order delays", None, True),
        ("/api/eval/actors", "post", "Create evaluation actors when enabled", s.EvalActors, False),
        ("/health", "get", "Database health", None, False),
    ]
    paths = {}
    for path, method, description, body, secured in routes:
        params = [{"name": part.split("}")[0], "in": "path", "required": True,
                   "schema": {"type": "string"}} for part in path.split("{")[1:]]
        if path == "/api/orders":
            params.append({"name": "Idempotency-Key", "in": "header", "required": True,
                           "schema": {"type": "string", "maxLength": 200}})
        if path == "/api/payments/webhook":
            params.append({"name": "X-Signature", "in": "header", "required": True, "schema": {"type": "string"}})
        content_type = "text/event-stream" if path.endswith("/track") else "application/json"
        operation = {"summary": description, "parameters": params,
            "security": [{"bearerAuth": []}] if secured else [],
            "responses": {"200": {"description": "Success", "content": {content_type: {"schema": {}}}},
                          "201": {"description": "Created"}, "400": {"description": "Invalid request"},
                          "401": {"description": "Unauthorized"}, "403": {"description": "Forbidden"},
                          "409": {"description": "Conflict"}}}
        if body:
            operation["requestBody"] = {"required": True, "content": {
                "application/json": {"schema": object_schema(body())}}}
        paths.setdefault(path, {})[method] = operation
    return JsonResponse({"openapi": "3.0.3", "info": {"title": "Tomato Live", "version": "1.0.0"},
        "paths": paths, "components": {"securitySchemes": {"bearerAuth": {"type": "http", "scheme": "bearer",
        "bearerFormat": "JWT"}}}})


def docs(request):
    return HttpResponse("""<!doctype html><html><head><meta charset="utf-8"><title>Tomato Live API</title>
<link rel="stylesheet" href="https://unpkg.com/swagger-ui-dist@5/swagger-ui.css"></head>
<body><h1>Tomato Live API</h1><p><a href="/openapi.json">OpenAPI JSON</a></p><div id="swagger-ui"></div>
<script src="https://unpkg.com/swagger-ui-dist@5/swagger-ui-bundle.js"></script>
<script>if(window.SwaggerUIBundle) SwaggerUIBundle({url:'/openapi.json',dom_id:'#swagger-ui'});</script>
</body></html>""")
