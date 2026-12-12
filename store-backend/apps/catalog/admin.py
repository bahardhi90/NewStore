from itertools import batched
from uuid import uuid4

from django import forms
from django.contrib import admin, messages
from django.contrib.admin.helpers import ActionForm
from django.db import transaction
from django.http import HttpResponseRedirect
from django.urls import reverse
from django.utils.html import format_html

from .cache import invalidate_catalog_cache
from .filters import active_category_descendants
from .models import Campaign, CampaignProduct, CampaignType, Category, Collection, Product, ProductImage, Variant


def duplicate_title_error(title, product_id):
    if Product.objects.filter(title=title).exclude(pk=product_id).exists():
        return f"محصول با نام «{title}» تکراری است. نام محصول را تغییر دهید."
    return None


class ProductAdminForm(forms.ModelForm):
    def clean(self):
        cleaned_data = super().clean()
        if cleaned_data.get("is_active") and (
            self.instance._state.adding or {"is_active", "title"}.intersection(self.changed_data)
        ):
            title = cleaned_data.get("title", self.instance.title)
            error = duplicate_title_error(title, self.instance.pk)
            if error:
                self.add_error("is_active", error)
        return cleaned_data


class DiscountActionForm(ActionForm):
    discount_percent = forms.IntegerField(
        label="درصد تخفیف", required=False, min_value=0, max_value=90, help_text="برای اکشن «اعمال تخفیف»"
    )


class VariantInline(admin.TabularInline):
    model = Variant
    extra = 1
    fields = ["size", "color", "color_hex", "stock", "sku"]


class ProductImageInline(admin.TabularInline):
    model = ProductImage
    extra = 1
    fields = ["preview", "image", "color", "alt", "order"]
    readonly_fields = ["preview"]

    def get_formset(self, request, obj=None, **kwargs):
        """Color is a dropdown of the product's own colors, so it always matches a color button."""
        formset = super().get_formset(request, obj, **kwargs)
        colors = list(obj.variants.order_by().values_list("color", flat=True).distinct()) if obj else []
        field = formset.form.base_fields["color"]
        if colors:
            field.widget = forms.Select(choices=[("", "همه رنگ‌ها"), *[(c, c) for c in sorted(colors)]])
        else:
            field.help_text = "ابتدا تنوع‌ها (رنگ‌ها) را ذخیره کنید تا فهرست رنگ‌ها اینجا نمایش داده شود."
        return formset

    @admin.display(description="پیش‌نمایش")
    def preview(self, obj: ProductImage) -> str:
        if obj.pk and obj.image:
            return format_html('<img src="{}" style="height:60px;border-radius:4px" />', obj.image.url)
        return "-"


@admin.register(Category)
class CategoryAdmin(admin.ModelAdmin):
    list_display = ["name", "slug", "parent", "order", "is_active"]
    list_editable = ["order", "is_active"]
    list_filter = ["is_active", "parent"]
    search_fields = ["name", "slug"]
    prepopulated_fields = {"slug": ["name"]}


@admin.register(Collection)
class CollectionAdmin(admin.ModelAdmin):
    list_display = ["title", "slug", "is_active", "is_featured", "order"]
    list_editable = ["is_active", "is_featured", "order"]
    search_fields = ["title", "slug"]
    prepopulated_fields = {"slug": ["title"]}


@admin.register(Product)
class ProductAdmin(admin.ModelAdmin):
    form = ProductAdminForm
    list_display = ["title", "category", "base_price", "discount_percent", "final_price", "total_stock", "is_active"]
    list_filter = ["is_active", "category", "collections", "created_at"]
    list_editable = ["is_active"]
    search_fields = ["title", "slug", "variants__sku"]
    prepopulated_fields = {"slug": ["title"]}
    readonly_fields = ["final_price", "sales_count", "created_at", "updated_at"]
    filter_horizontal = ["collections"]
    inlines = [VariantInline, ProductImageInline]
    list_select_related = ["category"]
    action_form = DiscountActionForm
    actions = ["apply_discount", "remove_discount", "activate", "deactivate", "duplicate_products"]

    def get_changelist_form(self, request, **kwargs):
        return super().get_changelist_form(request, form=self.form, **kwargs)

    def get_queryset(self, request):
        return super().get_queryset(request).prefetch_related("variants")

    @admin.display(description="موجودی کل")
    def total_stock(self, obj: Product) -> int:
        return sum(v.stock for v in obj.variants.all())

    @admin.action(description="اعمال تخفیف (درصد را در کادر بالا وارد کنید)")
    def apply_discount(self, request, queryset):
        raw = request.POST.get("discount_percent")
        try:
            percent = int(raw)
        except (TypeError, ValueError):
            self.message_user(request, "درصد تخفیف را وارد کنید.", messages.ERROR)
            return
        if not 0 <= percent <= 90:
            self.message_user(request, "درصد تخفیف باید بین ۰ و ۹۰ باشد.", messages.ERROR)
            return
        count = 0
        for product in queryset:
            product.discount_percent = percent
            product.save(update_fields=["discount_percent", "updated_at"])
            count += 1
        self.message_user(request, f"تخفیف {percent}٪ روی {count} محصول اعمال شد.", messages.SUCCESS)

    @admin.action(description="حذف تخفیف")
    def remove_discount(self, request, queryset):
        for product in queryset:
            product.discount_percent = 0
            product.save(update_fields=["discount_percent", "updated_at"])
        self.message_user(request, "تخفیف حذف شد.", messages.SUCCESS)

    @admin.action(description="فعال‌سازی")
    def activate(self, request, queryset):
        for product in queryset.filter(is_active=False):
            error = duplicate_title_error(product.title, product.pk)
            if error:
                self.message_user(request, error, messages.ERROR)
                continue
            product.is_active = True
            product.save(update_fields=["is_active", "updated_at"])

    def has_duplicate_permission(self, request):
        return self.has_add_permission(request) and self.has_change_permission(request)

    @admin.action(permissions=["duplicate"], description="کپی محصولات انتخاب‌شده")
    @transaction.atomic
    def duplicate_products(self, request, queryset):
        copies = []
        slug_limit = Product._meta.get_field("slug").max_length
        for product in queryset.prefetch_related("collections", "images"):
            suffix = f"-copy-{uuid4().hex}"
            copy = Product.objects.create(
                title=product.title,
                slug=product.slug[: slug_limit - len(suffix)] + suffix,
                description=product.description,
                category_id=product.category_id,
                base_price=product.base_price,
                discount_percent=product.discount_percent,
                is_active=False,
                sales_count=0,
            )
            copy.collections.set(product.collections.all())
            for image in product.images.all():
                ProductImage.objects.create(
                    product=copy, image=image.image.name, color=image.color, alt=image.alt, order=image.order
                )
            for variant in product.variants.all():
                Variant.objects.create(
                    product=copy,
                    size=variant.size,
                    color=variant.color,
                    color_hex=variant.color_hex,
                    stock=0,
                    sku=f"COPY-{uuid4().hex}",
                )
            copies.append(copy)

        self.message_user(request, f"{len(copies)} محصول کپی شد.", messages.SUCCESS)
        if len(copies) == 1:
            return HttpResponseRedirect(reverse("admin:catalog_product_change", args=[copies[0].pk]))

    @admin.action(description="غیرفعال‌سازی")
    def deactivate(self, request, queryset):
        for product in queryset:
            product.is_active = False
            product.save(update_fields=["is_active", "updated_at"])


@admin.register(Variant)
class VariantAdmin(admin.ModelAdmin):
    list_display = ["product", "size", "color", "stock", "sku"]
    list_filter = ["size", "color"]
    list_editable = ["stock"]
    search_fields = ["sku", "product__title"]
    list_select_related = ["product"]


@admin.register(CampaignType)
class CampaignTypeAdmin(admin.ModelAdmin):
    list_display = ["name", "slug"]
    search_fields = ["name", "slug"]

    def get_readonly_fields(self, request, obj=None):
        return ["slug"] if obj else []


class CampaignProductInline(admin.TabularInline):
    model = CampaignProduct
    autocomplete_fields = ["product"]
    extra = 0


class CampaignAdminForm(forms.ModelForm):
    class Meta:
        model = Campaign
        fields = "__all__"


class CampaignBulkAdminForm(CampaignAdminForm):
    bulk_all_products = forms.BooleanField(
        label="افزودن همه محصولات فعال",
        help_text="با انتخاب این گزینه، فیلتر دسته‌بندی اعمال نمی‌شوند.",
        required=False,
    )
    bulk_category = forms.ModelMultipleChoiceField(
        widget=admin.widgets.FilteredSelectMultiple("دسته‌بندی‌ها", is_stacked=False),
        queryset=Category.objects.filter(is_active=True),
        label="افزودن محصولات دسته‌بندی",
        required=False,
    )


@admin.register(Campaign)
class CampaignAdmin(admin.ModelAdmin):
    form = CampaignAdminForm
    inlines = [CampaignProductInline]
    list_display = ["title", "type", "priority", "start_at", "end_at", "is_active"]
    list_filter = ["type", "is_active"]
    search_fields = ["title", "slug"]
    prepopulated_fields = {"slug": ("title",)}

    def get_form(self, request, obj=None, **kwargs):
        if request.user.has_perm("catalog.add_campaignproduct"):
            kwargs["form"] = CampaignBulkAdminForm
        return super().get_form(request, obj, **kwargs)

    def save_related(self, request, form, formsets, change) -> None:
        super().save_related(request, form, formsets, change)
        if not request.user.has_perm("catalog.add_campaignproduct"):
            return
        all_products = form.cleaned_data.get("bulk_all_products")
        categories = form.cleaned_data.get("bulk_category")
        if not (all_products or categories):
            return
        products = Product.objects.filter(is_active=True).exclude(campaigns=form.instance)
        if not all_products:
            products = products.filter(category_id__in=active_category_descendants(c.pk for c in categories))
        for batch in batched(products.order_by("pk").values_list("pk", flat=True).iterator(chunk_size=500), 500):
            CampaignProduct.objects.bulk_create(
                [CampaignProduct(campaign=form.instance, product_id=pk) for pk in batch],
                ignore_conflicts=True,
            )
        transaction.on_commit(invalidate_catalog_cache)
