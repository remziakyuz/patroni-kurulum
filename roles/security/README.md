# Security Role - Güvenlik Sertleştirme

Patroni HA kümesi ve HAProxy node'larına uygulanan çok katmanlı güvenlik sertleştirme rolü.  
Amaç: kullanıcıların ve proseslerin birbirini ya da sistem servislerini olumsuz etkilemesini önlemek.

---

## İçindekiler

1. [Tasarım Felsefesi](#1-tasarım-felsefesi)
2. [Güvenlik Katmanları - Genel Bakış](#2-güvenlik-katmanları---genel-bakış)
3. [PAM Kaynak Limitleri](#3-pam-kaynak-limitleri)
4. [Per-User Systemd Slice İzolasyonu](#4-per-user-systemd-slice-izolasyonu)
5. [Kernel / Sysctl Parametreleri](#5-kernel--sysctl-parametreleri)
6. [Systemd Servis Sertleştirme](#6-systemd-servis-sertleştirme)
7. [Dosya Sistemi Sertleştirme](#7-dosya-sistemi-sertleştirme)
8. [SSH Sertleştirme](#8-ssh-sertleştirme)
9. [Ağ ve Firewalld Koruması](#9-ağ-ve-firewalld-koruması)
10. [Audit Loglama](#10-audit-loglama)
11. [Servis Uyumluluğu - Özel Kararlar](#11-servis-uyumluluğu---özel-kararlar)
12. [Kullanım](#12-kullanım)
13. [Değişken Referans Tablosu](#13-değişken-referans-tablosu)
14. [Sorun Giderme](#14-sorun-giderme)

---

## 1. Tasarım Felsefesi

### Sorun: Paylaşımlı Sistemde İzolasyon

Bu rol, birden fazla kritik HA servisinin (`etcd`, `patroni`, `haproxy`, `keepalived`, `pgbouncer`) ve insan kullanıcıların aynı Linux sistem üzerinde çalıştığı ortamları korumak için tasarlanmıştır.

Korumasız bir sistemde şu senaryolar mümkündür:

| Senaryo | Etkisi |
|---------|--------|
| Bir kullanıcı `fork bomb` çalıştırır | Tüm proses tablosu dolar, servisler çöker |
| Bir kullanıcı `/tmp`'ye çalıştırılabilir dosya bırakır | Kötü amaçlı kod yüklenebilir |
| Bir servis `root` yetkileriyle çalışıp exploit yerse | Sistem tamamen ele geçirilir |
| Brute-force SSH saldırısı gelir | Hesaplar kırılır veya servis engellenebilir |
| Kullanıcı diğer kullanıcıların proseslerini görür | Parola/gizli bilgi sızdırılabilir |

### Çözüm: Savunma Derinliği (Defense in Depth)

Her güvenlik katmanı bağımsız çalışır. Bir katman atlatılsa bile diğerleri korumayı sürdürür:

```
┌─────────────────────────────────────────────────────────────────────┐
│  KATMAN 7: auditd — kim ne yaptı, ne zaman                          │
├─────────────────────────────────────────────────────────────────────┤
│  KATMAN 6: firewalld — ağdan gelen saldırıları filtrele             │
├─────────────────────────────────────────────────────────────────────┤
│  KATMAN 5: SSH — güçlü kriptografi, brute-force engeli              │
├─────────────────────────────────────────────────────────────────────┤
│  KATMAN 4: Dosya sistemi — /tmp noexec, /proc gizle, core dump yok  │
├─────────────────────────────────────────────────────────────────────┤
│  KATMAN 3: Systemd servis izolasyonu — her servis kendi kafesinde   │
├─────────────────────────────────────────────────────────────────────┤
│  KATMAN 2: Systemd user slice — kullanıcı başına cgroup izolasyonu  │
├─────────────────────────────────────────────────────────────────────┤
│  KATMAN 1: PAM nproc/nofile/fsize — kaynak tükenmesi engeli         │
└─────────────────────────────────────────────────────────────────────┘
```

### Temel İlke: Servisleri Kırmama

Bu rol özellikle şu gereksinimleri gözetir:

- `etcd` çökmemeli; çökerse Patroni DCS bağlantısını kaybeder, lider seçimi durur
- `patroni` çökmemeli; çökerse PostgreSQL HA kaybedilir
- `haproxy` çökmemeli; çökerse istemciler bağlanamaz
- `keepalived` çökmemeli; çökerse VIP kaybolur, tüm bağlantılar kesilir
- `root` SSH erişimi kapanmamalı; kapanırsa felaket kurtarma imkansız olur

---

## 2. Güvenlik Katmanları - Genel Bakış

```
Kullanıcı oturumu açar
        │
        ▼
┌───────────────────┐
│   PAM nproc=64    │ ← Oturum başına proses limiti
│   nofile=1024     │   (fork bomb, FD tükenmesi)
│   fsize=1GB       │   (disk dolumu; YALNIZ UID>=1000 —
│                   │    root+servis hesapları muaf)
└────────┬──────────┘
         │ içinde
         ▼
┌───────────────────────────────────────────────────────┐
│  user.slice (TasksMax=32768)                           │
│  ┌────────────────────┐  ┌──────────────────────────┐ │
│  │ user-0.slice       │  │ user-1000.slice          │ │
│  │ (root)             │  │ (kullanici1)                  │ │
│  │ TasksMax=∞         │  │ TasksMax=128             │ │
│  │ MemoryMax=∞        │  │                          │ │
│  └────────────────────┘  └──────────────────────────┘ │
└───────────────────────────────────────────────────────┘

Servisler kendi cgroup'larında izole çalışır:
┌──────────────────────────────────────────────────────────────┐
│  system.slice                                                │
│  ├── etcd.service      [CapabilityBoundingSet= (boş)]        │
│  ├── patroni.service   [ProtectSystem=full, nodev/watchdog]  │
│  ├── haproxy.service   [ProtectSystem=strict, MemDenyWX=true]│
│  ├── keepalived.service[CAP_NET_ADMIN+NET_RAW korundu]       │
│  └── pgbouncer.service [ProtectSystem=strict]                │
└──────────────────────────────────────────────────────────────┘
```

---

## 3. PAM Kaynak Limitleri

**Dosya:** `tasks/pam_limits.yml` | **Şablon:** `templates/pam-limits.conf.j2`  
**Çıktı:** `/etc/security/limits.d/20-ha-security.conf`

### nproc - Maksimum Proses Sayısı (Fork Bomb Koruması)

**Problem:** `:(){ :|:& };:` - fork bomb komutu saniyeler içinde binlerce proses oluşturur.  
Korumasız bir sistemde proses tablosu dolar ve tüm servisler dahil sistem yanıt veremez hale gelir.

**Çözüm:**

```
*        soft  nproc   64    # Kullanıcı bu sınırı aşarsa uyarı alır
*        hard  nproc  128    # Kesinlikle aşılamaz; 128. proseste fork başarısız olur
root     soft  nproc  unlimited
root     hard  nproc  unlimited
postgres soft  nproc  8192
postgres hard  nproc  16384
```

**Neden 64/128?**  
Normal bakım/kontrol işlemleri için tipik proses sayısı:

```
bash (1) + psql (1) + sshx3 (3) + patronictl (1) + grep/awk/sed (3) = ~10-15 proses
```

64 soft sınırı normal çalışmayı kapsar. Hard limit 128 ise fork bomb'ın 128 proseste durmasını sağlar - sistem kaynaklarını bitirmeden önce.

**Neden root/postgres unlimited?**  
- `root`: Ansible, `dnf update`, sistem onarımı gibi işlemlerde yüzlerce alt proses açılabilir. Root kilitlenirse sistem yönetimi imkansız hale gelir.
- `postgres`: Patroni bootstrap sırasında `max_connections` + autovacuum + WAL sender + background writer prosesleri birlikte çalışır. 200+ bağlantı için minimum 250-300 proses gereklidir.

### nofile - Açık Dosya Tanımlayıcısı Limiti

**Problem:** Bir kullanıcı veya servis sonsuz sayıda dosya açarsa sistem genelinde "too many open files" hatası oluşur. Diğer kullanıcılar ve servisler dosya açamaz hale gelir.

**Çözüm:**

```
*       soft  nofile    1024    # Tipik shell kullanımı: ~50 FD
*       hard  nofile    4096    # Kapsamlı bakım scripti için marj
haproxy soft  nofile  200000   # Her TCP bağlantısı bir FD; yüksek trafik için
haproxy hard  nofile  400000
```

**Neden kullanıcılar için 1024/4096?**  
Normal kontrol/bakım araçları:

| Araç | Açılan FD sayısı |
|------|-----------------|
| bash | 3 (stdin/stdout/stderr) |
| vim | ~15 |
| psql | ~10 |
| patronictl | ~15 |
| journalctl | ~20 |

Toplam: ~60-80 FD. 1024 bu ihtiyacın 12 katıdır, yeterli marj sağlar.

### fsize - Maksimum Dosya Boyutu (yalnızca normal kullanıcılar)

**Problem:** Bir kullanıcı yanlışlıkla veya kasıtlı olarak çok büyük dosya oluştursa diski doldurabilir. PostgreSQL WAL yazamaz hale gelir ve veritabanı durur.

**KRİTİK KAPSAM KURALI:** Eski tasarım `*` wildcard
kullanıyordu - pam_limits'te `*` PAM oturumu açan HERKESİ kapsar (root hariç):
`su`/`sudo -u postgres`, cron (etcd snapshot 04:00), ssh/scp. Sonuç:
`pg_basebackup`/`pg_dump` yedekleri, WAL arşivleme ve büyük dosya
transferleri 1.5 GB'de **SIGXFSZ ("File size limit exceeded")** ile
kesiliyordu. (Servislerin systemd altındaki ana prosesleri PAM'den geçmez;
sorun yalnızca PAM oturumlarında ortaya çıkar - yedekleme/bakım işlemlerinin
tam da yapıldığı yerde.)

**Çözüm - iki katman:**

```
# 1) fsize domain'i açık-uçlu UID aralığı: yalnızca UID >= 1000
1000:  soft  fsize  1048576    # 1 GB: normal kullanıcı
1000:  hard  fsize  1572864    # 1.5 GB: kesin tavan
#    Sonuç: root ve TÜM sistem/servis hesapları (UID < 1000) otomatik olarak kapsam DIŞI,
#    LDAP/SSSD yüksek UID insan kullanıcıları ise kapsam İÇİ (enumerasyon yok)

# 2) Savunma derinliği: isimli açık muafiyetler (isimli girdi wildcard'ı ezer)
root/postgres/etcd/haproxy/pgbouncer/keepalived  soft+hard  fsize  unlimited
```

UID >= 1000 açılan servis hesapları (ör. `pgbackrest`, `barman`) için:
`pam_fsize_exempt_users: ["pgbackrest"]` verilirse isimli unlimited girdisi yazılır.

NOT: nproc/nofile/core `*` girdileri kalır - servis hesaplarının kendi
isimli override'ları zaten vardır ve bu limitler yedekleme/arşiv işlemlerini
etkilemez.

### core - Core Dump Engeli

**Neden core dump engellenir?**

Core dump dosyaları process'in o andaki bellek içeriğinin tam kopyasıdır. PostgreSQL, etcd veya Patroni'nin core dump'ı:
- Şifreler (pg_hba, LDAP, replication credentials)
- JWT/token içerikleri
- Bellek içindeki sorgu sonuçları (hassas veri)

...içerebilir. Bu veriler disk üzerinde açık metin olarak durur.

```
*  soft  core  0
*  hard  core  0
```

---

## 4. Per-User Systemd Slice İzolasyonu

**Dosya:** `tasks/user_limits.yml`

### Problem: Ortak user.slice Tehlikesi

Önceki tasarımda `user.slice TasksMax=512` tüm kullanıcılar tarafından paylaşılıyordu:

```
user.slice (TasksMax=512)  ←── ORTAK HAVUZ
├── user-0.slice (root)
└── user-1000.slice (kullanici1) ← fork bomb açar, 512'yi doldurur
                              → root artık proses oluşturamaz!
```

Test sonucu:
```bash
[kullanici1@patroni03 ~]$ :(){ :|:& };:
-bash: fork: retry: Resource temporarily unavailable

[root@patroni03 ~]$     # root SSH'ı kesildi!
```

### Çözüm: Hiyerarşik Slice İzolasyonu

```
user.slice (TasksMax=32768)  ←── Toplam güvenlik ağı (yüksek)
├── user-0.slice (root)
│   └── TasksMax=infinity   ←── Root her zaman giriş yapabilir
│       MemoryMax=infinity
└── user-1000.slice (kullanici1)
    └── TasksMax=128         ←── Fork bomb burada izole durur
```

**Neden iki ayrı sınır?**

- `user.slice TasksMax=32768`: Tüm kullanıcıların toplam proses miktarı için sistem geneli güvenlik ağı. Bir kullanıcı kendi slice'ını doldursa bile bu toplam sınır aşılamaz.
- `user-0.slice TasksMax=infinity`: Root'un `user.slice` dolduğunda bile proses oluşturabilmesini garanti eder. Bu kritik: fork bomb sırasında root SSH ile bağlanıp `systemctl stop` yapabilmelidir.
- `user-UID.slice TasksMax=128`: Her kullanıcı kendi cgroup kapında çalışır. Bir kullanıcının fork bomb'ı başka bir kullanıcıyı etkilemez.

**PAM ile farkı ne?**

| Mekanizma | Uygulandığı yer | Atlatılabilir mi? |
|-----------|-----------------|------------------|
| PAM nproc | Oturum başlarken yüklenir | Oturum sırasında `ulimit -u unlimited` ile denenebilir |
| systemd TasksMax | cgroup kernel seviyesi | Kullanıcı tarafından değiştirilemez |

İki katman birlikte çalışarak fork bomb'u hem PAM seviyesinde hem de kernel cgroup seviyesinde durdurur.

---

## 5. Kernel / Sysctl Parametreleri

**Dosya:** `tasks/sysctl.yml` | **Şablon:** `templates/sysctl-security.conf.j2`  
**Çıktı:** `/etc/sysctl.d/80-ha-security.conf`

### Bellek Saldırıları

| Parametre | Değer | Neden |
|-----------|-------|-------|
| `kernel.randomize_va_space` | 2 | **ASLR tam mod.** Stack, heap, mmap ve vDSO adresleri her çalıştırmada rastgele. Buffer overflow saldırıları atlama adresi tahmin edemez. |
| `kernel.kptr_restrict` | 1 | Kernel pointer adresleri `/proc/kallsyms` ve `/proc/modules`'da gizlenir. Root görebilir. Kernel exploit geliştirmeyi zorlaştırır. |
| `kernel.dmesg_restrict` | 1 | `dmesg` çıktısı normal kullanıcılara kapalı. Kernel mesajları donanım bilgisi ve hata detayı içerir. |
| `kernel.perf_event_paranoid` | 2 | `perf` aracına erişim kısıtlanır. Side-channel saldırıları (Spectre/Meltdown tipi) için istihbarat toplama güçleşir. |
| `kernel.suid_dumpable` | 0 | SUID programları core dump bırakmaz. SUID binary exploit edilse bile bellek dökümü oluşmaz. |

### Ağ Saldırıları

| Parametre | Değer | Neden |
|-----------|-------|-------|
| `net.ipv4.tcp_syncookies` | 1 | **SYN flood koruması.** Saldırgan yarı açık bağlantılarla SYN queue'yu doldurursa syncookie devreye girer. Meşru bağlantılar kabul edilmez; servis reddi engellenir. |
| `net.ipv4.conf.all.rp_filter` | 2 | **IP spoofing koruması (loose mod).** Gelen paketin kaynak IP'si, doğrulanabilir bir route üzerinden değilse düşürülür. **Neden loose (2) strict (1) yerine?** Patroni node'larında iki NIC var (public 10.10.0.x + cluster 10.20.0.x). Strict mod, cluster NIC'den gelen etcd/replikasyon trafiğini "yanlış arayüzden geldi" diye düşürebilir. Loose mod her iki NIC'den gelen meşru trafiği kabul eder. |
| `net.ipv4.conf.all.accept_redirects` | 0 | ICMP redirect paketleri kabul edilmez. Saldırgan sahte ICMP redirect göndererek trafiği kendi üzerinden geçiremez (Man-in-the-Middle). |
| `net.ipv4.conf.all.send_redirects` | 0 | Bu sistem ICMP redirect yollamaz. Router olmadığımız için bu doğal; kapatmak ağ topolojisi ifşasını engeller. |
| `net.ipv4.conf.all.accept_source_route` | 0 | Kaynak yönlendirmeli IP paketleri reddedilir. Saldırgan paketin rotasını dikte edemez. |
| `net.ipv4.conf.all.log_martians` | 1 | İmkansız kaynak adresli paketler loglanır (RFC 1918 adresleri public arayüzden geliyorsa). Sahte IP tespitine yardımcı olur. |
| `net.ipv4.icmp_echo_ignore_broadcasts` | 1 | Broadcast ICMP ping yanıtlanmaz. Saldırgan bu sistemi ICMP amplification saldırısında araç olarak kullanamaz. |
| `net.ipv4.tcp_rfc1337` | 1 | RFC 1337 TIME_WAIT assassination koruması. RST segmentiyle TIME_WAIT durumundaki bağlantıların öldürülmesi engellenir. |

### Bilerek Yapılmayan Değişiklikler

```yaml
# vm.overcommit_memory: 2 (sıkı mod) - 80-ha-security.conf içinde AYARLANMIŞ
# PostgreSQL 9.3+ ana segmenti anonim paylaşımlı mmap ile açar (shm_open yalnız DSM içindir); overcommit=2 güvenlidir.
# PostgreSQL'in resmi dokümantasyonu da 2'yi önerir.
# NOT: pg_tune rolünün 90-postgresql.conf dosyası bu değeri TANIMLAMAZ
# (90 > 80 sysctl.d sıralamasında override ederdi); overcommit yalnızca
# 80-ha-security.conf tarafından yönetilir.

# vm.swappiness = 1 - KESİN KURAL: TÜM sunucularda 1
# (patroni + haproxy + backup). Tek kaynak pg_os_swappiness; bu dosya,
# 90-postgresql.conf ve tuned proje profilleri aynı değeri yazar.
# tasks/swappiness_guard.yml proje dışı çakışan tanımları (/etc/sysctl.conf
# dahil) yedekleyip yoruma alır ve ETKİN değeri doğrular; değer 1 değilse koşum durur.
```

---

## 6. Systemd Servis Sertleştirme

**Dosya:** `tasks/systemd_hardening.yml`  
**Çıktı:** `/etc/systemd/system/<servis>.service.d/security.conf`

### Neden Servis Başına Drop-in?

Linux'ta varsayılan olarak bir servis:
- Tüm dosya sistemini okuyabilir/yazabilir
- Yeni setuid/setcap binary çalıştırabilir
- Herhangi bir Linux capability kullanabilir
- /tmp'yi diğer proseslerle paylaşır
- Herhangi bir sistem çağrısı yapabilir

Bir servis exploit edilirse bu yetkilerin tümü saldırganın eline geçer. Drop-in dosyaları her servisi "minimum yetki" prensibine göre kısıtlar.

### Uygulanan Kısıtlamalar ve Gerekçeleri

| Direktif | Açıklama | Neden uygulandı |
|----------|----------|-----------------|
| `NoNewPrivileges=true` | Proses ve child'ları setuid/setcap yoluyla yetki yükseltemez | Saldırgan `sudo` veya SUID binary bulsa bile çalıştıramaz |
| `PrivateTmp=true` | `/tmp` ve `/var/tmp` namespace izolasyonu | Farklı servisler birbirinin geçici dosyalarını göremez. Symlink saldırıları etkisizleşir. |
| `ProtectHome=true` | `/home`, `/root`, `/run/user` erişimi yasak | Servis exploit edilse bile kullanıcı dosyalarına ulaşamaz |
| `ProtectSystem=strict` | Tüm dosya sistemi read-only (`ReadWritePaths` hariç) | Servis kendi veri dizinleri dışına yazamaz |
| `ProtectKernelTunables=true` | `/proc/sys` yazmaya kapalı | Servis kernel parametrelerini değiştiremez |
| `ProtectKernelModules=true` | `modprobe`/`rmmod` çalıştırılamaz | Rootkit yüklemesi engellenir |
| `ProtectControlGroups=true` | cgroup yazma yasağı | Servis kendi kaynak limitlerini değiştiremez |
| `RestrictSUIDSGID=true` | SUID/SGID bit set edemez | Yetki yükseltme için SUID backdoor bırakılamaz |
| `LockPersonality=true` | `personality()` syscall engeli | Execution domain (Linux 32-bit emülasyon vs) değiştirilemez |
| `CapabilityBoundingSet=` (boş) | Tüm Linux capabilities kaldırıldı | Minimum yetki prensibi |
| `RestrictAddressFamilies=AF_INET AF_INET6 AF_UNIX` | Sadece IP ve Unix socket açılabilir | Raw socket, netlink, packet socket engellenir |
| `LimitCORE=0` | Servis seviyesinde core dump yasağı | PAM limitine ek güvence; servis dosyası ile de engellenir |

### Servis Başına Özel Kararlar

#### etcd - En Kısıtlı

```ini
ProtectSystem=strict
CapabilityBoundingSet=           # Hiçbir capability gerekmez
```

etcd non-root çalışır, yalnızca `/var/lib/etcd` ve ağa ihtiyaç duyar. Hiçbir kernel capability gerektirmez. En sıkı izolasyon güvenle uygulanabilir.

#### patroni - Watchdog ve Python için Özel İzinler

```ini
ProtectSystem=full               # strict değil
MemoryDenyWriteExecute=false     # Python/JIT için açık
# PrivateDevices ayarlanmadı     # /dev/watchdog görünür kalır
```

**Neden `ProtectSystem=full` (strict yerine)?**  
`strict` tüm dosya sistemini read-only yapar; `/var` dahil. Patroni, `/var/lib/pgsql`, `/var/run/postgresql`, `/var/log/patroni` gibi birçok `/var` alt dizinine yazma ihtiyacı duyar. Her birini `ReadWritePaths` ile tek tek listelemek yerine `full` (yalnızca `/usr`, `/boot`, `/etc` read-only) tercih edildi.

**Neden `MemoryDenyWriteExecute=false`?**  
Python, JIT derleme sırasında hem yazılabilir hem çalıştırılabilir bellek sayfalarına ihtiyaç duyar. `MemoryDenyWriteExecute=true` olsaydı Patroni başlatılırken çökerdi. Bu Python dilinin doğasından kaynaklanan bir kısıt.

**Neden `/dev/watchdog` için özel ayar?**  
Patroni, softdog watchdog'unu kullanır. Sistem donarsa (`systemd` bile çalışmıyorsa) kernel otomatik reboot yapar. `PrivateDevices=true` yapılsaydı `/dev/watchdog` görünmez olurdu ve watchdog işlevsiz kalırdı.

#### keepalived - Ağ Yetkilerini Korumak Zorunda

```ini
ProtectKernelTunables=false      # VRRP için /proc/sys/net gerekli
CapabilityBoundingSet=CAP_NET_ADMIN CAP_NET_RAW CAP_NET_BROADCAST
```

**Neden `ProtectKernelTunables=false`?**  
keepalived, VRRP protokolü için `/proc/sys/net/ipv4/conf/*/arp_ignore` gibi kernel parametrelerini dinamik olarak yazar. Bu parametre `true` yapılırsa VIP geçişleri sırasında ARP güncelleme yapılamaz ve VIP'e ulaşılamaz.

**Neden üç capability korundu?**  
- `CAP_NET_ADMIN`: `ip addr add/del` ile VIP eklemek/kaldırmak için
- `CAP_NET_RAW`: VRRP multicast için raw IP socket açmak için
- `CAP_NET_BROADCAST`: Broadcast paket göndermek için (ARP Gratuitous)

Bu üçü olmadan keepalived VIP failover yapamaz. Diğer tüm capabilities kaldırıldı.

#### haproxy ve pgbouncer - En Temiz İzolasyon

```ini
ProtectSystem=strict
MemoryDenyWriteExecute=true      # C kodu, JIT gerektirmez
CapabilityBoundingSet=           # 1024+ portlar, bağlanma yetkisi gerekmez
```

C ile yazılan servisler: JIT yok, exec-writable bellek yok. En güçlü `MemoryDenyWriteExecute=true` güvenle uygulandı.

---

## 7. Dosya Sistemi Sertleştirme

**Dosya:** `tasks/filesystem.yml`

### /tmp - Noexec / Nosuid / Nodev / Boyut Limiti

**Neden /tmp özel olarak bağlanır?**

Saldırıların büyük çoğunluğu geçici dosyalar üzerinden yürütülür:

1. `/tmp`'ye kötü amaçlı ikili dosya kopyalanır
2. `chmod +x` ile çalıştırılabilir yapılır
3. Çalıştırılır

```ini
Options=defaults,noexec,nosuid,nodev,size=512M
```

| Seçenek | Engellediği Saldırı |
|---------|---------------------|
| `noexec` | `/tmp`'deki hiçbir dosya çalıştırılamaz. Kopyalanan ikili dosya işlevsiz kalır. |
| `nosuid` | SUID bit `/tmp`'de etkisizdir. Saldırgan yetki yükseltme için SUID binary bırakamaz. |
| `nodev` | Blok/karakter aygıt dosyaları çalışmaz. `/dev/mem`, `/dev/kmem` emülasyonu engellenir. |
| `size=512M` | `/tmp` büyüyerek diski dolduramaz. RAM'in de belirli bir kısmı `/tmp` tarafından kullanılamaz. |

**Patroni/PostgreSQL etkilenmez mi?**  
Patroni `/tmp` kullanmaz. PostgreSQL soketi `/var/run/postgresql/` altındadır. Hiçbir HA servisi `/tmp`'den çalıştırılabilir kod kullanmaz.

### /dev/shm - Paylaşımlı Bellek Koruması

PostgreSQL, paylaşımlı bellek için `/dev/shm` kullanabilir. `noexec` eklenerek bu alanda da çalıştırılabilir kod yerleştirme engellenir. `nosuid` ve `nodev` de eklenir.

### /proc - Proses Gizleme (hidepid=2)

**Problem:** `/proc` dosya sistemi tüm proseslerin bilgilerini içerir. Kullanıcı `ls /proc/` yaparak başkasının PID'lerini, komut satırı argümanlarını ve ortam değişkenlerini görebilir.

```bash
# hidepid=2 olmadan:
[kullanici1@node]$ cat /proc/1234/cmdline    # postgres prosesinin argümanları
postgres: patroniuser patroni 10.20.0.11(45231) idle

# hidepid=2 ile:
[kullanici1@node]$ cat /proc/1234/cmdline
cat: /proc/1234/cmdline: Permission denied
```

**`gid=wheel` neden?**  
`wheel` grubundaki kullanıcılar (sudoers) tüm prosesleri görebilir. Bu, sistem yönetimi araçlarının (`ps`, `top`, `strace`) düzgün çalışmasını sağlar.

### Core Dump - Çift Katman Engel

Core dump `pam_limits.yml` (her kullanıcı `core=0`) ve burada (systemd + kernel) olmak üzere iki farklı noktada engellenir:

```ini
# /etc/systemd/coredump.conf.d/disable.conf
[Coredump]
Storage=none
ProcessSizeMax=0

# sysctl
kernel.core_pattern = |/bin/false   # Core dump /bin/false'a yönlendirilir (yok edilir)
```

### Güvenli Umask (027)

Linux varsayılan umask'i 022'dir: yeni oluşturulan dosyalar başkalarının (`others`) okumasına açıktır.

```
umask 022: drwxr-xr-x - others okuyabilir
umask 027: drwxr-x--- - others hiç göremez
```

Patroni/etcd yapılandırma dosyaları, log dosyaları ve betikler varsayılan olarak group dışındakilere görünmez hale gelir.

---

## 8. SSH Sertleştirme

**Dosya:** `tasks/ssh.yml` | **Şablon:** `templates/sshd-security.conf.j2`  
**Çıktı:** `/etc/ssh/sshd_config.d/01-ha-security.conf`

> **Dosya adı neden `01-`?** sshd her anahtar için **ilk okunan** değeri
> kullanır. `04-ipa.conf` (ipa-client-install: GSSAPI ve
> ChallengeResponse açık) ve `50-redhat.conf` (X11Forwarding yes +
> crypto-policies Include) bu dosyadan önce okunursa buradaki ayarlar
> etkisiz kalır. Dosya `80-` adıyla yazıldığında
> keyboard-interactive (PAM üzerinden parola), GSSAPI, X11 ve
> SHA-1 MAC açık kalıyordu. Rol artık etkin değerleri
> `sshd -T` ile doğrular; başka bir drop-in bir ayarı ezerse koşu düşer.

### Kriptografik Algoritma Seçimi

**Neden bu algoritmalar?**

```
KexAlgorithms: curve25519-sha256, diffie-hellman-group16-sha512, group18-sha512
```

- `curve25519`: Modern eliptik eğri; hem hızlı hem güvenli. NSA tarafından önerilmez; bu da güvene işaret eder.
- `group14/16/18-sha256/512`: DH grupları. Sadece 2048 bit ve üzeri gruplar kabul edilir. 1024-bit DH (Logjam saldırısına açık) reddedildi.

```
Ciphers: chacha20-poly1305, aes256-gcm, aes128-gcm, aes256-ctr
```

- `chacha20-poly1305`: CBC modunun tüm zayıflıklarından (Lucky13, BEAST, POODLE) muaf.
- `aes-gcm`: Authenticated encryption; şifreleme ve bütünlük tek geçişte doğrulanır.
- `aes-ctr`: CBC yerine CTR mod; padding oracle saldırıları mümkün değil.
- CBC cipherlar listede **yok** - bilerek çıkarıldı.

```
MACs: hmac-sha2-512-etm, hmac-sha2-256-etm, umac-128-etm
```

`-etm` (Encrypt-then-MAC): Önce şifrele, sonra MAC hesapla. MAC bozuksa şifrelenmiş veri hiç işlenmez. Bu, Lucky13 gibi padding oracle saldırılarını önler. Sadece `-etm` varyantlar kabul edildi.

**Küçük DH Grupları Temizliği:**

```bash
awk '$5 >= 3071' /etc/ssh/moduli > /tmp/moduli && mv /tmp/moduli /etc/ssh/moduli
```

`/etc/ssh/moduli` dosyasında 1024/2048-bit DH grupları bulunur. Logjam saldırısı bu küçük gruplara karşı etkilidir. 3072-bit altı tüm gruplar kaldırıldı.

### Brute-Force ve Bağlantı Koruması

```
MaxAuthTries 3           # 3 başarısız denemede bağlantı kesilir (default 6)
LoginGraceTime 30        # 30 saniye içinde giriş yapılmazsa kes (default 120)
MaxStartups 10:30:20     # 10 yarı-açık bağlantıda %30, 20'de %100 ret
MaxSessions 10           # Multiplexed kanal sınırı
```

`MaxStartups 10:30:20` özellikle önemlidir: bağlantı flood saldırısında yeni bağlantılar rastgele reddedilmeye başlar. Meşru kullanıcı yeniden deneyerek bağlanabilir; flood saldırısı etkisizleşir.

### Güvenli Olmayan Özellikler Kapatıldı

```
X11Forwarding no          # Grafik tünel - bu serverda gerekmiyor
AllowTcpForwarding no     # SOCKS/tünel proxy engeli
AllowAgentForwarding no   # SSH anahtar zinciri takip engeli
AllowStreamLocalForwarding no
PermitTunnel no
Compression no            # CRIME saldırısı riski
PasswordAuthentication no # Kaba kuvvet ile kırılabilir; key yeter
```

**`PermitRootLogin without-password`** (değil `no`): Ansible, kurulum sırasında root key auth ile bağlanır. Tamamen kapatılırsa Ansible çalışmaz. `without-password` parola ile girişi kapatır, key ile girişe izin verir.

### sshd -t Doğrulaması

```yaml
- name: sshd yapılandırmasını doğrula
  ansible.builtin.command: sshd -t
```

sshd `restart` handler'ı çağrılmadan **önce** yapılandırma sözdizimi doğrulanır. Yanlış bir yapılandırma sshd'yi restart etmez - SSH erişimi hiç kesilmez.

---

## 9. Ağ ve Firewalld Koruması

**Dosya:** `tasks/network.yml`

### SSH Brute-Force Hız Sınırlama

```
firewall-cmd --add-rich-rule='rule family="ipv4" service name="ssh"
    limit value="6/m" accept'
```

Tek bir IP'den dakikada en fazla 6 SSH bağlantı denemesi kabul edilir. 7. denemeden itibaren paket düşürülür.

**Neden 6/dakika?**  
- Meşru kullanıcı yanlış parola girerse: 3 deneme x 2 kullanıcı = 6/dakika yeterli
- Brute-force araçları: Genellikle saniyede 10-100 deneme yapar. 6/dakika bu araçları etkisiz kılar.
- Ansible paralel bağlantıları: Playbook çalışırken birden fazla bağlantı açılabilir. Bu yüzden `6/m` seçildi; çok düşük yapılırsa Ansible playbook çalıştırılamaz.

IPv4 ve IPv6 için ayrı ayrı kural eklenir.

### ICMP Flood Koruması

```
limit value="10/s"    # Saniyede 10 ICMP paketi - ping flood engeli
```

Saldırgan sunucuya ICMP flood yaparak ağ bant genişliğini tüketemez.

### INVALID Paket Düşürme

```nft
ct state invalid drop
```

Geçersiz TCP durumundaki paketler düşürülür. Bu, bazı TCP reset ve session hijacking tekniklerini engeller.

---

## 10. Audit Loglama

**Dosya:** `tasks/audit.yml` | **Şablon:** `templates/audit.rules.j2`  
**Çıktı:** `/etc/audit/rules.d/80-ha-security.rules`

### Neden Audit?

Güvenlik ihlali sonrası en önemli soru: **"Kim, ne zaman, ne yaptı?"**  
`auditd` kernel seviyesinde sistem çağrılarını ve dosya erişimlerini izler. Kullanıcı log silse bile audit kayıtları ayrı bir tamponda tutulur.

### İzlenen Olaylar ve Gerekçeleri

```
# Kimlik Yönetimi
-w /etc/passwd -p wa -k identity
-w /etc/shadow -p wa -k identity
```
Kullanıcı eklendi/silindi/değiştirildi mi? Sistem hesabı ele geçirildi mi?

```
# Yetki Yükseltme
-a always,exit -F arch=b64 -S execve -F path=/usr/bin/sudo -F key=privilege_escalation
```
Kim, ne zaman `sudo` kullandı? `su` ile hangi hesaba geçti?

```
# Kernel Modülü (Rootkit Belirtisi)
-a always,exit -F arch=b64 -S init_module,finit_module,delete_module -F key=kernel_modules
```
Rootkit, kendini kernel modülü olarak yükleyebilir. Bu yükleme denetlenir.

```
# Fork Bomb İzleme
-a always,exit -F arch=b64 -S fork,clone,vfork,clone3 -F success=0 -F auid>=1000 -F auid!=-1 -F key=fork_activity
```
Yalnız BAŞARISIZ fork/clone kaydedilir. Süreç patlaması PAM `nproc` sınırına çarpınca çağrı `EAGAIN` döner; audit kimin yaptığını kaydeder. Normal çalışmada hacim sıfıra yakındır.
v2.5.2 öncesi kural başarılı çağrıları da yazıyordu: kişisel kullanıcı ya da `sysadmin` ile çalışan otomasyonun her süreci kayda giriyor, audit.log Ansible koşusunda saatte 120-190 MB büyüyordu. PCI-DSS v4 10.2.1.x fork kaydı istemez; yönetici işlemleri `execve`/`setuid` kurallarıyla izlenir.
Audit kilitliyse (`auditctl -s` çıktısı `enabled 2` ise; PCI/CIS imajlarında `-e 2`) kural değişikliği yalnız yeniden başlatmada yüklenir; rol `/run/patroni-kurulum-audit-reboot-gerekli` işaretini bırakır ve 03 bunu yeniden başlatma gerekçesi sayar (`sec_reboot_policy: never` ile ertelenebilir).

**SELinux politika deposu dışlaması.** Silme (`delete`) ve izin (`perm_mod`) denetim kuralı olan sunucuda (PCI imajı) her politika yeniden kurulumu (`semodule`, `setsebool -P`, `semanage`) yaklaşık 5000 denetim olayı üretir. `sec_audit_selinux_depo_dislama: true` (varsayılan) ile `/var/lib/selinux` altındaki silme ve izin çağrıları kayıt dışı kalır; politika değişikliği kaydı (`MAC_POLICY_LOAD`) kalır. Kural satırlarının tek kaynağı `sec_audit_selinux_depo_dislama_kurallari` listesidir.
Sıfır kurulumda kurallar iki aşamada yüklenir: `00b-kurulum-guncelleme` kurulum aşamasında, paket güncellemesinden önce `tasks/audit_erken_dislama.yml` ile geçici `/etc/audit/rules.d/05-ha-selinux-depo-dislama.rules` dosyasını yazar ve kilitli denetimde sunucuyu bir kez yeniden başlatır; `03-security` aynı kuralları `80-ha-security.rules` içinde yazarken geçici dosyayı kaldırır. İki dosya birlikte bırakılmaz: aynı kural iki dosyada olursa kural yüklemesi `Rule exists` hatasıyla o satırda durur ve sonraki kurallar yüklenmez (audit 3.1.5 ile sınandı). `00b` kuralın yüklendiğini ve imajın silme/izin kurallarından önce sıralandığını doğrular; değilse kurulum durur. Liste değiştirilirse kilitli denetimli kurulu kümelerde `03-security` sıralı yeniden başlatma ister.
YÜK: çekirdek kural listesinde iki satır; denetim olayını azaltır. Erken yükleme yalnız kurulum aşamasında koşar (lab ölçümü: 39,6 sn'lik bir yeniden başlatma); çalışan kümede ek yük yoktur.

**Denetim günlüğünün bölüme sığdırılması.** auditd en çok `num_logs` x `max_log_file` MB günlük tutar (varsayılan 10 x 100 MB) ve günlük dizinindeki boş yer `admin_space_left` (100 MB) altına düşünce `admin_space_left_action` uygular. Varsayılan eylem `halt` olduğu için sunucu DURUR; bu, denetim kaydı kaybetmek yerine durmayı seçen bilinçli bir tercihtir. Günlük dizininin dosya sistemi bu toplamdan küçükse günlükler dolduğunda sunucu durur; düğümler aynı hızda dolduğu için küme birlikte durabilir.
Varsayılan davranışta (`sec_audit_boyuta_sigdir: false`) rol bölüm boyutuna bakmaz ve istenen değerleri olduğu gibi yazar; denetim günlüğü bölümünün bu toplama yettiğini sizin doğrulamanız gerekir. `sec_audit_boyuta_sigdir: true` yapıldığında rol, dosya sistemindeki boş yeri ve mevcut denetim günlüklerinin toplamını okur. Günlüklere ayrılabilecek alan, bu toplamın `sec_audit_sigdirma_orani` (0.9) katından `admin_space_left` çıkarılarak bulunur. İstenen toplam sığmıyorsa önce günlük sayısı, iki günlük de sığmıyorsa dosya boyutu küçültülür ve "UYARI: istenen ... sığmıyor" iletisi yazılır. Günlükler dolduğunda kalan boş yer `space_left` uyarı eşiğinin altında kalacaksa eşik de aşağı çekilir. İki adet 8 MB günlük bile sığmıyorsa rol hiçbir şey değiştirmeden durur. `admin_space_left` ve eylemler değiştirilmez.
Laboratuvar ölçümü: 960 MB'lık `/var/log/audit` bölümünde 10 x 100 MB yerine 7 x 100 MB yazıldı. Ölçülen alan çalıştırmalar arasında on MB'larca oynayabilir (aynı düğümde 701 ve 673 MB görüldü). Bu yüzden daha önce yazılmış küçültülmüş değerler, biraz daha geniş bir sınıra sığdıkları ve yeni hesabın en az dörtte üçü kadar oldukları sürece korunur; ikinci çalıştırmada değişiklik olmadı ve auditd yeniden başlatılmadı.
YÜK: sunucu başına bir `df` ve günlük dizininde tek düzeyli bir dosya listesi; yalnız okur. Değer değişirse auditd bir kez yeniden başlatılır (etkisi ölçülmedi). Sınır: dosya sistemi başka verilerle paylaşılıyorsa o verilerin büyümesi hesaba katılamaz.

```
# HA Servis Yapılandırması
-w /etc/patroni/ -p wa -k patroni_config
-w /etc/etcd/   -p wa -k etcd_config
-w /etc/haproxy/ -p wa -k haproxy_config
```
Yapılandırma dosyaları değiştirildiyse kim, ne zaman değiştirdi?

### Audit Kuralı Seviyesi

```
-f 1    # Hata durumunda panic (dev/test için)
# -f 2  # Üretimde: hata olursa sistemi durdur (audit kaybı yerine)
```

Üretim ortamında `-e 2` (immutable) ve `-f 2` (halt on failure) kullanılmalıdır. Dev/test'te `-e 1` (değiştirilebilir) ve `-f 1` (panic) kullanılır.

### auditd Yeniden Başlatma

RHEL 9'da `auditd.service` içinde `RefuseManualStart=yes` ve `RefuseManualStop=yes` direktifleri bulunur. `systemctl restart auditd` çalışmaz. Bunun yerine:

```yaml
- name: restart auditd
  ansible.builtin.command: service auditd restart
  # SysV compat "/usr/libexec/initscripts/legacy-actions/auditd/restart" çağrılır
```

---

## 11. Servis Uyumluluğu - Özel Kararlar

Bu bölüm, "neden X yapılmadı" sorularını yanıtlar.

### Patroni - MemoryDenyWriteExecute=false

Python yorumlayıcısı JIT derlemesi için hem yazılabilir hem çalıştırılabilir bellek sayfaları talep eder. `MemoryDenyWriteExecute=true` yapılırsa:

```
patroni.service: Failed at step EXEC spawning /usr/bin/python3
```

Python'un bu ihtiyacı dil tasarımının bir sonucudur; Patroni'ye özgü değildir.

### Patroni - PrivateDevices Ayarlanmadı

`PrivateDevices=true` yapılırsa `/dev/watchdog` servise görünmez olur. Patroni watchdog kaydını yapamaz, kaydı açar (`O_WRONLY`) fakat `ENOENT` alır. Bu durumda:

- watchdog kaydı yapılmamış sayılır
- Sistem donanınca (`systemd` çalışmıyorsa) otomatik reboot gerçekleşmez

HA kümesinin temel özelliği olan watchdog koruması devre dışı kalır.

### keepalived - ProtectKernelTunables=false

VIP geçişi sırasında keepalived şu işlemleri yapar:

```bash
echo 1 > /proc/sys/net/ipv4/conf/eth0/arp_ignore
echo 2 > /proc/sys/net/ipv4/conf/eth0/arp_announce
```

`ProtectKernelTunables=true` bu yazmaları engeller. ARP güncelleme yapılmadan VIP başka bir node'a taşınamaz.

### rp_filter=2 (loose) - Neden strict değil?

Patroni node'larında iki ağ arayüzü vardır:

```
pub0 (10.10.0.x): Patroni REST API, istemci bağlantısı
clu0 (10.20.0.x): etcd peer/client, PostgreSQL replikasyon
```

`rp_filter=1` (strict): Gelen paketin çıkış rotasının, gelen arayüzden geçmesi gerekir. `clu0`'dan gelen bazı paketler farklı route tablosuna düşebilir ve düşürülür.  
`rp_filter=2` (loose): Paketin kaynak adresi herhangi bir route ile ulaşılabilir olmalıdır. İki NIC ortamında güvenli ve doğru seçim.

### PAM nproc - resource_limits Rolü ile Çakışma Yok

`resource_limits` rolü de `/etc/security/limits.d/10-user-limits.conf` oluşturur. Security rolü `/etc/security/limits.d/20-ha-security.conf` dosyasını oluşturur. PAM, dosyaları alfabetik sırayla okur ve aynı kullanıcı+kaynak için son değer geçerli olur. `20-` ön eki `10-`'dan sonra gelir; bu yüzden security rolü değerleri etkindir.

---

## 12. Kullanım

### Playbook

```bash
# Patroni node'ları
ansible-playbook -i inventory/infra.yml 03-security.yml

# HAProxy node'ları
ansible-playbook -i inventory/haproxy.yml 03-security.yml

# Her iki grup birlikte
ansible-playbook -i inventory/infra.yml -i inventory/haproxy.yml 03-security.yml
```

### Seçici Çalıştırma (Tag ile)

```bash
# Yalnızca PAM ve slice limitleri (fork bomb koruması)
ansible-playbook -i inventory/infra.yml 03-security.yml --tags pam

# Yalnızca kernel parametreleri
ansible-playbook -i inventory/infra.yml 03-security.yml --tags sysctl

# Yalnızca systemd servis sertleştirme
ansible-playbook -i inventory/infra.yml 03-security.yml --tags services

# Yalnızca dosya sistemi (/tmp, /proc, core dump)
ansible-playbook -i inventory/infra.yml 03-security.yml --tags filesystem

# Yalnızca SSH
ansible-playbook -i inventory/infra.yml 03-security.yml --tags ssh

# Yalnızca firewall
ansible-playbook -i inventory/infra.yml 03-security.yml --tags network

# Yalnızca audit
ansible-playbook -i inventory/infra.yml 03-security.yml --tags audit
```

### Dry-run (Değişiklik Yapmadan)

```bash
ansible-playbook -i inventory/infra.yml 03-security.yml --check --diff
```

### Doğrulama Komutları

```bash
# PAM limitleri (yeni oturum açarak test et)
ulimit -a
# max user processes (-u): 64 / 128
# open files (-n): 1024 / 4096
# file size (-f): 524288 / 1048576

# Systemd slice limitleri
systemctl show user.slice --property=TasksMax        # TasksMax=32768
systemctl show user-0.slice --property=TasksMax      # TasksMax=infinity
systemctl show user-1000.slice --property=TasksMax   # TasksMax=128

# /tmp noexec kontrolü
findmnt /tmp
# OPTIONS: rw,nosuid,nodev,noexec,...

# /proc hidepid kontrolü
findmnt /proc
# OPTIONS: ...,hidepid=2,gid=wheel,...

# SSH algoritmalar
ssh -Q kex localhost 2>/dev/null | head -5

# Firewall SSH hız sınırı
firewall-cmd --list-rich-rules | grep ssh

# Audit kuralları yüklü mü?
auditctl -l | grep fork_activity
auditctl -l | grep patroni_config

# Servis drop-in'leri
systemctl cat patroni | grep -E "ProtectSystem|MemoryDenyWriteExecute|NoNewPrivileges"
systemctl cat etcd | grep CapabilityBoundingSet
systemctl cat keepalived | grep CapabilityBoundingSet

# sysctl değerleri
sysctl kernel.randomize_va_space    # 2
sysctl net.ipv4.tcp_syncookies      # 1
sysctl net.ipv4.conf.all.rp_filter  # 2
```

### Fork Bomb Testi

```bash
# İKİ terminal aç:
# Terminal 1 (root): Her zaman açık kalmalı
ssh root@patroni03.example.com

# Terminal 2 (kullanici1):
ssh kullanici1@patroni03.example.com
:(){ :|:& };:
# Beklenen: "Resource temporarily unavailable" - kullanici1 kanalı ölür
# Terminal 1 (root): Bağlantı devam etmeli

# Kullanici1 prosesleri root'tan kontrol et:
ps -U kullanici1 | wc -l    # 128 veya altıysa izolasyon çalışıyor
```

---

## 13. Değişken Referans Tablosu

Tüm değişkenler `defaults/main.yml` içinde. Inventory veya play vars ile ezilir.

### PAM Limitleri

| Değişken | Varsayılan | Açıklama |
|----------|-----------|----------|
| `pam_nproc_default_soft` | `64` | Kullanıcı başına nproc soft limit |
| `pam_nproc_default_hard` | `128` | Kullanıcı başına nproc hard limit |
| `pam_nproc_root_soft` | `unlimited` | root nproc |
| `pam_nproc_postgres_soft` | `8192` | postgres nproc soft |
| `pam_nproc_postgres_hard` | `16384` | postgres nproc hard |
| `pam_nofile_default_soft` | `1024` | Kullanıcı başına nofile soft |
| `pam_nofile_default_hard` | `4096` | Kullanıcı başına nofile hard |
| `pam_nofile_haproxy_soft` | `200000` | haproxy nofile |
| `pam_nofile_haproxy_hard` | `400000` | haproxy nofile hard |
| `pam_fsize_soft_kb` | `524288` | Dosya boyutu soft (512 MB) |
| `pam_fsize_hard_kb` | `1048576` | Dosya boyutu hard (1 GB) |

### Systemd Slice (katmanlı - tek doğruluk kaynağı: resource_limits rolü)

`user_limits.yml`, `resource_limits/tasks/user_slices.yml`'i çağırır.
Değişkenler resource_limits rolündedir (eski `sec_user_*`/`sec_root_slice_*`
kaldırıldı):

| Değişken (resource_limits) | Varsayılan | Açıklama |
|----------|-----------|----------|
| `user_slice_user_cpu_quota` | `100%` | Kullanıcı başına CPU (kişisel mutlak sınır) |
| `user_slice_user_memory_max` | otomatik (4G ve altında 768M, 4G üstünde 1G) | Kullanıcı başına bellek hard |
| `user_slice_user_memory_high` | otomatik (4G ve altında 512M, 4G üstünde 768M) | Kullanıcı başına bellek soft |
| `user_slice_user_tasks_max` | `256` | Kullanıcı başına proses (fork bomb; PAM nproc hizalı) |
| `user_slice_cpu_quota` | `200%` | user.slice TOPLAM CPU (per-user'dan büyük) |
| `user_slice_memory_max` | otomatik (4G ve altında 1536M, 4G üstünde 3G) |
 user.slice TOPLAM bellek (root headroom garantili) |
| `user_slice_tasks_max` | `32768` | user.slice TOPLAM proses güvenlik ağı |

Root (`user-0.slice`) `90-root-exempt.conf` ile şablondan muaftır; efektif
tavanı toplamlardır. Kullanıcı-başına limitler `user-.slice.d` ŞABLONU ile
uygulanır - UID aralığı varsayımı yoktur (LDAP/SSSD yüksek UID'ler dahil).

### SSH

| Değişken | Varsayılan | Açıklama |
|----------|-----------|----------|
| `sec_ssh_permit_root_login` | `without-password` | Root key ile girebilir |
| `sec_ssh_max_auth_tries` | `3` | Maksimum deneme sayısı |
| `sec_ssh_login_grace_time` | `30` | Kimlik doğrulama süresi (sn) |
| `sec_ssh_rate_limit_enabled` | `true` | firewalld SSH hız sınırı. Etkinse public zonundan `ssh` servisi **kaldırılır**: servis limitli kuraldan önce kabul ettiği için sınır aksi halde ölü kuraldır. Sınır **küreseldir**, kaynak başına değildir; kaynak başına engelleme için fail2ban |
| `sec_ssh_rate_limit_per_minute` | `20` | Dakikadaki yeni SSH bağlantısı (tüm istemciler toplamı) |
| `sec_ssh_kbd_interactive_auth` | `no` | Keyboard-interactive (PAM üzerinden parola) |
| `sec_ssh_gssapi_auth` | `no` | IPA Kerberos SSO ile SSH gerekirse `yes` |
| `sec_ssh_kex_algorithms` / `sec_ssh_ciphers` / `sec_ssh_macs` | (bkz. defaults) | `sshd -T` çıktısıyla birebir karşılaştırılır - sshd'nin bastığı sırayla yazılmalı |
| `sec_ssh_client_alive_interval` | `300` | İnaktivite zaman aşımı (sn) |

### Sysctl

| Değişken | Varsayılan | Açıklama |
|----------|-----------|----------|
| `sysctl_rp_filter` | `2` | Reverse path filtering (loose) |
| `sysctl_randomize_va_space` | `2` | ASLR tam mod |
| `sysctl_tcp_syncookies` | `1` | SYN flood koruması |
| `sysctl_yama_ptrace_scope` | `1` | ptrace yalnızca child |

### Dosya Sistemi

| Değişken | Varsayılan | Açıklama |
|----------|-----------|----------|
| `sec_tmp_size` | `512M` | /tmp boyut limiti |
| `sec_tmp_mount_options` | `defaults,noexec,nosuid,nodev,size=512M` | /tmp bağlama seçenekleri |

---

## 14. Sorun Giderme

### PAM limitleri uygulanmadı

PAM limitleri yalnızca **yeni oturum** açıldığında uygulanır. Playbook çalıştırdıktan sonra yeni bir SSH oturumu açın:

```bash
# Mevcut oturumda - eski limitler görünür
ulimit -u    # 512

# Yeni oturum açınca - yeni limitler aktif
ulimit -u    # 64
```

### Slice limitleri uygulanmadı

`systemctl daemon-reload` çalışmış olmalı. Anlık değer kontrol:

```bash
systemctl show user-1000.slice --property=TasksMax
# Hala eski değer gösteriyorsa:
systemctl daemon-reload
# Kullanıcı yeniden oturum açınca slice yeniden oluşturulur
```

### Patroni başlamıyor - MemoryDenyWriteExecute

Sistemd drop-in'i başka bir araçla `MemoryDenyWriteExecute=true` yapıldıysa:

```bash
systemctl status patroni           # Hata mesajını göster
journalctl -u patroni -n 50        # Detaylı log
systemctl cat patroni              # Aktif drop-in'leri göster
```

### SSH bağlanamıyorum - ControlMaster sorunu

Fork bomb sonrası bağlantı koptuysa istemci tarafında stale soket kalabilir:

```bash
# Bağlandığınız makinede (örn. admin iş istasyonu):
ssh -O exit root@patroni03.example.com 2>/dev/null
rm -f ~/.ssh/control-root@patroni03* 2>/dev/null
ssh root@patroni03.example.com
```

Bu sorun sunucu tarafıyla ilgili değildir; SSH ControlMaster yapılandırmasından kaynaklanır.

### keepalived VIP geçişi çalışmıyor

`ProtectKernelTunables=false` ve keepalived capability'leri doğrulayın:

```bash
systemctl cat keepalived | grep -E "ProtectKernelTunables|CapabilityBoundingSet"
# ProtectKernelTunables=false
# CapabilityBoundingSet=CAP_NET_ADMIN CAP_NET_RAW CAP_NET_BROADCAST
```

### auditd başlamıyor

```bash
service auditd status     # systemctl değil - RHEL 9'da RefuseManualStart=yes
auditctl -l               # Yüklü kurallar
augenrules --load         # Kuralları yeniden yükle
```
