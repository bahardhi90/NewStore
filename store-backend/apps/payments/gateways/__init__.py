from ..models import PaymentMethod
from .base import GatewayError, PaymentPending, PaymentGateway, StartResult, VerifyResult
from .digipay import DigipayGateway
from .fake import FakeGateway
from .sep import SepGateway
from .snapppay import SnappPayGateway
from .torobpay import TorobPayGateway
from .zarinpal import ZarinpalGateway

GATEWAYS: dict[str, type[PaymentGateway]] = {
    DigipayGateway.name: DigipayGateway,
    FakeGateway.name: FakeGateway,
    SepGateway.name: SepGateway,
    SnappPayGateway.name: SnappPayGateway,
    TorobPayGateway.name: TorobPayGateway,
    ZarinpalGateway.name: ZarinpalGateway,
}


def get_gateway(name: str) -> PaymentGateway:
    """Works for disabled methods too, so payments already in progress can still be verified."""
    try:
        gateway_class = GATEWAYS[name]
    except KeyError as exc:
        raise RuntimeError(f"Unknown payment gateway: {name}") from exc
    return gateway_class(PaymentMethod.objects.filter(code=name).first() or PaymentMethod(code=name))


__all__ = ["GatewayError", "PaymentGateway", "PaymentPending", "StartResult", "VerifyResult", "get_gateway"]
