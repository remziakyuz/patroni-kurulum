# Yedekleme Tasarımı - pgBackRest + PITR

[English](../en/yedekleme-pgbackrest-plani.md) | **Türkçe**

**Sürüm:** v2.6.1 (2026-12-09) | **Destek:** destek@akyuz.tech

> **Özet.** Bu belge, `pgbackrest` rolü ve `playbooks/08-backup.yml` ile kurulan yedekleme
> tasarımını anlatır: adanmış yedek sunucusu (repo host, örnek: `patroni-backup.example.com`,
> 10.10.0.47), PG düğümleri ile yedek sunucusu arasında mTLS (TCP 8432), replikadan alınan
> full/diff yedekler, sürekli WAL arşivi, şifreli depo (aes-256-cbc), cron zamanlaması, logrotate
> ve replikaların depodan yeniden kurulması. Kurulum yinelenebilir: ikinci çalıştırmada changed=0.
>
> **Yedekleme kipi envanterdeki `backup` grubuyla seçilir:** grup yoksa kurulum yedeksizdir; `-e
> backup_enabled=false` mevcut kümede arşivi de KAPATIR (ayar iki yönde de uygulanır; sıralı yeniden
> başlatma yapılır, sonuç gerçek `SHOW archive_mode` değeriyle doğrulanır). Grup tanımlı ama yedek sunucusu
> kapalıysa `00-preflight.yml` kurulumu BAŞLAMADAN durdurur (erişilemeyen depoya arşivleme
> `pg_wal` dizinini doldurabilir). AÇ, tekrar AÇ (değişiklik yapmaz), KAPAT, yeniden AÇ döngüsü laboratuvarda doğrulanmıştır.
>
> **Sıralı yeniden başlatma (rolling restart) kuralı:** `08-backup.yml`, `10-dcs-guncelle.yml` ile ORTAK
> `roles/patroni/files/patroni-rolling-restart.py` betiğini kullanır. controldata'ya bağlı bir parametre
> (max_connections vb.) DÜŞÜRÜLÜRKEN ÖNCE lider, diğer tüm durumlarda (archive_mode dahil) önce
> replikalar, EN SON lider yeniden başlatılır. Betik hata durumunda sıfır olmayan kodla çıkar; üye
> başına en çok 2 yeniden başlatma sınırı sonsuz döngüyü önler.
>
> **Laboratuvar ölçümleri** (1.5 GB veritabanı; canlı ortam ölçümü değildir): ilk full yedek 1.5GB'tan
> 87.3MB'a indi (şifreli), 11 sn | **T1** replikanın depodan yeniden kurulması (reinit, `--delta restore`): 1.5GB / 10.3 sn, mTLS | **T2**
> tam küme PITR: kasıtlı DELETE sonrası hedef zamana dönüş; 1000 satır geri geldi; **RTO: 4 dk 03 sn**
> (kümenin durdurulmasından yazılabilir lidere kadar; 3 düğümün tam toparlanması ~4 dk 40 sn - replikalar
> Patroni'nin otomatik pg_rewind işlemiyle kendiliğinden toparlandı, elle reinit gerekmedi) | **T3** switchover
> zaman çizgisi 5, 6 ve 7; yeni liderden WAL + .history kesintisiz | **T4** depo kaybı ~100 sn: küme
> ETKİLENMEDİ (yazmalar sürdü), kuyruk (.ready 2'den 0'a) depo dönünce kendiliğinden boşaldı, check temiz.
> Kaynaklar: belge sonunda [K9]-[K12].
>
> **UYARI:** `playbooks/08-backup.yml` - `archive_mode` değişiminde (arşivi açma ya da
> `-e backup_enabled=false` ile kapatma) tüm üyelerde sıralı PostgreSQL yeniden başlatması
> (rolling restart) yapar; her üyede bağlantılar kopar. Etkisi ölçülmedi. Canlı sistemde
> onaysız çalıştırmayın.

- - -
## 0. Neden yedekleme gerekli

Streaming replikasyon **yedek DEĞİLDİR**: yanlış `DELETE`/`DROP TABLE`
milisaniyeler içinde tüm replikalara uygulanır. Eşzamanlı çoğunluk kipi (quorum sync, RPO=0) yalnızca
*donanım/düğüm kaybına* karşı korur; *mantıksal hataya*, *tüm küme kaybına* ve
*fidye yazılımı/sabotaj* senaryosuna karşı korumaz. Belirli bir ana geri dönüş (Point-in-Time
Recovery, PITR) için **temel yedek (base backup) + WAL arşivi** zorunludur.

Projede arşivleme durumu envanterdeki `backup` grubuna bağlıdır (`backup_enabled`,
`inventory/group_vars/all/vars.yml` BÖLÜM G):

- **Grup tanımlıysa** küme `archive_mode=on`, `archive_command` ve `restore_command` ile kurulur
  (`roles/patroni/templates/patroni.yml.j2`); yedek sunucusu, stanza ve ilk full yedek
  `08-backup.yml` ile oluşturulur.
- **Grup yoksa** (ya da `-e backup_enabled=false`) `archive_mode=off` kalır: mimari yedeksizdir
  ve PITR YOKTUR.

## 1. Hedefler

|Ölçüt|Test hedefi|Canlı ortam hedefi|
|-|-|-|
|RPO (mantıksal hata / tam kayıp)|en çok 5 dk|en çok 1 dk (`archive_timeout=60`)|
|RTO (tam küme geri dönüşü)|< 30 dk (laboratuvar ölçümü: 4 dk 03 sn, 1.5 GB veritabanı)|tatbikatla kanıtlanmış < 1 saat|
|PITR penceresi|7 gün (varsayılan `pgbackrest_retention_full: 2` + haftalık full ile 7-14 gün)|14 gün (repo1; varsayılan 2 full yalnız 7 günü garanti eder, değer yükseltilmelidir) + 90 gün kurum dışı kopya (offsite, repo2)|
|Yedek doğrulama|günlük `check` (cron) + haftalık geri yükleme tatbikatı|+ aylık tam felaket kurtarma (DR) tatbikatı|

## 2. Araç seçimi: pgBackRest 2 serisi (PGDG deposu)

- PG18 desteği v2.55.0'dan beri resmi ([K11] sürüm notları - "PostgreSQL 18
  Support", 2025-04-21). Proje pgBackRest'i seri düzeyinde sabitler
  (`pkg_version_pins.pgbackrest: "2"`); birlikte doğrulanan tam sürüm
  [SURUM.md](../../SURUM.md) tablosundadır (2.59.1). Kurulum, düğümdeki ve yedek
  sunucusundaki sürümün aynı olduğunu denetler.
- Bu mimariye uygunluk gerekçeleri ([K9], [K10]):
  - `backup-standby=y`: yedek **replikadan** alınır; böylece lidere I/O yükü binmez.
  - Çoklu `pg-host` tanımı: failover sonrası pgBackRest lideri ve replikayı
    kendisi bulur; Patroni ile kendiliğinden uyumludur.
  - Blok düzeyinde artımlı yedek + paketleme (`repo1-block=y`, `repo1-bundle=y`): küçük ve hızlı
    artımlı yedekler (PG18'in `summarize_wal`'ına gerek yok; `off` kalır).
  - Depo şifreleme (`repo1-cipher-type=aes-256-cbc`) + zstd sıkıştırma.
  - `tls-server` kipi: projenin iç CA'sıyla mTLS - SSH anahtarı
    dağıtmadan, "dört katman TLS" mimarisiyle tutarlı; SSH'tan daha hızlı [K9].
  - WAL gönderme (archive-push) kipi: varsayılan **doğrudan gönderme + zst-1** (`pgbackrest_archive_async: false`,
    `pgbackrest_archive_compress_level: 1`). Laboratuvar ölçümü: tek segment doğrudan gönderme
    223-246 ms, async + gz 1131 ms; art arda doğrudan gönderme yaklaşık 68 MB/sn WAL üretimini karşılar.
    Daha yoğun WAL üretimi için paralel arşivleme (`archive-async=y` + spool)
    `pgbackrest_archive_async: true` ile açılır. Eşzamansız (async) kip depo kesintisine karşı koruma
    SAĞLAMAZ: depo kapalıyken iki kipte de WAL `pg_wal` altında birikir.
- Alternatifler: `pg_basebackup` (saklama ve PITR yönetimi yok; yalnız acil
  yedek için), Barman (olgun bir araç, ama bu mimaride pgBackRest'in replikadan yedek alması ve
  Patroni ile bütünleşmesi daha doğrudandır).

## 3. Mimari

```
                    (yedek trafiği: PUBLIC ağ — cluster ağı etcd/replikasyona ayrılmıştır)
 patroni01..03  ── mTLS:8432 ──►  patroni-backup.example.com (pgBackRest repo host)
   │ archive-push (her WAL)             repo1: /var/lib/pgbackrest (AYRI disk, LVM+XFS)
   │ backup-standby (replikadan full/diff)
   └ restore / archive-get  ◄──────  PITR + replika reinit kaynağı
                                     [seçimlik] repo2: merkezi pgBackRest sunucusu (§9b)
```
- **Çekme modeli (pull)**: yedek komutları yedek sunucusunda çalışır (cron). PG düğümleri yalnız
  `archive-push` yapar. Yetki tek noktada toplandığı için denetimi kolaydır.
- **Yedek trafiği public ağdadır**: küme ağı (10.20.0.x) etcd kalp atışı ve
  replikasyon içindir; yedek trafiği o ağa ALINMAZ (`donanim-onerileri.md` bölüm 5
  ilkesi). Canlı ortamda ayrı yedekleme VLAN'ı önerilir.
- pgBackRest TLS sunucu birimleri (PG düğümlerinde `pgbackrest-tls-server`, yedek sunucusunda
  `pgbackrest-tls-server@<stanza>`) `Nice=10`, `IOSchedulingClass=best-effort`,
  `IOSchedulingPriority=7` ile çalışır. OOM koruması bilinçli olarak yoktur: bellek darlığında
  yedek süreci sonlandırılır, veritabanı sonlandırılmaz.
- Yedek sunucusu birden çok kümeye hizmet verebilir: her küme yalnız kendi `<stanza>` adlı
  dosyalarına, TLS portuna ve cron satırlarına sahiptir (bölüm 5.1).

## 4. Yedek sunucusu özellikleri (test boyutu)

|Özellik|Değer|Gerekçe|
|-|-|-|
|Ad / FQDN|`patroni-backup.example.com`|örnek envanterdeki `backup` grubu|
|İşletim sistemi|RHEL 9 (küme düğümleriyle aynı)|tek platform, aynı güvenlik sertleştirmesi|
|vCPU|**4** (min 2)|zstd sıkıştırma + `process-max=3` paralel yedek; geri yükleme tatbikatı hızı|
|RAM|**4 GB**|pgBackRest hafiftir|
|İşletim sistemi diski|25 GB|işletim sistemi|
|**Depo diski**|**AYRI 100 GB** (`pgbackrest_repo_disk`): LVM `vg_backup/lv_repo`, XFS, `/var/lib/pgbackrest`|2 full + 7 gün diff + WAL toplamı yaklaşık test veritabanının 3-4 katı; işletim sistemi diskinden ayrı olduğu için depo dolsa da işletim sistemi çalışır|
|Ağ|public: **10.10.0.47/23** (yedek trafiği bu ağda akar)|örnek envanterde küme ağı adresi (10.20.0.57) de tanımlıdır; yedek trafiği için KULLANILMAZ|
|Açılacak port|TCP **8432** (pgbackrest tls-server) - yalnız kümenin PG düğümlerinden (10.10.0.44-46)|firewalld rich rule, düğüm başına /32|
|Ek yazılım|pgbackrest (PGDG, 2 serisi), chrony, pcp (izleme)|depolar `repo_setup` rolüyle gelir|
|Güvenlik|`03-security.yml` aynen uygulanır; SELinux enforcing; OOMScoreAdjust: pgbackrest korunmaz (yedek süreci sonlandırılır, veritabanı sonlandırılmaz)|proje standardı|
|PG düğümlerinde ek|`/var/spool/pgbackrest` (spool, ~2 GB ayrılır, PGDATA diskinde)|yalnız `pgbackrest_archive_async: true` iken kullanılır|

> Canlı ortam boyutlandırma farkları: 8-16 çekirdek, 32 GB RAM, depo =
> veritabanının 3-5 katı NVMe/SAS (RAID6 kabul edilir; yedek sıralı I/O üretir), 10/25GbE + ayrı
> yedekleme VLAN'ı, ikinci kopya (repo2, bölüm 9b; saklama süresi 90 gün) + saklama
> kilidi (immutability) değerlendirmesi.

## 5. Yapılandırma

Aşağıdaki dosyaları `pgbackrest` rolü üretir; elle düzenlenmez. Örnekler `pg-cluster` kümesi ve
varsayılan değerler içindir.

### 5.1 Yedek sunucusu (repo host)

Yedek sunucusu birden çok kümeye hizmet verebildiği için ayarlar küme (stanza) başına ayrı
dosyalardadır: depo ve stanza ayarları `/etc/pgbackrest/conf.d/<stanza>.conf`, kümenin TLS
sunucusu `/etc/pgbackrest/sunucu/<stanza>.conf` (`pgbackrest-tls-server@<stanza>.service`)
içindedir; ana dosya `/etc/pgbackrest/pgbackrest.conf` yalnız ortak günlük ayarlarını taşır.
Aynı sunucuya ikinci bir küme eklenirken o kümeye ayrı bir port verilir
(`pgbackrest_repo_tls_port`: 8432, 8433, ...); kurulum portun başka bir stanzaya ait olmadığını
denetler.

`/etc/pgbackrest/conf.d/pg-cluster.conf`:

```ini
[pg-cluster]
repo1-path=/var/lib/pgbackrest
repo1-retention-full=2            # 2 full = PITR penceresi (haftalık full ile 7-14 gün)
repo1-bundle=y                    # küçük dosyaları paketle (az inode, hızlı)
repo1-block=y                     # blok düzeyinde artımlı (delta geri yükleme hızı)
repo1-cipher-type=aes-256-cbc
repo1-cipher-pass=<VAULT: vault_pgbackrest_cipher_pass>
compress-type=zst
compress-level=3
process-max=3
start-fast=y                      # checkpoint beklenmez; yedek hemen başlar
backup-standby=y                  # yedek REPLİKADAN alınır
link-all=y                        # separate_wal: pg_wal sembolik bağı geri yüklemede korunur
pg1-host=10.10.0.44
pg1-host-type=tls
pg1-host-port=8432
pg1-host-ca-file=/etc/pgbackrest/tls-pg-cluster/ca.crt
pg1-host-cert-file=/etc/pgbackrest/tls-pg-cluster/server.crt
pg1-host-key-file=/etc/pgbackrest/tls-pg-cluster/server.key
pg1-path=/var/lib/pgsql/18/data
# pg2-* (10.10.0.45) ve pg3-* (10.10.0.46) aynı biçimde yazılır
```

`/etc/pgbackrest/sunucu/pg-cluster.conf`:

```ini
[global]
log-level-console=info
log-level-file=detail
log-path=/var/log/pgbackrest
tls-server-address=*
tls-server-port=8432
tls-server-ca-file=/etc/pgbackrest/tls-pg-cluster/ca.crt
tls-server-cert-file=/etc/pgbackrest/tls-pg-cluster/server.crt
tls-server-key-file=/etc/pgbackrest/tls-pg-cluster/server.key
tls-server-auth=patroni01.example.com=pg-cluster   # istemci CN'si (node_name) için stanza yetkisi
tls-server-auth=patroni02.example.com=pg-cluster
tls-server-auth=patroni03.example.com=pg-cluster
```
### 5.2 PG düğümleri - `/etc/pgbackrest/pgbackrest.conf` (patroni01-03)

```ini
[global]
repo1-host=10.10.0.47
repo1-host-type=tls
repo1-host-port=8432
repo1-host-ca-file=/etc/pgbackrest/tls/ca.crt
repo1-host-cert-file=/etc/pgbackrest/tls/server.crt   # CN = düğümün node_name değeri
repo1-host-key-file=/etc/pgbackrest/tls/server.key
process-max=2
compress-type=zst
compress-level=1                  # WAL gönderme: zst-1 (yedekler yedek sunucusundaki seviyeyi kullanır)
link-all=y
log-level-console=info
log-level-file=detail
log-path=/var/log/pgbackrest
tls-server-address=*
tls-server-port=8432
tls-server-ca-file=/etc/pgbackrest/tls/ca.crt
tls-server-cert-file=/etc/pgbackrest/tls/server.crt
tls-server-key-file=/etc/pgbackrest/tls/server.key
tls-server-auth=patroni-backup.example.com=pg-cluster
[pg-cluster]
pg1-path=/var/lib/pgsql/18/data
pg1-port=5432
pg1-socket-path=/var/run/postgresql
```
`pgbackrest_archive_async: true` yapılırsa `[global]` bölümüne `archive-async=y` ve
`spool-path=/var/spool/pgbackrest` satırları eklenir. Her PG düğümünde de `tls-server` bölümü
vardır (yedek sunucusunun `backup-standby` ve `check` için düğümlere bağlanabilmesi için; [K9] "Setup TLS
Server"). Sertifikalar projenin **iç CA'sından** üretilir
(`roles/pgbackrest/tasks/certs.yml`; CA özel anahtarı denetleyiciden çıkmaz); depo parolası
`vault.yml` içinde `vault_pgbackrest_cipher_pass` olarak tutulur. PG düğümünün 8432 portu yalnız
yedek sunucusunun adresine açılır.

### 5.3 Patroni entegrasyonu

Yeni kurulumda bu parametreler `patroni.yml` şablonuyla gelir; mevcut kümede `08-backup.yml`
aynı değerleri `patronictl edit-config` ile DCS'e yazar:

```yaml
postgresql:
  parameters:
    archive_mode: "on"            # Yeniden başlatma gerektirir (sıralı: ortak betik patroni-rolling-restart.py; önce replikalar, en son lider)
    archive_command: pgbackrest --stanza=pg-cluster archive-push %p
    archive_timeout: 60           # en geç 60 sn'de bir WAL kapanır; RPO tavanı budur
    restore_command: pgbackrest --stanza=pg-cluster archive-get %f "%p"
```
> **UYARI:** `archive_mode` değişikliği - PostgreSQL yeniden başlatması gerektirir; sıralı yeniden başlatma
> sırasında her üyede bağlantılar kopar, lider en son yeniden başlar (yazma kesintisi). Etkisi
> ölçülmedi. Canlı sistemde onaysız çalıştırmayın.

Replika yeniden kurulumu (reinit) depodan yapılır ve lidere yük bindirmez ([K12]
Patroni "replica imaging"); depoya erişilemezse `basebackup` yöntemine geçilir:

```yaml
postgresql:
  create_replica_methods: [pgbackrest, basebackup]
  pgbackrest:
    command: /usr/bin/pgbackrest --stanza=pg-cluster --delta restore
    keep_data: true
    no_leader: true
    no_params: true
```
### 5.4 Zamanlama (cron, repo host, `pgbackrest` kullanıcısı)

|İş|Varsayılan zamanlama|Değişken|
|-|-|-|
|full|Pazar, saat 01|`pgbackrest_cron_full_dow`, `pgbackrest_cron_backup_hour`|
|diff|Pzt-Cmt, saat 01|`pgbackrest_cron_diff_dow`, `pgbackrest_cron_backup_hour`|
|incr|zamanlanmaz (rol incr işi kurmaz)|-|
|check|her gün, saat 06|`pgbackrest_cron_check_hour`|
|durum özeti (`pgbackrest info`)|300 sn'de bir; cron değil, sürekli süreç `pg-yedek-durum@<stanza>`|`pgbackrest_yedek_durum_aralik_sn`|

Saat değişkenle belirlenir; **dakika** küme ve sunucu özetinden (hash) türetilen sabit bir kaydırmadır
(0-59), böylece çok sayıda kümenin yedeği ortak depolamaya aynı dakikada yüklenmez. `check` dakikası
yedek dakikasından 29 dakika kaydırılır. Cron çıktısı
`/var/log/pgbackrest/cron-<stanza>.log` dosyasına yazılır (logrotate: haftalık, 8 kopya).

> **UYARI:** `pgbackrest backup` (full/diff/incr) - yedeğin alındığı replikada ve yedek sunucusunda
> yoğun disk ve ağ IO'su, zstd sıkıştırma için CPU üretir. Büyük veritabanındaki etkisi ölçülmedi
> (laboratuvar ölçümü: 1.5GB full 11 sn). Canlı sistemde zamanlama dışında onaysız çalıştırmayın.

## 6. İzleme ve alarm

- **Yedek durumu:** yedek sunucusunda `pg-yedek-durum@<stanza>` süreci 300 sn'de bir
  `pgbackrest --stanza=<stanza> info --output=json` çıktısını özetleyip
  `/run/pg-yedek-durum/<stanza>/durum` dosyasına yazar (son yedek zamanı, son full zamanı, stanza
  durum kodu, depodaki en yeni WAL parçası); bu değerler PCP metriği (`mmv.ha.yedek.*`) olarak
  yayınlanır. Yük: yalnız bilgi dosyalarını ve arşiv dizin adlarını okur, yedek verisini okumaz;
  laboratuvar ölçümü: süreç belleği 0,7 MB, başlangıç + ilk tur 60 ms CPU. Depo ortak depolamadaysa
  (NFS/S3) dizin listeleme isteği üretir: etkisi bilinmiyor.
- **Arşiv bekçisi:** her PG düğümünde `pg-arsiv-bekcisi` süreci takılmış arşivleyiciyi fark
  eder; "eski zaman çizgisi parçası depoda zaten var" türündeki takılmayı kendiliğinden onarır,
  diğer her takılmada yalnız uyarı verir (`journalctl -t pg-arsiv-bekcisi`).
- **Alarmlar** (`playbooks/22-grafana-izleme.yml` ile yazılan kurallar): son başarılı yedek > 30
  saat (kritik) | son full > 9 gün (uyarı) | stanza durum kodu 0 değil, 15 dk (kritik) | depodaki
  en yeni WAL parçası liderin 8 parçadan fazla gerisinde, 15 dk (kritik) | WAL arşivleyicisi
  takılı, 10 dk (kritik) | durum metriği 15 dakikadır yenilenmiyor (uyarı).
- WAL arşivi DURMUŞSA `pg_wal` dolmaya başlar; `max_slot_wal_keep_size` disk koruması burada da
  kritiktir. Yedek sunucusunun depo diski doluluğu ayrıca izlenmelidir.

## 7. PITR / geri yükleme tatbikatı runbook'u

> **UYARI:** Bu bölümdeki tatbikatlar kesinti ve veri kaybı üretebilir. `patronictl reinit` (T1) -
> üyenin veri dizinini siler ve depodan yeniden kurar. T2 (`systemctl stop patroni` tüm düğümlerde,
> `patronictl remove`, `pgbackrest ... restore`) - kümeyi TAMAMEN durdurur, DCS kaydını siler ve
> veritabanını hedef zamana geri döndürür; hedef zamandan sonraki tüm işlemler KAYBOLUR.
> `patronictl switchover` (T3) - kısa yazma kesintisi ve bağlantı kopması. T4 (yedek sunucusunu
> kapatma) - arşiv kuyruğu PG düğümlerinde birikir. Canlı sistemde onaysız çalıştırmayın.

Çalışan kümeye dokunmayan düzenli tatbikat için `playbooks/20-yedek-geri-yukleme-tatbikati.yml`
kullanılır: son yedeği bir replikada ayrı bir dizine geri yükler, kopyayı yalnız kendi Unix
soketinde açıp doğrular, süreyi (RTO) yedek sunucusundaki
`/etc/pgbackrest/restore-drill-<stanza>.json` dosyasına yazar (kayıt son tatbikatın kanıtı
olarak tutulur) ve dizini siler.

> **UYARI:** `playbooks/20-yedek-geri-yukleme-tatbikati.yml` - geri yükleme süresince seçilen
> replikada disk ve ağ IO'su üretir ve replikanın PGDATA dosya sisteminde yer kullanır. Büyük
> veritabanındaki etkisi bilinmiyor. Canlı sistemde onaysız çalıştırmayın.

**T1 - Tek düğümün yeniden kurulması (reinit; en sık senaryo):** `patronictl reinit pg-cluster
patroniXX` çalıştırılır; `create_replica_methods` sayesinde üye depodan `--delta restore` ile
geri gelir; süreyi not edin.

**T2 - Yanlış DELETE sonrası PITR (tam küme geri dönüşü)** *(laboratuvar tatbikatında
doğrulanan prosedür - ölçülen RTO: 4 dk 03 sn):*

1.  Hedef zamanı kaydet: `SELECT now()` (felaket işleminden ÖNCEKİ an).
2.  Tüm düğümlerde `systemctl stop patroni` (küme bilinçli durdurulur).
3.  DCS temizliği: `patronictl remove pg-cluster` - onay olarak küme adı ve
    ardından TAM OLARAK `Yes I am aware` yazılır.
4.  Seçilen düğümde (postgres olarak):
    `pgbackrest --stanza=pg-cluster --delta --type=time --target='<hedef zaman>' --target-action=promote restore`
5.  Kurtarmayı (recovery) Patroni DIŞINDA tamamla (KRİTİK - Patroni, DCS'i boş görüp
    veri dizinini lider olarak başlatırken recovery.signal dosyasını yönetir; PITR
    sırasındaki WAL uygulaması denetimli biçimde bitmelidir): önce `pg_ctl -D /var/lib/pgsql/18/data start`,
    sonra `pg_is_in_recovery()` = f olana kadar bekle, VERİYİ DOĞRULA (satır sayısı)
    ve son olarak `pg_ctl stop`.
6.  O düğümde `systemctl start patroni` çalıştırılır; düğüm mevcut veri dizini ile lider olur (DCS
    initialize anahtarını kendisi yazar).
7.  Diğer düğümlerde `systemctl start patroni` - Patroni ayrışmayı (divergence) görüp
    OTOMATİK `pg_rewind` çalıştırır (laboratuvarda gözlendi: ortak checkpoint'e
    geri sarma + streaming, ~30 sn). Geri sarma başarısız olursa yedek yol:
    `patronictl reinit <küme> <üye> --force` (T1 yolu - depodan delta geri yükleme).
8.  `pgbackrest check` + PITR sonrası hemen bir `--type=diff backup` al (yeni
    zaman çizgisinin ilk yedeği); `pgbackrest info` zinciri gösterir.

**T3 - Failover altında arşiv sürekliliği:** `patronictl switchover` sonrasında yeni
liderin `archive-push` yaptığı sistem günlüğünden (journal) doğrulanır (arşiv boşluğu
OLMAMALI: `pgbackrest check`).

**T4 - Yedek sunucusu kaybı:** yedek sunucusu kapatılır; arşivlenemeyen WAL PG tarafında `pg_wal`
altında birikir (`.ready` kuyruğu), küme ETKİLENMEZ; yedek sunucusu dönünce kuyruk kendiliğinden
boşalır. Kesinti uzarsa `pg_wal` doluluğu izlenmelidir.

## 8. Doğrulama listesi ("yedekleme VAR" demeden önce)

Kurulumdan sonra aşağıdaki maddeler sırayla doğrulanır. Parantez içindeki değerler laboratuvar
ölçümleridir; T1-T4 için bölüm 7'deki uyarı geçerlidir.

- [ ] `stanza-create` + `check` temiz (WAL uçtan uca arşivleniyor)
- [ ] full + diff zinciri alınıyor; yedeğin replikadan alındığı (`backup-standby`) günlükten
  doğrulandı
- [ ] T1 geçti (depodan reinit - laboratuvar: 1.5GB / 10.3 sn)
- [ ] T2 geçti: DELETE, ardından PITR, veri geri geldi (laboratuvar: 1000 satır; RTO 4 dk 03 sn
  yazılabilir lider / ~4 dk 40 sn 3 düğüm; replikalar otomatik pg_rewind)
- [ ] T3 geçti (zaman çizgisi değişimlerinde arşiv + .history kesintisiz; laboratuvar: TL5, 6 ve 7)
- [ ] T4 geçti (laboratuvar: depo ~100 sn kapalı, yazmalar sürdü, kuyruk kendiliğinden boşaldı)
- [ ] Şifreleme kanıtı: backup.info dahil depo dosyalarında düz metin YOK (laboratuvar: strings
  taraması 0 eşleşme, aes-256-cbc)
- [ ] Saklama (retention): 3. full yedekten sonra en eski full ve ona bağlı diff yedekleri kendiliğinden silindi
- [ ] Alarm zinciri: archive-push bilinçli bozulunca (yanlış parola) alarm üretildi
- [ ] Failover + gece yedeği çakışması: switchover sırasında çalışan yedeğin davranışı gözlendi
  (yeni liderden devam / hata yönetimi)

Son üç madde (retention, alarm zinciri, failover + yedek çakışması) laboratuvarda
sınanmamıştır; davranışları bilinmiyor.

## 9. Kurulum sırası

Yedekleme, tam kurulum zincirinin (`playbooks/patroni-infra-kur.yml`) bir parçasıdır; çalışan
kümeye sonradan eklemek için `playbooks/08-backup.yml` tek başına çalıştırılır.

1. **Hazırlık:** `inventory/infra.yml` içinde `backup` grubuna yedek sunucusu eklenir
   (`node_public_ip` zorunlu), depo parolası `vault.yml` içine `vault_pgbackrest_cipher_pass`
   olarak yazılır, gerekiyorsa `pgbackrest_repo_disk` ayarlanır (bölüm 4).
2. **`00-preflight.yml`:** yedek sunucusuna erişimi, repo2 ayarlarının tamlığını (bölüm 9b) ve yeni
   kurulacak küme için eski stanza varlığını (bölüm 9c) denetler; sorun varsa hiçbir değişiklik
   yapılmadan durur.
3. **`01-patroni.yml`:** küme, `backup` grubu tanımlıysa arşiv açık olarak kurulur.
4. **`08-backup.yml`** sırasıyla:
   - yedek sunucusu ön hazırlığı (saat dilimi, chrony, ad çözümleme, çekirdek ayarları, günlük
     yönetimi);
   - yedek sunucusu kurulumu (`--tags pgbackrest`): repo diski (LVM + XFS), paket, `pgbackrest`
     kullanıcısı, sertifikalar, küme başına yapılandırma ve TLS sunucusu, firewalld kuralı, cron,
     logrotate, `pg-yedek-durum@<stanza>`;
   - PG düğümlerinde istemci kurulumu (`--tags pgbackrest`): paket, sürüm eşitliği denetimi,
     yapılandırma, TLS sunucusu, firewalld kuralı, `pg-arsiv-bekcisi`;
   - Patroni arşiv ayarının hedef duruma getirilmesi (`--tags patroni_archive`): stanza kimlik
     denetimi (bölüm 9c), `patroni.yml`, DCS parametreleri, gerekiyorsa sıralı yeniden başlatma ve
     gerçek `SHOW archive_mode` değeriyle doğrulama;
   - stanza ve ilk yedek (`--tags stanza`): `stanza-create`, `check`, depoda yedek yoksa ilk full
     yedek, `info`.
5. **`03-security.yml`:** `hosts: all` olduğu için yedek sunucusu da güvenlik sertleştirmesine
   dahildir.
6. **Doğrulama:** bölüm 7 tatbikatları ve bölüm 8 listesi.

## 9b. SEÇENEK 3 - Merkezi yedekleme sistemi (repo2, hibrit)

Kurumsal/merkezi pgBackRest sunucusu, yerel deponun (`patroni-backup`) **yerine
değil YANINA** ikinci kopya olarak eklenir. Tamamen seçimliktir; üç
yedekleme kipi vardır: (1) yedeksiz, (2) yerel depo [varsayılan], (3) yerel + merkezi.

**Resmi belgeye dayanan davranış** ([K9] "Multiple Repositories"):
`archive-push` WAL'ı TÜM depolara gönderir; bir depoya erişilemezse diğerlerine göndermeyi
sürdürür (bunun etkin çalışması için `archive-async=y` gerekir; proje varsayılanında
kapalıdır, repo2 kullanılacaksa `pgbackrest_archive_async: true` yapılmalıdır);
pg_wal ancak HİÇBİR depoya gönderilemezse büyür; **yedekler her depo için ayrı
zamanlanır**; birden çok depo varken geri yüklemede depo belirtilir; replika yeniden kurulumu
(reinit) `--repo=1` (yerel, hızlı) kullanır; felakette merkezi depodan dönüş elle `--repo=2` ile yapılır.

**Uygulama** (gerçek bir merkezi sunucuyla uçtan uca SINANMADI - denetlenenler aşağıda):

- `vars.yml` BÖLÜM G / SEÇENEK 3: `pgbackrest_repo2_enabled`, `pgbackrest_repo2_host` (IPv4),
  `pgbackrest_repo2_host_cn`, `pgbackrest_repo2_tls_port`.
- İstemci şablonu: koşullu repo2 bloğu + merkezi CN'e tls-server-auth + düğümün
  güvenlik duvarında merkezi sunucu IP'sine izin. Kapalıyken şablon çıktısı repo2'siz kurulumla BİREBİR aynıdır.
- `preflight`: tamlık denetimi (grup şartı, IPv4 zorunluluğu, CN) - eksik varsa
  kurulum başlamadan, ne yapılacağını söyleyen bir hatayla durur.
- **Karşı taraf paketi** (`--tags repo2`): iç CA'dan merkezi sunucu sertifikası (CN
  + IP SAN), karşı taraf yapılandırma parçası (auth satırları + stanza bölümü +
  backup-standby), adım adım README (en az 2.55 sürüm şartı, ağ, TLS A/B seçeneği,
  cron ve saklama önerisi, devreye alma SIRASI, geri alma). Çıktı: denetleyicide
  `tls/repo2-paket/` (.gitignore ile git dışında tutulur; .key yalnız güvenli kanalla iletilir).

**Devreye alma sırası** (sıra yanlış olursa arşiv kuyruğu birikir): paketi üret,
merkezi sunucu sorumlusuna ilet, karşı taraf uygulayıp stanza-create çalıştırsın ve "hazırız" desin,
sonra `pgbackrest_repo2_enabled: true` yap, 08-backup çalıştır ve iki tarafta `check`/`info`
karşılaştır.


**Doğrulananlar** (laboratuvar): lint/sözdizimi denetimi temiz; olumsuz ön denetim sınaması
(eksik sunucu) açık bir hata verdi; paket üretimi + sertifika CA doğrulaması (openssl
verify, SAN=CN+IP) + yapılandırma parçasının birleştirilmiş INI olarak sınanması; istemci şablonunun
açık ve kapalı durumdaki çıktı farkı; `--repo=1` koşul testi. **Karşı tarafla ilk uçtan uca
test, gerçek merkezi sunucu tahsis edilince yapılmalıdır** (kabul ölçütü: iki depoda da
check temiz + merkezi depoda full yedek).

## 9c. Stanza kimliği ön denetimi

**Sorun:** bir küme sıfırdan yeniden kurulduğunda yeni bir veritabanı kimliği (system-id) alır. Yedek
sunucusunda aynı adlı eski stanza duruyorsa `stanza-create` kimlik uyuşmazlığıyla başarısız olur. Arşiv o ana
kadar açılmış olduğundan `archive_command` başarısız kalır ve WAL `pg_wal` altında birikir.

**Önlem (iki denetim):**

1. **Erken denetim - yeni kurulum için asıl koruma.** `00-preflight.yml` (zincirde işletim
   sistemi güncellemesinden önce) ve `01-patroni.yml` küme kurulmadan
   önce bakar: kümenin hiçbir düğümünde PostgreSQL veri dizini yoksa (küme yeni kurulacak) ve yedek sunucusunda
   aynı adlı stanza varsa (`backup.info` ya da `archive.info`, kopyaları dahil) çalıştırma bu playbook'ta hiçbir şey
   değiştirmeden DURUR (`roles/pgbackrest/tasks/stanza_erken_denetim.yml`). Yalnız okur: düğüm başına ve yedek
   sunucusunda birer varlık denetimi. Kurulu kümede ve kurulu kümeye düğüm eklerken durdurmaz. Sınırlar: bir
   düğüm ya da yedek sunucusu okunamazsa uyarır, DURDURMAZ (eski stanza gözden kaçabilir); yalnız birinci depoya
   (repo1) bakar; her `00` ve `01` çalıştırmasında (`--tags` ve `--check` dahil) çalışır. Laboratuvarda sıfırdan
   kurulumda sınandı: eski stanza varken zincir ön denetimde hiçbir değişiklik yapmadan durdu.
2. **Kimlik denetimi.** `08-backup.yml`, `patroni.yml` dosyasını yazmadan önce kümenin system-id değeri ile
   yedek sunucusundaki aynı adlı stanzanın system-id değerini karşılaştırır
   (`roles/pgbackrest/tasks/stanza_kimlik_denetimi.yml`). Kurulu kümedeki uyuşmazlıkları yakalar.

**Neden iki denetim:** kimlik denetimi sıfırdan kurulumda GEÇ kalır. Küme `01`
adımında arşiv açık olarak kurulur (`backup_enabled`); stanza `08` adımında oluşturulduğu için arada
`archive-push` her sıfırdan kurulumda geçici olarak başarısızdır. Eski stanza duruyorsa `08` adımındaki denetim çalıştırmayı durdurur, stanza
hiç oluşturulmaz ve başarısızlık KALICI olur. Laboratuvar ölçümü: denetim durdurduğunda liderde 36 başarısız arşiv
denemesi, arşivlenen WAL 0 (eski stanzasız kurulumdaki geçici sayı ile karşılaştırılmadı). Kimlik denetimi durdurduysa WAL
birikmektedir: `pg_wal` doluluğu izlenir, karar geciktirilmez.

| Durum | Davranış |
|---|---|
| Stanza yok | Çalıştırma sürer (stanza sonraki adımda oluşturulur) |
| Kimlikler eşleşiyor | Çalıştırma sürer |
| Kimlikler farklı | Çalıştırma DURUR; `patroni.yml` ve DCS bu adımda değişmez (yedek sunucusu ve istemci kurulum adımları bu noktada çalışmıştır). Küme arşiv açık kurulduysa arşiv başarısızdır ve WAL birikir |
| Stanza kimliği okunamadı | Uyarı yazılır, çalıştırma sürer (denetim yapılamamıştır) |

**Yük:** yalnız okur. Düğümde tek sorgu, yedek sunucusunda `pgbackrest info` (stanzanın bilgi dosyaları
ve arşiv dizini listesi; yedek verisi okunmaz). Laboratuvar ölçümü: iki okuma toplam 0,9 - 2,0 sn, küme başına bir kez.

**Çalıştırma durduysa (karar DB ekibinindir; otomasyon eski stanzaya dokunmaz):**

1. Nedeni belirleyin: küme yeniden mi kuruldu, aynı stanza adını başka bir küme mi kullanıyor, ana sürüm
   yükseltmesi mi yapıldı (bu durumda `stanza-upgrade` gerekir, stanza kenara alınmaz).
2. Eski yedekler saklanacaksa stanza kenara alınır (geri alınabilir; laboratuvarda iki kez uygulandı).
   Yedek sunucusunda `root` olarak; komutlar `runuser` ile `pgbackrest` kullanıcısı adına çalıştırılır
   (`pgbackrest` komutu `root` ile çalışmaz, "must not be run as the root user" hatası verir). İlk iki satır
   ön denetimdir: `pgrep` çıktısında bu stanza için yalnız `server` satırı olmalı (çalışan yedek ya da arşiv
   işi yok), `stat` iki dizin için aynı sayıyı vermelidir (aynı dosya sistemi):

   ```
   pgrep -a pgbackrest
   stat -c '%d %n' /var/lib/pgbackrest/archive /var/lib/pgbackrest/backup
   runuser -u pgbackrest -- pgbackrest --stanza=<stanza> stop
   runuser -u pgbackrest -- mv /var/lib/pgbackrest/archive/<stanza> /var/lib/pgbackrest/archive/<stanza>.onceki-<tarih>
   runuser -u pgbackrest -- mv /var/lib/pgbackrest/backup/<stanza>  /var/lib/pgbackrest/backup/<stanza>.onceki-<tarih>
   runuser -u pgbackrest -- pgbackrest --stanza=<stanza> start
   ```

   UYARI (etki): `stop` bu stanzanın çalışan yedek ve arşiv işlerini keser; çalışan iş varken uygulanmaz.
   `mv` aynı dosya sisteminde yalnız ad değiştirir (veri kopyalanmaz). Dizinler farklı dosya sistemindeyse `mv` tüm
   yedeği kopyalar ve yoğun disk yükü üretir; o durumda uygulanmaz. Diğer stanzalar etkilenmez.
   Geri alma: `stop`, iki dizini eski adına döndür, `start`.
3. `08-backup.yml` yeniden çalıştırılır.

Kenara alınan dizinler yer kaplamayı sürdürür ve saklama (retention) kurallarının dışındadır; silinmeleri
ayrı bir karardır.

**Denetimi kapatma (bilinçli):** `-e pgbackrest_stanza_kimlik_denetimi=false` (iki denetimi de kapatır).

**Stanza adı verilmeden `pgbackrest info`:** çok kümeli yedek sunucusunda depo şifreleme ayarları her kümenin
kendi bölümündedir (`/etc/pgbackrest/conf.d/<stanza>.conf`). Stanza adı verilmezse bu bölümler yüklenmez,
şifreli bilgi dosyası çözülmeden okunur ve her stanza için `status: error (other)`, `cipher: none` ve
`FormatError ... Salted__` görünür. Bu bir arıza DEĞİLDİR; komut her zaman `--stanza=<stanza>` ile çalıştırılır.
Kenara alınmış (`.onceki-<tarih>`) dizinler de adsız çıktıda stanza gibi listelenir.

**Sınanmayanlar:** ana sürüm yükseltmesi sonrası durum (birden çok db kaydı), ikinci depo (repo2) açıkken
çıktı, stanza dizini olup bilgi dosyası olmayan durum, RHEL 8 ve 10.

## KAYNAKÇA

- **[K9]** pgBackRest User Guide (RHEL) - TLS server kurulumu, backup-standby,
  eşzamansız arşivleme, birden çok depo, PITR geri yükleme örnekleri
  <https://pgbackrest.org/user-guide-rhel.html>
- **[K10]** pgBackRest Configuration Reference - repo1-block/bundle/cipher,
  retention, process-max, tls-server-* seçenekleri
  <https://pgbackrest.org/configuration.html>
- **[K11]** pgBackRest Releases - v2.55.0 "PostgreSQL 18 Support" (2025-04-21)
  <https://pgbackrest.org/release.html>
- **[K12]** Patroni - Replica imaging & bootstrap (`create_replica_methods:
  pgbackrest`) <https://patroni.readthedocs.io/en/latest/replica_bootstrap.html>
