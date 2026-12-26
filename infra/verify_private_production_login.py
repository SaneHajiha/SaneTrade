"""Probe the staged Production service from the owner's private SSH terminal."""

import getpass
import json
import sys
from http.client import HTTPConnection

from websockets.sync.client import connect

ORIGIN = "https://trade.sanehajiha.ir"


def request(
    method: str, path: str, payload: str | None = None, **headers: str
) -> tuple[int, bytes, dict[str, str]]:
    conn = HTTPConnection("127.0.0.1", 8002, timeout=8)
    try:
        conn.request(method, path, body=payload, headers=headers)
        reply = conn.getresponse()
        return (
            reply.status,
            reply.read(),
            {name.lower(): value for name, value in reply.getheaders()},
        )
    finally:
        conn.close()


def check(condition: bool, label: str) -> None:
    if not condition:
        raise SystemExit(f"FAIL {label}")
    print(f"PASS {label}")


def main() -> None:
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        raise SystemExit("Use a private interactive SSH terminal.")
    check(request("GET", "/v1/panel-readiness")[0] == 403, "anonymous API blocked")
    check(request("POST", "/v1/auth/login", "{}")[0] == 403, "CSRF origin required")
    password = getpass.getpass("Production password (hidden): ")
    code = getpass.getpass("Current Production TOTP code (hidden): ")
    if not (code.isascii() and len(code) == 6 and code.isdecimal()):
        raise SystemExit("Use a 6-digit code from the Production Authenticator entry.")
    payload = json.dumps({"login": "owner", "password": password, "code": code})
    status, data, headers = request(
        "POST", "/v1/auth/login", payload, Origin=ORIGIN, **{"Content-Type": "application/json"}
    )
    check(status == 200 and json.loads(data).get("role") == "owner", "owner password and TOTP")
    cookie = headers.get("set-cookie", "")
    check(
        all(
            flag in cookie
            for flag in ("__Host-sanetrade=", "Secure", "HttpOnly", "SameSite=strict")
        )
        and "domain=" not in cookie.lower()
        and json.loads(data).get("access_token") == "",
        "secure host cookie and no bearer token",
    )
    session = cookie.split(";", 1)[0]
    check(request("GET", "/v1/panel-readiness", Cookie=session)[0] == 200, "database readiness")
    check(request("GET", "/v1/capture-status", Cookie=session)[0] == 200, "private capture API")
    with connect(
        "ws://127.0.0.1:8002/v1/live/capture-status",
        origin=ORIGIN,
        additional_headers={"Cookie": session},
        open_timeout=8,
        close_timeout=2,
        proxy=None,
    ) as stream:
        observation = json.loads(stream.recv(timeout=8))
        check(isinstance(observation.get("status"), str), "authenticated capture WebSocket")
    check(request("POST", "/v1/auth/logout", Cookie=session)[0] == 403, "CSRF rejects logout")
    check(
        request("POST", "/v1/auth/logout", Origin=ORIGIN, Cookie=session)[0] == 204,
        "same-origin logout",
    )
    check(request("GET", "/v1/access-status", Cookie=session)[0] == 403, "revoked session")
    print("PRODUCTION_PRIVATE_LOGIN_VERIFIED")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError):
        raise SystemExit("FAIL private Production API response or connection") from None
