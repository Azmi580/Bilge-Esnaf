# ADR 0004: Her turda tek JSON eylem, şemaya zorlanmış üretim

- Durum: Kabul edildi
- Tarih: 2026-12-14

## Bağlam
Taban model (Bilge-9B-base) sohbet ya da araç çağırma biçimi bilmez. Serbest metin içinden
araç çağrısı ayıklamak kırılgandır.

## Karar
- Asistan turu tam olarak bir eylemdir: `{"type":"reply","text":...}` ya da
  `{"type":"tool_call","name":...,"arguments":{...}}` (`tools/schemas.py`).
- Prompt biçimi ChatML; eğitim ve çalışma zamanı aynı `application/prompting.py` kodunu kullanır.
- vLLM `/v1/completions` çağrısında `guided_json = action_json_schema()` ve `stop=["<|im_end|>"]`.
  Yeni vLLM sürümleri için `structured_outputs` kipi ayarla seçilebilir.
- `parse_action` yine de doğrular (savunma derinliği); araç döngüsü en çok 4 adımdır.

## Sonuçlar
- Geçersiz JSON pratikte sıfır; eğitim verisi de aynı şemaya uyar.
- Şemadaki değişiklik (araç adı/parametre) yeniden eğitim gerektirir.
