"""OpenAI uyumlu /v1/completions istemcisi (vLLM).

Bilge-9B-base taban model olduğu için sohbet şablonu sunucuda değil bizde:
ham ChatML metnini /v1/completions'a yollarız. Çıktı, guided decoding ile
tools/schemas.action_json_schema() şemasına zorlanır (ADR 0004).
"""

from __future__ import annotations

import logging
from typing import Any, Literal

import httpx

from esnaf.application.prompting import IM_END
from esnaf.tools.schemas import action_json_schema

log = logging.getLogger(__name__)

GuidedMode = Literal["guided_json", "structured_outputs", "none"]


class OpenAICompatibleLLM:
    def __init__(
        self,
        base_url: str,
        model: str,
        api_key: str | None = None,
        max_tokens: int = 512,
        temperature: float = 0.2,
        timeout_s: float = 60.0,
        guided_mode: GuidedMode = "structured_outputs",
        retries: int = 2,
        client: httpx.Client | None = None,
    ) -> None:
        self.model = model
        self.max_tokens = max_tokens
        self.temperature = temperature
        self.guided_mode = guided_mode
        self.retries = retries
        self.schema = action_json_schema()
        headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        self.client = client or httpx.Client(base_url=base_url.rstrip("/"), headers=headers, timeout=timeout_s)

    def _body(self, prompt: str) -> dict[str, Any]:
        body: dict[str, Any] = {
            "model": self.model,
            "prompt": prompt,
            "max_tokens": self.max_tokens,
            "temperature": self.temperature,
            "stop": [IM_END],
            # <|im_end|> özel token olarak eklendiyse vLLM onu metinden siler ve "stop" hiç eşleşmez.
            "skip_special_tokens": False,
        }
        # vLLM ek parametreleri (OpenAI'de "extra_body" olarak geçer).
        if self.guided_mode == "guided_json":
            body["guided_json"] = self.schema
        elif self.guided_mode == "structured_outputs":  # vLLM >= 0.12 (guided_json artık sessizce yok sayılıyor)
            body["structured_outputs"] = {"json": self.schema}
        return body

    def complete(self, prompt: str) -> str:
        last: Exception | None = None
        for attempt in range(self.retries + 1):
            try:
                r = self.client.post("/completions", json=self._body(prompt))
                r.raise_for_status()
                return str(r.json()["choices"][0]["text"])
            except (httpx.TransportError, httpx.HTTPStatusError) as e:
                if isinstance(e, httpx.HTTPStatusError) and e.response.status_code < 500:
                    raise
                last = e
                log.warning("LLM isteği başarısız (deneme %d): %s", attempt + 1, e)
        assert last is not None
        raise last
