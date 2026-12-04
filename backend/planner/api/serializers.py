from __future__ import annotations

import math
from datetime import UTC, datetime, timedelta

from django.conf import settings
from rest_framework import serializers

from .. import addons as addon_registry
from ..addons import Addons, HosChoice
from ..domain.geometry import haversine_mi
from ..domain.hos import HosState
from ..domain.models import Place, TripRequest

MAX_LOAD_LB = 80_000


class PlaceSerializer(serializers.Serializer):
    lat = serializers.FloatField(min_value=-90, max_value=90)
    lon = serializers.FloatField(min_value=-180, max_value=180)
    label = serializers.CharField(max_length=200, required=False, allow_blank=True, default="")

    def validate(self, attrs):
        if not all(math.isfinite(attrs[k]) for k in ("lat", "lon")):
            raise serializers.ValidationError("Coordinates must be finite numbers.")
        return attrs


class AwareDateTimeField(serializers.DateTimeField):
    def enforce_timezone(self, value: datetime) -> datetime:
        if value.tzinfo is None:
            self.fail("naive")
        return super().enforce_timezone(value)

    default_error_messages = {
        **serializers.DateTimeField.default_error_messages,
        "naive": "Include a timezone offset (e.g. 2026-12-03T14:00:00Z).",
    }


class _Toggle(serializers.Serializer):
    enabled = serializers.BooleanField()


class HosSerializer(_Toggle):
    driven_today_h = serializers.FloatField(min_value=0, max_value=11, default=0)
    window_used_h = serializers.FloatField(min_value=0, max_value=14, default=0)
    since_break_h = serializers.FloatField(min_value=0, max_value=8, default=0)
    cycle_used_h = serializers.FloatField(min_value=0, max_value=70, default=0)
    cycle = serializers.ChoiceField(choices=["70_8", "60_7"], default="70_8")
    placement = serializers.ChoiceField(choices=["weather", "latest"], default="weather")

    def validate(self, attrs):
        errors = {}
        for k in ("driven_today_h", "window_used_h", "since_break_h", "cycle_used_h"):
            if not math.isfinite(attrs[k]):
                raise serializers.ValidationError({k: ["Must be a finite number."]})
            attrs[k] = round(float(attrs[k]) * 4) / 4
        if attrs["window_used_h"] < attrs["driven_today_h"]:
            errors["window_used_h"] = ["Can't be less than the hours driven today."]
        if attrs["since_break_h"] > attrs["driven_today_h"]:
            errors["since_break_h"] = ["Can't be more than the hours driven today."]
        if attrs["cycle"] == "60_7" and attrs["cycle_used_h"] > 60:
            errors["cycle_used_h"] = ["Must be at most 60 for the 60-hour cycle."]
        if errors:
            raise serializers.ValidationError(errors)
        return attrs


class AddonsSerializer(serializers.Serializer):
    hos = HosSerializer(required=False)
    parking = _Toggle(required=False)
    departure_window = _Toggle(required=False)
    night = _Toggle(required=False)

    def to_internal_value(self, data):
        if isinstance(data, dict):
            unknown = sorted(set(data) - set(self.fields))
            if unknown:
                raise serializers.ValidationError({k: ["Unknown add-on."] for k in unknown})
        return super().to_internal_value(data)

    def validate(self, attrs):
        errors = {}
        offered = addon_registry.offered()
        on = {k for k, v in attrs.items() if v.get("enabled")}
        for k in on - set(offered):
            errors[k] = ["This add-on isn't available here."]
        for k in on:
            for need in addon_registry.ADDONS[k][1]:
                if need not in on:
                    errors[k] = [f"Needs the {need} add-on."]
        if errors:
            raise serializers.ValidationError(errors)
        return attrs

    @staticmethod
    def to_addons(attrs: dict) -> Addons:
        on = {k: v for k, v in attrs.items() if v.get("enabled")}
        hos = None
        if "hos" in on:
            h = on["hos"]
            hos = HosChoice(
                HosState(
                    driven_s=h["driven_today_h"] * 3600,
                    window_s=h["window_used_h"] * 3600,
                    since_break_s=h["since_break_h"] * 3600,
                    cycle_used_s=h["cycle_used_h"] * 3600,
                    cycle=h["cycle"],
                ),
                h["placement"],
            )
        return Addons(hos=hos, parking="parking" in on, departure_window="departure_window" in on, night="night" in on)


class TripPlanRequestSerializer(serializers.Serializer):
    origin = PlaceSerializer()
    destination = PlaceSerializer()
    departure = AwareDateTimeField()
    # 0 is an empty truck (driving back to base): a real trip, light by the load rules.
    load_lb = serializers.IntegerField(min_value=0, max_value=MAX_LOAD_LB)
    interval_mi = serializers.ChoiceField(choices=[10, 25, 50])
    addons = AddonsSerializer(required=False)

    def validate_departure(self, value: datetime) -> datetime:
        now = datetime.now(UTC)
        if value < now - timedelta(hours=1):
            raise serializers.ValidationError("Departure can't be more than an hour in the past.")
        if value > now + timedelta(days=7):
            raise serializers.ValidationError("Departure must be within the next 7 days (forecast range).")
        return value

    def validate(self, attrs):
        o, d = attrs["origin"], attrs["destination"]
        gc = haversine_mi((o["lat"], o["lon"]), (d["lat"], d["lon"]))
        if gc < 1:
            raise serializers.ValidationError({"destination": ["Destination must be at least 1 mile from origin."]})
        if gc > settings.PLANNER["MAX_ROUTE_MI"]:
            raise serializers.ValidationError(
                {"destination": [f"Trips are limited to {settings.PLANNER['MAX_ROUTE_MI']:,} miles."]}
            )
        return attrs

    def to_trip_request(self) -> TripRequest:
        v = self.validated_data
        return TripRequest(
            origin=Place(**v["origin"]),
            destination=Place(**v["destination"]),
            departure_utc=v["departure"].astimezone(UTC),
            load_lb=v["load_lb"],
            interval_mi=int(v["interval_mi"]),
            addons=AddonsSerializer.to_addons(v.get("addons") or {}),
        )


class GeocodeQuerySerializer(serializers.Serializer):
    q = serializers.CharField(min_length=2, max_length=120, trim_whitespace=True)
    lat = serializers.FloatField(min_value=-90, max_value=90, required=False)
    lon = serializers.FloatField(min_value=-180, max_value=180, required=False)


class PointQuerySerializer(serializers.Serializer):
    lat = serializers.FloatField(min_value=-90, max_value=90)
    lon = serializers.FloatField(min_value=-180, max_value=180)

    def validate(self, attrs):
        if not all(math.isfinite(attrs[k]) for k in ("lat", "lon")):
            raise serializers.ValidationError("Coordinates must be finite numbers.")
        return attrs
