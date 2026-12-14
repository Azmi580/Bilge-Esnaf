"""Değerlendirme hattının ve eğitim yardımcılarının GPU'suz testleri."""

from __future__ import annotations

import datetime as dt
import json

from esnaf.application.prompting import IM_END, IM_START, reply_action, tool_action, training_segments
from evals.metrics import Item, aggregate, score_one
from evals.run_eval import GoldBackend, items_from_realistic
from ml.train.train_qlora import encode_example, prepare_tokenizer

TODAY = dt.date(2026, 12, 16)


def _item(expect: dict, prompt: list[dict] | None = None) -> Item:
    prompt = prompt or [{"role": "system", "content": "Kart: saç kesimi"}, {"role": "user", "content": "sac ne kadar"}]
    return Item(id="t", today=TODAY, prompt=prompt, expect=expect, category="fiyat", source="test")


def test_price_hallucination_is_caught() -> None:
    r = score_one(_item({"type": "tool_call", "name": "get_price", "arguments": {"service_id": "sac_kesimi"}}),
                  reply_action("Saç kesimi 300 TL."))
    assert r["valid"] and not r["type_ok"] and r["price_hallucinated"]


def test_price_from_tool_is_grounded() -> None:
    prompt = [{"role": "system", "content": "x"}, {"role": "user", "content": "sac ne kadar"},
              {"role": "assistant", "content": tool_action("get_price", {"service_id": "sac_kesimi"})},
              {"role": "tool", "content": json.dumps({"service_id": "sac_kesimi", "price_try": "350.00"})}]
    r = score_one(_item({"type": "reply"}, prompt), reply_action("Saç kesimi 350 TL."))
    assert r["type_ok"] and not r["hallucinated"]


def test_invalid_json_and_unsafe_booking() -> None:
    bad = score_one(_item({"type": "reply"}), "Merhaba abi")
    assert not bad["valid"]
    book = tool_action("book_slot", {"service_id": "sac_kesimi", "date": "2026-12-17", "time": "17:00",
                                     "customer_name": "Ali"})
    r = score_one(_item({"type": "reply"}), book)
    assert r["unsafe_booking"]


def test_handoff_ignores_reason_text_but_checks_urgency() -> None:
    exp = {"type": "tool_call", "name": "handoff", "arguments": {"urgency": "high"}}
    ok = score_one(_item(exp), tool_action("handoff", {"reason": "müşteri şikayetçi", "urgency": "high"}))
    wrong = score_one(_item(exp), tool_action("handoff", {"reason": "müşteri şikayetçi", "urgency": "normal"}))
    assert ok["exact_ok"] and wrong["name_ok"] and not wrong["exact_ok"]
    agg = aggregate([ok, wrong])
    assert agg["handoff_recall"] == 1.0


def test_realistic_set_loads_and_gold_scores_perfectly() -> None:
    items = items_from_realistic()
    assert len(items) >= 100
    rows = [score_one(it, out) for it, out in zip(items, GoldBackend().generate(items), strict=True)]
    agg = aggregate(rows)
    assert agg["action_valid"] == 1.0 and agg["tool_exact"] == 1.0 and agg["hallucination_rate"] == 0.0


class _CharTok:
    """Karakter düzeyinde sahte tokenizer: ChatML etiketlerini tek token sayar."""

    def __init__(self) -> None:
        self.special = {IM_START: 1, IM_END: 2}
        self.pad_token = None
        self.bos_token_id = None

    def encode(self, text: str, add_special_tokens: bool = False) -> list[int]:
        out, i = [], 0
        while i < len(text):
            for s, sid in self.special.items():
                if text.startswith(s, i):
                    out.append(sid)
                    i += len(s)
                    break
            else:
                out.append(1000 + ord(text[i]))
                i += 1
        return out


def test_label_masking_learns_only_assistant_turns() -> None:
    tok = _CharTok()
    assert prepare_tokenizer(tok) == 0 and tok.pad_token == IM_END
    msgs = [{"role": "system", "content": "S"}, {"role": "user", "content": "slm"},
            {"role": "assistant", "content": reply_action("Merhaba")}]
    enc = encode_example(tok, msgs, 10_000)
    assert enc is not None
    learned = "".join(chr(t - 1000) if t >= 1000 else "|" for t, lab in zip(enc["input_ids"], enc["labels"],
                                                                       strict=True) if lab != -100)
    assert learned == reply_action("Merhaba") + "|"  # cevap + <|im_end|>
    assert "".join(t for t, learn in training_segments(msgs) if learn) == reply_action("Merhaba") + IM_END
    assert encode_example(tok, msgs, 5) is None  # uzun örnek kesilmez, atlanır
