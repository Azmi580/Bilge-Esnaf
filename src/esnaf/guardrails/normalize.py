"""Türkçe metin normalleştirme.

1. Yerel ayara duyarlı küçük/büyük harf: Python'un str.lower() fonksiyonu
   "I" harfini "i" yapar; Türkçede doğrusu "ı"dır. "İ" de "i̇" (noktalı + birleşik
   nokta) olur. Bu yüzden tr_lower / tr_upper kullanıyoruz.
2. WhatsApp gürültüsü: "merhabaaa", "slm", "tşk", "yarin 5te musait misiniz".
   Sık geçen kelimelerde Türkçe karakterleri geri koyarız (sözlük tabanlı,
   bilerek sınırlı: yanlış düzeltme yapmaktansa dokunmamayı tercih ederiz).

Not: Model zaten gürültülü metinle eğitiliyor; normalleştirici ek bir güvenlik
katmanı ve eşleştirme (ör. hizmet adı arama) için kullanılır.
"""

from __future__ import annotations

import re
import unicodedata

_LOWER_MAP = str.maketrans({"I": "ı", "İ": "i"})
_UPPER_MAP = str.maketrans({"i": "İ", "ı": "I"})


def tr_lower(s: str) -> str:
    return s.translate(_LOWER_MAP).lower()


def tr_upper(s: str) -> str:
    return s.translate(_UPPER_MAP).upper()


def tr_capitalize(s: str) -> str:
    return tr_upper(s[:1]) + s[1:] if s else s


_ASCII_MAP = str.maketrans("çğıöşüÇĞİÖŞÜ", "cgiosuCGIOSU")


def asciify(s: str) -> str:
    """Türkçe karakterleri ASCII'ye indirger (eşleştirme anahtarı için)."""
    return s.translate(_ASCII_MAP)


# Kısaltmalar (WhatsApp)
ABBREV = {
    "slm": "selam", "mrb": "merhaba", "mrhb": "merhaba", "tşk": "teşekkürler", "tsk": "teşekkürler",
    "tşkler": "teşekkürler", "tskler": "teşekkürler", "sa": "selamün aleyküm",
    "kib": "kendine iyi bak", "bi": "bir", "nbr": "ne haber", "tmm": "tamam", "tm": "tamam",
    "slmlr": "selamlar", "iyiaksamlar": "iyi akşamlar", "hy": "hayır",
}

# ASCII yazılmış sık kelimeler -> doğru yazım (bilerek kısa liste)
DEASCII = {
    "sac": "saç", "icin": "için", "kac": "kaç", "ucret": "ücret", "ucreti": "ücreti", "ucretli": "ücretli",
    "yarin": "yarın", "yarina": "yarına", "bugun": "bugün", "bugune": "bugüne", "musait": "müsait",
    "aksam": "akşam", "aksama": "akşama",
    "ogle": "öğle", "oglen": "öğlen", "ogleden": "öğleden", "carsamba": "çarşamba", "persembe": "perşembe",
    "sali": "salı", "pazartesi": "pazartesi", "cumartesi": "cumartesi", "tesekkurler": "teşekkürler",
    "tesekkur": "teşekkür", "odeme": "ödeme", "acik": "açık", "kapali": "kapalı", "musteri": "müşteri",
    "sakalim": "sakalım", "sacim": "saçım", "sacimi": "saçımı", "cocuk": "çocuk", "cocugum": "çocuğum",
    "boya": "boya", "fon": "fön", "manikur": "manikür", "pedikur": "pedikür",
    "fiyati": "fiyatı", "ogrenci": "öğrenci", "ogrenciyim": "öğrenciyim", "indirimi": "indirimi",
    "yapiyor": "yapıyor",
    "calisiyor": "çalışıyor",
    "kacta": "kaçta", "kaca": "kaça", "kadar": "kadar", "gorusmek": "görüşmek", "simdi": "şimdi",
    "nasil": "nasıl", "degil": "değil", "guzel": "güzel", "gunu": "günü", "gun": "gün",
    "lutfen": "lütfen", "rica": "rica", "iptal": "iptal", "erteleme": "erteleme", "sikayet": "şikayet",
}

# "mi" soru eki tek başına belirsiz (mi/mı/mu/mü); yalnızca önceki kelimeye göre düzelt
_QUESTION_PARTICLES = {
    base.replace("i", v) for base in ("mi", "misin", "misiniz", "miyim", "miyiz", "midir")
    for v in "iıuü"
}

def _harmonize_particle(prev: str, particle: str) -> str | None:
    """Soru ekini önceki kelimenin son ünlüsüne göre uyumlar: 'açık misiniz' -> 'açık mısınız'."""
    for ch in reversed(tr_lower(prev)):
        if ch in "eiöüaıou":
            v = "i" if ch in "ei" else "ü" if ch in "öü" else "ı" if ch in "aı" else "u"
            return re.sub(r"[iıuü]", v, tr_lower(particle))
    return None


_REPEAT = re.compile(r"(\w)\1{2,}", re.UNICODE)
_WS = re.compile(r"\s+")


def collapse_repeats(s: str) -> str:
    """'merhabaaaa' -> 'merhaba', 'saaat' -> 'saat' korunur (2 harfe kadar)."""
    s = _REPEAT.sub(lambda m: m.group(1) * 2, s)
    # kelime sonundaki çift ünlüyü teke indir ("merhabaa" -> "merhaba")
    return re.sub(r"([aeıioöuü])\1\b", r"\1", s, flags=re.IGNORECASE)


def normalize_incoming(text: str) -> str:
    """Müşteri mesajını LLM'e vermeden önce hafifçe temizler.

    Kelimeler yerinde değiştirilir; saat (17:00), tutar (1.250,00) ve e-posta
    gibi kalıplar bozulmaz.
    """
    text = unicodedata.normalize("NFC", text)
    text = _WS.sub(" ", text).strip()
    text = collapse_repeats(text)
    prev: list[str] = []

    def repl(m: re.Match[str]) -> str:
        tok = m.group(0)
        low = tr_lower(tok)
        if low in ABBREV:
            rep = ABBREV[low]
        elif low in _QUESTION_PARTICLES and prev:
            rep = _harmonize_particle(prev[-1], tok) or tok
        elif low in DEASCII:
            rep = DEASCII[low]
        else:
            rep = tok
        if tok[:1].isupper() and rep != tok:
            rep = tr_capitalize(rep)
        prev.append(rep)
        return rep

    return re.sub(r"[^\W\d_]+", repl, text)
