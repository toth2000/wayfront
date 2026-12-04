from django.urls import URLResolver, include, path

urlpatterns: list[URLResolver] = [
    path("api/", include("routing.api.urls")),
]
