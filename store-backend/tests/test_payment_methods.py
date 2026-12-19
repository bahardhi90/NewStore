from unittest import mock

import httpx
import pytest
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.test import override_settings

from apps.orders.models import Order, OrderStatus
from apps.payments.admin import PaymentMethodForm
from apps.payments.models import Payment, PaymentCode, PaymentMethod, PaymentStatus

from .test_orders_payments import checkout

pytestmark = pytest.mark.django_db

CREDENTIALS = {"username": "shop", "password": "secret", "client_id": "cid", "client_secret": "csecret"}


@pytest.fixture(autouse=True)
def clean_cache():
    cache.clear()


@pytest.fixture
def admin_client(client):
    client.force_login(get_user_model().objects.create_superuser("09120000000", "password"))
    return client


def enable(code: str, **fields) -> PaymentMethod:
    PaymentMethod.objects.filter(code=code).update(is_active=True, **CREDENTIALS, **fields)
    return PaymentMethod.objects.get(code=code)


def json_response(body: dict, status: int = 200) -> httpx.Response:
    return httpx.Response(status, json=body, request=httpx.Request("POST", "https://gateway.test"))


def token_response() -> httpx.Response:
    return json_response({"access_token": "tok", "expires_in": 3600})


def start(client, order_id: int, method: str | None = None):
    payload = {"order_id": order_id, **({"method": method} if method else {})}
    return client.post("/api/payments/start/", payload, format="json")


def test_migration_seeds_every_method_with_installments_off():
    assert set(PaymentMethod.objects.values_list("code", flat=True)) == set(PaymentCode.values)
    assert not PaymentMethod.objects.get(code="digipay").is_active
    assert not PaymentMethod.objects.get(code="snapppay").is_active
    assert not PaymentMethod.objects.get(code="sep").is_active
    assert not PaymentMethod.objects.get(code="torobpay").is_active


def test_methods_endpoint_lists_only_active_and_hides_secrets(api_client):
    enable("digipay")
    body = api_client.get("/api/payments/methods/").json()
    assert [m["code"] for m in body] == ["digipay", "fake"]
    assert set(body[0]) == {"code", "title", "description", "logo", "is_installment", "min_amount", "max_amount"}


@override_settings(PAYMENT_GATEWAY="zarinpal")
def test_fake_gateway_is_never_available_outside_dev(api_client, auth_client, variant, address, shipping):
    assert api_client.get("/api/payments/methods/").json() == []
    order = checkout(auth_client, variant, address, shipping).json()
    response = start(auth_client, order["id"], "fake")
    assert response.status_code == 400
    assert response.json()["code"] == "payment_method_unavailable"
    assert not Payment.objects.exists()


def test_disabled_method_is_rejected(auth_client, variant, address, shipping):
    order = checkout(auth_client, variant, address, shipping).json()
    assert start(auth_client, order["id"], "digipay").json()["code"] == "payment_method_unavailable"


def test_amount_limits_are_enforced(auth_client, variant, address, shipping):
    enable("snapppay", min_amount=99_000_000)
    order = checkout(auth_client, variant, address, shipping).json()
    assert start(auth_client, order["id"], "snapppay").json()["code"] == "payment_method_unavailable"


def test_cannot_activate_without_credentials():
    method = PaymentMethod.objects.get(code="snapppay")
    method.is_active = True
    with pytest.raises(ValidationError):
        method.full_clean()


def test_admin_form_keeps_secret_when_left_blank():
    method = enable("digipay")
    data = {
        "code": method.code,
        "title": method.title,
        "order": method.order,
        "is_active": True,
        "username": "shop",
        "client_id": "cid",
        "password": "",
        "client_secret": "",
    }
    form = PaymentMethodForm(data, instance=method)
    assert form.is_valid(), form.errors
    saved = form.save()
    assert saved.password == "secret"
    assert saved.client_secret == "csecret"


@pytest.mark.parametrize("code", ["zarinpal", "digipay", "snapppay", "sep", "torobpay"])
def test_admin_pages_open_and_show_the_right_fields(admin_client, code):
    method = PaymentMethod.objects.get(code=code)
    assert admin_client.get("/admin/payments/paymentmethod/").status_code == 200
    page = admin_client.get(f"/admin/payments/paymentmethod/{method.pk}/change/")
    assert page.status_code == 200
    assert (b'name="client_secret"' in page.content) == (code in ("digipay", "snapppay", "torobpay"))
    assert (b'name="merchant_id"' in page.content) == (code == "zarinpal")
    assert (b'name="terminal_id"' in page.content) == (code == "sep")


def test_torobpay_admin_can_enable_configured_gateway():
    method = PaymentMethod.objects.get(code=PaymentCode.TOROBPAY)
    data = {"code": method.code, "title": method.title, "order": method.order, "is_active": True}
    assert not PaymentMethodForm(data, instance=method).is_valid()
    assert not PaymentMethodForm({**data, **CREDENTIALS, "sandbox": True}, instance=method).is_valid()
    form = PaymentMethodForm({**data, **CREDENTIALS}, instance=method)
    assert form.is_valid(), form.errors
    assert form.save().is_active


def test_torobpay_checkout_requires_provider_eligibility(api_client, auth_client, variant, address, shipping):
    enable("torobpay")
    assert "torobpay" not in {item["code"] for item in api_client.get("/api/payments/methods/").json()}
    order = checkout(auth_client, variant, address, shipping).json()
    not_eligible = json_response({"successful": True, "response": {"eligible": False}})
    with (
        mock.patch("httpx.post", return_value=token_response()),
        mock.patch("httpx.request", return_value=not_eligible) as request,
    ):
        response = api_client.get("/api/payments/methods/", {"amount": order["total"]})
        assert "torobpay" not in {item["code"] for item in response.json()}
        assert start(auth_client, order["id"], "torobpay").json()["code"] == "payment_method_unavailable"
    assert request.call_args.kwargs["params"] == {"amount": order["total"] * 10}
    assert not Payment.objects.exists()


@pytest.mark.parametrize("outcome", ["success", "amount_mismatch", "already_settled", "settle_retry", "reconciled", "still_pending", "reverted"])
def test_torobpay_payment(auth_client, api_client, variant, address, shipping, outcome):
    from datetime import timedelta

    from django.utils import timezone

    from apps.payments.tasks import reconcile_torobpay

    enable("torobpay")
    order = checkout(auth_client, variant, address, shipping).json()
    authority = ""
    provider_status = "PENDING"
    settling = False

    def ok(**fields):
        return json_response({"successful": True, "response": fields})

    def provider(method, url, **kwargs):
        nonlocal authority, provider_status, settling
        assert kwargs["headers"]["Authorization"] == "Bearer tok"
        if url.endswith("/eligible"):
            assert method == "GET"
            assert kwargs["params"] == {"amount": order["total"] * 10}
            return ok(eligible=True)
        if url.endswith("/payment/v1/token"):
            data = kwargs["json"]
            authority = data["transactionId"]
            assert data["amount"] == order["total"] * 10
            assert data["returnURL"].endswith(f"?authority={authority}")
            assert data["paymentMethodTypeDto"] == "ONLINE_CREDIT"
            assert data["postalCode"] == address.postal_code
            assert data["cartList"][0]["cartItems"][0]["amount"] == order["items"][0]["final_unit_price"] * 10
            assert data["cartList"][0]["totalAmount"] == order["total"] * 10
            return ok(paymentToken="private-payment-token", paymentPageUrl="https://torobpay.test/pay")
        if url.endswith("/status"):
            assert kwargs["params"] == {"paymentToken": "private-payment-token"}
            amount = order["total"] * 10
            return ok(transactionId=authority, status=provider_status, amount=amount - (10 if outcome == "amount_mismatch" else 0))
        assert kwargs["json"] == {"paymentToken": "private-payment-token"}
        if url.endswith("/verify"):
            assert provider_status == "PENDING"
            if outcome == "still_pending":
                return json_response({"successful": False, "error": {"code": 1053}}, status=400)
            provider_status = "VERIFY"
            return ok(transactionId=authority)
        assert url.endswith("/settle") and provider_status == "VERIFY"
        if outcome == "settle_retry" and not settling:
            settling = True
            raise httpx.ReadTimeout("settlement response timed out")
        provider_status = "SETTLE"
        return ok(transactionId=authority)

    with mock.patch("httpx.post", return_value=token_response()) as login, mock.patch("httpx.request", side_effect=provider):
        response = api_client.get("/api/payments/methods/", {"amount": order["total"]})
        assert "torobpay" in {item["code"] for item in response.json()}
        started = start(auth_client, order["id"], "torobpay")
        assert started.status_code == 200 and started.json()["redirect_url"] == "https://torobpay.test/pay"
        assert start(auth_client, order["id"], "torobpay").json() == started.json()
        assert login.call_args.kwargs["auth"] == ("cid", "csecret")
        assert login.call_args.kwargs["json"] == {"username": "shop", "password": "secret"}
        payment = Payment.objects.get(pk=started.json()["payment_id"])

        if outcome == "already_settled":
            provider_status = "SETTLE"
        if outcome == "reverted":
            provider_status = "REVERT"
        if outcome == "reconciled":
            Payment.objects.filter(pk=payment.pk).update(updated_at=timezone.now() - timedelta(minutes=2))
            reconcile_torobpay()

        verification = f"/api/payments/verify/?Authority={authority}&Status={'NOK' if outcome == 'reconciled' else 'OK'}"
        result = api_client.get(verification)
        if outcome in ("still_pending", "reverted"):
            assert Order.objects.get(pk=order["id"]).status == OrderStatus.PENDING
            payment.refresh_from_db()
            if outcome == "still_pending":
                assert result.status_code == 409 and payment.status == PaymentStatus.INITIATED
            else:
                assert result.json()["status"] == "failed" and payment.status == PaymentStatus.FAILED
            return
        if outcome in ("amount_mismatch", "settle_retry"):
            assert result.status_code == 502
            payment.refresh_from_db()
            assert payment.status == PaymentStatus.INITIATED
            assert Order.objects.get(pk=order["id"]).status == OrderStatus.PENDING
            if outcome == "amount_mismatch":
                return
            result = api_client.get(verification)

        assert result.json()["status"] == "success"
        assert result.json()["amount"] == order["total"]
        assert Order.objects.get(pk=order["id"]).status == OrderStatus.PAID
        with mock.patch("httpx.request") as request:
            assert api_client.get(verification).json() == result.json()
            request.assert_not_called()


@pytest.mark.parametrize("terminal_id", [None, 0])
def test_sep_requires_a_positive_terminal_id(terminal_id):
    method = PaymentMethod.objects.get(code=PaymentCode.SEP)
    method.terminal_id = terminal_id
    method.is_active = True
    with pytest.raises(ValidationError):
        method.full_clean()


@pytest.mark.parametrize("outcome", ["verified", "already_verified", "wrong_amount", "wrong_terminal", "duplicate"])
@override_settings(SEP_CALLBACK_URL="https://radawear.com/account/orders")
def test_sep_payment(auth_client, api_client, variant, address, shipping, outcome):
    enable("sep", terminal_id=12345)
    order = checkout(auth_client, variant, address, shipping).json()
    amount_rial = order["total"] * 10
    with mock.patch("httpx.post", return_value=json_response({"status": 1, "token": "test+token"})) as post:
        response = start(auth_client, order["id"], "sep")
    assert response.status_code == 200
    assert response.json()["redirect_url"] == "https://sep.shaparak.ir/OnlinePG/SendToken?token=test%2Btoken"
    payment = Payment.objects.get(pk=response.json()["payment_id"])
    token_payload = post.call_args.kwargs["json"]
    assert post.call_args.args[0] == "https://sep.shaparak.ir/OnlinePG/OnlinePG"
    assert token_payload["ResNum"] == payment.authority
    assert token_payload["RedirectUrl"] == "https://radawear.com/account/orders"
    assert token_payload["TerminalId"] == "12345"
    assert token_payload["Amount"] == amount_rial
    assert type(token_payload["TxnRandomSessionKey"]) is int
    assert 1 <= token_payload["TxnRandomSessionKey"] <= 2_147_483_647
    assert payment.raw_request["session_key"] == token_payload["TxnRandomSessionKey"]

    if outcome == "duplicate":
        Order.objects.filter(pk=order["id"]).update(status=OrderStatus.PAID)
        Payment.objects.create(
            order_id=order["id"], amount=order["total"], gateway=PaymentCode.FAKE, status=PaymentStatus.SUCCESS
        )

    # Verification must keep using the terminal and session key issued at payment start.
    PaymentMethod.objects.filter(code=PaymentCode.SEP).update(terminal_id=67890)
    detail = {
        "RefNum": "test+ref/1",
        "TerminalNumber": 12345 if outcome != "wrong_terminal" else 98765,
        "OrginalAmount": amount_rial,
        "AffectiveAmount": amount_rial if outcome != "wrong_amount" else amount_rial - 10,
        "RRN": "123456789",
    }
    duplicate = outcome == "already_verified"
    verification = {"Success": not duplicate, "ResultCode": 2 if duplicate else 0, "TransactionDetail": detail}
    params = {"Authority": payment.authority, "Status": "OK", "TrackingCode": detail["RefNum"]}
    replies = [json_response(verification), json_response({"Success": True, "ResultCode": 0})]
    with mock.patch("httpx.post", side_effect=replies) as post:
        result = api_client.get("/api/payments/verify/", params)
        if outcome != "wrong_terminal":
            assert api_client.get("/api/payments/verify/", params).json() == result.json()
    assert post.call_count == (2 if outcome == "wrong_amount" else 1)
    assert post.call_args_list[0].args[0].endswith("/VerifyTransaction")
    assert post.call_args_list[0].kwargs["json"] == {
        "RefNum": detail["RefNum"],
        "TerminalNumber": 12345,
        "TxnRandomSessionKey": token_payload["TxnRandomSessionKey"],
    }
    if outcome == "wrong_amount":
        assert post.call_args_list[1].args[0].endswith("/ReverseTransaction")
        assert result.json()["status"] == "failed"
    elif outcome == "wrong_terminal":
        assert result.status_code == 502
    elif outcome == "duplicate":
        payment.refresh_from_db()
        assert result.json()["status"] == "failed"
        assert payment.status == PaymentStatus.SUCCESS
        assert payment.needs_refund
    else:
        assert result.json()["status"] == "success"
        assert result.json()["ref_id"] == detail["RRN"]
    paid = outcome in ("verified", "already_verified", "duplicate")
    assert Order.objects.get(pk=order["id"]).status == (OrderStatus.PAID if paid else OrderStatus.PENDING)


def test_admin_list_checkbox_refuses_method_without_credentials(admin_client):
    methods = list(PaymentMethod.objects.all())
    data = {
        "form-TOTAL_FORMS": len(methods),
        "form-INITIAL_FORMS": len(methods),
        "_save": "1",
    }
    target = next(m for m in methods if m.code == "snapppay")
    for i, method in enumerate(methods):
        data[f"form-{i}-id"] = method.pk
        data[f"form-{i}-order"] = method.order
        if method.is_active or method == target:
            data[f"form-{i}-is_active"] = "on"
    response = admin_client.post("/admin/payments/paymentmethod/", data)
    assert response.status_code == 200
    assert "ابتدا این موارد را تکمیل کنید" in response.content.decode()
    assert not PaymentMethod.objects.get(code="snapppay").is_active


def test_site_settings_admin_opens_without_add_or_delete(admin_client):
    assert admin_client.get("/admin/content/sitesettings/").status_code == 200
    assert admin_client.get("/admin/content/sitesettings/1/change/").status_code == 200
    assert admin_client.get("/admin/content/sitesettings/add/").status_code == 403
    assert admin_client.get("/admin/content/sitesettings/1/delete/").status_code == 403


def test_digipay_credit_purchase_is_verified_and_delivered(auth_client, api_client, variant, address, shipping):
    enable("digipay")
    order = checkout(auth_client, variant, address, shipping).json()

    ticket = {"result": {"status": 0}, "ticket": "t", "redirectUrl": "https://digipay.test/pay"}
    with (
        mock.patch("httpx.post", return_value=token_response()),
        mock.patch("httpx.request", return_value=json_response(ticket)) as request,
    ):
        response = start(auth_client, order["id"], "digipay")
    assert response.json()["redirect_url"] == "https://digipay.test/pay"
    sent = request.call_args.kwargs["json"]
    assert sent["amount"] == order["total"] * 10
    assert sent["cellNumber"] == Order.objects.get().user.phone
    assert sent["callbackUrl"].startswith("http://localhost:3000/api/payments/callback?authority=DP")
    assert request.call_args.kwargs["headers"]["Authorization"] == "Bearer tok"

    authority = Payment.objects.get().authority
    verified = {"result": {"status": 0}, "providerId": authority, "amount": order["total"] * 10, "rrn": "777"}
    with mock.patch(
        "httpx.request", side_effect=[json_response(verified), json_response({"result": {"status": 0}})]
    ) as request:
        url = f"/api/payments/verify/?Authority={authority}&Status=OK&TrackingCode=TC1&Type=13"
        body = api_client.get(url).json()
    assert body["status"] == "success"
    assert body["ref_id"] == "777"
    assert request.call_args_list[0].args[1].endswith("/purchases/verify")
    assert request.call_args_list[1].args[1].endswith("/purchases/deliver")
    assert Order.objects.get(pk=order["id"]).status == OrderStatus.PAID


def test_digipay_amount_mismatch_fails(auth_client, api_client, variant, address, shipping):
    enable("digipay")
    order = checkout(auth_client, variant, address, shipping).json()
    ticket = {"result": {"status": 0}, "redirectUrl": "https://digipay.test/pay"}
    with (
        mock.patch("httpx.post", return_value=token_response()),
        mock.patch("httpx.request", return_value=json_response(ticket)),
    ):
        start(auth_client, order["id"], "digipay")
    authority = Payment.objects.get().authority
    verified = {"result": {"status": 0}, "providerId": authority, "amount": 10}
    with mock.patch("httpx.request", return_value=json_response(verified)):
        url = f"/api/payments/verify/?Authority={authority}&Status=OK&TrackingCode=TC1&Type=11"
        body = api_client.get(url).json()
    assert body["status"] == "failed"
    assert Order.objects.get(pk=order["id"]).status == OrderStatus.PENDING


def start_snapppay(auth_client, variant, address, shipping) -> tuple[dict, dict, str]:
    enable("snapppay")
    order = checkout(auth_client, variant, address, shipping).json()
    token = {"successful": True, "response": {"paymentToken": "PT", "paymentPageUrl": "https://snapp.test/pay"}}
    with (
        mock.patch("httpx.post", return_value=token_response()),
        mock.patch("httpx.request", return_value=json_response(token)) as request,
    ):
        assert start(auth_client, order["id"], "snapppay").json()["redirect_url"] == "https://snapp.test/pay"
    return order, request.call_args.kwargs["json"], Payment.objects.get().authority


def test_snapppay_sends_rial_cart_and_settles(auth_client, api_client, variant, address, shipping):
    order, sent, authority = start_snapppay(auth_client, variant, address, shipping)
    cart = sent["cartList"][0]
    assert sent["amount"] == cart["totalAmount"] == order["total"] * 10
    assert sent["mobile"].startswith("+989")
    assert cart["shippingAmount"] == order["shipping_cost"] * 10
    items_total = sum(item["amount"] * item["count"] for item in cart["cartItems"])
    assert items_total + cart["shippingAmount"] == cart["totalAmount"]

    done = json_response({"successful": True, "response": {}})
    with mock.patch("httpx.request", return_value=done) as request:
        body = api_client.get(f"/api/payments/verify/?Authority={authority}&Status=OK").json()
    assert body["status"] == "success"
    assert [call.args[1].rsplit("/", 1)[1] for call in request.call_args_list] == ["verify", "settle"]
    assert Order.objects.get(pk=order["id"]).status == OrderStatus.PAID


def test_snapppay_settle_failure_can_be_retried(auth_client, api_client, variant, address, shipping):
    order, _, authority = start_snapppay(auth_client, variant, address, shipping)
    failed = json_response({"successful": False})
    verify_ok = json_response({"successful": True})
    status_verify = json_response({"successful": True, "response": {"status": "VERIFY"}})
    with mock.patch("httpx.request", side_effect=[verify_ok, failed, status_verify]):
        response = api_client.get(f"/api/payments/verify/?Authority={authority}&Status=OK")
    assert response.status_code == 502
    assert Payment.objects.get().status == PaymentStatus.INITIATED

    # verify can not run twice at SnappPay, so the retry continues from the reported status
    with mock.patch("httpx.request", side_effect=[failed, status_verify, json_response({"successful": True})]):
        body = api_client.get(f"/api/payments/verify/?Authority={authority}&Status=OK").json()
    assert body["status"] == "success"
    assert Order.objects.get(pk=order["id"]).status == OrderStatus.PAID


def test_rejected_credentials_surface_as_gateway_error(auth_client, variant, address, shipping):
    enable("snapppay")
    order = checkout(auth_client, variant, address, shipping).json()
    with mock.patch("httpx.post", return_value=json_response({"error": "invalid_grant"}, 401)):
        response = start(auth_client, order["id"], "snapppay")
    assert response.status_code == 502
    assert response.json()["code"] == "gateway_error"
    assert Payment.objects.get().status == PaymentStatus.FAILED


def test_expired_token_is_refreshed_once(auth_client, variant, address, shipping):
    enable("snapppay")
    cache.set("payments:token:snapppay", "stale")
    order = checkout(auth_client, variant, address, shipping).json()
    token = {"successful": True, "response": {"paymentToken": "PT", "paymentPageUrl": "https://snapp.test/pay"}}
    with (
        mock.patch("httpx.post", return_value=token_response()),
        mock.patch("httpx.request", side_effect=[json_response({}, 401), json_response(token)]) as request,
    ):
        assert start(auth_client, order["id"], "snapppay").status_code == 200
    assert request.call_args.kwargs["headers"]["Authorization"] == "Bearer tok"
