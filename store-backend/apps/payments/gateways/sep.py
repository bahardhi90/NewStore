"""SEP single-settlement internet payment gateway."""

import secrets
from urllib.parse import urlencode

import httpx
from django.conf import settings

from apps.core.pricing import toman_to_rial

from .base import GatewayError, PaymentGateway, StartResult, VerifyResult

BASE_URL = "https://sep.shaparak.ir"
TRANSACTION_API = "/verifyTxnRandomSessionkey/ipg"
MAX_SESSION_KEY = 2_147_483_647


class SepGateway(PaymentGateway):
    name = "sep"
    timeout = httpx.Timeout(15.0, connect=5.0)

    def _post(self, path: str, payload: dict) -> dict:
        try:
            response = httpx.post(f"{BASE_URL}{path}", json=payload, timeout=self.timeout)
            response.raise_for_status()
            body = response.json()
        except httpx.HTTPStatusError as exc:
            raise GatewayError(f"SEP returned HTTP {exc.response.status_code} at {path}") from exc
        except httpx.RequestError as exc:
            raise GatewayError(f"SEP request failed at {path} ({type(exc).__name__})") from exc
        except ValueError as exc:
            raise GatewayError(f"SEP returned invalid JSON at {path}") from exc
        if not isinstance(body, dict):
            raise GatewayError(f"Invalid SEP response at {path}")
        return body

    def start(self, *, amount_toman, description, callback_url, mobile, order_number, order=None) -> StartResult:
        terminal = self.config.terminal_id
        if not terminal:
            raise GatewayError("SEP terminal ID is missing")
        authority = f"sep-{secrets.token_hex(16)}"
        # SEP expects a JSON integer for the same key at token creation and verification.
        session_key = secrets.randbelow(MAX_SESSION_KEY) + 1
        body = self._post(
            "/OnlinePG/OnlinePG",
            {
                "Action": "Token",
                "TerminalId": str(terminal),
                "ResNum": authority,
                "RedirectUrl": settings.SEP_CALLBACK_URL,
                "Amount": toman_to_rial(amount_toman),
                "TxnRandomSessionKey": session_key,
            },
        )
        token = body.get("token")
        if body.get("status") != 1 or not isinstance(token, str) or not token:
            raise GatewayError("SEP declined the token request")
        return StartResult(
            authority=authority,
            redirect_url=f"{BASE_URL}/OnlinePG/SendToken?{urlencode({'token': token})}",
            raw={"terminal_id": terminal, "session_key": session_key},
        )

    def verify(self, *, authority, amount_toman, context=None) -> VerifyResult:
        context = context or {}
        start = context.get("start_response") or {}
        ref_num = context.get("tracking_code")
        terminal = start.get("terminal_id")
        session_key = start.get("session_key")
        if not ref_num or not terminal or session_key is None:
            raise GatewayError("SEP verification is missing transaction details")
        if type(session_key) is not int or not 1 <= session_key <= MAX_SESSION_KEY:
            raise GatewayError("SEP payment was started with an unsupported session key format")
        payload = {"RefNum": ref_num, "TerminalNumber": terminal, "TxnRandomSessionKey": session_key}
        body = self._post(f"{TRANSACTION_API}/VerifyTransaction", payload)
        code = body.get("ResultCode")
        if code in (-6, 5):
            return VerifyResult(success=False, raw={"result_code": code})
        # Code 2 reports a previous verification, for example after a lost response.
        if code not in (0, 2) or (code == 0 and body.get("Success") is not True):
            if type(code) is int:
                raise GatewayError(f"SEP could not verify the transaction (ResultCode {code})")
            raise GatewayError("SEP could not verify the transaction")

        detail = body.get("TransactionDetail") or body.get(" TransactionDetail")
        if not isinstance(detail, dict) or detail.get("RefNum") != ref_num or detail.get("TerminalNumber") != terminal:
            raise GatewayError("SEP verification returned a different transaction")
        expected = toman_to_rial(amount_toman)
        original, charged = detail.get("OrginalAmount"), detail.get("AffectiveAmount")
        if type(original) is not int or type(charged) is not int:
            raise GatewayError("SEP verification did not return the transaction amounts")
        if original != expected or charged != expected:
            reversal = self._post(f"{TRANSACTION_API}/ReverseTransaction", payload)
            reverse_code = reversal.get("ResultCode")
            if reverse_code != 2 and (reverse_code != 0 or reversal.get("Success") is not True):
                raise GatewayError("SEP could not reverse the mismatched transaction")
            return VerifyResult(success=False, raw={"error": "amount_mismatch", "ref_num": ref_num})

        return VerifyResult(
            success=True,
            ref_id=str(detail.get("RRN") or ref_num),
            card_pan=str(detail.get("MaskedPan") or ""),
            raw={"result_code": code, "ref_num": ref_num, "amount_rial": charged},
        )
