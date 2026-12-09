# DONANIM ÖNERİLERİ - ENTERPRISE HEDEF İŞ YÜKÜ

[English](../en/donanim-onerileri.md) | **Türkçe**

**Sürüm:** v2.6.1 (2026-12-09) | **Destek:** destek@akyuz.tech

**Hedef:** anlık 5.000 istemci bağlantısı | 1.000 yazma/sn | 4.000 okuma/sn
(laboratuvar test ortamının ~100 katı)

**Küme:** pg-cluster (PostgreSQL 18 + Patroni 4 + etcd 3.7)

> **NOT:** Tüm öneriler resmi ve belgelenmiş kaynaklara dayanır (belge sonundaki Kaynaklar bölümü).
> Nihai boyutlandırma HER ZAMAN kendi iş yükünüzle test edilmelidir - bu projedeki
> `05-db-test.yml` (pgbench) ve `tests/auto-tune-simulasyon.yml` bu doğrulamanın araçlarıdır.

> **UYARI:** `05-db-test.yml` (`pgbench`) - veritabanına yoğun CPU, disk IO ve bağlantı yükü
> bindirir; çalışan uygulamaları yavaşlatabilir. Etkisi ölçülmedi. Canlı sistemde onaysız
> çalıştırmayın.

## 1. İŞ YÜKÜ ANALİZİ - 5000 bağlantı ne İSTEMEZ?

En kritik mimari gerçek: 5.000 istemci bağlantısı, 5.000 PostgreSQL bağlantısı demek değildir. PostgreSQL
her bağlantı için ayrı süreç açar; binlerce arka uç süreci CPU zamanlayıcısı ve bellek üzerinde ağır
yüktür (PostgreSQL wiki - "Number Of Database Connections": en iyi verim genelde çekirdek
sayısının küçük katlarında alınır [K1]). Bu yüzden mimari şöyledir:

```
5.000 istemci → HAProxy (L4) → PgBouncer (transaction pooling)
              → ~100-200 gerçek PG bağlantısı → PostgreSQL
```

1.000 yazma/sn + 4.000 okuma/sn, ortalama sorgu 2-10ms ise AKTİF eşzamanlılık 5000 TPS x
0.005s hesabıyla yaklaşık 25-50 sorgudur; 200 PG bağlantısı fazlasıyla yeter. Havuzlama, auto_tune
bütçe modeliyle bağlantı yuvası (slot) taşmasına karşı güvence altındadır (pool+reserve toplamı en çok
max_connections - superuser_reserved - pay (headroom) kadar olur; `tests/auto-tune-simulasyon.yml` I5).

## 2. CPU - PostgreSQL düğümleri: en az 20-32 çekirdek

- 25-50 aktif sorgu + autovacuum (en çok 8) + walsender(2) + checkpoint/bgwriter + paralel işçi
  havuzu düşünüldüğünde 32 fiziksel çekirdek dengeli hedeftir; 20 çekirdek alt sınırdır (hedef yükte
  en çok ~%60-70 kullanım).
- SMT/Hyper-Threading açık kalabilir; ölçüm vCPU değil GERÇEK çekirdekle yapılmalı. NUMA:
  çift soketli sistemde PostgreSQL belleğini NUMA düğümleri arasında dağıtmak (interleave) yerine tek
  NUMA düğümüne sığan shared_buffers tercih edin [K1][K2].
- auto_tune davranışı (simülasyonla doğrulandı): 32 çekirdekte `max_worker_processes=32`,
  `max_parallel_workers=16`, per_gather=4 (üst sınır 8), `autovacuum_max_workers=8`.
- HAProxy/PgBouncer düğümleri: HAProxy az çekirdekle çok iş yapar (nbthread=8 ile 16 bin bağlantı);
  PgBouncer TEK İŞ PARÇACIKLIDIR [K5] - havuzlayıcının CPU'su doyduğunda çözüm daha güçlü çekirdek
  değil, so_reuseport ile ek pgbouncer süreçleridir (`pgbouncer_so_reuseport: true` +
  ikinci servis; PgBouncer belgeleri bu yöntemi resmi olarak destekler [K5]). 8-16 çekirdekli
  LB düğümü hedef yük için yeterlidir.

## 3. RAM - PostgreSQL düğümleri: 1TB hedefi doğru, dağılımı önemli

- **shared_buffers:** PostgreSQL resmi belgesi %25'i "makul başlangıç" kabul eder ve daha
  büyük değerlerin faydasının iş yüküne bağlı olduğunu, işletim sistemi önbelleğiyle ÇİFT tamponlama
  olduğunu vurgular [K2]. 1TB'de sınırsız %25 = 256GB eder ve checkpoint sırasında yoğun yazma dalgası
  riski doğurur; auto_tune bu yüzden 64GB ÜST SINIR uygular (`auto_tune_shared_buffers_max_mb` - iş yükü testiyle bilinçli
  yükseltilebilir). Kalan RAM boşa gitmez: işletim sistemi sayfa önbelleği (page cache) 4.000 okuma/sn'nin
  asıl hızlandırıcısıdır ve effective_cache_size (RAMx0.75) planlayıcıya bunu bildirir [K2].
- **huge_pages:** RAM en az 64GB ise auto_tune 'on' seçer - PostgreSQL belgesi büyük
  shared_buffers için huge page kullanımını önerir (TLB baskısını düşürür) [K2]. 64GB shared_buffers için
  ~37.7k x 2MB sayfa (+%15 pay) otomatik ayrılır.
- **work_mem:** bütçe modeli (RAMx0.05/profil/eşzamanlılık) 1TB'de 209MB üretir (üst sınır
  256MB) - sıralama/hash işlemlerinin diske taşmasını azaltır; teorik en kötü durum raporda açıkça
  gösterilir ve RAM'i aşarsa uyarı üretilir.
- **1TB+ öneri notu:** `vm.nr_hugepages` ayarı açılış sonrası bellek parçalanmasından
  etkilenmesin diye kurulumdaki yeniden başlatmadan (03-security) sonra doğrulanır; hedef sayı sysctl
  ile kalıcıdır.

## 4. DİSK - Enterprise NVMe: PLP olmadan OLMAZ

- **ZORUNLU ÖZELLİK:** Güç kaybı koruması (Power-Loss Protection, PLP; kurumsal/veri merkezi sınıfı NVMe).
  PostgreSQL dayanıklılığı fsync'in GERÇEKTEN kalıcı olmasına dayanır; belge, yazma önbelleği
  güvenilir biçimde boşaltılmayan disklerin güç kaybında veritabanını BOZABİLECEĞİNİ açıkça
  söyler [K3]. Tüketici sınıfı NVMe'ler fsync'te ya veriyi kalıcı yazmadan "tamam" der ya da
  önbellek boşaltma (cache-flush) yüzünden ~50-100 kat yavaşlar; PLP'li kurumsal NVMe, veri
  önbellekteyken fsync'e güvenle "tamam" diyebilir; sonuç hem doğru hem hızlıdır.
- **IOPS/gecikme hedefi:** 1.000 yazma/sn, yaklaşık 1.000+ WAL fsync/sn demektir (grup commit ile daha az) +
  checkpoint/heap yazmaları + autovacuum. Datacenter NVMe'lerin tipik 4K rastgele yazma
  performansı (yüz binlerce IOPS, <100us gecikme) bu hedefi onlarca kat payla karşılar -
  kritik ölçüt IOPS değil, senkron yazma GECİKMESİDİR (commit gecikmesinin alt sınırı).
- **Düzen:** WAL AYRI NVMe (sıralı yazma yalıtımı - bu proje `separate_wal` ile zaten
  yapıyor), PGDATA ayrı NVMe. WAL disk boyutu: auto_tune'un dosya sistemi sınırları (max_wal en çok %40,
  wal_keep en çok %15, slot üst sınırı + 3GB yedek pay) nedeniyle ÖNERİ en az 500GB'tır - 1TB RAM'de
  64GB'lık max_wal rahatça sığar, replika bakımı sırasında slot birikimine yer kalır.
- **Dosya sistemi:** XFS (RHEL varsayılanı; proje LVM+XFS kullanıyor). RAID gerekiyorsa NVMe
  için RAID10 (yazma cezası yok); parite RAID (5/6) WAL için uygun değildir.
- **DOĞRULAMA ZORUNLU - fsync sondası (laboratuvar test ortamından çıkan ders):** "NVMe" etiketi
  yetmez; kurulum ÖNCESİ WAL dosya sisteminde benzersiz bloklu dsync sondası çalıştırın (komut:
  `DBA-HANDBOOK.md` bölüm 21.5).
  OTOMASYON: `playbooks/11-disk-kalibrasyon.yml` bu sondayı ve planlayıcı
  parametre ölçümlerini (random_page_cost oranı, iodepth IOPS platosundan
  effective_io_concurrency) otomatikleştirir; fiziksel ortamda `-e disk_kalib_full=true`
  (300 sn kararlı durum) ile çalıştırın; rapor `reports/disk-kalibrasyon-<host>-<tarih>.txt`
  dosyasına yazılır.
  Laboratuvar test ortamında virtio diskler ilk ~300-350MB'ı ana makinenin (host) yazma önbelleği sayesinde ~4.5MB/s
  hızla aldı, sonra kalıcı olarak ~1.2MB/s'ye (fsync ~1.7 ms'den 6.7 ms'ye) düştü; bu yüzden sürekli yazma TPS'i 60-80 sn sonra
  yarılandı. Ölçüm pencereleri arasında MB/s sabit kalmıyorsa o depolama 1.000 yazma/sn hedefinin
  kararlı durumdaki alt sınırını BELİRLER; kapasite planı ilk dakikanın önbellek sayesinde yüksek
  görünen sayılarına dayandırılamaz.

> **UYARI:** fsync sondası ve `playbooks/11-disk-kalibrasyon.yml` - WAL/veri diskinde yoğun
> senkron yazma ve IO ölçüm yükü üretir (`-e disk_kalib_full=true` ile 300 sn); aynı diski
> kullanan çalışan veritabanında commit gecikmesini artırabilir. Etkisi ölçülmedi. Kurulum
> öncesi ya da test sunucusunda çalıştırın; canlı sistemde onaysız çalıştırmayın.

## 5. AĞ - 10/25GbE: bant genişliği değil GECİKME tasarımı

- Kapasite matematiği: 1.000 yazma/sn x ~1-5KB WAL kaydı yaklaşık 1-5MB/s eder; 2 replika ile
  replikasyon <100Mbit/s olur. 25GbE'de bant genişliği sorunu YOKTUR; asıl kazanım DÜŞÜK GECİKMEDİR:
  eşzamanlı çoğunluk kipi (quorum sync) her commit'e küme ağının gidiş-dönüş süresini (RTT) ekler (yerel 25G ~0.05-0.2ms - commit başına ihmal
  edilebilir; laboratuvar ölçümü: 200k satır CREATE TABLE AS 218ms, quorum açıkken).
- İKİ AYRI AĞ mimarisi korunmalı (bu proje: public + küme ağı) - pgbench yükü veya yedekleme
  trafiği etcd kalp atışlarını ASLA geciktirmemeli.
- etcd, resmi donanım kılavuzuna göre ağ gecikmesine duyarlıdır: kılavuz üyeler arası düşük RTT ve
  kayıpsız L2 önerir [K4]. 10/25G LAN idealdir; WAN'a yayılmış etcd bu mimaride desteklenmez.
- Jumbo frame (MTU 9000) küme ağında replikasyon/etcd için isteğe bağlı bir iyileştirmedir -
  açılacaksa uçtan uca tutarlı olmalı.

## 6. etcd DÜĞÜMLERİ - resmi kılavuz değerleri

etcd.io donanım kılavuzu [K4]:

- Küçük/orta küme: 2-4 çekirdek, 8GB RAM yeterli; disk için kritik olan ARDIŞIK YAZMA
  GECİKMESİ (WAL fsync) - en az "50+ ardışık IOPS" gerekir, NVMe ile fazlasıyla sağlanır. etcd
  belgeleri disk gecikmesinin lider seçim kararlılığını doğrudan etkilediğini vurgular.
- Bu proje etcd'yi Patroni ile birlikte PG düğümlerinde barındırır - bu düzen hedef ölçekte de geçerlidir
  (etcd yükü Patroni ile ~10 yazma/10sn) AMA iki koşulla: (a) etcd verisi PG I/O'sundan ayrı
  diskte/LV'de kalmalı, (b) otomatik sıkıştırma (auto-compaction) açık olmalı (bu proje: periodic/1h) ve izlenmeli (dbSize,
  "database space exceeded" alarmı).
- OOM koruması: etcd `OOMScoreAdjust=-1000` (proje uyguluyor) - 1TB RAM'de bile OOM olasılığı
  tasarımda göz ardı edilmemeli.

## 7. HAProxy / PgBouncer DÜĞÜMLERİ

- **HAProxy:** nbthread=8 ile 5000+ bağlantıyı rahat taşır (tek çekirdekte saniyede yüz binlerce L4
  bağlantı kapasitesi; resmi belgeler maxconn/backlog ayarlarını temel sınır olarak gösterir [K6]).
  Bu proje: maxconn=threadx2000 (=16000); bind backlog değeri çekirdeğin somaxconn değeriyle
  (`sysctl_somaxconn`: 16384) sınırlanır.
- **PgBouncer** (tek iş parçacığı [K5]): hedef 5.000 istemci + 5.000 TPS havuzlayıcıyı TEK
  süreçte bir çekirdeğin ~%50-80'ine çıkarabilir. Ölçekleme yolu:
  1. `pgbouncer_so_reuseport: true`
  2. `pgbouncer@.service` şablonuyla 2-4 süreç (aynı port; yükü çekirdek dağıtır) -
     PgBouncer belgelerindeki resmi çok süreçli kullanım.

  İzleme eşiği: pgbouncer süreci tek çekirdeğin %70'ini aşarsa yeni süreç ekleyin
  (SHOW STATS/journal CPU).
- **RAM:** bağlantı başına ~10KB pgbouncer + HAProxy oturum belleği; 5.000 bağlantı için toplam yüzlerce MB
  düzeyindedir; 16-32GB'lık LB düğümü fazlasıyla yeter.

## 8. ÖRNEK BOM (hedef yük için referans yapılandırma)

**3 x PostgreSQL/Patroni düğümü:**

| Bileşen | Değer |
|---|---|
| CPU | 2x16c (32 çekirdek) veya 1x32c, 2.5GHz+ |
| RAM | 1TB DDR5 ECC |
| Disk | 2xNVMe PLP (RAID1) işletim sistemi; 2xNVMe PLP en az 3.2TB (RAID1/10) PGDATA; 2xNVMe PLP en az 500GB (RAID1) WAL; etcd ayrı LV (işletim sistemi diskinde olabilir) |
| Ağ | 2x25GbE (public) + 2x25GbE (küme ağı, yalıtılmış VLAN) - LACP/bond |

**2 x HAProxy/PgBouncer düğümü:**

| Bileşen | Değer |
|---|---|
| CPU | 8-16c |
| RAM | 32GB |
| Ağ | 2x10/25GbE |
| Disk | NVMe işletim sistemi (günlükler için yeterli) |

**Doğrulama araçları:** `tests/auto-tune-simulasyon.yml` (formüller), `05-db-test.yml`
pgbench scale en az 1000 + `-C` ile yoğun bağlantı açma testi, `06-health-report.yml` (kurulum sonrası
başvuru ölçümü).

## 8b. OS AYAR KATMANI - tuned / KSM / log yönetimi

Donanım tek başına yetmez; RHEL'in işletim sistemi katmanı da hedef yüke göre ayarlanır. Bu projede
os_tune + logging rolleri bunu otomatikleştirir.

> **UYARI:** os_tune rolü çalışan sistemde tuned profilini ve sysctl değerlerini (dirty_bytes,
> readahead, force_latency) değiştirir, ksm/ksmtuned servislerini durdurur ve
> `/sys/kernel/mm/ksm/run=2` ile birleşmiş sayfaları geri ayırır. Çalışan veritabanı
> üzerindeki etkisi ölçülmedi. Canlı sistemde onaysız çalıştırmayın.

### a) tuned

tuned, RHEL 9'da VARSAYILAN OLARAK ETKİNDİR ve VM'lerde 'virtual-guest' profilini uygular
(swappiness=30, dirty %30 - veritabanına uygun değil). Tespit edilen gerçek çakışma:
throughput-performance profil zinciri 'readahead=>4096' uygular ve pg_tune'un NVMe için
yazdığı readahead=0 udev değerini açılışta uyarı vermeden geçersiz kılar. Çözüm: os_tune rolü, RHEL'in resmi
'tuned-profiles-postgresql' paketini temel alan 'patroni-postgresql' profilini kurar [K8]:

- `force_latency=1`: derin C-state'ler kapatılır; commit gecikmesinin p99 değeri düşer (paket profilinin
  kendi önlemi)
- `dirty_bytes=512MB` / `dirty_background_bytes=64MB`: paket profili MUTLAK BAYT kullanır;
  1TB RAM'de %15 oran = 157GB kirli sayfa birikimi (checkpoint sırasında yoğun I/O dalgası) olurdu.
  pg_tune sysctl şablonu da aynı kuralı kullanır (`pg_os_dirty_policy: auto` - RAM en az
  32GB ise bayt, altında oran; İKİ kaynak AYNI değeri yazar).
- THP: paket de proje de 'never' kullanır (uyumlu; açıkça ayrılan huge_pages +
  MADV_HUGEPAGE) - profilde bilinçli olarak yeniden tanımlanır.
- readahead: proje değeriyle aynı yapılır (NVMe: 0); böylece yukarıdaki fark edilmeyen geçersiz kılma sorunu giderilir.

LB düğümleri: 'patroni-haproxy' profili (network-throughput + force_latency=1;
network-latency'nin [bootloader] çekirdek komut satırı değişikliği bilinçli olarak ALINMADI - grub'a dokunulmaz).

Değişmez kural: `/etc/tuned/tuned-main.conf` `reapply_sysctl=1` sayesinde profil ne olursa olsun
`/etc/sysctl.d` (`90-postgresql.conf`, `80-ha-security.conf`) değerleri en son uygulanır ve geçerli
olur; os_tune bunu her çalıştırmada sağlar.

### b) KSM / ksmtuned

DB sunucusunda KAPALI olmalı. KSM yalnızca çok sayıda benzer VM barındıran hipervizörlerde
RAM kazandırır; DB düğümünde ksmd CPU tüketir ve birleştirilmiş sayfaya ilk yazmada copy-on-write
yüzünden ani gecikme oluşur; huge page'ler zaten birleştirilmez; kazanç sıfır, maliyet gerçektir.
os_tune rolü ksm/ksmtuned servislerini durdurur, maskeler ve birleşmiş sayfaları geri ayırır
(`/sys/kernel/mm/ksm/run=2`).

### c) Log yönetimi

2+ yıl kesintisiz çalışmada günlük kaynaklı disk dolması İMKANSIZ olmalı (logging rolü):

- journald: `Storage=persistent` (yeniden başlatma/failover sonrası kök neden analizi için) + alan boyutundan
  türetilen `SystemMaxUse`/`SystemKeepFree` (`/var/log/journal` kendi LV'sindeyse alanın %70'i,
  %25 boş; paylaşımlı alanda %10 ve en çok 2 GiB - LB: 4 GiB -, %15 boş) +
  `MaxRetentionSec=28day`; böylece üst sınır kesindir.
- Hız sınırı (rate limit) HESAPLANARAK ayarlanır: HAProxy tcplog bağlantı BAŞINA satır üretir; 5000
  bağlantı/sn x 30 sn pencere = 150 bin ileti - systemd varsayılanı (10k) da projenin genel değeri (50k)
  de günlük satırlarını UYARI VERMEDEN atardı. LB
  düğümlerinde burst=200000 (`group_vars/haproxy.yml`).
- HAProxy local0/local1 `/var/log/haproxy/*.log` dosyalarına yazılır ve 'stop' kuralı konur: yoksa tüm trafik günlüğü
  `/var/log/messages` dosyasına yazılır ve haftalık varsayılan döndürme hedef yükte yetersiz kalır.
- logrotate: daily + maxsize (500M haproxy / 200M pgbouncer), rotate 14, compress;
  logrotate.timer etkinliği ve TÜM logrotate yapılandırma sözdizimi kurulum sırasında doğrulanır
  (bozuk tek bir dosya tüm döndürmeyi durdurabilir).

## 9. ÖNERİLEN KABUL TEST LİSTESİ (canlıya geçiş öncesi)

> **UYARI:** Bu listedeki testler yük ve kesinti üretir: `pgbench` (yoğun CPU/IO/bağlantı
> yükü), fsync sondası (en az 1GB senkron yazma), `patronictl switchover` ve `kill -9` lider
> (yazma kesintisi, bağlantı kopması, failover), WAL diskini bilinçli doldurma (yazmaların
> durması riski), etcd üye kaybı (çoğunluk riski), 24 saatlik dayanıklılık (soak) testi. Etkileri hedef
> donanımda ölçülmedi. Yalnız canlıya geçiş ÖNCESİNDE çalıştırın; canlı sistemde onaysız
> çalıştırmayın.

Hedef donanım, üzerinde uygulama çalışmaya başlamadan önce aşağıdaki testlerle kabul edilir:

- fsync sondası: WAL dosya sisteminde benzersiz bloklu dsync yazma (en az 1GB) - pencereler arası MB/s
  SABİT kalmalı (`DBA-HANDBOOK.md` bölüm 21.5)
- pgbench scale en az 1000, clients=500+ (pgbouncer üzerinden) - TPS/gecikme; yazma
  senaryoları en az 5 dk, KARARLI DURUM raporlanır (ilk 60-80sn ısınma)
- pgbench -C (her işlemde yeni bağlantı) - yoğun bağlantı açma;
  listen_backlog/somaxconn doğrulaması
- Failover tatbikatı yük ALTINDA (`patronictl switchover` + `kill -9` lider)
- Replika gecikme koruması (lag-guard) tatbikatı
- Disk dolumu tatbikatı: WAL diskini bilinçli doldur, ardından max_wal dosya sistemi sınırını, slot üst sınırını ve
  alarm zincirini doğrula
- etcd üye kaybı + geri dönüş; compaction sonrası dbSize gözlemi
- `tuned-adm active` = patroni-postgresql/patroni-haproxy; KSM kapalı
  (`cat /sys/kernel/mm/ksm/run` çıktısı 0 ya da 2); readahead beklenen değerde
  (`cat /sys/block/*/queue/read_ahead_kb`)
- Günlük dayanıklılığı: pgbench yükü altında `journalctl --disk-usage` üst sınırın içinde kalmalı;
  `/var/log/haproxy` günlükleri maxsize değerinde döndürülmeli; `/var/log/messages` dosyasına HAProxy
  trafik günlüğü YAZILMAMALI
- 24 saatlik dayanıklılık (soak) testi, ardından 06-health-report ve PCP 1 dk çözünürlüklü analiz


## Kaynaklar

Resmi ve belgelenmiş kaynaklar. Atıf yapılan anahtar kavramlar kaynak metninde doğrulanmıştır.
Projenin kurduğu seriler: PostgreSQL 18, etcd 3.7, PgBouncer 1.26, HAProxy 3.4.

- **[K1]** PostgreSQL Wiki - "Number Of Database Connections"
  <https://wiki.postgresql.org/wiki/Number_Of_Database_Connections>
- **[K2]** PostgreSQL Docs - "Server Configuration: Resource Consumption" (shared_buffers
  %25 başlangıç önerisi, huge_pages, work_mem)
  <https://www.postgresql.org/docs/current/runtime-config-resource.html>
- **[K3]** PostgreSQL Docs - "Reliability and the Write-Ahead Log" (fsync/yazma önbelleği
  güvenilirliği, güç kaybı bozulması uyarısı)
  <https://www.postgresql.org/docs/current/wal-reliability.html>
- **[K4]** etcd Docs - "Hardware recommendations" (CPU/RAM/disk gecikmesi, ağ önerileri;
  v3.6 belge sayfası)
  <https://etcd.io/docs/v3.6/op-guide/hardware/>
- **[K5]** PgBouncer Docs - tek iş parçacığı mimarisi, so_reuseport ile çok süreçli kullanım,
  max_prepared_statements, listen_backlog <https://www.pgbouncer.org/config.html>
- **[K6]** HAProxy 3.4 Configuration Manual - maxconn, backlog, zaman aşımı anlamları, option
  tcpka <https://docs.haproxy.org/3.4/configuration.html>
- **[K7]** Patroni Docs - "Replication Modes" (synchronous/quorum mode)
  <https://patroni.readthedocs.io/en/latest/replication_modes.html>
- **[K8]** RHEL 9 `tuned-profiles-postgresql` 2.27.0-1.el9 - resmi PostgreSQL tuned profili
  ("postgresql"). Web kaynağı değil PAKETİN KENDİSİ: RPM depodan indirildi
  (`dnf download` + `rpm2cpio`) ve profil içeriği (force_latency=1, dirty_bytes mutlak bayt,
  swappiness=3, THP=never) dosyanın kendisinden doğrulandı.

**DOĞRULAMA İLKESİ:** belge atfı tek başına yeterli sayılmaz - davranış hedef sürümün
KENDİSİNDE test edilir. Bu ilkenin gerekçesi somuttur: yalnız belge atfına dayanan bir öneri
(pg_wal_replay_wait) çalışan laboratuvar kümesindeki PG 18.4'te pg_proc sorgusuyla çürütülmüş
ve LSN yoklama (poll) yöntemine çevrilmiştir.
