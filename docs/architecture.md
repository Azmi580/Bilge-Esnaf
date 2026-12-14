# Mimari (kısa)

```
WhatsApp Cloud API ──POST /webhook/whatsapp──► api (FastAPI)
                                                │ imza (HMAC-SHA256) + ayrıştırma
                                                ▼
                                        inbound_queue (Postgres)
                                                │ FOR UPDATE SKIP LOCKED
                                                ▼
                                        worker ── MessagePipeline
                                                │  tekilleştir → (ses→ASR) → normalleştir
                                                │  kart + son 20 tur → ChatML prompt
                                                │  LLM tek eylem ⇄ araçlar (≤4 adım)
                                                │  doğrulayıcı → (yeniden üret | devret)
                                                ▼
                         messages + bookings + handoffs + outbox (aynı işlem, RLS)
                                                │
                                                ▼
                                   outbox dağıtıcı ──► WhatsApp (httpx)
```

## Katmanlar
| Klasör | İçerik |
|---|---|
| `domain/` | `ShopCard`, `Tenant`, `Booking`, `Message`, para yardımcıları, hatalar |
| `application/` | `pipeline.py` (use case), `booking.py`, `handoff.py`, `worker.py`, `prompting.py` |
| `ports/` | `Channel`, `LLM`, `ASR`, `Clock`, depolar + `UnitOfWork`, kuyruk/outbox |
| `adapters/` | `whatsapp/`, `llm_openai.py`, `llm_fake.py`, `asr.py`, `postgres/`, `memory.py`, `console.py` |
| `tools/` | `schemas.py` (sözleşme), `executor.py` (beş aracın uygulaması) |
| `guardrails/` | normalleştirici, PII maskeleme, doğrulayıcı |
| `entrypoints/` | `api.py`, `worker.py`, `cli.py`, `bootstrap.py` |

## Önemli kararlar
ADR'ler: [docs/adr](adr/). Özet: altıgen mimari (0001), Postgres kuyruğu + outbox (0002),
olgular araçlarda (0003), tek JSON eylem + guided decoding (0004), vLLM (0005), RLS (0006),
Bilge-9B-base + QLoRA (0007).

## Bilinen sınırlar / TODO
- Tek koltuk varsayımı: randevular kiracı başına çakışamaz (`EXCLUDE USING gist`). Çok
  koltuklu dükkan için `resource_id` (usta/koltuk) eklenecek.
- Randevu iptali/erteleme aracı yok; şimdilik devretme ile işletme sahibine gider.
- İşletme sahibine bildirim serbest metin; 24 saat penceresi dışında WhatsApp şablon mesajı gerekir.
- Devredilen sohbette bot cevap vermeye devam eder; "insan devraldı" kipi eklenecek.
- LLM çağrıları kiracı işlemi içinde yapılır (basitlik); yük artarsa işlem bölünür.
