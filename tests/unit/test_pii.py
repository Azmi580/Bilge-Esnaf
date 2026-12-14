from __future__ import annotations

from hypothesis import given
from hypothesis import strategies as st

from esnaf.guardrails.pii import is_valid_tckn, luhn_ok, mask_pii


def _tckn(first9: str) -> str:
    d = [int(c) for c in first9]
    d10 = (sum(d[0:9:2]) * 7 - sum(d[1:8:2])) % 10
    d11 = (sum(d) + d10) % 10
    return first9 + str(d10) + str(d11)


@given(st.from_regex(r"[1-9]\d{8}", fullmatch=True))
def test_valid_tckn_is_masked(first9: str):
    t = _tckn(first9)
    assert is_valid_tckn(t)
    assert mask_pii(f"tc no {t}") == "tc no [TCKN]"


def test_masking_keeps_following_space():
    assert mask_pii(f"tc no {_tckn('100000000')} lütfen") == "tc no [TCKN] lütfen"


def test_phone_email_iban_card():
    assert mask_pii("beni 0532 123 45 67 den ara") == "beni [TELEFON] den ara"
    assert mask_pii("+90 532 123 4567") == "[TELEFON]"
    assert mask_pii("mail: ali.veli@ornek.com") == "mail: [EPOSTA]"
    assert mask_pii("TR00 0000 0000 0000 0000 0000 00") == "[IBAN]"
    assert luhn_ok("4111111111111111")
    assert mask_pii("kart 4111 1111 1111 1111") == "kart [KART]"


def test_plain_text_untouched():
    s = "Yarın 17:00'de saç kesimi, 350 TL."
    assert mask_pii(s) == s
