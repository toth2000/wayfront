from django.urls import URLPattern, path

from routing.api.views import HeatmapView, PlacesView, PlanView

urlpatterns: list[URLPattern] = [
    path("plan", PlanView.as_view(), name="plan"),
    path("heatmap", HeatmapView.as_view(), name="heatmap"),
    path("places", PlacesView.as_view(), name="places"),
]
