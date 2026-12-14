"""Üretim sonrası doğrulayıcı (post-generation validator).

Model ne kadar iyi eğitilirse eğitilsin, bir sayıyı uydurma ihtimali sıfır
değildir. Bu yüzden müşteriye gitmeden önce her cevabı kontrol ederiz:

- Para tutarları ("350 TL", "1.250,00 ₺", "bin iki yüz elli lira") -> yalnızca
  get_price gibi araçların döndürdüğü tutarlar olabilir.
- IBAN -> yalnızca get_iban aracının döndürdüğü IBAN olabilir.
- Tarihler ("16 Aralık", "2026-12-16", "16.12.2026") -> bağlamda geçen tarihler.
- Saatler ("17:30") -> araç sonuçlarında, kartta ya da müşteri mesajında geçen saatler.
- Diğer çıplak sayılar (>= 10) -> bağlamda bir yerde geçmiş olmalı.

İhlal varsa: bir kez yeniden üretilir; yine ihlal varsa handoff yapılır.
"""

from __future__ import annotations

import datetime as dt
import json
import re
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any

from esnaf.guardrails.normalize import tr_lower

AYLAR = ["ocak", "şubat", "mart", "nisan", "mayıs", "haziran",
         "temmuz", "ağustos", "eylül", "ekim", "kasım", "aralık"]
AYLAR_ASCII = ["ocak", "subat", "mart", "nisan", "mayis", "haziran",
               "temmuz", "agustos", "eylul", "ekim", "kasim", "aralik"]

# ---------------------------------------------------------------------------
# Sayı ayrıştırma
# ---------------------------------------------------------------------------

_NUM = r"(?<![\w.,])(\d{1,3}(?:\.\d{3})+(?:,\d{1,2})?|\d+(?:,\d{1,2})?|\d+\.\d{1,2})(?![\d])"
_CUR = r"(?:tl|₺|try|lira|türk lirası)"
_AMOUNT_AFTER = re.compile(_NUM + r"\s*" + _CUR + r"(?!\w)", re.IGNORECASE)
_AMOUNT_BEFORE = re.compile(r"₺\s*" + _NUM, re.IGNORECASE)
_IBAN = re.compile(r"\bTR\s?\d{2}(?:\s?\d{4}){5}\s?\d{2}\b", re.IGNORECASE)
_ISO_DATE = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")
_DOT_DATE = re.compile(r"\b(\d{1,2})[./](\d{1,2})(?:[./](\d{4}))?\b")
_TIME = re.compile(r"\b([01]?\d|2[0-4])[:.]([0-5]\d)\b")
_BARE = re.compile(r"(?<![\w.,:/-])(\d{1,3}(?:\.\d{3})+|\d+)(?![\w:/]|[.,]\d)")

_MONTH_DATE = re.compile(r"\b\d{1,2}\s+(?:" + "|".join(AYLAR + AYLAR_ASCII) + r")(?:\s+\d{4})?")

_ONES = {"sıfır": 0, "bir": 1, "iki": 2, "üç": 3, "dört": 4, "beş": 5, "altı": 6, "yedi": 7, "sekiz": 8, "dokuz": 9}
_TENS = {"on": 10, "yirmi": 20, "otuz": 30, "kırk": 40, "elli": 50, "altmış": 60,
          "yetmiş": 70, "seksen": 80, "doksan": 90}
_WORD_NUM = set(_ONES) | set(_TENS) | {"yüz", "bin", "milyon"}
_WORD_AMOUNT = re.compile(
    r"((?:\b(?:" + "|".join(sorted(_WORD_NUM, key=len, reverse=True)) + r")\b\s*)+)\s*(?:tl|lira|türk lirası)\b",
    re.IGNORECASE,
)


def parse_tr_number(s: str) -> Decimal | None:
    """'1.250,50' -> 1250.50 ; '1250' -> 1250 ; '12.5' -> 12.5 (tek nokta + 1-2 hane = ondalık)."""
    s = s.strip()
    try:
        if re.fullmatch(r"\d{1,3}(?:\.\d{3})+(?:,\d{1,2})?", s):
            return Decimal(s.replace(".", "").replace(",", "."))
        if re.fullmatch(r"\d+,\d{1,2}", s):
            return Decimal(s.replace(",", "."))
        return Decimal(s)
    except InvalidOperation:
        return None


def words_to_int(words: str) -> int | None:
    """'bin iki yüz elli' -> 1250 ; 'iki milyon' -> 2000000."""
    toks = tr_lower(words).split()
    if not toks:
        return None
    total, current = 0, 0
    for t in toks:
        if t in _ONES:
            current += _ONES[t]
        elif t in _TENS:
            current += _TENS[t]
        elif t == "yüz":
            current = (current or 1) * 100
        elif t == "bin":
            total += (current or 1) * 1000
            current = 0
        elif t == "milyon":
            total = (total + (current or 1)) * 1_000_000
            current = 0
        else:
            return None
    return total + current


def extract_amounts(text: str) -> list[Decimal]:
    out: list[Decimal] = []
    low = tr_lower(text)
    for m in _AMOUNT_AFTER.finditer(low):
        v = parse_tr_number(m.group(1))
        if v is not None:
            out.append(v)
    for m in _AMOUNT_BEFORE.finditer(low):
        v = parse_tr_number(m.group(1))
        if v is not None:
            out.append(v)
    for m in _WORD_AMOUNT.finditer(low):
        n = words_to_int(m.group(1))
        if n is not None:
            out.append(Decimal(n))
    return out


def norm_iban(s: str) -> str:
    return re.sub(r"\s", "", s).upper()


def extract_ibans(text: str) -> list[str]:
    return [norm_iban(m.group(0)) for m in _IBAN.finditer(text)]


def extract_dates(text: str, today: dt.date) -> list[dt.date]:
    out: list[dt.date] = []
    for m in _ISO_DATE.finditer(text):
        try:
            out.append(dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3))))
        except ValueError:
            pass
    low = tr_lower(text)
    for i, (ay, ay_a) in enumerate(zip(AYLAR, AYLAR_ASCII, strict=True)):
        for m in re.finditer(r"\b(\d{1,2})\s+(?:" + ay + "|" + ay_a + r")(?:\s+(\d{4}))?", low):
            day, year = int(m.group(1)), int(m.group(2)) if m.group(2) else None
            year = year or (today.year if (i + 1, day) >= (today.month, today.day) else today.year + 1)
            try:
                out.append(dt.date(year, i + 1, day))
            except ValueError:
                pass
    no_time = _TIME.sub(" ", text)
    for m in _DOT_DATE.finditer(no_time):
        d, mo = int(m.group(1)), int(m.group(2))
        y = int(m.group(3)) if m.group(3) else (today.year if (mo, d) >= (today.month, today.day) else today.year + 1)
        if 1 <= mo <= 12:
            try:
                out.append(dt.date(y, mo, d))
            except ValueError:
                pass
    return out


def extract_times(text: str) -> list[str]:
    return [f"{int(h):02d}:{mm}" for h, mm in _TIME.findall(text)]


def extract_bare_numbers(text: str) -> list[Decimal]:
    """Tutar/tarih/saat/IBAN dışında kalan çıplak sayılar."""
    t = _IBAN.sub(" ", text)
    t = _ISO_DATE.sub(" ", t)
    t = _TIME.sub(" ", t)
    t = _AMOUNT_AFTER.sub(" ", tr_lower(t))
    t = _AMOUNT_BEFORE.sub(" ", t)
    t = _MONTH_DATE.sub(" ", t)
    t = _DOT_DATE.sub(" ", t)
    out = []
    for m in _BARE.finditer(t):
        v = parse_tr_number(m.group(1))
        if v is not None:
            out.append(v)
    return out


# ---------------------------------------------------------------------------
# Bağlam ve doğrulama
# ---------------------------------------------------------------------------

@dataclass
class ValidationContext:
    today: dt.date
    amounts: set[Decimal] = field(default_factory=set)
    ibans: set[str] = field(default_factory=set)
    dates: set[dt.date] = field(default_factory=set)
    times: set[str] = field(default_factory=set)
    numbers: set[Decimal] = field(default_factory=set)


@dataclass
class Violation:
    kind: str  # amount | iban | date | time | number
    value: str

    def __str__(self) -> str:
        return f"{self.kind}:{self.value}"


_AMOUNT_KEYS = ("price", "fee", "total", "amount", "deposit")


def _walk(obj: Any, ctx: ValidationContext, key: str = "") -> None:
    if isinstance(obj, dict):
        for k, v in obj.items():
            _walk(v, ctx, k)
    elif isinstance(obj, list):
        for v in obj:
            _walk(v, ctx, key)
    elif isinstance(obj, bool):
        return
    elif isinstance(obj, (int, float)) or (isinstance(obj, str) and re.fullmatch(r"\d+(?:\.\d+)?", obj)):
        v = Decimal(str(obj))
        ctx.numbers.add(v)
        if any(a in key for a in _AMOUNT_KEYS):
            ctx.amounts.add(v)
    elif isinstance(obj, str):
        if "iban" in key:
            ctx.ibans.add(norm_iban(obj))
        _scan_text(obj, ctx)


def _scan_text(text: str, ctx: ValidationContext) -> None:
    for d in extract_dates(text, ctx.today):
        ctx.dates.add(d)
    for t in extract_times(text):
        ctx.times.add(t)
    for n in extract_bare_numbers(text):
        ctx.numbers.add(n)
    for n in re.findall(r"\d+", text):
        ctx.numbers.add(Decimal(n))


def build_context(messages: list[dict[str, str]], today: dt.date) -> ValidationContext:
    """Sohbet geçmişinden izinli değerleri toplar.

    - tool mesajları (JSON) : tutar, IBAN, tarih, saat, sayı
    - assistant tool_call'ları: argümanlardaki tarih/saat
    - system (kart) ve user  : tarih, saat ve çıplak sayılar (tutar DEĞİL)
    """
    ctx = ValidationContext(today=today)
    ctx.dates.update({today, today + dt.timedelta(days=1)})
    for m in messages:
        role, content = m["role"], m["content"]
        if role == "tool":
            try:
                _walk(json.loads(content), ctx)
            except json.JSONDecodeError:
                _scan_text(content, ctx)
        elif role == "assistant":
            try:
                obj = json.loads(content)
            except json.JSONDecodeError:
                continue
            if obj.get("type") == "tool_call":
                args = obj.get("arguments", {})
                _walk({k: v for k, v in args.items() if k != "customer_name"}, ctx)
            else:
                _scan_text(obj.get("text", ""), ctx)
        else:
            _scan_text(content, ctx)
            if role == "user":
                ctx.dates.update(resolve_relative_dates(content, today))
                ctx.times.update(resolve_spoken_times(content))
    return ctx


_GUN_ADLARI = ["pazartesi", "salı", "çarşamba", "perşembe", "cuma", "cumartesi", "pazar"]


def resolve_relative_dates(text: str, today: dt.date) -> set[dt.date]:
    """Müşterinin 'yarın', 'öbür gün', 'cuma günü' gibi ifadelerini tarihe çevirir."""
    low = tr_lower(text)
    low_ascii = low.translate(str.maketrans("çğıöşü", "cgiosu"))
    out: set[dt.date] = set()
    rel = {"bugün": 0, "bugun": 0, "yarın": 1, "yarin": 1, "öbür gün": 2, "obur gun": 2,
           "yarından sonra": 2, "yarindan sonra": 2}
    for k, off in rel.items():
        if k in low or k in low_ascii:
            out.add(today + dt.timedelta(days=off))
    for i, g in enumerate(_GUN_ADLARI):
        g_ascii = g.translate(str.maketrans("çğıöşü", "cgiosu"))
        # "cuma" kelimesi "cumartesi"nin içinde geçmesin diye kelime sonu şartı
        if re.search(r"\b" + g_ascii + r"(?!rtesi)", low_ascii):
            off = (i - today.weekday()) % 7
            out.add(today + dt.timedelta(days=off))
            out.add(today + dt.timedelta(days=off + 7))
    return out


def resolve_spoken_times(text: str) -> set[str]:
    """'5 gibi', 'akşam 6 buçukta', '11'de' -> olası saatler (ör. 05:00 ve 17:00)."""
    out: set[str] = set()
    low = tr_lower(text)
    for m in re.finditer(r"(?<![\d:.])(\d{1,2})(?![\d:.])(\s*buçuk|\s*bucuk)?", low):
        h = int(m.group(1))
        mm = "30" if m.group(2) else "00"
        if 1 <= h <= 24:
            out.add(f"{h % 24:02d}:{mm}")
            if h < 12:
                out.add(f"{h + 12:02d}:{mm}")
    return out


def validate_reply(text: str, ctx: ValidationContext) -> list[Violation]:
    v: list[Violation] = []
    for a in extract_amounts(text):
        if a not in ctx.amounts:
            v.append(Violation("amount", str(a)))
    for i in extract_ibans(text):
        if i not in ctx.ibans:
            v.append(Violation("iban", i))
    for d in extract_dates(text, ctx.today):
        if d not in ctx.dates:
            v.append(Violation("date", d.isoformat()))
    for t in extract_times(text):
        if t not in ctx.times:
            v.append(Violation("time", t))
    for n in extract_bare_numbers(text):
        if n >= 10 and n not in ctx.numbers:
            v.append(Violation("number", str(n)))
    return v
