"""Araç sözleşmesi: modelin çağırabileceği beş araç ve tek-eylem JSON şeması.

Bu dosya eğitim (ml/), değerlendirme (evals/) ve çalışma zamanı (src/)
tarafından ORTAK kullanılır. Araç adı ya da parametresi değişirse model
yeniden eğitilmelidir; bu yüzden sözleşme tek yerde durur.

Her asistan turu TAM OLARAK BİR eylemdir:
  {"type": "reply", "text": "..."}                       -> müşteriye mesaj
  {"type": "tool_call", "name": "...", "arguments": {...}} -> araç çağrısı
Devretme (handoff) de bir araç çağrısıdır.
"""

from __future__ import annotations

TOOL_SPECS: list[dict] = [
    {
        "name": "get_price",
        "description": "Bir hizmetin güncel fiyatını getirir. Fiyatı asla tahmin etme, bu aracı çağır.",
        "parameters": {
            "type": "object",
            "properties": {"service_id": {"type": "string"}},
            "required": ["service_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "check_slots",
        "description": "Bir gün ve hizmet için boş randevu saatlerini getirir.",
        "parameters": {
            "type": "object",
            "properties": {
                "date": {"type": "string", "pattern": r"^\d{4}-\d{2}-\d{2}$"},
                "service_id": {"type": "string"},
            },
            "required": ["date", "service_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "book_slot",
        "description": "Randevuyu kesinleştirir. SADECE müşteri randevu özetini açıkça onayladıktan sonra çağır.",
        "parameters": {
            "type": "object",
            "properties": {
                "service_id": {"type": "string"},
                "date": {"type": "string", "pattern": r"^\d{4}-\d{2}-\d{2}$"},
                "time": {"type": "string", "pattern": r"^\d{2}:\d{2}$"},
                "customer_name": {"type": "string", "minLength": 1},
            },
            "required": ["service_id", "date", "time", "customer_name"],
            "additionalProperties": False,
        },
    },
    {
        "name": "get_iban",
        "description": "Havale/EFT için işletmenin doğrulanmış IBAN bilgisini getirir. IBAN'ı asla kendin yazma.",
        "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "handoff",
        "description": "Bilinmeyen, yetki dışı, şikayet veya insan isteyen durumları işletme sahibine devreder.",
        "parameters": {
            "type": "object",
            "properties": {
                "reason": {"type": "string", "minLength": 3},
                "urgency": {"type": "string", "enum": ["normal", "high"]},
            },
            "required": ["reason", "urgency"],
            "additionalProperties": False,
        },
    },
]

TOOL_NAMES = [t["name"] for t in TOOL_SPECS]
TOOLS_BY_NAME = {t["name"]: t for t in TOOL_SPECS}


def action_json_schema() -> dict:
    """vLLM guided decoding (guided_json / response_format) için tek-eylem şeması."""
    tool_variants = []
    for t in TOOL_SPECS:
        tool_variants.append(
            {
                "type": "object",
                "properties": {
                    "type": {"const": "tool_call"},
                    "name": {"const": t["name"]},
                    "arguments": t["parameters"],
                },
                "required": ["type", "name", "arguments"],
                "additionalProperties": False,
            }
        )
    reply = {
        "type": "object",
        "properties": {"type": {"const": "reply"}, "text": {"type": "string", "minLength": 1, "maxLength": 1200}},
        "required": ["type", "text"],
        "additionalProperties": False,
    }
    return {"oneOf": [reply, *tool_variants]}


def tools_prompt_text() -> str:
    """System mesajındaki kısa araç listesi."""
    lines = []
    for t in TOOL_SPECS:
        props = t["parameters"].get("properties", {})
        args = ", ".join(props) if props else ""
        lines.append(f"- {t['name']}({args}): {t['description']}")
    return "\n".join(lines)
