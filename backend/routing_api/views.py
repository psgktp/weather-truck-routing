"""REST API views for health, geocoding, and truck routing."""

from __future__ import annotations

from django.core.exceptions import RequestDataTooBig
from rest_framework import status
from rest_framework.exceptions import APIException, ValidationError
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.response import Response
from rest_framework.views import APIView

from routing_api.serializers import (
    CorridorForecastRequestSerializer,
    GeocodeQuerySerializer,
    RouteRequestSerializer,
)
from routing_api.services.checkpoints import METERS_PER_MILE, generate_route_checkpoints
from routing_api.services.config import is_tomtom_configured
from routing_api.services.corridor_forecast import build_corridor_forecast
from routing_api.services.geocoding import geocode_address
from routing_api.services.recommendation import (
    evaluate_and_aggregate_route,
    rank_and_recommend_routes,
)
from routing_api.services.routing import calculate_truck_routes
from routing_api.services.weather import attach_weather_to_checkpoints


class HealthView(APIView):
    """GET /api/health/ - Backend service health check."""

    def get(self, request):
        return Response(
            {
                "status": "ok",
                "service": "weather-truck-routing-backend",
                "tomtom_configured": is_tomtom_configured(),
            },
            status=status.HTTP_200_OK,
        )


class PayloadTooLarge(APIException):
    status_code = status.HTTP_413_REQUEST_ENTITY_TOO_LARGE
    default_detail = "Request body exceeds the maximum allowed size."


class ProviderView(APIView):
    throttle_classes = [ScopedRateThrottle]

    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        if request.method == "POST":
            try:
                # Trigger Django's body size guard before DRF streams the JSON parser.
                request.body
            except RequestDataTooBig as exc:
                raise PayloadTooLarge() from exc


class GeocodeView(ProviderView):
    throttle_scope = "geocode"

    """GET /api/geocode/?q=<query> - Geocode an address via TomTom Search v2."""

    def get(self, request):
        serializer = GeocodeQuerySerializer(data=request.query_params)
        serializer.is_valid(raise_exception=True)
        query = serializer.validated_data["q"]

        results = geocode_address(query)
        return Response(
            {
                "query": query,
                "count": len(results),
                "results": results,
            },
            status=status.HTTP_200_OK,
        )


class RoutesView(ProviderView):
    throttle_scope = "routes"

    """POST /api/routes/ - Calculate primary and alternative truck routes."""

    def post(self, request):
        serializer = RouteRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        route_payload = calculate_truck_routes(
            origin=data["origin"],
            destination=data["destination"],
            departure_dt=data["departure_time"],
            load_weight_lbs=data["load_weight_lbs"],
            checkpoint_interval_miles=data["checkpoint_interval_miles"],
        )
        return Response(route_payload, status=status.HTTP_200_OK)


class PlanView(ProviderView):
    throttle_scope = "plan"

    """POST /api/plan/ - End-to-end route, checkpoint, weather, risk, and recommendation plan."""

    def post(self, request):
        serializer = RouteRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        route_payload = calculate_truck_routes(
            origin=data["origin"],
            destination=data["destination"],
            departure_dt=data["departure_time"],
            load_weight_lbs=data["load_weight_lbs"],
            checkpoint_interval_miles=data["checkpoint_interval_miles"],
        )

        interval_meters = data["checkpoint_interval_miles"] * METERS_PER_MILE
        if sum(route["distance_meters"] / interval_meters + 2 for route in route_payload["routes"]) > 1000:
            raise ValidationError("This trip requires too many forecast checkpoints. Select a longer interval.")

        routes_with_checkpoints = []
        for route in route_payload["routes"]:
            checkpoints, raw_segments = generate_route_checkpoints(
                route=route,
                interval_miles=data["checkpoint_interval_miles"],
                departure_dt=data["departure_time"],
            )
            routes_with_checkpoints.append((route, checkpoints, raw_segments))

        weather_meta = attach_weather_to_checkpoints(routes_with_checkpoints)

        evaluated_routes = [
            evaluate_and_aggregate_route(
                route=route,
                checkpoints=checkpoints,
                raw_segments=raw_segments,
                load_weight_lbs=data["load_weight_lbs"],
            )
            for route, checkpoints, raw_segments in routes_with_checkpoints
        ]

        recommendation = rank_and_recommend_routes(evaluated_routes)

        weather_warnings = [
            f"Route {r['route_id']} has incomplete weather coverage ({r['summary']['weather_coverage_percent']}%)."
            for r in evaluated_routes
            if not r["summary"]["weather_coverage_complete"]
        ]

        return Response(
            {
                "request": {
                    "origin": data["origin"],
                    "destination": data["destination"],
                    "departure_time": data["departure_time"].isoformat(),
                    "load_weight_lbs": data["load_weight_lbs"],
                    "checkpoint_interval_miles": data["checkpoint_interval_miles"],
                },
                "requested_route_count": route_payload["requested_route_count"],
                "returned_route_count": route_payload["returned_route_count"],
                "message": route_payload["message"],
                "routes": evaluated_routes,
                "route_summaries": [r["summary"] for r in evaluated_routes],
                "rankings": recommendation["rankings"],
                "decision_criteria": recommendation["decision_criteria"],
                "recommended_route_id": recommendation["recommended_route_id"],
                "recommendation_explanation": recommendation["recommendation_explanation"],
                "weather_coverage_warnings": weather_warnings,
                "metadata": weather_meta,
            },
            status=status.HTTP_200_OK,
        )


class CorridorForecastView(ProviderView):
    throttle_scope = "corridor"

    """POST /api/forecast/corridor/ - 0-48h hourly weather grid for trip corridor."""

    def post(self, request):
        serializer = CorridorForecastRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        forecast_payload = build_corridor_forecast(
            routes=data["routes"],
            reference_dt=data["reference_time"],
        )
        return Response(forecast_payload, status=status.HTTP_200_OK)
