# ADR 0001: Altıgen (ports & adapters) mimari

- Durum: Kabul edildi
- Tarih: 2026-12-14

## Bağlam
Kanal (WhatsApp, ileride Instagram/SMS), model sunucusu (vLLM, test için sahte model) ve
depolama (Postgres, testte bellek içi) değişebilir. Tek kişilik bir ekip için çok sayıda
servis işletmek pahalıdır.

## Karar
Tek Python paketi (`esnaf`), katmanlar:
`domain` (saf modeller) → `application` (hat, randevu ve devir akışları) → `ports`
(`typing.Protocol` arayüzleri) ← `adapters` (whatsapp, llm_openai, llm_fake, postgres, memory, asr).
Bağlantılar tek yerde kurulur: `entrypoints/bootstrap.py`. Çalışan süreçler yalnızca iki tane:
`api` (webhook) ve `worker`.

## Sonuçlar
- Uygulama katmanı veritabanı ve ağ olmadan test edilir (`adapters/memory.py`, `FakeLLM`).
- Yeni kanal = yeni adaptör; hat değişmez.
- Mikroservis yok; ölçek ihtiyacı doğarsa işçi sayısı artırılır.

## Değerlendirilen seçenekler
- LangChain/agent çerçevesi — tek eylemli, şemalı döngü için gereksiz bağımlılık ve belirsizlik.
- Mikroservisler — işletme yükü küçük ekibe göre fazla.
