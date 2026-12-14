"""Konuşma tanıma (sesli mesaj -> metin) portu."""

from __future__ import annotations

from typing import Protocol


class ASR(Protocol):
    def transcribe(self, audio: bytes, mime_type: str) -> str | None:
        """Metni döndürür; desteklenmiyorsa ya da anlaşılamadıysa None."""
        ...
