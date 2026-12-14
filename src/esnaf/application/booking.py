"""Randevu akışı yardımcıları: boş saat hesabı ve onay sezgisi (saf fonksiyonlar)."""

from __future__ import annotations

import datetime as dt
import re
from collections.abc import Iterable

from esnaf.domain.models import Booking
from esnaf.domain.shop import ShopCard
from esnaf.guardrails.normalize import asciify, tr_lower


def _hm(s: str) -> dt.time:
    h, m = s.split(":")
    return dt.time(int(h), int(m))


def day_window(card: ShopCard, day: dt.date, tz: dt.tzinfo) -> tuple[dt.datetime, dt.datetime] | None:
    """O günün açılış-kapanış aralığı (saat dilimli); kapalıysa None."""
    hours = card.hours[day.weekday()]
    if hours is None:
        return None
    return dt.datetime.combine(day, _hm(hours.open), tz), dt.datetime.combine(day, _hm(hours.close), tz)


def compute_free_slots(
    card: ShopCard,
    service_id: str,
    day: dt.date,
    tz: dt.tzinfo,
    bookings: Iterable[Booking],
    now: dt.datetime,
) -> list[str]:
    """slot_minutes adımlarıyla, hizmet süresi kapanışa sığan ve çakışmayan saatler ("HH:MM")."""
    svc = card.service(service_id)
    window = day_window(card, day, tz)
    if svc is None or window is None:
        return []
    start, close = window
    step = dt.timedelta(minutes=card.slot_minutes)
    length = dt.timedelta(minutes=svc.duration_min)
    taken = list(bookings)
    out: list[str] = []
    t = start
    while t + length <= close:
        if t > now and not any(b.overlaps(t, t + length) for b in taken):
            out.append(t.strftime("%H:%M"))
        t += step
    return out


def fits_opening_hours(card: ShopCard, start: dt.datetime, end: dt.datetime, tz: dt.tzinfo) -> bool:
    window = day_window(card, start.astimezone(tz).date(), tz)
    return window is not None and window[0] <= start and end <= window[1]


_CONFIRM_WORDS = {
    "evet", "onay", "onayliyorum", "onayladim", "tamam", "tamamdir", "olur", "uygun", "peki",
    "tabi", "tabii", "kesinlestir", "ok", "okey", "aynen", "harika", "super",
}
_NEGATIVE = re.compile(r"\b(hayir|yok|olmaz|iptal|degil|vazgec)", re.IGNORECASE)


def looks_like_confirmation(text: str | None) -> bool:
    """Müşteri mesajı onaya benziyor mu? Sadece uyarı logu için kullanılır."""
    if not text:
        return False
    low = asciify(tr_lower(text))
    if _NEGATIVE.search(low):
        return False
    words = set(re.findall(r"\w+", low))
    return bool(words & _CONFIRM_WORDS) or "👍" in text
