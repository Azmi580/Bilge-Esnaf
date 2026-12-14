from __future__ import annotations

import pytest
from hypothesis import given
from hypothesis import strategies as st

from esnaf.application.prompting import ActionError, parse_action, render_prompt, reply_action, tool_action
from esnaf.tools.schemas import TOOL_NAMES, action_json_schema

SAMPLE_ARGS = {
    "get_price": {"service_id": "sac_kesimi"},
    "check_slots": {"date": "2026-12-15", "service_id": "sac_kesimi"},
    "book_slot": {"service_id": "sac_kesimi", "date": "2026-12-15", "time": "17:00", "customer_name": "Ahmet"},
    "get_iban": {},
    "handoff": {"reason": "şikayet", "urgency": "high"},
}


def test_every_tool_roundtrips():
    assert set(SAMPLE_ARGS) == set(TOOL_NAMES)
    for name, args in SAMPLE_ARGS.items():
        assert parse_action(tool_action(name, args)) == {"type": "tool_call", "name": name, "arguments": args}


@given(st.text(min_size=1, max_size=200).filter(lambda s: s.strip()))
def test_reply_roundtrip(text: str):
    assert parse_action(reply_action(text) + "<|im_end|>") == {"type": "reply", "text": text.strip()}


@pytest.mark.parametrize("raw", [
    "merhaba",
    "[]",
    '{"type": "reply", "text": "  "}',
    '{"type": "tool_call", "name": "sil_her_seyi", "arguments": {}}',
    '{"type": "tool_call", "name": "get_price", "arguments": {}}',
    '{"type": "tool_call", "name": "get_price", "arguments": {"service_id": "x", "fazla": 1}}',
    '{"type": "tool_call", "name": "get_price", "arguments": "x"}',
    '{"type": "other"}',
])
def test_invalid_actions(raw: str):
    with pytest.raises(ActionError):
        parse_action(raw)


def test_schema_and_prompt_shape():
    schema = action_json_schema()
    assert len(schema["oneOf"]) == 1 + len(TOOL_NAMES)
    p = render_prompt([{"role": "system", "content": "s"}, {"role": "user", "content": "u"}])
    assert p.endswith("<|im_start|>assistant\n")
