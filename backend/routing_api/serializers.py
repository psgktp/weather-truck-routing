"""Request serializers and validation for routing_api."""

from __future__ import annotations

from datetime import timedelta
from math import isfinite

from django.utils import timezone
from rest_framework import serializers

ALLOWED_CHECKPOINT_INTERVALS = (10, 25, 50)
MAX_LOAD_WEIGHT_LBS = 150000.0


class GeocodeQuerySerializer(serializers.Serializer):
    q = serializers.CharField(
        required=True,
        allow_blank=False,
        trim_whitespace=True,
        min_length=2,
        max_length=200,
        error_messages={
            "required": "Query parameter 'q' is required.",
            "blank": "Query parameter 'q' cannot be blank.",
            "min_length": "Query parameter 'q' must be at least 2 characters.",
        },
    )


class FiniteFloatField(serializers.FloatField):
    def to_internal_value(self, data):
        value = super().to_internal_value(data)
        if not isfinite(value):
            self.fail("invalid")
        return value


class LocationPointSerializer(serializers.Serializer):
    name = serializers.CharField(
        required=True,
        allow_blank=False,
        trim_whitespace=True,
        max_length=255,
    )
    latitude = FiniteFloatField(required=True, min_value=-90.0, max_value=90.0)
    longitude = FiniteFloatField(required=True, min_value=-180.0, max_value=180.0)


class ExplicitTimezoneDateTimeField(serializers.DateTimeField):
    """DateTimeField that preserves naive datetimes so missing timezone can be rejected."""

    def enforce_timezone(self, value):
        return value


class RouteRequestSerializer(serializers.Serializer):
    origin = LocationPointSerializer(required=True)
    destination = LocationPointSerializer(required=True)
    departure_time = ExplicitTimezoneDateTimeField(required=True)
    load_weight_lbs = FiniteFloatField(
        required=True,
        min_value=0.0,
        max_value=MAX_LOAD_WEIGHT_LBS,
        error_messages={
            "min_value": "Load weight cannot be negative.",
            "max_value": f"Load weight cannot exceed {int(MAX_LOAD_WEIGHT_LBS)} lbs.",
        },
    )
    checkpoint_interval_miles = serializers.IntegerField(required=True)

    def validate_departure_time(self, value):
        if value.tzinfo is None or value.utcoffset() is None:
            raise serializers.ValidationError(
                "Departure time must include an explicit timezone offset (e.g. '2026-12-17T08:00:00-06:00' or 'Z')."
            )
        if value < timezone.now() - timedelta(minutes=1):
            raise serializers.ValidationError(
                "Departure time cannot be in the past."
            )
        return value

    def validate_checkpoint_interval_miles(self, value):
        if value not in ALLOWED_CHECKPOINT_INTERVALS:
            raise serializers.ValidationError(
                "Checkpoint interval must be one of: 10, 25, or 50 miles."
            )
        return value

    def validate(self, attrs):
        origin = attrs["origin"]
        destination = attrs["destination"]
        if (
            abs(origin["latitude"] - destination["latitude"]) < 1e-5
            and abs(origin["longitude"] - destination["longitude"]) < 1e-5
        ):
            raise serializers.ValidationError(
                "Origin and destination coordinates cannot be identical."
            )
        return attrs


class CorridorRouteSerializer(serializers.Serializer):
    route_id = serializers.CharField(required=True, allow_blank=False, max_length=64)
    coordinates = serializers.ListField(
        required=True,
        min_length=2,
        max_length=10000,
        child=serializers.ListField(
            child=serializers.FloatField(),
            min_length=2,
            max_length=2,
        ),
    )

    def validate_coordinates(self, coords):
        for idx, pair in enumerate(coords):
            lon, lat = pair[0], pair[1]
            if not (-180.0 <= lon <= 180.0) or not (-90.0 <= lat <= 90.0):
                raise serializers.ValidationError(
                    f"Coordinate at index {idx} is out of valid bounds (lon: [-180,180], lat: [-90,90])."
                )
        return coords


class CorridorForecastRequestSerializer(serializers.Serializer):
    reference_time = ExplicitTimezoneDateTimeField(required=True)
    routes = CorridorRouteSerializer(many=True, required=True, allow_empty=False, max_length=5)

    def validate_reference_time(self, value):
        if value.tzinfo is None or value.utcoffset() is None:
            raise serializers.ValidationError(
                "Forecast reference time must include an explicit timezone offset."
            )
        if value < timezone.now() - timedelta(hours=1):
            raise serializers.ValidationError(
                "Forecast reference time cannot be more than 1 hour in the past."
            )
        return value

