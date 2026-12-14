# Mülakat notları: bu projeyi sade Türkçeyle anlatmak

## Tek cümlede
"TÜBİTAK'ın açık ağırlıklı Türkçe modeli Bilge-9B'yi, berber ve kuaförlerin WhatsApp'tan
gelen müşteri mesajlarını cevaplayan bir asistana dönüştürdüm; fiyatı, boş saati ve IBAN'ı
asla uydurmaması için bilgiyi modele ezberletmek yerine araçlardan çektirdim ve bunu
ölçülebilir metriklerle gösterdim."

## Sık gelecek sorular

**Neden sıfırdan model değil de ince ayar?** 9B'lik bir modeli sıfırdan eğitmek milyonlarca
dolar. Bilge Türkçeyi zaten biliyor; ona sadece "bu işi nasıl yapacağını" öğretiyoruz.

**QLoRA nedir?** Modeli 4 bit'e sıkıştırıp donduruyoruz (Q = quantization). Her katmana
küçük iki matris (LoRA adaptörü) ekleyip sadece onları eğitiyoruz. 9 milyar parametrenin
yaklaşık %0.5'i eğitiliyor; 24 GB'lık tek bir GPU yetiyor.

**Neden fiyatları modele öğretmedin?** Fiyat değişir, dükkandan dükkana farklıdır. Modele
ezberletilen fiyat eskir ve model "kendinden emin" yanlış söyler. Bunun yerine model
`get_price` aracını çağırmayı öğreniyor; fiyat veritabanından geliyor. Buna "bilgi
ağırlıklarda değil, araçlarda" diyorum.

**Model yine de uydurursa?** Üç katman var: (1) çıktı JSON şemasına zorlanıyor (guided
decoding), (2) cevaptaki her tutar/tarih/saat/IBAN, konuşmada gerçekten geçen değerlerle
karşılaştırılıyor; eşleşmeyen varsa cevap yeniden üretiliyor, yine olmazsa esnafa
devrediliyor, (3) model indirim veremez; randevu sadece müşteri özeti onaylarsa yazılır.

**Veriyi nereden buldun?** Türkçe esnaf-müşteri diyaloğu içeren açık bir veri seti yok.
Kendi üreticimi yazdım: gerçekçi dükkan kartları, Türkçe karaktersiz yazım, "abi/usta"
hitabı, pazarlık, şikayet, prompt enjeksiyonu. Genel Türkçesini unutmasın diye %15 oranında
insan yazımı genel Türkçe veri (Aya, Apache-2.0) ekledim.

**Sentetik veriyle eğitince modelin sadece şablonları ezberlemediğini nasıl bildin?**
Test setindeki dükkanlar ve cümle şablonları eğitimde hiç yok. Ayrıca 101 elle yazılmış,
gerçek WhatsApp diline yakın mesajla ayrıca ölçüyorum.

**Nasıl ölçtün?** BLEU/ROUGE değil; doğru araç seçimi, doğru argüman, insana devretme
doğruluğu, uydurma oranı ve onaysız randevu oranı. Ham model ile eğitilmiş modeli aynı
testte karşılaştırıyorum.

**Sistem nasıl çalışıyor?** WhatsApp → webhook (imza doğrulama) → kuyruk (Postgres) →
worker → model (vLLM) → araçlar (fiyat, boş saat, randevu, IBAN, devretme) → doğrulayıcı →
WhatsApp. Her esnaf ayrı kiracı; Postgres satır düzeyi güvenlik (RLS) ile bir dükkan
diğerinin verisini göremez. Kişisel veriler (KVKK) maskelenir ve süreli silinir.

**Neden hexagonal (portlar ve adaptörler) mimari?** Model, WhatsApp, veritabanı birer
adaptör. Testte sahte model ve bellek içi veritabanı takıyorum; yarın WhatsApp yerine
Instagram ya da başka bir model gelirse çekirdek kod değişmiyor.

**Lisans?** Bilge Topluluk Lisansı türev modele izin veriyor; dağıtırken "Built with Bilge"
ibaresi ve lisans bağlantısı şart, türev modelin adı "Bilge" ile başlayamaz.

**Neyi farklı yapardın / sonraki adım?** Gerçek esnaflardan (izinli, anonimleştirilmiş)
mesaj toplayıp test setini büyütmek; DPO ile üslup iyileştirme; sesli mesaj (Whisper);
çok koltuklu dükkanlar için randevu modeli.
