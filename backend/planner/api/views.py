from __future__ import annotations

from django.conf import settings
from django.core.cache import cache
from django.http import JsonResponse
from rest_framework.response import Response
from rest_framework.views import APIView

from .. import addons as addon_registry
from ..errors import GeocoderUnavailable, UpstreamError
from ..logging import REVISION, request_id_var
from ..providers import photon
from ..services import addon_service, parking_service, plan_service
from ..services.cache import stable_hash
from .serializers import GeocodeQuerySerializer, PointQuerySerializer, TripPlanRequestSerializer


class TripPlanView(APIView):
    throttle_scope = "plans"

    def post(self, request):
        ser = TripPlanRequestSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        trip = ser.to_trip_request()
        payload, source = plan_service.get_plan(trip)
        request._request.log_extra = {
            "plan_source": source,
            "plan_key": payload["meta"]["plan_key"],
            "routes": len(payload["routes"]),
        }
        body = {"request_id": request_id_var.get(), "cache_hit": source == "cache", **payload}
        return Response(body)


class AddonsView(APIView):
    def get(self, request):
        body: dict = {"addons": addon_registry.describe()}
        if parking_service.available():
            body["parking_data"] = parking_service.meta()
        return Response(body)


class TownView(APIView):
    throttle_scope = "geocode"

    def get(self, request):
        ser = PointQuerySerializer(data=request.query_params)
        ser.is_valid(raise_exception=True)
        try:
            name = addon_service.town_near(ser.validated_data["lat"], ser.validated_data["lon"])
        except UpstreamError as exc:
            raise GeocoderUnavailable() from exc
        return Response({"name": name})


class GeocodeView(APIView):
    throttle_scope = "geocode"

    def get(self, request):
        ser = GeocodeQuerySerializer(data=request.query_params)
        ser.is_valid(raise_exception=True)
        q = " ".join(ser.validated_data["q"].lower().split())
        lat, lon = ser.validated_data.get("lat"), ser.validated_data.get("lon")
        bias = (lat, lon) if lat is not None and lon is not None else None
        key = "geo:v1:" + stable_hash([q, bias and [round(bias[0], 1), round(bias[1], 1)]])
        results = cache.get(key)
        if results is None:
            try:
                results = photon.search(q, bias=bias)
            except UpstreamError as exc:
                raise GeocoderUnavailable() from exc
            cache.set(key, results, settings.PLANNER["GEOCODE_TTL_S"])
        return Response({"results": results})


def health(request):
    return JsonResponse({"status": "ok", "rev": REVISION})


def ready(request):
    checks = {}
    try:
        cache.set("ready:probe", "1", 5)
        checks["cache"] = cache.get("ready:probe") == "1"
    except Exception:  # noqa: BLE001
        checks["cache"] = False
    checks["frontend"] = bool(settings.WHITENOISE_ROOT) and (settings.FRONTEND_DIST / "index.html").exists()
    ok = all(checks.values())
    return JsonResponse(
        {"status": "ok" if ok else "degraded", "checks": checks, "rev": REVISION}, status=200 if ok else 503
    )
