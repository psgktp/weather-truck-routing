"""URL routing for routing_api endpoints."""

from django.urls import path

from routing_api.views import (
    CorridorForecastView,
    GeocodeView,
    HealthView,
    PlanView,
    RoutesView,
)

urlpatterns = [
    path("health/", HealthView.as_view(), name="api-health"),
    path("geocode/", GeocodeView.as_view(), name="api-geocode"),
    path("routes/", RoutesView.as_view(), name="api-routes"),
    path("plan/", PlanView.as_view(), name="api-plan"),
    path("forecast/corridor/", CorridorForecastView.as_view(), name="api-forecast-corridor"),
]
