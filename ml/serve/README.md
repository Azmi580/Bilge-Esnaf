# Sunma: Ubuntu 22.04 + vLLM

> Durum: bu adımlar henüz gerçek GPU'da denenmedi. İlk kurulumda doğrulayın ve çalışan
> vLLM sürümünü `.env` içinde `VLLM_IMAGE` ile sabitleyin.

## Gereksinimler
- NVIDIA sürücü 550+, `nvidia-container-toolkit`, Docker Compose.
- 24 GB+ VRAM (bf16 9B ~18 GB ağırlık + KV önbellek). 16 GB kartta AWQ/GPTQ 4 bit gerekir.
- Bilge-9B-base `transformers>=5` istiyor; vLLM imajınızın bu modeli (Qwen3 mimarisi,
  özel "bilge" pre-tokenizer) yükleyebildiğini ilk açılışta kontrol edin.

## Seçenek A: taban model + LoRA adaptörü (geliştirme)
```bash
# models/Bilge-9B-base  (HF'ten indirilmiş, erişim onaylı)
# models/lora/esnaf     (Colab çıktısı runs/run1/adapter)
make up-gpu
```
Compose, vLLM'i `--enable-lora --lora-modules esnaf=/models/lora/esnaf --max-lora-rank 64`
ile açar; uygulama `ESNAF_LLM_MODEL=esnaf` ile bu adaptörü çağırır.

**Dikkat:** Eğitimde tokenizer'a yeni token eklendiyse (eğitim betiği uyarı yazar) LoRA
yolu kullanılmamalı; Seçenek B'ye geçin.

## Seçenek B: birleştirilmiş model (üretim)
```bash
python ml/export/merge_lora.py --adapter runs/run1/adapter --out models/esnaf-asistani-9b-merged
# .env: VLLM_BASE_MODEL=/models/esnaf-asistani-9b-merged ve LoRA satırlarını kapatın
```
Daha küçük kart için birleştirilmiş modeli AWQ/GPTQ ile 4 bit'e çevirmek mümkündür
(ör. `llm-compressor`); bu adım projede henüz otomatikleştirilmedi ve kalite kaybı
`evals/` ile tekrar ölçülmelidir.

## JSON'a zorlama
Uygulama `/v1/completions` ucuna ham ChatML metni gönderir (taban modelin sohbet şablonu
yok). Çıktıyı JSON şemasına zorlamak için:
- eski vLLM: `guided_json` → `ESNAF_LLM_GUIDED_MODE=guided_json`
- yeni vLLM: `structured_outputs` → `ESNAF_LLM_GUIDED_MODE=structured_outputs` (varsayılan)

vLLM 0.35'te `guided_json` kaldırıldı ve **sessizce yok sayılıyor** (çıktı zorlanmaz). Colab demosu
(`ml/notebooks/esnaf_demo_colab.ipynb`) hangi alanın gerçekten çalıştığını açılışta sınar.

## Ölçüm
```bash
python -m evals.run_eval --backend openai --base-url http://localhost:8000/v1 --model esnaf \
    --guided structured_outputs --out evals/results/vllm.json
```
