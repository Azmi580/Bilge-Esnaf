# ADR 0003: Olgular asla model ağırlıklarında değil (araçlar + doğrulayıcı)

- Durum: Kabul edildi
- Tarih: 2026-12-14

## Bağlam
Fiyat, boş saat ve IBAN değişkendir ve yanlışı müşteriye zarar verir. İnce ayarlı bir model
bile sayı uydurabilir.

## Karar
- Fiyat (`get_price`), boş saat (`check_slots`), IBAN (`get_iban`) yalnızca araçlarla gelir.
  Dükkan kartında fiyat bulunmaz.
- Her cevap gönderilmeden önce `guardrails/validator.py` ile denetlenir: tutar, IBAN, tarih,
  saat ve çıplak sayılar bağlamda (araç sonuçları, kart, müşteri mesajı) geçmiş olmalı.
- İhlalde bir kez yeniden üretilir; yine ihlal varsa `handoff` + sabit güvenli cevap.
- Model "bilmediğini devretmeyi" öğrenir; bilgi ezberlemez.

## Sonuçlar
- Fiyat değişince model yeniden eğitilmez.
- Doğrulayıcı tutucudur: bazı doğru cevaplar devre düşebilir (değerlendirme metriği izlenir).
