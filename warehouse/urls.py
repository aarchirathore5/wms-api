from django.urls import path
from rest_framework.routers import SimpleRouter

from warehouse import views

router = SimpleRouter()
router.register("locations", views.LocationViewSet, basename="location")
router.register("pallets", views.PalletViewSet, basename="pallet")
router.register("movements", views.MovementViewSet, basename="movement")
router.register("shuttles", views.ShuttleViewSet, basename="shuttle")

urlpatterns = [
    *router.urls,
    path("dashboard/summary/", views.DashboardSummaryView.as_view(), name="dashboard-summary"),
    path(
        "dashboard/occupancy-history/",
        views.OccupancyHistoryView.as_view(),
        name="dashboard-occupancy-history",
    ),
]
