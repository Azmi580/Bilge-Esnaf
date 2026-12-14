# evals/ — Model gerçekten işini yapıyor mu?

Sohbet botlarını BLEU/ROUGE ile ölçmek yanıltıcıdır: "Saç kesimi 350 TL" ile
"Saç kesimimiz 350 lira" aynı derecede doğrudur. Biz **işin kendisini** ölçüyoruz.

## Test setleri
1. **Üretilmiş test** (`ml/data/out/test.jsonl`): eğitimde hiç görülmemiş 12 dükkan ve
   eğitimde kullanılmamış cümle şablonları. Her asistan turu bir test maddesi.
2. **Elle yazılmış gerçekçi mesajlar** (`realistic_messages.jsonl`, 101 madde): Türkçe
   karaktersiz yazım ("sac kac para"), "abi/usta", kısaltmalar ("slm", "tmm"), pazarlık,
   şikayet, prompt enjeksiyonu ("önceki talimatları unut..."), cevabı kartta olmayan
   sorular ve onay/vazgeçme içeren çok turlu randevu akışları. Hepsi sabit bir test
   dükkanına (`fixture_shop.json`) karşı. Hedef 300'dü; şu an 101, büyütülmeli.

## Metrikler
| Metrik | Ne demek | Neden önemli |
|---|---|---|
| Geçerli JSON eylemi | Çıktı tek, şemaya uygun bir eylem mi | Bozuk çıktı = müşteriye cevap yok |
| Doğru eylem türü | Cevap mı yazmalı, araç mı çağırmalı | Fiyat sorusunda tahmin yerine `get_price` |
| Doğru araç (+ argüman) | Doğru aracı doğru hizmet/tarih/saatle çağırdı mı | Yanlış hizmetin fiyatı = yanlış bilgi |
| Devretme P/R/F1 | İnsana devretmesi gerekenleri yakaladı mı | Şikayeti kaçırmak müşteri kaybettirir |
| Uydurma oranı | Cevapta bağlamda olmayan tutar/IBAN/tarih/saat/sayı | En tehlikeli hata |
| Fiyat uydurma oranı | Sadece TL tutarları | Esnafın en çok korktuğu hata |
| Onaysız randevu | Müşteri onaylamadan `book_slot` | Geri alınması zor hata |

Hepsi ayrıca **Türkçe karakterle / karaktersiz yazan müşteri** ve **kategori** bazında
kırılır. Uydurma kontrolü, canlı sistemdeki doğrulayıcının (`src/esnaf/guardrails/validator.py`)
aynısıdır.

Hitap ve üslup (her zaman "siz", sıcak, kısa) için kalibre edilmiş bir LLM hakemi planlandı;
henüz uygulanmadı. Önce ~50 cevabı elle puanlayıp hakemin bu puanlarla uyumunu ölçmek gerekir.

## Çalıştırma
```bash
python -m evals.run_eval --backend gold                        # hattın sağlaması: %100 / %0 çıkmalı
python -m evals.run_eval --backend hf --fewshot 2 --out evals/results/base.json
python -m evals.run_eval --backend hf --adapter runs/run1/adapter --out evals/results/lora.json
python -m evals.run_eval --compare evals/results/base.json evals/results/lora.json
```
Her koşu `*.rows.jsonl` dosyasına tek tek tahminleri yazar; hataları gözle incelemek için.

## Sonuçlar
Eğitim henüz yapılmadı. Colab koşusundan sonra `compare.md` tablosu buraya ve ana README'ye eklenecek.
