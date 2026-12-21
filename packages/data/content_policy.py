"""Local screening for accidental private text in outbound channels."""

import re
import unicodedata


def private_content(content: str) -> bool:
    # Screen common accidental pastes. Never include the matched text in diagnostics.
    normalized = "".join(
        ch for ch in unicodedata.normalize("NFKC", content) if unicodedata.category(ch) != "Cf"
    )
    return bool(
        re.search(
            r"(?:\d{5,32}:[a-z0-9_-]{20,128}|-----BEGIN [A-Z ]*PRIVATE KEY-----|"
            r"otpauth://|\bbearer\s+[a-z0-9._~-]{12,}|"
            r"\b(?:password|api[_ -]?key|token|chat[_ -]?id)\s*[:=]\s*\S+|"
            r"\b(?:postgresql|postgres|mysql)://|\bsk-[a-z0-9_-]{20,}|"
            r"(?:رمز عبور|شماره حساب|موجودی واقعی|توکن)\s*[:=]\s*\S+)",
            normalized,
            re.IGNORECASE,
        )
    )
