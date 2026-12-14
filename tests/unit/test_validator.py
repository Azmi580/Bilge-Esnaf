from __future__ import annotations

import datetime as dt
import json
from decimal import Decimal

from hypothesis import assume, given
from hypothesis import strategies as st

from esnaf.application.prompting import tool_action
from esnaf.domain.money import format_try, price_json
from esnaf.guardrails.validator import build_context, validate_reply

TODAY = dt.date(2026, 12, 14)


def _ctx(tool_result: dict, call: tuple[str, dict] = ("get_price", {"service_id": "sac_kesimi"})):
    messages = [
        {"role": "system", "content": "Bugün: 14 Aralık Pazartesi (2026-12-14). Çalışma saatleri 09:00–20:00"},
        {"role": "user", "content": "fiyat nedir"},
        {"role": "assistant", "content": tool_action(*call)},
        {"role": "tool", "content": json.dumps(tool_result, ensure_ascii=False)},
    ]
    return build_context(messages, TODAY)


prices = st.decimals(min_value=Decimal("1"), max_value=Decimal("99999.99"), places=2, allow_nan=False)


def _formats(p: Decimal) -> list[str]:
    out = [format_try(p), f"₺{format_try(p)[:-3]}"]
    if p == p.to_integral_value():
        n = int(p)
        out += [f"{n} TL", f"₺{n}", f"{n} lira"]
    return out


@given(prices)
def test_tool_price_accepted_in_any_format(p: Decimal):
    ctx = _ctx({"service_id": "sac_kesimi", "price_try": price_json(p)})
    for f in _formats(p):
        assert validate_reply(f"Saç kesimi {f} efendim.", ctx) == [], f


@given(prices, prices)
def test_other_amount_rejected(p: Decimal, q: Decimal):
    assume(p != q)
    ctx = _ctx({"service_id": "sac_kesimi", "price_try": price_json(p)})
    for f in _formats(q):
        kinds = {v.kind for v in validate_reply(f"Saç kesimi {f}.", ctx)}
        assert "amount" in kinds, f


@given(st.integers(min_value=10, max_value=50000))
def test_integer_price_tool_output_accepted(n: int):
    ctx = _ctx({"service_id": "x", "price_try": n})
    assert validate_reply(f"Ücret {n} TL.", ctx) == []


def test_user_mentioned_amount_is_not_a_fact():
    messages = [{"role": "user", "content": "200 TL olur mu?"}]
    ctx = build_context(messages, TODAY)
    assert [v.kind for v in validate_reply("Tamam, 200 TL.", ctx)] == ["amount"]


def test_iban_must_come_from_tool():
    good = "TR00 0000 0000 0000 0000 0000 00"
    ctx = _ctx({"iban": good, "account_holder": "Demo"}, ("get_iban", {}))
    assert validate_reply(f"IBAN: {good}", ctx) == []
    bad = validate_reply("IBAN: TR12 3456 7890 1234 5678 9012 34", ctx)
    assert [v.kind for v in bad] == ["iban"]


def test_slots_dates_and_times():
    ctx = _ctx({"date": "2026-12-16", "slots": ["17:00", "17:30"]},
               ("check_slots", {"date": "2026-12-16", "service_id": "sac_kesimi"}))
    assert validate_reply("16 Aralık Çarşamba 17:00 ve 17:30 boş.", ctx) == []
    kinds = sorted(v.kind for v in validate_reply("18 Aralık 18:00 boş.", ctx))
    assert kinds == ["date", "time"]
