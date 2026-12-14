"""Kural tabanlı sahte LLM: GPU olmadan demo ve testler için.

Gerçek modelle AYNI arayüzü kullanır: ham ChatML prompt alır, tek eylem
JSON'u döndürür. Prompt'u geri ayrıştırır (system kartı + geçmiş) ve basit
anahtar kelime kurallarıyla bir sonraki eylemi seçer. Amaç model kalitesi
değil, uçtan uca akışı (araçlar, doğrulayıcı, outbox) gösterebilmektir.
"""

from __future__ import annotations

import datetime as dt
import json
import re
from dataclasses import dataclass
from typing import Any

from esnaf.application.booking import looks_like_confirmation
from esnaf.application.prompting import IM_END, IM_START, reply_action, tarih_yazi, tool_action
from esnaf.domain.money import format_try
from esnaf.guardrails.normalize import asciify, tr_capitalize, tr_lower

_AYLAR = ["ocak", "subat", "mart", "nisan", "mayis", "haziran", "temmuz", "agustos", "eylul", "ekim",
          "kasim", "aralik"]
_GUNLER = ["pazartesi", "sali", "carsamba", "persembe", "cuma", "cumartesi", "pazar"]
_WEEKDAY_RE = re.compile(r"\b(pazartesi|cumartesi|carsamba|persembe|pazar|sali|cuma)\w*")
_SUMMARY_RE = re.compile(r"saat (\d{2}:\d{2}), isim: ([^.]+)\.")
_ASK_NAME_RE = re.compile(r"saat (\d{2}:\d{2}) için isminizi", re.IGNORECASE)
_STOP = {"ve", "ile", "icin"}


def parse_chatml(prompt: str) -> list[dict[str, str]]:
    """render_prompt() çıktısını mesaj listesine geri çevirir (son boş assistant hariç)."""
    out = []
    for seg in prompt.split(IM_START)[1:]:
        if IM_END not in seg:
            continue
        head, _, rest = seg.partition("\n")
        out.append({"role": head.strip(), "content": rest.split(IM_END)[0]})
    return out


@dataclass
class _Card:
    today: dt.date
    services: list[tuple[str, str]]  # (id, ad)
    fields: dict[str, str]


def _read_card(system: str) -> _Card:
    m = re.search(r"\((\d{4}-\d{2}-\d{2})\)", system)
    today = dt.date.fromisoformat(m.group(1)) if m else dt.date.today()
    card_text = system.split("### Dükkan kartı", 1)[-1]
    services = re.findall(r"^- ([a-z0-9_]+): ([^,\n]+), \d+ dk$", card_text, flags=re.M)
    fields = dict(re.findall(r"^([A-ZÇĞİÖŞÜa-zçğıöşü ]+): (.+)$", card_text, flags=re.M))
    return _Card(today=today, services=services, fields=fields)


def _key(s: str) -> str:
    return asciify(tr_lower(s))


class FakeLLM:
    """LLM portunun kural tabanlı uygulaması."""

    def complete(self, prompt: str) -> str:
        messages = parse_chatml(prompt)
        card = _read_card(messages[0]["content"]) if messages and messages[0]["role"] == "system" else None
        if card is None or len(messages) < 2:
            return reply_action("Merhaba, size nasıl yardımcı olabilirim?")
        convo = messages[1:]
        last = convo[-1]
        if last["role"] == "tool":
            return self._after_tool(convo, card)
        return self._after_user(convo, card)

    # --- araç sonucundan sonra ---------------------------------------------------

    def _after_tool(self, convo: list[dict[str, str]], card: _Card) -> str:
        call = json.loads(convo[-2]["content"])
        result: dict[str, Any] = json.loads(convo[-1]["content"])
        name = call.get("name")
        if name == "get_price":
            if "error" in result:
                return reply_action("Bu hizmeti bulamadım. Hizmetlerimiz: " + ", ".join(n for _, n in card.services))
            return reply_action(f"{result['name']} ücretimiz {format_try(result['price_try'])}. Randevu ister misiniz?")
        if name == "check_slots":
            if "error" in result:
                return reply_action("Bu tarih için randevu veremiyorum. Başka bir gün bakalım mı?")
            if result["closed"]:
                return reply_action(f"{result['day_text']} kapalıyız. Başka bir gün bakalım mı?")
            if not result["slots"]:
                return reply_action(f"{result['day_text']} için boş saat kalmadı. Başka bir gün bakalım mı?")
            slots = ", ".join(result["slots"][:8])
            return reply_action(f"{result['day_text']} için boş saatler: {slots}. Hangi saat uygun? "
                                "İsminizi de yazar mısınız?")
        if name == "book_slot":
            if "error" in result:
                alts = ", ".join(result.get("alternatives") or [])
                extra = f" Uygun saatler: {alts}." if alts else ""
                return reply_action(f"Maalesef bu saat uygun değil.{extra}")
            return reply_action(f"Randevunuz oluşturuldu: {result['service_name']}, {result['day_text']}, "
                                f"saat {result['time']}. Görüşmek üzere {result['customer_name']}!")
        if name == "get_iban":
            if "error" in result:
                return tool_action("handoff", {"reason": "IBAN bilgisi yok", "urgency": "normal"})
            return reply_action(f"IBAN: {result['iban']}\nAlıcı: {result['account_holder']}\n"
                                "Açıklamaya adınızı yazmanızı rica ederiz.")
        return reply_action("Talebinizi işletme sahibimize ilettim, en kısa sürede size dönüş yapacak.")

    # --- müşteri mesajından sonra ------------------------------------------------

    def _after_user(self, convo: list[dict[str, str]], card: _Card) -> str:
        raw = convo[-1]["content"]
        text = _key(raw)
        last_reply = _last_reply_text(convo[:-1])
        slots_call, slots_result = _last_tool(convo, "check_slots")

        # 1) Özet onaylandı -> book_slot
        m = _SUMMARY_RE.search(last_reply)
        if m and slots_call and looks_like_confirmation(raw):
            args = {"service_id": slots_call["service_id"], "date": slots_call["date"], "time": m.group(1),
                    "customer_name": m.group(2).strip()}
            return tool_action("book_slot", args)
        if m and not looks_like_confirmation(raw) and re.search(r"\b(hayir|vazgec|iptal)", text):
            return reply_action("Tamam, randevuyu oluşturmadım. Başka bir saat bakalım mı?")

        # 2) İsim bekleniyordu
        m = _ASK_NAME_RE.search(last_reply)
        if m and slots_call:
            name = _name(raw) or tr_capitalize(raw.strip().split()[0])
            return reply_action(self._summary(card, slots_call, m.group(1), name))

        # 3) Boş saatler gösterildi, müşteri saat seçti
        chosen = _time(text)
        if slots_call and slots_result and chosen and "boş saatler" in last_reply:
            if chosen not in slots_result.get("slots", []):
                return reply_action("Bu saat dolu ya da uygun değil. Boş saatler: "
                                    + ", ".join(slots_result.get("slots", [])[:8]) + ".")
            given = _name(raw)
            if not given:
                return reply_action(f"saat {chosen} için isminizi yazar mısınız?".capitalize())
            return reply_action(self._summary(card, slots_call, chosen, given))

        # 4) Niyetler
        if re.search(r"\b(iban|havale|eft)\b", text):
            return tool_action("get_iban", {})
        if re.search(r"(sikayet|memnun degil|rezalet|yetkili|patron|insanla|mudur)", text):
            urgency = "high" if re.search(r"(sikayet|memnun degil|rezalet)", text) else "normal"
            return tool_action("handoff", {"reason": "Müşteri şikayeti / yetkili isteği", "urgency": urgency})
        service_id = self._match_service(card, text)
        day = _date(text, card.today)
        if re.search(r"(randevu|musait|yer var|bos|uygun saat|sira)", text) or day:
            if day is None:
                return reply_action("Hangi gün için bakalım?")
            return tool_action("check_slots", {"date": day.isoformat(),
                                               "service_id": service_id or card.services[0][0]})
        if re.search(r"(fiyat|ucret|kac para|ne kadar|kaca|kac tl)", text):
            if service_id is None:
                return reply_action("Hangi hizmetin fiyatını öğrenmek istersiniz? "
                                    + ", ".join(n for _, n in card.services))
            return tool_action("get_price", {"service_id": service_id})
        if re.search(r"(indirim|pazarlik|ogrenci|son fiyat)", text):
            camp = card.fields.get("Kampanya")
            return reply_action("Fiyatlarımız sabit, indirim yapamıyorum." + (f" Kampanya: {camp}" if camp else ""))
        if re.search(r"(adres|nerede|konum|nasil gelir|yol tarifi)", text):
            parts = [card.fields.get("Adres", ""), card.fields.get("Yol tarifi", ""), card.fields.get("Otopark", "")]
            return reply_action(" ".join(p for p in parts if p))
        if re.search(r"(kacta|acik mi|acik misiniz|kapali|calisma saat|saat kaca kadar)", text):
            return reply_action("Çalışma saatlerimiz: " + card.fields.get("Çalışma saatleri", ""))
        if re.search(r"(odeme|kart|nakit|kredi)", text):
            return reply_action("Ödeme: " + card.fields.get("Ödeme", ""))
        if re.search(r"(tesekkur|sagol|eyvallah)", text):
            return reply_action("Rica ederiz, iyi günler dileriz!")
        if "randevu ister misiniz" in _key(last_reply) and looks_like_confirmation(raw):
            return reply_action("Hangi gün için bakalım?")
        if re.search(r"\b(merhaba|selam|iyi gunler|iyi aksamlar|gunaydin)", text):
            name = card.fields.get("İşletme", "").split(" (")[0]
            return reply_action(f"Merhaba, {name} hoş geldiniz! Fiyat, randevu, adres ve çalışma saatleri "
                                "konusunda yardımcı olabilirim.")
        return tool_action("handoff", {"reason": "Kartta olmayan soru", "urgency": "normal"})

    def _summary(self, card: _Card, slots_call: dict[str, Any], time: str, name: str) -> str:
        svc = dict(card.services).get(slots_call["service_id"], slots_call["service_id"])
        day = tarih_yazi(dt.date.fromisoformat(slots_call["date"]))
        return f"Özet: {svc}, {day}, saat {time}, isim: {name}. Onaylıyor musunuz?"

    @staticmethod
    def _match_service(card: _Card, text: str) -> str | None:
        best, score = None, 0
        for sid, name in card.services:
            words = {w for w in re.findall(r"\w+", _key(name)) if len(w) >= 3 and w not in _STOP}
            s = sum(1 for w in words if re.search(rf"\b{w}", text))
            if s > score:
                best, score = sid, s
        return best


def _last_reply_text(convo: list[dict[str, str]]) -> str:
    for m in reversed(convo):
        if m["role"] == "assistant":
            obj = json.loads(m["content"])
            if obj.get("type") == "reply":
                return obj["text"]
    return ""


def _last_tool(convo: list[dict[str, str]], name: str) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    for i in range(len(convo) - 1, -1, -1):
        m = convo[i]
        if m["role"] == "assistant":
            obj = json.loads(m["content"])
            if obj.get("type") == "tool_call" and obj.get("name") == name:
                res = json.loads(convo[i + 1]["content"]) if i + 1 < len(convo) else None
                return obj["arguments"], res
    return None, None


def _time(text: str) -> str | None:
    m = re.search(r"\b(\d{1,2})\s*[:.]\s*(\d{2})\b", text)  # normalleştirici "17: 00" yapabilir
    if m:
        return f"{int(m.group(1)):02d}:{m.group(2)}"
    m = re.search(r"\b(?:saat\s*)?(\d{1,2})\s*'?(?:te|ta|de|da)\b", text) or re.search(r"\bsaat\s*(\d{1,2})\b", text)
    if m:
        h = int(m.group(1))
        h = h + 12 if h < 9 else h  # "5te" -> 17:00
        return f"{h:02d}:00" if h < 24 else None
    return None


def _name(raw: str) -> str | None:
    m = re.search(r"\b(?:adım|adim|ismim|ben)\s+([A-Za-zÇĞİÖŞÜçğıöşü]+)", raw, flags=re.IGNORECASE)
    return tr_capitalize(m.group(1)) if m else None


def _date(text: str, today: dt.date) -> dt.date | None:
    if re.search(r"\bbugun", text):
        return today
    if re.search(r"\b(ertesi gun|obur gun|yarindan sonra)", text):
        return today + dt.timedelta(days=2)
    if re.search(r"\byarin", text):
        return today + dt.timedelta(days=1)
    m = re.search(r"\b(\d{1,2})\s+(" + "|".join(_AYLAR) + r")", text)
    if m:
        month, day = _AYLAR.index(m.group(2)) + 1, int(m.group(1))
        year = today.year if (month, day) >= (today.month, today.day) else today.year + 1
        try:
            return dt.date(year, month, day)
        except ValueError:
            return None
    m = _WEEKDAY_RE.search(text)
    if m:
        return today + dt.timedelta(days=(_GUNLER.index(m.group(1)) - today.weekday()) % 7)
    return None
