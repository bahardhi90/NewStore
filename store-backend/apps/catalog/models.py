from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, RegexValidator
from django.db import models

from apps.core.models import TimeStampedModel
from apps.core.pricing import calc_final_price


HEX_COLOR = RegexValidator(r"^#[0-9a-fA-F]{6}\Z", "رنگ را به‌صورت #RRGGBB وارد کنید.")


class Category(TimeStampedModel):
    name = models.CharField("نام", max_length=100)
    slug = models.SlugField("اسلاگ", max_length=120, unique=True, allow_unicode=True)
    parent = models.ForeignKey(
        "self", on_delete=models.PROTECT, null=True, blank=True, related_name="children", verbose_name="والد"
    )
    image = models.ImageField("تصویر", upload_to="categories/", null=True, blank=True)
    order = models.PositiveIntegerField("ترتیب", default=0)
    is_active = models.BooleanField("فعال", default=True)

    class Meta:
        verbose_name = "دسته‌بندی"
        verbose_name_plural = "دسته‌بندی‌ها"
        ordering = ["order", "name"]

    def __str__(self) -> str:
        return self.name


class Collection(TimeStampedModel):
    title = models.CharField("عنوان", max_length=100)
    slug = models.SlugField("اسلاگ", max_length=120, unique=True, allow_unicode=True)
    description = models.TextField("توضیحات", blank=True)
    banner = models.ImageField("بنر", upload_to="collections/")
    banner_mobile = models.ImageField("بنر موبایل", upload_to="collections/", null=True, blank=True)
    is_active = models.BooleanField("فعال", default=True)
    is_featured = models.BooleanField("نمایش در صفحه اصلی", default=False)
    order = models.PositiveIntegerField("ترتیب", default=0)

    class Meta:
        verbose_name = "کالکشن"
        verbose_name_plural = "کالکشن‌ها"
        ordering = ["order", "-created_at"]

    def __str__(self) -> str:
        return self.title


class Product(TimeStampedModel):
    title = models.CharField("عنوان", max_length=200)
    slug = models.SlugField("اسلاگ", max_length=220, unique=True, allow_unicode=True)
    description = models.TextField("توضیحات", blank=True)
    category = models.ForeignKey(Category, on_delete=models.PROTECT, related_name="products", verbose_name="دسته‌بندی")
    collections = models.ManyToManyField(Collection, related_name="products", blank=True, verbose_name="کالکشن‌ها")
    base_price = models.PositiveIntegerField("قیمت پایه (تومان)")
    discount_percent = models.PositiveSmallIntegerField("درصد تخفیف", default=0, validators=[MaxValueValidator(90)])
    final_price = models.PositiveIntegerField("قیمت نهایی (تومان)", editable=False, default=0)
    is_active = models.BooleanField("فعال", default=True)
    sales_count = models.PositiveIntegerField("تعداد فروش", default=0, editable=False)

    class Meta:
        verbose_name = "محصول"
        verbose_name_plural = "محصولات"
        ordering = ["-created_at", "-id"]
        indexes = [
            models.Index(fields=["is_active", "-created_at"], name="product_active_new_idx"),
            models.Index(fields=["is_active", "final_price"], name="product_active_price_idx"),
            models.Index(fields=["is_active", "discount_percent"], name="product_active_disc_idx"),
            models.Index(fields=["is_active", "-sales_count"], name="product_active_sales_idx"),
        ]

    def __str__(self) -> str:
        return self.title

    def save(self, *args, **kwargs) -> None:
        self.final_price = calc_final_price(self.base_price, self.discount_percent)
        update_fields = kwargs.get("update_fields")
        if update_fields is not None and ({"base_price", "discount_percent"} & set(update_fields)):
            kwargs["update_fields"] = list(set(update_fields) | {"final_price"})
        super().save(*args, **kwargs)


class Variant(TimeStampedModel):
    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name="variants", verbose_name="محصول")
    size = models.CharField("سایز", max_length=10, db_index=True)
    color = models.CharField("رنگ", max_length=30, db_index=True)
    color_hex = models.CharField("کد رنگ", max_length=7, blank=True)
    stock = models.PositiveIntegerField("موجودی", default=0)
    sku = models.CharField("SKU", max_length=50, unique=True)

    class Meta:
        verbose_name = "تنوع"
        verbose_name_plural = "تنوع‌ها"
        ordering = ["id"]
        constraints = [models.UniqueConstraint(fields=["product", "size", "color"], name="unique_variant_per_product")]

    def __str__(self) -> str:
        return f"{self.product.title} / {self.size} / {self.color}"

    def normalize(self) -> None:
        """Treat ' s' and 'S' as the same size, otherwise the filters list it twice."""
        self.size = normalize_size(self.size)
        self.color = " ".join((self.color or "").split())

    def clean(self) -> None:
        # Runs before the unique (product, size, color) check in admin forms.
        self.normalize()
        super().clean()

    def save(self, *args, **kwargs) -> None:
        self.normalize()
        super().save(*args, **kwargs)


def normalize_size(size: str) -> str:
    return " ".join((size or "").split()).upper()


class ProductImage(TimeStampedModel):
    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name="images", verbose_name="محصول")
    image = models.ImageField("تصویر", upload_to="products/")
    color = models.CharField(
        "رنگ", max_length=30, blank=True, help_text="با انتخاب این رنگ در صفحه محصول، این تصویر نمایش داده می‌شود."
    )
    alt = models.CharField("متن جایگزین", max_length=200, blank=True)
    order = models.PositiveIntegerField("ترتیب", default=0)

    class Meta:
        verbose_name = "تصویر محصول"
        verbose_name_plural = "تصاویر محصول"
        ordering = ["order", "id"]

    def __str__(self) -> str:
        return f"{self.product.title} #{self.order}"


class CampaignType(models.Model):
    name = models.CharField("نام", max_length=100)
    slug = models.SlugField("اسلاگ", max_length=64, unique=True, allow_unicode=True)

    class Meta:
        ordering = ["name"]
        verbose_name = "نوع کمپین"
        verbose_name_plural = "انواع کمپین"

    def __str__(self) -> str:
        return self.name

    def save(self, *args, **kwargs) -> None:
        if not self._state.adding:
            current = type(self).objects.using(kwargs.get("using") or self._state.db).get(pk=self.pk)
            if current.slug != self.slug:
                raise ValidationError({"slug": "اسلاگ نوع کمپین قابل تغییر نیست."})
        super().save(*args, **kwargs)


class Campaign(TimeStampedModel):
    title = models.CharField("عنوان", max_length=150)
    slug = models.SlugField("اسلاگ", max_length=160, unique=True, allow_unicode=True)
    type = models.ForeignKey(
        CampaignType, to_field="slug", db_column="type", on_delete=models.PROTECT,
        default="custom", verbose_name="نوع کمپین",
    )
    description = models.TextField("توضیحات", blank=True)
    banner_desktop = models.ImageField("بنر دسکتاپ", upload_to="campaigns/", blank=True)
    banner_mobile = models.ImageField("بنر موبایل", upload_to="campaigns/", blank=True)
    background_color = models.CharField("رنگ پس‌زمینه", max_length=7, blank=True, validators=[HEX_COLOR])
    text_color = models.CharField("رنگ متن", max_length=7, blank=True, validators=[HEX_COLOR])
    accent_color = models.CharField("رنگ تأکیدی", max_length=7, blank=True, validators=[HEX_COLOR])
    start_at = models.DateTimeField("شروع")
    end_at = models.DateTimeField("پایان")
    is_active = models.BooleanField("فعال", default=False)
    priority = models.PositiveIntegerField("اولویت", default=0)
    discount_percent = models.PositiveSmallIntegerField("درصد تخفیف", default=0, validators=[MaxValueValidator(100)])
    products = models.ManyToManyField(Product, through="CampaignProduct", related_name="campaigns")

    class Meta:
        ordering = ["-priority", "id"]
        verbose_name = "کمپین"
        verbose_name_plural = "کمپین‌ها"
        constraints = [
            models.CheckConstraint(condition=models.Q(end_at__gt=models.F("start_at")), name="campaign_valid_dates"),
            models.CheckConstraint(condition=models.Q(discount_percent__lte=100), name="campaign_valid_discount"),
        ]

    def __str__(self) -> str:
        return self.title

    def clean(self) -> None:
        super().clean()
        if self.start_at and self.end_at and self.end_at <= self.start_at:
            raise ValidationError({"end_at": "پایان باید پس از شروع باشد."})


class CampaignProduct(TimeStampedModel):
    campaign = models.ForeignKey(Campaign, on_delete=models.CASCADE, related_name="entries", verbose_name="کمپین")
    product = models.ForeignKey(
        Product, on_delete=models.CASCADE, related_name="campaign_entries", verbose_name="محصول"
    )
    special_price = models.PositiveIntegerField("قیمت ویژه", null=True, blank=True)
    extra_discount_percent = models.PositiveSmallIntegerField(
        "تخفیف اضافه", default=0, validators=[MaxValueValidator(100)]
    )
    stock_limit = models.PositiveIntegerField("سقف تعداد", null=True, blank=True)
    order = models.PositiveIntegerField("ترتیب", default=0)

    class Meta:
        ordering = ["order", "id"]
        verbose_name = "محصول کمپین"
        verbose_name_plural = "محصولات کمپین"
        constraints = [
            models.UniqueConstraint(fields=["campaign", "product"], name="campaign_unique_product"),
            models.CheckConstraint(condition=models.Q(extra_discount_percent__lte=100), name="campaign_entry_discount"),
            models.CheckConstraint(
                condition=models.Q(special_price__isnull=True) | models.Q(extra_discount_percent=0),
                name="campaign_entry_single_price_rule",
            ),
        ]

    def clean(self) -> None:
        super().clean()
        if self.special_price is not None:
            if self.extra_discount_percent:
                raise ValidationError({"extra_discount_percent": "قیمت ویژه و تخفیف اضافه هم‌زمان مجاز نیستند."})
            if self.product_id and self.special_price > self.product.final_price:
                raise ValidationError({"special_price": "قیمت ویژه نباید از قیمت عادی محصول بیشتر باشد."})
