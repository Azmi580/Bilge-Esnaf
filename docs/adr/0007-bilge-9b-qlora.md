# ADR 0007: Bilge-9B-base + QLoRA ve Bilge lisans yükümlülükleri

- Durum: Kabul edildi
- Tarih: 2026-12-14

## Bağlam
Türkçe günlük dil ve WhatsApp yazımı (ASCII, kısaltma, yazım hatası) iyi anlaşılmalı;
veri yurt içinde, kendi sunucumuzda kalmalı. İndirilebilir açık ağırlıklı Türkçe odaklı model:
TÜBİTAK BİLGEM'in `BILGEM-AI/Bilge-9B-base` (Qwen3ForCausalLM mimarisi, erişim onaylı).

## Karar
- Taban model Bilge-9B-base; tek tüketici GPU'da QLoRA (4-bit taban + LoRA) ince ayarı.
  Eğitim ve değerlendirme ayrıntıları: `ml/README.md`, `evals/README.md`.
- Model yalnızca davranış öğrenir (eylem biçimi, araç seçimi, nezaket, devretme);
  olgular araçlardan gelir (ADR 0003).

## Lisans yükümlülükleri (bilge-community-1.0: Apache 2.0 + ek koşullar)
- Dağıtımda ya da herkese açık üründe "Built with Bilge" / "Bilge ile geliştirilmiştir" ibaresi
  ve https://www.bilge.gov.tr/license/ bağlantısı gösterilir (README'de var; ürün arayüzüne de eklenmeli).
- Türetilmiş model adları "Bilge" ile başlamaz (ör. adaptör adı `esnaf`).
- TÜBİTAK'ın onayı/desteği ima edilmez.
- Model ağırlıkları depoya konmaz; kullanıcı Hugging Face üzerinden erişim onayı alır.

## Sonuçlar
- Lisans metni değişebilir; yayından önce güncel metin yeniden okunur.
