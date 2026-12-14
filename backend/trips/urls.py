"""URL routing for the trips app."""

from django.urls import path

from trips.views import geocode, health, plan_trip

urlpatterns = [
    path("health/", health, name="health"),
    path("geocode/", geocode, name="geocode"),
    path("plan-trip/", plan_trip, name="plan-trip"),
]
