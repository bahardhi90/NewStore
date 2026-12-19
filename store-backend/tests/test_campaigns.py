from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier

import pytest
from django.contrib.auth.models import Permission
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.db import IntegrityError, close_old_connections, connection, transaction
from django.db.models import ProtectedError
from django.urls import reverse
from django.utils import timezone

from apps.cart.services import add_item
from apps.catalog.campaign_pricing import with_campaign_price
from apps.catalog.models import Campaign, CampaignProduct, CampaignType, Product
from apps.orders.models import OrderItem
from apps.orders.services import create_order
from apps.payments.models import Payment, PaymentMethod

from .factories import (
    AddressFactory,
    CategoryFactory,
    ProductFactory,
    ShippingMethodFactory,
    UserFactory,
    VariantFactory,
)

pytestmark = pytest.mark.django_db


@pytest.fixture
def admin_user(django_user_model):
    return django_user_model.objects.create_superuser(phone="09120000000", password="password")


def campaign_at(now, **overrides):
    return Campaign.objects.create(**{
        "title": "Offer", "slug": "offer", "start_at": now - timedelta(hours=1),
        "end_at": now + timedelta(hours=1), "is_active": True, **overrides,
    })


def admin_payload(**overrides):
    return {
        "title": "Winter offer", "slug": "winter-offer", "type": "custom",
        "start_at_0": "2026-12-10", "start_at_1": "12:00:00",
        "end_at_0": "2026-12-15", "end_at_1": "12:00:00",
        "priority": 0, "discount_percent": 20,
        "entries-TOTAL_FORMS": 0, "entries-INITIAL_FORMS": 0,
        "entries-MIN_NUM_FORMS": 0, "entries-MAX_NUM_FORMS": 1000,
        **overrides,
    }


def test_admin_custom_type_bulk_snapshot_and_duplicate_prevention(admin_client):
    type_add = reverse("admin:catalog_campaigntype_add")
    assert admin_client.post(type_add, {"name": "Preview", "slug": "preview"}).status_code == 302
    kind = CampaignType.objects.get(slug="preview")
    rename = reverse("admin:catalog_campaigntype_change", args=[kind.pk])
    assert admin_client.post(rename, {"name": "Preview renamed", "slug": "tampered"}).status_code == 302
    kind.refresh_from_db()
    assert kind.name == "Preview renamed"
    kind.slug = "tampered"
    with pytest.raises(ValidationError):
        kind.save()

    root = CategoryFactory()
    child = CategoryFactory(parent=root)
    inactive_child = CategoryFactory(parent=root, is_active=False)
    direct = ProductFactory(category=root)
    descendant = ProductFactory(category=child)
    hidden = ProductFactory(category=child, is_active=False)
    excluded_category = ProductFactory(category=inactive_child)
    outside = ProductFactory()
    add_url = reverse("admin:catalog_campaign_add")
    assert b"SelectFilter2.js" in admin_client.get(add_url).content
    assert b"Preview renamed" in admin_client.get(add_url).content
    picker = admin_client.get(reverse("admin:autocomplete"), {
        "app_label": "catalog", "model_name": "campaignproduct", "field_name": "product", "term": direct.slug,
    })
    assert str(direct.pk) in {item["id"] for item in picker.json()["results"]}
    data = admin_payload(type="preview", bulk_category=[root.pk, child.pk])
    data.update({
        "entries-TOTAL_FORMS": 1, "entries-0-product": direct.pk, "entries-0-special_price": 900_000,
        "entries-0-extra_discount_percent": 0, "entries-0-stock_limit": 3, "entries-0-order": 5,
    })
    assert admin_client.post(add_url, data).status_code == 302
    campaign = Campaign.objects.get(slug="winter-offer")
    assert campaign.type_id == "preview"
    assert not campaign.is_active
    assert set(campaign.products.values_list("pk", flat=True)) == {direct.pk, descendant.pk}
    with pytest.raises(ProtectedError):
        CampaignType.objects.get(pk=kind.pk).delete()
    entry = campaign.entries.get(product=direct)
    with pytest.raises(IntegrityError), transaction.atomic():
        CampaignProduct.objects.create(campaign=campaign, product=direct)

    later = ProductFactory(category=root)
    assert not campaign.products.filter(pk=later.pk).exists()
    change = reverse("admin:catalog_campaign_change", args=[campaign.pk])
    data = admin_payload(type="preview", bulk_all_products="on", bulk_category=[root.pk])
    assert admin_client.post(change, data).status_code == 302
    assert admin_client.post(change, data).status_code == 302
    assert set(campaign.products.values_list("pk", flat=True)) == {
        direct.pk, descendant.pk, outside.pk, excluded_category.pk, later.pk,
    }
    assert not campaign.products.filter(pk=hidden.pk).exists()
    entry.refresh_from_db()
    assert (entry.special_price, entry.stock_limit, entry.order) == (900_000, 3, 5)


def test_admin_requires_campaign_and_membership_permissions(client):
    staff = UserFactory(is_staff=True)
    client.force_login(staff)
    url = reverse("admin:catalog_campaign_add")
    assert client.post(url, admin_payload()).status_code == 403
    staff.user_permissions.add(Permission.objects.get(content_type__app_label="catalog", codename="add_campaign"))
    ProductFactory()
    assert b'id_bulk_all_products' not in client.get(url).content
    assert client.post(url, admin_payload(bulk_all_products="on")).status_code == 302
    assert not CampaignProduct.objects.exists()


def test_validation(admin_client):
    response = admin_client.post(reverse("admin:catalog_campaign_add"), admin_payload(
        end_at_0="2026-12-09", discount_percent=101, background_color="invalid",
    ))
    assert response.status_code == 200
    assert set(response.context["adminform"].form.errors) == {"end_at", "discount_percent", "background_color"}


def test_campaign_boundaries_overlap_and_catalog_queries(api_client, django_assert_max_num_queries):
    now = timezone.now()
    product = ProductFactory(discount_percent=20)
    low = campaign_at(now, slug="low", discount_percent=99)
    first = campaign_at(now, slug="first", start_at=now, priority=10, discount_percent=50)
    tie = campaign_at(now, slug="tie", priority=10, discount_percent=99)
    ended = campaign_at(now, slug="ended", end_at=now, priority=100)
    for campaign in (low, tie, ended):
        CampaignProduct.objects.create(campaign=campaign, product=product)
    entry = CampaignProduct.objects.create(campaign=first, product=product, extra_discount_percent=25)
    prices = Product.objects.filter(pk=product.pk)
    assert with_campaign_price(prices, at=now).get().selected_campaign_entry == entry.pk
    assert with_campaign_price(prices, at=now).get().effective_price == 600_000
    assert with_campaign_price(prices, at=now - timedelta(microseconds=1)).get().effective_price == 800_000
    assert with_campaign_price(prices, at=first.end_at).get().effective_price == 800_000
    for extra in ProductFactory.create_batch(3):
        CampaignProduct.objects.create(campaign=first, product=extra)
    with django_assert_max_num_queries(1):
        assert [item["slug"] for item in api_client.get("/api/campaigns/").json()] == ["first", "tie", "low"]
    with django_assert_max_num_queries(4):
        response = api_client.get("/api/campaigns/first/?page_size=2").json()
    assert response["campaign"]["type"] == "custom"
    assert response["count"] == 4 and len(response["results"]) == 2 and response["next"]
    assert response["results"][0]["normal_price"] == 800_000
    assert response["results"][0]["final_price"] == 600_000
    assert api_client.get("/api/campaigns/ended/").status_code == 404


def test_mixed_cart_skips_installments_on_retry(auth_client, address, variant, shipping):
    campaign = campaign_at(timezone.now(), discount_percent=20)
    CampaignProduct.objects.create(campaign=campaign, product=variant.product)
    for line in (VariantFactory(stock=5), variant):
        auth_client.post("/api/cart/items/", {"variant_id": line.pk, "quantity": 1}, format="json")
    items = auth_client.get("/api/cart/").json()["items"]
    assert sorted(item["is_campaign"] for item in items) == [False, True]
    payload = {"address_id": address.pk, "shipping_method_id": shipping.pk}
    order = auth_client.post("/api/orders/", payload, format="json").json()
    PaymentMethod.objects.filter(code="fake").update(is_installment=True)
    response = auth_client.post("/api/payments/start/", {"order_id": order["id"]}, format="json")
    assert response.json()["code"] == "payment_method_unavailable"
    assert not Payment.objects.filter(order_id=order["id"]).exists()


def test_checkout_payment_snapshot_and_cart_expiry(auth_client, api_client, address, variant, shipping):
    campaign = campaign_at(timezone.now())
    offer = CampaignProduct.objects.create(campaign=campaign, product=variant.product, special_price=700_000, stock_limit=3)
    lines = {"items": [{"variant_id": variant.pk, "quantity": 2}]}
    assert api_client.post("/api/cart/quote/", lines, format="json").json()["total"] == 1_400_000
    auth_client.post("/api/cart/items/", lines["items"][0], format="json")
    cart = auth_client.get("/api/cart/").json()
    assert cart["total"] == 1_400_000
    assert cart["items"][0]["is_campaign"] is True
    payload = {"address_id": address.pk, "shipping_method_id": shipping.pk}
    order_response = auth_client.post("/api/orders/", payload, format="json")
    assert order_response.status_code == 201
    order = order_response.json()
    assert order["total"] == 1_460_000
    assert order["items"][0]["campaign"]["normal_unit_price"] == 1_600_000
    PaymentMethod.objects.filter(code="torobpay").update(is_active=True)
    blocked = auth_client.post("/api/payments/start/", {"order_id": order["id"], "method": "torobpay"}, format="json")
    assert blocked.status_code == 400 and blocked.json()["code"] == "campaign_installment_blocked"
    assert not Payment.objects.filter(order_id=order["id"]).exists()
    start = auth_client.post("/api/payments/start/", {"order_id": order["id"]}, format="json")
    payment = Payment.objects.get(pk=start.json()["payment_id"])
    assert payment.amount == order["total"]
    verify = api_client.get(f"/api/payments/verify/?Authority={payment.authority}&Status=OK")
    assert verify.json()["status"] == "success"
    assert auth_client.post("/api/orders/", payload, format="json").json()["code"] == "cart_empty"

    auth_client.post("/api/cart/items/", {"variant_id": variant.pk, "quantity": 1}, format="json")
    assert auth_client.get("/api/cart/").json()["total"] == 700_000
    Campaign.objects.filter(pk=campaign.pk).update(end_at=timezone.now())
    stale = auth_client.post("/api/orders/", {**payload, "expected_total": 760_000}, format="json")
    assert stale.status_code == 409 and stale.json()["code"] == "cart_price_changed"
    assert auth_client.get("/api/cart/").json()["total"] == 1_600_000
    offer.delete()
    item = OrderItem.objects.get(order_id=order["id"])
    assert item.campaign_entry_id is None and item.campaign["slug"] == campaign.slug
    assert item.final_unit_price == 700_000


def test_cart_quantity_limit_is_shared_across_variants(auth_client, variant):
    other = VariantFactory(product=variant.product, size="S")
    campaign = campaign_at(timezone.now(), discount_percent=50)
    CampaignProduct.objects.create(campaign=campaign, product=variant.product, stock_limit=1)
    first = auth_client.post("/api/cart/items/", {"variant_id": variant.pk, "quantity": 1}, format="json")
    assert first.json()["total"] == 800_000
    second = auth_client.post("/api/cart/items/", {"variant_id": other.pk, "quantity": 1}, format="json")
    assert [item["final_unit_price"] for item in second.json()["items"]] == [1_600_000, 1_600_000]


def test_zero_total_campaign_completes_without_gateway(auth_client, address, variant):
    shipping = ShippingMethodFactory(cost=0)
    campaign = campaign_at(timezone.now(), discount_percent=100)
    CampaignProduct.objects.create(campaign=campaign, product=variant.product)
    auth_client.post("/api/cart/items/", {"variant_id": variant.pk, "quantity": 1}, format="json")
    order = auth_client.post("/api/orders/", {"address_id": address.pk, "shipping_method_id": shipping.pk}, format="json")
    assert order.json()["status"] == "paid"
    assert order.json()["total"] == 0
    assert not Payment.objects.filter(order_id=order.json()["id"]).exists()


def test_scheduled_home_cache_and_admin_invalidation(api_client, monkeypatch, django_capture_on_commit_callbacks):
    now = timezone.now()
    start = now + timedelta(milliseconds=100)
    campaign = campaign_at(now, start_at=start)
    with django_capture_on_commit_callbacks(execute=True):
        assert "active_campaigns" not in api_client.get("/api/home/").json()
    assert cache.get("content:home:v1") is None
    with monkeypatch.context() as clock:
        clock.setattr(timezone, "now", lambda: start)
        assert api_client.get("/api/home/").json()["active_campaigns"][0]["slug"] == campaign.slug
    with django_capture_on_commit_callbacks(execute=True):
        campaign.is_active = False
        campaign.save()
    assert "active_campaigns" not in api_client.get("/api/home/").json()


@pytest.mark.django_db(transaction=True)
def test_postgres_concurrent_checkout_across_variants():
    if connection.vendor != "postgresql":
        pytest.skip("Requires PostgreSQL row-level locks")
    CampaignType.objects.get_or_create(slug="custom", defaults={"name": "Custom"})
    campaign = campaign_at(timezone.now(), discount_percent=50)
    product = ProductFactory()
    offer = CampaignProduct.objects.create(campaign=campaign, product=product, stock_limit=1)
    shipping = ShippingMethodFactory()
    variants = [VariantFactory(product=product, size=size, stock=1) for size in ("S", "M")]
    addresses = [AddressFactory() for _ in variants]
    for address, variant in zip(addresses, variants, strict=True):
        add_item(address.user, variant.pk, 1)

    ready = Barrier(2, timeout=10)

    def checkout(address):
        close_old_connections()
        try:
            ready.wait()
            return create_order(address.user, address_id=address.pk, shipping_method_id=shipping.pk).total
        finally:
            close_old_connections()

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(checkout, addresses)) == [560_000, 1_060_000]
    assert OrderItem.objects.filter(campaign_entry=offer).count() == 1
    assert not product.variants.filter(stock__gt=0).exists()
