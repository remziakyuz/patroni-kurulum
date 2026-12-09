# PATRONI HA KÜMESİ - VERİTABANI YÖNETİCİSİ EL KİTABI

[English](../en/DBA-HANDBOOK.md) | **Türkçe**

**Sürüm:** v2.6.1 (2026-12-09) | **Destek:** destek@akyuz.tech

**Kapsam:** PostgreSQL 18 | Patroni | HA Küme | Performans | Güvenlik | PG18 Yeni Özellikler | İç Mimari | Kapasite Planlama

---

## İçindekiler

1. [Ortam ve Bağlantı](#1-ortam-ve-bağlantı)
2. [PostgreSQL 18 Yeni Özellikler](#2-postgresql-18-yeni-özellikler)
3. [Küme Yönetimi (Patroni Gözünden)](#3-küme-yönetimi-patroni-gözünden)
4. [Replikasyon Yönetimi](#4-replikasyon-yönetimi)
5. [Veritabanı Nesneleri](#5-veritabanı-nesneleri)
6. [Performans ve Tuning](#6-performans-ve-tuning)
7. [Sorgu Optimizasyonu](#7-sorgu-optimizasyonu)
8. [Vacuum ve Autovacuum](#8-vacuum-ve-autovacuum)
9. [WAL ve Checkpoint](#9-wal-ve-checkpoint)
10. [Yedekleme ve Kurtarma](#10-yedekleme-ve-kurtarma)
11. [Kullanıcı ve Rol Yönetimi](#11-kullanıcı-ve-rol-yönetimi)
12. [pg_stat Görünümleri](#12-pg_stat-görünümleri)
13. [Uzantı Yönetimi](#13-uzantı-yönetimi)
14. [Büyük Tablo ve Şema Operasyonları](#14-büyük-tablo-ve-şema-operasyonları)
15. [pgBouncer ve Bağlantı Havuzu](#15-pgbouncer-ve-bağlantı-havuzu)
16. [Aksaklık Giderme](#16-aksaklık-giderme)
17. [pgbench ile Performans Testi](#17-pgbench-ile-performans-testi)
18. [Bakım Takvimi](#18-bakım-takvimi)
19. [SQL Şablonları Hızlı Başvuru](#19-sql-şablonları-hızlı-başvuru)
20. [PostgreSQL İç Mimarisi](#20-postgresql-iç-mimarisi)
21. [Bağlantı Yönetimi - İleri Seviye](#21-bağlantı-yönetimi---ileri-seviye)
22. [Row Level Security (RLS)](#22-row-level-security-rls)
23. [Büyük Versiyon Yükseltme](#23-büyük-versiyon-yükseltme-major-version-upgrade)
24. [Kapasite Planlama](#24-kapasite-planlama)
25. [I/O Tuning](#25-io-tuning)
26. [Yüksek Performanslı Cluster Tasarımı](#26-yüksek-performanslı-cluster-tasarımı)
27. [Prometheus ile İzleme](#27-prometheus-ile-izleme)
28. [Güvenlik (DBA Perspektifi)](#28-güvenlik-dba-perspektifi)
29. [pg_waldump ile WAL Analizi](#29-pg_waldump-ile-wal-analizi)
30. [Paralel Sorgu ve JIT - Detaylı](#30-paralel-sorgu-ve-jit---detaylı)
- [Ek A: Performans Tuning Hızlı Referans](#ek-a-performans-tuning-hızlı-referans-yaml)
- [Ek B: Tanılama Sorguları Hızlı Başvuru](#ek-b-tanılama-sorguları-hızlı-başvuru)

---

## 1. Ortam ve Bağlantı

### 1.1 Bağlantı Noktaları

| Bağlantı | Sunucu | Port | Açıklama |
|----------|------|------|----------|
| **Uygulama yazma** | 10.10.0.43 (VIP) | 6432 | PgBouncer üzerinden lider |
| **Uygulama okuma** | 10.10.0.43 (VIP) | 6433 | PgBouncer üzerinden replikalar |
| **DBA doğrudan** | 10.10.0.44 | 5432 | Patroni lider (patroni01) |
| **DBA doğrudan** | 10.10.0.45 | 5432 | Patroni (patroni02) |
| **DBA doğrudan** | 10.10.0.46 | 5432 | Patroni (patroni03) |

```bash
# Bağlantı örnekleri
psql -h 10.10.0.43 -p 6432 -U postgres -d mydb          # PgBouncer yazma
psql -h 10.10.0.43 -p 6433 -U readonly_user -d mydb     # PgBouncer okuma
psql -h 10.10.0.44 -p 5432 -U postgres -d mydb          # Doğrudan lider

# Yönetici takma adları (patroni düğümlerinde)
pg-primary    # Lidere psql
pg-replica    # Replikaya psql
```

### 1.2 Bağlantı Parametreleri (psql)

```bash
# .pgpass - parola sormadan erişim
echo "10.10.0.43:6432:*:postgres:SuParola" >> ~/.pgpass
chmod 0600 ~/.pgpass

# Bağlantı dizisi (connection string)
psql "host=10.10.0.43 port=6432 dbname=mydb user=appuser sslmode=prefer"

# pgBouncer transaction kipinin kısıtları:
# - SET, LISTEN, NOTIFY, PREPARE, COPY - session kipi gerektirir
# - hazırlanmış ifadeler (prepared statements): server_reset_query_always=1 ile dikkatli kullan
```

### 1.3 Temel Durum Sorguları

```sql
-- PG sürümü
SELECT version();

-- Hangi sunucu? (Lider mi replika mı?)
SELECT pg_is_in_recovery(),
       inet_server_addr(),
       current_timestamp;

-- Aktif bağlantılar
SELECT count(*), state, datname
FROM pg_stat_activity
GROUP BY state, datname
ORDER BY count DESC;

-- Küme başlangıç zamanı
SELECT pg_postmaster_start_time();
```

---

## 2. PostgreSQL 18 Yeni Özellikler

### 2.1 io_uring - Linux Async I/O

```sql
SHOW io_method;   -- io_uring | worker | sync
```

**io_uring** (proje varsayılanı - `pg_io_method: "io_uring"`; PostgreSQL varsayılanı `worker`; kernel 5.1+, RHEL 9 uyumlu):
- Geleneksel `pread/pwrite` sistem çağrılarının ek yükünü ortadan kaldırır
- Özellikle yoğun I/O iş yüklerinde iş hacminde (throughput) %20-40 artış
- `pg_stat_io` ile ölçülür

```sql
-- io_uring etkisini izle
SELECT backend_type, object, context,
       reads, writes, extends,
       read_time::bigint AS read_ms,
       write_time::bigint AS write_ms
FROM pg_stat_io
WHERE reads + writes > 0
ORDER BY reads + writes DESC
LIMIT 20;
```

Sorun yaşanırsa:
```sql
-- io_method oturumda geçici olarak değiştirilemez; yeniden başlatma gerektirir
-- Kalıcı: vars.yml içinde pg_io_method: "worker"
SHOW io_method;
```

### 2.2 WAL Sıkıştırma - lz4

```sql
SHOW wal_compression;   -- lz4 (varsayılan)
```

**lz4** avantajları:
- `pglz`'ye göre 3-5x hızlı sıkıştırma, 2x hızlı açma
- WAL trafiğini %20-60 azaltır (iş yüküne bağlı)
- CPU maliyeti düşük

```sql
-- WAL boyutu izleme (PG 18: pg_stat_wal'da wal_fpi_bytes sütunu YOKTUR;
-- FPI baskısı kayıt sayısı oranından izlenir)
SELECT wal_records, wal_fpi, wal_bytes,
       round(wal_fpi::numeric / NULLIF(wal_records, 0) * 100, 2) AS fpi_kayit_pct,
       stats_reset
FROM pg_stat_wal;

-- FPI (Full Page Image) oranı > %30 ise:
--   - checkpoint_completion_target artır
--   - wal_log_hints: on ise FPI oranı daha yüksek çıkar; bu beklenen bir durumdur
```

Sıkıştırma algoritmaları karşılaştırması:
| Algoritma | Hız | Oran | Önerilen Kullanım |
|-----------|-----|------|-------------------|
| `lz4` | Çok hızlı | İyi | Varsayılan, OLTP |
| `pglz` | Yavaş | Orta | Eski sistemler |
| `zstd` | Hızlı | En iyi | Büyük FPI, yavaş ağ |
| `off` | En hızlı | Yok | NVMe + yüksek bant genişliği |

### 2.3 summarize_wal - Artımlı Yedekleme

```sql
SHOW summarize_wal;  -- off (varsayılan)
```

`summarize_wal = on` iken PG 18, her WAL dosyası için özet üretir.
Bu özetler artımlı `pg_basebackup` için gereklidir.

> **UYARI:** `pg_basebackup --checkpoint=fast` - kaynak düğümde anında checkpoint tetikler ve veri dizinini okur (yoğun IO); etkisi ölçülmedi. `patroni-infra-kur.yml --tags patroni` - yapılandırmayı tüm patroni düğümlerine yeniden dağıtır; etkisi ölçülmedi. Canlı sistemde onaysız çalıştırmayın.

```bash
# Artımlı yedekleme için etkinleştir
# inventory/group_vars/all/vars.yml:
#   pg_summarize_wal: "on"
ansible-playbook playbooks/patroni-infra-kur.yml --tags patroni

# Artımlı yedek (manifest gerektirir)
pg_basebackup -h 10.10.0.45 -p 5432 -U replicator \
  --incremental=<manifest-dosyası> \
  -D /backup/pg-incr-$(date +%F) -Ft --checkpoint=fast
```

### 2.4 allow_alter_system

```sql
SHOW allow_alter_system;  -- off (proje değeri; PostgreSQL varsayılanı on)
```

`off` iken `ALTER SYSTEM SET ...` ve `ALTER SYSTEM RESET ...` komutları engellenir; bu proje `pg_allow_alter_system: "off"` ile kurar.
Patroni kümesinde `ALTER SYSTEM` yerine `patronictl edit-config` tercih edin.

> **UYARI:** `10-dcs-guncelle.yml -e dcs_apply=true` - RESTART gerektiren bir parametre farkı varsa küme üyelerini sırayla yeniden başlatır (sıralı yeniden başlatma; yeniden başlatılan üyedeki bağlantılar kopar). `pt-config-edit` - değişikliği DCS üzerinden tüm kümeye yayar. Önce deneme çalıştırmasının (dry-run) çıktısını okuyun. Canlı sistemde onaysız çalıştırmayın.

```bash
# ÖNERİLEN YOL (projede): parametreyi vars.yml/auto_tune'da değiştirip
# çalışan kümeye kontrollü uygula - fark tablosu, DCS yedeği,
# reload/RESTART işaretleme ve güvenli sıralı yeniden başlatma otomatiktir:
ansible-playbook playbooks/10-dcs-guncelle.yml                    # deneme çalıştırması (dry-run)
ansible-playbook playbooks/10-dcs-guncelle.yml -e dcs_apply=true  # uygula

# Tek seferlik/acil değişiklik için elle DCS düzenleme:
pt-config-edit

# ALTER SYSTEM ise sadece o düğümü etkiler - kümeyi bozabilir!
```

> **Neden playbook?** `patroni.yml` içindeki `bootstrap.dcs` yalnızca İLK
> kurulumda (bootstrap) DCS'e yazılır; sonradan yapılan vars.yml değişikliği,
> `01-patroni.yml` yeniden çalıştırılsa bile çalışan kümeye YANSIMAZ (fark
> edilmeden oluşan yapılandırma sapması). Ayrıca `max_connections` gibi
> controldata değerine bağlı parametreler DÜŞÜRÜLÜRKEN replikadaki bekleyen
> yeniden başlatma bayrağı, lider yeniden başlatılmadan temizlenemez -
> playbook'un sıralı yeniden başlatma betiği
> (`roles/patroni/files/patroni-rolling-restart.py`)
> bu durumda ÖNCE lideri yeniden başlatır
> (kaynak: patroni/postgresql/config.py `effective_configuration`).

**10-dcs-guncelle.yml akışı (veritabanı yöneticisi gözünden):**

1. İstenen durum, `auto_tune` rolüyle `01-patroni.yml` ile **birebir aynı**
   hesapla üretilir (aksi halde şablon vars.yml içindeki yedek değerlerle
   üretilir ve fark tablosu yanlış çıkar).
2. `patroni.yml` her düğümde güncel şablondan yeniden üretilir; değişiklik
   **SIGHUP ile yeniden yükleme (reload)** yoluyla kesintisiz uygulanır
   (yeniden başlatma ya da failover olmaz).
3. İstenen (`bootstrap.dcs`) ile mevcut (`patronictl show-config`)
   karşılaştırılır, fark tablosu yazdırılır. **Varsayılan kip deneme
   çalıştırmasıdır (dry-run)** - hiçbir şey değiştirilmez.
4. `-e dcs_apply=true` ile: küme sağlığı ön denetimi (tam 1 lider ve tüm
   üyeler running/streaming) yapılır, sonra mevcut DCS yapılandırması
   denetleyici makinede yedeklenir (`logs/dcs-yedek/`),
   `patronictl edit-config --apply` ile yama uygulanır, her değer DCS'ten
   geri okunarak doğrulanır ve RESTART gerektiren parametre varsa güvenli
   sıralı yeniden başlatma yapılır.

**Fark tablosunun okunması:**

```
postgresql.parameters.checkpoint_timeout      15min  ->  20min   [reload]
postgresql.parameters.max_connections           230  ->  200     [RESTART]
```

- `[reload]` / `[RESTART]` işareti elle tutulan bir listeden DEĞİL, çalışan
  kümedeki `pg_settings.context` sorgusundan gelir (`context = 'postmaster'` ise
  RESTART). PG sürümü değişse bile işaretleme doğru kalır.
- bool değerler on/off biçimine çevrilir ve sayılar ortak biçime getirilir: DCS'teki
  `wal_compression: true` ile bootstrap'taki `"on"` AYNI değerdir -
  sahte fark üretmez; `45` ile `45.0` eşit sayılır.
- **Boyut toleransı (`dcs_size_tolerance_pct`, varsayılan %1):** yalnız
  boyut türündeki (kB/MB/GB/TB) değerlerde, fark yüzdesi toleransın
  altındaysa hesaplama gürültüsü sayılır ve raporlanmaz. Neden gerekli:
  `auto_tune` değerleri Ansible'ın topladığı RAM ve disk bilgilerinden
  türetir; `MemTotal` sunucu yeniden başlatmaları arasında birkaç MB oynar
  (crashkernel ve çekirdek için ayrılan bellek) - tolerans olmadan
  2420MB ile 2421MB arası gibi anlamsız bir `shared_buffers` RESTART önerisi çıkar. int/bool
  değerler her zaman **birebir** kıyaslanır; `0` = tolerans kapalı.
  Gerçek ayar değişiklikleri (%1'den büyük) her zaman raporlanır.
- DCS'te olup şablonda olmayan (operatörün elle eklediği) anahtarlara
  DOKUNULMAZ; yalnız istenen anahtarlar değiştirilir.

**Playbook değişkenleri** (`playbooks/10-dcs-guncelle.yml`):

| Değişken | Varsayılan | Anlamı |
|----------|-----------|--------|
| `dcs_apply` | `false` | `true` ise farklar gerçekten uygulanır (aksi halde deneme çalıştırması) |
| `dcs_rolling_restart` | `true` | RESTART gerektiren parametreden sonra otomatik sıralı yeniden başlatma |
| `dcs_force` | `false` | Sağlıksız kümede bile devam (ÖNERİLMEZ) |
| `dcs_backup_dir` | `logs/dcs-yedek` | Uygulama öncesi DCS yapılandırma yedeği (geri alma için) |
| `dcs_size_tolerance_pct` | `1` | Boyut türündeki değerlerde hesaplama gürültüsü süzgeci (%) |

**`edit-config --apply` birleştirir (merge):** yalnız yamada verilen anahtarlar
değişir (kaynak: patroni `ctl.py` içinde `apply_yaml_file`, oradan `patch_config`).
`--replace` ise yapılandırmayı BÜTÜNÜYLE değiştirir - DCS'e elle eklenmiş her
şey silinir. Playbook bilinçli olarak `--apply` kullanır; elle müdahalede
de `--replace`'ten kaçının.

**Uygulandığının kanıtı:** uygulamadan sonra yamadaki her değer
`patronictl show-config` ile DCS'ten **geri okunarak** doğrulanır;
yansımayan değer görevi hatayla sonlandırır. Ayrıca `patroni-infra-kur.yml`
bu playbook'u 08-backup'tan sonra deneme çalıştırması (dry-run) olarak
içerir (etiket: `dcs`) -
sıfırdan kurulumda "Değişiklik yok" çıktısı kurulum tutarlılığının
KANITIDIR.

> **NOT:** Arşivlemeyi açma ya da kapatma bu playbook'un işi değildir -
> `08-backup.yml` kullanın (repo kapısı ve stanza akışı oradadır).

**Sıralı yeniden başlatmada sıra - önce lider kuralı:**

RESTART gerektiren değişiklikler ortak betikle uygulanır
(`roles/patroni/files/patroni-rolling-restart.py`; `08-backup.yml` ile
paylaşılır). Sıralama kuralı:

- Şu **controldata değerine bağlı 5 parametre** DÜŞÜRÜLÜRKEN **ÖNCE lider**
  yeniden başlatılır: `max_connections`, `max_prepared_transactions`,
  `max_locks_per_transaction`, `max_worker_processes`, `max_wal_senders`.
  Neden: Patroni (postgresql/config.py `effective_configuration`),
  replikada controldata değeri DCS değerinden büyükse eski yüksek değerle
  çalışmayı sürdürür ve "Pending restart" bayrağı koyar; bu bayrak, lider
  yeni (düşük) değerle yeniden başlatılıp WAL'daki `XLOG_PARAMETER_CHANGE`
  kaydı replikaya ulaşmadan, replikayı yeniden başlatmakla TEMİZLENEMEZ.
  (Laboratuvar kümesinde gözlenen davranış: lideri en sona bırakan döngü,
  `max_connections` 230'dan 200'e düşürülürken replikayı tekrar tekrar
  yeniden başlatır ve zaman aşımına uğrar.)
- **Artışta ve diğer tüm parametrelerde:** replikalar önce, lider EN SON
  (failover riskini küçültür).
- Güvenlik önlemleri: üye başına en fazla 2 yeniden başlatma (sonsuz
  döngüyü keser), her yeniden başlatmadan sonra üyeler running/streaming
  olana ve bayrak temizlenene kadar beklenir, başarısızlık sıfırdan farklı
  çıkış koduyla bildirilir.

**Elle `patronictl restart` yaparken de aynı sıraya uyun:**

> **UYARI:** `patronictl restart ... --force` - onay sormadan üyenin PostgreSQL'ini yeniden başlatır; o üyedeki tüm bağlantılar kopar, liderde yazma kesintisi olur. Canlı sistemde onaysız çalıştırmayın.

```bash
# Bekleyen yeniden başlatmayı ve nedenini gör ("Pending restart reason" sütunu):
patronictl -c /etc/patroni/patroni.yml list

# DÜŞÜŞ (örn. max_connections 230'dan 200'e): ÖNCE lider, sonra replikalar
patronictl -c /etc/patroni/patroni.yml restart pg-cluster <leader-üye> --pending --force
patronictl -c /etc/patroni/patroni.yml restart pg-cluster <replika-üye> --pending --force

# ARTIŞ / diğer parametreler: replikalar önce, lider EN SON
```

### 2.5 Geliştirilmiş pg_stat_io (PG 18)

```sql
-- Tüm I/O metrikleri
SELECT backend_type, object, context, reads, writes, extends,
       hits, evictions, reuses,
       read_time::bigint || 'ms' AS read_time,
       write_time::bigint || 'ms' AS write_time
FROM pg_stat_io
ORDER BY reads + writes DESC;

-- Tampon önbelleğinde bulunamama (cache miss) oranı
SELECT sum(reads)::float / nullif(sum(reads + hits), 0) AS cache_miss_ratio
FROM pg_stat_io WHERE context = 'normal';

-- Tablo seviyesi I/O
SELECT schemaname, relname,
       heap_blks_read, heap_blks_hit,
       round(heap_blks_hit::numeric * 100 /
             nullif(heap_blks_hit + heap_blks_read, 0), 2) AS hit_pct
FROM pg_statio_user_tables
ORDER BY heap_blks_read DESC
LIMIT 20;
```

### 2.6 Recovery Prefetch (PG 15+; bu projede `on`)

```sql
SHOW recovery_prefetch;  -- on (replikalarda)

-- Prefetch istatistikleri (replikada)
SELECT * FROM pg_stat_recovery_prefetch;
```

Yüksek `prefetch_skipped` varsa `wal_receiver_buffer_size` artırın.

---

## 3. Küme Yönetimi (Patroni Gözünden)

### 3.1 Küme Durumu

```bash
# Takma ad (patroni düğümlerinde)
pt-list

# Ayrıntılı JSON çıktısı
patronictl -c /etc/patroni/patroni.yml list --output=json

# REST API üzerinden (TLS varsayılan olarak etkin; takma ad: pt-api-health)
curl -s --cacert /etc/patroni/tls/ca.crt https://10.10.0.44:8008/patroni | python3 -m json.tool
# infra_ssl_tls: disable ise: curl -s http://10.10.0.44:8008/patroni
```

### 3.2 Patroni DCS Konfigürasyonu

```bash
pt-config-show        # Mevcut DCS yapılandırması
pt-config-edit   # DCS yapılandırmasını düzenle
```

PostgreSQL parametrelerini `pt-config-edit` ile değiştirin:

```yaml
bootstrap:
  dcs:
    postgresql:
      parameters:
        shared_buffers: "2GB"         # Yeniden başlatma gerektirir
        work_mem: "16MB"              # Yeniden yükleme yeterli
        wal_compression: "zstd"       # Yeniden yükleme yeterli
        io_method: "worker"           # io_uring ile sorun yaşanırsa
        checkpoint_timeout: "20min"   # Yeniden yükleme yeterli
        log_min_duration_statement: 500  # Yeniden yükleme yeterli
```

> **UYARI:** `patronictl restart pg-cluster --scheduled now` - üye belirtilmediğinde kümenin TÜM üyelerini yeniden başlatır; bağlantılar kopar, hizmet kesintisi olur. Canlı sistemde onaysız çalıştırmayın.

```bash
# Yeniden yükleme (yeniden başlatma gerektirmeyen parametreler)
pt-reload

# Yeniden başlatma (shared_buffers, max_connections vb.)
# Önce pt-list ile "Pending restart" olan düğümleri gör
patronictl -c /etc/patroni/patroni.yml restart pg-cluster --scheduled now
```

> **Kalıcı parametre değişikliği için önerilen yol `10-dcs-guncelle.yml`**
> (bkz. bölüm 2.4): fark tablosu, DCS yedeği ve güvenli sıralı yeniden
> başlatma otomatiktir. Elle yeniden başlatırken sıralama kuralına uyun:
> controldata değerine bağlı bir parametre (örn. `max_connections`)
> DÜŞÜRÜLÜYORSA önce lider, aksi halde önce replikalar ve en son lider
> yeniden başlatılır (ayrıntı: bölüm 2.4).

### 3.3 Patroni History

```bash
pt-history   # Tüm switchover/failover/yeniden başlatma geçmişi

# Elle:
patronictl -c /etc/patroni/patroni.yml history pg-cluster
```

### 3.4 Synchronous Mod

```bash
pt-config-edit
```

```yaml
bootstrap:
  dcs:
    synchronous_mode: false      # true ise veri kaybına karşı güvenceli failover
    synchronous_mode_strict: false  # true ise senkron replika yokken yazma kabul edilmez
```

**Dikkat:** `synchronous_mode: true` yazma performansını etkiler.
OLTP için genellikle `false` yeterlidir; kritik finansal uygulamalar için `true`.

---

## 4. Replikasyon Yönetimi

### 4.1 Replikasyon Durumu

```sql
-- Liderde - replikasyon gecikmesi
SELECT client_addr,
       state,
       pg_size_pretty(sent_lsn - replay_lsn) AS lag_bytes,
       pg_size_pretty(sent_lsn - flush_lsn) AS flush_lag,
       sync_state,
       write_lag, flush_lag, replay_lag
FROM pg_stat_replication
ORDER BY replay_lsn DESC;

-- Replikada - gecikme süresi
SELECT now() - pg_last_xact_replay_timestamp() AS replication_delay,
       pg_is_in_recovery(),
       pg_last_wal_receive_lsn(),
       pg_last_wal_replay_lsn();
```

```bash
# Takma ad
pg-repl-status    # Liderde
```

### 4.2 Replikasyon Slotları

```sql
-- Mevcut slotlar
SELECT slot_name, plugin, slot_type,
       pg_size_pretty(pg_wal_lsn_diff(pg_current_wal_lsn(), restart_lsn)) AS retained_wal,
       active, catalog_xmin
FROM pg_replication_slots;

-- Aktif olmayan slot varsa WAL birikmesi riski!
-- Güvenli temizleme:
SELECT pg_drop_replication_slot('eski_slot_adi');
```

**Uyarı:** Etkin olmayan slotlar WAL birikmesine, bu da diskin dolmasına ve sonunda kümenin çökmesine yol açar.
Bu kümede bir slotun tutabileceği WAL miktarı `pg_max_slot_wal_keep_size` ile sınırlıdır.
`maximum_lag_on_failover` (Patroni) ise failover sırasında ADAY seçme sınırıdır:
aday replika bu değerden (bayt) daha gerideyse lider seçilmez; böylece veri
kaybı sınırlanır. Bu değer bir vars.yml değişkenidir:
`patroni_maximum_lag_on_failover: 1048576` (1MB); değişikliği
`10-dcs-guncelle.yml` ile kümeye uygulayın (bkz. bölüm 2.4).

### 4.3 Replikasyon Kullanıcısı

```sql
-- replicator kullanıcısı Patroni tarafından oluşturulur
SELECT usename, userepl, usebypassrls
FROM pg_user
WHERE usename = 'replicator';

-- Bağlantı testi (replikasyon protokolü CONNINFO ile açılır; dbname şart.
-- TLS'li kümede küme ağındaki replikasyon girişi mTLS ister - sertifikalar
-- postgres kullanıcısına ait olduğundan sudo -u postgres ile çalıştırın)
sudo -u postgres PGPASSWORD=<repl_password> /usr/pgsql-18/bin/psql \
  "host=10.20.0.55 port=5432 user=replicator dbname=postgres \
   replication=database sslmode=verify-ca \
   sslrootcert=/etc/patroni/tls/ca.crt \
   sslcert=/etc/patroni/tls/server.crt sslkey=/etc/patroni/tls/server.key" \
  -c "IDENTIFY_SYSTEM;"
```

### 4.4 Timeline Takibi

```sql
-- Mevcut timeline (lider ve replikalarda)
SELECT timeline_id FROM pg_control_checkpoint();

-- Timeline geçmişi (fiziksel replikasyon bağlantısı - conninfo + mTLS)
sudo -u postgres PGPASSWORD=<repl_pass> /usr/pgsql-18/bin/psql \
  "host=10.20.0.54 port=5432 user=replicator \
   replication=true sslmode=verify-ca \
   sslrootcert=/etc/patroni/tls/ca.crt \
   sslcert=/etc/patroni/tls/server.crt sslkey=/etc/patroni/tls/server.key" \
  -c "TIMELINE_HISTORY 2;"
```

---

## 5. Veritabanı Nesneleri

### 5.1 Temel DDL

```sql
-- Veritabanı oluştur
CREATE DATABASE mydb
  ENCODING = 'UTF8'
  LC_COLLATE = 'tr_TR.UTF-8'
  LC_CTYPE = 'tr_TR.UTF-8'
  TEMPLATE = template0;

-- Şema
CREATE SCHEMA myschema AUTHORIZATION myuser;

-- Tablo
CREATE TABLE orders (
    id            bigserial PRIMARY KEY,
    customer_id   bigint NOT NULL,
    order_date    timestamptz NOT NULL DEFAULT now(),
    total_amount  numeric(12,2) NOT NULL,
    status        text NOT NULL DEFAULT 'pending'
) PARTITION BY RANGE (order_date);

-- Aylık partition (PG 18: gen_random_uuid() için pgcrypto gerekmez)
CREATE TABLE orders_2026_06
  PARTITION OF orders
  FOR VALUES FROM ('2026-06-01') TO ('2026-07-01');
```

### 5.2 Index Yönetimi

> **UYARI:** `CREATE INDEX` (CONCURRENTLY olmadan - örnekteki BRIN) - index kurulurken tabloya yazmayı engeller. `CREATE INDEX CONCURRENTLY` yazmayı engellemez ama tabloyu baştan sona tarar (IO/CPU yükü; etkisi ölçülmedi). Canlı sistemde onaysız çalıştırmayın.

```sql
-- B-Tree (varsayılan)
CREATE INDEX CONCURRENTLY idx_orders_customer
  ON orders(customer_id, order_date DESC)
  WHERE status != 'cancelled';

-- GIN (tam metin, jsonb)
CREATE INDEX CONCURRENTLY idx_products_search
  ON products USING gin(to_tsvector('turkish', description));

-- BRIN (sıralı büyük tablolar)
CREATE INDEX idx_events_ts ON events USING brin(created_at)
  WITH (pages_per_range = 128);

-- Index kullanım istatistikleri
SELECT schemaname, relname, indexrelname,
       idx_scan, idx_tup_read, idx_tup_fetch,
       pg_size_pretty(pg_relation_size(indexrelid)) AS index_size
FROM pg_stat_user_indexes
ORDER BY idx_scan DESC
LIMIT 20;

-- Kullanılmayan index'ler (son istatistik sıfırlamasından itibaren)
SELECT schemaname, relname, indexrelname,
       pg_size_pretty(pg_relation_size(indexrelid)) AS wasted_size
FROM pg_stat_user_indexes
WHERE idx_scan = 0
  AND indexrelid NOT IN (
    SELECT conindid FROM pg_constraint WHERE contype IN ('p', 'u')
  )
ORDER BY pg_relation_size(indexrelid) DESC;
```

### 5.3 Tablo Boyutu ve Şişme

```sql
-- Tablo boyutları
SELECT schemaname, tablename,
       pg_size_pretty(pg_total_relation_size(schemaname||'.'||tablename)) AS total,
       pg_size_pretty(pg_relation_size(schemaname||'.'||tablename)) AS table,
       pg_size_pretty(pg_total_relation_size(schemaname||'.'||tablename)
                      - pg_relation_size(schemaname||'.'||tablename)) AS indexes
FROM pg_tables
WHERE schemaname NOT IN ('pg_catalog','information_schema')
ORDER BY pg_total_relation_size(schemaname||'.'||tablename) DESC
LIMIT 20;

-- Ölü satır (dead tuple, şişme) raporu
SELECT schemaname, relname,
       n_live_tup, n_dead_tup,
       round(n_dead_tup::numeric * 100 / nullif(n_live_tup + n_dead_tup, 0), 2) AS dead_pct,
       last_autovacuum, last_autoanalyze
FROM pg_stat_user_tables
WHERE n_dead_tup > 1000
ORDER BY n_dead_tup DESC
LIMIT 20;
```

```bash
# Takma ad
pg-bloat
```

---

## 6. Performans ve Tuning

> **auto_tune - Parametreler Otomatik Hesaplanır**
>
> Kurulum sırasında `auto_tune` rolü çalışarak sunucunun gerçek RAM ve vCPU sayısını okur,
> aşağıdaki parametrelerin büyük çoğunluğunu **otomatik** olarak belirler.
> `group_vars/all/vars.yml` içindeki değerler sadece `auto_tune_enabled: false` iken geçerlidir (yedek değerler).
>
> Hesaplanan değerleri görmek için:
> ```bash
> ansible-playbook playbooks/patroni-infra-kur.yml --tags auto_tune --check
> ```
> Kurulum raporlarının (`reports/patroni-kurulum-*.txt`) sonundaki **AUTO-TUNE RAPORU** bölümü
> her parametre için formülü ve gerekçeyi içerir.

### 6.1 Temel Yapılandırma (auto_tune ile hesaplanır)

| Parametre | Formül | Örnek 256GB/32vCPU | Açıklama |
|-----------|--------|-------------------|----------|
| `shared_buffers` | min(RAM x 0.25, 64GB) | 64GB | PostgreSQL tampon havuzu (buffer pool) |
| `effective_cache_size` | RAM x 0.75 | 192GB | İşletim sistemi ve PG toplam önbellek tahmini |
| `work_mem` | (RAM x 0.05 x profil) / eşzamanlılık, 8MB-256MB arası | ~105MB | Sıralama/hash başına bellek |
| `maintenance_work_mem` | min(2GB, RAMx0.05), en az 256MB | 2GB | VACUUM, CREATE INDEX, CLUSTER |
| `max_worker_processes` | vCPU | 32 | Arka plan işçi süreç havuzu |
| `max_parallel_workers` | max(2, vCPU/2) | 16 | Paralel sorgu işçi süreçleri |
| `autovacuum_max_workers` | max(3, min(8, vCPU/4)) | 8 | Paralel autovacuum |
| `io_method` | sabit | io_uring | Linux async I/O (PG 18) |
| `wal_compression` | sabit | lz4 | WAL sıkıştırma (PG 18) |
| `random_page_cost` | sabit (vars.yml) | 1.1 | SSD/sanal depolama varsayımı (NVMe: 1.0, HDD: 4.0) |
| `effective_io_concurrency` | sabit (vars.yml) | 100 | PG 18 + io_uring: backend başına AIO eşzamanlılığı |
| `huge_pages` | RAM en az 64GB ise on, aksi halde try | on | Hugepages |
| `jit` | sabit | on | JIT derleme |

`work_mem` eşzamanlılığı = max(10, `max_connections` x 0.25) x 2; profil çarpanı
`auto_tune_work_mem_profile` ile seçilir (oltp 0.5 | mixed 1.0 [varsayılan] | analytics 2.0).
Örnek sütunu `pg_max_connections: 250` (vars.yml varsayılanı) ile hesaplanmıştır.

### 6.2 Parametreleri Güncelleme

> **UYARI:** `10-dcs-guncelle.yml -e dcs_apply=true` ve `patronictl restart pg-cluster --scheduled now` - PostgreSQL'i yeniden başlatır (ilki RESTART gerektiren parametre varsa üyeleri sırayla, ikincisi tüm üyeleri birden); bağlantılar kopar. Canlı sistemde onaysız çalıştırmayın.

```bash
# 1. KALICI değişiklik (ÖNERİLEN): vars.yml/auto_tune'da değiştir,
#    çalışan kümeye kontrollü uygula - fark tablosu, DCS yedeği,
#    doğrulama ve güvenli sıralı yeniden başlatma otomatik (bkz. bölüm 2.4):
ansible-playbook playbooks/10-dcs-guncelle.yml                    # deneme çalıştırması (dry-run)
ansible-playbook playbooks/10-dcs-guncelle.yml -e dcs_apply=true  # uygula

# 2. Tek seferlik/acil değişiklik: DCS üzerinden elle
pt-config-edit

# 3. Değişikliğin etkisini kontrol et
pt-list    # Pending restart var mı?

# 4a. Yeniden yükleme yeterliyse
pt-reload

# 4b. Yeniden başlatma gerekiyorsa - sıralama kuralına dikkat (bkz. bölüm 2.4):
#     controldata değerine bağlı parametre DÜŞÜRÜLÜYORSA önce lider,
#     aksi halde önce replikalar, en son lider
patronictl -c /etc/patroni/patroni.yml restart pg-cluster --scheduled now

# YANLIŞ: ALTER SYSTEM (sadece o düğümü etkiler!)
# ALTER SYSTEM SET shared_buffers = '2GB';
```

> **NOT:** Elle `pt-config-edit` ile yapılan değişiklik vars.yml'e
> yazılmazsa bir sonraki `10-dcs-guncelle` çalıştırmasında fark tablosunda
> görünür ve vars.yml'deki değere geri döndürülür. Kalıcı olması istenen her
> değişiklik vars.yml/auto_tune'a işlenmelidir.

### 6.3 work_mem Optimizasyonu

```sql
-- Büyük sıralamalar için yalnız bu oturumda artır
SET work_mem = '64MB';

-- Hangi sorgular diske taşıyor?
SELECT query, temp_blks_read, temp_blks_written
FROM pg_stat_statements
WHERE temp_blks_read + temp_blks_written > 1000
ORDER BY temp_blks_read + temp_blks_written DESC
LIMIT 10;
```

**work_mem x max_connections x 2-4 = Maksimum RAM kullanımı.**
4 GB RAM, 250 bağlantı (proje varsayılanı) için work_mem = 4-8MB (dikkatli olun).

### 6.4 Büyük İşlemler İçin Geçici Ayarlar

> **UYARI:** `VACUUM FULL` - tabloyu baştan yazar ve süre boyunca ACCESS EXCLUSIVE kilit tutar (okuma dahil tüm erişim bekler), ek disk alanı ister. Yüksek `work_mem` ile büyük sıralama bellek baskısı yaratabilir (etkisi ölçülmedi). Canlı sistemde onaysız çalıştırmayın.

```sql
-- Bakım işlemi (INDEX, VACUUM, CLUSTER)
BEGIN;
SET LOCAL maintenance_work_mem = '1GB';
VACUUM FULL my_big_table;
COMMIT;

-- Büyük sıralama
SET work_mem = '256MB';
SELECT * FROM big_table ORDER BY big_column;
RESET work_mem;
```

### 6.5 JIT Kontrolü

```sql
SHOW jit;                    -- on (varsayılan)
SHOW jit_above_cost;         -- 100000
SHOW jit_inline_above_cost;  -- 500000

-- JIT'in devreye girdiğini gör
EXPLAIN ANALYZE SELECT sum(amount) FROM orders WHERE status = 'completed';
-- "JIT: ... Functions: ... Options: Inlining true, Optimization true"

-- OLTP sorgularda JIT kapalı olsun (kısa sorgularda ek yük getirir)
SET jit = off;
-- veya DCS'ten: jit_above_cost: 100000000
```

---

## 7. Sorgu Optimizasyonu

### 7.1 EXPLAIN ANALYZE

```sql
-- Detaylı analiz
EXPLAIN (ANALYZE, BUFFERS, FORMAT TEXT, TIMING)
SELECT c.name, count(*) AS order_count, sum(o.total_amount)
FROM customers c
JOIN orders o ON c.id = o.customer_id
WHERE o.order_date >= NOW() - INTERVAL '30 days'
GROUP BY c.name;

-- JSON biçimi (çevrimiçi araçlar için)
EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) SELECT ...;

-- PG 18: pg_stat_io ile I/O detayı
-- pg_stat_reset_shared('io') sonrası sorgu çalıştır
SELECT pg_stat_reset_shared('io');
-- ... sorguyu çalıştır ...
SELECT backend_type, object, reads, writes, read_time
FROM pg_stat_io WHERE reads > 0;
```

**EXPLAIN ANALYZE Okuma İpuçları:**

| Gösterge | Sorun | Çözüm |
|----------|-------|-------|
| Seq Scan (büyük tablo) | Index yok / kullanılmıyor | Index ekle, istatistikleri güncelle |
| `rows=1000 actual rows=500000` | İstatistikler eski | ANALYZE çalıştır |
| `Buffers: read=5000000` | Önbellekte bulunamama (cache miss) yüksek | shared_buffers artır |
| `Sort Method: external merge Disk:` | work_mem yetersiz | work_mem artır |
| Hash: `batches=8` | Hash diske taştı | work_mem artır |
| `Nested Loop (outer=100K)` | Birleştirme (join) sırası yanlış | enable_nestloop=off dene |

### 7.2 pg_stat_statements

```sql
-- Uzantı durumu
SELECT * FROM pg_extension WHERE extname = 'pg_stat_statements';

-- En yavaş sorgular (toplam süre)
SELECT calls, round(total_exec_time::numeric, 2) AS total_ms,
       round(mean_exec_time::numeric, 2) AS avg_ms,
       round(stddev_exec_time::numeric, 2) AS std_ms,
       rows,
       regexp_replace(query, '\s+', ' ', 'g') AS short_query
FROM pg_stat_statements
ORDER BY total_exec_time DESC
LIMIT 20;

-- En fazla I/O yapan sorgular
SELECT calls,
       shared_blks_read + local_blks_read AS total_reads,
       temp_blks_read + temp_blks_written AS temp_io,
       regexp_replace(query, '\s+', ' ', 'g') AS short_query
FROM pg_stat_statements
ORDER BY shared_blks_read DESC
LIMIT 10;

-- İstatistikleri sıfırla (yeni ölçüm için)
SELECT pg_stat_statements_reset();
```

### 7.3 Gerçek Zamanlı Ağır Sorgular

```sql
-- Anlık uzun sorgular (>5 saniye)
SELECT pid, datname, usename, client_addr,
       now() - query_start AS duration,
       wait_event_type, wait_event,
       state,
       left(query, 100) AS short_query
FROM pg_stat_activity
WHERE now() - query_start > interval '5 seconds'
  AND state != 'idle'
  AND query NOT ILIKE '%pg_stat_activity%'
ORDER BY duration DESC;
```

```bash
# Takma ad
pg-slow
```

### 7.4 Partition Pruning (PG 18)

```sql
-- Partition pruning etkin mi?
SHOW enable_partition_pruning;  -- on

-- Partition'ın kullanıldığını doğrula
EXPLAIN SELECT * FROM orders
WHERE order_date BETWEEN '2026-06-01' AND '2026-06-30';
-- "Partitions selected: orders_2026_06" görünmeli

-- Partition'larda paralel tarama
SHOW enable_partitionwise_join;       -- on
SHOW enable_partitionwise_aggregate;  -- on

-- Yeni partition'ı otomatik oluşturma (cron ya da tetikleyici ile)
CREATE TABLE orders_2026_07
  PARTITION OF orders
  FOR VALUES FROM ('2026-07-01') TO ('2026-08-01');
```

---

## 8. Vacuum ve Autovacuum

### 8.1 Autovacuum Yapılandırması (vars.yml'den)

| Parametre | Değer | Açıklama |
|-----------|-------|----------|
| `autovacuum_max_workers` | 3 | Eş zamanlı işçi süreç sayısı - 3 hem PostgreSQL varsayılanı hem vars.yml yedek değeridir; `auto_tune` etkinken (varsayılan) max(3, min(8, vCPU/4)) uygulanır (bkz. bölüm 6.1) |
| `autovacuum_vacuum_cost_delay` | 2ms | İşçi sürecin I/O kısıtlama gecikmesi |
| `autovacuum_vacuum_cost_limit` | 800 | Kısıtlama eşiği (PostgreSQL varsayılanı 200) |
| `autovacuum_vacuum_scale_factor` | 0.05 | %5 ölü satırda tetikle |
| `autovacuum_analyze_scale_factor` | 0.02 | %2 değişimde ANALYZE |
| `autovacuum_vacuum_insert_scale_factor` | 0.05 | Yoğun ekleme (insert) yapılan tablo için |
| `log_autovacuum_min_duration` | 1000ms | 1 saniye ve üzeri süren vacuum'u günlüğe yaz |

### 8.2 Autovacuum İzleme

```sql
-- Hangi tablolar autovacuum bekliyor?
SELECT schemaname, relname,
       n_dead_tup,
       n_live_tup,
       round(n_dead_tup::numeric * 100 / nullif(n_live_tup + n_dead_tup, 0), 2) AS dead_pct,
       last_autovacuum,
       last_autoanalyze,
       autovacuum_count,
       pg_size_pretty(pg_total_relation_size(schemaname||'.'||relname)) AS size
FROM pg_stat_user_tables
ORDER BY n_dead_tup DESC
LIMIT 20;

-- Etkin autovacuum işçi süreçleri
SELECT pid, datname, relid::regclass AS table,
       phase, heap_blks_total, heap_blks_scanned,
       dead_tuple_percent
FROM pg_stat_progress_vacuum
WHERE datname IS NOT NULL;
```

### 8.3 Manuel Vacuum

> **UYARI:** `VACUUM FULL` - süre boyunca tabloda ACCESS EXCLUSIVE kilit tutar (tüm erişim bekler). `VACUUM FREEZE` ve `vacuumdb -a` - tüm tabloyu / tüm veritabanlarını tarar, yoğun IO ve WAL üretir (etkisi ölçülmedi). Canlı sistemde onaysız çalıştırmayın.

```sql
-- Normal vacuum (ölü satırları temizle)
VACUUM VERBOSE my_table;

-- Analyze (istatistik güncelle)
ANALYZE VERBOSE my_table;

-- Her ikisi birden
VACUUM ANALYZE my_table;

-- Full vacuum (disk alanını işletim sistemine geri verir - tabloyu kilitler!)
-- Dikkat: Canlı ortamda dikkatli kullanın
VACUUM FULL VERBOSE my_table;

-- Freeze (transaction ID wraparound'u önleme)
VACUUM FREEZE my_table;

-- Tüm veritabanı (SQL komutu DEĞİL - kabuktan, postgres kullanıcısıyla)
-- sudo -u postgres vacuumdb -z -a      # Tüm veritabanları, analyze dahil
-- sudo -u postgres vacuumdb -z mydb
```

### 8.4 Tablo Bazlı Autovacuum Override

> **UYARI:** `autovacuum_vacuum_cost_delay = 0` - o tablo için autovacuum IO kısıtlamasını tamamen kaldırır; yoğun IO üretebilir (etkisi ölçülmedi). Canlı sistemde onaysız uygulamayın.

```sql
-- Sık değişen büyük tablolar için agresif ayar
ALTER TABLE orders SET (
    autovacuum_vacuum_scale_factor = 0.01,
    autovacuum_analyze_scale_factor = 0.005,
    autovacuum_vacuum_cost_delay = 0,
    autovacuum_vacuum_cost_limit = 1000
);

-- Statik referans tablolar için azalt
ALTER TABLE countries SET (
    autovacuum_enabled = false   -- Neredeyse hiç değişmiyorsa
);
```

### 8.5 Transaction ID Wraparound

```sql
-- Kritik durum izleme
SELECT datname,
       age(datfrozenxid) AS xid_age,
       pg_size_pretty(pg_database_size(datname)) AS size
FROM pg_database
ORDER BY age(datfrozenxid) DESC;

-- Tablo seviyesi XID yaşı
SELECT schemaname, relname,
       age(relfrozenxid) AS xid_age
FROM pg_class c
JOIN pg_namespace n ON c.relnamespace = n.oid
WHERE c.relkind = 'r'
  AND n.nspname NOT IN ('pg_toast','information_schema')
ORDER BY age(relfrozenxid) DESC
LIMIT 10;

-- Uyarı eşikleri:
-- age > 100,000,000: autovacuum agresif kipe geçer
-- age > 1,600,000,000: PostgreSQL acil durumda kendini kapatır!
-- age > 200,000,000: acil müdahale gerekli
```

```bash
# Takma ad
pg-txid-age
```

---

## 9. WAL ve Checkpoint

### 9.1 WAL İstatistikleri

```sql
-- WAL üretim hızı (PG 18: pg_stat_wal'da yalnız üretim sayaçları kaldı;
-- wal_write/wal_sync ve süreleri PG 17'de pg_stat_io'ya taşındı)
SELECT wal_records, wal_fpi,
       pg_size_pretty(wal_bytes) AS wal_size,
       wal_buffers_full,
       stats_reset
FROM pg_stat_wal;

-- WAL yazma/fsync sayı ve süreleri (PG 17+):
SELECT writes, fsyncs,
       round(write_time::numeric  / nullif(writes, 0), 2) AS avg_write_ms,
       round(fsync_time::numeric / nullif(fsyncs, 0), 2) AS avg_fsync_ms
FROM pg_stat_io
WHERE backend_type = 'walwriter' AND object = 'wal';

-- Anlık WAL konumu
SELECT pg_current_wal_lsn(),
       pg_current_wal_insert_lsn(),
       pg_walfile_name(pg_current_wal_lsn());
```

```bash
# Takma ad
pg-wal-size
```

### 9.2 Checkpoint İstatistikleri

```sql
-- PG 17+: checkpoint sayaçları pg_stat_checkpointer'a taşındı
-- (eski pg_stat_bgwriter sütunları PG 18'de HATA verir)
SELECT num_timed, num_requested,
       round(write_time / 1000) AS write_sec,
       round(sync_time / 1000)  AS sync_sec,
       buffers_written,
       pg_size_pretty(buffers_written * 8192::bigint) AS checkpoint_data,
       stats_reset
FROM pg_stat_checkpointer;

-- bgwriter tarafı ayrı görünümde kaldı:
SELECT buffers_clean, maxwritten_clean, buffers_alloc FROM pg_stat_bgwriter;
```

```bash
# Takma ad
pg-checkpoint
```

**İdeal değerler:**
- `num_requested / (num_timed + num_requested) < 0.1` ise zorunlu checkpoint az demektir
- pg_stat_io'da `client backend` writes değeri 0'a yakınsa arka plan temizleme yeterlidir
  (eski `buffers_backend` karşılığı)
- `maxwritten_clean = 0` ise bgwriter yetişiyor demektir

**Sorun varsa:**
```bash
pt-config-edit
# checkpoint_timeout: "20min"      (proje değeri; PostgreSQL varsayılanı 5min)
# checkpoint_completion_target: "0.9"
# max_wal_size: "8GB"             (büyük iş yükü için)
# bgwriter_lru_maxpages: 200      (varsayılan 100)
```

### 9.3 WAL Boyut Yönetimi

> **UYARI:** `du -sh /var/lib/pgwal/` - dizindeki tüm dosyaları dolaşır (disk okuma); büyük WAL dizininde etkisi ölçülmedi. Canlı sistemde onaysız çalıştırmayın; boyut için `df -h /var/lib/pgwal` yeterlidir.

```bash
# WAL dizini boyutu
du -sh /var/lib/pgwal/
ls /var/lib/pgwal/ | wc -l   # Dosya sayısı

# Maksimum WAL boyutu (DCS'ten):
# max_wal_size: "4GB"  (checkpoint yetişemezse WAL bu boyutu aşabilir)

# Arşiv kipi denetimi
# (bu küme arşivleme kullanmıyorsa wal_keep_size önemlidir)
```

---

## 10. Yedekleme ve Kurtarma

### 10.1 pg_basebackup

> **UYARI:** `pg_basebackup --checkpoint=fast` - kaynak düğümde anında checkpoint tetikler, tüm veri dizinini okur ve sıkıştırır (yoğun IO/CPU/ağ); etkisi ölçülmedi. Canlı sistemde onaysız çalıştırmayın.

```bash
# Fiziksel tam yedek (replikadan almak lidere yük bindirmez)
pg_basebackup \
  -h 10.20.0.55 -p 5432 -U replicator \
  -D /backup/pgbase/$(date +%F) \
  -Ft -Xs -P -z --checkpoint=fast \
  --label="manual-$(date +%Y%m%d)"

# WAL dosyaları dahil
ls /backup/pgbase/$(date +%F)/

# Doğrulama
pg_restore --list /backup/pgbase/$(date +%F)/base.tar.gz | head
```

### 10.2 Mantıksal Yedekleme (pg_dump)

> **UYARI:** `pg_dump` / `pg_dumpall` - tüm tabloları okur (yoğun IO) ve süre boyunca açık kalan anlık görüntü (snapshot) vacuum temizliğini geciktirir; etkisi ölçülmedi. `pg_restore` - hedef veritabanına yazar; yanlış hedefte veri çakışması ya da üzerine yazma riski vardır. Canlı sistemde onaysız çalıştırmayın.

`pg_dump` / `pg_dumpall` PgBouncer portundan (6432/6433) çalıştırılmaz: havuz `transaction` kipindedir (`pgbouncer_pool_mode: transaction`), döküm ise baştan sona tek bağlantı ve tek anlık görüntü (snapshot) ister - bu yüzden örnekler PostgreSQL'e HAProxy yazma portundan (5432; replikadan almak için okuma portu 5433) bağlanır.

```bash
# Tek veritabanı - custom biçimi (önerilen)
pg_dump -h 10.10.0.43 -p 5432 -U postgres -d mydb \
  -Fc -Z 6 -f /backup/logical/mydb-$(date +%F-%H%M).dump

# Tüm veritabanları
pg_dumpall -h 10.10.0.43 -p 5432 -U postgres \
  -f /backup/logical/all-$(date +%F).sql.gz --compress=6

# Sadece şema
pg_dump -h 10.10.0.43 -p 5432 -U postgres -d mydb \
  -Fp --schema-only -f /backup/logical/mydb-schema-$(date +%F).sql

# Geri yükleme
pg_restore -h 10.10.0.43 -p 5432 -U postgres -d mydb \
  -Fc -j 4 --no-owner --no-privileges \
  /backup/logical/mydb-2026-06-28.dump
```

### 10.3 pgBackRest (PITR)

> **OTOMATİK ALTYAPI**: pgBackRest, `08-backup.yml`
> ile kurulur - ayrı bir repo sunucusu vardır (`patroni-backup`, mTLS 8432,
> aes-256-cbc şifreli repo), yedek REPLİKADAN alınır (backup-standby),
> arşivleme eşzamansızdır (async) ve spool dizini kullanır. Cron: tam yedek
> (full) Pazar 01:00, fark yedeği (diff) Pzt-Cmt 01:00, denetim (check)
> 06:00. Komutlar REPO SUNUCUSUNDA `pgbackrest` kullanıcısıyla
> çalıştırılır. Mimari ve ayrıntılar: `yedekleme-pgbackrest-plani.md`

> **UYARI:** `patronictl reinit pg-cluster <üye> --force` - üyenin veri dizinini SİLER ve baştan kurar; süre boyunca o replika hizmet dışıdır. `pgbackrest ... backup` - yedek alınan replikada ve repo sunucusunda yoğun IO üretir (etkisi ölçülmedi). Canlı sistemde onaysız çalıştırmayın.

```bash
# Günlük işlemler (repo sunucusu: patroni-backup)
sudo -u pgbackrest pgbackrest --stanza=pg-cluster info    # yedek listesi
sudo -u pgbackrest pgbackrest --stanza=pg-cluster check   # arşiv zinciri sağlığı

# Elle yedek (cron dışı ihtiyaçta):
sudo -u pgbackrest pgbackrest --stanza=pg-cluster --type=full backup
sudo -u pgbackrest pgbackrest --stanza=pg-cluster --type=diff backup

# Replika yeniden kurulumu - repodan, lidere yük bindirmeden
# (create_replica_methods: pgbackrest; laboratuvar ölçümü: 1.5GB / ~10 sn):
patronictl -c /etc/patroni/patroni.yml reinit pg-cluster <üye> --force
```

**PITR (belirli zamana dönüş) - TEK KOMUT DEĞİLDİR.** İşlemin Patroni ile
uyumlu yürütülmesi zorunludur: kümeyi durdur, `patronictl remove` çalıştır
(onay: tam olarak `Yes I am aware`), geri yüklemeyi yap, kurtarmayı
(recovery) **Patroni DIŞINDA** `pg_ctl` ile tamamla ve veriyi doğrula,
Patroni'yi başlat (replikalar pg_rewind ile kendiliğinden kümeye döner) ve
son olarak YENİ yedek al. Adım adım prosedür
(bir laboratuvar tatbikatında ölçülen RTO: 4dk03sn):
`yedekleme-pgbackrest-plani.md` **bölüm 7** (tam küme PITR).

> **UYARI:** `pgbackrest ... --delta --type=time restore` - küme durdurulmuş olmalıdır (tam hizmet kesintisi); hedef zamandan sonraki tüm veri KAYBOLUR. Canlı sistemde onaysız çalıştırmayın.

```bash
# PITR'ın asıl komutu (prosedürün 4. adımı - tek başına YETERLİ DEĞİL):
pgbackrest --stanza=pg-cluster --delta --type=time \
  --target="2026-06-28 14:30:00" --target-action=promote restore
```

### 10.4 Veritabanı Replikasyonu ile Kopyalama

> **UYARI:** `CREATE SUBSCRIPTION` - ilk eşitlemede kaynaktaki tüm tabloları kopyalar (kaynakta IO yükü) ve kaynakta bir replikasyon slotu açar; abone durursa WAL birikir (bkz. bölüm 4.2). Etkisi ölçülmedi. Canlı sistemde onaysız çalıştırmayın.

```sql
-- Abonelik tabanlı (mantıksal replikasyon) - büyük veri taşıma için
-- Kaynak (source):
CREATE PUBLICATION my_pub FOR ALL TABLES;

-- Hedef (target - farklı küme):
CREATE SUBSCRIPTION my_sub
  CONNECTION 'host=10.10.0.44 port=5432 user=replicator dbname=mydb'
  PUBLICATION my_pub;

-- Durum
SELECT subname, pid, received_lsn, latest_end_lsn
FROM pg_stat_subscription;
```

---

## 11. Kullanıcı ve Rol Yönetimi

### 11.1 Temel Roller

| Kullanıcı | Rol | Amaç |
|-----------|-----|------|
| `postgres` | Superuser | DBA yönetimi, Patroni |
| `replicator` | REPLICATION | Streaming replikasyon |
| `appuser` | LOGIN | Uygulama okuma/yazma |
| `readonly_user` | LOGIN | Salt okunur sorgular |
| `monitoring` | LOGIN | PCP, pg_stat_* okuma |

### 11.1b IPA-Yönetimli Kullanıcılar (`ipa_auth_enabled: true` ise)

FreeIPA/IdM kimlik doğrulaması etkinleştirildiğinde (`ipa_auth_enabled: true`;
örnek envanterde kapalıdır) uygulama/DBA kullanıcıları FreeIPA'dan doğrulanır
(hibrit LDAP+PAM; parola yalnız IdM'de). Bu durumda elle `CREATE ROLE` yerine:

```bash
ansible-playbook playbooks/12-kullanici-yonetimi.yml \
  -e kullanici_islem=ekle -e kullanici_ad=dba2 -e kullanici_grup=ipa_dba
# kapat / ac / sil işlemleri de aynı playbook ile yapılır
# (sil: -e kullanici_onay=EVET; nesnelerin sahipliği postgres'e
# devredilir (REASSIGN) - veri kaybı olmaz)
```

Yeni kullanıcının parolası `~/.patroni-erisim/` altına yazılır
(depo dışı, kalıcı); IPA'da zaten var olan kullanıcının parolasına
dokunulmaz. Yetki grupları: `ipa_dba` (`pg_read_all_data` + `pg_write_all_data` +
`pg_monitor` + **`pg_maintain`** - PG17+ ANALYZE/VACUUM), `ipa_appteam`
(`pg_read_all_data`). `postgres`/`replicator` DAİMA yerel scram ile
doğrulanır (küme kurtarma IdM'e bağımlı olamaz). PG15+ notu: DDL için hedef veritabanında
`GRANT CREATE ON SCHEMA public TO ipa_dba` gerekir (bkz.
ipa-auth-el-kitabi.md). IPA etkinken aşağıdaki 11.2 yalnız YEREL istisna roller içindir.

### 11.2 Kullanıcı Oluşturma

```sql
-- Uygulama kullanıcısı
CREATE ROLE appuser WITH
    LOGIN
    PASSWORD 'GuvenliParola!'
    NOSUPERUSER NOCREATEDB NOCREATEROLE
    CONNECTION LIMIT 50
    VALID UNTIL '2027-01-01';

-- Salt okunur kullanıcı
CREATE ROLE readonly_user WITH LOGIN PASSWORD 'GuvenliParola!';
GRANT CONNECT ON DATABASE mydb TO readonly_user;
GRANT USAGE ON SCHEMA public TO readonly_user;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO readonly_user;
ALTER DEFAULT PRIVILEGES IN SCHEMA public
    GRANT SELECT ON TABLES TO readonly_user;

-- İzleme kullanıcısı (PCP için)
CREATE ROLE monitoring WITH LOGIN PASSWORD 'MonParola';
GRANT pg_monitor TO monitoring;

-- Parola değişikliği (scram-sha-256)
ALTER ROLE appuser PASSWORD 'YeniGuvenliParola!';
```

### 11.3 Yetki Yönetimi

```sql
-- Şema yetkileri
GRANT USAGE, CREATE ON SCHEMA myschema TO appuser;

-- Tablo yetkileri
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA myschema TO appuser;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA myschema TO appuser;

-- Gelecekte oluşturulacak nesneler
ALTER DEFAULT PRIVILEGES FOR ROLE appuser IN SCHEMA myschema
    GRANT SELECT ON TABLES TO readonly_user;

-- Yetki denetimi
SELECT grantee, privilege_type, table_name
FROM information_schema.table_privileges
WHERE grantee = 'appuser'
ORDER BY table_name;

-- Rol listesi
\du+                    -- psql
SELECT usename, usesuper, userepl, usebypassrls
FROM pg_user ORDER BY usename;
```

### 11.4 pg_hba.conf (Patroni ile)

Patroni kümesinde `pg_hba.conf` doğrudan düzenlenmez - Patroni DCS'ten yönetir:

```bash
pt-config-edit
```

```yaml
bootstrap:
  pg_hba:
    - local   all         postgres                  peer
    - local   all         all                       scram-sha-256
    - host    all         all         10.10.0.0/23  scram-sha-256
    - host    replication replicator  10.20.0.0/24 scram-sha-256
    - host    all         monitoring  127.0.0.1/32    scram-sha-256
```

```bash
pt-reload   # pg_hba değişiklikleri için yeniden yükleme yeterlidir
```

---

## 12. pg_stat Görünümleri

### 12.1 pg_stat_activity

> **UYARI:** `pg_cancel_backend` / `pg_terminate_backend` - hedef oturumun sorgusunu iptal eder / bağlantısını keser; açık işlem geri alınır. Canlı sistemde onaysız çalıştırmayın.

```sql
-- Etkin bağlantılar, gruplanmış
SELECT state, count(*), datname,
       max(now() - query_start) AS longest_wait
FROM pg_stat_activity
WHERE pid != pg_backend_pid()
GROUP BY state, datname
ORDER BY count DESC;

-- Bekleyen (kilit) sorgular
SELECT pid, wait_event_type, wait_event,
       datname, usename, client_addr,
       now() - query_start AS duration,
       left(query, 100) AS short_query
FROM pg_stat_activity
WHERE wait_event IS NOT NULL
  AND state != 'idle'
ORDER BY duration DESC;

-- Boş oturumlar (bağlı ama boşta)
SELECT pid, usename, datname, client_addr,
       now() - state_change AS idle_time,
       application_name
FROM pg_stat_activity
WHERE state = 'idle'
  AND now() - state_change > interval '10 minutes'
ORDER BY idle_time DESC;

-- Sorunlu sorguyu sonlandır
SELECT pg_cancel_backend(pid);    -- Sorguyu iptal et (SIGINT)
SELECT pg_terminate_backend(pid); -- Bağlantıyı kes (SIGTERM)
```

### 12.2 pg_stat_user_tables

```sql
-- Tablo aktivitesi
SELECT schemaname, relname,
       seq_scan, seq_tup_read,
       idx_scan, idx_tup_fetch,
       n_tup_ins, n_tup_upd, n_tup_del,
       n_live_tup, n_dead_tup,
       last_vacuum, last_autovacuum,
       last_analyze, last_autoanalyze
FROM pg_stat_user_tables
ORDER BY seq_scan DESC
LIMIT 20;
```

### 12.3 pg_stat_bgwriter + pg_stat_checkpointer

```sql
-- bgwriter etkinliği (PG 17+'da yalnız bgwriter sütunları; bkz. bölüm 9.2)
SELECT * FROM pg_stat_bgwriter;
-- Checkpoint etkinliği (PG 17+)
SELECT * FROM pg_stat_checkpointer;
```

### 12.4 pg_stat_database

```sql
-- Veritabanı genel istatistikleri
SELECT datname,
       numbackends AS connections,
       xact_commit, xact_rollback,
       round(xact_rollback::numeric * 100 /
             nullif(xact_commit + xact_rollback, 0), 2) AS rollback_pct,
       blks_read, blks_hit,
       round(blks_hit::numeric * 100 / nullif(blks_hit + blks_read, 0), 2) AS cache_hit_pct,
       temp_files, pg_size_pretty(temp_bytes) AS temp_bytes,
       deadlocks,
       stats_reset
FROM pg_stat_database
WHERE datname NOT IN ('template0','template1')
ORDER BY numbackends DESC;
```

### 12.5 pg_stat_io (PG 16+, PG 18'de Genişletilmiş)

```sql
-- Tüm I/O metrikleri
SELECT backend_type, object, context,
       reads, writes, extends, hits,
       evictions, reuses,
       read_time::bigint || ' ms' AS read_ms,
       write_time::bigint || ' ms' AS write_ms
FROM pg_stat_io
WHERE reads + writes + hits > 0
ORDER BY reads + writes DESC
LIMIT 20;
```

---

## 13. Uzantı Yönetimi

### 13.1 pg_stat_statements

```sql
-- Kurulu mu?
SELECT * FROM pg_extension WHERE extname = 'pg_stat_statements';

-- Kur (postgres superuser ile)
CREATE EXTENSION IF NOT EXISTS pg_stat_statements;

-- shared_preload_libraries'de olmalı (DCS'te)
-- inventory/group_vars/all/vars.yml:
-- pg_shared_preload_libraries: "pg_stat_statements"

-- Yapılandırma
SHOW pg_stat_statements.max;           -- 10000
SHOW pg_stat_statements.track;         -- all
SHOW track_io_timing;                  -- I/O süre ölçümü (genel bir parametredir;
-- pg_stat_statements.track_io_timing diye bir parametre YOKTUR)
```

### 13.2 Önerilen Uzantılar

```sql
-- Tam metin arama (Türkçe)
CREATE EXTENSION IF NOT EXISTS pg_trgm;     -- Trigram benzerliği
CREATE EXTENSION IF NOT EXISTS unaccent;    -- Türkçe karakter normalleştirme

-- Şifreleme
CREATE EXTENSION IF NOT EXISTS pgcrypto;    -- UUID üretimi, özet (hash)

-- JSON şema doğrulama: pg_jsonschema PGDG/RHEL repolarında YOKTUR
-- (kaynaktan derleme ister; bu kümede kullanılmaz)

-- Partman (otomatik partition yönetimi)
CREATE EXTENSION IF NOT EXISTS pg_partman SCHEMA partman;

-- PostGIS (coğrafi veri)
-- dnf install -y postgis35_18   # (repoda PG18 için postgis35_18 vardır)
CREATE EXTENSION IF NOT EXISTS postgis;
```

### 13.3 Uzantı Güncelleme

```sql
-- Mevcut uzantı sürümleri
SELECT extname, extversion
FROM pg_extension
ORDER BY extname;

-- Güncelleme
ALTER EXTENSION pg_stat_statements UPDATE;
ALTER EXTENSION postgis UPDATE TO '3.5';

-- Mevcut sürümler
SELECT name, default_version, installed_version
FROM pg_available_extension_versions
WHERE name = 'postgis';
```

---

## 14. Büyük Tablo ve Şema Operasyonları

### 14.1 Online DDL (CONCURRENT)

```sql
-- Index'i kilitlemeden oluştur
CREATE INDEX CONCURRENTLY idx_orders_status ON orders(status);

-- Kısıt (constraint) ekle (önce doğrulamadan ekle, sonra doğrula)
ALTER TABLE orders ADD CONSTRAINT chk_amount
    CHECK (total_amount >= 0) NOT VALID;   -- Mevcut satırlar denetlenmez
-- Bakım aralığında:
ALTER TABLE orders VALIDATE CONSTRAINT chk_amount;  -- Yavaştır, tabloyu kilitlemez

-- Sütun ekle (NULL olabilir - anında tamamlanır)
ALTER TABLE orders ADD COLUMN notes text;

-- Sütun ekle (NOT NULL ve varsayılan değerle - PG 11+ sürümlerinde hızlı)
ALTER TABLE orders ADD COLUMN created_by text NOT NULL DEFAULT 'system';
```

### 14.2 Tablo Yeniden Yazma (VACUUM FULL / CLUSTER)

> **UYARI:** `VACUUM FULL` ve `CLUSTER` - süre boyunca ACCESS EXCLUSIVE kilit tutar (tabloya tüm erişim bekler). `pgstattuple()` - tabloyu baştan sona okur (büyük tabloda yoğun IO; etkisi ölçülmedi). `pg_repack` - tabloyu kopyalar: yoğun IO/WAL, ek disk alanı ve başta/sonda kısa süreli kilit; etkisi ölçülmedi. Canlı sistemde onaysız çalıştırmayın.

```sql
-- VACUUM FULL: tüm alanı geri alır, tabloyu kilitler
-- Canlı ortamda önce pgstattuple ile ölçün
CREATE EXTENSION IF NOT EXISTS pgstattuple;
SELECT * FROM pgstattuple('orders');  -- dead_tuple_percent > 20 ise gerekli

-- Düşük trafikte (gece 02:00-04:00)
VACUUM FULL VERBOSE orders;

-- CLUSTER: index sırasına göre yeniden yaz (tabloyu kilitler)
CLUSTER orders USING idx_orders_customer;

-- pg_repack (tablo çevrimiçi kalır; yalnız başta ve sonda kısa süreli ACCESS EXCLUSIVE kilit alır - canlı ortam için önerilir)
-- dnf install -y pg_repack_18
pg_repack -h 10.10.0.43 -p 5432 -U postgres -d mydb -t orders
```

### 14.3 Partition Bakımı

> **UYARI:** `DROP TABLE` - partition verisini geri getirilemez biçimde siler; arşivin alındığını doğrulamadan çalıştırmayın. Canlı sistemde onaysız çalıştırmayın.

```sql
-- Yeni ayın partition'ını ekle (ay değişmeden önce)
CREATE TABLE orders_2026_08
    PARTITION OF orders
    FOR VALUES FROM ('2026-08-01') TO ('2026-09-01');

-- Eski partition'ı ayır ve arşivle
ALTER TABLE orders DETACH PARTITION orders_2024_01 CONCURRENTLY;
-- orders_2024_01 artık bağımsız tablo
-- pg_dump ile arşivle, sonra sil:
DROP TABLE orders_2024_01;

-- Partition listesi
SELECT parent.relname, child.relname,
       pg_size_pretty(pg_relation_size(child.oid)) AS size
FROM pg_inherits
JOIN pg_class parent ON pg_inherits.inhparent = parent.oid
JOIN pg_class child ON pg_inherits.inhrelid = child.oid
WHERE parent.relname = 'orders'
ORDER BY child.relname;
```

---

## 15. pgBouncer ve Bağlantı Havuzu

### 15.1 Bağlantı Modu Seçimi

| Kip | Açıklama | PgBouncer Ayarı | Kullanım |
|-----|----------|-----------------|----------|
| Session | Bağlantı süresi = oturum | `pool_mode=session` | LISTEN/NOTIFY, hazırlanmış ifadeler (prepared statement) |
| Transaction | Bağlantı = transaction süresi | `pool_mode=transaction` | OLTP uygulamaları (varsayılan) |
| Statement | Bağlantı = sorgu süresi | `pool_mode=statement` | Basit okuma sorguları |

### 15.2 Transaction Mode Kısıtlamaları

Transaction kipinde **ÇALIŞMAYAN** özellikler:
```sql
SET search_path = myschema;     -- Çalışmaz (oturum durumu)
LISTEN my_channel;              -- Çalışmaz
PREPARE stmt AS SELECT ...;     -- Çalışmaz (SQL düzeyinde PREPARE oturuma bağlıdır)
BEGIN; ... COMMIT;              -- Çalışır
SAVEPOINT sp1;                  -- Çalışır (transaction içinde)
```

**Çözüm:** Session kipi gerektiren özellikler için doğrudan PostgreSQL bağlantısı kullanın (port 5432).

### 15.3 Pool Boyutu Optimizasyonu

```sql
-- PgBouncer yönetim konsolu (takma ad: pb-admin)
psql -h /var/run/pgbouncer -p 6432 -U postgres pgbouncer

SHOW POOLS;
-- cl_active: Aktif istemciler
-- cl_waiting: Bekleyen (pool_size yetersiz!)
-- sv_active: Aktif PG bağlantıları
-- sv_idle: Hazır PG bağlantıları

SHOW STATS;
-- avg_query_time: Ortalama sorgu süresi
-- avg_wait_time: Havuzda bekleme süresi
```

`cl_waiting > 0` ise `pool_size` artırın:
```ini
# /etc/pgbouncer/pgbouncer.ini
[databases]
mydb = host=10.10.0.43 port=5432 pool_size=30
```

### 15.4 PgBouncer Logları

```bash
journalctl -u pgbouncer -f

# Bağlantı havuzunun tükenmesi
# "ERROR pooler error: no more connections allowed (max_client_conn)"
# Çözüm: max_client_conn artır

# Kullanıcı kimlik doğrulama hatası
# "ERROR auth failed: user appuser"
# Çözüm: userlist.txt'de kullanıcının parola özetini (hash) güncelle
```

---

## 16. Aksaklık Giderme

### 16.1 Sık Karşılaşılan Hatalar

| Hata | Neden | Çözüm |
|------|-------|-------|
| `FATAL: role "appuser" does not exist` | Kullanıcı yok | CREATE ROLE |
| `FATAL: password authentication failed` | Yanlış parola | ALTER ROLE ... PASSWORD |
| `ERROR: deadlock detected` | Çapraz kilit | İşlem sırasını düzenle |
| `ERROR: canceling statement due to conflict with recovery` | Replikadaki sorgu WAL uygulamasıyla çakışıyor | `hot_standby_feedback=on` |
| `ERROR: out of shared memory` | max_locks_per_transaction | max_locks artır |
| `FATAL: all connection slots are in use` | max_connections doldu | PgBouncer pool_size düşür |
| `ERROR: could not write to file "pg_wal/...": No space left` | WAL diski doldu | Disk temizle, max_wal_size azalt |
| `ERROR: io_uring not supported` | Kernel/SELinux | `io_method=worker` yap |
| 10-dcs deneme çalıştırmasında (dry-run) 2420MB ile 2421MB arası gibi sahte boyut farkı | MemTotal değerinin sunucu yeniden başlatmaları arasında oynaması (hesaplama gürültüsü) | `dcs_size_tolerance_pct` (varsayılan %1) süzer - bkz. bölüm 16.6 |
| Sıralı yeniden başlatmada replika tekrar tekrar yeniden başlıyor | controldata değerine bağlı parametre DÜŞÜRÜLÜRKEN yanlış sıra | ÖNCE lideri yeniden başlat - bkz. bölüm 16.6 |
| pgbench: `remaining connection slots are reserved` | Test bağlantı havuzunu atlayıp doğrudan PG'ye gidiyor olabilir | Testi 6432/6433'e yönlendir; yük gerçekten doğrudan PG'ye gidecekse `auto_tune_target_conn` - bkz. bölüm 16.6, bölüm 21.4 |

### 16.2 Lock Analizi

> **UYARI:** `pg_terminate_backend` - bloklayan oturumun bağlantısını keser; açık işlemi geri alınır. Canlı sistemde onaysız çalıştırmayın.

```sql
-- Kilitler (ağaç görünümü)
SELECT blocked.pid AS blocked_pid,
       blocked.query AS blocked_query,
       blocking.pid AS blocking_pid,
       blocking.query AS blocking_query,
       now() - blocked.query_start AS wait_time
FROM pg_catalog.pg_locks bl
JOIN pg_catalog.pg_stat_activity blocked ON bl.pid = blocked.pid
JOIN pg_catalog.pg_locks l2
    ON bl.transactionid = l2.transactionid AND bl.pid != l2.pid
JOIN pg_catalog.pg_stat_activity blocking ON l2.pid = blocking.pid
WHERE NOT bl.granted
ORDER BY wait_time DESC;

-- Kilit türleri
SELECT pid, mode, locktype, relation::regclass AS table_name,
       granted, waitstart
FROM pg_locks
WHERE NOT granted
  AND locktype = 'relation';

-- Bloklayan transaction'ı sonlandır
SELECT pg_terminate_backend(blocking_pid);
```

```bash
# Takma ad
pg-locks
```

### 16.3 Replica'da Query Conflict

```sql
-- Replikada uzun sorgular WAL uygulamasını (replay) geciktiriyor
-- Belirti: "canceling statement due to conflict with recovery"

-- Çözüm 1: hot_standby_feedback (lidere geri bildir)
-- inventory/group_vars/all/vars.yml:
-- pg_hot_standby_feedback: "on"   # Zaten on

-- Çözüm 2: max_standby_streaming_delay artır
-- pg_max_standby_streaming_delay: "60s"   # Varsayılan 30s

-- Çözüm 3: WAL arşivden oynatılıyorsa max_standby_archive_delay artır
-- (streaming karşılığı Çözüm 2'deki max_standby_streaming_delay'dir)
-- DCS üzerinden (pt-config-edit):
-- max_standby_archive_delay: '60s'  -- çakışan sorgu bitsin diye replay en çok bu kadar bekletilir
```

### 16.4 io_uring Sorun Giderme

```bash
# PG 18 io_uring günlük denetimi
journalctl -u patroni | grep -i "io_uring"

# Çekirdek denetim (audit) günlüğü
ausearch -m AVC -ts recent | grep io_uring

# SELinux io_uring boolean'ı bu ilkede (policy) YOKTUR (RHEL 9.8):
#   getsebool domain_can_use_io_uring çıktısı: "Error getting active value"
# io_uring'in engellendiğinden şüpheleniyorsanız yukarıdaki ausearch AVC kaydına bakın

# io_method OTURUMDA DEĞİŞTİRİLEMEZ (context=postmaster - yeniden başlatma ister):
#   ERROR: parameter "io_method" cannot be changed without restarting the server
# Değişiklik DCS üzerinden yapılır (sıralı yeniden başlatma gerekir):
pt-config-edit    # parameters: io_method: "worker"
```

### 16.5 Yüksek Gecikme Analizi

```sql
-- pg_stat_statements ile gecikme analizi
SELECT query,
       calls,
       round(mean_exec_time::numeric, 2) AS avg_ms,
       round(stddev_exec_time::numeric, 2) AS std_ms,
       round(max_exec_time::numeric, 2) AS max_ms,
       rows / calls AS rows_per_call
FROM pg_stat_statements
WHERE calls > 100
  AND mean_exec_time > 100
ORDER BY mean_exec_time DESC
LIMIT 20;

-- Bekleme olayları (wait events) analizi
SELECT wait_event_type, wait_event, count(*)
FROM pg_stat_activity
WHERE state = 'active'
GROUP BY wait_event_type, wait_event
ORDER BY count DESC;
```

### 16.6 Parametre Yakınsaması ve Kapasite Testi Sorunları

**Belirti 1 - 10-dcs deneme çalıştırmasında (dry-run) sahte boyut farkı:** temiz kurulumda bile
fark tablosunda `shared_buffers 2420MB -> 2421MB [RESTART]` gibi 1-2 MB'lık
bir öneri görünüyor.

- **Neden:** `auto_tune` değerleri Ansible'ın topladığı RAM bilgisinden
  türetir; `MemTotal` sunucu yeniden başlatmaları arasında birkaç MB oynar
  (crashkernel ve çekirdek için ayrılan bellek) - bu gerçek bir ayar
  değişikliği değil, hesaplama gürültüsüdür.
- **Çözüm:** `dcs_size_tolerance_pct` (varsayılan `1`) bu farkları
  kendiliğinden süzer; temiz kurulumda deneme çalıştırması (dry-run)
  "Değişiklik yok" der. Birebir kıyas isteniyorsa
  `-e dcs_size_tolerance_pct=0` verin. Tolerans yalnız boyut türündeki
  (kB/MB/GB/TB) değerlere uygulanır; int/bool
  değerler her zaman birebir kıyaslanır (bkz. bölüm 2.4).

**Belirti 2 - değer düşürülürken sıralı yeniden başlatma takılıyor:**
`max_connections` gibi bir parametre DÜŞÜRÜLDÜKTEN sonra replika yeniden
başlatılıyor ama "Pending restart" bayrağı temizlenmiyor; yeniden başlatma
döngüsü tekrarlanıp zaman aşımına uğruyor.

- **Neden:** controldata değerine bağlı 5 parametrede (`max_connections`,
  `max_prepared_transactions`, `max_locks_per_transaction`,
  `max_worker_processes`, `max_wal_senders`) replikadaki bayrak, lider yeni
  (düşük) değerle yeniden başlatılıp `XLOG_PARAMETER_CHANGE` WAL kaydı
  replikaya ulaşmadan temizlenemez (Patroni `effective_configuration`
  davranışı).
- **Çözüm:** ÖNCE lideri, sonra replikaları yeniden başlatın.
  `10-dcs-guncelle.yml` ve ortak betik
  (`roles/patroni/files/patroni-rolling-restart.py`) bu sırayı otomatik
  uygular; elle müdahalede bölüm 2.4'teki sıraya uyun.

**Belirti 3 - pgbench `remaining connection slots are reserved` /
`too many clients`:** yüksek istemci sayılı kapasite testinde bağlantı
hatası alınıyor. Önce testin NEREYE bağlandığını ayırt edin:

> **UYARI:** `pgbench` - kapasite testi yoğun CPU/IO/bağlantı yükü üretir ve çalışan uygulamayı yavaşlatır. Canlı sistemde onaysız çalıştırmayın.

- **Test PgBouncer portuna (6432/6433) yapılıyorsa** bu hata normalde
  görülmez: havuz istemcileri kendi üzerinde tutar, arka uca (PostgreSQL'e)
  yalnız `pool_size` kadar bağlantı açılır (6432'de 200'den fazla istemci
  sorunsuz çalıştı - laboratuvar testi). Hata görülüyorsa `max_client_conn`
  sınırına bakın (`SHOW POOLS;` / bölüm 15.4). Arka uçtaki boş bağlantı
  yeri (slot) sayısı, kabul edilebilecek istemci sayısını GÖSTERMEZ.
- **Test doğrudan PG'ye (5432) yapılıyorsa** `pg_max_connections: 250`
  sınırına ulaşılmıştır - bu bilinçli bir tasarım kararıdır (bkz. bölüm
  21.4). Gerçekten bağlantı havuzunu atlayan bir iş yükü sınanacaksa
  `auto_tune_target_conn` ile hedefi tanımlayıp `10-dcs-guncelle.yml` ile
  uygulayın; aksi halde testi havuz portuna yönlendirin.

---

## 17. pgbench ile Performans Testi

> **UYARI:** `pgbench` (ve onu çalıştıran `--tags test`) - kümede yoğun CPU, I/O ve WAL yükü üretir; `-i` pgbench test tablolarını silip yeniden oluşturur; çalışan uygulamayı yavaşlatabilir (etkinin büyüklüğü ölçülmedi). Canlı sistemde onaysız çalıştırmayın.

### 17.1 Otomatik Test (Ansible)

```bash
ansible-playbook playbooks/patroni-infra-kur.yml --tags test
ls -lt reports/pgbench-*.txt | head -1
```

### 17.2 Manuel pgbench

```bash
# pgbench kurulumu
dnf install -y postgresql18   # pgbench dahil

# Test veritabanı hazırla (scale=10 ile ~1.5M satır)
pgbench -h 10.10.0.43 -p 6432 -U postgres -i -s 10 pgbenchdb

# Temel test (okuma-yazma)
pgbench -h 10.10.0.43 -p 6432 -U postgres \
  -c 20 -j 4 -T 60 -P 5 pgbenchdb

# Salt okunur test (replika üzerinden)
pgbench -h 10.10.0.43 -p 6433 -U postgres \
  -c 50 -j 8 -T 60 -S pgbenchdb   # -S = yalnız SELECT

# Büyük ölçekli test
pgbench -h 10.10.0.43 -p 6432 -U postgres \
  -c 100 -j 16 -T 300 -P 10 pgbenchdb 2>&1 | tee /tmp/pgbench-$(date +%F).txt
```

> **Havuz üzerinden yapılan testin yorumlanması:** 6432/6433 PgBouncer
> portlarıdır - pgbench istemcileri havuzda tutulur, PostgreSQL'e yalnız
> `pool_size` kadar bağlantı açılır. `-c` değeri PG `max_connections`'ı
> aşabilir; bu normaldir ve arka uçtaki boş bağlantı yeri (slot) sayısı,
> kabul edilebilecek istemci sayısını göstermez (6432'de 200'den fazla
> istemci sorunsuz çalıştı - laboratuvar testi).
> Ayrıntı ve bağlantı zinciri: bölüm 21.4; hata alırsanız: bölüm 16.6 Belirti 3.

### 17.3 pgbench Çıktı Analizi

```
latency average = 15.3 ms     # Ortalama gecikme (< 10ms OLTP için iyi)
initial connection time = 3.5 ms
tps = 1307.2                  # TPS (transactions/second)
```

**Karşılaştırma kriterleri:**
| Metrik | İyi | Orta | Kötü |
|--------|-----|------|------|
| TPS (20 istemci, scale=10) | > 2000 | 500-2000 | < 500 |
| Ortalama gecikme | < 10ms | 10-50ms | > 50ms |
| Maksimum gecikme | < 200ms | 200ms-1s | > 1s |

### 17.4 io_uring vs worker Karşılaştırma

> **UYARI:** `patronictl restart` (`io_method` değişikliği yeniden başlatma ister) - PostgreSQL yeniden başlar, bağlantılar kopar, kısa süreli kesinti olur. Canlı sistemde onaysız çalıştırmayın.

```bash
# io_uring ile
pgbench -h 10.10.0.43 -p 6432 -U postgres -c 50 -j 8 -T 120 pgbenchdb
# io_method=io_uring iken TPS kaydını al

# io_uring'i kapat (DCS üzerinden pt-config-edit ile io_method: worker)
# patronictl restart
pgbench -h 10.10.0.43 -p 6432 -U postgres -c 50 -j 8 -T 120 pgbenchdb
# io_method=worker iken TPS kaydını al
# Fark: io_uring genellikle %10-40 daha yüksek TPS
```

---

## 18. Bakım Takvimi

### Günlük (Otomatik)

- autovacuum, autovacuum analyze (PostgreSQL yönetir)
- etcd anlık görüntüsü (snapshot; cron, 04:00)
- Günlük dosyalarının döndürülmesi (logrotate)

### Haftalık (DBA)

> **UYARI:** `vacuumdb -a -z --analyze-only` - tüm veritabanlarındaki tüm tabloları ANALYZE eder; okuma I/O'su ve CPU yükü üretir (etkisi ölçülmedi). Canlı sistemde onaysız çalıştırmayın.

```bash
# Küme genel sağlığı
infra-services && pt-list && etcd-health

# Yavaş sorgu raporu
sudo -u postgres psql -c "
SELECT calls, round(mean_exec_time::numeric,2) avg_ms,
       left(query,80) FROM pg_stat_statements
ORDER BY total_exec_time DESC LIMIT 20;" | tee reports/weekly-slow-$(date +%F).txt

# İstatistik güncelle
sudo -u postgres vacuumdb -a -z --analyze-only

# Transaction ID yaşı kontrolü
pg-txid-age

# Disk doluluğu
infra-disk
```

### Aylık (DBA)

> **UYARI:** `etcdctl defrag --cluster` - defrag sırasında ilgili etcd üyesi istekleri bloklar; Patroni'nin DCS erişimi gecikebilir (etkisi ölçülmedi). `--tags test` pgbench yükü üretir (bkz. bölüm 17 uyarısı). Canlı sistemde onaysız çalıştırmayın.

```bash
# Tam sağlık raporu
ansible-playbook playbooks/patroni-infra-kur.yml --tags health

# etcd defrag (oturum kabuğunda sertifika ortam değişkenleri hazırdır: ETCDCTL_CACERT/CERT/KEY)
etcdctl --endpoints="$ETCD_ENDPOINTS" defrag --cluster

# pgbench performans testi
ansible-playbook playbooks/patroni-infra-kur.yml --tags test

# Şişmiş tablo kontrolü (dead_pct > 10 olanlar)
sudo -u postgres psql -d mydb -c "
SELECT relname, n_dead_tup,
       round(n_dead_tup::numeric*100/nullif(n_live_tup+n_dead_tup,0),2) AS dead_pct
FROM pg_stat_user_tables WHERE n_dead_tup > 1000
ORDER BY dead_pct DESC;"

# Kullanılmayan index'ler
sudo -u postgres psql -d mydb -c "
SELECT indexrelname, pg_size_pretty(pg_relation_size(indexrelid))
FROM pg_stat_user_indexes WHERE idx_scan=0
ORDER BY pg_relation_size(indexrelid) DESC;"
```

### Yıllık (DBA)

```bash
# pg_upgrade (ana sürüm geçişi - ayrı prosedür)
# SSL sertifika yenileme (etkinse)
# Kullanıcı parolalarının son kullanma tarihi kontrolü
sudo -u postgres psql -c "SELECT usename, valuntil FROM pg_user WHERE valuntil < NOW() + interval '30 days';"
```

---

## 19. SQL Şablonları Hızlı Başvuru

### Buffer Cache Hit Oranı

```sql
SELECT round(sum(heap_blks_hit)::numeric * 100 /
             sum(heap_blks_hit + heap_blks_read), 4) AS cache_hit_pct
FROM pg_statio_user_tables;
-- Hedef: > %99
```

```bash
# Takma ad
pg-cache-hit
```

### Tablo Boyutları

```sql
SELECT schemaname||'.'||tablename AS table,
       pg_size_pretty(pg_total_relation_size(schemaname||'.'||tablename)) AS total,
       pg_size_pretty(pg_relation_size(schemaname||'.'||tablename)) AS table_only
FROM pg_tables
WHERE schemaname = 'public'
ORDER BY pg_total_relation_size(schemaname||'.'||tablename) DESC;
```

### Bağlantı Dağılımı

```sql
SELECT datname, usename, client_addr, state, count(*)
FROM pg_stat_activity
GROUP BY datname, usename, client_addr, state
ORDER BY count DESC;
```

```bash
# Takma ad
pg-connections
```

### Replikasyon Gecikmesi

```sql
-- Liderde
SELECT client_addr,
       pg_size_pretty(sent_lsn - replay_lsn) AS lag_bytes,
       now() - reply_time AS last_reply_age,
       sync_state
FROM pg_stat_replication;
```

### WAL Üretim Hızı

```sql
SELECT round(wal_bytes / extract(epoch FROM (now() - stats_reset)) / 1024 / 1024, 2) AS wal_mb_per_sec
FROM pg_stat_wal;
```

```bash
# Takma ad
pg-wal-size
```

### pg_stat_io Özet (PG 18)

```sql
SELECT backend_type,
       sum(reads) AS total_reads,
       sum(writes) AS total_writes,
       sum(hits) AS buffer_hits,
       round(sum(read_time)::numeric, 2) AS read_ms
FROM pg_stat_io
GROUP BY backend_type
ORDER BY total_reads + total_writes DESC;
```

### Bloat Analizi

```sql
SELECT schemaname, relname,
       pg_size_pretty(pg_total_relation_size(schemaname||'.'||relname)) AS size,
       round(n_dead_tup::numeric * 100 / nullif(n_live_tup + n_dead_tup, 0), 2) AS dead_pct,
       n_live_tup, n_dead_tup
FROM pg_stat_user_tables
WHERE n_dead_tup > 5000
  OR round(n_dead_tup::numeric * 100 / nullif(n_live_tup + n_dead_tup, 0), 2) > 5
ORDER BY dead_pct DESC;
```

```bash
# Takma ad
pg-bloat
```

### Aktif Kilitler

```sql
SELECT blocked.pid AS blocked,
       blocking.pid AS blocking,
       blocked.usename,
       left(blocked.query, 80) AS blocked_query,
       left(blocking.query, 80) AS blocking_query,
       now() - blocked.query_start AS wait_time
FROM pg_stat_activity blocked
JOIN pg_stat_activity blocking
    ON blocking.pid = ANY(pg_blocking_pids(blocked.pid))
ORDER BY wait_time DESC;
```

```bash
# Takma ad
pg-locks
```

### PG 18 io_uring Etki Analizi

```sql
-- io_uring ile I/O profili
SELECT backend_type, object, context,
       reads, writes, hits,
       round(read_time::numeric / nullif(reads, 0), 3) AS avg_read_ms,
       round(write_time::numeric / nullif(writes, 0), 3) AS avg_write_ms
FROM pg_stat_io
WHERE reads + writes > 100
ORDER BY reads + writes DESC
LIMIT 15;
```

---

## 20. PostgreSQL İç Mimarisi

DBA olarak PostgreSQL'in nasıl çalıştığını anlamak, sorunları tanımlamak ve
performans kararları vermek için çok önemlidir.

### 20.1 Süreç Modeli

PostgreSQL çok süreçli (multi-process) bir mimari kullanır (iş parçacığı
değil). Her bağlantı için ayrı bir arka uç (backend) süreci oluşturulur.

```
postmaster (PID 1 — ana süreç)
├── background writer (bgwriter)    → dirty buffer'ları diske yazar
├── checkpointer                    → checkpoint işlemini yönetir
├── walwriter                       → WAL buffer'ı diske yazar
├── autovacuum launcher             → autovacuum worker'larını başlatır
│   ├── autovacuum worker
│   └── autovacuum worker
├── walsummarizer (PG 17+/18)       → WAL özet üretimi (artımlı yedek)
├── wal sender (Primary'de)         → Replica'lara WAL akışı gönderir
├── wal receiver (Replica'da)       → Primary'den WAL alır, uygular
├── logical replication launcher    → Mantıksal replikasyon worker'ları
└── backend (her bağlantı için ayrı süreç)
```

```bash
# Çalışan süreçleri gör
ps aux | grep postgres | grep -v grep

# Patroni süreç ağacı
systemctl status patroni
```

### 20.2 Bellek Yapısı

```
┌─────────────────────── SHARED MEMORY (tüm süreçler erişir) ────────────────┐
│  ┌───────────────────────────────────────────────────────────────────────┐  │
│  │  Shared Buffer Pool          ← shared_buffers (disk bloklarını önbellekler) │
│  └───────────────────────────────────────────────────────────────────────┘  │
│  ┌───────────────────────────────────────────────────────────────────────┐  │
│  │  WAL Buffers                 ← wal_buffers (WAL yazmadan önce tampon)      │
│  └───────────────────────────────────────────────────────────────────────┘  │
│  ┌───────────────────────────────────────────────────────────────────────┐  │
│  │  Lock Table + Clog + ...     ← transaction durumları, kilit bilgileri      │
│  └───────────────────────────────────────────────────────────────────────┘  │
└────────────────────────────────────────────────────────────────────────────┘

PER-BACKEND (her bağlantı kendi ayrı belleğini kullanır):
┌────────────────────────────────────────────────────────────────────────────┐
│  work_mem              → ORDER BY, GROUP BY, hash join, merge join           │
│  maintenance_work_mem  → VACUUM, REINDEX, CREATE INDEX, ALTER TABLE          │
│  temp_buffers          → Geçici tablolar (SET temp_buffers = '64MB')         │
└────────────────────────────────────────────────────────────────────────────┘

OS KERNEL (PG'nin görünür etmediği ama kullandığı):
┌────────────────────────────────────────────────────────────────────────────┐
│  effective_cache_size  → Planlayıcıya verilen ipucu (shared_buffers + OS page cache) │
│  (Bu değer PG'nin gerçekten kullandığı değil, planlayıcıya söylediği tahmin)         │
└────────────────────────────────────────────────────────────────────────────┘
```

**Kural:** `shared_buffers + (max_connections x work_mem x 4) < Toplam RAM x 0.80`

### 20.3 MVCC (Multi-Version Concurrency Control)

Yazanlar okuyanları, okuyanlar da yazanları engellemez.

```sql
-- Her satırın gizli MVCC alanları
SELECT ctid,       -- Fiziksel konum (blok, offset)
       xmin,       -- Bu satırı oluşturan transaction ID
       xmax,       -- Silen/güncelleyen transaction ID (0=aktif)
       cmin, cmax, -- Komut kimlikleri (command ID)
       * FROM my_table LIMIT 5;

-- Ölü satır (dead tuple, MVCC artıkları) durumu
SELECT relname,
       n_live_tup,
       n_dead_tup,
       round(n_dead_tup * 100.0 / nullif(n_live_tup + n_dead_tup, 0), 2) AS dead_pct,
       last_autovacuum,
       last_autoanalyze
FROM pg_stat_user_tables
ORDER BY n_dead_tup DESC
LIMIT 20;
-- dead_pct > 10 ise VACUUM gerekebilir
-- VACUUM ölü satırları temizler; VACUUM FULL disk alanını geri kazandırır ama tabloyu kilitler
```

### 20.4 WAL Mimarisi

```
Yazma akışı:
Backend → WAL Buffer ──(walwriter)──→ WAL Dosyaları ──(bgwriter/checkpoint)──→ Veri Dosyaları
                                      /var/lib/pgwal/
                                      000000010000000000000001 (her segment 16MB)
                                                 │
                                                 ▼
                                         WAL Sender ──→ Replica WAL Receiver
```

```sql
-- WAL üretim hızı (toplam)
SELECT pg_size_pretty(wal_bytes) AS total_wal,
       round(wal_bytes / extract(epoch FROM (now() - stats_reset)) / 1024 / 1024, 2) AS mb_per_sec
FROM pg_stat_wal;

-- Segment sayısı
SELECT count(*) AS wal_segments,
       pg_size_pretty(count(*) * 16 * 1024 * 1024) AS total_size
FROM pg_ls_waldir();

-- Anlık WAL konumu
SELECT pg_current_wal_lsn(),
       pg_walfile_name(pg_current_wal_lsn()) AS current_segment;
```

### 20.5 Shared Buffer Pool ve Cache İzleme

> **UYARI:** `pg_buffercache` sorguları - tüm shared_buffers'ı tarar; büyük `shared_buffers` değerinde uzun sürebilir ve yük üretebilir (etkisi ölçülmedi). Canlı sistemde onaysız çalıştırmayın.

```sql
-- pg_buffercache kurulumu (bir kez)
CREATE EXTENSION IF NOT EXISTS pg_buffercache;

-- Hangi tablolar tampon havuzunda (buffer pool)?
SELECT c.relname,
       count(*) AS buffers,
       pg_size_pretty(count(*) * 8192::bigint) AS size_in_cache,
       round(count(*) * 8192.0 / nullif(pg_relation_size(c.oid), 0) * 100, 1) AS pct_cached
FROM pg_buffercache b
JOIN pg_class c ON b.relfilenode = pg_relation_filenode(c.oid)
WHERE c.relkind IN ('r', 'i')   -- tablo veya index
GROUP BY c.oid, c.relname
ORDER BY buffers DESC
LIMIT 20;

-- Toplam tampon kullanımı
SELECT pg_size_pretty(count(*) * 8192::bigint) AS used_buffer,
       round(count(*) * 100.0 / (
         SELECT setting::bigint FROM pg_settings WHERE name = 'shared_buffers'
       ), 2) AS pct_used
FROM pg_buffercache
WHERE relfilenode IS NOT NULL;

-- Tampon önbelleği kullanım özeti (kirli ve temiz tamponlar)
SELECT CASE usagecount
         WHEN 0 THEN 'unused'
         WHEN 1 THEN 'low'
         WHEN 2 THEN 'medium'
         WHEN 3 THEN 'hot'
         ELSE 'very hot'
       END AS usage_class,
       isdirty,
       count(*) AS buffers
FROM pg_buffercache
GROUP BY usagecount, isdirty
ORDER BY usagecount;
```

**İpucu:** `pct_cached = 100` olan tablolar tamamen bellektedir; bu iyidir. `0`'a yakın olan tablolar için shared_buffers artırmak veya sık erişilen (hot) veriyi küçültmek gerekebilir.

### 20.6 TOAST (Büyük Nesne Depolama)

TOAST (The Oversized-Attribute Storage Technique), 8KB blok sınırını aşan değerleri ayrı bir tabloya taşır.

```sql
-- TOAST depolama stratejileri:
-- PLAIN:    sıkıştırma/taşıma yok (küçük sabit uzunluklu tipler: int, float)
-- EXTENDED: sıkıştır, gerekirse taşı (varsayılan, text/jsonb için)
-- EXTERNAL: sıkıştırma yok, doğrudan taşı (regex gibi işlemlerde erişim hızlıdır)
-- MAIN:     önce sıkıştır, zorunluysa taşı

-- Sütun TOAST stratejisini değiştir
ALTER TABLE documents ALTER COLUMN content SET STORAGE EXTENDED;
ALTER TABLE events ALTER COLUMN raw_payload SET STORAGE EXTERNAL;  -- Regex kullanılacaksa

-- Hangi tablonun TOAST tablosu büyük?
SELECT c.relname AS table_name,
       pg_size_pretty(pg_relation_size(c.reltoastrelid)) AS toast_size,
       pg_size_pretty(pg_relation_size(c.oid)) AS table_size
FROM pg_class c
WHERE c.relkind = 'r'
  AND c.reltoastrelid > 0
  AND pg_relation_size(c.reltoastrelid) > 0
ORDER BY pg_relation_size(c.reltoastrelid) DESC
LIMIT 10;

-- Mevcut TOAST stratejilerini gör
SELECT attname, attstorage
FROM pg_attribute
WHERE attrelid = 'documents'::regclass
  AND attnum > 0;
-- p=PLAIN, e=EXTENDED, x=EXTERNAL, m=MAIN
```

### 20.7 Tablespace Yönetimi

> **UYARI:** `ALTER TABLE/INDEX ... SET TABLESPACE` ve `ALTER DATABASE ... SET TABLESPACE` - nesneyi yeni konuma fiziksel olarak kopyalar ve kopya boyunca ACCESS EXCLUSIVE kilit tutar (tablo/index erişilemez; `ALTER DATABASE` için veritabanında başka bağlantı olmamalıdır); yoğun I/O üretir. Canlı sistemde onaysız çalıştırmayın.

```sql
-- Tablespace oluştur (farklı disk veya dizin için)
CREATE TABLESPACE fast_nvme LOCATION '/mnt/nvme/postgresql';
CREATE TABLESPACE archive LOCATION '/mnt/hdd/postgresql';

-- Tablespace listesi
SELECT spcname,
       pg_size_pretty(pg_tablespace_size(spcname)) AS size,
       pg_tablespace_location(oid) AS location
FROM pg_tablespace
WHERE spcname NOT IN ('pg_default', 'pg_global');

-- Tabloyu farklı tablespace'e taşı (tabloyu kilitler)
ALTER TABLE large_table SET TABLESPACE fast_nvme;

-- Index'i farklı tablespace'e koy (CONCURRENT - kilitlemez)
CREATE INDEX CONCURRENTLY idx_orders_date
    ON orders(created_at)
    TABLESPACE fast_nvme;

-- Mevcut index'i taşı
ALTER INDEX idx_orders_date SET TABLESPACE fast_nvme;

-- Veritabanının varsayılan tablespace'ini değiştir
ALTER DATABASE mydb SET TABLESPACE fast_nvme;

-- Tablespace'deki nesneler
SELECT relname, relkind, pg_size_pretty(pg_relation_size(oid))
FROM pg_class
WHERE reltablespace = (SELECT oid FROM pg_tablespace WHERE spcname = 'fast_nvme');
```

---

## 21. Bağlantı Yönetimi - İleri Seviye

### 21.1 max_connections Formülü

```
Formül (PgBouncer olmadan):
  max_connections = (RAM_GB x 1000 / work_mem_MB) x 0.25

Örnekler:
  4 GB  RAM, work_mem=16MB:  (4x1000/16) x 0.25 = 62,   100-150 kullan
  8 GB  RAM, work_mem=16MB:  (8x1000/16) x 0.25 = 125,  150-200 kullan
  16 GB RAM, work_mem=16MB:  (16x1000/16) x 0.25 = 250, 200-300 kullan
  32 GB RAM, work_mem=16MB:  (32x1000/16) x 0.25 = 500, 300-500 kullan

PgBouncer ile (önerilen):
  PostgreSQL max_connections: 100-250 (düşük tutun; bu kümede 250)
  PgBouncer max_client_conn: 1000-5000 (uygulama ihtiyacına göre)
  PgBouncer default_pool_size: max_pg_conn / (db_sayısı x user_sayısı)
```

```sql
-- Bağlantı limitine yaklaşıyor mu?
SELECT
  count(*) AS current,
  (SELECT setting::int FROM pg_settings WHERE name='max_connections') AS max_conn,
  (SELECT setting::int FROM pg_settings WHERE name='superuser_reserved_connections') AS reserved,
  round(count(*) * 100.0 /
        (SELECT setting::int FROM pg_settings WHERE name='max_connections'), 2) AS pct
FROM pg_stat_activity;

-- Kullanıcı başına bağlantı
SELECT usename, count(*), max(now()-query_start) AS longest
FROM pg_stat_activity
WHERE pid != pg_backend_pid()
GROUP BY usename
ORDER BY count DESC;
```

### 21.2 Idle In Transaction - En Tehlikeli Durum

`idle in transaction` bağlantılar:
- Tablo kilitlerini tutar; bu yüzden VACUUM, DDL ve autovacuum engellenir
- Eski satır sürümlerinin temizlenmesini engeller (en eski işlem ilerlemediği için VACUUM ölü satırları silemez); tablolar şişer

> **UYARI:** `pg_terminate_backend()` - hedef oturumları sonlandırır; açık transaction'lar geri alınır, uygulama bağlantı hatası alır. Canlı sistemde onaysız çalıştırmayın.

```sql
-- Tehlikeli idle in transaction bağlantıları
SELECT pid, usename, datname,
       now() - xact_start AS txn_age,
       wait_event_type, wait_event,
       left(query, 100) AS last_query
FROM pg_stat_activity
WHERE state = 'idle in transaction'
ORDER BY txn_age DESC;

-- 5 dakikadan uzun idle in transaction oturumlarını sonlandır
SELECT pg_terminate_backend(pid)
FROM pg_stat_activity
WHERE state = 'idle in transaction'
  AND now() - xact_start > interval '5 minutes';
```

```bash
# Otomatik temizleme (DCS üzerinden)
pt-config-edit
# parameters: idle_in_transaction_session_timeout: '5min'
pt-reload
```

### 21.3 PgBouncer Boyutlandırma Formülü

```ini
# Formül:
# max_client_conn = Uygulamanın açabileceği maksimum bağlantı
# default_pool_size = PostgreSQL max_connections / (veritabanı_sayısı x kullanıcı_sayısı)

# Örnek: 200 PG bağlantısı, 5 uygulama kullanıcısı, 2 veritabanı:
default_pool_size = 20    # 200 / (5 x 2) = 20
max_client_conn = 1000    # Uygulamanın açabileceği toplam bağlantı
reserve_pool_size = 5     # Ani yük artışı için yedek (pool_size'a ek)
reserve_pool_timeout = 3  # Yedek havuza geçiş süresi (saniye)

# Havuz kipi seçimi:
# transaction: OLTP uygulamaları için (varsayılan)
# session:     LISTEN/NOTIFY, prepared statement, SET kullanan uygulamalar
# statement:   Çok basit okuma sorguları (canlı ortamda nadiren uygun)
pool_mode = transaction
```

```sql
-- cl_waiting > 0 ise havuz yetersizdir; default_pool_size artırılır
-- sv_idle çok fazlaysa havuz aşırı büyüktür; azaltılır
psql -h /var/run/pgbouncer -p 6432 -U postgres pgbouncer -c "SHOW POOLS;"
```

### 21.4 Bağlantı Zinciri ve Kapasite Testinin Yorumlanması

Bu kümede uygulama trafiği PostgreSQL'e üç katmanlı zincirden ulaşır:

```
Uygulama ──► PgBouncer (6432 yazma / 6433 okuma — transaction pooling)
         ──► HAProxy  (5432 yazma / 5433 okuma — leader/replika yönlendirme)
         ──► PostgreSQL (5432)
```

(Kaynak: `inventory/group_vars/all/vars.yml` port tanımları;
`roles/pgbouncer/templates/pgbouncer.ini.j2` içinde `[databases]
* = host=127.0.0.1 port=<haproxy_write_port>`.)

**`pg_max_connections: 250` BİLİNÇLİ BİR TASARIM KARARIDIR.** 5000 eşzamanlı
istemci hedefi PostgreSQL bağlantı sayısıyla değil, PgBouncer **transaction
pooling** ile karşılanır: her SQL transaction'ı için havuzdan bağlantı
alınıp bırakılır; `max_client_conn` istemci üst sınırını (auto_tune ile
hesaplanır; yedek değer 1000), `default_pool_size` arka uca açılan bağlantı
sayısını (yedek değer 25) belirler. PG tarafında az sayıda ve sürekli
kullanılan bağlantı; daha az arka uç süreci, daha az bellek ve daha
öngörülebilir bir `work_mem` bütçesi demektir.

**Havuz üzerinden yapılan kapasite/pgbench testi nasıl yorumlanır:**

- Test PgBouncer portuna yapılırken PostgreSQL'deki boş bağlantı yeri
  (slot) sayısı **kabul edilebilecek istemci sayısını göstermez** -
  istemcileri havuz kendi üzerinde tutar. `pg_stat_activity`'de yalnız
  `pool_size` kadar arka uç süreci görürsünüz; istemci sayısını
  `SHOW POOLS;` (`cl_active`/`cl_waiting`) gösterir.
- 200'den fazla pgbench istemcisi 6432'de sorunsuz çalışır
  (laboratuvar testi) - PG `max_connections`'ı artırmak GEREKMEZ.
- Havuzda kuyruk oluşuyorsa (`cl_waiting > 0`, `avg_wait_time` artıyor)
  çözüm yine PG bağlantı sayısını artırmak değil, önce
  `default_pool_size`/`max_client_conn` dengesini ayarlamaktır (bkz. bölüm
  21.3).

**`max_connections` değerini artırmak yalnız bağlantı havuzunu ATLAYIP
doğrudan PG'ye bağlanan iş yükleri için gerekir** (örn. session kipini
zorunlu kılan uygulama, ayrı raporlama kümesi). Bunun için elle değer
seçmek yerine
`auto_tune_target_conn` kullanın (`roles/auto_tune/defaults/main.yml`):

| Ayar | Davranış |
|------|----------|
| `auto_tune_target_conn: 0` | Kapalı (varsayılan) - vars.yml'deki `pg_max_connections` geçerlidir |
| `auto_tune_target_conn: N` (>0) | `pg_max_connections` = (N + `auto_tune_target_conn_headroom` [30]) **10'un katına YUKARI yuvarlanır** - [RESTART] gerektirir; work_mem/pgbouncer hesapları bu değeri kullanır |

- Pay (headroom, 30); patroni, izleme, superuser ve yönetim bağlantıları için ayrılır.
- **Replikada `max_connections` liderdekinden KÜÇÜK OLAMAZ** - DCS üzerinden
  yapılan değişiklik tüm üyelere aynı değeri uyguladığı için bu kural
  kendiliğinden korunur (doğru davranış).
- Değişikliği çalışan kümeye `10-dcs-guncelle.yml` ile uygulayın (bkz. bölüm 2.4);
  `max_connections` DÜŞÜRÜLÜRKEN sıralı yeniden başlatma önce lider kuralına uyar.

> **UYARI:** `10-dcs-guncelle.yml` ile `max_connections` değişikliği - [RESTART] gerektirir; sıralı yeniden başlatma sırasında bağlantılar kopar, lider değişir ve kısa bir kesinti olur. Canlı sistemde onaysız çalıştırmayın.

### 21.5 Sürekli Yazma Testinde İki Rejim - Depolama Yazma Önbelleği

**Belirti:** pgbench yazma testi ilk 60-80 saniye yüksek TPS verir
(örn. 11.5k @ 17ms), sonra TPS **kalıcı olarak** yarıdan fazla düşer
(örn. 4.85k @ 41ms) ve testin sonuna kadar orada kalır. Testler arasına
okuma ağırlıklı bir süre girince bu davranış sıfırlanır (bir sonraki yazma testi
yine "hızlı" başlar).

**Kök neden (laboratuvar analizi, quorum `ANY 1` kümesi):** Sanal makinenin
ya da ana makinenin depolamasındaki yazma önbelleği (~300-350MB) ilk yoğun
yazmayı karşılar; önbellek dolunca gerçek cihazın senkron yazma gecikmesi
ortaya çıkar (ölçülen: fsync başına ~1.7ms'den ~6.7ms'ye). `IPC:SyncRep` ve
`LWLock:WALWrite` beklemeleri her iki fazda da baskındır (yavaş fazda YENİ
bir bekleme türü çıkmaz - commit yolundaki aynı beklemeler uzar); `pg_stat_replication.flush_lag` hızlı fazda 0-1ms iken
yavaş fazda tüm replikalarda 7-10ms'ye çıkar.

**Tanı sırası** (diğer olası nedenleri elemeden depolamayı suçlamayın):

1. Checkpoint mi? Lider günlüğündeki `checkpoint starting` zamanı TPS'in
   düştüğü anla eşleşiyor mu (PG15+ `log_checkpoints` varsayılan olarak açıktır).
2. Replika restartpoint mi? Replika günlüklerinde `restartpoint starting` aranır.
3. Autovacuum mu? `ALTER TABLE <t> SET (autovacuum_enabled=off)` ile testi
   yeniden çalıştırın (testten sonra `RESET` etmeyi unutmayın); düşüş
   sürüyorsa neden autovacuum değildir.
4. Havuz kuyruğu mu? Gecikme x TPS değeri istemci sayısına yakınsa kuyruk
   yoktur, işlem gecikmesinin kendisi artmıştır (Little yasası).
5. Depolama sondası (PostgreSQL boştayken, hedef: WAL dosya sistemi):

> **UYARI:** `dd ... oflag=dsync` sondası - WAL dosya sistemine yaklaşık 1.4 GB senkron yazma yapar; WAL diskinde yer kaplar ve çalışan veritabanında commit gecikmesini artırır. Yalnız PostgreSQL boştayken çalıştırın; canlı sistemde onaysız çalıştırmayın. Yazma ağırlıklı `pgbench` testleri için bkz. bölüm 17 uyarısı.

```bash
# BENZERSİZ bloklarla pencereli dsync yazma - pencere başına MB/s izlenir.
# DİKKAT: aynı dosyanın üzerine yazmak önbelleği DOLDURMAZ (yanıltıcı
# biçimde hızlı ölçersiniz); seek ile dosyayı BÜYÜTEREK yazın. WAL dosya
# sisteminde boş alanı önceden kontrol edin (df -h), sonda dosyasını silin.
for w in $(seq 0 13); do
  dd if=/dev/zero of=/var/lib/pgwal/fsync_probe bs=8k count=12500 \
     seek=$((w*12500)) oflag=dsync conv=notrunc 2>&1 | tail -1
done; rm -f /var/lib/pgwal/fsync_probe
# Sağlıklı PLP'li NVMe: pencereler sabit kalır. Yazma önbellekli yavaş
# depolama: ilk pencereler hızlı, sonra kalıcı düşüş (~4.5'ten ~1.2 MB/s'ye).
```

**Sonuçların yorumu:**

- Kapasite planında **kararlı durumdaki** TPS esas alınır; ilk 60-80 sn
  yazma önbelleği yüzünden yanıltıcı biçimde yüksek çıkar. Yazma testlerini
  **en az 5 dk** çalıştırın.
- vars.yml'deki depolama varsayımları (`effective/maintenance_io_concurrency: 100`,
  `random_page_cost: 1.1` - SSD/sanal) sondayla doğrulanmalıdır - `lsblk`
  çıktısında ROTA=1 ve ~150 senkron IOPS gösteren platformda bu değerler
  gerçeği yansıtmaz (test platformu canlı ortamı temsil etmiyor olabilir;
  ikisi de aynıysa değerleri düşürün).
- `synchronous_commit=remote_write` gecikmeyi bir miktar düşürür ama
  karşılığında dayanıklılıktan ödün verilir - asıl çözüm depolama
  katmanındadır (PLP'li
  gerçek NVMe; bkz. `donanim-onerileri.md` bölüm 4).
- WAL'ın ayrı diske alınması (`separate_wal: true` - bu repoda varsayılan)
  doğru bir düzendir; ancak iki disk de aynı ana makine depolamasındaysa TPS
  düşüşünü TEK BAŞINA çözmez.

---

## 22. Row Level Security (RLS)

### 22.1 Temel RLS Yapılandırması

```sql
-- Tablo düzeyinde satır güvenliğini etkinleştir
ALTER TABLE orders ENABLE ROW LEVEL SECURITY;
ALTER TABLE orders FORCE ROW LEVEL SECURITY;  -- Tablo sahibi de politikaya uysun

-- Her kullanıcı sadece kendi siparişlerini görsün
CREATE POLICY orders_user_isolation ON orders
    FOR ALL
    TO app_role
    USING (user_id = current_setting('app.current_user_id')::int);

-- Yöneticiler her şeyi görsün
CREATE POLICY orders_admin_all ON orders
    FOR ALL
    TO admin_role
    USING (true);

-- Sadece okuma için politika
CREATE POLICY orders_readonly ON orders
    FOR SELECT
    TO readonly_role
    USING (status != 'deleted');

-- Politikaları listele
SELECT policyname, roles, cmd, qual, with_check
FROM pg_policies
WHERE tablename = 'orders';

-- Test (başka kullanıcı olarak)
SET ROLE app_user;
SET app.current_user_id = '42';
SELECT * FROM orders;  -- Sadece user_id=42 satırları gelir
RESET ROLE;
RESET app.current_user_id;
```

### 22.2 Performans Etkileri

RLS, her sorguya WHERE koşulu ekler. Büyük tablolarda index'lerin RLS koşullarını kapsadığından emin olun:

```sql
-- RLS politikası koşuluna index ekle
CREATE INDEX idx_orders_user_id ON orders(user_id)
    WHERE status != 'deleted';

-- EXPLAIN ile politika etkisini gör
EXPLAIN SELECT * FROM orders;
-- "Filter: (user_id = (current_setting('app.current_user_id'))::integer)"
```

---

## 23. Büyük Versiyon Yükseltme (Major Version Upgrade)

### 23.1 pg_upgrade ile Yükseltme

Örnek: PostgreSQL 16'dan 18'e yükseltme. Tüm veri kopyalanmadan yerinde dönüştürülür.

> **UYARI:** Bu prosedür tam kesintidir: `systemctl stop patroni` (tüm düğümlerde) kümeyi durdurur; `pg_upgrade --link` sonrası eski sürüme dönülemez; `rm -rf /var/lib/pgsql/16/data/* /var/lib/pgwal/*` replika verisini kalıcı olarak siler. Yedek almadan ve onay olmadan canlı sistemde çalıştırmayın.

```bash
# 1. Hazırlık - YENİ sürümün kurulumu (mevcut sürümü kaldırmayın)
dnf install -y postgresql18-server postgresql18

# 2. Yeni PostgreSQL veri dizinini oluşturma (Patroni dışında - sadece yükseltme için)
/usr/pgsql-18/bin/postgresql-18-setup initdb
# Geçici initdb - sonra silinecek

# 3. Patroni kümesini durdur (TÜM DÜĞÜMLERDE)
for node in patroni01 patroni02 patroni03; do
  ssh $node "systemctl stop patroni"
done

# 4. pg_upgrade denetimi (gerçek işlemden ÖNCE)
# (pg_upgrade root olarak çalışmaz; postgres kullanıcısıyla çalıştırılır)
sudo -u postgres /usr/pgsql-18/bin/pg_upgrade \
  -b /usr/pgsql-16/bin -B /usr/pgsql-18/bin \
  -d /var/lib/pgsql/16/data -D /var/lib/pgsql/18/data \
  --check   # Sadece uyumluluk kontrolü - değişiklik yapmaz

# 5. Yükseltme yalnız lider düğümde yapılır
# (bu örnekte patroni01).
# --link: hard link ile hızlıdır (geri dönebilmek için --clone tercih edilir)
su -s /bin/bash postgres -c "
  /usr/pgsql-18/bin/pg_upgrade \
    -b /usr/pgsql-16/bin \
    -B /usr/pgsql-18/bin \
    -d /var/lib/pgsql/16/data \
    -D /var/lib/pgsql/18/data \
    --link \
    -o '-c config_file=/etc/patroni/pg16.conf' \
    -O '-c config_file=/etc/patroni/pg18.conf'
"

# 6. Patroni yapılandırmasını güncelle
# /etc/patroni/patroni.yml içinde data_dir, bin_dir ve PG sürümünü güncelle

# 7. Lider düğümde Patroni'yi başlat
systemctl start patroni
pt-list   # Lider olmasını bekle

# 8. Replikaları yeniden klonla
# pg_upgrade sonrası replikalar uyumsuz olur - yeniden kurulum (reinit) şart
for node in patroni02 patroni03; do
  ssh $node "rm -rf /var/lib/pgsql/16/data/* /var/lib/pgwal/*"
  ssh $node "systemctl start patroni"   # Patroni klonlamayı kendiliğinden yapar
done
pt-list   # streaming olmasını bekle

# 9. Yükseltme sonrası istatistik güncelleme (önerilen)
/usr/pgsql-18/bin/vacuumdb -U postgres -a --analyze-in-stages

# 10. Eski sürümü kaldır (doğrulama sonrası)
# dnf remove -y postgresql16-server postgresql16
```

**Dikkat:** `--link` kipi hızlıdır ama yükseltme başarısız olursa 16'ya geri dönülemez.
Güvenli geri dönüş için `--clone` (CoW dosya sistemi) veya anlık görüntü (snapshot) kullanın.

### 23.2 pg_upgrade Uyumluluk Kontrolü

```bash
# Önceden kontrol et
# (pg_upgrade root olarak çalışmaz; postgres kullanıcısıyla çalıştırılır)
sudo -u postgres /usr/pgsql-18/bin/pg_upgrade \
  -b /usr/pgsql-16/bin -B /usr/pgsql-18/bin \
  -d /var/lib/pgsql/16/data -D /var/lib/pgsql/18/data \
  --check 2>&1 | tee /tmp/pg_upgrade_check.log

# Sorun çıkarabilecek şeyler:
# - Kullanıcı tanımlı veri tipleri
# - reg* tipler (regproc, regclass vb.) tablo sütunlarında kullanılmışsa
# - Contrib paketlerin yeni sürümde de kurulu olması gerekir
```

---

## 24. Kapasite Planlama

### 24.1 Büyüme Tahmini

> **UYARI:** `pgstattuple_approx()` - tabloları tarar; büyük tablolarda yoğun okuma I/O'su üretir (etkisi ölçülmedi). Canlı sistemde onaysız çalıştırmayın.

```sql
-- Veritabanı boyut artış hızı (pg_stat_database - stats_reset'ten itibaren)
SELECT datname,
       pg_size_pretty(pg_database_size(datname)) AS current_size,
       pg_size_pretty(
         pg_database_size(datname) /
         extract(epoch FROM (now() - stats_reset)) * 86400 * 30
       ) AS est_monthly_growth,
       stats_reset
FROM pg_stat_database
WHERE datname NOT IN ('template0','template1','postgres')
ORDER BY pg_database_size(datname) DESC;

-- Tablo başına büyüme trendi (son N gün için izleme sistemi gerekir)
-- pgstattuple ile tablo şişme durumu
CREATE EXTENSION IF NOT EXISTS pgstattuple;
-- (approx_* alanları pgstattuple() değil pgstattuple_approx() döndürür)
SELECT tablename,
       (pgstattuple_approx(tablename::regclass)).approx_free_percent AS free_pct,
       (pgstattuple_approx(tablename::regclass)).dead_tuple_len     AS dead_bytes
FROM pg_tables
WHERE schemaname = 'public'
ORDER BY dead_bytes DESC
LIMIT 10;
```

### 24.2 Disk Kapasitesi

> **UYARI:** `du -sh /var/lib/pgsql/18/data/base/` - büyük veri dizininde tüm dosyaları dolaşır; metadata I/O'su üretir (etkisi ölçülmedi). Canlı sistemde onaysız çalıştırmayın; boyut için aşağıdaki SQL raporu veya `df` yeterlidir.

```bash
# PostgreSQL veri büyüklüğü
du -sh /var/lib/pgsql/18/data/base/

# WAL disk kullanımı
du -sh /var/lib/pgwal/
ls /var/lib/pgwal/ | wc -l   # Dosya sayısı x 16MB = kullanım

# /var/lib/pgsql doluluk oranı
df -h /var/lib/pgsql /var/lib/pgwal

# Tahmin: WAL MB/saat x 24 = günlük WAL
# max_wal_size genellikle anlık en yüksek değerdir; ortalama WAL ~ wal_bytes / saat_sayısı
```

```sql
-- Disk kullanım raporu (DB, tablo, index)
SELECT 'DATABASE' AS type, datname AS name,
       pg_size_pretty(pg_database_size(datname)) AS size
FROM pg_database
WHERE datname NOT IN ('template0','template1')
UNION ALL
SELECT 'TABLE', schemaname||'.'||tablename,
       pg_size_pretty(pg_total_relation_size(schemaname||'.'||tablename))
FROM pg_tables
WHERE schemaname = 'public'
ORDER BY type, name;
```

### 24.3 Bağlantı Kapasitesi

```sql
-- Günlük en yüksek bağlantı eğilimi (izleme sistemi yoksa pg_stat_database'den tahmin)
SELECT datname,
       numbackends AS now,
       (SELECT setting::int FROM pg_settings WHERE name='max_connections') AS max,
       round(numbackends * 100.0 /
             (SELECT setting::int FROM pg_settings WHERE name='max_connections'), 2) AS pct
FROM pg_stat_database
WHERE datname NOT IN ('template0','template1','postgres')
ORDER BY numbackends DESC;
```

### 24.4 Transaction ID Wraparound Planlaması

```sql
-- Mevcut XID yaşı ve tahmini kritik süre
SELECT datname,
       age(datfrozenxid) AS xid_age,
       2147483647 - age(datfrozenxid) AS xids_remaining,
       round((2147483647 - age(datfrozenxid)) /
             NULLIF((SELECT xact_commit + xact_rollback FROM pg_stat_database
                     WHERE datname = d.datname), 0) / 86400) AS est_days_to_critical
FROM pg_database d
ORDER BY age(datfrozenxid) DESC;

-- Güvenli eşikler:
-- xid_age > 200,000,000 ise acil VACUUM FREEZE gerekli
-- xid_age > 1,500,000,000 ise PostgreSQL'in kendini kapatma riski var!
-- Günlük XID tüketimi ~ TPS x 86400; buradan wraparound tarihini hesapla
```

> **UYARI:** `VACUUM FREEZE` - tabloyu baştan sona tarar ve sayfaları yeniden yazar; yoğun I/O ve WAL üretir (etkisi ölçülmedi). Canlı sistemde onaysız çalıştırmayın.

### 24.5 Kapasite Büyütme Kararları

| Kaynak | Eşik | Yapılacak |
|--------|------|---------|
| CPU | Sürekli > %80 | vCPU artır veya sorguyu iyileştir |
| RAM | Free < 10% | RAM artır; shared_buffers artırılmaz, çünkü işletim sistemi önbelleğine yeterli bellek kalmayabilir |
| Disk (PGDATA) | > %75 dolu | Yeni disk ekle veya eski partition'ları arşivle |
| Disk (WAL) | > %60 dolu | max_wal_size azalt veya WAL diski büyüt |
| bağlantı | pct > 80% | PgBouncer pool_size artır; PG max_conn artırmak yalnız bağlantı havuzunu atlayan doğrudan iş yükü için gerekir (`auto_tune_target_conn` - bkz. bölüm 21.4) |
| XID Age | > 100M | autovacuum'u daha agresif ayarla, VACUUM FREEZE çalıştır |
| Replikasyon gecikmesi | > 100MB | Küme ağını kontrol et; replikanın I/O kapasitesi yetersiz olabilir |

---

## 25. I/O Tuning

### 25.1 Disk Tipi Tespiti ve Scheduler

> **UYARI:** `echo "none" > /sys/block/<disk>/queue/scheduler` ve udev kuralı - çalışan diskin I/O zamanlayıcısını değiştirir; çalışan sistemdeki etkisi ölçülmedi/bilinmiyor. `iotop` süreç başına I/O muhasebesini okur; etkisi ölçülmedi. Canlı sistemde onaysız çalıştırmayın.

```bash
# Disk tipi: 0=SSD/NVMe, 1=HDD
cat /sys/block/vdb/queue/rotational
cat /sys/block/vdc/queue/rotational

# I/O zamanlayıcısını (scheduler) görüntüle
cat /sys/block/vdb/queue/scheduler
# [none] mq-deadline kyber bfq
# SSD/NVMe için 'none' veya 'mq-deadline' tercih edilir

# I/O zamanlayıcısını değiştir (geçici)
echo "none" > /sys/block/vdb/queue/scheduler

# Kalıcı (udev kuralı)
cat > /etc/udev/rules.d/60-scheduler.rules << 'EOF'
ACTION=="add|change", KERNEL=="vdb", ATTR{queue/scheduler}="none"
ACTION=="add|change", KERNEL=="vdc", ATTR{queue/scheduler}="none"
EOF
udevadm control --reload-rules

# PGDATA ve WAL disk I/O istatistikleri (gerçek zamanlı)
iostat -x vdb vdc 1 10

# PostgreSQL süreçleri başına I/O
iotop -oP -p $(pgrep -d, -f postgres)
```

### 25.2 PostgreSQL I/O Parametreleri

```yaml
# pt-config-edit ile DCS'ten değiştir
postgresql:
  parameters:
    # Proje varsayılanları (vars.yml ile aynı - SSD/sanal depolama varsayımı)
    random_page_cost: 1.1           # NVMe: 1.0 | SSD/sanal: 1.1 | HDD: 4.0
    effective_io_concurrency: 100   # PG 18 + io_uring: arka uç süreci başına AIO eşzamanlılığı (PG varsayılanı 16)
    maintenance_io_concurrency: 100   # VACUUM/ANALYZE eşzamanlılığı (aynı anlam)

    # bgwriter (kirli tamponları ne kadar sıkı yazacağı)
    bgwriter_lru_maxpages: 200     # Varsayılan: 100; her turda en çok yazılacak sayfa
    bgwriter_delay: '50ms'         # Varsayılan: 200ms; azaltmak bgwriter'ı etkin tutar
    bgwriter_lru_multiplier: 4.0   # Önden yazma katsayısı

    # Checkpoint I/O yayılımı
    checkpoint_completion_target: 0.9  # Ani I/O yükünü önlemek için zamana yay

    # Paralel I/O (bakım işlemleri)
    max_parallel_maintenance_workers: 4   # CREATE INDEX CONCURRENTLY için
```

### 25.3 I/O Performansı İzleme

```sql
-- Tablolar arası I/O dağılımı
SELECT relname,
       heap_blks_read,
       heap_blks_hit,
       round(heap_blks_hit * 100.0 / nullif(heap_blks_hit + heap_blks_read, 0), 2) AS hit_pct,
       idx_blks_read,
       idx_blks_hit,
       toast_blks_read
FROM pg_statio_user_tables
ORDER BY heap_blks_read + idx_blks_read DESC
LIMIT 20;

-- En fazla disk okuma yapan tablolar (cache miss)
SELECT relname,
       pg_size_pretty(heap_blks_read * 8192) AS disk_read_total
FROM pg_statio_user_tables
ORDER BY heap_blks_read DESC
LIMIT 10;

-- pg_stat_io (PG 16+) - detaylı I/O
SELECT backend_type, object, context,
       reads, read_time::bigint AS read_ms,
       writes, write_time::bigint AS write_ms,
       evictions, hits
FROM pg_stat_io
WHERE reads + writes > 100
ORDER BY read_time + write_time DESC
LIMIT 20;
```

> **UYARI:** `11-disk-kalibrasyon.yml` - depolamada yoğun I/O yükü üreten ölçüm yapar; çalışan veritabanını yavaşlatabilir (etkisi ölçülmedi). Canlı sistemde onaysız çalıştırmayın.

```bash
# İşletim sistemi tarafı: süreç başına I/O - hotproc arşivinden (PCP)
# Yalnızca yoğun çalışan ("hot") süreçler kaydedilir: >1 çekirdek CPU, >100MB RSS,
# I/O beklemesi, >10MB/s I/O veya postgres/patroni/pgbouncer (her zaman).
# Ayrıntı: ADMIN-HANDBOOK bölüm 12.4
pmrep -a /var/log/pcp/pmlogger/$(hostname) -S '-1 hour' -t 1m \
  hotproc.io.read_bytes hotproc.io.write_bytes

# Süreç başına ağ trafiği (bcc netproc - ADMIN-HANDBOOK bölüm 12.5)
pmrep -s 5 bcc.proc.net.tcp.send.bytes bcc.proc.net.tcp.recv.bytes

# Depolama kapasitesini ÖLÇ (random_page_cost / effective_io_concurrency /
# fsync üst sınırı - yeni depolamada, özellikle fiziksel ortama geçişte):
# ansible-playbook playbooks/11-disk-kalibrasyon.yml -e disk_kalib_full=true

# Disk gecikme analizi (iostat)
# await > 10ms ise darboğaz var; %util sürekli 100 ise I/O doymuştur
iostat -x vdb 1 30 | awk '/^vdb/{print $0; if ($10+0 > 5) print "!!! YÜKSEK GECIKME: " $10 "ms"}'
```

### 25.4 Tablespace ile I/O Dağıtımı

```sql
-- Farklı diskler için tablespace
CREATE TABLESPACE fast_nvme LOCATION '/mnt/nvme/postgresql';
CREATE TABLESPACE slow_archive LOCATION '/mnt/hdd/postgresql';

-- Sık erişilen (hot) tabloları hızlı diske taşı (tabloyu kilitler)
ALTER TABLE orders SET TABLESPACE fast_nvme;

-- Index'leri ayrı diske (CONCURRENT - kilitlemez)
CREATE INDEX CONCURRENTLY idx_orders_user ON orders(user_id)
    TABLESPACE fast_nvme;

-- Bu proje WAL için varsayılan olarak ayrı disk kullanır (separate_wal: true ile /var/lib/pgwal)
```

---

## 26. Yüksek Performanslı Cluster Tasarımı

### 26.1 Okuma Ölçekleme (Read Scaling)

```
Trafik dağıtımı bu kümede:
  Yazma: VIP:6432 üzerinden PgBouncer'a, oradan Primary'ye (patroni01 veya mevcut leader)
  Okuma: VIP:6433 üzerinden PgBouncer'a (round-robin), oradan Replica'lara (patroni02, patroni03)

Kapasite:
  1 Primary + 2 Replica = 2x okuma kapasitesi
  Yazma kapasitesi sabit kalır (sadece Primary yazar)
```

```sql
-- Bağlantının liderde mi replikada mı olduğunu denetle
SELECT pg_is_in_recovery();   -- true = replika (salt okunur)

-- Replikaya bağlan (libpq bağlantı dizisi)
-- psql "host=10.10.0.43 port=6433 target_session_attrs=standby"
-- JDBC: targetServerType=preferSlave
```

### 26.2 Hot Standby Parametreleri

```yaml
postgresql:
  parameters:
    hot_standby: 'on'
    max_standby_streaming_delay: '30s'
    max_standby_archive_delay: '30s'
    hot_standby_feedback: 'on'          # Replika etkin sorgularını lidere bildirir
    wal_receiver_timeout: '60s'
    wal_receiver_status_interval: '10s'
```

### 26.3 Zaman Gecikmeli Replica (Felaket Kurtarma Penceresi)

```yaml
# Belirli bir replika için (recovery_min_apply_delay)
postgresql:
  parameters:
    recovery_min_apply_delay: '1h'   # 1 saat gecikmeli WAL uygulama
# Bu replika 1 saat öncesinin verisini gösterir
# Yanlışlıkla silinen veriyi geri almak için 1 saatlik süre tanır
```

### 26.4 Analitik İçin Ayrı Cluster (Mantıksal Replikasyon)

> **UYARI:** `wal_level: 'logical'` değişikliği - PostgreSQL yeniden başlatması gerektirir (bağlantılar kopar, kısa kesinti); WAL hacmine etkisi ölçülmedi. Canlı sistemde onaysız uygulamayın.

```sql
-- Kaynak (lider) - wal_level = logical gerekli
-- pt-config-edit ile parameters: wal_level: 'logical'  (yeniden başlatma gerektirir)

CREATE PUBLICATION olap_pub
    FOR TABLE orders, customers, products;

-- Hedef (OLAP kümesi - ayrı bir PostgreSQL örneği):
CREATE SUBSCRIPTION olap_sub
    CONNECTION 'host=10.10.0.44 port=5432 user=replicator password=xxx dbname=mydb'
    PUBLICATION olap_pub;

-- Durum
SELECT subname, pid, received_lsn, latest_end_lsn
FROM pg_stat_subscription;
```

### 26.5 NUMA Farkındalığı (Büyük Sunucular)

> **UYARI:** `numactl ... patroni` - Patroni/PostgreSQL'in durdurulup NUMA bağlamasıyla yeniden başlatılmasını gerektirir (kesinti); bağlamanın performans etkisi ölçülmedi. `numastat -p` `/proc/<pid>/numa_maps` okur; büyük bellekli süreçte (smaps benzeri, `mmap_lock`) etkisi ölçülmedi/bilinmiyor. Canlı sistemde onaysız çalıştırmayın.

```bash
# NUMA araçları varsayılan olarak kurulu değildir: dnf install -y numactl
# NUMA topolojisi
numactl --hardware

# PostgreSQL'i bir NUMA düğümüne bağla
numactl --cpunodebind=0 --membind=0 -- \
    su -c "patroni /etc/patroni/patroni.yml" postgres

# NUMA istatistikleri
numastat -p $(pgrep -f 'patroni')
```

### 26.6 Performans SLA Metrikleri

```sql
-- P95/P99 sorgu gecikme tahmini
SELECT
    percentile_disc(0.95) WITHIN GROUP (ORDER BY mean_exec_time) AS p95_ms,
    percentile_disc(0.99) WITHIN GROUP (ORDER BY mean_exec_time) AS p99_ms
FROM pg_stat_statements
WHERE calls > 10;

-- Ortalama sorgu süresi
SELECT round(avg(total_exec_time / calls)::numeric, 2) AS avg_query_ms
FROM pg_stat_statements
WHERE calls > 100;
```

**SLA Hedef Eşikleri:**

| Metrik | İyi | Orta | Kötü |
|--------|-----|------|------|
| TPS (OLTP) | > 5000 | 1000-5000 | < 1000 |
| Ortalama gecikme | < 5ms | 5-50ms | > 50ms |
| P99 gecikme | < 100ms | 100ms-1s | > 1s |
| Replikasyon gecikmesi | < 10MB | 10-100MB | > 100MB |
| Tampon isabet (buffer hit) oranı | > 99% | 95-99% | < 95% |

---

## 27. Prometheus ile İzleme

### 27.1 Kritik Metrikler Referansı

| Metrik | Sorgulama Yeri | Alarm Eşiği |
|--------|----------------|-------------|
| Replikasyon gecikmesi | pg_stat_replication | > 100MB veya > 60s |
| Tampon isabet (buffer hit) oranı | pg_statio_user_tables | < 0.95 |
| Aktif bağlantı / max | pg_stat_activity | > %80 |
| Deadlock sayısı | pg_stat_database.deadlocks | > 0/dakika |
| Geçici dosya boyutu | pg_stat_database.temp_bytes | > 1GB/saat |
| Transaction ID yaşı | age(datfrozenxid) | > 1.5 milyar |
| Disk doluluğu | İşletim sistemi df | > %80 |

### 27.2 İzleme Sorguları - Dashboard Paneli

```sql
-- Anlık sağlık özeti
SELECT
    (SELECT count(*) FROM pg_stat_activity WHERE state = 'active') AS active_queries,
    (SELECT count(*) FROM pg_stat_activity WHERE state = 'idle in transaction') AS idle_in_txn,
    (SELECT count(*) FROM pg_stat_activity WHERE wait_event IS NOT NULL) AS waiting,
    (SELECT round(sum(heap_blks_hit)::numeric / nullif(sum(heap_blks_hit + heap_blks_read), 0) * 100, 2) FROM pg_statio_user_tables) AS cache_hit_pct,
    (SELECT max(pg_size_pretty(sent_lsn - replay_lsn)) FROM pg_stat_replication) AS max_repl_lag,
    (SELECT pg_size_pretty(pg_database_size(current_database()))) AS db_size,
    (SELECT max(age(datfrozenxid)) FROM pg_database) AS max_txn_age;

-- Kilit bekleme ağacı
SELECT
    blocked.pid,
    blocked.usename,
    blocked.query AS blocked_query,
    blocking.pid AS blocking_pid,
    blocking.query AS blocking_query,
    now() - blocked.query_start AS blocked_duration
FROM pg_stat_activity blocked
JOIN pg_stat_activity blocking
    ON blocking.pid = ANY(pg_blocking_pids(blocked.pid))
ORDER BY blocked_duration DESC;
```

### 27.3 postgres_exporter ile Prometheus

```bash
# postgres_exporter ortam değişkenleri dosyası
cat > /etc/postgres_exporter.env << 'EOF'
DATA_SOURCE_NAME="postgresql://monitoring:MonParola@localhost:5432/postgres?sslmode=disable"
EOF

# Systemd servisi
cat > /etc/systemd/system/postgres_exporter.service << 'EOF'
[Unit]
Description=PostgreSQL Prometheus Exporter
After=network.target

[Service]
EnvironmentFile=/etc/postgres_exporter.env
ExecStart=/usr/local/bin/postgres_exporter \
  --web.listen-address=:9187 \
  --log.level=info
Restart=on-failure
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF

systemctl daemon-reload
systemctl enable --now postgres_exporter
```

```yaml
# /etc/prometheus/rules/postgresql.yml
groups:
  - name: postgresql
    rules:
      - alert: PostgreSQLReplicationLag
        expr: pg_replication_lag > 100000000
        for: 5m
        annotations:
          summary: "Replica lag > 100MB"

      - alert: PostgreSQLHighConnections
        expr: sum(pg_stat_activity_count) / pg_settings_max_connections > 0.8
        for: 2m
        annotations:
          summary: "Bağlantı sayısı %80 eşiğini aştı"

      - alert: PostgreSQLLowCacheHit
        expr: pg_stat_database_blks_hit_ratio < 0.95
        for: 5m
        annotations:
          summary: "Buffer cache hit oranı %95 altına düştü"

      - alert: PostgreSQLXIDNearExhaustion
        expr: pg_database_wraparound_age > 1500000000
        for: 0m
        labels:
          severity: critical
        annotations:
          summary: "Transaction ID tükenmek üzere - ACİL VACUUM gerekli"

      - alert: PostgreSQLDeadlockDetected
        expr: increase(pg_stat_database_deadlocks_total[5m]) > 0
        for: 0m
        annotations:
          summary: "Deadlock tespit edildi: {{ $labels.datname }}"

      - alert: PostgreSQLTempFilesHigh
        expr: pg_stat_database_temp_bytes > 1073741824
        for: 5m
        annotations:
          summary: "Geçici dosya kullanımı 1GB'yi aştı - work_mem artır"

      - alert: PostgreSQLDiskFull
        expr: node_filesystem_avail_bytes{mountpoint="/var/lib/pgsql"} /
              node_filesystem_size_bytes{mountpoint="/var/lib/pgsql"} < 0.20
        for: 5m
        labels:
          severity: critical
        annotations:
          summary: "PGDATA diski %80 dolu"
```

---

## 28. Güvenlik (DBA Perspektifi)

### 28.1 En Az Yetki İlkesi

```sql
-- Varsayılan yetkiyi PUBLIC'ten kaldır
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
REVOKE ALL ON DATABASE mydb FROM PUBLIC;

-- Uygulama kullanıcısı: Sadece kendi şeması
CREATE USER app WITH PASSWORD 'GuvenliP@r0la!' NOSUPERUSER;
GRANT CONNECT ON DATABASE mydb TO app;
GRANT USAGE, CREATE ON SCHEMA app_schema TO app;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA app_schema TO app;
GRANT USAGE, UPDATE ON ALL SEQUENCES IN SCHEMA app_schema TO app;
ALTER DEFAULT PRIVILEGES IN SCHEMA app_schema
    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO app;

-- DBA rolü: Yetkili ama SUPERUSER değil
CREATE ROLE dba_role NOLOGIN;
GRANT CONNECT ON DATABASE mydb TO dba_role;
GRANT ALL PRIVILEGES ON SCHEMA public TO dba_role;
GRANT ALL PRIVILEGES ON ALL TABLES IN SCHEMA public TO dba_role;
CREATE USER dba_user WITH PASSWORD 'GuvenliP@r0la!' NOSUPERUSER;
GRANT dba_role TO dba_user;

-- İzleme: pg_monitor
CREATE USER monitoring WITH PASSWORD 'MonParola!';
GRANT pg_monitor TO monitoring;
GRANT CONNECT ON DATABASE mydb TO monitoring;
```

### 28.2 pgAudit ile Denetim Kaydı

> **Bu proje pgaudit'i VARSAYILAN OLARAK ETKİNLEŞTİRİR**: `vars.yml` içinde
> `pg_pgaudit_enabled: true`, kapsam `pg_pgaudit_log: "ddl, role"` - günlük
> hacmi düşük, güvenlik ve uyum (KVKK) açısından değeri yüksektir. Sıfırdan
> kurulumda ilk kurulum (bootstrap) bunu kendiliğinden uygular; mevcut kümede
> `10-dcs-guncelle.yml -e dcs_apply=true` ile uygulanır
> (shared_preload_libraries değiştiği için sıralı yeniden başlatma gerekir).
> Denetim günlükleri PGDATA'dan AYRI bir dizine yazılır (`pg_log_dir`,
> varsayılan `/var/lib/pgsql/log-audit`; canlı ortamda ayrı LV önerilir) -
> amaç, aşırı günlük üretiminin PGDATA/WAL'ı etkilememesidir. Aşağıdaki blok
> **kapsamı GENİŞLETMEK** içindir (ör. `WRITE` - DİKKAT: OLTP'de günlük hacmi
> yüksektir ve performansı etkiler; bunun için günlük dosya sistemi ayrı
> LV'de olmalıdır).

```yaml
# Kapsam genişletme - patronictl edit-config veya vars.yml pg_pgaudit_log
postgresql:
  parameters:
    shared_preload_libraries: 'pg_stat_statements, pgaudit'
    pgaudit.log: 'ddl, role'          # proje varsayılanı; write/read/all yüksek hacim üretir

    pgaudit.log_catalog: 'off'
    pgaudit.log_parameter: 'on'
    pgaudit.log_relation: 'on'
    log_connections: 'on'
    log_disconnections: 'on'
```

```sql
-- Uzantı, patroni rolü tarafından liderde otomatik oluşturulur; elle oluşturmak için:
CREATE EXTENSION IF NOT EXISTS pgaudit;

-- Belirli bir rolün tüm etkinliğini denetle (hedefli - düşük hacim)
ALTER USER sensitive_user SET pgaudit.log = 'ALL';

-- Denetim günlüklerini gör (günlükler ayrı log-audit dizinindedir):
-- grep 'AUDIT:' /var/lib/pgsql/log-audit/*.log | tail -50
```

### 28.3 Veri Şifreleme (pgcrypto)

```sql
CREATE EXTENSION IF NOT EXISTS pgcrypto;

-- Simetrik şifreleme (AES)
INSERT INTO sensitive_data(national_id, name)
VALUES (pgp_sym_encrypt('12345678901', 'gizli-anahtar-256bit'), 'Ad Soyad');

-- Çözme
SELECT pgp_sym_decrypt(national_id::bytea, 'gizli-anahtar-256bit') AS national_id
FROM sensitive_data WHERE id = 1;

-- Güvenli parola saklama (bcrypt)
INSERT INTO users(email, password_hash)
VALUES ('user@example.com', crypt('kullanici_parolasi', gen_salt('bf', 12)));

-- Parola doğrulama
SELECT EXISTS(
    SELECT 1 FROM users
    WHERE email = 'user@example.com'
      AND password_hash = crypt('kullanici_parolasi', password_hash)
) AS valid_login;
```

### 28.4 Parola Politikası ve Süresi

```sql
-- Parola süresi
ALTER USER app VALID UNTIL '2027-12-31';

-- Süresi yaklaşan parolaları kontrol et
SELECT usename, valuntil,
       valuntil - now() AS time_remaining
FROM pg_user
WHERE valuntil IS NOT NULL
  AND valuntil < now() + interval '30 days'
ORDER BY valuntil;
```

---

## 29. pg_waldump ile WAL Analizi

### 29.1 WAL Segmentini Okuma

```bash
# WAL segmentini oku - işlem tipi istatistikleri
/usr/pgsql-18/bin/pg_waldump \
    /var/lib/pgwal/000000010000000000000001 \
    --stats=record

# Belirli LSN aralığı
/usr/pgsql-18/bin/pg_waldump \
    --start=0/1000000 \
    --end=0/2000000 \
    /var/lib/pgwal/

# Belirli bir ilişkinin WAL kayıtları
# OID bul:
sudo -u postgres psql -c "SELECT oid FROM pg_class WHERE relname='orders';"
/usr/pgsql-18/bin/pg_waldump \
    --relation=16384/16385 \
    /var/lib/pgwal/000000010000000000000001
```

### 29.2 WAL Boyut Analizi

```sql
-- WAL dizinindeki segment sayısı
SELECT count(*) AS segments,
       pg_size_pretty(count(*) * 16 * 1024 * 1024) AS total_size,
       min(name) AS oldest,
       max(name) AS newest
FROM pg_ls_waldir();

-- WAL üretim hızı (MB/saat)
SELECT round(wal_bytes / extract(epoch FROM (now() - stats_reset)) / 1024 / 1024 * 3600, 2) AS wal_mb_per_hour
FROM pg_stat_wal;

-- En fazla WAL üreten tablolar
SELECT relname,
       n_tup_ins + n_tup_upd + n_tup_del AS total_changes,
       n_tup_upd AS updates,
       n_tup_del AS deletes
FROM pg_stat_user_tables
ORDER BY total_changes DESC
LIMIT 10;
```

### 29.3 WAL ile İlgili Sorunlar

> **UYARI:** `pg_drop_replication_slot()` - geri alınamaz; slotun tuttuğu WAL silinebilir hale gelir, o slotu kullanan replika/abone geride kalmışsa yeniden kurulması (reinit) gerekir. Canlı sistemde onaysız çalıştırmayın.

```bash
# WAL diski doldu (KRİTİK)
df -h /var/lib/pgwal

# Hangi slotlar WAL tutuyor?
sudo -u postgres psql -c "
SELECT slot_name,
       pg_size_pretty(pg_wal_lsn_diff(pg_current_wal_lsn(), restart_lsn)) AS retained_wal,
       active
FROM pg_replication_slots
ORDER BY pg_wal_lsn_diff(pg_current_wal_lsn(), restart_lsn) DESC;"

# Etkin olmayan slotu sil (replika bağlı değilse)
sudo -u postgres psql -c "SELECT pg_drop_replication_slot('slot_name');"
```

---

## 30. Paralel Sorgu ve JIT - Detaylı

### 30.1 Paralel Sorgu Yapılandırması

```yaml
postgresql:
  parameters:
    max_parallel_workers: 8
    max_parallel_workers_per_gather: 4
    max_parallel_maintenance_workers: 4
    min_parallel_table_scan_size: '8MB'
    min_parallel_index_scan_size: '512kB'
    parallel_tuple_cost: 0.1
    parallel_setup_cost: 1000
```

```sql
-- Paralel sorgu testi
SET max_parallel_workers_per_gather = 4;
EXPLAIN (ANALYZE, BUFFERS)
SELECT count(*) FROM large_table WHERE amount > 100;
-- Planda "Gather" düğümü görünmeli

-- Paraleli zorla (test için)
SET parallel_tuple_cost = 0;
SET parallel_setup_cost = 0;
SET min_parallel_table_scan_size = 0;
EXPLAIN SELECT count(*) FROM large_table;

-- Paraleli kapat (sorun giderme)
SET max_parallel_workers_per_gather = 0;
```

### 30.2 JIT Compilation - Detaylı

```sql
-- JIT durumu
SHOW jit;                       -- on
SHOW jit_above_cost;            -- 100000
SHOW jit_inline_above_cost;     -- 500000

-- JIT kullanımını gör
EXPLAIN (ANALYZE, VERBOSE)
SELECT sum(amount) FROM orders WHERE user_id > 0;
-- "JIT: Functions: 3, Inlining: true, Optimization: true" görünmeli

-- OLTP sorguları için kapat (ek yük getirir)
SET jit = off;
-- Analitik için açık tut (toplama, sıralama, hash join hızlanır)
```

### 30.3 Paralel Sorgu Sorunları

```sql
-- Fonksiyon paralel güvenliğini kontrol et
SELECT proname, proparallel
FROM pg_proc
WHERE proname = 'my_function';
-- 's'=safe, 'r'=restricted, 'u'=unsafe

-- PARALLEL SAFE yap (güvenli olduğundan emin olun!)
ALTER FUNCTION my_function() PARALLEL SAFE;
```

---

## Ek A: Performans Tuning Hızlı Referans (YAML)

> **UYARI:** Bu parametrelerin bir kısmı (`shared_buffers`, `max_connections`, `wal_level`, `wal_buffers`, `huge_pages`, `shared_preload_libraries`) PostgreSQL yeniden başlatması gerektirir - yeniden başlatma bağlantıları koparır ve kısa bir kesintiye yol açar. Değerler örnek profildir; canlı sistemde onaysız uygulamayın.

```yaml
# patronictl edit-config ile DCS üzerinden uygulayın

# --- 16GB RAM, 8 vCPU (örnek profil) ---
shared_buffers: '4GB'
effective_cache_size: '12GB'
work_mem: '16MB'
maintenance_work_mem: '512MB'
max_connections: 200
max_parallel_workers: 8
max_parallel_workers_per_gather: 4
autovacuum_max_workers: 5

# --- 32GB RAM, 16 vCPU ---
# shared_buffers: '8GB'
# effective_cache_size: '24GB'
# work_mem: '32MB'
# maintenance_work_mem: '1GB'
# max_connections: 300

# --- 64GB RAM, 32 vCPU ---
# shared_buffers: '16GB'
# effective_cache_size: '48GB'
# work_mem: '64MB'
# maintenance_work_mem: '2GB'
# max_connections: 200   # PgBouncer ile daha az tut
# huge_pages: 'on'

# --- WAL ve Checkpoint ---
min_wal_size: '512MB'
max_wal_size: '4GB'
checkpoint_timeout: '15min'
checkpoint_completion_target: 0.9
wal_compression: 'lz4'
wal_level: 'replica'
wal_buffers: '64MB'

# --- I/O (proje varsayılanı - bkz. bölüm 25.2; NVMe'de random_page_cost 1.0) ---
random_page_cost: 1.1
effective_io_concurrency: 100
maintenance_io_concurrency: 100    # VACUUM/ANALYZE eşzamanlılığı
bgwriter_lru_maxpages: 200
bgwriter_delay: '50ms'

# --- Bağlantı ---
superuser_reserved_connections: 3
idle_in_transaction_session_timeout: '5min'
statement_timeout: '0'
lock_timeout: '0'

# --- Autovacuum ---
autovacuum_naptime: '30s'
autovacuum_vacuum_scale_factor: 0.02
autovacuum_analyze_scale_factor: 0.01
autovacuum_vacuum_cost_delay: '2ms'
autovacuum_vacuum_cost_limit: 400
autovacuum_freeze_max_age: 200000000

# --- Planlayıcı ---
default_statistics_target: 100
jit: 'on'
jit_above_cost: 100000

# --- Günlük kaydı (logging) ---
log_min_duration_statement: 500
log_checkpoints: 'on'
log_lock_waits: 'on'
log_temp_files: 0
log_autovacuum_min_duration: 250
log_deadlocks: 'on'
shared_preload_libraries: 'pg_stat_statements, pgaudit'
pg_stat_statements.max: 10000
pg_stat_statements.track: 'all'
```

---

## Ek B: Tanılama Sorguları Hızlı Başvuru

```sql
-- ================================================================
-- PostgreSQL Tanılama - Hızlı Başvuru
-- Kullanım: sudo -u postgres psql -d mydb -f ~postgres/tanilama.sql
-- ================================================================

\echo '=== BAĞLANTI DURUMU ==='
SELECT state, count(*), datname, usename
FROM pg_stat_activity
WHERE pid != pg_backend_pid()
GROUP BY state, datname, usename
ORDER BY count DESC;

\echo ''
\echo '=== BEKLEYEN KILITLER ==='
SELECT blocked.pid AS blocked_pid,
       blocked.usename,
       left(blocked.query, 60) AS blocked_query,
       blocking.pid AS blocking_pid,
       left(blocking.query, 60) AS blocking_query,
       now() - blocked.query_start AS wait_time
FROM pg_stat_activity blocked
JOIN pg_stat_activity blocking
    ON blocking.pid = ANY(pg_blocking_pids(blocked.pid))
ORDER BY wait_time DESC;

\echo ''
\echo '=== CACHE HIT ORANI ==='
SELECT round(sum(heap_blks_hit)::numeric /
             nullif(sum(heap_blks_hit + heap_blks_read), 0) * 100, 2) AS cache_hit_pct
FROM pg_statio_user_tables;

\echo ''
\echo '=== EN BÜYÜK TABLOLAR (TOP 10) ==='
SELECT relname,
       pg_size_pretty(pg_total_relation_size(relid)) AS total,
       n_live_tup AS live_rows, n_dead_tup AS dead_rows
FROM pg_stat_user_tables
ORDER BY pg_total_relation_size(relid) DESC LIMIT 10;

\echo ''
\echo '=== TRANSACTION ID YAŞI (WRAPAROUND RISKI) ==='
SELECT datname,
       age(datfrozenxid) AS xid_age,
       2147483647 - age(datfrozenxid) AS xids_remaining,
       CASE WHEN age(datfrozenxid) > 1500000000 THEN 'KRİTİK!'
            WHEN age(datfrozenxid) > 200000000  THEN 'UYARI'
            ELSE 'OK' END AS durum
FROM pg_database ORDER BY age(datfrozenxid) DESC;

\echo ''
\echo '=== AUTOVACUUM BEKLEYEN TABLOLAR ==='
SELECT schemaname || '.' || relname AS tablo,
       n_dead_tup AS dead_rows,
       round(n_dead_tup * 100.0 / nullif(n_live_tup + n_dead_tup, 0), 2) AS dead_pct,
       last_autovacuum, last_autoanalyze
FROM pg_stat_user_tables
WHERE n_dead_tup > 1000
ORDER BY n_dead_tup DESC LIMIT 15;

\echo ''
\echo '=== REPLIKASYON DURUMU ==='
SELECT client_addr, state,
       pg_size_pretty(sent_lsn - replay_lsn) AS lag_bytes,
       write_lag, flush_lag, replay_lag, sync_state
FROM pg_stat_replication;

\echo ''
\echo '=== EN YAVAŞ SORGULAR ==='
SELECT calls,
       round(mean_exec_time::numeric, 2) AS avg_ms,
       round(max_exec_time::numeric, 2) AS max_ms,
       left(query, 80) AS sorgu
FROM pg_stat_statements
WHERE calls > 10
ORDER BY mean_exec_time DESC LIMIT 15;

\echo ''
\echo '=== KULLANILMAYAN INDEXLER ==='
SELECT schemaname || '.' || relname AS tablo,
       indexrelname AS index_adi,
       pg_size_pretty(pg_relation_size(indexrelid)) AS boyut
FROM pg_stat_user_indexes
WHERE idx_scan = 0
  AND indexrelid NOT IN (
      SELECT conindid FROM pg_constraint WHERE contype IN ('p', 'u')
  )
ORDER BY pg_relation_size(indexrelid) DESC LIMIT 10;

\echo ''
\echo '=== WAL DURUM ==='
SELECT pg_size_pretty(wal_bytes) AS total_wal,
       round(wal_bytes / extract(epoch FROM (now() - stats_reset)) / 1024 / 1024, 2) AS mb_per_sec,
       stats_reset
FROM pg_stat_wal;
```

---

*Bu el kitabı Patroni HA kümesindeki PostgreSQL ortamına özgüdür.*
*Parametreler değiştirirken `patronictl edit-config` kullanın; `postgresql.conf`'u doğrudan düzenlemeyin.*

<!-- takma-ad-eki: bu bolumu tools/belge-takma-ad-eki.py uretir, elle duzenlemeyin -->

## Ek: Bu belgede kullanılan takma adlar

Takma adlar düğümlerde etkileşimli oturumda tanımlıdır; betik içinde ya da `ssh düğüm komut`
biçiminde çalışmaz. Tablo, bu belgede geçen her takma adın çalıştırdığı komutu gösterir. Bazı takma
adlar düğüm türüne göre farklı tanımlanır (yük dengeleyicide aynı iş `ssh` ya da REST üzerinden
yapılır); tabloda veritabanı düğümündeki tanım, yalnız yük dengeleyicide bulunan takma adlar için
oradaki tanım verilir. `<...>` içindeki değerler kurulumda envanterden doldurulur; `$_PSQL` ve
`$_PA_SSH` gibi değişkenler takma ad dosyasında tanımlıdır. Tam liste için düğümde `infra-help`
çalıştırın.

| Takma ad | Grup | Çalıştırdığı komut |
|--------------------|----------------|----------------------------------------------------------------|
| `etcd-health` | etcd | `etcdctl --endpoints="$ETCD_ENDPOINTS" endpoint health --write-out=table` |
| `infra-disk` | Sistem Kaynakları | `df -hT \| grep -E "Filesystem\|xfs\|ext4\|/dev/"` |
| `infra-services` | Yerel Servisler | `infra-status` |
| `pg-bloat` | Bakım: şişme / vacuum / wraparound | `$_PSQL -c "SELECT schemaname, relname, n_dead_tup, n_live_tup, round(n_dead_tup*100.0/NULLIF(n_live_tup+n_dead_tup,0),1) AS dead_pct, last_autovacuum FROM pg_stat_user_tables WHERE n_dead_tup > 1000 ORDER BY n_dead_tup DESC LIMIT 20;" postgres` |
| `pg-cache-hit` | Önbellek / performans | `$_PSQL -c "SELECT datname, round(100*blks_hit/NULLIF(blks_hit+blks_read,0),2) AS cache_hit_pct, blks_hit, blks_read FROM pg_stat_database WHERE datname NOT LIKE 'template%' ORDER BY cache_hit_pct;" postgres` |
| `pg-checkpoint` | Checkpoint / ayarlar | `$_PSQL -c "SELECT * FROM pg_stat_checkpointer;" postgres 2>/dev/null \|\| $_PSQL -c "SELECT checkpoints_timed, checkpoints_req, buffers_checkpoint FROM pg_stat_bgwriter;" postgres` |
| `pg-connections` | Bağlantılar | `$_PSQL -c "SELECT count(*) AS total, state, wait_event_type, wait_event FROM pg_stat_activity GROUP BY state,wait_event_type,wait_event ORDER BY total DESC;" postgres` |
| `pg-locks` | Kilitler | `$_PSQL -c "SELECT l.pid, mode, granted, relation::regclass AS table, left(a.query,80) AS query FROM pg_locks l JOIN pg_stat_activity a USING(pid) WHERE relation IS NOT NULL ORDER BY granted, pid;" postgres` |
| `pg-primary` | Bağlantı | `$PSQL_BIN -h <haproxy_vip> -p <haproxy_write_port> -U postgres postgres` |
| `pg-repl-status` | Replikasyon | `$_PSQL -c "SELECT application_name, client_addr, state, write_lag, flush_lag, replay_lag, sync_state FROM pg_stat_replication ORDER BY application_name;" postgres` |
| `pg-replica` | Bağlantı | `pg-connect-ro` |
| `pg-slow` | Yavaş sorgular / pg_stat_statements | `$_PSQL -c "SELECT pid, usename, now()-query_start AS duration, left(query,100) AS query, state, wait_event FROM pg_stat_activity WHERE state != 'idle' AND now()-query_start > interval '5 seconds' ORDER BY duration DESC;" postgres` |
| `pg-txid-age` | Bakım: şişme / vacuum / wraparound | `$_PSQL -c "SELECT datname, age(datfrozenxid) AS xid_age, round(age(datfrozenxid)*100.0/2000000000,1) AS wraparound_pct FROM pg_database ORDER BY age(datfrozenxid) DESC;" postgres` |
| `pg-wal-size` | Replikasyon | `$_PSQL -tAc "SELECT pg_size_pretty(sum(size)) AS wal_size FROM pg_ls_waldir();" postgres` |
| `pt-api-health` | REST API | `$_PA_REST_CURL $_PA_REST/health \| python3 -m json.tool 2>/dev/null \|\| $_PA_REST_CURL $_PA_REST/health` |
| `pt-config-edit` | Yapılandırma | `patronictl -c $PATRONI_CONFIG edit-config` |
| `pt-config-show` | Yapılandırma | `patronictl -c $PATRONI_CONFIG show-config` |
| `pt-history` | Küme Durumu | `patronictl -c $PATRONI_CONFIG history` |
| `pt-list` | Küme Durumu | `patronictl -c $PATRONI_CONFIG list` |
| `pt-reload` | Lider / switchover / bakım | `patronictl -c $PATRONI_CONFIG reload <patroni_scope>` |

<!-- takma-ad-eki: son -->
