import pytest
from django.db import connection
from django.db.migrations.executor import MigrationExecutor


@pytest.mark.django_db(transaction=True)
def test_campaign_upgrade_preserves_existing_store_records():
    executor = MigrationExecutor(connection)
    latest = executor.loader.graph.leaf_nodes()
    previous = [
        *(node for node in latest if node[0] not in {"catalog", "orders"}),
        ("catalog", "0002_product_image_color"),
        ("orders", "0001_initial"),
    ]
    executor.migrate(previous)
    try:
        old = executor.loader.project_state(previous).apps
        user = old.get_model("accounts", "User").objects.create(phone="09128880000")
        category = old.get_model("catalog", "Category").objects.create(name="Legacy category", slug="legacy-category")
        product = old.get_model("catalog", "Product").objects.create(
            title="Legacy product", slug="legacy-product", category=category, base_price=100_000,
            discount_percent=20, final_price=80_000,
        )
        variant = old.get_model("catalog", "Variant").objects.create(
            product=product, size="M", color="Black", sku="LEGACY", stock=4,
        )
        cart = old.get_model("cart", "Cart").objects.create(user=user)
        cart_item = old.get_model("cart", "CartItem").objects.create(cart=cart, variant=variant, quantity=2)
        order = old.get_model("orders", "Order").objects.create(
            user=user, number="legacy", status="paid", subtotal=100_000, discount_total=20_000,
            shipping_cost=10_000, total=90_000, address={},
        )
        item = old.get_model("orders", "OrderItem").objects.create(
            order=order, product=product, variant=variant, title=product.title, product_slug=product.slug,
            size=variant.size, color=variant.color, quantity=1, unit_price=100_000, discount_percent=20,
            final_unit_price=80_000, line_total=80_000,
        )
        payment = old.get_model("payments", "Payment").objects.create(
            order=order, amount=90_000, gateway="fake", status="success", authority="LEGACY",
        )
    finally:
        executor = MigrationExecutor(connection)
        executor.migrate(latest)

    new = executor.loader.project_state(latest).apps
    assert new.get_model("accounts", "User").objects.get(pk=user.pk).phone == "09128880000"
    assert new.get_model("catalog", "Product").objects.get(pk=product.pk).final_price == 80_000
    assert new.get_model("catalog", "Variant").objects.get(pk=variant.pk).stock == 4
    assert new.get_model("cart", "CartItem").objects.get(pk=cart_item.pk).quantity == 2
    assert new.get_model("orders", "Order").objects.get(pk=order.pk).total == 90_000
    line = new.get_model("orders", "OrderItem").objects.get(pk=item.pk)
    assert (line.final_unit_price, line.campaign, line.campaign_entry_id) == (80_000, None, None)
    assert new.get_model("payments", "Payment").objects.get(pk=payment.pk).amount == 90_000
    assert not new.get_model("catalog", "Campaign").objects.exists()
    assert set(new.get_model("catalog", "CampaignType").objects.values_list("slug", flat=True)) == {
        "black_friday", "end_of_season", "yalda", "nowruz", "mothers_day", "valentine", "flash_sale", "custom",
    }
