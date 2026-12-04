from django.urls import path

from . import views

urlpatterns = [
    path("trip-plans", views.TripPlanView.as_view(), name="trip-plans"),
    path("geocode", views.GeocodeView.as_view(), name="geocode"),
    path("addons", views.AddonsView.as_view(), name="addons"),
    path("places/town", views.TownView.as_view(), name="town"),
    path("health", views.health, name="health"),
    path("ready", views.ready, name="ready"),
]
