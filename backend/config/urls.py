"""Root URL configuration for Weather-Aware Truck Routing backend."""

from django.urls import include, path

urlpatterns = [
    path("api/", include("routing_api.urls")),
]
