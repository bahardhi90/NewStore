"""Shared campaign eligibility and Toman pricing for catalog and checkout."""

from collections import Counter
from collections.abc import Iterable
from datetime import datetime

from django.db.models import BigIntegerField, Case, F, IntegerField, OuterRef, Q, QuerySet, Subquery, Sum, Value, When
from django.db.models.functions import Cast, Coalesce, Greatest, Least
from django.utils import timezone

from apps.core.pricing import ROUNDING_STEP

from .models import Campaign, CampaignProduct, Product


def active_campaigns(at: datetime) -> QuerySet[Campaign]:
    return Campaign.objects.filter(is_active=True, start_at__lte=at, end_at__gt=at)


def eligible_entries(at: datetime, *, quantity: int | Case = 1) -> QuerySet[CampaignProduct]:
    # The quota counts units reserved by checkout, including cancelled orders.
    reservations = (
        CampaignProduct.objects.filter(pk=OuterRef("pk"))
        .values("pk")
        .annotate(units=Sum("order_items__quantity"))
        .values("units")
    )
    return (
        CampaignProduct.objects.filter(campaign__in=active_campaigns(at), product__is_active=True)
        .alias(used_units=Coalesce(Subquery(reservations, output_field=IntegerField()), Value(0)))
        .filter(Q(stock_limit__isnull=True) | Q(stock_limit__gte=F("used_units") + quantity))
    )


def with_campaign_price(
    products: QuerySet[Product], *, at: datetime | None = None, quantity: int | Case = 1
) -> QuerySet[Product]:
    # A special price overrides percentages. Otherwise the product's extra discount
    # overrides the campaign default. Apply percentages to the normal final price.
    entries = (
        eligible_entries(at or timezone.now(), quantity=quantity)
        .filter(product_id=OuterRef("pk"))
        .order_by("-campaign__priority", "campaign_id")
        .alias(
            percent=Case(
                When(extra_discount_percent__gt=0, then=F("extra_discount_percent")),
                default=F("campaign__discount_percent"),
            )
        )
    )
    denominator = 100 * ROUNDING_STEP
    # Both SQLite and PostgreSQL perform integer division for integer operands.
    discounted = (
        Cast(
            Cast(F("product__final_price"), output_field=BigIntegerField())
            * (Value(100) - F("percent"))
            / Value(denominator),
            IntegerField(),
        )
        * ROUNDING_STEP
    )
    entries = entries.annotate(
        offer_price=Least(
            F("product__final_price"),
            Greatest(
                Value(0),
                Case(
                    When(special_price__isnull=False, then=F("special_price")),
                    When(percent=0, then=F("product__final_price")),
                    default=discounted,
                    output_field=IntegerField(),
                ),
            ),
        )
    )
    return products.annotate(
        selected_campaign_entry=Subquery(entries.values("pk")[:1]),
        effective_price=Coalesce(Subquery(entries.values("offer_price")[:1]), F("final_price")),
    ).annotate(
        effective_discount=Case(
            When(effective_price=F("final_price"), then=F("discount_percent")),
            When(
                base_price__gt=0,
                then=Cast(
                    Cast(F("base_price") - F("effective_price"), BigIntegerField()) * Value(100) / F("base_price"),
                    IntegerField(),
                ),
            ),
            default=Value(0),
        )
    )


def product_quantities(lines: Iterable[tuple[int, int]]) -> dict[int, int]:
    quantities = Counter()
    for product_id, quantity in lines:
        quantities[product_id] += quantity
    return quantities


def prices_for_quantities(quantities: dict[int, int]) -> dict[int, Product]:
    at = timezone.now()
    groups: dict[int, list[int]] = {}
    for product_id, quantity in quantities.items():
        groups.setdefault(quantity, []).append(product_id)
    if not groups:
        return {}
    quantity = Case(
        *(When(product_id__in=product_ids, then=Value(count)) for count, product_ids in groups.items()),
        default=Value(1),
    )
    products = Product.objects.filter(pk__in=quantities)
    return {product.pk: product for product in with_campaign_price(products, at=at, quantity=quantity)}
