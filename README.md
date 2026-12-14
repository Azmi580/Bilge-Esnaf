# esnaf-asistani

Türk esnafı için WhatsApp müşteri asistanı. İlk dikey: **berber / kuaför randevusu**.
Müşteri "yarın 5te saç kesimi için yer var mı abi" yazar; asistan boş saatleri veritabanından
bulur, özetler, onay alır, randevuyu yazar, işletme sahibine haber verir. Fiyat, boş saat ve
IBAN gibi olgular **asla modelden gelmez**: araçlarla okunur, cevap gönderilmeden önce doğrulanır.

Model: TÜBİTAK BİLGEM'in açık ağırlıklı **Bilge-9B-base** modeli, QLoRA ile ince ayarlı,
vLLM ile kendi sunucumuzda çalışır.

> **Bilge ile geliştirilmiştir** — Built with Bilge. Lisans: https://www.bilge.gov.tr/license/
> Bu proje TÜBİTAK tarafından onaylanmış ya da desteklenmiş değildir.

## Mimari

```mermaid
flowchart LR
    WA[WhatsApp Cloud API] -->|webhook + X-Hub-Signature-256| API[FastAPI ingress]
    API -->|tekilleştir + kuyruğa yaz| Q[(Postgres<br/>inbound_queue)]
    Q -->|FOR UPDATE SKIP LOCKED| W[worker]
    subgraph Pipeline[MessagePipeline]
        N[normalize_incoming] --> P[ChatML prompt<br/>dükkan kartı + son turlar]
        P --> L[LLM: vLLM + Bilge-9B LoRA<br/>guided JSON, tek eylem]
        L -->|tool_call| T[araçlar: get_price, check_slots,<br/>book_slot, get_iban, handoff]
        T --> L
        L -->|reply| V[doğrulayıcı<br/>tutar/IBAN/tarih/saat]
        V -->|ihlal x2| H[handoff + güvenli cevap]
    end
    W --> Pipeline
    Pipeline -->|aynı işlem, RLS| DB[(Postgres<br/>messages, bookings, handoffs, outbox)]
    DB --> D[outbox dağıtıcı] --> WA
```

Ayrıntı: [docs/architecture.md](docs/architecture.md) · Kararlar: [docs/adr](docs/adr/)

| Katman | Görev |
|---|---|
| `src/esnaf/domain` | Dükkan kartı, kiracı, randevu, mesaj, para (TRY) |
| `src/esnaf/application` | Mesaj hattı, randevu ve devretme akışları, prompt biçimi |
| `src/esnaf/ports` | `Channel`, `LLM`, `ASR`, depolar, kuyruk arayüzleri |
| `src/esnaf/adapters` | WhatsApp, vLLM (OpenAI uyumlu), FakeLLM, Postgres (RLS), bellek içi, faster-whisper |
| `src/esnaf/tools` | Araç sözleşmesi ve uygulaması |
| `src/esnaf/guardrails` | Türkçe normalleştirme, PII maskeleme, doğrulayıcı |
| `src/esnaf/entrypoints` | `api`, `worker`, `cli` |

## Hızlı başlangıç (CPU demosu, GPU gerekmez)

Gerekenler: Docker + Docker Compose v2, [uv](https://docs.astral.sh/uv/), GNU make.

```bash
make setup && make up && make migrate && make seed && make chat
```

`make chat` sahte WhatsApp webhook gövdeleri üretir ve demo dükkan **Usta Berber Moda**
(Kadıköy) ile terminalden konuşmanızı sağlar. Bu kipte model yerine kural tabanlı `FakeLLM`
çalışır; amaç uçtan uca akışı (kuyruk, araçlar, doğrulayıcı, outbox, RLS) göstermektir.

```
siz> yarın saç kesimi için yer var mı
bot> 15 Aralık Salı için boş saatler: 09:00, 09:30, ... Hangi saat uygun? İsminizi de yazar mısınız?
siz> 17:00 olsun adım Ahmet
bot> Özet: Saç Kesimi, 15 Aralık Salı, saat 17:00, isim: Ahmet. Onaylıyor musunuz?
siz> evet
  [işletme sahibine bildirim] Yeni randevu: Ahmet, Saç Kesimi, 15 Aralık Salı 17:00 (350,00 TL)
bot> Randevunuz oluşturuldu: Saç Kesimi, 15 Aralık Salı, saat 17:00. Görüşmek üzere Ahmet!
```

Docker olmadan: `make setup && make chat-local` (bellek içi depo).

Testler: `make test` (birim + entegrasyon; Postgres yoksa entegrasyon testleri atlanır),
`make lint`.

## GPU ile çalıştırma (Ubuntu 22.04)

1. NVIDIA sürücü **550+** kurun (`sudo ubuntu-drivers install` ya da `nvidia-driver-550`).
   CUDA'yı ana makineye kurmayın; yalnızca konteyner içinde kullanılır.
2. Docker Engine ve [NVIDIA Container Toolkit](https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/latest/install-guide.html):
   ```bash
   sudo nvidia-ctk runtime configure --runtime=docker && sudo systemctl restart docker
   docker run --rm --gpus all ubuntu nvidia-smi   # GPU görünüyor mu?
   ```
3. Hugging Face'te `BILGEM-AI/Bilge-9B-base` sayfasında erişim koşullarını kabul edin, sonra:
   ```bash
   hf download BILGEM-AI/Bilge-9B-base --local-dir models/Bilge-9B-base
   ```
   LoRA adaptörünü (ml/ çıktısı) `models/lora/esnaf` altına koyun.
4. `.env` içinde `HF_TOKEN`, `ESNAF_WHATSAPP_*` değerlerini doldurun, sonra:
   ```bash
   make up-gpu && PROFILE=gpu make migrate seed chat
   ```
   bf16 + birleştirilmemiş LoRA ~24 GB VRAM ister; üretimde birleştirilmiş + AWQ 4-bit model
   önerilir ([ADR 0005](docs/adr/0005-vllm-serving.md)).
5. Açılışta başlatmak için: `deploy/systemd/esnaf.service` ve gecelik KVKK temizliği için
   `esnaf-purge.timer`.

WhatsApp'a bağlamak için webhook adresini (`https://alan-adiniz/webhook/whatsapp`) Meta
uygulamanızda tanımlayın; API'yi TLS'li bir ters vekilin (Caddy/Nginx) arkasında açın.

## Model

- Eğitim (QLoRA, veri üretimi, birleştirme/nicemleme): [ml/README.md](ml/README.md)
- Değerlendirme (araç seçimi, uydurma oranı, devretme doğruluğu): [evals/README.md](evals/README.md) — `make eval`
- Sözleşme: araçlar `src/esnaf/tools/schemas.py`, prompt biçimi `src/esnaf/application/prompting.py`;
  eğitim ve çalışma zamanı aynı kodu kullanır.

## KVKK

Veri kendi sunucunuzda kalır (WhatsApp/Meta istisnası dahil ayrıntılar), loglar maskelenir,
saklama süresi ve silme talebi komutları vardır: [docs/kvkk.md](docs/kvkk.md).
Bu belge hukuki görüş değildir.

## Lisans

Bu depodaki kod [Apache License 2.0](LICENSE) ile lisanslıdır (bkz. [NOTICE](NOTICE)).
Bilge-9B-base model ağırlıkları ve bunlardan türetilen adaptör/modeller ayrıca
bilge-community-1.0 lisansına tabidir (https://www.bilge.gov.tr/license/).

---

## English

**esnaf-asistani** is a WhatsApp customer assistant for Turkish small shops ("esnaf"),
starting with barber/hair-salon appointments. Facts such as prices, free slots and the IBAN
never come from model weights: the model calls tools, and every reply passes a
post-generation validator before it is sent; on repeated violations the conversation is
handed off to the shop owner.

- **Model:** TÜBİTAK BİLGEM's open-weight Bilge-9B-base, QLoRA fine-tuned, served with vLLM
  (OpenAI-compatible `/v1/completions`, raw ChatML prompt, guided JSON: one action per turn).
- **Architecture:** hexagonal (ports & adapters), two processes (`api`, `worker`), Postgres 16
  as the only dependency: queue with `FOR UPDATE SKIP LOCKED`, transactional outbox,
  multi-tenancy with Row-Level Security (`FORCE ROW LEVEL SECURITY`, non-superuser app role).
- **Quickstart (CPU, no GPU):** `make setup && make up && make migrate && make seed && make chat`
  — uses a rule-based FakeLLM to demonstrate the full pipeline. Without Docker: `make chat-local`.
- **GPU (Ubuntu 22.04, NVIDIA driver 550+, CUDA only in containers):** `make up-gpu` (see above).
- **Model training/evaluation:** [ml/README.md](ml/README.md), [evals/README.md](evals/README.md).
- **Privacy (KVKK):** [docs/kvkk.md](docs/kvkk.md). **Decisions:** [docs/adr](docs/adr/).

**Built with Bilge** (Bilge ile geliştirilmiştir) — license: https://www.bilge.gov.tr/license/.
This project is not endorsed by TÜBİTAK. Code in this repository is licensed under [Apache-2.0](LICENSE); Bilge model weights and derived adapters/models are under bilge-community-1.0.
