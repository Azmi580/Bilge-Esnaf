"""Prompt ve sohbet biçimi: eğitimde ve çalışma zamanında AYNI kod kullanılır.

Bilge-9B-base bir taban modeldir, sohbet şablonu yoktur. Ona ChatML düzenini
öğretiyoruz:

<|im_start|>system
...kurallar + araçlar + dükkan kartı...<|im_end|>
<|im_start|>user
yarın 5te sac kesimi icin yer var mi abi<|im_end|>
<|im_start|>assistant
{"type": "tool_call", "name": "check_slots", "arguments": {...}}<|im_end|>
<|im_start|>tool
{"date": "...", "slots": ["17:00", "17:30"]}<|im_end|>
<|im_start|>assistant
{"type": "reply", "text": "Yarın 17:00 boş ..."}<|im_end|>

Eğitimde sadece assistant içerikleri (JSON eylem + <|im_end|>) öğrenilir.
"""

from __future__ import annotations

import datetime as dt
import json
from typing import Any

from esnaf.domain.shop import GUNLER, ShopCard
from esnaf.tools.schemas import TOOLS_BY_NAME, tools_prompt_text

IM_START = "<|im_start|>"
IM_END = "<|im_end|>"

AYLAR = ["Ocak", "Şubat", "Mart", "Nisan", "Mayıs", "Haziran", "Temmuz", "Ağustos",
         "Eylül", "Ekim", "Kasım", "Aralık"]

RULES = """Kurallar:
1. Her cevabın TEK bir JSON eylemidir: {"type":"reply","text":"..."} ya da \
{"type":"tool_call","name":"...","arguments":{...}}.
2. Fiyatı, boş saati ve IBAN'ı asla tahmin etme; get_price, check_slots ve get_iban araçlarını kullan. \
Cevabında sadece araçların döndürdüğü sayıları yaz.
3. Kartta ve araç sonuçlarında olmayan bilgiyi uydurma; handoff aracıyla işletme sahibine devret.
4. Randevuyu kesinleştirmeden önce hizmet, gün, saat ve ismi özetleyip \
müşteriden onay al; onaydan sonra book_slot çağır.
5. İndirim veremezsin. Pazarlıkta fiyatın sabit olduğunu kibarca söyle; karttaki kampanya varsa belirt.
6. Şikayet, yetkili isteği ve kartta olmayan konular için handoff çağır (şikayette urgency "high").
7. Müşteriye "siz" diye hitap et; sıcak, kısa ve net yaz. Dükkanla ilgisiz isteklere kibarca hayır de."""


def tarih_yazi(d: dt.date) -> str:
    return f"{d.day} {AYLAR[d.month - 1]} {GUNLER[d.weekday()]}"


def render_card(card: ShopCard) -> str:
    lines = [f"İşletme: {card.name} ({'erkek berberi' if card.kind == 'berber' else 'kuaför'})",
             f"Adres: {card.address}"]
    if card.directions:
        lines.append(f"Yol tarifi: {card.directions}")
    if card.parking:
        lines.append(f"Otopark: {card.parking}")
    lines.append(f"Çalışma saatleri: {card.hours_text()}")
    lines.append("Hizmetler (service_id: ad, süre):")
    for s in card.services:
        lines.append(f"- {s.id}: {s.name}, {s.duration_min} dk")
    lines.append(f"Ödeme: {card.payment}")
    if card.policy:
        lines.append(f"Kurallar: {card.policy}")
    if card.campaign:
        lines.append(f"Kampanya: {card.campaign}")
    if card.extra:
        lines.append(f"Ek bilgi: {card.extra}")
    return "\n".join(lines)


def build_system_prompt(card: ShopCard, today: dt.date) -> str:
    return (
        f"Sen {card.name} işletmesinin WhatsApp müşteri asistanısın.\n"
        f"Bugün: {tarih_yazi(today)} ({today.isoformat()})\n\n"
        f"{RULES}\n\nAraçlar:\n{tools_prompt_text()}\n\n### Dükkan kartı\n{render_card(card)}"
    )


# --- eylem (action) biçimi -------------------------------------------------

def reply_action(text: str) -> str:
    return json.dumps({"type": "reply", "text": text}, ensure_ascii=False)


def tool_action(name: str, arguments: dict[str, Any]) -> str:
    return json.dumps({"type": "tool_call", "name": name, "arguments": arguments}, ensure_ascii=False)


class ActionError(ValueError):
    pass


def parse_action(raw: str) -> dict[str, Any]:
    """Model çıktısını doğrular. Geçersizse ActionError fırlatır."""
    raw = raw.strip()
    if raw.endswith(IM_END):
        raw = raw[: -len(IM_END)].strip()
    try:
        obj = json.loads(raw)
    except json.JSONDecodeError as e:
        raise ActionError(f"JSON değil: {e}") from e
    if not isinstance(obj, dict):
        raise ActionError("nesne değil")
    if obj.get("type") == "reply":
        if not isinstance(obj.get("text"), str) or not obj["text"].strip():
            raise ActionError("boş cevap")
        return {"type": "reply", "text": obj["text"].strip()}
    if obj.get("type") == "tool_call":
        name = obj.get("name")
        if name not in TOOLS_BY_NAME:
            raise ActionError(f"bilinmeyen araç: {name}")
        args = obj.get("arguments")
        if not isinstance(args, dict):
            raise ActionError("arguments nesne değil")
        spec = TOOLS_BY_NAME[name]["parameters"]
        missing = [k for k in spec.get("required", []) if k not in args]
        extra = [k for k in args if k not in spec.get("properties", {})]
        if missing or extra:
            raise ActionError(f"eksik={missing} fazla={extra}")
        return {"type": "tool_call", "name": name, "arguments": args}
    raise ActionError("type reply ya da tool_call olmalı")


# --- ChatML -----------------------------------------------------------------

def render_turn(role: str, content: str) -> str:
    return f"{IM_START}{role}\n{content}{IM_END}\n"


def render_prompt(messages: list[dict[str, str]]) -> str:
    """Mesajları ChatML'e çevirir, sonuna cevap için assistant başlığını ekler."""
    return "".join(render_turn(m["role"], m["content"]) for m in messages) + f"{IM_START}assistant\n"


def training_segments(messages: list[dict[str, str]]) -> list[tuple[str, bool]]:
    """(metin, öğrenilsin_mi) parçaları. Assistant içeriği + <|im_end|> öğrenilir."""
    out: list[tuple[str, bool]] = []
    for m in messages:
        if m["role"] == "assistant":
            out.append((f"{IM_START}assistant\n", False))
            out.append((m["content"] + IM_END, True))
            out.append(("\n", False))
        else:
            out.append((render_turn(m["role"], m["content"]), False))
    return out
