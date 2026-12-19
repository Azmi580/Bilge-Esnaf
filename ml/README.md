# ml/ — Bilge-9B-base'i esnaf asistanı olarak eğitmek

Bu klasör modeli eğitmek için gereken her şeyi içerir. Uygulama kodu (`src/esnaf`) ile
**aynı** istem (prompt) biçimini, araç şemasını ve doğrulayıcıyı kullanır; eğitimde
gördüğü ile canlıda gördüğü metin birebir aynıdır.

| Dosya | Ne yapar |
|---|---|
| `data/build_dataset.py` | Berber/kuaför müşteri diyaloglarını sentetik üretir; her altın cevabı doğrulayıcıdan geçirir |
| `data/mix.py` | Karışımın ~%15'ini genel Türkçe soru-cevap (Aya) yapar |
| `train/train_qlora.py` | QLoRA eğitimi (4 bit taban + LoRA adaptörleri), kaldığı yerden devam, CU ölçümü |
| `notebooks/bilge_esnaf_qlora.ipynb` | Colab'da baştan sona: veri → önce ölçüm → eğitim → sonra ölçüm → sohbet |
| `notebooks/esnaf_demo_colab.ipynb` | Colab'da demo: adaptörü birleştir → vLLM (JSON zorlamalı) → uygulama ile metin sohbeti, araç adımları ve randevular görünür |
| `export/merge_lora.py` | Adaptörü taban modele birleştirir (vLLM için) |
| `serve/README.md` | Ubuntu 22.04 + vLLM ile sunma |

## Colab'da çalıştırma (senin adımların)

1. **Lisans ve erişim:** Hugging Face'te `BILGEM-AI/Bilge-9B-base` sayfasından erişim iste;
   Bilge Topluluk Lisansı'nı ve Kabul Edilebilir Kullanım Politikası'nı okuyup kabul et.
   (Hesap açmak ve lisansı kabul etmek senin adımın.)
2. **Token:** HF > Settings > Access Tokens'tan `read` token oluştur; Colab'da 🔑 Secrets
   paneline `HF_TOKEN` adıyla ekle.
3. **Drive:** Drive'da `Bilge-Esnaf` adlı bir klasör aç (boş olabilir). Notebook projeyi
   GitHub'dan oraya kendisi indirir; çıktılar `MyDrive/Bilge-Esnaf/runs/` altına yazılır.
4. Colab'da File > Open notebook > GitHub sekmesinden `Azmi580/Bilge-Esnaf` reposundaki notebook'u aç, çalışma zamanı **L4** (ya da A100) seç, hücreleri sırayla çalıştır.

## Compute unit (CU) tahmini

Google resmi tablo yayımlamıyor; aşağıdakiler kullanıcıların Kasım-Aralık 2026 ölçümleri.
Kesin değeri Colab'ın "Kaynaklar" panelinden gör; eğitim betiği 25. adımda kendi ölçümünü yazar.

| GPU | Bellek | ~CU/saat | 1 eğitim koşusu (~8k örnek × 2 epoch) |
|---|---|---|---|
| T4 | 16 GB | ~1.2 | önerilmez (çok yavaş, bellek sınırda) |
| L4 | 24 GB | ~1.6 | ~6 saat ≈ ~10 CU |
| A100 40GB | 40 GB | ~5.4 | ~2 saat ≈ ~10-11 CU |

Bu süreler kaba tahmindir (L4'te ~750, A100'de ~2.500 token/sn varsayımı, ~17M eğitim
tokenı). Önce/sonra değerlendirmeleri koşu başına birkaç CU daha tutar. 200 CU'luk bütçe,
2-3 eğitim denemesi + ölçümler için fazlasıyla yeter.

## Veri ve lisanslar

| Kaynak | Lisans | Nasıl kullanıldı |
|---|---|---|
| Kendi sentetik üreticimiz (`build_dataset.py`) | projenin lisansı | Ana veri: fiyat, randevu, pazarlık, şikayet, konu dışı… |
| [CohereLabs/aya_dataset](https://huggingface.co/datasets/CohereLabs/aya_dataset) (Türkçe satırlar) | Apache-2.0 | Genel Türkçe (~%15), insanlar tarafından yazılmış |

Kullanılmayanlar ve nedeni: Hepsiburada/Trendyol yorumlarından kazınmış setler (CC BY-SA,
kazıma kaynaklı; yorum yanıtlama ikinci faz), ticari modellerden damıtılmış setler
(kullanım koşulları belirsiz), kaynağı belirtilmemiş küçük müşteri destek setleri.

## Model ve lisans notları

- Taban model: **Bilge-9B-base** (TÜBİTAK BİLGEM, ~9B parametre, Qwen3 mimarisi, sıfırdan
  Türkçe ağırlıklı eğitilmiş). Şu an indirilebilen tek Bilge dil modeli bu.
- Lisans `bilge-community-1.0`: türev model eğitmeye ve ticari kullanıma izin verir;
  **dağıtırsan** model kartına/belgelere "Built with Bilge" ibaresi ve
  https://bilge.gov.tr/license bağlantısı konmalı. Türev modelin adı "Bilge" ile
  başlayamaz (ör. `esnaf-asistani-9b-lora` uygun; `Bilge-Esnaf` uygun değil).
  TÜBİTAK onayı ima edilmemeli.
- Taban modelin sohbet şablonu yok; ChatML (`<|im_start|>`, `<|im_end|>`) kullanıyoruz.
  Bu belirteçlerin tokenizer'da tek token olup olmadığını eğitim betiği kontrol eder.

## Eğitim tasarımı (kısaca)

- **Her asistan turu tek bir JSON eylemi:** `{"type":"reply","text":...}` ya da
  `{"type":"tool_call","name":...,"arguments":{...}}`. Canlıda vLLM'in guided decoding'i
  bu şemaya zorlar; model ne yazarsa yazsın bozuk JSON çıkamaz.
- **Bilgi ağırlıklarda değil, araçlarda:** fiyat karta bile yazılmaz, sadece `get_price`
  ile gelir. Model fiyat ezberlemez, "fiyat sorulunca aracı çağır" davranışını öğrenir.
- **Kayıp sadece asistan turlarından:** system/user/tool metinleri etiketlerde maskelenir.
- **Eğitim ve test ayrı dükkanlarda ve ayrı cümle şablonlarında:** ezber değil genelleme ölçülür.
- **Altın veride sıfır uydurma:** her cevap canlıdaki doğrulayıcıdan geçer.
