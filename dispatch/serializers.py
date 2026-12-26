from rest_framework import serializers


class Coordinates(serializers.Serializer):
    lat = serializers.FloatField(min_value=-90, max_value=90)
    lng = serializers.FloatField(min_value=-180, max_value=180)


class Item(serializers.Serializer):
    name = serializers.CharField(max_length=150)
    quantity = serializers.IntegerField(min_value=1, max_value=1000)
    unit_price = serializers.IntegerField(min_value=1, max_value=10000000)


class CreateOrder(serializers.Serializer):
    restaurant_id = serializers.CharField(max_length=36)
    customer_id = serializers.CharField(max_length=36, required=False)
    items = Item(many=True, min_length=1, max_length=100)
    delivery_location = Coordinates()
    total = serializers.IntegerField(min_value=1, required=False)

    def validate(self, data):
        total = sum(i["quantity"] * i["unit_price"] for i in data["items"])
        if "total" in data and data["total"] != total:
            raise serializers.ValidationError("Total does not match items")
        return data


class StatusChange(serializers.Serializer):
    status = serializers.ChoiceField(choices=["ACCEPTED", "READY", "PICKED_UP", "DELIVERED", "CANCELLED"])


class EvalActors(serializers.Serializer):
    riders = serializers.IntegerField(min_value=0, max_value=1000)
    restaurants = serializers.IntegerField(min_value=0, max_value=1000)
    customers = serializers.IntegerField(min_value=0, max_value=1000)
    near = Coordinates()
    rider_capacity = serializers.IntegerField(min_value=1, max_value=100, default=2)


class PaymentData(serializers.Serializer):
    order_id = serializers.CharField(max_length=36)
    amount = serializers.IntegerField(min_value=1)


class PaymentEnvelope(serializers.Serializer):
    id = serializers.CharField(max_length=200)
    type = serializers.ChoiceField(choices=["payment.succeeded"])
    data = PaymentData()


class Ask(serializers.Serializer):
    order_id = serializers.CharField(max_length=36)
    question = serializers.CharField(max_length=1000)


class Register(serializers.Serializer):
    username = serializers.CharField(min_length=3, max_length=150)
    password = serializers.CharField(min_length=10, max_length=128, trim_whitespace=False)


class Login(serializers.Serializer):
    username = serializers.CharField(max_length=150)
    password = serializers.CharField(max_length=128, trim_whitespace=False)
