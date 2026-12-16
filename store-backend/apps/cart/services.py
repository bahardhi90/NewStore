"""Cart business logic. Prices are never taken from the client."""

from dataclasses import dataclass, field

from django.conf import settings
from django.db import transaction
from django.db.models import Prefetch

from apps.catalog.campaign_pricing import prices_for_quantities, product_quantities
from apps.catalog.models import Product, ProductImage, Variant
from apps.core import messages as msg
from apps.core.exceptions import StoreError
from apps.core.utils import fa_digits

from .models import Cart, CartItem


@dataclass
class CartView:
    cart: Cart
    items: list[CartItem]
    warnings: list[str] = field(default_factory=list)


def _items_queryset(cart: Cart):
    return cart.items.select_related("variant__product").prefetch_related(
        Prefetch("variant__product__images", queryset=ProductImage.objects.order_by("order", "id"))
    )


def get_cart(user, *, lock: bool = False) -> Cart:
    carts = Cart.objects.select_for_update() if lock else Cart.objects.all()
    cart, _ = carts.get_or_create(user=user)
    return cart


def load_cart(user, warnings: list[str] | None = None) -> CartView:
    cart = get_cart(user)
    return CartView(cart=cart, items=list(_items_queryset(cart)), warnings=warnings or [])


def quote_cart(items: list[dict]) -> CartView:
    quantities = {}
    for item in items:
        variant_id = item["variant_id"]
        quantities[variant_id] = quantities.get(variant_id, 0) + item["quantity"]
    variants = Variant.objects.select_related("product").prefetch_related(
        Prefetch("product__images", queryset=ProductImage.objects.order_by("order", "id"))
    ).filter(product__is_active=True).in_bulk(quantities)
    return CartView(
        cart=Cart(id=0),
        items=[
            CartItem(id=pk, variant=variants[pk], quantity=quantity)
            for pk, quantity in quantities.items() if pk in variants
        ],
    )


def _get_variant(variant_id: int) -> Variant:
    variant = Variant.objects.select_related("product").filter(pk=variant_id, product__is_active=True).first()
    if variant is None:
        raise StoreError(
            msg.VARIANT_NOT_FOUND, "not_found", status_code=404, errors={"variant_id": [msg.VARIANT_NOT_FOUND]}
        )
    return variant


def _check_quantity(variant: Variant, quantity: int) -> None:
    max_qty = settings.CART_MAX_QUANTITY
    if quantity > max_qty:
        text = msg.MAX_QUANTITY.format(count=fa_digits(max_qty))
        raise StoreError(text, "validation_error", errors={"quantity": [text]})
    if quantity > variant.stock:
        text = msg.SOLD_OUT if variant.stock == 0 else msg.ONLY_N_IN_STOCK.format(count=fa_digits(variant.stock))
        raise StoreError(msg.OUT_OF_STOCK, "out_of_stock", status_code=409, errors={"variant_id": [text]})


@transaction.atomic
def add_item(user, variant_id: int, quantity: int) -> CartView:
    variant = _get_variant(variant_id)
    cart = get_cart(user, lock=True)
    item = CartItem.objects.select_for_update().filter(cart=cart, variant=variant).first()
    new_quantity = (item.quantity if item else 0) + quantity
    _check_quantity(variant, new_quantity)
    if item:
        item.quantity = new_quantity
        item.save(update_fields=["quantity", "updated_at"])
    else:
        CartItem.objects.create(cart=cart, variant=variant, quantity=quantity)
    return load_cart(user)


@transaction.atomic
def update_item(user, item_id: int, quantity: int) -> CartView:
    cart = get_cart(user, lock=True)
    item = CartItem.objects.select_for_update(of=("self",)).select_related("variant__product").filter(pk=item_id, cart=cart).first()
    if item is None:
        raise StoreError(msg.NOT_FOUND, "not_found", status_code=404)
    _check_quantity(item.variant, quantity)
    item.quantity = quantity
    item.save(update_fields=["quantity", "updated_at"])
    return load_cart(user)


@transaction.atomic
def remove_item(user, item_id: int) -> CartView:
    cart = get_cart(user, lock=True)
    deleted, _ = CartItem.objects.filter(pk=item_id, cart=cart).delete()
    if not deleted:
        raise StoreError(msg.NOT_FOUND, "not_found", status_code=404)
    return load_cart(user)


@transaction.atomic
def merge_items(user, items: list[dict]) -> CartView:
    """Merge a guest cart. Never fails because of stock: problems become warnings."""
    cart = get_cart(user, lock=True)
    max_qty = settings.CART_MAX_QUANTITY
    warnings: list[str] = []

    wanted: dict[int, int] = {}
    for entry in items:
        wanted[entry["variant_id"]] = wanted.get(entry["variant_id"], 0) + entry["quantity"]

    variants = Variant.objects.select_related("product").in_bulk(list(wanted.keys()))
    existing = {item.variant_id: item for item in CartItem.objects.select_for_update().filter(cart=cart)}

    for variant_id, qty in wanted.items():
        variant = variants.get(variant_id)
        if variant is None or not variant.product.is_active:
            warnings.append(msg.MERGE_SKIPPED.format(title=f"#{variant_id}", reason=msg.PRODUCT_UNAVAILABLE))
            continue
        current = existing.get(variant_id)
        desired = (current.quantity if current else 0) + qty
        allowed = min(desired, variant.stock, max_qty)
        if allowed <= 0:
            warnings.append(msg.MERGE_SKIPPED.format(title=variant.product.title, reason=msg.SOLD_OUT))
            continue
        if allowed < desired:
            warnings.append(msg.MERGE_REDUCED.format(title=variant.product.title, count=fa_digits(allowed)))
        if current:
            current.quantity = allowed
            current.save(update_fields=["quantity", "updated_at"])
        else:
            CartItem.objects.create(cart=cart, variant=variant, quantity=allowed)

    return load_cart(user, warnings=warnings)


def item_warning(item: CartItem) -> str | None:
    variant = item.variant
    if not variant.product.is_active:
        return msg.PRODUCT_UNAVAILABLE
    if variant.stock == 0:
        return msg.SOLD_OUT
    if item.quantity > variant.stock:
        return msg.ONLY_N_IN_STOCK.format(count=fa_digits(variant.stock))
    return None


def cart_prices(items: list[CartItem]) -> dict[int, Product]:
    return prices_for_quantities(product_quantities((item.variant.product_id, item.quantity) for item in items))


def line_prices(item: CartItem, product: Product) -> dict[str, int]:
    final_unit = getattr(product, "effective_price", product.final_price)
    return {
        "unit_price": product.base_price,
        "discount_percent": getattr(product, "effective_discount", product.discount_percent),
        "final_unit_price": final_unit,
        "line_total": final_unit * item.quantity,
    }


def cart_totals(items: list[dict]) -> dict[str, int]:
    subtotal = sum(item["unit_price"] * item["quantity"] for item in items)
    total = sum(item["line_total"] for item in items)
    count = sum(item["quantity"] for item in items)
    return {"item_count": count, "subtotal": subtotal, "discount_total": subtotal - total, "total": total}
