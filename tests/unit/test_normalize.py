from __future__ import annotations

import pytest
from hypothesis import given
from hypothesis import strategies as st

from esnaf.guardrails.normalize import asciify, normalize_incoming, tr_lower, tr_upper

TR = "abcçdefgğhıijklmnoöprsştuüvyzABCÇDEFGĞHIİJKLMNOÖPRSŞTUÜVYZ"


def test_turkish_case_mapping():
    assert tr_lower("IŞIK İZMİR") == "ışık izmir"
    assert tr_upper("ışık izmir") == "IŞIK İZMİR"


@given(st.text(alphabet=TR, max_size=40))
def test_case_roundtrip_on_turkish_letters(s: str):
    assert tr_lower(tr_upper(tr_lower(s))) == tr_lower(s)


@given(st.text(alphabet=TR + " ", max_size=40))
def test_asciify_removes_turkish_letters(s: str):
    assert not set(asciify(s)) & set("çğıöşüÇĞİÖŞÜ")


@pytest.mark.parametrize(("raw", "expected"), [
    ("yarin 5te musait misiniz", "yarın 5te müsait misiniz"),
    ("slm sac kesimi kac", "selam saç kesimi kaç"),
    ("merhabaaaa", "merhaba"),
    ("Yarin   bugun", "Yarın bugün"),
])
def test_normalize_examples(raw: str, expected: str):
    assert normalize_incoming(raw) == expected


@given(st.text(max_size=80))
def test_normalize_never_crashes_and_trims(s: str):
    out = normalize_incoming(s)
    assert out == out.strip()
    assert "  " not in out


@pytest.mark.parametrize("raw", ["17:00 olsun", "fiyat 1.250,00 TL mi", "mail a@b.com"])
def test_normalize_keeps_times_amounts_and_emails(raw: str):
    assert normalize_incoming(raw) == raw
