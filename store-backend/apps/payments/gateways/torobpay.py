"""TorobPay CPG checkout. All provider amounts are in rial."""

from secrets import token_hex
from urllib.parse import urlsplit

import httpx

from apps.core.pricing import toman_to_rial

from .base import GatewayError, PaymentPending, StartResult, VerifyResult
from .oauth import OAuthGateway

LIVE_URL = "https://cpg.torobpay.com"
PAYMENT_API = "/api/online/payment/v1"


class TorobPayGateway(OAuthGateway):
    name = "torobpay"
    timeout = httpx.Timeout(8, connect=3)

    @property
    def api_base(self) -> str:
        url = (self.config.api_url or LIVE_URL).rstrip("/")
        parsed = urlsplit(url)
        if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.query or parsed.fragment:
            raise GatewayError("Invalid TorobPay API URL")
        if self.config.sandbox and parsed.hostname == urlsplit(LIVE_URL).hostname:
            raise GatewayError("TorobPay sandbox requires a separate API URL")
        return url

    def _request_token(self) -> httpx.Response:
        return httpx.post(
            f"{self.api_base}/api/online/v1/oauth/token",
            json={"username": self.config.username, "password": self.config.password},
            auth=(self.config.client_id, self.config.client_secret),
            timeout=self.timeout,
        )

    @staticmethod
    def _data(body: dict) -> dict:
        if isinstance(body, dict) and body.get("successful") is True and isinstance(body.get("response"), dict):
            return body["response"]
        return {}

    def eligible(self, amount_toman: int) -> bool:
        body = self._call("GET", "/api/online/offer/v1/eligible", params={"amount": toman_to_rial(amount_toman)})
        return self._data(body).get("eligible") is True

    def start(self, *, amount_toman, description, callback_url, mobile, order_number, order=None) -> StartResult:
        if order is None:
            raise GatewayError("TorobPay requires a persisted order")
        authority = f"torobpay-{token_hex(16)}"
        address = order.address
        if not all(address.get(field) for field in ("address_line", "postal_code", "receiver_name", "city", "province")):
            raise GatewayError("TorobPay requires a complete shipping address")
        amount = toman_to_rial(amount_toman)
        items = [
            {
                "id": str(item.pk),
                "name": item.title,
                "count": item.quantity,
                "amount": toman_to_rial(item.final_unit_price),
                "category": self.config.category or (item.product.category.name if item.product else "other"),
                "commissionType": 0,
            }
            for item in order.items.select_related("product__category")
        ]
        body = self._call(
            "POST",
            f"{PAYMENT_API}/token",
            json={
                "amount": amount,
                "paymentMethodTypeDto": "ONLINE_CREDIT",
                "returnURL": self.post_callback_url(authority),
                "transactionId": authority,
                "address": address["address_line"],
                "postalCode": address["postal_code"],
                "customer_full_name": address["receiver_name"],
                "city": address["city"],
                "province": address["province"],
                "registration_phone_number": mobile,
                "cartList": [
                    {
                        "cartId": order_number,
                        "totalAmount": amount,
                        "shippingAmount": toman_to_rial(order.shipping_cost),
                        "isShipmentIncluded": True,
                        "cartItems": items,
                    }
                ],
            },
        )
        data = self._data(body)
        token, redirect = data.get("paymentToken"), data.get("paymentPageUrl")
        if not isinstance(token, str) or not token or not isinstance(redirect, str):
            raise GatewayError("TorobPay did not return a payment token and URL")
        parsed = urlsplit(redirect)
        if parsed.scheme != "https" or not parsed.hostname or parsed.username:
            raise GatewayError("TorobPay returned an invalid payment URL")
        return StartResult(authority=authority, redirect_url=redirect, raw={"payment_token": token, "redirect_url": redirect})

    def _status(self, token: str, authority: str, amount_toman: int) -> str:
        data = self._data(self._call("GET", f"{PAYMENT_API}/status", params={"paymentToken": token}))
        if data.get("transactionId") != authority or data.get("amount") != toman_to_rial(amount_toman):
            raise GatewayError("TorobPay status did not match the stored transaction and amount")
        return data.get("status", "")

    def verify(self, *, authority, amount_toman, context=None) -> VerifyResult:
        context = context or {}
        token = (context.get("start_response") or {}).get("payment_token")
        if not token:
            raise GatewayError("Missing stored TorobPay payment token")

        status = self._status(token, authority, amount_toman)
        if status == "REVERT":
            return VerifyResult(success=False, raw={"status": status})
        if status != "SETTLE":
            if not context.get("can_verify") or status not in {"PENDING", "VERIFY"}:
                raise PaymentPending("TorobPay payment has not settled")
            payload = {"paymentToken": token}
            if status == "PENDING":
                reply = self._call("POST", f"{PAYMENT_API}/verify", json=payload)
                verified = self._data(reply)
                if not verified:
                    error = reply.get("error") if isinstance(reply, dict) else None
                    if isinstance(error, dict) and str(error.get("code")) == "1053":
                        raise PaymentPending("TorobPay payment is awaiting verification")
                    raise GatewayError("TorobPay rejected payment verification")
                if verified.get("transactionId") != authority:
                    raise GatewayError("TorobPay verify returned a different transaction")
            settled = self._data(self._call("POST", f"{PAYMENT_API}/settle", json=payload))
            if settled and settled.get("transactionId") != authority:
                raise GatewayError("TorobPay settle returned a different transaction")
            if self._status(token, authority, amount_toman) != "SETTLE":
                raise PaymentPending("TorobPay payment is awaiting settlement")
        return VerifyResult(success=True, ref_id=authority, raw={"status": "SETTLE"})
