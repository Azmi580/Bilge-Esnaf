# ADR 0006: Postgres RLS ile çok kiracılı yapı

- Durum: Kabul edildi
- Tarih: 2026-12-14

## Bağlam
Her dükkan bir kiracıdır. Bir dükkanın müşteri verisi başka dükkana asla görünmemeli;
uygulama kodundaki tek bir eksik `WHERE tenant_id` bunu bozmamalı.

## Karar
- Kiracı tablolarında `tenant_id` var; `ENABLE` + `FORCE ROW LEVEL SECURITY` ve
  `tenant_id = app_current_tenant()` politikası (`current_setting('app.tenant_id')`).
- Uygulama, süper kullanıcı olmayan ve `BYPASSRLS` yetkisi olmayan `esnaf_app` rolüyle bağlanır.
  Göçler sahip rolüyle çalışır.
- Her iş birimi işlem başında `set_config('app.tenant_id', ..., true)` (SET LOCAL) yapar;
  bağlantı havuzuna sızmaz.
- Altyapı tabloları (`channel_routes`, `inbound_queue`, `outbox`) RLS dışıdır: işçi kiracılar
  arası iş alır. Bu tablolarda mesaj metni durur; saklama süresi kısadır (docs/kvkk.md).

## Sonuçlar
- Entegrasyon testi: kiracı ayarlanmamış bağlantı hiçbir satır görmez; başka kiracıya yazma
  RLS hatası verir.
- Bakım işleri (saklama temizliği) RLS'i atlayabilen sahip rolüyle çalışır.
