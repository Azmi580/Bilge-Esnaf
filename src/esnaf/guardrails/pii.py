"""Kişisel veri (PII) maskeleme: loglara ve gözlem araçlarına giden metin için.

KVKK gereği telefon, e-posta, IBAN, T.C. kimlik no ve kart numarası loglarda
açık yazılmaz. Veritabanındaki asıl mesaj kaydı ayrı tutulur ve saklama
süresi dolunca silinir (bkz. docs/kvkk.md).
"""

from __future__ import annotations

import re

_EMAIL = re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b")
_PHONE = re.compile(r"(?<!\d)(?:\+?90[\s-]?)?0?5\d{2}[\s-]?\d{3}[\s-]?\d{2}[\s-]?\d{2}(?!\d)")
_IBAN = re.compile(r"\bTR\s?\d{2}(?:\s?\d{4}){5}\s?\d{2}\b", re.IGNORECASE)
_LONG_DIGITS = re.compile(r"(?<!\d)\d(?:[\s-]?\d){10,18}(?!\d)")


def is_valid_tckn(s: str) -> bool:
    if not re.fullmatch(r"[1-9]\d{10}", s):
        return False
    d = [int(c) for c in s]
    if ((sum(d[0:9:2]) * 7 - sum(d[1:8:2])) % 10) != d[9]:
        return False
    return sum(d[:10]) % 10 == d[10]


def luhn_ok(s: str) -> bool:
    total, alt = 0, False
    for ch in reversed(s):
        n = int(ch)
        if alt:
            n *= 2
            if n > 9:
                n -= 9
        total += n
        alt = not alt
    return total % 10 == 0


def _mask_digits(m: re.Match[str]) -> str:
    raw = re.sub(r"\D", "", m.group(0))
    if len(raw) == 11 and is_valid_tckn(raw):
        return "[TCKN]"
    if 13 <= len(raw) <= 19 and luhn_ok(raw):
        return "[KART]"
    return m.group(0)


def mask_pii(text: str) -> str:
    text = _IBAN.sub("[IBAN]", text)
    text = _EMAIL.sub("[EPOSTA]", text)
    text = _LONG_DIGITS.sub(_mask_digits, text)
    text = _PHONE.sub("[TELEFON]", text)
    return text
