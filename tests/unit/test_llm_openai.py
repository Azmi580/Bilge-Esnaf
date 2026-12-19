from __future__ import annotations

import json

import httpx
import pytest
import respx

from esnaf.adapters.llm_openai import OpenAICompatibleLLM
from esnaf.tools.schemas import action_json_schema

BASE = "http://vllm.test/v1"


@respx.mock
def test_completion_request_shape():
    route = respx.post(f"{BASE}/completions").mock(return_value=httpx.Response(
        200, json={"choices": [{"text": '{"type": "reply", "text": "Merhaba"}'}]}))
    llm = OpenAICompatibleLLM(BASE, "esnaf", api_key="k", guided_mode="guided_json")
    assert llm.complete("<|im_start|>user\nselam<|im_end|>\n<|im_start|>assistant\n") == \
        '{"type": "reply", "text": "Merhaba"}'
    body = json.loads(route.calls[0].request.content)
    assert body["model"] == "esnaf" and body["stop"] == ["<|im_end|>"] and body["skip_special_tokens"] is False
    assert body["guided_json"] == action_json_schema()
    assert route.calls[0].request.headers["Authorization"] == "Bearer k"


@respx.mock
def test_structured_outputs_mode_and_retry():
    route = respx.post(f"{BASE}/completions").mock(side_effect=[
        httpx.Response(503), httpx.Response(200, json={"choices": [{"text": "{}"}]})])
    llm = OpenAICompatibleLLM(BASE, "esnaf")  # varsayılan: structured_outputs
    assert llm.complete("p") == "{}"
    body = json.loads(route.calls[1].request.content)
    assert "guided_json" not in body and body["structured_outputs"] == {"json": action_json_schema()}


@respx.mock
def test_client_error_not_retried():
    route = respx.post(f"{BASE}/completions").mock(return_value=httpx.Response(400))
    with pytest.raises(httpx.HTTPStatusError):
        OpenAICompatibleLLM(BASE, "esnaf").complete("p")
    assert route.call_count == 1
