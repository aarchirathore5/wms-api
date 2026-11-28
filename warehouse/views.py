"""HTTP layer for the warehouse. Views stay thin: parse -> call service/selector -> serialize."""

from __future__ import annotations

from typing import Any, ClassVar

from django.db.models import Prefetch, QuerySet
from drf_spectacular.utils import OpenApiParameter, extend_schema, extend_schema_view
from rest_framework import mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.roles import Capability
from warehouse import selectors, services
from warehouse.layout import LOCATION_CODE_PATTERN
from warehouse.models import Location, Movement, Pallet, Shuttle
from warehouse.serializers import (
    DailyOccupancySerializer,
    LoadPalletSerializer,
    LocationSerializer,
    MovementSerializer,
    OccupancyHistoryQuerySerializer,
    PalletDetailSerializer,
    PalletFilterSerializer,
    PalletSerializer,
    ShuttleSerializer,
    WarehouseSummarySerializer,
)


@extend_schema(tags=["warehouse"])
class LocationViewSet(viewsets.ReadOnlyModelViewSet):
    """The warehouse map: every grid cell with its in-stock pallet (if any)."""

    serializer_class = LocationSerializer
    lookup_field = "code"
    lookup_value_regex = LOCATION_CODE_PATTERN
    pagination_class = None  # always exactly 25 cells

    def get_queryset(self) -> QuerySet[Location]:
        return selectors.warehouse_map()

    def get_object(self) -> Location:
        self.kwargs[self.lookup_field] = self.kwargs[self.lookup_field].upper()
        return super().get_object()


@extend_schema_view(
    list=extend_schema(parameters=[PalletFilterSerializer]),
    create=extend_schema(
        request=LoadPalletSerializer,
        responses={201: PalletSerializer},
        summary="Load a pallet (A1 -> storage location)",
    ),
    retrieve=extend_schema(responses=PalletDetailSerializer),
)
@extend_schema(tags=["warehouse"])
class PalletViewSet(
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.CreateModelMixin,
    viewsets.GenericViewSet,
):
    """Pallets currently in stock and (with ``?status=unloaded``) pallets that have left."""

    serializer_class = PalletSerializer
    required_capabilities: ClassVar = {
        "create": Capability.OPERATE_STOCK,
        "unload": Capability.OPERATE_STOCK,
    }

    def get_queryset(self) -> QuerySet[Pallet]:
        queryset = Pallet.objects.select_related("location")
        if self.action == "retrieve":
            return queryset.prefetch_related(
                Prefetch(
                    "movements",
                    queryset=Movement.objects.select_related("location", "shuttle", "actor"),
                )
            )
        if self.action != "list":
            return queryset

        filters = PalletFilterSerializer(data=self.request.query_params)
        filters.is_valid(raise_exception=True)
        params: dict[str, Any] = filters.validated_data
        if status_ := params.get("status"):
            queryset = queryset.filter(status=status_)
        if location := params.get("location"):
            queryset = queryset.filter(location__code=location.upper())
        return queryset.search(params.get("search", ""))

    def get_serializer_class(self) -> type:
        return PalletDetailSerializer if self.action == "retrieve" else PalletSerializer

    def create(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        payload = LoadPalletSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        pallet = services.load_pallet(payload.to_command(), actor=request.user)
        return Response(PalletSerializer(pallet).data, status=status.HTTP_201_CREATED)

    @extend_schema(
        request=None,
        responses=PalletSerializer,
        summary="Unload a pallet (storage location -> A1, leaves stock)",
    )
    @action(detail=True, methods=["post"])
    def unload(self, request: Request, pk: str | None = None) -> Response:
        pallet = self.get_object()  # 404 for unknown ids; the service re-reads it under lock
        pallet = services.unload_pallet(pallet.pk, actor=request.user)
        return Response(PalletSerializer(pallet).data)


@extend_schema(tags=["dashboard"])
class MovementViewSet(mixins.ListModelMixin, viewsets.GenericViewSet):
    """Audit log of every load and unload, newest first."""

    serializer_class = MovementSerializer
    required_capability = Capability.VIEW_DASHBOARD
    queryset = Movement.objects.select_related("pallet", "location", "shuttle", "actor")


@extend_schema(tags=["warehouse"])
class ShuttleViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = ShuttleSerializer
    queryset = Shuttle.objects.all()
    lookup_field = "identifier"
    pagination_class = None


@extend_schema(tags=["dashboard"], responses=WarehouseSummarySerializer)
class DashboardSummaryView(APIView):
    required_capability = Capability.VIEW_DASHBOARD

    def get(self, request: Request) -> Response:
        return Response(WarehouseSummarySerializer(selectors.warehouse_summary()).data)


@extend_schema(
    tags=["dashboard"],
    parameters=[
        OpenApiParameter(
            "days", int, description="Number of days including today (1-31)", default=7
        )
    ],
    responses=DailyOccupancySerializer(many=True),
)
class OccupancyHistoryView(APIView):
    """End-of-day occupancy for the last N days; today's point is the live value."""

    required_capability = Capability.VIEW_DASHBOARD

    def get(self, request: Request) -> Response:
        query = OccupancyHistoryQuerySerializer(data=request.query_params)
        query.is_valid(raise_exception=True)
        history = selectors.occupancy_history(days=query.validated_data["days"])
        return Response(DailyOccupancySerializer(history, many=True).data)
