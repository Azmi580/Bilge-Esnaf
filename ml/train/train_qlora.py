"""Bilge-9B-base üzerinde QLoRA ile SFT (denetimli ince ayar).

Bu dosya notebook'taki eğitimle BİREBİR aynıdır; notebook bu modülü çağırır.
Böylece Colab dışında (ör. kendi Ubuntu GPU makinende) aynı eğitim tek komutla
tekrarlanabilir:

  python ml/train/train_qlora.py --data ml/data/out/train_mix.jsonl --out outputs/run1

Kavramlar (mülakatta anlatmak için):
  - QLoRA: Ana model 4 bit'e sıkıştırılıp DONDURULUR (NF4 kuantizasyon). Üzerine
    küçük "adaptör" matrisleri (LoRA, rank r) eklenir ve SADECE onlar eğitilir.
    9B modelin ~%0.5'i kadar parametre eğitilir; 24 GB'lık bir GPU yeter.
  - Sadece asistan turlarından kayıp: system/user/tool metinleri etiketlerde -100
    yapılır; model bunları "okur" ama tahmin etmeye çalışmaz.
  - Gradient checkpointing: aktivasyonları saklamak yerine geri yayılımda yeniden
    hesaplar; bellek düşer, hız ~%20-30 azalır.
  - paged_adamw_8bit: optimizer durumlarını 8 bit tutar, bellek tasarrufu.
"""

from __future__ import annotations

import argparse
import dataclasses
import glob
import inspect
import json
import math
import os
import random
import sys
import time
from dataclasses import dataclass, field

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

from esnaf.application.prompting import IM_END, IM_START, training_segments  # noqa: E402

# Colab'da ölçülen yaklaşık compute unit/saat değerleri (kullanıcı ölçümleri, Kas-Ara 2026).
# Google resmi tablo yayımlamıyor; Colab'ın kaynak panelindeki değer esastır.
CU_PER_HOUR = {"T4": 1.2, "L4": 1.6, "A100-SXM4-40GB": 5.4, "A100-SXM4-80GB": 8.9, "A100": 5.4,
               "H100": 18.0, "RTX PRO 6000": 8.9}


@dataclass
class TrainConfig:
    model_id: str = "BILGEM-AI/Bilge-9B-base"
    data: str = "ml/data/out/train_mix.jsonl"
    out: str = "outputs/bilge-esnaf-lora"
    max_len: int = 2048
    load_in_4bit: bool = True          # False: bf16 LoRA (A100 80GB gibi büyük GPU'da)
    lora_r: int = 16
    lora_alpha: int = 32
    lora_dropout: float = 0.05
    target_modules: list[str] = field(default_factory=lambda: ["q_proj", "k_proj", "v_proj", "o_proj",
                                                               "gate_proj", "up_proj", "down_proj"])
    lr: float = 2e-4
    epochs: float = 2.0
    per_device_batch: int = 2
    grad_accum: int = 8
    warmup_frac: float = 0.03
    eval_frac: float = 0.02
    save_steps: int = 100
    seed: int = 42
    max_examples: int | None = None    # hızlı deneme için
    hf_token: str | None = None


# ---------------------------------------------------------------------------
# Tokenizer ve veri
# ---------------------------------------------------------------------------

def prepare_tokenizer(tok):
    """ChatML belirteçlerinin tek token olduğunu doğrular; değilse ekler.

    Döner: eklenen token sayısı (0 ise embedding'e dokunmaya gerek yok).
    """
    added = 0
    missing = [t for t in (IM_START, IM_END) if len(tok.encode(t, add_special_tokens=False)) != 1]
    if missing:
        added = tok.add_special_tokens({"additional_special_tokens": missing})
    if tok.pad_token is None:
        tok.pad_token = IM_END
    return added


def encode_example(tok, messages, max_len):
    ids, labels = [], []
    for text, learn in training_segments(messages):
        piece = tok.encode(text, add_special_tokens=False)
        ids += piece
        labels += piece if learn else [-100] * len(piece)
    if tok.bos_token_id is not None and getattr(tok, "add_bos_token", False):
        ids, labels = [tok.bos_token_id] + ids, [-100] + labels
    if len(ids) > max_len:
        return None  # kesmek yerine atla: yarım kalmış bir araç çağrısı öğretmek istemeyiz
    return {"input_ids": ids, "labels": labels}


def load_rows(path, limit=None, seed=42):
    rows = [json.loads(line) for line in open(path, encoding="utf-8")]
    random.Random(seed).shuffle(rows)
    return rows[:limit] if limit else rows


class ListDataset:
    def __init__(self, items):
        self.items = items

    def __len__(self):
        return len(self.items)

    def __getitem__(self, i):
        return self.items[i]


def make_collator(pad_id):
    import torch

    def collate(batch):
        n = max(len(b["input_ids"]) for b in batch)
        ids = torch.full((len(batch), n), pad_id, dtype=torch.long)
        lab = torch.full((len(batch), n), -100, dtype=torch.long)
        att = torch.zeros((len(batch), n), dtype=torch.long)
        for i, b in enumerate(batch):
            k = len(b["input_ids"])
            ids[i, :k] = torch.tensor(b["input_ids"])
            lab[i, :k] = torch.tensor(b["labels"])
            att[i, :k] = 1
        return {"input_ids": ids, "labels": lab, "attention_mask": att}

    return collate


def gpu_name():
    import torch

    return torch.cuda.get_device_name(0) if torch.cuda.is_available() else "cpu"


def cu_rate(name: str) -> float | None:
    for k, v in sorted(CU_PER_HOUR.items(), key=lambda kv: -len(kv[0])):
        if k in name:
            return v
    return None


# ---------------------------------------------------------------------------
# Eğitim
# ---------------------------------------------------------------------------

def load_model(cfg: TrainConfig, tok_added: int, tok_len: int):
    import torch
    from transformers import AutoModelForCausalLM, BitsAndBytesConfig

    kw = {"device_map": "auto", "token": cfg.hf_token}
    if cfg.load_in_4bit:
        kw["quantization_config"] = BitsAndBytesConfig(
            load_in_4bit=True, bnb_4bit_quant_type="nf4", bnb_4bit_use_double_quant=True,
            bnb_4bit_compute_dtype=torch.bfloat16)
    try:
        model = AutoModelForCausalLM.from_pretrained(cfg.model_id, dtype=torch.bfloat16, **kw)
    except TypeError:  # eski transformers sürümleri
        model = AutoModelForCausalLM.from_pretrained(cfg.model_id, torch_dtype=torch.bfloat16, **kw)
    if tok_added:
        model.resize_token_embeddings(tok_len)
    model.config.use_cache = False
    return model


class ThroughputCallback:
    """Saniyedeki token sayısını ölçer ve toplam süre / compute unit tahmini yazar."""

    def __init__(self, tokens_per_step: float, total_steps: int, gpu: str):
        self.tps, self.total, self.gpu = tokens_per_step, total_steps, gpu
        self.t0, self.reported = None, False
        # Kısa denemede (ör. 12 adım) de ölçüm çıksın: başlangıç ve bitiş adımını koşu boyuna göre seç
        self.start = 2 if total_steps < 30 else 5
        self.end = min(25, total_steps)

    def __call__(self):
        from transformers import TrainerCallback

        outer = self

        class _CB(TrainerCallback):
            def on_step_begin(self, args, state, control, **kw):
                if state.global_step == outer.start:
                    outer.t0 = time.time()

            def on_step_end(self, args, state, control, **kw):
                if outer.t0 and not outer.reported and state.global_step == outer.end:
                    sec_per_step = (time.time() - outer.t0) / max(1, outer.end - outer.start)
                    hours = sec_per_step * outer.total / 3600
                    rate = cu_rate(outer.gpu)
                    msg = (f"[ölçüm] {outer.tps / sec_per_step:,.0f} token/sn, adım başına {sec_per_step:.1f} sn, "
                           f"toplam ~{hours:.1f} saat")
                    if rate:
                        msg += f", ~{hours * rate:.0f} compute unit ({outer.gpu}, ~{rate} CU/saat)"
                    print(msg, flush=True)
                    outer.reported = True

        return _CB()


def run(cfg: TrainConfig):
    import torch
    from peft import LoraConfig, get_peft_model, prepare_model_for_kbit_training
    from transformers import AutoTokenizer, Trainer, TrainingArguments, set_seed

    set_seed(cfg.seed)
    os.makedirs(cfg.out, exist_ok=True)
    tok = AutoTokenizer.from_pretrained(cfg.model_id, token=cfg.hf_token)
    added = prepare_tokenizer(tok)
    if added:
        print(f"[uyarı] Tokenizer'a {added} ChatML belirteci eklendi; embedding ve lm_head de eğitilecek. "
              "Bu durumda vLLM'de ayrık LoRA yerine birleştirilmiş model kullanın (ADR 0005).")

    rows = load_rows(cfg.data, cfg.max_examples, cfg.seed)
    enc, skipped = [], 0
    for r in rows:
        e = encode_example(tok, r["messages"], cfg.max_len)
        if e is None:
            skipped += 1
        else:
            enc.append(e)
    n_eval = max(20, int(len(enc) * cfg.eval_frac))
    train, evals = enc[n_eval:], enc[:n_eval]
    lens = sorted(len(e["input_ids"]) for e in enc)
    stats = {"examples": len(enc), "skipped_too_long": skipped, "train": len(train), "eval": len(evals),
             "tokens_total": sum(lens), "len_p50": lens[len(lens) // 2], "len_p95": lens[int(len(lens) * 0.95)],
             "learned_token_ratio": sum(sum(1 for x in e["labels"] if x != -100) for e in enc) / max(1, sum(lens))}
    print(json.dumps(stats, indent=1))

    model = load_model(cfg, added, len(tok))
    if cfg.load_in_4bit:
        model = prepare_model_for_kbit_training(model, use_gradient_checkpointing=True)
    lora = LoraConfig(r=cfg.lora_r, lora_alpha=cfg.lora_alpha, lora_dropout=cfg.lora_dropout,
                      target_modules=cfg.target_modules, task_type="CAUSAL_LM",
                      modules_to_save=["embed_tokens", "lm_head"] if added else None)
    model = get_peft_model(model, lora)
    model.print_trainable_parameters()

    eff_batch = cfg.per_device_batch * cfg.grad_accum
    total_steps = math.ceil(len(train) / eff_batch * cfg.epochs)
    arg_kwargs = dict(
        output_dir=cfg.out, num_train_epochs=cfg.epochs, per_device_train_batch_size=cfg.per_device_batch,
        per_device_eval_batch_size=cfg.per_device_batch, gradient_accumulation_steps=cfg.grad_accum,
        learning_rate=cfg.lr, lr_scheduler_type="cosine", warmup_steps=max(1, int(total_steps * cfg.warmup_frac)),
        logging_steps=10, eval_strategy="steps", eval_steps=cfg.save_steps, save_strategy="steps",
        save_steps=cfg.save_steps, save_total_limit=3, bf16=True, gradient_checkpointing=True,
        gradient_checkpointing_kwargs={"use_reentrant": False}, optim="paged_adamw_8bit",
        group_by_length=True, report_to="none", seed=cfg.seed, dataloader_num_workers=2,
    )
    # transformers sürümleri arasında bazı ayarlar kalkıyor (ör. v5'te group_by_length):
    # bu sürümün tanımadıklarını atlayıp ekrana yaz, eğitim yine de başlasın.
    known = set(inspect.signature(TrainingArguments.__init__).parameters)
    dropped = sorted(k for k in arg_kwargs if k not in known)
    if dropped:
        print(f"[uyarı] Bu transformers sürümünde olmayan ayarlar atlandı: {', '.join(dropped)}")
    args = TrainingArguments(**{k: v for k, v in arg_kwargs.items() if k in known})
    tokens_per_step = stats["tokens_total"] / len(enc) * eff_batch
    trainer = Trainer(model=model, args=args, train_dataset=ListDataset(train), eval_dataset=ListDataset(evals),
                      data_collator=make_collator(tok.pad_token_id),
                      callbacks=[ThroughputCallback(tokens_per_step, total_steps, gpu_name())()])
    # Colab bağlantısı koparsa: aynı out klasörüyle yeniden çalıştırınca son checkpoint'ten devam eder
    resume = bool(glob.glob(os.path.join(cfg.out, "checkpoint-*")))
    if resume:
        print(f"[bilgi] {cfg.out} içinde checkpoint var, kaldığı yerden devam ediliyor. "
              "Sıfırdan başlamak için --out ile yeni bir klasör ver.", flush=True)
    t0 = time.time()
    trainer.train(resume_from_checkpoint=resume or None)
    hours = (time.time() - t0) / 3600

    final = os.path.join(cfg.out, "adapter")
    model.save_pretrained(final)
    tok.save_pretrained(final)
    card = {"config": dataclasses.asdict(cfg) | {"hf_token": None}, "data_stats": stats, "gpu": gpu_name(),
            "train_hours": round(hours, 2), "est_compute_units": round(hours * (cu_rate(gpu_name()) or 0), 1),
            "final_eval": trainer.evaluate(), "torch": torch.__version__}
    with open(os.path.join(cfg.out, "run_card.json"), "w", encoding="utf-8") as f:
        json.dump(card, f, ensure_ascii=False, indent=1, default=str)
    print(f"Adaptör kaydedildi: {final}")
    return final


def main():
    ap = argparse.ArgumentParser()
    for f in dataclasses.fields(TrainConfig):
        if f.name == "target_modules":
            continue
        t = f.type if isinstance(f.type, type) else str
        if f.type in ("bool", bool):
            ap.add_argument(f"--{f.name.replace('_', '-')}", type=lambda x: x.lower() in ("1", "true", "yes"))
        elif "int" in str(f.type):
            ap.add_argument(f"--{f.name.replace('_', '-')}", type=int)
        elif "float" in str(f.type):
            ap.add_argument(f"--{f.name.replace('_', '-')}", type=float)
        else:
            ap.add_argument(f"--{f.name.replace('_', '-')}", type=t if t is not str else str)
    a = vars(ap.parse_args())
    cfg = TrainConfig(**{k: v for k, v in a.items() if v is not None})
    cfg.hf_token = cfg.hf_token or os.environ.get("HF_TOKEN")
    run(cfg)


if __name__ == "__main__":
    main()
