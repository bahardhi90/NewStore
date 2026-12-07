import pytest
from django.urls import reverse

from apps.catalog.models import Product

from .factories import CollectionFactory, ProductFactory, ProductImageFactory, VariantFactory

pytestmark = pytest.mark.django_db


@pytest.fixture
def admin_user(django_user_model):
    return django_user_model.objects.create_superuser(phone="09120000000", password="password")


def product_action(client, action, *products):
    return client.post(
        reverse("admin:catalog_product_changelist"),
        {"action": action, "index": "0", "_selected_action": [product.pk for product in products]},
    )


def test_duplicate_product_copies_catalog_details(admin_client):
    original = ProductFactory(description="A product description", discount_percent=25, sales_count=7)
    collection = CollectionFactory()
    original.collections.add(collection)
    image = ProductImageFactory(product=original, alt="Front view", color="Black", order=2)
    variant = VariantFactory(product=original, color="Black", stock=10)

    response = product_action(admin_client, "duplicate_products", original)

    copy = Product.objects.exclude(pk=original.pk).get()
    assert response.status_code == 302
    assert response.url == reverse("admin:catalog_product_change", args=[copy.pk])
    assert not copy.is_active
    assert copy.title == original.title
    assert copy.slug != original.slug
    assert copy.description == original.description
    assert copy.category == original.category
    assert copy.base_price == original.base_price
    assert copy.discount_percent == original.discount_percent
    assert copy.final_price == original.final_price
    assert copy.sales_count == 0
    assert list(copy.collections.all()) == [collection]
    copied_image = copy.images.get()
    assert copied_image.pk != image.pk
    assert (copied_image.image.name, copied_image.alt, copied_image.color, copied_image.order) == (
        image.image.name, image.alt, image.color, image.order
    )
    copied_variant = copy.variants.get()
    assert copied_variant.sku != variant.sku
    assert copied_variant.stock == 0
    assert (copied_variant.size, copied_variant.color, copied_variant.color_hex) == (
        variant.size, variant.color, variant.color_hex
    )


def test_duplicate_multiple_products_returns_to_list(admin_client):
    originals = [ProductFactory(), ProductFactory()]

    response = product_action(admin_client, "duplicate_products", *originals)

    assert response.status_code == 302
    assert response.url == reverse("admin:catalog_product_changelist")
    assert set(Product.objects.filter(is_active=False).values_list("title", flat=True)) == {
        product.title for product in originals
    }


@pytest.fixture
def copied_product(admin_client):
    original = ProductFactory()
    product_action(admin_client, "duplicate_products", original)
    return Product.objects.exclude(pk=original.pk).get()


def test_copy_can_be_saved_as_draft_and_activated_after_renaming(admin_client, copied_product):
    product = copied_product
    url = reverse("admin:catalog_product_change", args=[product.pk])
    data = {
        "title": product.title,
        "slug": product.slug,
        "category": product.category_id,
        "description": "Updated draft",
        "base_price": product.base_price,
        "discount_percent": product.discount_percent,
        "variants-TOTAL_FORMS": 0,
        "variants-INITIAL_FORMS": 0,
        "images-TOTAL_FORMS": 0,
        "images-INITIAL_FORMS": 0,
        "_save": "1",
    }
    response = admin_client.post(url, data)
    assert response.status_code == 302
    product.refresh_from_db()
    assert product.description == "Updated draft"
    assert not product.is_active

    data["is_active"] = "on"
    response = admin_client.post(url, data)
    assert response.context["adminform"].form.errors["is_active"] == [
        f"محصول با نام «{product.title}» تکراری است. نام محصول را تغییر دهید."
    ]
    product.refresh_from_db()
    assert not product.is_active

    data["title"] = "Renamed copy"
    response = admin_client.post(url, data)
    assert response.status_code == 302
    product.refresh_from_db()
    assert product.title == "Renamed copy"
    assert product.is_active


def test_list_checkbox_rejects_duplicate_name(admin_client, copied_product):
    url = reverse("admin:catalog_product_changelist")
    response = admin_client.post(
        f"{url}?is_active__exact=0",
        {
            "form-TOTAL_FORMS": 1,
            "form-INITIAL_FORMS": 1,
            "form-0-id": copied_product.pk,
            "form-0-is_active": "on",
            "_save": "1",
        },
    )
    assert response.context["cl"].formset.forms[0].errors["is_active"] == [
        f"محصول با نام «{copied_product.title}» تکراری است. نام محصول را تغییر دهید."
    ]
    copied_product.refresh_from_db()
    assert not copied_product.is_active


def test_bulk_activation_skips_duplicate_and_activates_unique_product(admin_client, copied_product):
    unique = ProductFactory(is_active=False)

    response = product_action(admin_client, "activate", copied_product, unique)

    assert response.status_code == 302
    messages = [str(message) for message in response.wsgi_request._messages]
    assert f"محصول با نام «{copied_product.title}» تکراری است. نام محصول را تغییر دهید." in messages
    copied_product.refresh_from_db()
    unique.refresh_from_db()
    assert not copied_product.is_active
    assert unique.is_active
