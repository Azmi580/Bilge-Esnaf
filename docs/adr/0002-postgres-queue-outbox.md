# ADR 0002: Redis yerine Postgres kuyruğu + outbox

- Durum: Kabul edildi
- Tarih: 2026-12-14

## Bağlam
Meta webhook'a birkaç saniyede 200 dönülmezse aynı mesajı tekrar gönderir. LLM cevabı ise
saniyeler sürebilir. Giden mesaj ile veritabanı kaydı tutarlı olmalı (randevu yazıldı ama
mesaj gitmedi / mesaj gitti ama kayıt yok durumları olmamalı).

## Karar
- `inbound_queue`: webhook mesajı yazar ve 200 döner. Tekilleştirme `UNIQUE (channel, external_id)`.
- İşçi `SELECT ... FOR UPDATE SKIP LOCKED` ile iş kiralar (`visible_at` kira süresi). Aynı
  müşterinin mesajları sırayla işlenir (`ordering_key`).
- `outbox`: cevap, sohbet turları ve randevu ile AYNI işlemde yazılır; ayrı bir döngü kanala
  gönderir. Teslim "en az bir kez"dir.

## Sonuçlar
- Tek bağımlılık: Postgres 16. Yedekleme, izleme ve KVKK silme tek yerde.
- Saniyede yüzlerce mesaja kadar yeterli; daha fazlası için LISTEN/NOTIFY ya da harici kuyruk.
- Gönderimden sonra ve `mark_sent` öncesi çökme nadiren çift mesaj üretebilir.

## Değerlendirilen seçenekler
- Redis + RQ/Celery — ek servis, işlemsel tutarlılık yok.
- Webhook içinde senkron işlem — Meta zaman aşımı ve tekrar teslim riski.
