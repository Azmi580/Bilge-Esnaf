# KVKK mühendislik notları

> Bu belge hukuki görüş değildir; mühendislik tarafında aldığımız önlemleri ve açık
> konuları listeler. Yayına almadan önce bir KVKK danışmanıyla gözden geçirin.

## Hangi kişisel veriler işleniyor?
| Veri | Nerede | Neden |
|---|---|---|
| WhatsApp numarası (`wa_id`) | `customers`, `inbound_queue`, `outbox` | Cevap göndermek, sohbeti sürdürmek |
| Müşteri adı | `customers`, `bookings` | Randevu |
| Mesaj metinleri | `messages`, `inbound_queue`, `outbox` | Sohbet bağlamı, hata ayıklama |
| Randevu (hizmet, saat) | `bookings` | Hizmetin kendisi |
| Sesli mesaj | Kaydedilmez; yalnızca bellekte metne çevrilir | Erişilebilirlik |

## Veri nerede duruyor?
- Model, veritabanı ve uygulama kendi sunucumuzda (self-hosted), Türkiye'deki bir makinede
  çalışacak şekilde tasarlandı. LLM çağrısı yurt dışına gitmez (vLLM yerel).
- **İstisna:** WhatsApp Cloud API kullanıldığı için mesajlar Meta altyapısından geçer. Meta,
  işletme açısından veri işleyen konumundadır; yurt dışına aktarım ve aydınlatma metni bu açıdan
  ayrıca değerlendirilmelidir (Meta'nın WhatsApp Business koşulları, KVKK md. 9).

## Önlemler
- **Maskeleme:** Loglara giden metin `guardrails/pii.mask_pii` ile maskelenir (telefon, e-posta,
  IBAN, geçerli T.C. kimlik no, Luhn geçerli kart no).
- **Kiracı yalıtımı:** Postgres RLS (ADR 0006); bir dükkan diğerinin verisini göremez.
- **Saklama süresi:** `esnaf purge` (systemd zamanlayıcısı `deploy/systemd/esnaf-purge.timer`):
  - `messages`: varsayılan 180 gün
  - `inbound_queue` (bitmiş), `outbox` (gönderilmiş/başarısız): 7 gün
  - Süreler işletme sözleşmesine göre ayarlanmalı.
- **Silme talebi:** `esnaf forget <tenant_id> <wa_id>` müşterinin o işletmedeki kaydını,
  sohbetlerini, mesajlarını, randevularını ve kuyruk/outbox satırlarını siler.
- **Veri minimizasyonu:** Model eğitim verisi sentetiktir; gerçek konuşmalar eğitim için
  kullanılacaksa önce açık rıza ve anonimleştirme gerekir (ml/ tarafında ayrıca belgelenir).
- **Sırlar:** `.env` depoya girmez; demo IBAN gerçek değildir.

## Açık konular
- Aydınlatma metni: ilk mesajda kısa bilgilendirme + bağlantı gösterilmeli (TODO).
- Yedeklerde saklama süresi ve silme talebinin yedeklere etkisi.
- Erişim kayıtları (kim hangi sohbeti okudu) — işletme paneli geldiğinde.
- VERBİS kaydı gerekip gerekmediği işletme ölçeğine göre değerlendirilmeli.
