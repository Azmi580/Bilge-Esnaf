"""Modeli test setinde çalıştırıp metrikleri hesaplar.

Örnekler:
  # 1) Hattın doğru çalıştığını göster (altın cevaplar %100 almalı)
  python -m evals.run_eval --backend gold --out evals/results/gold.json

  # 2) Eğitim ÖNCESİ: ham Bilge-9B-base, 2 örnek diyalogla (few-shot)
  python -m evals.run_eval --backend hf --model BILGEM-AI/Bilge-9B-base --fewshot 2 --out evals/results/base.json

  # 3) Eğitim SONRASI: aynı model + LoRA adaptörü
  python -m evals.run_eval --backend hf --model BILGEM-AI/Bilge-9B-base --adapter /content/drive/.../adapter \
      --out evals/results/lora.json

  # 4) Sunucudaki vLLM (OpenAI uyumlu /v1/completions)
  python -m evals.run_eval --backend openai --base-url http://localhost:8000/v1 --model esnaf \\
      --out evals/results/vllm.json

  # Önce/sonra tablosu
  python -m evals.run_eval --compare evals/results/base.json evals/results/lora.json
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import random
import sys
import time
import urllib.request
from collections.abc import Iterable
from typing import Any

from esnaf.application.prompting import IM_END, build_system_prompt, render_prompt, render_turn
from esnaf.domain.shop import ShopCard
from evals.metrics import Item, markdown_compare, report, score_one

HERE = os.path.dirname(os.path.abspath(__file__))
REALISTIC = os.path.join(HERE, "realistic_messages.jsonl")
FIXTURE = os.path.join(HERE, "fixture_shop.json")
REALISTIC_TODAY = dt.date(2026, 12, 16)  # Çarşamba


# ---------------------------------------------------------------------------
# Test maddeleri
# ---------------------------------------------------------------------------

def _category_at(cats: list[list[Any]], i: int) -> str:
    for start, end, cat in cats:
        if start <= i < end:
            return str(cat)
    return "selam"


def _expect_from_gold(content: str) -> dict[str, Any]:
    obj = json.loads(content)
    if obj["type"] == "reply":
        return {"type": "reply"}
    return {"type": "tool_call", "name": obj["name"], "arguments": obj["arguments"]}


def items_from_dialogues(path: str, limit: int | None = None, seed: int = 0) -> list[Item]:
    """Üretilmiş (eğitimde hiç görülmemiş dükkanlar + şablonlar) test diyaloglarının her asistan turu bir madde."""
    rows = [json.loads(line) for line in open(path, encoding="utf-8")]
    items: list[Item] = []
    for r in rows:
        today = dt.date.fromisoformat(r["today"])
        msgs = r["messages"]
        for i, m in enumerate(msgs):
            if m["role"] != "assistant":
                continue
            items.append(Item(id=f"{r['id']}#{i}", today=today, prompt=msgs[:i], expect=_expect_from_gold(m["content"]),
                              category=_category_at(r.get("categories", []), i), source="uretilmis_test",
                              meta={"gold": m["content"]}))
    if limit and len(items) > limit:
        items = random.Random(seed).sample(items, limit)
    return items


def fixture_card() -> ShopCard:
    with open(FIXTURE, encoding="utf-8") as f:
        return ShopCard.model_validate(json.load(f))


def items_from_realistic(path: str = REALISTIC) -> list[Item]:
    """Elle yazılmış gerçekçi müşteri mesajları; hepsi aynı sabit dükkan kartına karşı, tek tur."""
    system = build_system_prompt(fixture_card(), REALISTIC_TODAY)
    items = []
    for line in open(path, encoding="utf-8"):
        if not line.strip():
            continue
        r = json.loads(line)
        prompt = [{"role": "system", "content": system}, *r.get("history", []), {"role": "user", "content": r["text"]}]
        items.append(Item(id=r["id"], today=REALISTIC_TODAY, prompt=prompt, expect=r["expect"],
                          category=r["category"], source="gercekci_elle"))
    return items


# ---------------------------------------------------------------------------
# Modeller
# ---------------------------------------------------------------------------

def fewshot_prefix(train_path: str, n: int, seed: int = 1) -> str:
    """Ham (talimatla eğitilmemiş) model için birkaç tam diyalog örneği. Eğitilmiş modelde 0 olmalı."""
    if n <= 0:
        return ""
    rows = [json.loads(line) for line in open(train_path, encoding="utf-8")]
    rng = random.Random(seed)
    rows = [r for r in rows if len(r["messages"]) <= 9]
    out = []
    for r in rng.sample(rows, n):
        out.append("".join(render_turn(m["role"], m["content"]) for m in r["messages"]))
    return "".join(out)


class GoldBackend:
    """Sanity check: altın cevabı döndürür; metrik hattı doğruysa her şey %100 / %0 çıkar."""

    def generate(self, items: list[Item]) -> list[str]:
        outs = []
        for it in items:
            if "gold" in it.meta:
                outs.append(it.meta["gold"])
            elif it.expect["type"] == "reply":
                outs.append(json.dumps({"type": "reply", "text": "Tabii, yardımcı olayım."}, ensure_ascii=False))
            else:
                args = dict(it.expect.get("arguments", {}))
                if it.expect["name"] == "handoff":
                    args.setdefault("reason", "Müşteri talebi işletme sahibine iletiliyor.")
                    args.setdefault("urgency", "normal")
                outs.append(json.dumps({"type": "tool_call", "name": it.expect["name"], "arguments": args},
                                       ensure_ascii=False))
        return outs


class HFBackend:
    def __init__(self, model: str, adapter: str | None, load_in_4bit: bool, prefix: str, batch: int,
                 max_new_tokens: int, token: str | None):
        import torch
        from transformers import AutoModelForCausalLM, AutoTokenizer, BitsAndBytesConfig

        self.torch = torch
        self.tok = AutoTokenizer.from_pretrained(adapter or model, token=token)
        self.tok.padding_side = "left"
        if self.tok.pad_token is None:
            self.tok.pad_token = IM_END
        kw: dict[str, Any] = {"device_map": "auto", "token": token}
        if load_in_4bit:
            kw["quantization_config"] = BitsAndBytesConfig(load_in_4bit=True, bnb_4bit_quant_type="nf4",
                                                           bnb_4bit_use_double_quant=True,
                                                           bnb_4bit_compute_dtype=torch.bfloat16)
        try:
            m = AutoModelForCausalLM.from_pretrained(model, dtype=torch.bfloat16, **kw)
        except TypeError:
            m = AutoModelForCausalLM.from_pretrained(model, torch_dtype=torch.bfloat16, **kw)
        if len(self.tok) > m.get_input_embeddings().weight.shape[0]:
            m.resize_token_embeddings(len(self.tok))
        if adapter:
            from peft import PeftModel

            m = PeftModel.from_pretrained(m, adapter)
        self.model = m.eval()
        self.prefix, self.batch, self.max_new = prefix, batch, max_new_tokens
        ids = self.tok.encode(IM_END, add_special_tokens=False)
        self.stop_id = ids[0] if len(ids) == 1 else None

    def generate(self, items: list[Item]) -> list[str]:
        outs: list[str] = []
        order = sorted(range(len(items)), key=lambda i: len(render_prompt(items[i].prompt)))
        res: dict[int, str] = {}
        for b in range(0, len(order), self.batch):
            idx = order[b:b + self.batch]
            prompts = [self.prefix + render_prompt(items[i].prompt) for i in idx]
            enc = self.tok(prompts, return_tensors="pt", padding=True, add_special_tokens=False).to(self.model.device)
            with self.torch.no_grad():
                gen = self.model.generate(**enc, max_new_tokens=self.max_new, do_sample=False,
                                          eos_token_id=self.stop_id, pad_token_id=self.tok.pad_token_id)
            for j, i in enumerate(idx):
                text = self.tok.decode(gen[j, enc["input_ids"].shape[1]:], skip_special_tokens=False)
                res[i] = text.split(IM_END)[0]
            print(f"  {min(b + self.batch, len(order))}/{len(order)}", file=sys.stderr, flush=True)
        outs = [res[i] for i in range(len(items))]
        return outs


class OpenAIBackend:
    """vLLM'in OpenAI uyumlu /v1/completions ucu. Şablonu biz kurduğumuz için chat değil completions kullanırız."""

    def __init__(self, base_url: str, model: str, prefix: str, max_new_tokens: int, guided: str, api_key: str):
        self.url = base_url.rstrip("/") + "/completions"
        self.model, self.prefix, self.max_new, self.guided, self.key = model, prefix, max_new_tokens, guided, api_key

    def _one(self, prompt: str) -> str:
        body: dict[str, Any] = {"model": self.model, "prompt": self.prefix + prompt, "max_tokens": self.max_new,
                                "temperature": 0, "stop": [IM_END]}
        if self.guided != "none":
            from esnaf.tools.schemas import action_json_schema

            if self.guided == "guided_json":
                body["guided_json"] = action_json_schema()
            else:  # yeni vLLM sürümleri
                body["structured_outputs"] = {"json": action_json_schema()}
        req = urllib.request.Request(self.url, data=json.dumps(body).encode(), method="POST",
                                     headers={"Content-Type": "application/json",
                                              "Authorization": f"Bearer {self.key}"})
        with urllib.request.urlopen(req, timeout=120) as resp:
            return str(json.loads(resp.read())["choices"][0]["text"])

    def generate(self, items: list[Item]) -> list[str]:
        from concurrent.futures import ThreadPoolExecutor

        with ThreadPoolExecutor(8) as ex:
            return list(ex.map(lambda it: self._one(render_prompt(it.prompt)), items))


# ---------------------------------------------------------------------------

def load_items(args: argparse.Namespace) -> list[Item]:
    items: list[Item] = []
    if args.set in ("all", "generated"):
        if os.path.exists(args.test):
            items += items_from_dialogues(args.test, args.limit)
        else:
            print(f"[uyarı] {args.test} yok; önce ml/data/build_dataset.py çalıştırın.", file=sys.stderr)
    if args.set in ("all", "realistic"):
        items += items_from_realistic()
    return items


def run(args: argparse.Namespace) -> dict[str, Any]:
    items = load_items(args)
    prefix = fewshot_prefix(args.train, args.fewshot) if args.fewshot else ""
    backend: Any
    if args.backend == "gold":
        backend = GoldBackend()
    elif args.backend == "hf":
        backend = HFBackend(args.model, args.adapter, not args.bf16, prefix, args.batch, args.max_new_tokens,
                            os.environ.get("HF_TOKEN"))
    else:
        backend = OpenAIBackend(args.base_url, args.model, prefix, args.max_new_tokens, args.guided,
                                os.environ.get("ESNAF_LLM_API_KEY", "EMPTY"))
    t0 = time.time()
    outs = backend.generate(items)
    rows = [score_one(it, o) for it, o in zip(items, outs, strict=True)]
    rep = report(rows)
    rep["run"] = {"backend": args.backend, "model": args.model, "adapter": args.adapter, "fewshot": args.fewshot,
                  "guided": args.guided, "n_items": len(items), "seconds": round(time.time() - t0, 1),
                  "date": dt.datetime.now().isoformat(timespec="seconds")}
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(rep, f, ensure_ascii=False, indent=1)
    with open(args.out.replace(".json", "") + ".rows.jsonl", "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False, default=str) + "\n")
    print(markdown_compare([(args.backend, rep)]))
    return rep


def compare(paths: Iterable[str]) -> None:
    named = []
    for p in paths:
        with open(p, encoding="utf-8") as f:
            named.append((os.path.basename(p).replace(".json", ""), json.load(f)))
    print("### Genel\n")
    print(markdown_compare(named))
    for sec in ("ascii", "turkish_chars"):
        print(f"### Müşteri {'Türkçe karakter KULLANMADAN' if sec == 'ascii' else 'Türkçe karakterle'} yazınca\n")
        print(markdown_compare([(n, {"overall": r["ascii_vs_turkish"][sec]}) for n, r in named]))
    for src in ("uretilmis_test", "gercekci_elle"):
        if all(src in r["by_source"] for _, r in named):
            print(f"### Kaynak: {src}\n")
            print(markdown_compare([(n, {"overall": r["by_source"][src]}) for n, r in named]))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--backend", choices=["gold", "hf", "openai"], default="gold")
    ap.add_argument("--model", default="BILGEM-AI/Bilge-9B-base")
    ap.add_argument("--adapter")
    ap.add_argument("--bf16", action="store_true", help="4 bit yerine bf16 yükle (büyük GPU)")
    ap.add_argument("--base-url", default="http://localhost:8000/v1")
    ap.add_argument("--guided", choices=["none", "guided_json", "structured_outputs"], default="none",
                    help="vLLM'de çıktıyı JSON şemasına zorla (sürüme göre parametre adı değişir)")
    ap.add_argument("--set", choices=["all", "generated", "realistic"], default="all")
    ap.add_argument("--test", default="ml/data/out/test.jsonl")
    ap.add_argument("--train", default="ml/data/out/train.jsonl")
    ap.add_argument("--limit", type=int, default=600, help="üretilmiş setten en fazla kaç madde (süreyi sınırlar)")
    ap.add_argument("--fewshot", type=int, default=0)
    ap.add_argument("--batch", type=int, default=8)
    ap.add_argument("--max-new-tokens", type=int, default=256)
    ap.add_argument("--out", default="evals/results/run.json")
    ap.add_argument("--compare", nargs="+")
    args = ap.parse_args()
    if args.compare:
        compare(args.compare)
    else:
        run(args)


if __name__ == "__main__":
    main()
