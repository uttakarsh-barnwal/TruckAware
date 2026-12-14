"""DRF serializers for trips API request validation."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from rest_framework import serializers


class GeocodeQuerySerializer(serializers.Serializer):
    """Validate GET /api/geocode/?q= query parameter."""

    q = serializers.CharField(min_length=3, trim_whitespace=True)


class LocationSerializer(serializers.Serializer):
    """Validate an origin or destination location object."""

    label = serializers.CharField(min_length=1, max_length=300, trim_whitespace=True)
    lat = serializers.FloatField(min_value=-90.0, max_value=90.0)
    lon = serializers.FloatField(min_value=-180.0, max_value=180.0)


class AwareDateTimeField(serializers.DateTimeField):
    """DateTimeField that rejects naive ISO-8601 strings lacking a timezone offset."""

    def to_internal_value(self, value: object) -> datetime:
        if isinstance(value, str):
            try:
                parsed = datetime.fromisoformat(value)
            except ValueError:
                parsed = None
            if parsed is not None and (parsed.tzinfo is None or parsed.utcoffset() is None):
                raise serializers.ValidationError(
                    "departure_time must include a timezone offset (ISO-8601)."
                )
        return super().to_internal_value(value)


class PlanTripSerializer(serializers.Serializer):
    """Validate POST /api/plan-trip/ request payload."""

    origin = LocationSerializer()
    destination = LocationSerializer()
    departure_time = AwareDateTimeField()
    load_weight_lb = serializers.IntegerField(min_value=0, max_value=150_000)
    sample_interval_miles = serializers.ChoiceField(choices=[10, 25, 50], default=25)

    def validate_departure_time(self, value: datetime) -> datetime:
        """Ensure departure_time is timezone-aware, >= now - 1h, and <= now + 14d."""
        if value.tzinfo is None or value.utcoffset() is None:
            raise serializers.ValidationError(
                "departure_time must be timezone-aware (ISO-8601 with offset)."
            )

        now_utc = datetime.now(UTC)
        value_utc = value.astimezone(UTC)
        if value_utc < now_utc - timedelta(hours=1):
            raise serializers.ValidationError(
                "departure_time cannot be more than 1 hour in the past."
            )
        if value_utc > now_utc + timedelta(days=14):
            raise serializers.ValidationError(
                "departure_time must be within 14 days of the current time."
            )
        return value_utc
