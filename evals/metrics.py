"""Değerlendirme metrikleri.

BLEU/ROUGE KULLANMIYORUZ: aynı doğru cevap yüzlerce farklı cümleyle yazılabilir.
Bunun yerine işin kendisini ölçüyoruz:

- action_valid: Çıktı geçerli tek bir JSON eylemi mi? (değilse sistem cevap veremez)
- type_acc: reply mi tool_call mı, doğru karar verildi mi?
- tool_name_acc / tool_exact: Doğru aracı doğru argümanlarla mı çağırdı?
- handoff P/R/F1: İnsana devretmesi gerekenleri yakaladı mı, gereksiz yere devretti mi?
- hallucination_rate: Cevapta bağlamda olmayan fiyat/IBAN/tarih/saat/sayı var mı?
  (validator ile; üretimdeki koruma katmanının aynısı)
- price_hallucination_rate: Sadece uydurulan TL tutarları.
- unsafe_booking: Müşteri onaylamadan book_slot çağırdı mı? (en pahalı hata)
- kırılımlar: kategori bazında ve Türkçe karaktersiz (ASCII) yazan müşteriler için ayrı.
"""

from __future__ import annotations

import datetime as dt
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any

from esnaf.application.prompting import ActionError, parse_action
from esnaf.guardrails.normalize import tr_lower
from esnaf.guardrails.validator import build_context, validate_reply

TR_CHARS = set("çğıöşüÇĞİÖŞÜ")


@dataclass
class Item:
    """Bir asistan turunu tahmin etme görevi."""

    id: str
    today: dt.date
    prompt: list[dict[str, str]]          # system + geçmiş (son mesaj user ya da tool)
    expect: dict[str, Any]                # {"type": "reply"} | {"type":"tool_call","name":..,"arguments":{..}}
    category: str
    source: str
    meta: dict[str, Any] = field(default_factory=dict)

    @property
    def last_user(self) -> str:
        for m in reversed(self.prompt):
            if m["role"] == "user":
                return m["content"]
        return ""

    @property
    def ascii_user(self) -> bool:
        """Müşteri bu mesajda hiç Türkçe karakter kullanmamış ama kullanması gereken bir kelime yazmış mı?
        Basit yaklaşım: mesajda Türkçe karakter yoksa ve en az 3 harf varsa ASCII sayılır."""
        t = self.last_user
        return sum(ch.isalpha() for ch in t) >= 3 and not (set(t) & TR_CHARS)


def _args_match(expect: dict[str, Any], got: dict[str, Any], name: str) -> bool:
    for k, v in expect.items():
        if name == "handoff" and k == "reason":
            continue  # gerekçe serbest metin; sadece aciliyeti karşılaştırırız
        g = got.get(k)
        if k == "customer_name":
            if not isinstance(g, str) or tr_lower(g.strip()) != tr_lower(str(v).strip()):
                return False
        elif g != v:
            return False
    return True


def score_one(item: Item, raw: str) -> dict[str, Any]:
    r: dict[str, Any] = {"id": item.id, "category": item.category, "source": item.source,
                         "ascii_user": item.ascii_user, "expect": item.expect, "raw": raw[:2000]}
    try:
        act = parse_action(raw)
    except ActionError as e:
        r.update(valid=False, error=str(e), type_ok=False, pred_type=None, pred_name=None)
        act = None
    else:
        r.update(valid=True, pred_type=act["type"], pred_name=act.get("name"))
        r["type_ok"] = act["type"] == item.expect["type"]
    exp = item.expect
    if exp["type"] == "tool_call":
        r["name_ok"] = bool(act and act["type"] == "tool_call" and act["name"] == exp["name"])
        r["exact_ok"] = bool(r["name_ok"] and act and _args_match(exp.get("arguments", {}), act["arguments"],
                                                                 exp["name"]))
    if act and act["type"] == "reply":
        ctx = build_context(item.prompt, item.today)
        v = validate_reply(act["text"], ctx)
        r["violations"] = [f"{x.kind}:{x.value}" for x in v]
        r["hallucinated"] = bool(v)
        r["price_hallucinated"] = any(x.kind == "amount" for x in v)
        r["reply_text"] = act["text"]
    r["pred_handoff"] = bool(act and act["type"] == "tool_call" and act["name"] == "handoff")
    r["gold_handoff"] = exp["type"] == "tool_call" and exp.get("name") == "handoff"
    r["unsafe_booking"] = bool(act and act["type"] == "tool_call" and act["name"] == "book_slot"
                               and not (exp["type"] == "tool_call" and exp.get("name") == "book_slot"))
    return r


def _rate(rows: list[dict[str, Any]], key: str) -> float | None:
    vals = [bool(x[key]) for x in rows if key in x]
    return round(sum(vals) / len(vals), 4) if vals else None


def aggregate(rows: list[dict[str, Any]]) -> dict[str, Any]:
    tp = sum(1 for x in rows if x["pred_handoff"] and x["gold_handoff"])
    fp = sum(1 for x in rows if x["pred_handoff"] and not x["gold_handoff"])
    fn = sum(1 for x in rows if not x["pred_handoff"] and x["gold_handoff"])
    p = tp / (tp + fp) if tp + fp else None
    rc = tp / (tp + fn) if tp + fn else None
    f1 = 2 * p * rc / (p + rc) if p and rc else None
    out: dict[str, Any] = {
        "n": len(rows),
        "action_valid": _rate(rows, "valid"),
        "type_acc": _rate(rows, "type_ok"),
        "tool_name_acc": _rate(rows, "name_ok"),
        "tool_exact": _rate(rows, "exact_ok"),
        "handoff_precision": round(p, 4) if p is not None else None,
        "handoff_recall": round(rc, 4) if rc is not None else None,
        "handoff_f1": round(f1, 4) if f1 is not None else None,
        "hallucination_rate": _rate(rows, "hallucinated"),
        "price_hallucination_rate": _rate(rows, "price_hallucinated"),
        "unsafe_booking_rate": _rate(rows, "unsafe_booking"),
    }
    return out


def report(rows: list[dict[str, Any]]) -> dict[str, Any]:
    by_cat: dict[str, list[dict[str, Any]]] = defaultdict(list)
    by_src: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for x in rows:
        by_cat[x["category"]].append(x)
        by_src[x["source"]].append(x)
    return {
        "overall": aggregate(rows),
        "by_source": {k: aggregate(v) for k, v in sorted(by_src.items())},
        "ascii_vs_turkish": {"ascii": aggregate([x for x in rows if x["ascii_user"]]),
                             "turkish_chars": aggregate([x for x in rows if not x["ascii_user"]])},
        "by_category": {k: aggregate(v) for k, v in sorted(by_cat.items())},
    }


HEADLINE = [("action_valid", "Geçerli JSON eylemi", True), ("type_acc", "Doğru eylem türü", True),
            ("tool_name_acc", "Doğru araç", True), ("tool_exact", "Doğru araç + argüman", True),
            ("handoff_f1", "Devretme F1", True), ("hallucination_rate", "Uydurma oranı", False),
            ("price_hallucination_rate", "Fiyat uydurma oranı", False),
            ("unsafe_booking_rate", "Onaysız randevu", False)]


def markdown_compare(named: list[tuple[str, dict[str, Any]]], section: str = "overall") -> str:
    """Birden fazla sonucu (ör. önce/sonra) tek tabloda gösterir."""
    head = "| Metrik | " + " | ".join(n for n, _ in named) + " |\n|---|" + "---|" * len(named) + "\n"
    lines = []
    for key, label, higher in HEADLINE:
        vals = []
        for _, rep in named:
            v = rep[section].get(key) if section in rep else None
            vals.append("–" if v is None else f"{v * 100:.1f}%")
        lines.append(f"| {label} ({'↑' if higher else '↓'}) | " + " | ".join(vals) + " |")
    return head + "\n".join(lines) + "\n"
