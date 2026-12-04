from django.urls import URLPattern, path

from routing.api.views import HeatmapView, PlanView

urlpatterns: list[URLPattern] = [
    path("plan", PlanView.as_view(), name="plan"),
    path("heatmap", HeatmapView.as_view(), name="heatmap"),
]
