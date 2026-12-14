"""Dil modeli portu. Girdi ham ChatML metnidir; çıktı tek bir eylem JSON'udur."""

from __future__ import annotations

from typing import Protocol


class LLM(Protocol):
    def complete(self, prompt: str) -> str:
        """render_prompt() çıktısını alır, asistan turunun ham metnini döndürür."""
        ...
