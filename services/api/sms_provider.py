"""MeliPayamak panel REST adapter. All calls are bounded and sanitize provider errors."""

import json
import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Literal, Protocol
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener

from pydantic import SecretStr

MELIPAYAMAK_REST = "https://rest.payamak-panel.com/api/SendSMS/"
MAX_RESPONSE_BYTES = 16_384
_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")


def ir_mobile(value: str) -> str:
    """Canonical representation for lookup and quotas; formatting stays out of the identity."""
    number = value.strip().translate(_DIGITS)
    if not re.fullmatch(r"(?:0|\+98|0098)9[0-9]{9}", number):
        raise ValueError("invalid_iranian_mobile")
    return "+98" + number[-10:]


type Failure = Literal["unavailable", "rejected", "unknown", "invalid_response"]
type Operation = Literal[
    "GetCredit", "GetUserNumbers", "SendSMS", "BaseServiceNumber", "GetDeliveries2"
]


class SmsError(Exception):
    def __init__(self, kind: Failure) -> None:
        self.kind = kind
        super().__init__(kind)


@dataclass(frozen=True)
class Receipt:
    message_id: int


class SmsProvider(Protocol):
    def credit(self) -> Decimal: ...

    def sender_lines(self) -> tuple[str, ...]: ...

    def send_text(self, mobile: str, sender: str, text: str) -> Receipt: ...

    def send_pattern(self, mobile: str, body_id: int, parameters: tuple[str, ...]) -> Receipt: ...

    def delivery_code(self, message_id: int) -> int: ...


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(
        self, req: Request, fp: object, code: int, msg: str, headers: object, newurl: str
    ) -> Request | None:
        return None


class MeliPayamak:
    def __init__(self, user: str, api_key: SecretStr) -> None:
        self._user = user
        self._key = api_key
        self._opener = build_opener(NoRedirect())

    def _post(
        self, operation: Operation, arguments: dict[str, str], *, could_send: bool = False
    ) -> object:
        form = {
            "username": self._user,
            "password": self._key.get_secret_value(),
            **arguments,
        }
        # The host and operation paths are application constants and redirects are disabled.
        request = Request(  # noqa: S310
            MELIPAYAMAK_REST + operation,
            data=urlencode(form, encoding="utf-8").encode("ascii"),
            headers={"Accept": "application/json"},
            method="POST",
        )
        try:
            with self._opener.open(request, timeout=5) as reply:
                body = reply.read(MAX_RESPONSE_BYTES + 1)
        except HTTPError as exc:
            exc.close()
            if 400 <= exc.code < 500 and exc.code not in {408, 429}:
                raise SmsError("rejected") from None
            raise SmsError("unknown" if could_send else "unavailable") from None
        except (URLError, OSError):
            raise SmsError("unknown" if could_send else "unavailable") from None
        try:
            if len(body) > MAX_RESPONSE_BYTES:
                raise ValueError
            result = json.loads(body)
            if not isinstance(result, dict):
                raise ValueError
            value: object
            if operation == "GetUserNumbers" and "MyBase" in result:
                base = result["MyBase"]
                if not isinstance(base, dict):
                    raise ValueError
                status = _integer(base["RetStatus"])
                value = None
                if status == 1:
                    lines = result["Data"]
                    if not isinstance(lines, list) or not all(
                        isinstance(line, dict) and "Number" in line for line in lines
                    ):
                        raise ValueError
                    value = [line["Number"] for line in lines]
            else:
                status = _integer(result["RetStatus"])
                value = result["Value"]
        except (KeyError, ValueError):
            raise SmsError("unknown" if could_send else "invalid_response") from None
        if status != 1:
            raise SmsError("rejected")
        return value

    def credit(self) -> Decimal:
        value = self._post("GetCredit", {})
        try:
            amount = Decimal(str(value))
            if not amount.is_finite() or not 0 <= amount <= 10**12:
                raise InvalidOperation
        except InvalidOperation:
            raise SmsError("invalid_response") from None
        return amount

    def sender_lines(self) -> tuple[str, ...]:
        value = self._post("GetUserNumbers", {})
        try:
            data = json.loads(value) if isinstance(value, str) else value
            if not isinstance(data, list) or not all(
                isinstance(line, str) and re.fullmatch(r"[0-9]{4,24}", line) for line in data
            ):
                raise ValueError
            return tuple(data)
        except ValueError:
            raise SmsError("invalid_response") from None

    def send_text(self, mobile: str, sender: str, text: str) -> Receipt:
        if not re.fullmatch(r"[0-9]{4,24}", sender) or not 1 <= len(text.strip()) <= 500:
            raise ValueError("invalid_sms_text_or_sender")
        return _receipt(
            self._post(
                "SendSMS",
                {"to": _local(mobile), "from": sender, "text": text, "isFlash": "false"},
                could_send=True,
            )
        )

    def send_pattern(self, mobile: str, body_id: int, parameters: tuple[str, ...]) -> Receipt:
        if type(body_id) is not int or not 0 < body_id <= 2**31 - 1:
            raise ValueError("invalid_sms_pattern")
        if not 1 <= len(parameters) <= 8 or any(
            not 1 <= len(value) <= 100 or any(c in value for c in ";\r\n") for value in parameters
        ):
            raise ValueError("invalid_sms_pattern_parameters")
        return _receipt(
            self._post(
                "BaseServiceNumber",
                {"to": _local(mobile), "bodyId": str(body_id), "text": ";".join(parameters)},
                could_send=True,
            )
        )

    def delivery_code(self, message_id: int) -> int:
        if type(message_id) is not int or not 0 < message_id <= 2**63 - 1:
            raise ValueError("invalid_sms_message_id")
        try:
            return _integer(self._post("GetDeliveries2", {"recID": str(message_id)}))
        except ValueError:
            raise SmsError("invalid_response") from None


def _integer(value: object) -> int:
    if not isinstance(value, (int, str)) or not re.fullmatch(r"-?[0-9]{1,19}", str(value)):
        raise ValueError("invalid_numeric_response")
    return int(value)


def _receipt(value: object) -> Receipt:
    try:
        message_id = _integer(value)
    except ValueError:
        raise SmsError("unknown") from None
    if not 0 < message_id <= 2**63 - 1:
        raise SmsError("rejected")
    return Receipt(message_id)


def _local(mobile: str) -> str:
    return "0" + ir_mobile(mobile)[3:]
