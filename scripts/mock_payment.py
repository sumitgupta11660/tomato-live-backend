"""Send a signed mock payment. Amounts are integer minor currency units."""
import argparse
import hashlib
import hmac
import json
import os
import time
import urllib.request
import uuid


def send_payment(base_url, order_id, amount, secret):
    body = json.dumps({"id": str(uuid.uuid4()), "type": "payment.succeeded",
                       "data": {"order_id": order_id, "amount": amount}},
                      separators=(",", ":")).encode()
    timestamp = str(int(time.time()))
    signature = hmac.new(secret.encode(), timestamp.encode()+b"."+body, hashlib.sha256).hexdigest()
    request = urllib.request.Request(base_url.rstrip("/")+"/api/payments/webhook", data=body,
        headers={"Content-Type": "application/json", "X-Signature": f"t={timestamp},v1={signature}"})
    with urllib.request.urlopen(request, timeout=15) as response:
        return json.load(response)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("order_id")
    parser.add_argument("amount", type=int)
    parser.add_argument("--url", default="http://localhost:8000")
    args = parser.parse_args()
    secret = os.environ.get("PAYMENT_SECRET")
    if not secret:
        parser.error("Set PAYMENT_SECRET to the server's mock payment secret")
    print(send_payment(args.url, args.order_id, args.amount, secret))
