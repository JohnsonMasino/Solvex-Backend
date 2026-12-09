from rest_framework import serializers

from .models import PurchasedEmail


class EligibleSignalSerializer(serializers.Serializer):
    """The single signal (and price) the admin assigned to the logged-in user."""

    id = serializers.IntegerField(
        source="signal", help_text="Signal id, 1 to 10. Same ids the frontend used before."
    )
    name = serializers.CharField(source="signal_name", help_text="e.g. `Volatility Expansion`.")
    description = serializers.CharField(source="signal_description")
    tier = serializers.CharField(
        source="signal_tier",
        help_text="Bronze, Silver, Gold, Platinum, Sapphire, Emerald, Ruby, Amethyst, Diamond or "
                  "Royal Diamond. Map it to your colour/icon.",
    )
    price = serializers.FloatField(
        source="amount", help_text="USD amount set by the admin for THIS user. A JSON number, e.g. 1500.0."
    )


class EligibilityDataSerializer(serializers.Serializer):
    eligible = serializers.BooleanField(help_text="true = open the page, false = show `message` and go to dashboard.")
    message = serializers.CharField(help_text="User-facing text. Safe to show in a toast / modal as-is.")
    signal = EligibleSignalSerializer(
        allow_null=True,
        help_text="The signal to display. `null` when `eligible` is false.",
    )


class EligibilityEnvelopeSerializer(serializers.Serializer):
    success = serializers.BooleanField(default=True)
    message = serializers.CharField()
    data = EligibilityDataSerializer()


class PurchasedEmailSerializer(serializers.ModelSerializer):
    purchased_at = serializers.DateTimeField(source="created_at", read_only=True)

    class Meta:
        model = PurchasedEmail
        fields = ["email", "purchased_at"]
        read_only_fields = fields


class PurchasesDataSerializer(serializers.Serializer):
    count = serializers.IntegerField(help_text="Number of active purchased emails.")
    purchased = serializers.BooleanField(
        help_text="true if the LOGGED-IN user's own email is on the purchased list."
    )
    emails = PurchasedEmailSerializer(many=True)


class PurchasesEnvelopeSerializer(serializers.Serializer):
    success = serializers.BooleanField(default=True)
    message = serializers.CharField()
    data = PurchasesDataSerializer()