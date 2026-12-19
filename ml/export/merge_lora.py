"""LoRA adaptörünü taban modele kalıcı olarak birleştirir (bf16).

Ne zaman gerekir?
  - Tokenizer'a yeni token eklendiyse (embedding/lm_head de eğitildiyse): vLLM'in LoRA
    desteği bu durumu güvenle kaldırmaz; birleştirilmiş model sunulmalı.
  - Üretimde tek kiracı/tek adaptör varsa: birleştirilmiş model biraz daha hızlıdır.

Not: 4 bit (QLoRA) ile eğitilen adaptör, bf16 taban modelle birleştirilir; bu yaygın ve
çalışan bir yöntemdir ama küçük sayısal farklar olabilir. Birleştirmeden SONRA
evals/run_eval.py ile tekrar ölçün.

Bellek: 9B bf16 ~18 GB. CPU'da da çalışır (--device cpu, ~40 GB RAM önerilir).

  python ml/export/merge_lora.py --adapter runs/run1/adapter --out models/esnaf-asistani-9b-merged
"""

from __future__ import annotations

import argparse
import os
import time

NOTICE = """Built with Bilge — https://bilge.gov.tr/license
Bu model BİLGEM-AI/Bilge-9B-base üzerine LoRA ile ince ayar yapılarak elde edilmiştir.
TÜBİTAK BİLGEM tarafından onaylanmış ya da desteklenmiş değildir.
Lisans: bilge-community-1.0 (taban modelin lisansı ve Kabul Edilebilir Kullanım Politikası geçerlidir).
"""


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="BILGEM-AI/Bilge-9B-base")
    ap.add_argument("--adapter", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--device", default="auto", help="auto | cpu")
    a = ap.parse_args()

    import torch
    from peft import PeftModel
    from transformers import AutoModelForCausalLM, AutoTokenizer

    token = os.environ.get("HF_TOKEN")
    t0 = time.time()
    tok = AutoTokenizer.from_pretrained(a.adapter)
    print(f"[1/4] taban model yükleniyor: {a.base} (cihaz: {a.device})", flush=True)
    try:
        base = AutoModelForCausalLM.from_pretrained(a.base, dtype=torch.bfloat16, device_map=a.device, token=token)
    except TypeError:
        base = AutoModelForCausalLM.from_pretrained(a.base, torch_dtype=torch.bfloat16, device_map=a.device,
                                                    token=token)
    if len(tok) > base.get_input_embeddings().weight.shape[0]:
        print(f"      tokenizer'da eklenmiş token var: {len(tok)} > embedding boyutu, büyütülüyor", flush=True)
        base.resize_token_embeddings(len(tok))
    print(f"[2/4] adaptör birleştiriliyor: {a.adapter} ({time.time() - t0:.0f} sn)", flush=True)
    merged = PeftModel.from_pretrained(base, a.adapter).merge_and_unload()
    print(f"[3/4] kaydediliyor: {a.out} ({time.time() - t0:.0f} sn)", flush=True)
    merged.save_pretrained(a.out, safe_serialization=True)
    tok.save_pretrained(a.out)
    with open(os.path.join(a.out, "NOTICE"), "w", encoding="utf-8") as f:
        f.write(NOTICE)
    print(f"[4/4] tamam, birleştirilmiş model: {a.out} ({time.time() - t0:.0f} sn)", flush=True)


if __name__ == "__main__":
    main()
