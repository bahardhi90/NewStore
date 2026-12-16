from django.conf import settings
from django.core.cache import cache
from django.db.models import Max, Min, Prefetch, QuerySet
from django.shortcuts import get_object_or_404
from django.utils import timezone
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema, extend_schema_view
from rest_framework import filters, serializers, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from apps.core.pagination import StandardPagination

from .cache import CATEGORIES_KEY
from .campaign_pricing import active_campaigns, eligible_entries, with_campaign_price
from .filters import ProductBaseFilter, ProductFilter, sort_sizes
from .models import Campaign, Category, Collection, Product, ProductImage, Variant, normalize_size
from .serializers import (
    CampaignSerializer,
    CategorySerializer,
    CollectionSerializer,
    ProductDetailSerializer,
    ProductFilterOptionsSerializer,
    ProductListSerializer,
)

ORDERING_MAP = {
    "newest": ["-created_at", "-id"],
    "price": ["effective_price", "-id"],
    "-price": ["-effective_price", "-id"],
    "-discount_percent": ["-effective_discount", "-created_at"],
    "popular": ["-sales_count", "-created_at"],
}


def product_list_queryset(*, at=None) -> QuerySet[Product]:
    return with_campaign_price(Product.objects.filter(is_active=True), at=at).prefetch_related(
        Prefetch("images", queryset=ProductImage.objects.order_by("order", "id"))
    )


@extend_schema(tags=["catalog"])
class CategoryViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = CategorySerializer
    pagination_class = None
    queryset = Category.objects.filter(is_active=True)
    http_method_names = ["get", "head", "options"]

    def list(self, request, *args, **kwargs):
        data = cache.get(CATEGORIES_KEY)
        if data is None:
            data = self.get_serializer(self.get_queryset(), many=True).data
            cache.set(CATEGORIES_KEY, data, settings.HOME_CACHE_SECONDS)
        return Response(data)


@extend_schema(tags=["catalog"])
class CollectionViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = CollectionSerializer
    pagination_class = None
    lookup_field = "slug"
    lookup_value_regex = r"[^/]+"
    queryset = Collection.objects.filter(is_active=True)


@extend_schema_view(
    list=extend_schema(
        tags=["catalog"],
        parameters=[
            OpenApiParameter("search", OpenApiTypes.STR, description="جستجو در عنوان و توضیحات"),
            OpenApiParameter(
                "ordering",
                OpenApiTypes.STR,
                enum=list(ORDERING_MAP.keys()),
                description="پیش‌فرض newest",
            ),
        ],
    ),
    retrieve=extend_schema(tags=["catalog"]),
)
class ProductViewSet(viewsets.ReadOnlyModelViewSet):
    lookup_field = "slug"
    lookup_value_regex = r"[^/]+"
    filterset_class = ProductFilter
    filter_backends = [*viewsets.ReadOnlyModelViewSet.filter_backends, filters.SearchFilter]
    search_fields = ["title", "description"]

    def get_queryset(self) -> QuerySet[Product]:
        if self.action == "retrieve":
            return (
                with_campaign_price(Product.objects.filter(is_active=True))
                .select_related("category")
                .prefetch_related(
                    Prefetch("images", queryset=ProductImage.objects.order_by("order", "id")),
                    Prefetch("variants", queryset=Variant.objects.order_by("id")),
                    Prefetch("collections", queryset=Collection.objects.filter(is_active=True)),
                )
            )
        ordering = ORDERING_MAP.get(self.request.query_params.get("ordering", "newest"), ORDERING_MAP["newest"])
        return product_list_queryset().order_by(*ordering)

    def get_serializer_class(self):
        return ProductDetailSerializer if self.action == "retrieve" else ProductListSerializer

    @extend_schema(
        tags=["catalog"],
        parameters=[
            OpenApiParameter("category", OpenApiTypes.STR),
            OpenApiParameter("collection", OpenApiTypes.STR),
            OpenApiParameter("on_sale", OpenApiTypes.BOOL),
            OpenApiParameter("search", OpenApiTypes.STR),
        ],
        responses=ProductFilterOptionsSerializer,
    )
    @action(detail=False, methods=["get"], url_path="filters", filterset_class=None, pagination_class=None)
    def filter_options(self, request):
        base = with_campaign_price(Product.objects.filter(is_active=True))
        base = ProductBaseFilter(request.query_params, queryset=base).qs
        search = request.query_params.get("search")
        if search:
            base = filters.SearchFilter().filter_queryset(request, base, self)
        product_ids = base.values("id")
        variants = Variant.objects.filter(product_id__in=product_ids, stock__gt=0)
        # De-duplicate in Python, not with SQL DISTINCT: DISTINCT silently stops working when a default
        # ordering (e.g. "id") is added to the query, which once listed every size once per variant.
        sizes = sort_sizes(list({normalize_size(s) for s in variants.values_list("size", flat=True)} - {""}))
        colors_seen: dict[str, str | None] = {}
        for name, hex_code in variants.values_list("color", "color_hex").order_by("color"):
            name = " ".join(name.split())
            if name:
                colors_seen.setdefault(name, hex_code or None)
        prices = base.aggregate(min=Min("effective_price"), max=Max("effective_price"))
        data = {
            "sizes": sizes,
            "colors": [{"name": n, "hex": h} for n, h in colors_seen.items()],
            "min_price": prices["min"],
            "max_price": prices["max"],
        }
        return Response(data)


class CampaignDetailResponse(serializers.Serializer):
    campaign = CampaignSerializer()
    count = serializers.IntegerField()
    next = serializers.URLField(allow_null=True)
    previous = serializers.URLField(allow_null=True)
    results = ProductListSerializer(many=True)


@extend_schema(tags=["catalog"])
class CampaignViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = CampaignSerializer
    queryset = Campaign.objects.none()
    pagination_class = None
    lookup_field = "slug"
    lookup_value_regex = r"[^/]+"

    def get_queryset(self):
        return active_campaigns(timezone.now())

    @extend_schema(
        responses=CampaignDetailResponse,
        parameters=[OpenApiParameter("page", int), OpenApiParameter("page_size", int)],
    )
    def retrieve(self, request, *args, **kwargs):
        now = timezone.now()
        campaign = get_object_or_404(active_campaigns(now), slug=kwargs["slug"])
        entries = eligible_entries(now).filter(campaign=campaign)
        products = product_list_queryset(at=now).filter(campaign_entries__in=entries)
        products = products.order_by("campaign_entries__order", "pk")
        paginator = StandardPagination()
        page = paginator.paginate_queryset(products, request, view=self)
        response = paginator.get_paginated_response(
            ProductListSerializer(page, many=True, context=self.get_serializer_context()).data
        )
        response.data["campaign"] = self.get_serializer(campaign).data
        return response
