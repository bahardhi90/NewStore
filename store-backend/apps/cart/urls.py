from django.urls import path

from .views import CartItemDetailView, CartItemsView, CartMergeView, CartQuoteView, CartView

urlpatterns = [
    path("cart/", CartView.as_view(), name="cart"),
    path("cart/items/", CartItemsView.as_view(), name="cart-items"),
    path("cart/items/<int:pk>/", CartItemDetailView.as_view(), name="cart-item-detail"),
    path("cart/quote/", CartQuoteView.as_view(), name="cart-quote"),
    path("cart/merge/", CartMergeView.as_view(), name="cart-merge"),
]
