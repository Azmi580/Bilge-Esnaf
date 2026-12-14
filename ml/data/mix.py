"""Eğitim karışımını hazırlar: esnaf diyalogları + genel Türkçe talimat verisi.

Neden genel veri ekliyoruz?
  Bilge-9B-base bir taban modeldir. Sadece dar bir görevle (berber randevusu)
  eğitilirse genel Türkçe yazma becerisi bozulabilir ("catastrophic forgetting")
  ve beklenmedik sorularda tuhaf cevaplar verebilir. Karışımın ~%15'ini insan
  yazımı genel Türkçe talimat verisi yapıyoruz.

Kaynak: CohereLabs/aya_dataset (Apache-2.0, gönüllülerin elle yazdığı soru-cevaplar),
yalnızca Türkçe satırlar.

Biçim tutarlılığı: genel örnekler de aynı JSON eylem biçimine çevrilir
({"type": "reply", "text": ...}); farklı bir system mesajı kullanılır. Böylece
model "her tur tek JSON eylem" kuralını hiçbir örnekte bozmaz.

Kullanım:
  python ml/data/mix.py --esnaf ml/data/out/train.jsonl --out ml/data/out/train_mix.jsonl --general-ratio 0.15
"""

from __future__ import annotations

import argparse
import json
import os
import random
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

from esnaf.application.prompting import reply_action  # noqa: E402

GENEL_SYSTEM = ("Sen yardımsever bir Türkçe asistansın. Her cevabın tek bir JSON eylemidir: "
                '{"type":"reply","text":"..."}. Doğru, kibar ve akıcı Türkçe yaz.')
MAX_TEXT = 1200  # action_json_schema'daki reply.text sınırı


def load_aya_turkish() -> list[dict]:
    from datasets import load_dataset  # Colab'da kurulu

    last_err = None
    for repo in ("CohereLabs/aya_dataset", "CohereForAI/aya_dataset"):
        try:
            ds = load_dataset(repo, split="train")
            break
        except Exception as e:  # depo adı değişmiş olabilir
            last_err = e
    else:
        raise RuntimeError(f"aya_dataset indirilemedi: {last_err}")
    ds = ds.filter(lambda r: r["language_code"] == "tur" or r["language"] == "Turkish")
    out = []
    for r in ds:
        q, a = (r["inputs"] or "").strip(), (r["targets"] or "").strip()
        if not q or not a or len(a) > MAX_TEXT or len(q) > 2000:
            continue
        out.append({
            "id": f"aya-{len(out)}",
            "messages": [{"role": "system", "content": GENEL_SYSTEM}, {"role": "user", "content": q},
                         {"role": "assistant", "content": reply_action(a)}],
            "source": "aya_dataset_tur (Apache-2.0)",
        })
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--esnaf", default="ml/data/out/train.jsonl")
    ap.add_argument("--out", default="ml/data/out/train_mix.jsonl")
    ap.add_argument("--general-ratio", type=float, default=0.15)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--no-general", action="store_true", help="genel veri indirme (çevrimdışı deneme)")
    args = ap.parse_args()
    rng = random.Random(args.seed)

    esnaf = [json.loads(line) for line in open(args.esnaf, encoding="utf-8")]
    genel = [] if args.no_general else load_aya_turkish()
    rng.shuffle(genel)
    # oran tüm karışımın yüzdesidir: 7000 esnaf + 0.15 oranı -> ~1235 genel örnek
    n_gen = int(len(esnaf) * args.general_ratio / (1 - args.general_ratio))
    genel = genel[:n_gen]
    rows = esnaf + genel
    rng.shuffle(rows)
    with open(args.out, "w", encoding="utf-8") as f:
        for r in rows:
            rec = {"id": r["id"], "messages": r["messages"], "source": r["source"]}
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    print(f"esnaf: {len(esnaf)}, genel (aya tur): {len(genel)}, toplam: {len(rows)} -> {args.out}")


if __name__ == "__main__":
    main()
