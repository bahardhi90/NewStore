from datetime import timedelta

from celery import shared_task
from django.utils import timezone

from apps.core.exceptions import StoreError

from .models import Payment, PaymentCode, PaymentStatus
from .services import verify_payment


@shared_task(ignore_result=True)
def reconcile_torobpay() -> None:
    """Recover completed payments when the browser never returns or settlement times out."""
    now = timezone.now()
    pending = Payment.objects.filter(
        gateway=PaymentCode.TOROBPAY,
        status=PaymentStatus.INITIATED,
        authority__isnull=False,
        created_at__gte=now - timedelta(days=2),
        updated_at__lte=now - timedelta(minutes=1),
    ).order_by("updated_at", "pk")

    for pk, authority in list(pending.values_list("pk", "authority")[:30]):
        # Claim each poll across overlapping runs. Browser verification uses the same row lock.
        if not pending.filter(pk=pk).update(updated_at=now):
            continue
        try:
            verify_payment(authority, "OK")
        except StoreError as exc:
            if exc.error_code not in {"payment_pending", "gateway_error"}:
                raise
