# ADR 0005: vLLM ile sunum

- Durum: Kabul edildi
- Tarih: 2026-12-14

## Bağlam
Hedef: Ubuntu 22.04, NVIDIA sürücü 550+, CUDA yalnızca konteyner içinde. OpenAI uyumlu API
ve şemalı üretim gerekli.

## Karar
- Geliştirme: `vllm/vllm-openai` imajı, taban model + birleştirilmemiş LoRA
  (`--enable-lora --lora-modules esnaf=...`). Yeni adaptör denemek yeniden birleştirme gerektirmez.
  bf16 9B için yaklaşık 24 GB VRAM gerekir.
- Üretim: LoRA taban modele birleştirilir ve AWQ 4-bit nicemlenir (ml/export); daha az VRAM,
  daha yüksek hız. Birleştirilmiş modelin değerlendirme skoru LoRA'lı sürümle karşılaştırılır.
- Uygulama `ESNAF_LLM_MODEL` ile hangi modele gideceğini seçer; kod değişmez.

## Sonuçlar ve riskler
- vLLM sürümü sabitlenmeli; `guided_json` parametresi yeni sürümlerde `structured_outputs` oldu.
- ChatML özel belirteçleri (`<|im_start|>`, `<|im_end|>`) taban sözlükte yoksa ve eğitimde
  eklenirse, birleştirilmemiş LoRA ile sunum çalışmayabilir; o durumda geliştirmede de
  birleştirilmiş model kullanılır (ml/ tarafında karar verilir).
