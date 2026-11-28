from django.contrib import admin
from django.urls import include, path
from drf_spectacular.views import SpectacularAPIView, SpectacularSwaggerView

from core.views import health, service_index

api_v1 = [
    path("auth/", include("accounts.urls.auth")),
    path("users/", include("accounts.urls.users")),
    path("", include("warehouse.urls")),
]

urlpatterns = [
    path("", service_index, name="service-index"),
    path("health/", health, name="health"),
    path("admin/", admin.site.urls),
    path("api/v1/", include(api_v1)),
    path("api/schema/", SpectacularAPIView.as_view(), name="schema"),
    path("api/docs/", SpectacularSwaggerView.as_view(url_name="schema"), name="docs"),
]
