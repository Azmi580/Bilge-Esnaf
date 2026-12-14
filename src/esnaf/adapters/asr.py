"""Sesli mesaj -> metin. faster-whisper isteğe bağlıdır (`uv pip install -e .[asr]`)."""

from __future__ import annotations

import logging
import os
import tempfile

log = logging.getLogger(__name__)


class NullASR:
    """ASR kapalıyken: sesli mesajlar anlaşılamadı sayılır, kibar bir cevap gider."""

    def transcribe(self, audio: bytes, mime_type: str) -> str | None:
        return None


class FasterWhisperASR:
    """faster-whisper ile Türkçe transkripsiyon. Model ilk kullanımda yüklenir."""

    def __init__(self, model_size: str = "small", device: str = "auto", compute_type: str = "int8") -> None:
        try:
            from faster_whisper import WhisperModel  # isteğe bağlı bağımlılık
        except ImportError as e:  # pragma: no cover - ortam bağımlı
            raise RuntimeError("faster-whisper kurulu değil: uv pip install -e '.[asr]'") from e
        self.model = WhisperModel(model_size, device=device, compute_type=compute_type)

    def transcribe(self, audio: bytes, mime_type: str) -> str | None:
        suffix = ".ogg" if "ogg" in mime_type else ".bin"
        with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as f:
            f.write(audio)
            path = f.name
        try:
            segments, _ = self.model.transcribe(path, language="tr", vad_filter=True)
            text = " ".join(s.text.strip() for s in segments).strip()
            return text or None
        finally:
            os.unlink(path)
