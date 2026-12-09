# PATRONI HA KÜMESİ - SİSTEM YÖNETİCİSİ EL KİTABI

[English](../en/ADMIN-HANDBOOK.md) | **Türkçe**

**Sürüm:** v2.6.1 (2026-12-09) | **Destek:** destek@akyuz.tech

**Kapsam:** Linux Sunucu Yönetimi | Patroni | etcd | HAProxy | Keepalived | PgBouncer | PCP

---

## İçindekiler

1. [Ortam Bilgisi ve Mimari](#1-ortam-bilgisi-ve-mimari)
2. [Hızlı Başvuru Kartı](#2-hızlı-başvuru-kartı)
3. [Admin Alias Sistemi](#3-admin-alias-sistemi)
4. [Günlük Rutin Kontroller](#4-günlük-rutin-kontroller)
5. [Linux Servis Yönetimi](#5-linux-servis-yönetimi)
6. [PostgreSQL 18 Yönetimi](#6-postgresql-18-yönetimi)
7. [Patroni Yönetimi](#7-patroni-yönetimi)
8. [etcd Yönetimi](#8-etcd-yönetimi)
9. [HAProxy Yönetimi](#9-haproxy-yönetimi)
10. [Keepalived Yönetimi](#10-keepalived-yönetimi)
11. [PgBouncer Yönetimi](#11-pgbouncer-yönetimi)
12. [PCP İzleme](#12-pcp-izleme)
13. [OS Performans Ayarları (pg_tune + auto_tune)](#13-os-performans-ayarları-pg_tune--auto_tune)
14. [Log Yönetimi](#14-log-yönetimi)
15. [Kaynak İzleme ve cgroup Limitleri](#15-kaynak-izleme-ve-cgroup-limitleri)
16. [Yedekleme ve Geri Yükleme](#16-yedekleme-ve-geri-yükleme)
17. [Güncelleme Prosedürleri](#17-güncelleme-prosedürleri)
18. [Aksaklık Giderme Rehberi](#18-aksaklık-giderme-rehberi)
19. [Disaster Recovery](#19-disaster-recovery)
20. [Güvenlik Yönetimi](#20-güvenlik-yönetimi)

**Ekler:**
- [Ek A: Üretim Geçiş Kontrol Listesi](#ek-a-üretim-geçiş-kontrol-listesi)
- [Ek B: Günlük Rutin Kontrol Listesi](#ek-b-günlük-rutin-kontrol-listesi)
- [Ek C: DR Tatbikat Checklist (6 Ayda Bir)](#ek-c-dr-tatbikat-checklist-6-ayda-bir)
- [Ek D: Performans Ayarı](#ek-d-performans-ayarı)

---

## 1. Ortam Bilgisi ve Mimari

### 1.1 Sunucu Envanteri

| Rol | Sunucu adı | Genel ağ IP | Küme ağı IP | İşletim sistemi |
|-----|----------|-----------|------------|----|
| Patroni / etcd | patroni01.example.com | 10.10.0.44 | 10.20.0.54 | RHEL 9 / OEL 9 |
| Patroni / etcd | patroni02.example.com | 10.10.0.45 | 10.20.0.55 | RHEL 9 / OEL 9 |
| Patroni / etcd | patroni03.example.com | 10.10.0.46 | 10.20.0.56 | RHEL 9 / OEL 9 |
| HAProxy / Keepalived / PgBouncer | haproxy01 | 10.10.0.41 | - | RHEL 9 / OEL 9 |
| HAProxy / Keepalived / PgBouncer | haproxy02 | 10.10.0.42 | - | RHEL 9 / OEL 9 |
| Sanal IP (VIP) | - | **10.10.0.43** | - | Keepalived yönetir |

### 1.2 Port Haritası

| Servis | Port | Protokol | Açıklama |
|--------|------|----------|----------|
| PostgreSQL 18 | 5432 | TCP | Doğrudan PG bağlantısı |
| Patroni REST API | 8008 | HTTP | Sağlık denetimi, yönetim |
| etcd client | 2379 | HTTP | DCS istemci (küme ağı) |
| etcd peer | 2380 | HTTP | Düğümler arası (küme ağı) |
| HAProxy yazma | 5432 | TCP | VIP üzerinden lider |
| HAProxy okuma | 5433 | TCP | VIP üzerinden replikalar |
| HAProxy stats | 7000 | HTTP | İstatistik paneli |
| PgBouncer yazma | 6432 | TCP | Bağlantı havuzu, lidere |
| PgBouncer okuma | 6433 | TCP | Bağlantı havuzu, replikaya |
| PCP pmcd | 44321 | TCP | Performans metrik ajanı |

### 1.3 Ağ Tasarımı

```
                    ┌───────────────────────────────────────┐
   Uygulama         │   VIP: 10.10.0.43                   │
   Sunucuları ──────┤   PgBouncer :6432 (yazma → Primary)   │
                    │   PgBouncer :6433 (okuma → Replica)   │
                    └──────────────┬────────────────────────┘
                                   │ Public Network (10.10.0.0/23)
                 ┌─────────────────┼─────────────────┐
                 │                 │                 │
          haproxy01           haproxy02         [doğrudan]
          10.10.0.41        10.10.0.42      10.10.0.44-46
          (VRRP MASTER)       (VRRP BACKUP)
                 │                 │
                 └────────┬────────┘
                          │ Health Check: GET /patroni → body "role" (8008)
              ┌───────────┼───────────┐
              │           │           │
        patroni01    patroni02    patroni03
        10.10.0.44  .45         .46  ← Public NIC (pub0)
        10.20.0.54 .55         .56  ← Cluster NIC (clu0)
        [LEADER]     [Replica]    [Replica]
        etcd peer    etcd peer    etcd peer
              │           │           │
              └───────────┴───────────┘
                   Cluster Network (10.20.0.0/24)
                   etcd peer :2380 | etcd client :2379
                   PostgreSQL replikasyon :5432
```

**İki ağ tasarımının amacı:**
- **pub0** (`patroni-public`, 10.10.0.0/23): İstemci trafiği + Patroni REST API (8008)
- **clu0** (`patroni-cluster`, 10.20.0.0/24): etcd DCS + PostgreSQL replikasyon

Bu ayrım, replikasyon trafiğinin uygulama trafiğini etkilememesini sağlar.

---

### 1.4 Kritik Dosya Konumları

| Dosya | Konum | Açıklama |
|-------|-------|----------|
| Patroni yapılandırması | `/etc/patroni/patroni.yml` | Küme, PG 18, etcd, watchdog |
| etcd yapılandırması | `/etc/etcd/etcd.conf` | Dinleme adresleri, peer, data-dir |
| etcd ek dosyası | `/etc/systemd/system/etcd.service.d/override.conf` | ExecStart zorlaması |
| HAProxy yapılandırması | `/etc/haproxy/haproxy.cfg` | Backend'ler, sağlık denetimi |
| PgBouncer yazma | `/etc/pgbouncer/pgbouncer.ini` | Lider havuzu :6432 |
| PgBouncer okuma | `/etc/pgbouncer/pgbouncer-ro.ini` | Replika havuzu :6433 |
| PgBouncer kullanıcılar | `/etc/pgbouncer/userlist.txt` | MD5 özetli kimlik bilgileri |
| PG veri dizini | `/var/lib/pgsql/18/data/` | PGDATA |
| PG WAL | `/var/lib/pgwal/` | Ayrı WAL diski |
| PG ikili dosyaları | `/usr/pgsql-18/bin/` | PG 18 araçları |
| Yönetici takma adları | `/etc/profile.d/99-patroni-aliases.sh` | 50'den fazla sistem geneli takma ad |
| PG sysctl | `/etc/sysctl.d/90-postgresql.conf` | pg_tune optimizasyonları |
| Huge pages sysctl | `/etc/sysctl.d/91-postgresql-hugepages.conf` | vm.nr_hugepages (pg_tune, ayrı dosya) |
| Güvenlik sysctl | `/etc/sysctl.d/80-ha-security.conf` | Güvenlik sertleştirme (security rolü) |
| PG PAM limits | `/etc/security/limits.d/20-postgresql.conf` | postgres kullanıcı limitleri |
| user.slice (toplam) | `/etc/systemd/system/user.slice.d/10-limits.conf` | Tüm kullanıcıların toplamına uygulanan üst sınır |
| Kullanıcı başına | `/etc/systemd/system/user-.slice.d/50-user-limits.conf` | HER UID'ye otomatik CPU/bellek/süreç limiti |
| Root muafiyeti | `/etc/systemd/system/user-0.slice.d/90-root-exempt.conf` | Root kullanıcı limitlerinden muaf |
| OOM koruması | `/etc/systemd/system/<svc>.service.d/oom-protect.conf` | Servis OOM skoru |

**Ayrı WAL diski (`separate_wal: true`) nasıl kurulur.** `storage` rolü WAL diskini veri diskinden bağımsız kurar:
`/var/lib/pgsql` imajdan hazır bağlı gelse de `pgwal_disk` üzerinde `vg_pgwal/lv_pgwal` oluşturulur ve
`/var/lib/pgwal` altına bağlanır. `/var/lib/pgwal` zaten bağlıysa hiçbir şeye dokunulmaz. İki ön denetim vardır:

- `separate_wal: true` iken `/var/lib/pgwal` bağlı değilse ve `pgwal_disk` yoksa çalıştırma durur (WAL sessizce kök
  dosya sistemine yazılmasın diye).
- `pgwal_disk` boş değilse (dosya sistemi, takas, bölüm tablosu ya da başka bir birim grubunun LVM imzası) çalıştırma
  diske dokunmadan durur. Otomasyon imza silmez; disk gerçekten WAL için ayrıldıysa elle temizlenir.

> **UYARI:** Aygıt adları ve `by-path` yolları ortama göre değişir. Örnek envanterdeki varsayılan `pgwal_disk`
> yolu başka bir ortamda başka bir diske denk gelebilir (laboratuvarda yaşanan örnek: aynı yol takas diskini gösteriyordu;
> ön denetim çalıştırmayı durdurdu). Kurulumdan önce her düğümde `lsblk` ile doğru disk bulunur ve envantere yazılır.
> Rol boş diskte LVM kurar ve `mkfs.xfs` çalıştırır; yanlış yol verilmiş boş bir disk biçimlendirilir.

Yarıda kalmış bir kurulum yeniden çalıştırılabilir: disk `vg_pgwal` üyesiyse kendi diskimiz sayılır, yeniden
biçimlendirilmez, yalnız eksik adım (örnek: bağlama) tamamlanır.

---

## 2. Hızlı Başvuru Kartı

```bash
# -- KÜME DURUMU ---------------------------------------------------------
pt-list

# -- etcd SAĞLIK ---------------------------------------------------------
etcd-health

# -- PATRONI REST API (tüm düğümler) -------------------------------------
for ip in 10.10.0.44 10.10.0.45 10.10.0.46; do
  echo -n "$ip: "
  curl -s --cacert /etc/patroni/tls/ca.crt https://$ip:8008/health | python3 -c \
    "import sys,json; d=json.load(sys.stdin); print(d.get('role','?').upper(), d.get('state','?'))"
done

# -- HAProxy BACKEND -----------------------------------------------------
ha-backends

# -- VIP SAHİBİ ----------------------------------------------------------
kl-vip

# -- SERVİS DURUMU -------------------------------------------------------
# Patroni düğümlerinde:
systemctl status patroni etcd
# HAProxy düğümlerinde:
systemctl status haproxy keepalived pgbouncer pgbouncer-ro

# -- REPLİKASYON (liderde psql ile) --------------------------------------
pg-repl-status

# -- GÜNLÜK TAKİBİ ----------------------------------------------------------
journalctl -u patroni -f
journalctl -u etcd -f
journalctl -u haproxy -f

# -- PLANLI SWITCHOVER ---------------------------------------------------
pt-switchover

# -- ACİL FAILOVER -------------------------------------------------------
pt-failover

# -- AKSAKLIK ANALİZİ ----------------------------------------------------
infra-diagnose   # Her düğümde çalışır; düğüm tipine göre tam otomatik analiz
```

> **UYARI:** `pt-switchover` / `pt-failover` - lider değişir; değişim süresince yazma bağlantıları kesilir, `pt-failover` ayrıca replikaya henüz ulaşmamış işlemlerin kaybına yol açabilir (kesinti süresi bu belgede ölçülmedi). Canlı sistemde onaysız çalıştırmayın.

---

## 3. Admin Alias Sistemi

Kurulumda `/etc/profile.d/99-patroni-aliases.sh` tüm düğümlere dağıtılır.
Yeni SSH oturumunda otomatik yüklenir.

```bash
# Mevcut oturumda yükle
source /etc/profile.d/99-patroni-aliases.sh

# Takma adları güncelle (Ansible ile)
ansible-playbook playbooks/patroni-infra-kur.yml --tags aliases
```

### Ortam Değişkenleri (Otomatik Ayarlı)

| Değişken | Değer |
|----------|-------|
| `PATRONI_CONFIG` | `/etc/patroni/patroni.yml` |
| `ETCD_ENDPOINTS` | `https://10.20.0.54:2379,...` (TLS kapalıysa `http`) |
| `ETCDCTL_CACERT/CERT/KEY` | `/etc/etcd/tls/{ca.crt,server.crt,server.key}` - etcdctl otomatik kullanır (yalnızca TLS etkinken) |
| `PGPASSWORD` | vault'tan gelen super_password |
| `PSQL_BIN` | `/usr/pgsql-18/bin/psql` |

### Alias Grupları

**Patroni düğümleri:** `pt-*` (Patroni), `pg-*` (PostgreSQL), `etcd-*` (etcd)
**HAProxy düğümleri:** `ha-*` (HAProxy), `kl-*` (Keepalived), `pb-*` (PgBouncer)
**Tüm düğümler:** `infra-*`

Her grupta bir `*-diagnose` işlevi vardır; bu işlev sorunları otomatik analiz eder.

---

## 4. Günlük Rutin Kontroller

### 4.1 Küme Genel Sağlık

```bash
# Patroni küme durumu
pt-list

# Beklenen çıktı:
# + Cluster: pg-cluster ---+-----------+-----+
# | Member              | Role    | State     | TL | Lag |
# | patroni01.example.com | Leader  | running   |  2 |   0 |
# | patroni02.example.com | Replica | streaming |  2 |   0 |
# | patroni03.example.com | Replica | streaming |  2 |   0 |

# Dikkat edilecekler:
# - State: running (Leader) / streaming (Replica) - başka değer sorun işareti
# - TL: Tüm düğümlerde aynı olmalı
# - Lag: Replikalarda 0 veya düşük olmalı (MB)
```

### 4.2 etcd Sağlık

```bash
etcd-health      # Tüm üyelerin durumu
etcd-members     # Üye listesi ve Raft rolleri
```

### 4.3 Replikasyon Gecikmesi

```bash
pg-repl-status   # Takma ad (liderde çalıştır)

# Elle (root iken yalın 'psql -U postgres' PEER reddi verir - işletim sistemi kullanıcısı
# postgres olmalı):
sudo -u postgres psql -c "
SELECT client_addr, state,
       pg_size_pretty(sent_lsn - replay_lsn) AS lag,
       sync_state
FROM pg_stat_replication;"
```

### 4.4 HAProxy ve VIP

```bash
ha-backends   # Backend'lerin UP/DOWN durumu
kl-vip        # VIP hangi düğümde
```

### 4.5 Disk Kullanımı

```bash
infra-disk     # Takma ad

# Elle:
df -h /var/lib/pgsql /var/lib/pgwal /var/lib/etcd
# Uyarı: %80 doluluğa gelince önlem al
```

### 4.6 OOM ve Sistem Olayları

```bash
infra-oom-check     # OOM kill kontrolü

# Ayrıntılı:
journalctl --since "24 hours ago" | grep -iE "oom|killed process|out of memory"
journalctl --since "24 hours ago" -p crit..emerg
```

### 4.7 PCP Metrikleri

```bash
# Anlık sistem metrikleri
pmstat -s 3 -t 2sec

# PostgreSQL metrikleri (bağlantı sayısı - veritabanı başına numbackends)
pminfo -f postgresql.stat.database.numbackends
```

### 4.8 Sağlık Raporu Rozetlerini Okuma (infra_health)

```bash
# Sağlık raporu üret (HTML ve TXT, reports/ dizinine yazılır)
ansible-playbook playbooks/06-health-report.yml
# veya ana playbook üzerinden:
ansible-playbook playbooks/patroni-infra-kur.yml --tags health
```

Rapor (`reports/infra-health-*.html`) PostgreSQL bölümünde iki kontrol
içerir; rozetleri doğru yorumlamak yanlış alarm/gerçek alarm ayrımı için kritiktir.

**Replikasyon Slotları (pg_replication_slots) tablosu:**

| Sütun / Rozet | Anlamı | Yapılacak iş |
|---------------|--------|---------|
| `aktif` (yeşil) | Slot bir replika tarafından tüketiliyor | - |
| `pasif` (sarı) | Slot tüketilmiyor - WAL biriktirir (`max_slot_wal_keep_size` tavanına kadar) | Replika kapalıysa geri getir; kalıcıysa slotu kaldır |
| `wal_status: reserved` / `extended` (yeşil) | Slotun ihtiyacı olan WAL güvence altında | - |
| `wal_status: unreserved` (sarı) | Slot `max_slot_wal_keep_size` tavanına yaklaşıyor | Replika gecikmesini/bağlantısını incele (bölüm 18.2) |
| `wal_status: lost` (kırmızı) | Slotun ihtiyacı olan WAL silindi - slot koptu | Replikanın yeniden kurulması (reinit) gerekir (bölüm 7.5) |
| `Tutulan WAL` | Slot yüzünden liderde tutulan WAL miktarı | Pasif slot + büyüyen değer = disk dolma riski (bölüm 18.9) |

**WAL Arşivleyici (pg_stat_archiver) rozeti:**

| Rozet | Anlamı | Yapılacak iş |
|-------|--------|---------|
| `ok` (yeşil) | `failed_count=0`, zincir sorunsuz | - |
| `ok-gecmis-hata` ("ok - geçmişte hata", yeşil) | Zincir ŞU AN sağlıklı; sayaçta geçmişten kalan hata var | **İşlem gerekmez** (aşağıya bakın) |
| `fail` (kırmızı) | Arşiv zinciri ŞU AN kopuk (son hata son başarıdan yeni) | pgBackRest deposuna erişimi denetleyin (bölüm 16.4) |
| `off` (sarı) | Arşivleme kapalı - PITR yok | Yedeksiz mimari ise beklenen durum |

**"ok - geçmişte hata" neden yanlış alarm DEĞİLDİR:** `pg_stat_archiver.failed_count`
KÜMÜLATİF bir sayaçtır - kurulum sırasındaki geçici hatalar sayaçta sonsuza dek
kalır. Sıfır kurulumda bu hatalar her zaman oluşur: küme `01` aşamasında arşiv açık
başlar, pgBackRest stanzası ise `08` aşamasında oluşturulur; aradaki sürede her arşiv
denemesi başarısız olur (laboratuvardaki iki sıfır kurulumda 36 ve 39 başarısız deneme
sayıldı; stanza oluşturulduktan sonra sayı artmadı). Sağlık raporu bu durumu rozetin
altında "Beklenen durum, işlem gerekmez" notuyla açıklar. Bu yüzden sağlık kararı sayaçla değil **zaman
kıyasıyla** verilir: yalnızca `last_failed_time > last_archived_time` ise
(yani son denemeler hala başarısızsa) durum `fail` sayılır. Son hatadan sonra
başarılı arşivleme varsa sistem kendini toparlamıştır - sayacı sıfırlamaya
çalışmayın (bkz. bölüm 18.13).

---

## 5. Linux Servis Yönetimi

### 5.1 systemctl Temel Komutları

```bash
# Durum (detaylı - cgroup limitleri dahil)
systemctl status patroni
systemctl status etcd
systemctl status haproxy
systemctl status keepalived
systemctl status pgbouncer pgbouncer-ro

# Kontrol
systemctl start|stop|restart|reload patroni

# Yeniden yükleme (bağlantı kesmeden - HAProxy ve PgBouncer destekler)
systemctl reload haproxy
systemctl reload pgbouncer
systemctl reload pgbouncer-ro

# Açılışta başlatma
systemctl enable|disable patroni

# Betik içinde kullanım
systemctl is-active patroni && echo "çalışıyor" || echo "durmuş"
```

> **UYARI:** `systemctl stop|restart patroni` - lider düğümde failover tetikler (yazma kesintisi; bkz. bölüm 5.3). `systemctl stop|restart` ile `etcd`, `haproxy`, `keepalived`, `pgbouncer`, `pgbouncer-ro` - DCS üyesi kaybı, istemci bağlantılarının kopması ya da VIP taşınması; etkisi ölçülmedi. Canlı sistemde onaysız çalıştırmayın.

### 5.2 systemd Journal

```bash
# Son N satır
journalctl -u patroni -n 100

# Canlı takip
journalctl -u patroni -f

# Zaman aralığı
journalctl -u patroni --since "2026-06-28 08:00" --until "2026-06-28 09:00"

# Yalnız hata ve üstü
journalctl -u patroni -p err

# Birden fazla servis
journalctl -u patroni -u etcd -f

# Son açılıştan itibaren
journalctl -u patroni -b

# Disk kullanımı
journalctl --disk-usage

# Temizleme (30 günden eski)
journalctl --vacuum-time=30d
journalctl --vacuum-size=500M
```

### 5.3 Drop-in Dosyaları

```bash
# Mevcut ek dosyaları (drop-in) gör
ls /etc/systemd/system/patroni.service.d/
# OOM koruması: oom-protect.conf
# etcd ExecStart zorlaması: override.conf

# Yeni ek dosya ekle (mevcut birim dosyasını değiştirmeden)
mkdir -p /etc/systemd/system/patroni.service.d/
cat > /etc/systemd/system/patroni.service.d/custom.conf << 'EOF'
[Service]
Environment="PATRONI_SCOPE=pg-cluster"
EOF
systemctl daemon-reload && systemctl restart patroni
# DİKKAT: Lider düğümde 'systemctl restart patroni' failover tetikler!
# Önce 'patronictl switchover --leader <bu-düğüm> --force' ile planlı geçiş
# yapın. Yalnızca patroni.yml yapılandırma değişikliği ise yeniden başlatma GEREKMEZ:
# 'systemctl reload patroni' (SIGHUP) kesintisiz uygular.
```

### 5.4 Systemd Timer (Zamanlanmış Görevler)

systemd zamanlayıcıları (timer) cron'un yerini alır; journal ile bütünleşir ve bağımlılık yönetimi sunar.

```bash
# Mevcut zamanlayıcıları listele
systemctl list-timers

# etcd anlık görüntü cron görevini denetle (ansible ile kurulur)
crontab -u etcd -l

# Cron komutunu elle çalıştırma denemesi
# NOT: Etkileşimli kabukta ETCDCTL_* ortam değişkenleri tanımlıdır (export); bayraklarla birlikte
# kalırsa etcdctl 3.6+ "conflicting environment variable" hatasıyla durur.
# env -i ile temiz ortamda çalıştırın (cron'un gördüğü ortamla aynı):
env -i su -s /bin/bash etcd -c "etcdctl \
  --endpoints=https://10.20.0.54:2379 \
  --cacert=/etc/etcd/tls/ca.crt --cert=/etc/etcd/tls/server.crt --key=/etc/etcd/tls/server.key \
  snapshot save /backup/etcd-test.db"
# infra_ssl_tls: disable ise: şema http, sertifika bayrakları gereksiz
```

> **UYARI:** `etcdctl snapshot save` - etcd üyesinde disk IO'su üretir (etcd disk gecikmesine duyarlıdır); etkisi ölçülmedi. Canlı sistemde onaysız çalıştırmayın.

Özel zamanlayıcı örneği (haftalık VACUUM ANALYZE):

```bash
# /etc/systemd/system/pg-weekly-vacuum.service
cat > /etc/systemd/system/pg-weekly-vacuum.service << 'EOF'
[Unit]
Description=PostgreSQL Weekly VACUUM ANALYZE

[Service]
Type=oneshot
User=postgres
ExecStart=/usr/pgsql-18/bin/psql -c "VACUUM ANALYZE;"
EOF

# /etc/systemd/system/pg-weekly-vacuum.timer
cat > /etc/systemd/system/pg-weekly-vacuum.timer << 'EOF'
[Unit]
Description=Weekly PostgreSQL VACUUM ANALYZE
After=patroni.service

[Timer]
OnCalendar=Sun 03:00:00
Persistent=true

[Install]
WantedBy=timers.target
EOF

systemctl enable --now pg-weekly-vacuum.timer
systemctl list-timers pg-weekly-vacuum.timer
```

> **UYARI:** Zamanlanmış veritabanı geneli `VACUUM ANALYZE` - tüm tabloları tarar, yoğun disk IO'su üretir; etkisi ölçülmedi. `VACUUM FULL` zamanlamayın: tabloyu tümüyle kilitler (exclusive lock) (bölüm 6.8). Canlı sistemde onaysız etkinleştirmeyin.

### 5.5 NTP (chrony) ve DNS (resolver) ayarı değişikliği

Zaman kaynakları ve DNS sunucuları **tek yerden** yönetilir: `inventory/group_vars/all/vars.yml`
içinde `ntp_servers` (en az 3 önerilir) + `ntp_minsources`, `dns_servers` + `dns_search`
(+ `resolver_dogrulama_adi`). Düğümlerde elle `chrony.conf` / `nmcli` düzenlemeyin - kurulum ve
aşağıdaki playbook bunların **üzerine yazar** (elle yazılan kayıtlar rol tarafından `vars.yml` değerleriyle
değiştirilir).

```bash
# 1) ne değişecek (hiçbir şey yazmaz)
ansible-playbook -i inventory/infra.yml playbooks/21-zaman-ve-dns.yml --check --diff
# 2) güvenli sıra: önce yedek düğüm, sonra yük dengeleyiciler ve replikalar, en son lider
ansible-playbook -i inventory/infra.yml playbooks/21-zaman-ve-dns.yml --limit patroni-backup.example.com
ansible-playbook -i inventory/infra.yml playbooks/21-zaman-ve-dns.yml --limit 'haproxy01,haproxy02,<replikalar>'
ansible-playbook -i inventory/infra.yml playbooks/21-zaman-ve-dns.yml --limit <lider>
# 3) ikinci çalıştırma ile doğrulama: changed=0 olmalı
ansible-playbook -i inventory/infra.yml playbooks/21-zaman-ve-dns.yml
```

Korumalar: liderde `chronyd -Q` ile ofset ölçülür, 1 saniyeden büyükse chronyd yeniden başlatılmaz (SORUN satırı;
`-e chrony_leader_force=true` yalnız bakım penceresinde). DNS yazımı sonrası `resolver_dogrulama_adi`
çözülmezse eski DNS geri yazılır ve görev hata verir. `minsources` altına düşen kaynak sayısı SORUN olarak
raporlanır (`chronyc sources -v`: `x` yanlış saat veren kaynak (falseticker), `~` kararsız, `?` yetersiz örnek).

> **UYARI:** `playbooks/21-zaman-ve-dns.yml` - `chronyd`'yi yeniden başlatır ve DNS ayarını yeniden yazar; liderde saat sıçraması gözcünün (watchdog) düğümü yeniden başlatmasına yol açabilir (bölüm 7.9a), `-e chrony_leader_force=true` bu korumayı devre dışı bırakır. Yukarıdaki korumaların dışındaki etkisi ölçülmedi. Canlı sistemde onaysız çalıştırmayın; `--check --diff` ile başlayın.

Elle kontrol:

```bash
chronyc -n sources            # 3 kaynak; biri '*' (seçili), diğerleri '+'/'-'
grep -E '^(server|minsources)' /etc/chrony.conf
grep -E '^(nameserver|search)' /etc/resolv.conf
nmcli -g ipv4.dns,ipv4.dns-search,ipv4.ignore-auto-dns con show eth0
```

---

## 6. PostgreSQL 18 Yönetimi

### 6.1 Bağlantı

```bash
# VIP üzerinden lider (PgBouncer havuzu)
psql -h 10.10.0.43 -p 6432 -U postgres

# VIP üzerinden replika
psql -h 10.10.0.43 -p 6433 -U postgres

# Doğrudan Patroni düğümü (geliştirme/hata ayıklama)
psql -h 10.10.0.44 -p 5432 -U postgres

# Takma ad ile
pg-primary   # Liderde psql
pg-replica   # Replikada psql
```

### 6.2 PostgreSQL 18 Yeni Özellikler - Yönetim Komutları

```sql
-- io_method kontrolü
SHOW io_method;        -- io_uring | worker | sync

-- WAL sıkıştırma
SHOW wal_compression;  -- lz4 | pglz | zstd | off

-- WAL özetleme durumu (artımlı yedekleme)
SHOW summarize_wal;
SELECT * FROM pg_stat_recovery_prefetch;

-- Huge pages durumu
SHOW huge_pages;
SELECT name, setting FROM pg_settings WHERE name LIKE '%huge%';

-- ALTER SYSTEM kısıtlaması
SHOW allow_alter_system;

-- pg_stat_io (PG 16+, PG 18'de genişletilmiş)
SELECT backend_type, object, context, reads, writes,
       pg_size_pretty(read_bytes) AS read_bytes,
       pg_size_pretty(write_bytes) AS write_bytes
FROM pg_stat_io
WHERE reads > 0 OR writes > 0
ORDER BY reads + writes DESC;

-- WAL istatistikleri (PG 18: yalnız üretim sayaçları;
-- wal_write/wal_sync + süreleri PG 17'de pg_stat_io'ya taşındı)
SELECT wal_records, wal_fpi, wal_bytes, wal_buffers_full, stats_reset
FROM pg_stat_wal;
```

### 6.3 Temel Yönetim Sorguları

```sql
-- Sürüm ve derleme bilgisi
SELECT version();

-- Mevcut konfigürasyon
SELECT name, setting, unit, context
FROM pg_settings
WHERE name IN ('shared_buffers','work_mem','io_method','wal_compression',
               'huge_pages','max_connections','summarize_wal');

-- Bağlantı durumu
SELECT count(*), state FROM pg_stat_activity GROUP BY state;

-- Aktif uzun sorgular (>10s)
SELECT pid, now() - query_start AS duration, query, state, client_addr
FROM pg_stat_activity
WHERE now() - query_start > interval '10 seconds'
  AND state != 'idle'
ORDER BY duration DESC;

-- Kilitler
SELECT pid, wait_event_type, wait_event, query
FROM pg_stat_activity WHERE wait_event IS NOT NULL;

-- Veritabanı boyutları
SELECT datname, pg_size_pretty(pg_database_size(datname))
FROM pg_database ORDER BY pg_database_size(datname) DESC;

-- Replikasyon durumu (Primary'de)
SELECT client_addr, state, pg_size_pretty(sent_lsn-replay_lsn) AS lag, sync_state
FROM pg_stat_replication;

-- Recovery durumu (Replica'da)
SELECT pg_is_in_recovery(),
       now() - pg_last_xact_replay_timestamp() AS replication_delay;
```

### 6.4 Parametre Değişikliği (Patroni Üzerinden)

Patroni kümesinde `postgresql.conf` doğrudan düzenlenmez - her değişiklik DCS üzerinden yapılır:

```bash
pt-config-edit                       # Düzenle
pt-list                              # Bekleyen yeniden başlatma (Pending restart) var mı?
patronictl -c /etc/patroni/patroni.yml reload pg-cluster      # Yeniden yükleme yeterli
patronictl -c /etc/patroni/patroni.yml restart pg-cluster --scheduled now  # Yeniden başlatma
```

> **UYARI:** `patronictl restart pg-cluster` - kümedeki PostgreSQL örneklerini yeniden başlatır; açık bağlantılar kopar, lider yeniden başlarken yazma kesilir (süresi bu belgede ölçülmedi). Canlı sistemde onaysız çalıştırmayın; sıra için bölüm 7.6'ya bakın.

```bash
# Hangi parametreler yeniden başlatma, hangisi yeniden yükleme gerektiriyor?
sudo -u postgres psql -c "
SELECT name, context FROM pg_settings
WHERE context = 'postmaster'    -- restart gerekir
ORDER BY name;" | head -20
```

> **Kalıcı/toplu değişiklik için:** `pt-config-edit` ile elle yapılan değişiklik
> `vars.yml`'e YANSIMAZ - bir sonraki kurulum çalıştırmasında fark (drift) oluşur. Asıl bilgi
> kaynağı `inventory/group_vars/all/vars.yml`'dir; değişikliği orada yapıp
> `10-dcs-guncelle.yml` ile çalışan kümeye uygulayın (bkz. bölüm 17.5).

### 6.5 pg_hba.conf Yönetimi

`pg_hba.conf` Patroni DCS üzerinden yönetilir - dosya doğrudan düzenlenmez.

```bash
# Mevcut hba yapılandırmasını gör
patronictl -c /etc/patroni/patroni.yml show-config | grep -A 30 pg_hba

# pg_hba değişikliği - DCS üzerinden
pt-config-edit
```

```yaml
# edit-config içinde pg_hba örneği:
bootstrap:
  dcs:
    postgresql:
      pg_hba:
        - local  all          postgres                     peer
        - local  all          all                          scram-sha-256
        - host   all          all         127.0.0.1/32     scram-sha-256
        - host   replication  replicator  10.20.0.0/24  scram-sha-256
        - host   all          appuser     10.10.0.0/23   scram-sha-256
        # !! "host all all 0.0.0.0/0 trust" OLMAMALI - güvenlik açığı
```

```bash
# pg_hba için yeniden yükleme yeterli (yeniden başlatma gerekmez)
patronictl -c /etc/patroni/patroni.yml reload pg-cluster

# Değişikliğin uygulandığını doğrula
sudo -u postgres psql -c "SELECT * FROM pg_hba_file_rules;" | head -20
```

### 6.6 Kullanıcı Yönetimi

```sql
-- Uygulama kullanıcısı oluştur
CREATE USER appuser WITH PASSWORD 'GuvenliParola123!'
  NOSUPERUSER NOCREATEDB NOCREATEROLE CONNECTION LIMIT 100;

-- Salt okunur rol oluştur ve ata
CREATE ROLE readonly;
GRANT CONNECT ON DATABASE mydb TO readonly;
GRANT USAGE ON SCHEMA public TO readonly;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO readonly;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT ON TABLES TO readonly;
GRANT readonly TO appuser;

-- Replikasyon kullanıcısı (Patroni otomatik oluşturur ama elle de yapılabilir)
CREATE USER replicator WITH REPLICATION PASSWORD 'ReplicatorParola!';

-- Parola değiştir (scram-sha-256 zorla)
ALTER USER appuser PASSWORD 'YeniGuvenliParola!';

-- Kullanıcıları listele
\du
SELECT rolname, rolsuper, rolcreatedb, rolcreaterole, rolvaliduntil, rolconnlimit
FROM pg_roles WHERE rolcanlogin ORDER BY rolname;
-- (pg_user görünümünde usecreaterole/connlimit kolonları YOKTUR)

-- Kullanıcı başına açık bağlantı sayısı
SELECT u.usename, u.valuntil, COALESCE(s.baglanti, 0) AS baglanti
FROM pg_user u
LEFT JOIN (SELECT usename, count(*) AS baglanti
           FROM pg_stat_activity GROUP BY usename) s USING (usename);

-- Kullanıcı sil (önce bağlantıları kapat)
SELECT pg_terminate_backend(pid)
FROM pg_stat_activity WHERE usename = 'eski_kullanici';
DROP USER eski_kullanici;
```

> **UYARI:** `pg_terminate_backend()` / `DROP USER` - kullanıcının açık bağlantılarını ve süren işlemlerini keser; `DROP USER` geri alınamaz. Canlı sistemde onaysız çalıştırmayın.

### 6.7 Veritabanı Yönetimi

```sql
-- Veritabanı oluştur
CREATE DATABASE mydb
  OWNER appuser
  ENCODING 'UTF8'
  LC_COLLATE 'en_US.UTF-8'
  LC_CTYPE   'en_US.UTF-8'
  TEMPLATE template0;

-- Yetki ver
GRANT ALL PRIVILEGES ON DATABASE mydb TO appuser;

-- Şema oluştur
\c mydb
CREATE SCHEMA IF NOT EXISTS app AUTHORIZATION appuser;

-- Veritabanı bağlantısını kısıtla (bakım modu)
UPDATE pg_database SET datallowconn = false WHERE datname = 'mydb';

-- Mevcut bağlantıları kapat
SELECT pg_terminate_backend(pid)
FROM pg_stat_activity
WHERE datname = 'mydb' AND pid <> pg_backend_pid();

-- Veritabanı sil
DROP DATABASE mydb;

-- Yeniden adlandır
ALTER DATABASE oldname RENAME TO newname;

-- Bağlantı limiti
ALTER DATABASE mydb CONNECTION LIMIT 50;

-- Tablo boyutları (en büyük 10)
SELECT schemaname, tablename,
       pg_size_pretty(pg_total_relation_size(schemaname||'.'||tablename)) AS total_size,
       pg_size_pretty(pg_relation_size(schemaname||'.'||tablename)) AS table_size,
       pg_size_pretty(pg_indexes_size(schemaname||'.'||tablename)) AS index_size
FROM pg_tables
WHERE schemaname NOT IN ('pg_catalog','information_schema')
ORDER BY pg_total_relation_size(schemaname||'.'||tablename) DESC
LIMIT 10;
```

> **UYARI:** `DROP DATABASE` - veritabanını geri dönüşsüz siler (veri kaybı). `UPDATE pg_database SET datallowconn = false` ve `pg_terminate_backend()` - veritabanına yeni bağlantıları engeller, açık bağlantıları ve süren işlemleri keser (uygulama kesintisi). Canlı sistemde onaysız çalıştırmayın.

### 6.8 VACUUM ve ANALYZE

```sql
-- Autovacuum durumunu izle
SELECT schemaname, relname,
       n_dead_tup, n_live_tup,
       round(n_dead_tup::numeric/(n_live_tup+n_dead_tup+1)*100,1) AS dead_pct,
       last_autovacuum, last_autoanalyze
FROM pg_stat_user_tables
ORDER BY n_dead_tup DESC
LIMIT 20;

-- Manuel vacuum (tablo kilitlemez)
VACUUM VERBOSE ANALYZE public.my_table;

-- FULL vacuum (exclusive lock alır - dikkatli)
VACUUM FULL public.my_table;

-- Uzun sorguları listele (VACUUM engelleniyor mu?)
SELECT pid, now() - query_start AS duration, query, state
FROM pg_stat_activity
WHERE state != 'idle'
ORDER BY duration DESC LIMIT 10;
```

```bash
# Autovacuum etkin mi?
sudo -u postgres psql -c "SHOW autovacuum;"

# Autovacuum iş yükü
sudo -u postgres psql -c "
SELECT pid, datname, usename, application_name, state, query
FROM pg_stat_activity
WHERE application_name LIKE '%autovacuum%';" 
```

### 6.9 Uzun Sorguları Sonlandırma

```sql
-- 10 dakikadan uzun çalışan sorgular
SELECT pid, usename, now() - query_start AS duration, query, state, client_addr
FROM pg_stat_activity
WHERE now() - query_start > interval '10 minutes'
  AND state != 'idle'
ORDER BY duration DESC;

-- Sorguyu iptal et (SIGINT - sadece sorguyu durdurur, bağlantı kalır)
SELECT pg_cancel_backend(12345);

-- Bağlantıyı tamamen kapat (SIGTERM)
SELECT pg_terminate_backend(12345);

-- Idle bağlantıları temizle (1 saatten uzun boşta olanlar)
SELECT pg_terminate_backend(pid)
FROM pg_stat_activity
WHERE state = 'idle'
  AND now() - state_change > interval '1 hour';
```

> **UYARI:** `pg_cancel_backend()` / `pg_terminate_backend()` - süren sorguyu iptal eder / bağlantıyı keser (işlem geri alınır); toplu `idle` temizliği bağlantı havuzlarının bağlantılarını da kapatır, uygulamaya etkisi ölçülmedi. Canlı sistemde onaysız çalıştırmayın.

---

## 7. Patroni Yönetimi

### 7.1 Temel patronictl Komutları

```bash
# Takma ad ile (tüm patronictl komutları)
pt-list                              # Küme durumu
pt-config-show                            # DCS yapılandırması
pt-config-edit                       # Yapılandırma düzenle
pt-history                           # Geçmiş switchover/failover
patronictl -c /etc/patroni/patroni.yml list --member patroni01.example.com
```

### 7.2 Planlı Switchover

```bash
pt-list                              # Mevcut durumu kontrol et
pt-switchover                        # Etkileşimli

# Belirli düğüme
patronictl -c /etc/patroni/patroni.yml switchover pg-cluster \
  --primary patroni01.example.com --candidate patroni02.example.com --force

pt-list                              # Doğrula
```

**Switchover süreci:**
1. Lidere `pg_ctl stop -m fast` gönderilir ve temiz kapanış (clean shutdown) yapılır
2. Aday replika lider seçilir, yeni zaman çizgisi (timeline) başlar
3. Eski lider replika olarak klonlanır

> **UYARI:** `patronictl switchover` / `pt-switchover` - lider durdurulur; yeni lider seçilene kadar yazma kesilir ve liderdeki açık bağlantılar kopar (süresi bu belgede ölçülmedi). Canlı sistemde onaysız çalıştırmayın.

### 7.3 Acil Failover

```bash
pt-list
pt-failover   # Patroni en uygun adayı seçer

# Belirli düğüme
patronictl -c /etc/patroni/patroni.yml failover pg-cluster \
  --primary patroni01.example.com --candidate patroni03.example.com
pt-list && pt-history
```

> **UYARI:** `patronictl failover` / `pt-failover` - lideri zorla değiştirir; yazma kesilir, bağlantılar kopar ve eşzamansız replikasyonda adaya henüz ulaşmamış işlemler kaybolabilir (etkisi ölçülmedi). Canlı sistemde onaysız çalıştırmayın.

### 7.4 Maintenance Modu

```bash
pt-pause             # Otomatik failover'ı durdur
pt-list              # "paused" görünmeli
# Bakım işlemi...
pt-resume            # Devam et
```

**Uyarı:** `pause` kipinde lider çökse bile failover olmaz. Bu süreyi kısa tutun.

### 7.5 Replica Yeniden Klonlama

```bash
pt-list

# separate_wal: true ise WAL dizinini temizle
ssh patroni02 "rm -rf /var/lib/pgwal/*"

# Yeniden kur (reinit)
pt-reinit patroni02.example.com

# İlerlemeyi izle
ssh patroni02 "journalctl -u patroni -f"
pt-list
```

> **UYARI:** `rm -rf /var/lib/pgwal/*` + `pt-reinit` (`patronictl reinit`) - hedef üyenin WAL ve veri dizinini SİLER, üye liderden baştan klonlanır; yanlış düğümde (lider) çalıştırılırsa veri kaybı olur. Klonlama liderde okuma IO'su ve ağ yükü üretir; etkisi ölçülmedi. Canlı sistemde onaysız çalıştırmayın.

### 7.6 Rolling Restart

```bash
pt-pause

# Replikalardan başla
patronictl -c /etc/patroni/patroni.yml restart pg-cluster patroni03.example.com
patronictl -c /etc/patroni/patroni.yml restart pg-cluster patroni02.example.com

# Switchover, sonra eski lideri yeniden başlat
pt-switchover
patronictl -c /etc/patroni/patroni.yml restart pg-cluster patroni01.example.com

pt-resume
pt-list
```

> **UYARI:** `patronictl restart` / `pt-switchover` (sıralı yeniden başlatma) - her üyede PostgreSQL yeniden başlar, o üyedeki bağlantılar kopar; switchover sırasında yazma kesilir. `pt-pause` süresince otomatik failover yoktur (bölüm 7.4). Etkisi (süre) bu belgede ölçülmedi. Canlı sistemde onaysız çalıştırmayın.

**SIRALAMA KURALI - controldata'ya bağlı bir parametre DÜŞÜRÜLÜRKEN ÖNCE lider:**

"Replikalardan başla, lider en son" kuralının bir İSTİSNASI vardır. Şu beş
parametre WAL/controldata üzerinden replikalara taşınır (kaynak: Patroni
`postgresql/config.py effective_configuration`):

```
max_connections, max_prepared_transactions, max_locks_per_transaction,
max_worker_processes, max_wal_senders
```

Bu parametrelerden biri **DÜŞÜRÜLÜYORSA** (örn. `max_connections` 230'dan 200'e):
- Replikadaki controldata değeri DCS değerinden büyük kaldığı sürece Patroni
  replikayı ESKİ (yüksek) değerle çalıştırır ve `Pending restart` bayrağını koyar.
- Bu bayrak, **lider yeni (düşük) değerle yeniden başlatılıp WAL'daki
  `XLOG_PARAMETER_CHANGE` kaydı replikaya ulaşmadan** replikayı yeniden başlatmakla
  TEMİZLENEMEZ. Replikayı önce yeniden başlatırsanız bayrak geri gelir -
  replika tekrar tekrar yeniden başlar ve işlem zaman aşımına uğrar (bölüm 18.14).
- Doğru sıra: **ÖNCE lider**, replikalar sonra. Artışta ve diğer tüm
  parametrelerde olağan sıra geçerlidir: replikalar önce, lider en son.

Otomasyonda bu kuralı ortak betik uygular
(`roles/patroni/files/patroni-rolling-restart.py` - hem `08-backup.yml` hem
`10-dcs-guncelle.yml` kullanır): düşüş algılarsa önce lider sırasına geçer,
**üye başına en çok 2 yeniden başlatma** yapar (sonsuz döngüyü önler), her yeniden başlatma
sonrası tüm üyeler running/streaming olana ve bayrak temizlenene kadar bekler,
başarısız olursa sıfırdan farklı çıkış koduyla sonlanır. Elle yeniden başlatırken de aynı
kurala uyun:

```bash
# Yeniden başlatma bekleyen (Pending restart) üyeleri gör
pt-list                                   # "Pending restart" sütunu

# Elle toplu yeniden başlatma: düşüş YOKSA bu yeterli (Patroni sırayı kendisi yönetmez -
# üyeleri yukarıdaki kurala göre tek tek vermek daha güvenlidir)
patronictl -c /etc/patroni/patroni.yml restart pg-cluster --pending --force
```

> **UYARI:** `patronictl restart pg-cluster --pending --force` - bayraklı TÜM üyeleri onay sormadan yeniden başlatır (lider dahil: yazma kesintisi, bağlantı kopması); etkisi ölçülmedi. Canlı sistemde onaysız çalıştırmayın.

### 7.7 Patroni REST API

```bash
# Düğüm durumu ve rolü (tam JSON)
curl -s --cacert /etc/patroni/tls/ca.crt https://10.10.0.44:8008/patroni | python3 -m json.tool

# Kısa rol kontrolü
curl -s --cacert /etc/patroni/tls/ca.crt https://10.10.0.44:8008/patroni | grep -o '"role": "[^"]*"'
curl -s --cacert /etc/patroni/tls/ca.crt https://10.10.0.45:8008/patroni | grep -o '"role": "[^"]*"'
curl -s --cacert /etc/patroni/tls/ca.crt https://10.10.0.46:8008/patroni | grep -o '"role": "[^"]*"'

# HTTP durum kodu denetimi (tüm sağlıklı düğümler 200 döndürür)
curl -o /dev/null -w "%{http_code}\n" --cacert /etc/patroni/tls/ca.crt https://10.10.0.44:8008/patroni

# Tüm düğümler (takma ad ile benzer işlev)
infra-diagnose
```

### 7.8 TTL ve Timeout Ayarları

```bash
pt-config-edit
```

```yaml
bootstrap:
  dcs:
    ttl: 20               # Lider kilidinin geçerlilik süresi (sn)
    loop_wait: 5          # Patroni kontrol döngüsü
    retry_timeout: 5      # etcd işlemi zaman aşımı
    maximum_lag_on_failover: 1048576  # Failover'da izin verilen en büyük gecikme (1MB)
    synchronous_mode: quorum          # quorum = çoğunluk onaylı senkron replikasyon
```

**Önerilen değerler:**
- Proje varsayılanı (`ttl: 20`, `loop_wait: 5`, `retry_timeout: 5`) tek ağ katmanındaki (LAN, < 1 ms) küme içindir ve **değiştirilmez** (gerekçe: bölüm 18.17).
- Düğümleri WAN üzerinden (> 10 ms) ayrılmış bir yerleşim bu projede sınanmamıştır; bu değerlerin o ortamdaki etkisi ölçülmedi.

### 7.9 Watchdog

```bash
lsmod | grep softdog           # Modül yüklü mü?
ls -la /dev/watchdog           # Aygıt var mı?
grep -i watchdog /etc/patroni/patroni.yml  # Patroni kullanıyor mu?
```

> **Kapsam uyarısı:** Patroni watchdog'u (softdog) yalnızca **liderde**
> kurulur; liderlikten düşme ya da lider kilidinin bırakılması anında devreden çıkarılır - amacı
> split-brain önlemektir, düğüm kurtarmak DEĞİLDİR. Replika ya da liderlikten
> düşmüş bir düğüm bu mekanizmayla asla yeniden başlatılmaz.

### 7.9a Gözcü kipleri ve "tam koruma" katmanları

#### Gözcü ne yapar?

Gözcü (watchdog), **yalnız liderde** açılır. Patroni lider olduğunda
`/dev/watchdog` aygıtını açar ve döngüsünün her turunda "besler". Patroni
döngüsü herhangi bir nedenle durursa (sürecin takılması, saat sıçraması, I/O
kilidi, bellek baskısı) gözcü beslenmez ve **`ttl - safety_margin` = 15 sn**
sonra makineyi **yeniden başlatır**.

> **Saat sıçraması eşiği yaklaşık 10 sn'dir, 15 değil.** Patroni döngüsünün uykusunu
> sistem saatiyle (wall clock) hesaplar. Liderde saat X saniye **geri** sıçrarsa iki besleme arası
> yaklaşık `loop_wait (5) + X + döngü süresi` olur. Bu yüzden yaklaşık 10 sn'yi aşan geri sıçrama liderin
> yeniden başlatılmasına yol açar. İleri sıçrama uykuyu kısaltır; gözcüyü tetiklemesi beklenmez (liderde ölçülmedi). Liderde tatbikat yapılmamıştır;
> laboratuvar tatbikatı replikada yapılmıştır.

Bunun amacı tek cümleyle: **yeni lider devralmadan önce eski liderin
kesinlikle ölmüş olmasını garantilemek.** Aksi halde iki düğüm birden
"ben liderim" diyerek yazabilir - split-brain - ve veri iki ayrı kola ayrılır.
Bu, düzeltilmesi en zor ve en maliyetli arıza türüdür.

#### Üç kip

| Kip | Aygıt açılabiliyorsa | Aygıt AÇILAMAZSA | Sonuç |
|---|---|---|---|
| `off` | kullanılmaz | - | Koruma yok. **Önerilmez.** |
| `automatic` | kullanılır | Patroni uyarı yazar ve **yine lider olur** | Koruma **sessizce kaybolabilir**; kimse fark etmez |
| **`required`** | kullanılır | Düğüm **lider olmayı reddeder** | Koruma **garantili**; bedeli aşağıda |

**`required`'ın bedeli:** üç düğümde de aygıt açılamazsa küme **lidersiz**
kalır. Lidersiz küme sağlıklı değildir:

- HAProxy `pg_primary` arka ucunda **UP sunucu kalmaz**; bu yüzden VIP üzerinden
  gelen **yazma bağlantıları yanıtsız** kalır.
- Replikalar `pg_replicas` arka ucunda UP kalır; böylece **salt okunur** sorgular
  çalışmaya devam eder (`transaction_read_only=on`; yazma denemesi
  `ERROR: cannot execute ... in a read-only transaction` verir).
- Yeni WAL üretilmediği için replikasyon olduğu yerde durur.

Bu yüzden `required` kipinin ön koşulu, aygıtın **her düğümde** bulunduğunun
kurulum ÖNCESİNDE doğrulanmasıdır: `00-preflight.yml` içindeki **GÖZCÜ-01**
ön denetimi tam olarak bunu yapar (aygıtı **açmadan** - açmak sayacı başlatır).

> **Proje varsayılanı: `patroni_watchdog_mode: required`.**
> Yazılım gözcüsü (softdog) her düğümde kalıcıdır
> (`/etc/modules-load.d/softdog.conf`), dolayısıyla lidersiz kalma riski
> yapılandırma hatasına indirgenmiştir ve o da preflight ön denetimiyle
> yakalanır.

#### "Tam koruma" ne demek - üç katman

`required` tek başına "tam koruma" değildir; koruma katmanlıdır:

| Katman | Neyi yakalar | Neyi YAKALAMAZ | Örnek yapılandırmada |
|---|---|---|---|
| **1. Yazılım gözcüsü (softdog)** | Patroni süreci takılır/ölür, döngü durur, saat sıçraması | Çekirdeğin tümüyle kilitlenmesi, VM'in hipervizörde donması (zamanlayıcı da durur) | **Etkin** (`patroni_watchdog_mode: required`) |
| **2. Donanım gözcüsü** (iTCO / iLO / IPMI / sanal `i6300esb` / VMware vWDT) | Çekirdek kilitlenmesi, VM donması - işletim sisteminden **bağımsız** sayaç | Fiziksel güç/ağ arızası (orada zaten düğüm gitmiştir) | **Yok** (`self_fencing_hw_watchdog_enabled: false`) |
| **3. Panik sysctl'leri** (`vm.panic_on_oom`, `hung_task_panic`, `softlockup_panic`, `kernel.panic=10`) | Yarı ölü düğüm: global OOM, takılmış görev (hung task), softlockup | Çekirdeğin hiç yanıt vermediği durum | **Etkin** (`1/1/1/10`) |

**Tam koruma**, 1+2+3 katmanlarının birlikte etkin olmasıdır. Donanım
gözcüsü satın alma gerektirmez:

- **Fiziksel sunucu:** `iTCO_wdt` çipsette zaten vardır; yalnızca
  `self_fencing_hw_watchdog_enabled: true` yeterlidir.
- **KVM/QEMU:** VM tanımına sanal gözcü aygıtı eklenir
  (`-device i6300esb` + `watchdog-action=reset`).
- **VMware:** vWDT aygıtı etkinleştirilir.

> **Sıralama önemlidir:** önce aygıt garanti altına alınır, sonra
> `required`'a geçilir. Tersi, aygıt açılamadığında kümeyi lidersiz
> bırakır. (Bu projede softdog garantili olduğu için `required`
> varsayılandır; donanım katmanı örnek envanterde kapalıdır ve platforma
> göre ayrıca etkinleştirilir - bölüm 7.9c.)

#### DCS mi, üye canlılığı mı? - İKİSİ BİRDEN

Sık sorulan soru: Patroni 4'te lider kararı DCS'e mi yoksa üye canlılığına
mı dayanır, birini mi seçmeliyiz?

**Seçim yapılmaz - ikisi aynı anda, farklı rollerde çalışır:**

| | Normal işleyiş | DCS erişimi KESİLDİĞİNDE |
|---|---|---|
| **DCS (etcd)** | **Birincil** mekanizma: lider kilidi burada tutulur ve `ttl` boyunca yenilenir | Erişilemez |
| **Üye canlılığı** (`failsafe_mode`) | Kullanılmaz | **Yedek mekanizma**: lider, bilinen **TÜM** üyelere REST `/failsafe` uç noktasından ulaşabiliyorsa liderliği sürdürür |

Yani `failsafe_mode`, DCS'in yerine geçen alternatif bir karar mekanizması
**değildir**; yalnız DCS kaybında devreye giren bir güvenlik önlemidir.

- **Kapalıyken (varsayılan):** etcd çoğunluğu
  kaybedilirse lider kilidini yenileyemez ve kendini **salt okunura
  düşürür**; küme lidersiz kalır, yazma durur. Bu davranış bilinçlidir:
  DCS'siz split-brain riski alınmaz.
- **Açıkken:** lider, üyelerin **hepsinden** yanıt alabildiği sürece
  yazmaya devam eder. Tek bir üye bile yanıt vermezse yine liderlikten düşer -
  yani kural temkinlidir.

**Ne zaman açılır?** etcd bakımı/ağ dalgalanmasında yazma kesintisi kabul
edilemiyorsa. Bedeli: karar, DCS yerine üye canlılığına dayandığı için ağ
bölünmesi senaryolarında güvenlik payı daralır. Bu ayrı bir karardır;
bir test ortamında etcd çoğunluğu bilerek bozularak iki davranış da
ölçülmeden açılmamalıdır.

### 7.9b Node Self-Fencing (yarı ölü node self-reboot)

Geçmişte yaşanan bir olayda global OOM'a giren lider, liderlikten düştükten sonra
watchdog'suz kaldı ve elle yeniden başlatılana dek yaklaşık 10,5 saat yarı ölü durumda takılı
kaldı. `self_fencing` rolü (01-patroni.yml Play 2d + 02-haproxy.yml
Play 3c - HAProxy'de yarı ölü düğümün VIP'i elinde tutmasını önler)
iki bağımsız koruma kurar:

1. **PID1 donanım watchdog'u** - iTCO, udev ile kimliğe (identity) göre eşlenen
   `/dev/watchdog-hw`; PID1 60 sn besleyemezse donanım sunucuyu sıfırlar.
2. **Panic sysctl'leri** - global OOM / hung-task (300 sn) / softlockup
   durumunda çekirdek panic verir ve 10 sn sonra sunucu kendiliğinden yeniden başlar
   (`/etc/sysctl.d/92-self-fencing.conf`).

```bash
# Durum kontrolü
systemctl show -p RuntimeWatchdogUSec -p RebootWatchdogUSec   # 1min / 10min
readlink -f /dev/watchdog-hw    # iTCO cihazı (patroni: watchdog1, haproxy: watchdog0)
cat /sys/class/watchdog/$(basename $(readlink -f /dev/watchdog-hw))/state   # active
sysctl vm.panic_on_oom kernel.panic kernel.hung_task_panic \
       kernel.hung_task_timeout_secs kernel.softlockup_panic   # 1 10 1 300 1

# Saha testi (REPLİKADA yapın, liderde failover tetikler):
# bellek tüketen bir yükle global OOM'a sokun; düğüm yaklaşık 10 sn içinde
# panic verip yeniden başlamalı ve Patroni'ye replika olarak geri katılmalı.
```

> Performans/dayanıklılık testlerinde bilerek oluşturulan OOM, düğümün yeniden başlamasına
> dönüşür (`vm.panic_on_oom=1`) - test planlarken bunu hesaba katın.
> Geçici kapatma: `sysctl -w vm.panic_on_oom=0` (kalıcı değildir;
> bir sonraki `self_fencing` çalıştırması ya da açılış geri getirir).

> **UYARI:** OOM saha testi (bellek tüketen yük) - düğümü bilerek global OOM'a sokar: düğüm panic verip yeniden başlar, liderde failover tetikler. `sysctl -w vm.panic_on_oom=0` - global OOM'da self-fencing'i kapatır (yarı ölü düğüm riski geri gelir). Canlı sistemde onaysız çalıştırmayın.

### 7.9c Self-Fencing Platform Uyumluluk Matrisi

Rolün iki katmanı platformdan farklı etkilenir:

- **Panic sysctl katmanı** (bölüm 7.9b'deki OOM olayı sınıfını çözen katman) tamamen
  çekirdek içindedir - **her platformda değişiklik gerektirmeden çalışır**.
- **PID1 donanım watchdog katmanı** platformun sunduğu watchdog
  cihazına bağlıdır. `self_fencing_hw_watchdog_enabled: false` ile bu
  katman tek başına kapatılabilir (ek dosya ve udev kuralı kaldırılır,
  sysctl katmanı kurulmaya devam eder - rol, ayar açılınca da kapatılınca da hedef durumu sağlar).

| Platform | Donanım watchdog | Yapılacak |
|---|---|---|
| KVM/QEMU Q35 | `iTCO_wdt` (emüle) | Varsayılan - değişiklik yok |
| VMware vSphere 7.0+ (VM HW v17+) | vWDT, `wdat_wdt` sürücüsüyle | VM'e vWDT ekle + kimlik (identity) ayarı (aşağıda) |
| VMware vSphere <7 / vWDT yok | YOK | `self_fencing_hw_watchdog_enabled: false` + vSphere HA VM Monitoring |
| Fiziksel Intel (chipset TCO) | gerçek `iTCO_wdt` | Genelde değişiklik yok; BIOS'ta WDT etkin olmalı |
| Fiziksel HPE (iLO) | `hpwdt` | Modül + kimlik (identity) ayarı; iLO ASR çakışması (aşağıda) |
| Fiziksel, yalnız BMC/IPMI | `ipmi_watchdog` (sysfs'te GÖRÜNMEZ) | Strateji A/B (aşağıda) - kimlik (identity) yöntemi uygulanamaz |

Her platform değişiminde **hedef sistemde doğrulama zorunludur**: kimlik (identity) dizeleri
sürücü sürümüne göre değişebilir, kurulum günü hedef sistemde teyit edilir -

```bash
grep . /sys/class/watchdog/*/identity     # mevcut cihazlar + kimlikleri
```

ve **OOM saha testi yeni platformda tekrarlanır** (systemd-run ile
system slice içinde, çalışma anında `overcommit=1` ile, REPLİKA/BACKUP düğümde).

#### VMware vSphere 7.0+ - vWDT (Virtual Watchdog Timer)

vSphere 7.0'ın sanal watchdog cihazı WDAT/WDRT ACPI belirtimini
uygular; RHEL 9'daki `wdat_wdt` sürücüsüyle watchdog-core üzerinden
görünür (çekirdek 4.9 ve üstü). Adımlar:

1. VM kapalıyken **donanım sürümünü en az 17**'ye yükseltin.
2. Edit Settings menüsünde Add New Device ile **Watchdog Timer** ekleyin. Başlatma
   seçeneğinde **"Start with Guest OS"** seçin. **UYARI:** "Start with
   BIOS/EFI" seçilirse watchdog konuk işletim sistemi açılmadan çalışmaya başlar -
   systemd devralamadan beslenmezse VM açılış döngüsünde sıfırlanır.
3. Açılıştan sonra hedef sistemde doğrulama: `grep . /sys/class/watchdog/*/identity`
   çıktısında `wdat_wdt` beklenir (sürücü ACPI'den otomatik yüklenir; yüklenmezse
   `/etc/modules-load.d/wdat_wdt.conf`).
4. Envanterde değerin değiştirilmesi (`inventory/group_vars/all/vars.yml` veya ortam
   dosyası):
   ```yaml
   self_fencing_hw_identity: wdat_wdt
   ```
5. Playbook'ları çalıştırın (`--tags self_fencing`) - roldeki doğrulama (assert) cihazı
   ve `state=active` durumunu doğrular; ardından OOM saha testi.
6. Ek katman olarak **vSphere HA altındaki VM Monitoring**'i açın (VMware Tools
   heartbeat + I/O etkinliği kesilince ESXi VM'i sıfırlar - PID1
   katmanının hipervizör tarafındaki tamamlayıcısı).

#### VMware vSphere <7 - vWDT yok

Konuk işletim sistemi içinden donanım watchdog'u kurulamaz (VMware iTCO/i6300esb emüle
etmez). Yapılacaklar:

```yaml
self_fencing_hw_watchdog_enabled: false   # yalnızca panic sysctl katmanı
```

- OOM / hung-task / softlockup olayları panic sysctl'leriyle yine
  yakalanır (bölüm 7.9b'de anlatılan olay bu sınıftaydı).
- **Tam donma** durumunun (çekirdeğin bile çalışamadığı durum) giderilmesi hipervizöre
  bırakılır: vSphere HA altında **VM Monitoring** (Tools heartbeat) açılmalıdır.
- Patroni'nin softdog'u (liderin yalıtılması, fencing) etkilenmez - yazılımsaldır.

#### Fiziksel HPE - iLO watchdog (`hpwdt`)

`hpwdt` watchdog-core çatısını kullanır; bu yüzden sysfs'te görünür, kimlik (identity)
yöntemi çalışır:

1. `modprobe hpwdt` + kalıcılık: `/etc/modules-load.d/hpwdt.conf`.
2. Kimlik (identity) dizesini HEDEF SİSTEMDE okuyun (sürüme göre değişir):
   `grep . /sys/class/watchdog/*/identity` ile çıkan dizeyi aynen
   `self_fencing_hw_identity` değerine yazın.
3. **iLO ASR çakışması:** iLO'nun kendi Automatic Server Recovery
   zamanlayıcısı da sunucuyu sıfırlar. İkisi birden açıksa zaman aşımı
   sıralaması bilinçli seçilmeli (ör. ASR 10 dk > RuntimeWatchdogSec
   60 sn) ya da yalnızca biri kullanılmalı - aynı arızada iki bağımsız
   sıfırlama kararı çakışmasın.
4. kdump kullanılıyorsa `hpwdt` pretimeout/NMI parametreleri
   (`allow_kdump`) ayrıca değerlendirilir.

#### Fiziksel, yalnız BMC/IPMI - `ipmi_watchdog`

**Kritik sınır:** `ipmi_watchdog` watchdog-core çatısını KULLANMAZ
(eski tip misc sürücü): `/sys/class/watchdog`'da görünmez, kimliğe (identity) dayalı
udev eşlemesi uygulanamaz ve yalnızca `/dev/watchdog` (10,130) sunar -
bu yüzden **softdog ile aynı cihaz numarası için çakışır**: softdog
yüklüyse `ipmi_watchdog` kayıt olamaz (ve tersi).

- **Strateji A - Patroni düğümleri (önerilen):** softdog yerine
  `ipmi_watchdog` kullanın; Patroni'nin `/dev/watchdog`'u gerçek
  donanıma bağlanır ve liderin yalıtılması (fencing) softdog'a göre GÜÇLENİR (çekirdek
  tamamen donsa bile BMC sıfırlar):
  1. `roles/common`'daki softdog görevlerini bu ortamda atlayın ya da koşula bağlayın
     (softdog yüklüyse önce kaldırılmalı: `modprobe -r softdog`).
  2. `/etc/modprobe.d/ipmi_watchdog.conf`:
     `options ipmi_watchdog timeout=45 action=reset start_now=0 nowayout=0`
     (timeout, Patroni ttl'siyle uyumlu) + `/etc/modules-load.d/` kalıcılığı.
  3. udev sahiplik kuralı `KERNEL=="watchdog"` deseniyle zaten postgres'e
     izin verir (60-watchdog-postgres.rules) - değişiklik gerekmez.
  4. PID1 katmanı: `self_fencing_hw_watchdog_enabled: false` (cihaz
     yalnız bir kez açılabilir ve onu Patroni kullanıyor; panic sysctl katmanı kalır).
- **Strateji B - Patroni'siz düğümler (yük dengeleyici):** `/dev/watchdog` boştur;
  PID1'e doğrudan verilebilir:
  ```yaml
  self_fencing_hw_device_path: /dev/watchdog   # kimlik (identity) kipi atlanır
  ```
  (Bu kipte rol sysfs `state` doğrulamasını atlar - yalnızca PID1
  RuntimeWatchdogUSec kontrolü yapılır.)
- Her iki stratejide de BMC tarafında watchdog eylemi `Hard Reset`
  olarak doğrulanmalı: `ipmitool mc watchdog get`.
- **Bu stratejiler TEST EDİLMEMİŞTİR** (proje yalnız sanal laboratuvar
  ortamında doğrulanmıştır) - ilk fiziksel kurulumda OOM saha testi + tam donma testi
  (`echo c > /proc/sysrq-trigger`, konsoldan) zorunludur.

> **UYARI:** `echo c > /proc/sysrq-trigger` - çekirdeği ANINDA çökertir (düğüm kapanır/yeniden başlar; liderde failover). `modprobe -r softdog` ve gözcü modülü değişiklikleri - çalışan Patroni düğümündeki etkisi ölçülmedi/bilinmiyor. Canlı sistemde onaysız çalıştırmayın.

---

## 8. etcd Yönetimi

### 8.1 Sağlık Kontrolü

```bash
etcd-health    # Tüm üyelerin sağlık durumu (takma ad)
etcd-members   # Üye listesi ve lider bilgisi

# Elle:
etcdctl \
  --endpoints="$ETCD_ENDPOINTS" \
  endpoint status --write-out=table
```

### 8.2 Patroni Anahtarlarını İnceleme

```bash
etcd-leader-key    # Takma ad

# Elle:
etcdctl \
  --endpoints="$ETCD_ENDPOINTS" \
  get /service/pg-cluster/leader

etcdctl \
  --endpoints="$ETCD_ENDPOINTS" \
  get /service/pg-cluster/ --prefix --keys-only
```

### 8.3 Snapshot Yedekleme

```bash
etcd-snapshot    # Takma ad (elle alınan anlık görüntü)

# Elle:
etcdctl \
  --endpoints="$ETCD_ENDPOINTS" \
  snapshot save /backup/etcd-$(date +%F-%H%M).db

# Doğrulama
etcdutl snapshot status /backup/etcd-<tarih>.db --write-out=table   # (etcdctl 3.6+: "snapshot info" yok - `etcdutl` kullanılır)

# Otomatik cron durumunu gör
crontab -u etcd -l
```

### 8.4 Compaction ve Defrag

```bash
# Revizyon al
LATEST_REV=$(etcdctl \
  --endpoints="$ETCD_ENDPOINTS" \
  endpoint status --write-out=json | \
  python3 -c "import sys,json; print(json.load(sys.stdin)[0]['Status']['header']['revision'])")

# Sıkıştırma (compaction)
etcdctl \
  --endpoints="$ETCD_ENDPOINTS" \
  compact $LATEST_REV

# Defrag (her üye için ayrı)
for ep in https://10.20.0.54:2379 https://10.20.0.55:2379 https://10.20.0.56:2379; do
  echo "Defrag: $ep"
  etcdctl --endpoints=$ep defrag
done
```

**Not:** etcd veritabanı 100MB'ı aştığında ayda bir defrag yapın.

> **UYARI:** `etcdctl defrag` - defrag sürerken ilgili etcd üyesi istekleri bekletir; Patroni'nin DCS erişimine
> etkisi bu ortamda ölçülmedi (etkisi bilinmiyor). `etcdctl compact` eski revizyonları geri alınamaz biçimde siler.
> Üyeleri tek tek işleyin. Canlı sistemde onaysız çalıştırmayın.

### 8.5 etcd Üye Yönetimi

**Dikkat:** Üye çıkarma ve ekleme çoğunluğu etkiler. 3 üyeli kümede aynı anda yalnız bir üye üzerinde çalışın.
Sıra önemlidir: üye **önce** kümeden çıkarılır, **sonra** veri dizini kenara alınır. Kümeden çıkarılmamış bir üye
boş veri dizini ile başlatılırsa etcd `tocommit(...) is out of range [lastIndex(0)]` hatasıyla çöker ve yeniden
başlatma döngüsüne girer (laboratuvarda görüldü).

> **UYARI:** `etcdctl member remove` - üyeliği kalıcı olarak değiştirir; yanlış kimlik verilirse sağlam üye çıkar ve
> çoğunluk kaybolur (yazma durur). `systemctl stop etcd` - üye durur. `mv /var/lib/etcd/member ...` - o düğümdeki
> etcd verisi devreden çıkar. Laboratuvarda (2026-12-08, 1 MB altı etcd veritabanı) işlemin tamamı 1 sn altında
> sürdü ve veritabanı hizmetinde kesinti olmadı. Canlı sistemde onaysız çalıştırmayın.

```bash
# Üye listesi (ID, STATUS, NAME, PEER ADDRS)
etcdctl --endpoints="$ETCD_ENDPOINTS" member list --write-out=table

# Adım 1: Bozuk üyenin düğümünde servisi durdur
ssh patroni03 "systemctl stop etcd; systemctl reset-failed etcd"

# Adım 2: Sağlam bir düğümde üyeyi çıkar (onaltılık ID, sağlam iki uç nokta üzerinden)
etcdctl --endpoints=https://10.20.0.54:2379,https://10.20.0.55:2379 member remove <ID>

# Adım 3: Bozuk üyenin düğümünde veri dizinini /var/lib/etcd dışına kenara al (silme yok)
ssh patroni03 'mv /var/lib/etcd/member /var/lib/etcd-member.onceki-$(date +%Y%m%d-%H%M)'

# Adım 4: Üyeyi yeniden ekle (ad: o düğümün /etc/etcd/etcd.conf dosyasındaki name değeri, düğümün tam adı)
etcdctl --endpoints=https://10.20.0.54:2379,https://10.20.0.55:2379 \
  member add patroni03.example.com --peer-urls=https://10.20.0.56:2380

# Adım 5: Üyeyi başlat (etcd.conf içinde initial-cluster-state: existing olmalı)
ssh patroni03 "systemctl start etcd"

# Adım 6: Doğrula (üç uç nokta sağlıklı, üç üye started)
etcdctl --endpoints="$ETCD_ENDPOINTS" endpoint health
etcdctl --endpoints="$ETCD_ENDPOINTS" member list --write-out=table
```

Ayrıntı ve arıza durumları: [etcd-aksaklik-giderme-proseduru.md](etcd-aksaklik-giderme-proseduru.md) bölüm 7.5.

### 8.6 etcd Yapılandırma Özeti

```bash
# Mevcut yapılandırma
cat /etc/etcd/etcd.conf

# systemd ek dosyası (ExecStart komutunu geçersiz kılar)
cat /etc/systemd/system/etcd.service.d/override.conf
```

### 8.7 Sürüm ve Yükseltme Politikası

Kurulum **etcd 3.7** serisine sabitlenmiştir (`pkg_version_pins.etcd: "3.7"`);
yeni kurulumlar doğrudan 3.7 kurar. "Önce 3.6 kur, sonra yükselt" yöntemi
sıfırdan kurulumda **yanlıştır** - yükseltme yordamı yalnızca mevcut kümeler
içindir; karışık sürümle çalışılan bir ara dönem, anlık görüntü yedeği ve geri
dönülemezlik getirir. Yeni kurulan kümede bu külfetin bir yararı yoktur.

> UYARI: **Geri dönüş yok.** Tüm üyeler v3.7'ye geçtikten sonra çalıştırılabilir dosyayı eski
> sürümle değiştirerek geri dönmek **mümkün değildir**. Tek kurtarma yolu
> yükseltme öncesi alınmış **anlık görüntüden geri yükleme**dir (bölüm 8.3).

```bash
# Kurulu sürüm ve beyan edilen seri karşılaştırması (her düğümde)
rpm -q etcd
python3 -c "import json;d=json.load(open('/etc/patroni-kurulum/stack.json'));print(d)" 2>/dev/null

# Tüm ortam için sapma denetimi (denetleyiciden)
ansible-playbook playbooks/13-stack-manifest.yml
```

Seri değişimi **bilinçli** bir karardır: önce laboratuvar doğrulaması,
sonra `pkg_version_pins` + `expected_pkg_major_versions` birlikte
güncellenir, yeni sürüm çıkarılır. Çalışan sistemde sonradan yapılan
`dnf update` kaynaklı sürüm sapmalarını sağlık raporundaki **PKG-01** satırı gösterir.

---

## 9. HAProxy Yönetimi

> **Paket sürümü - HAProxy 3.4 serisi (pgdg-rhel9-extras).** HAProxy,
> AppStream'deki 2.4.17 yerine `pgdg-rhel9-extras` deposundan gelen
> **3.4** serisiyle kurulur. Seri
> `pkg_version_pins.haproxy: "3.4"` ile **sabittir** (laboratuvar kurulumunda `3.4.4`), yani
> `dnf` 4.x'e kendiliğinden atlayamaz. 3.4 serisi işletimde iki farklılık
> getirir; ikisi de projede ele alınmıştır:
> - **chroot** dizini `/var/lib/haproxy` **0700** kipiyle oluşur; bu yüzden systemd birimine
>   `CapabilityBoundingSet`'te **`CAP_DAC_READ_SEARCH`** gerekir. Eksikse
>   `[ALERT] Cannot chroot(/var/lib/haproxy)` hatası verir, servis `failed` olur ve VIP:5432 düşer.
> - `haproxy.cfg`'de **`daemon`** direktifi bulunmamalıdır (systemd `-Ws`
>   master-worker modu ile çakışır).
> Seri sabitlemesi kurulumun kendisinde yapılır (`pkg_version_pins`); sapma
> her çalıştırmada **PKG-01** sağlık denetimiyle raporlanır. Depo tarafında (ör. Satellite
> Content View) ayrıca sınırlamak isteğe bağlıdır.

### 9.1 Servis Kontrolü

```bash
ha-status     # Takma ad: systemctl status haproxy
ha-reload     # Bağlantı kesmeden yeniden yükleme
ha-backends   # Backend UP/DOWN durumu

# Yapılandırma doğrula (yeniden yükleme öncesi)
haproxy -c -f /etc/haproxy/haproxy.cfg
```

### 9.2 Stats Socket

```bash
ha-info          # Genel durum + CurrConns (aktif bağlantı)
ha-backends      # Backend durumu (takma ad)

# Elle, CSV olarak:
echo "show stat" | socat stdio /var/run/haproxy/admin.sock | \
  cut -d',' -f1,2,18,19 | grep -E "pg_primary|pg_replicas"
```

### 9.3 Stats Web Paneli

```
https://10.10.0.43:7000/   (kullanıcı: admin - TLS kapalıysa http)
```

### 9.4 Backend Sunucu Kontrolü

```bash
# Bakım için backend'den çıkar
ha-disable-server pg_primary patroni01

# Geri ekle
ha-enable-server pg_primary patroni01

# Durum
ha-backends | grep patroni01
```

> **UYARI:** `ha-disable-server` - sunucuyu HAProxy backend'inden çıkarır; o an lider olan sunucu `pg_primary`'den
> çıkarılırsa yazma ucu (VIP:5432) hizmet veremez. Açık bağlantılara etkisi ölçülmedi. Canlı sistemde onaysız çalıştırmayın.

### 9.5 Health Check Mantığı

Her Patroni düğümü, `/patroni` uç noktasında her zaman **HTTP 200** döndürür. Rol bilgisi HTTP yanıt gövdesinde `"role"` alanı olarak taşınır:

```
/patroni endpoint'i: HTTP 200 (her zaman, tüm sağlıklı nodlar)
  body: {"state":"running","role":"primary",...}  (primary)
  body: {"state":"running","role":"replica",...}  (replica)

pg_primary backend:  /patroni ve body'de "role\":\"primary\"" eşleşmesine göre UP/DOWN
pg_replicas backend: /patroni ve body'de "role\":\"replica\"" eşleşmesine göre UP/DOWN

```

**Neden `/patroni`?** `/master` + `/replica` yaklaşımında her düğüm bir backend'de 503 döndürür. HAProxy başarısız denetimde bağlantıyı TCP RST ile kapatır; Patroni gövdeyi göndermeye çalışırken `ConnectionResetError` alır. `/patroni` uç noktası her düğümde HTTP 200 döndürdüğünden Patroni her zaman tam gövde + FIN gönderir, HAProxy FIN ile karşılık verir - RST hiç oluşmaz.

Doğrudan test:
```bash
# Tam yanıt (rol + durum)
curl -s --cacert /etc/patroni/tls/ca.crt https://10.10.0.44:8008/patroni | python3 -m json.tool

# Kısa kontrol
curl -s --cacert /etc/patroni/tls/ca.crt https://10.10.0.44:8008/patroni | grep -o '"role": "[^"]*"'
curl -s --cacert /etc/patroni/tls/ca.crt https://10.10.0.45:8008/patroni | grep -o '"role": "[^"]*"'
curl -s --cacert /etc/patroni/tls/ca.crt https://10.10.0.46:8008/patroni | grep -o '"role": "[^"]*"'
```

### 9.6 HAProxy Yapılandırması

```bash
# Yapılandırma dosyasını gör
cat /etc/haproxy/haproxy.cfg
```

Kritik yapılandırma bölümleri (kısaltılmış özet - `maxconn` kotaları ve TLS
etkinken `server` satırlarına eklenen `check-ssl verify required ca-file
/etc/haproxy/tls/ca.crt verifyhost <FQDN>` seçenekleri gösterilmemiştir):

```haproxy
global
    maxconn 4000               # auto_tune: nbthread x 2000
    nbthread 2                 # auto_tune: max(2, min(8, vCPU/4))
    log /dev/log local0
    chroot /var/lib/haproxy
    stats socket /run/haproxy/admin.sock mode 660 level admin expose-fd listeners
    user haproxy
    group haproxy
    hard-stop-after 8h         # yeniden yükleme sonrası eski işçi sürecin (worker) azami ömrü
    # 'daemon' YOK: systemd birimi haproxy'yi -Ws (master-worker) ile başlatır

defaults
    mode tcp
    option tcplog
    option tcpka               # ölü uçları çekirdek TCP keepalive yakalar
    timeout connect 5s
    timeout client  8h         # sessiz ve uzun veritabanı işlemleri (CREATE INDEX, pg_dump) kesilmesin
    timeout server  8h
    timeout check   2s
    timeout queue   5s
    retries 3

frontend pgb_write             # PgBouncer yazma havuzu - yalnız 127.0.0.1
    bind 127.0.0.1:15432
    default_backend pg_primary

frontend pg_write              # doğrudan istemciler (küçük kota)
    bind *:5432
    default_backend pg_primary

frontend pgb_read              # PgBouncer okuma havuzu - yalnız 127.0.0.1
    bind 127.0.0.1:15433
    default_backend pg_replicas

frontend pg_read               # doğrudan istemciler (küçük kota)
    bind *:5433
    default_backend pg_replicas

# /patroni her düğümde HTTP 200 döner; gövdedeki "role" (ve "state") alanı ile UP/DOWN kararı
backend pg_primary
    balance first
    option httpchk
    http-check send meth GET uri /patroni ver HTTP/1.1 hdr Connection close
    http-check expect min-recv -1 string "role\": \"primary\""
    http-check expect min-recv -1 string "state\": \"running\""
    server patroni01 10.10.0.44:5432 check port 8008 inter 500ms downinter 250ms fastinter 250ms rise 1 fall 2 on-marked-down shutdown-sessions
    server patroni02 10.10.0.45:5432 check port 8008 inter 500ms downinter 250ms fastinter 250ms rise 1 fall 2 on-marked-down shutdown-sessions
    server patroni03 10.10.0.46:5432 check port 8008 inter 500ms downinter 250ms fastinter 250ms rise 1 fall 2 on-marked-down shutdown-sessions

backend pg_replicas
    balance leastconn
    option httpchk
    http-check send meth GET uri /patroni ver HTTP/1.1 hdr Connection close
    http-check expect min-recv -1 string "role\": \"replica\""
    http-check expect min-recv -1 string "state\": \"running\""
    http-check expect min-recv -1 string "replication_state\": \"streaming\""
    server patroni01 10.10.0.44:5432 check port 8008 inter 500ms downinter 250ms fastinter 250ms rise 1 fall 2 on-marked-down shutdown-sessions
    server patroni02 10.10.0.45:5432 check port 8008 inter 500ms downinter 250ms fastinter 250ms rise 1 fall 2 on-marked-down shutdown-sessions
    server patroni03 10.10.0.46:5432 check port 8008 inter 500ms downinter 250ms fastinter 250ms rise 1 fall 2 on-marked-down shutdown-sessions

listen stats
    bind *:7000 ssl crt /etc/haproxy/tls/stats.pem   # TLS etkinken
    mode http
    stats enable
    stats uri /
    stats refresh 5s
    stats auth admin:<stats_password>
    stats admin if TRUE
```

> **`min-recv -1` nedir?** HAProxy'ye "sunucu bağlantıyı kapatana kadar (FIN alana kadar) yanıtı oku, sonra değerlendir" demek. `Connection: close` başlığı ile Patroni tüm gövdeyi gönderip FIN yollar; HAProxy FIN'i aldıktan sonra gövdedeki deseni değerlendirir ve temiz FIN ile kapatır - RST hiç gönderilmez.

```bash
# Yapılandırmayı doğrula (yeniden yükleme öncesi her zaman yap)
haproxy -c -f /etc/haproxy/haproxy.cfg && echo "Yapılandırma geçerli"

# Bağlantı kesmeden yeniden yükle
systemctl reload haproxy
```

### 9.7 HAProxy Loglama

```bash
# HAProxy erişim günlükleri
journalctl -u haproxy -f

# Son 1 saatteki bağlantı hataları
journalctl -u haproxy --since "1 hour ago" | grep -i "error\|timeout\|refused"

# Backend UP/DOWN geçişleri (kritik olaylar)
journalctl -u haproxy | grep -i "UP\|DOWN\|health\|Server"

# Bağlantı sayısı değişimleri
journalctl -u haproxy | grep -E "CurrConns|maxconn"

# Başlangıçtan itibaren tüm olaylar
journalctl -u haproxy -b | grep -E "server|backend"
```

---

## 10. Keepalived Yönetimi

### 10.1 Servis ve VIP Kontrolü

```bash
kl-status     # systemctl status keepalived
kl-vip        # VIP hangi düğümde?
kl-log-vrrp   # VRRP olay günlüğü (journal)

journalctl -u keepalived | grep -E "MASTER|BACKUP|FAULT"
```

### 10.2 Manuel VIP Geçişi (Bakım)

```bash
# MASTER düğümde keepalived'i durdur
systemctl stop keepalived

# BACKUP düğüm MASTER olur - doğrula
ssh haproxy02 "ip addr show | grep 10.10.0.43"

# Bakım tamamlandı
systemctl start keepalived
```

> **UYARI:** `systemctl stop keepalived` (MASTER düğümde) - VIP diğer düğüme geçer; geçiş 1-3 saniye sürer (bkz. 10.3)
> ve VIP üzerinden gelen istemci bağlantıları kesilir. Canlı sistemde onaysız çalıştırmayın.

### 10.3 Kritik Parametreler

```bash
cat /etc/keepalived/keepalived.conf
```

- `virtual_router_id`: Ağda benzersiz (1-255)
- `priority`: MASTER yüksek (110), BACKUP düşük (100)
- `auth_pass`: Her iki düğümde aynı (vault'tan gelir)
- `vrrp_script`: `chk_haproxy` (HAProxy stats ucuna `curl` ile sağlık denetimi) ve `chk_pgbouncer` (`/usr/local/sbin/chk-pgbouncer.sh`)

**VIP geçiş süresi:** 1-3 saniye (VRRP duyuru (advertisement) aralığına bağlı)

---

## 11. PgBouncer Yönetimi

### 11.1 Servis Kontrolü

```bash
pb-status     # Her iki PgBouncer servisinin durumu
pb-pools      # Bağlantı havuzu durumu
pb-reload     # Yapılandırmayı yeniden yükle (bağlantı kesmeden)
```

### 11.2 Admin Konsol

```bash
# Yazma havuzu
psql -h /var/run/pgbouncer -p 6432 -U postgres pgbouncer

# Okuma havuzu
psql -h /var/run/pgbouncer -p 6433 -U postgres pgbouncer
```

```sql
SHOW POOLS;     -- cl_waiting > 0 ise pool_size artır
SHOW STATS;     -- Throughput
SHOW CLIENTS;   -- Aktif istemciler
SHOW SERVERS;   -- PG backend bağlantıları
SHOW CONFIG;    -- Yapılandırma
RELOAD;         -- Bağlantı kesmeden yeniden yükle
```

### 11.3 Kullanıcı Yönetimi

```bash
# Mevcut kullanıcılar
cat /etc/pgbouncer/userlist.txt

# Yeni kullanıcı ekle
# 1. PostgreSQL'den SCRAM özetini (hash) al
PGPASSWORD=<super_pass> psql -U postgres -h 10.10.0.44 -t -A \
  -c "SELECT concat('\"', usename, '\" \"', passwd, '\"') FROM pg_shadow WHERE usename='appuser';"

# 2. userlist.txt'e ekle
echo '"appuser" "SCRAM-SHA-256$..."' >> /etc/pgbouncer/userlist.txt

# 3. Yeniden yükle (bağlantı kesmeden)
systemctl reload pgbouncer pgbouncer-ro
```

### 11.4 PgBouncer Yapılandırması

```bash
# Yazma havuzu yapılandırması
cat /etc/pgbouncer/pgbouncer.ini

# Okuma havuzu yapılandırması
cat /etc/pgbouncer/pgbouncer-ro.ini
```

Kritik parametreler:

```ini
[pgbouncer]
listen_port = 6432
listen_addr = *

# Havuz kipi
pool_mode = transaction     # session / transaction / statement
# transaction: PG bağlantısı her işlem (transaction) süresince paylaşılır (önerilen)
# session:     her istemciye ayrı PG bağlantısı (en uyumlu, en az verimli)
# statement:   COPY ve prepared statement ile sorunlu - canlı ortamda kullanmayın

# Kapasite
max_client_conn = 1000      # Toplam istemci bağlantısı
default_pool_size = 25      # Her db/user çifti için PG bağlantısı
reserve_pool_size = 5       # Acil durum için yedek bağlantı
reserve_pool_timeout = 5    # Yedek havuza geçiş süresi (saniye)
max_db_connections = 50     # Veritabanı başına toplam PG bağlantısı

# Zaman aşımı
client_idle_timeout = 0     # Boştaki istemci için zaman aşımı (saniye; 0 = kapalı)
server_idle_timeout = 600   # Boştaki PG bağlantısı için zaman aşımı
query_timeout = 0           # 0 = sınırsız (uygulama katmanında ayarla)
idle_transaction_timeout = 0

# Kimlik doğrulama
auth_type = scram-sha-256
auth_file = /etc/pgbouncer/userlist.txt

# Arka uç (PG) bağlantısı
server_tls_sslmode = verify-ca     # TLS etkinken

[databases]
* = host=127.0.0.1 port=15432      # yerel HAProxy pgb_write ön ucu (okuma örneği: 15433)
```

```bash
# Yapılandırma değişikliği sonrası test
psql -h /var/run/pgbouncer -p 6432 -U postgres pgbouncer -c "SHOW CONFIG;" | \
  grep -E "pool_mode|max_client|default_pool"
```

### 11.5 Pool Boyutlandırma

**Formül:**

```
default_pool_size = postgresql_max_connections / (veritabanı_sayısı x kullanıcı_sayısı)

Örnek: 200 PG bağlantısı, 4 uygulama kullanıcısı, 2 veritabanı:
  default_pool_size = 200 / (4 x 2) = 25

max_client_conn = uygulama_thread_sayısı x güvenlik_katsayısı (1.5-2)
Örnek: 500 uygulama thread'i için max_client_conn = 750-1000
```

Havuz boyutunu artırma:

```bash
# Yönetim konsoluna bağlan
psql -h /var/run/pgbouncer -p 6432 -U postgres pgbouncer

-- cl_waiting > 0 ise pool sıkıştı
SHOW POOLS;

-- İstatistiklerden throughput'u görün
SHOW STATS;

-- Gerçek zamanlı izle
\watch 2
SHOW POOLS;
\q
```

Havuz doluluk uyarısı - `cl_waiting` > 0 ise:

```bash
# /etc/pgbouncer/pgbouncer.ini içinde artır:
# default_pool_size = 25 değerini 40 yap
# reserve_pool_size = 5 değerini 10 yap
systemctl reload pgbouncer
```

---

## 12. PCP İzleme

### 12.1 Temel Komutlar

```bash
# Servis durumu
systemctl status pmcd pmlogger pmie

# Anlık metrikler (5 örnek, 2 saniyelik)
pmstat -s 5 -t 2sec

# Disk I/O
pmiostat -s 5 -t 2sec

# Bellek kullanımı
pmrep -s 5 -t 2sec mem.util.used mem.util.free

# CPU kullanımı
pmrep -s 5 -t 2sec kernel.cpu.util.user kernel.cpu.util.sys
```

### 12.2 PostgreSQL 18 PCP Metrikleri

```bash
# PG metrik listesi
pminfo postgresql

# Bağlantı sayısı (veritabanı başına; postgresql.connections.total adında metrik YOK)
pminfo -f postgresql.stat.database.numbackends

# Veritabanı istatistikleri
pminfo -f postgresql.stat.database.tup_fetched

# Kayıt (log) arşivini görüntüle
pcp | tail -20

# Geçmiş analiz (son 24 saat - ARŞİVDEN; -a olmadan anlık kipte geçmişe gidilemez, komut askıda kalır)
pmrep -a /var/log/pcp/pmlogger/$(hostname) -S "24 hours ago" -s 720 -t 2min mem.util.used
```

### 12.3 pmlogger - Kalıcı Kayıt

```bash
# Arşiv (günlük) dizini
ls /var/log/pcp/pmlogger/

# Arşiv analizi
pmdumplog /var/log/pcp/pmlogger/$(hostname)/<arşiv>

# PCP web arayüzü (kuruluysa)
# http://<node-ip>:44323/grafana
```

**Saklama:** `pmlogger_daily` parametreyi **`/etc/sysconfig/pmlogger_timers`**
dosyasından okur (`systemctl cat pmlogger_daily` çıktısındaki `EnvironmentFile`). `/etc/sysconfig/pcp`
içindeki `PMLOGGER_DAILY_PARAMS` etkisizdir. Saklama gün sayısı `pcp_setup` rolünce eldeki disk alanına
sığacak biçimde belirlenir (en az 8, en çok 28 gün; kademe 8/14/21/28).
Satır `PMLOGGER_DAILY_PARAMS="-E -D -k N"` biçimindedir: `-E` paket varsayılanı
(birleştirmede tanımı tutarsız metriği ayıkla), `-D` gece raporunu kapatır, `-k` saklama süresidir.
**Sıkıştırma pmlogger_daily varsayılanıdır** (önceki günün arşivi gece `xz -0
--block-size=10MiB` ile sıkıştırılır; laboratuvar ölçümünde 15 MiB'den 746 KiB'ye indi). `-x 2 -X xz`
seçenekleri verilmez: bu varsayılanı geçersiz kılar (ağır düzey -6, tek blok).

> **UYARI - satır sonu yorumu YAZMAYIN.** `/etc/sysconfig/pmlogger_timers` systemd
> `EnvironmentFile` olarak okunur; systemd satır SONU yorumunu tanımaz, tırnaktan sonraki
> metin değere eklenir. Gözlenen bir olayda satırdaki `# patroni-kurulum yönetir` eki yüzünden
> pmlogger_daily her gece `-k value (28#) must be number` hatasıyla sonlandı: birleştirme, sıkıştırma ve
> eski arşiv silme hiç çalışmadı. Yönetim işareti bu yüzden ayrı bir yorum satırıdır. Doğrulama:
>
> ```bash
> grep -E '^PMLOGGER_DAILY_PARAMS="[^"#]*"$' /etc/sysconfig/pmlogger_timers   # satır bulunmalı
> systemctl show -p Result pmlogger_daily.service        # ertesi gece sonrası: success
> journalctl -u pmlogger_daily --since -1d --no-pager    # hata satırı olmamalı
> ```
>
> **UYARI - `systemctl start pmlogger_daily` ile elle BAŞLATMAYIN.** Ağır iştir (günlük
> birleştirme + sıkıştırma; rapor açıksa günün tüm arşivinin `/var/tmp`'ye açılması). Gece
> işini gündüze, canlı ortam yükünün üstüne taşır. Sonucu yalnız yukarıdaki salt okunur komutlarla
> ertesi gün denetleyin.

**Zamanlayıcılar sunucuya özgü saatte:** paket varsayılanında
`pmlogger_daily` 00:10, `pmie_daily` 00:08, `pmlogger_check`/`pmie_check` :25/:55 ve :28/:58
her sunucuda aynı dakikadır. 400-2000 VM'de bu, ortak depolamaya toplu yük demektir.
`pcp_setup` her zamanlayıcıya `/etc/systemd/system/<timer>.timer.d/50-yuk-dagitimi.conf`
yazar. Kaydırma sunucunun kısa adının md5 özetinden gelir ve sabittir: günlük işler 00:10 +
0-120 dk, yarım saatlik işler 0-29 dk. Dakika başına ortalama sunucu sayısı (önceden hepsi aynı
dakikadaydı):

| VM | Günlük işler (121 dk) | Yarım saatlik işler (30 dk) | Saatlik boyut işi (60 dk) |
|---|---|---|---|
| 400 | 3,3 | 13,3 | 6,7 |
| 1000 | 8,3 | 33,3 | 16,7 |
| 1400 | 11,6 | 46,7 | 23,3 |
| 2000 | 16,5 | 66,7 | 33,3 |

2000 VM için bu aralıkların ortak depolamada yeterli olup olmadığı ölçülmedi (etkisi bilinmiyor).
`pcp-size-manager` saatlik işi de aynı özetten, `pmlogger_check`'ten 15 dk uzak
sabit bir dakikada çalışır.
- `RandomizedDelaySec` **kullanılmaz**: her gece değişen gecikme `pmlogger -T24h10m` penceresini
  aşıp pmlogger'ı kapatabilir.
- Zamanlayıcıları **yeniden başlatmayın** (`systemctl restart pmlogger_daily.timer` vb.):
  `pmlogger.service` bu zamanlayıcılara `BindsTo=` ile bağlıdır, zamanlayıcının yeniden başlatılması pmlogger'ı
  durdurur. Ek dosya değişikliğinden sonra yalnız `systemctl daemon-reload` yapılır.
- Geçiş gecesi (bir kez): pmlogger_daily ilk kez ileri kaydırıldığında pmlogger'ın `-T24h10m`
  süresi yeni saatten önce dolabilir. Bu durumda bir sonraki `pmlogger_check` (en geç 30 dk içinde) pmlogger'ı
  yeniden başlatır ve en çok yaklaşık 30 dk'lık arşiv boşluğu **olabilir**. Etkisi ölçülmedi.

- **İlk uygulama anı (laboratuvar ölçümü):** systemd yeni saati son tetiklenmeden hesaplar.
  Ek dosya ilk yazıldığında, engellenmezse 6 PCP işi o sunucuda **bir kez hemen** çalışır (`pmlogger_daily`
  9 sn / 8,2 sn CPU; birikmiş sıkıştırma varsa daha uzun). Bu yüzden `04-pcp-setup.yml`
  dalgalar halinde çalışır: `serial: pcp_dalga_boyutu`, varsayılan 50 (400 VM 8 dalga, 1000 VM 20, 1400 VM 28,
  2000 VM 40 dalga). Geçiş koruması bu ilk tetiklemeyi yalnız iki ağır gece işi
  (`pmlogger_daily`, `pmie_daily`) için engeller (laboratuvar ölçümü: 6/6 sunucu); dört kontrol işi korumasızdır ve
  yeniden yüklemede bir kez çalışabilir;
  400-2000 VM'de etkisi ölçülmedi, önce küçük bir test grubunda deneyin.

```bash
systemctl list-timers 'pm*' 'pcp-size-manager*' --all     # sonraki çalışma saatleri (salt okunur)
```

**Boyut için son önlem (`pcp-size-manager`):** eşik, projenin disk doluluk
eşiğiyle aynıdır. `/var/log/pcp` ayrı LV ise %80 doluluk tetikler ve %70'e inilir. Paylaşımlı
`/var/log`'da sınır `pcp_fallback_max_size_gb` (2 GB) değeridir. En az 8 günlük taban
**paylaşımlı bölümde asla delinmez**: bölümü, onu paylaşan başka bir bileşen doldurmuş olabilir. Ayrı LV'de
taban yalnız %80 aşılınca ve yalnız eşiğin altına inene kadar delinir; bu durum günlüğe
`BÖLÜM DOLULUĞU: ... taban DELİNİYOR` UYARISI olarak yazılır. Asıl silme işini `pmlogger_daily -k`
seçeneği yapar; bu betik yalnız son önlemdir. Ölçülen yük: çalıştırma başına 25-30 ms (`df`,
`du -sb`, iki düzey `find`, yaklaşık 50 dosya).
`journalctl -t pcp-size-manager --since -1d` ile izlenir.

**Arşive yazılan metrikler:** `/etc/pcp/pmlogger/config.patroni-ha`
role göre üretilir - ortak işletim sistemi + veritabanı düğümünde `postgresql.*` + yük dengeleyicide `haproxy.*`.
İki kural 04-pcp kurulumunda ön denetimle doğrulanır (sapmada çalıştırma hata verir):
- Her ad PCP'de **var** olmalı ve izlenen uygulama sürümünce **desteklenmeli** (ön denetim yokken şablonda
  yaklaşık 119 geçersiz ad birikmişti; pmlogger açılışta bir kez uyarıp o metrikleri hiç yazmaz).
- **Türetilmiş metrik yazılmaz** (PMID 511.*): `disk.dev.await/avg_qlen/util` yazılınca pmlogger
  6.3.7 her örneklemede `check_inst: cannot find PMID` + tam döküm yazar (laboratuvar ölçümü:
  pmlogger.log 61-112 MB/gün). Arşive ham sayaçlar yazılır; await, %util ve kuyruk derinliği okuma anında
  hesaplanır:

```bash
pmiostat -a /var/log/pcp/pmlogger/$(hostname) -S '-1 hour' -t 1m -x dm   # LVM (lv_pgdata, lv_pgwal)
pmrep -a /var/log/pcp/pmlogger/$(hostname) -S '-1 hour' -t 1m disk.dev.await disk.dev.util
```

**Kayıtlı PMDA'lar:** yalnız arşive yazılan ya da proje kodunca okunan PMDA kayıtlıdır - temel grup
(linux, proc, xfs, jbd2, pmcd, mmv, root) + veritabanı düğümünde `postgresql` + yük dengeleyicide `haproxy`. **kvm**
kayıtlı değildir (konuk VM'de değer üretmez). dm, dmcache, kvm, nfsclient, openmetrics
ve prometheus için `pmcd.conf`'a `# patroni-kurulum: <ad>/pmda<ad> KAPALI` yorum satırı yazılır.
pcp-zeroconf paketinin `%post` betiği her güncellemede bu dizgeyi arar; bulamazsa PMDA'yı
`.NeedInstall` ile **geri kurar**. Bu satırları silmeyin. Daraltılmamış
kurulumda 25 PMDA kayıtlıdır (laboratuvar ölçümü: PCP süreçleri 650-670 MB RSS; bcc tek başına
184 MB) ve bcc/bpftrace ile gelen derleyici zinciri (gcc, clang, llvm, kernel-devel) ile
pmda-postfix'in çektiği postfix MTA kuruludur; rol bunları kaldırır.

**PMDA yapılandırma yolu:** yapılandırma paketin `/etc/pcp/<pmda>/` altındaki
`%config` dosyasına yazılır; `/var/lib/pcp/pmdas/<pmda>/` yolu ona **sembolik bağdır**. Bağı
elle sıradan bir dosyayla değiştirmeyin: güvenlik yaması bağı geri kurar ve PMDA paket varsayılanına
döner (laboratuvarda gözlendi: postgresql PMDA `pcp_monitor` yerine `postgres` süper kullanıcısıyla bağlandı).
HAProxy PMDA'sı ayrı, salt okunur izleme soketini kullanır (`/run/haproxy/izleme.sock`,
`level user`, mode 600 - komut kümesi salt okunur).

**sysstat:** pmlogger etkinken sysstat **toplayıcısı** kapalıdır (ölçüm kaynağı PCP; dakikalık
sadc zamanlayıcısı ölü cgroup biriktirir). Paket kuruludur - `iostat`/`sar` anlık kullanılabilir.

**sos alma talimatı:** sosreport'un pcp eklentisi varsayılan olarak yalnız en yeni 12 arşiv dosyasını
toplar (yaklaşık 3-4 gün). Tam PCP geçmişi için:

```bash
sos report -k pcp.pmloggerfiles=90        # 28 gün x yaklaşık 3 dosya (bkz. uyarı)
```

> **UYARI - `sos report --all-logs` KULLANMAYIN (proje kuralı).** `--all-logs` ile
> rapor toplanırken sistemlerde **smaps kaynaklı yavaşlık ve anlık donmalar** yaşanmıştır
> (`/proc/<pid>/smaps` okuması büyük bellekli süreçte `mmap_lock` tutar; PostgreSQL ve
> Patroni bu süreçlerdendir). Çalışan küme düğümünde `--all-logs` ve smaps okuyan her eklenti
> yasaktır. Eksik kalan günlük raporda "toplanmadı (gerekçe)" olarak yazılır.
>
> **UYARI - `-k pcp.pmloggerfiles=90` yükü:** 28 günlük arşiv kopyalanır (veritabanı düğümünde
> sıkıştırılmış yaklaşık 2-20 MB/gün; büyük canlı ortam düğümünde 50-160 MB/gün; toplamda birkaç GB okuma ve
> yazma). **Etkisi ölçülmedi.** Önce yedek ya da replika düğümde, düşük trafik
> saatinde alın. Mümkünse `nice -n 19 ionice -c3 sos report ...` biçiminde çalıştırın; sos
> çıktısının `/var/tmp`'de yer kapladığını da hesaba katın.

### 12.4 hotproc - Düşük Maliyetli Detaylı Proses İzleme

Süreç başına kayıt, tüm süreçler yerine yalnızca **koşulu (predicate) sağlayan**
süreçleri arşivler (proc PMDA'nın hotproc kipi). Varsayılan koşul
(`pcp_setup` rolü, `/var/lib/pcp/pmdas/proc/hotproc.conf`):

- `cpuburn > 1.0` - 1 çekirdekten fazla CPU kullanan
- `residentsize > 102400` - 100 MB'den fazla RSS (birim Kbyte)
- `iowait > 0.5` - zamanının yarısından fazlası I/O beklemesinde
- `iodemand > 10240` - 10 MB/s üzeri okuma+yazma
- `fname == postgres|patroni|haproxy|pgbouncer|etcd` - kritik uygulamalar
  eşikten bağımsız HER ZAMAN izlenir

Eşikler `inventory/group_vars` üzerinden değiştirilebilir:
`pcp_hotproc_cpu_cores`, `pcp_hotproc_rss_mb`, `pcp_hotproc_iowait`,
`pcp_hotproc_iodemand_mbs`, `pcp_hotproc_always_track`. Kayıt kipi
`pcp_proc_logging`: `hotproc` (varsayılan) | `full` (tüm
süreçler) | `both` (ikisi birlikte).

```bash
# Şu an "sıcak" olan süreçler
pminfo -f hotproc.nprocs hotproc.psinfo.psargs

# Sıcak süreçlerin anlık kaynak kullanımı
pmrep -s 5 hotproc.psinfo.utime hotproc.memory.rss

# Koşulun (predicate) gördüğü değerler (eşik ayarı için)
pminfo -f hotproc.predicate.cpuburn hotproc.predicate.iodemand

# İzlenmeyen süreçlerin toplam CPU'su (görünürlük kontrolü)
pminfo -f hotproc.total.cpuother.percent

# Koşulu geçici olarak gevşet (kalıcı yapılandırma değişikliği GEREKMEZ)
pmstore hotproc.control.config 'cpuburn > 0.1'
# Dosyadaki kalıcı yapılandırmaya geri dön
pmstore hotproc.control.reload_config 1
```

Yeniden değerlendirme aralığı 60 sn'dir (`pcp_hotproc_refresh`);
pmcd yeniden başlatıldığında kalıcılığı `pmcd.service.d/90-hotproc-refresh.conf`
ek dosyası sağlar. Sağlık raporu (`06-health-report.yml`) arşivdeki öneki
otomatik algılar: önce `hotproc.*`, yoksa `proc.*` (eski arşivler).

**Eşik kalibrasyonu (laboratuvarda pgbench 150 istemci/180 sn ile doğrulandı):**

- `cpuburn > 1.0` - doğru: yükte haproxy 1.05'e çıkıp yakalandı; postgres
  arka uç süreçleri en çok 0.34 (zaten her zaman izlenenler listesinde).
- `residentsize > 100MB` - doğru: yükte bile en büyük süreç 70 MB (etcd);
  eşik, bellek kaçağına ve olağan dışı duruma karşı koruma olarak kalır.
- `iowait > 0.5` - **`kernel.task_delayacct=1` gerektirir** (rol
  ayarlar; RHEL 9 varsayılanı 0 ve o durumda sayaç hep 0 kalır). Ayrıntı:
  delayacct yalnızca etkinleştirme SONRASI başlayan süreçlerde sayar -
  uzun ömürlü servis süreçleri bir sonraki yeniden başlatılmalarına kadar 0 gösterir;
  her yeni postgres arka uç süreci ise hemen sayılır.
- `iodemand > 10MB/s` - doğru; bilinen ölçüm yanılgısı: hotproc bir süreci İLK
  gördüğünde birikimli I/O sayacı tek yenilemelik sahte bir tepe üretir
  (ör. 726 GB/s) - süreç bir yenileme dönemi (60 sn) "sıcak" görünüp
  listeden düşer (yalnız ölçüm yanılgısıdır).

Eşikleri yeniden ayarlamak için: koşulu `pmstore` ile geçici olarak gevşetip
(`hotproc.control.config`), yük altında `hotproc.predicate.*` metriklerini
`pmrep -t 10` ile örnekleyin; kalıcı yapılandırmaya `reload_config` ile dönün.

> **UYARI:** `pgbench` (ör. 150 istemci/180 sn) - yoğun CPU, IO ve bağlantı yükü üretir; çalışan uygulamayı yavaşlatır.
> `pmstore hotproc.control.config` ile gevşetilen koşul daha çok süreci izlemeye alır; proc PMDA ve pmlogger
> üzerindeki ek yük ölçülmedi (etkisi bilinmiyor). Kalibrasyonu test ortamında yapın. Canlı sistemde onaysız çalıştırmayın.

**Önemli - proc PMDA erişim kipi (`-A`):** pmlogger `pcp` kullanıcısıyla
çalışır; proc PMDA istemci kimliğine göre filtre uyguladığından `-A`
bayrağı olmadan arşive yalnızca pcp'nin kendi süreçleri yazılır (postgres
görünmez!). Rol, pmcd.conf'taki proc satırına `-A` ekler
(`pcp_proc_all_access: true`). Bu güvenlidir çünkü pmcd yalnızca
loopback dinler (PMCD_LOCAL=1, 44321/44322 güvenlik duvarında kapalı); pmcd'yi
dış ağa açacaksanız `-A`'yı kaldırıp SASL kimlik doğrulaması kurun
(bkz. pmdaproc(1) ACCESS CONFIGURATION).

### 12.5 bcc netproc - Uygulama-Bazlı Ağ Metrikleri

eBPF tabanlı bcc PMDA (RHEL 9+) süreç başına TCP/UDP trafiğini verir.
**Varsayılan KAPALI:** açılışta BPF derlemesi sürdüğü için
pmlogger bcc'yi "Try again" ile atlar ve bir daha denemez - laboratuvarda 6 düğümde
`bcc.proc.net.*` arşive hiç yazılmadı, PMDA ise 184 MB RSS tuttu. Gerekirse
`pcp_bcc_enabled: true` ile açılır; açılıştaki bu zamanlama sorunu bilinen bir sınırdır (PMDA hazır
olduktan sonra `systemctl restart pmlogger`).

> **UYARI:** `pcp_bcc_enabled: true` (bcc PMDA, eBPF) - açılışta BPF derlemesi yapar ve PMDA 184 MB RSS tutar;
> CPU etkisi ve eBPF izlemenin PostgreSQL süreçlerine etkisi ölçülmedi (etkisi bilinmiyor). `systemctl restart pmlogger`
> arşiv kaydını kısa süre keser. Önce test sunucusunda ölçün. Canlı sistemde onaysız çalıştırmayın.

```bash
# Uygulama bazında TCP trafiği (anlık)
pmrep -s 5 bcc.proc.net.tcp.send.bytes bcc.proc.net.tcp.recv.bytes

# Arşivden geçmişe dönük (süreç bazında ağ)
pmrep -a /var/log/pcp/pmlogger/$(hostname) -S '-1 hour' -t 1m \
  bcc.proc.net.tcp.send.bytes
```

Ek modüller (`pcp_bcc_modules`): `bioperpid` (süreç başına blok I/O),
`tcpperpid` (port filtreli TCP), `execsnoop`/`exectop` (60 sn örneklemenin
kaçırdığı kısa ömürlü süreçler), `runqlat` (zamanlayıcı gecikmesi).

---

### 12.6 Grafana / Prometheus izleme

Küme, var olan bir merkezi Grafana/Prometheus sunucusuna (`izleme_grafana_sunucu`) kaydedilir.
Yeni ajan kurulmaz, yeni port açılmaz: Prometheus var olan iki uç noktadan veri çeker.

| Kaynak | Uç | Ne verir | Aralık | Ölçülen maliyet (laboratuvar) |
|---|---|---|---|---|
| Patroni REST | `https://<düğüm>:8008/metrics` | lider, zaman çizgisi, WAL konumu, replika durumu, etcd erişimi | 30 sn | yaklaşık 50 ms, 5 KB |
| pmproxy (PCP) | `http://<sunucu>:44322/metrics?names=...` | CPU, bellek, PSI, dosya sistemi, HAProxy, PostgreSQL, `mmv.ha.*` | 60 sn | 15-35 ms, 37-84 seri |

**UYARI - pmproxy isteği `names` süzgeci olmadan yapılmaz:** süzgeçsiz `/metrics` tüm PCP ad uzayını (süreç
başına metrikler dahil) döker; etkisi ölçülmedi (etkisi bilinmiyor). Listedeki her ad hedefte var olmalıdır:
olmayan tek ad yanıtı bozar ve Prometheus çekmeyi reddeder.

Arşiv ve yedek durumu PCP'nin postgresql PMDA'sında yoktur; beş küçük servis bunu `mmv.ha.*` metriğine dönüştürür:

| Servis | Nerede | Ne yapar |
|---|---|---|
| `pg-arsiv-bekcisi` | veritabanı düğümleri | arşivleyiciyi izler, bilinen takılmayı onarır (bkz. 16), durumu `/run/pg-arsiv-bekcisi/durum` dosyasına yazar |
| `pg-yedek-durum@<stanza>` | depo sunucusu | 300 sn'de bir `pgbackrest info` özetini `/run/pg-yedek-durum/<stanza>/durum` dosyasına yazar (küme başına bir örnek; metrik örnek adı = stanza) |
| `pgb-durum-toplayici` | yük dengeleyiciler | PgBouncer yönetim konsolundan iç havuz istatistiklerini okur (pgbouncer kullanıcısı, parolasız yerel soket, yalnız `SHOW` komutları), `/run/pgb-durum/durum` dosyasına yazar |
| `ha-sertifika-durum` | tüm sunucular | sertifika bitiş tarihlerini okur (yalnız dosya okuma yetkisi), `/run/ha-sertifika-durum/durum` dosyasına yazar |
| `ha-metrik-yayinci` | veritabanı düğümleri + depo + yük dengeleyiciler | durum dosyalarını PCP bellek eşlemeli metriği (`mmv.ha.arsiv.*`, `mmv.ha.yedek.*`) olarak yayınlar; yük dengeleyicide servis ve VIP durumunu doğrudan okur (`mmv.ha.lb.*`), PgBouncer durum dosyasını yayınlar (`mmv.ha.pgb.*`) |

**Yük dengeleyici katmanı:** istemciler veritabanına önce VIP, sonra PgBouncer ve ardından HAProxy yoluyla eriştiği
için bu katman ayrıca izlenir. Alt süreç çalıştırılmaz: servis durumu servisin cgroup süreç sayısından
(`pids.current`), VIP sahipliği `/proc/net/fib_trie` dosyasından okunur (30 sn'de bir; laboratuvar ölçümü: süreç
belleği 7,7 MB, ilk 20 saniyede 82 ms CPU).

| Metrik | Anlamı |
|---|---|
| `mmv.ha.lb.servis_<ad>` | 1 = çalışıyor, 0 = durmuş (haproxy, keepalived, pgbouncer, pgbouncer_ro, pg_replica_lag_guard) |
| `mmv.ha.lb.vip_sahibi` | 1 = VIP bu düğümde; kümede toplam tam 1 olmalı |
| `haproxy.stat.act` (BACKEND) | havuzdaki sağlıklı sunucu sayısı: `pg_primary` tam 1, `pg_replicas` en az 1 |
| `haproxy.stat.scur` / `slim` (FRONTEND) | ön uç oturum doluluğu |
| `haproxy.info.idle_pct` | HAProxy sürecinin boşta kalma yüzdesi |

| Alarm | Seviye | Koşul |
|---|---|---|
| Yük dengeleyici servisi çalışmıyor | kritik | herhangi bir `servis_<ad>` 1 dk boyunca 0 |
| VIP sahibi sayısı 1 değil | kritik | toplam 0 (VIP yok) ya da 2 (bölünme), 1 dk |
| Yazma havuzunda aktif sunucu yok / birden çok sunucu | kritik | `pg_primary` sağlıklı sunucu 0 ya da 1'den fazla |
| Okuma havuzunda aktif sunucu yok | uyarı | `pg_replicas` sağlıklı sunucu 0, 2 dk |
| Ön uç oturum sınırı doluyor | uyarı | oturum / sınır 0,8'i aşar, 5 dk |
| HAProxy süreci meşgul | uyarı | boşta yüzdesi 20'nin altında, 10 dk |
| VIP düğüm değiştirdi | uyarı | son 15 dk içinde sahiplik değişti |
| Durum metriği güncellenmiyor | uyarı | güncel metrik veren düğüm sayısı beklenenden az (yayıncı durunca metrik tümüyle kaybolur; arşiv ve yedek için de aynı kural) |

Laboratuvar sınaması: VIP sahibi olmayan yük dengeleyicide keepalived durduruldu; alarm 2 dk 29 sn sonra
çaldı, servis yeniden başlatıldı, VIP yerinden oynamadı.

**PgBouncer iç havuz istatistikleri:** servisin çalışması havuzun sağlıklı olduğunu göstermez;
istemcilerin sırada bekleyip beklemediği yalnız PgBouncer'ın yönetim konsolundan okunur. `pgb-durum-toplayici`
her yük dengeleyicide yazma (6432) ve okuma (6433) örneğini ayrı ayrı okur. Yönetim soketi dizinine
(`/var/run/pgbouncer`, 0750) yalnız `pgbouncer` kullanıcısı girer ve PgBouncer aynı kullanıcıdan gelen soket
bağlantısını parolasız kabul eder; bu yüzden toplayıcı `pgbouncer` kullanıcısıyla çalışır: parola saklanmaz,
`pcp` kullanıcısına yetki verilmez, ağ portu açılmaz. Kapatmak için `izleme_pgb_durum_enabled: false`.

**Yük uyarısı:** toplayıcı 30 sn'de bir örnek başına beş komut gönderir (`SHOW POOLS`, `SHOW STATS`,
`SHOW LISTS`, `SHOW DATABASES`, `SHOW CONFIG`). Komutlar PgBouncer belleğindeki sayaçları okur, PostgreSQL'e
sorgu gitmez; ancak PgBouncer tek iş parçacıklıdır ve komut yanıtlanırken istemci trafiği o süre boyunca bekler.
Laboratuvar ölçümü (1 havuz): örnek başına beş komut toplam 1,4-1,7 ms; süreç belleği 4,2 MB. Süre havuz
(veritabanı x kullanıcı) sayısıyla artar; yüzlerce havuzlu ortamda **etkisi bilinmiyor**, çalışan sistemde önce tek
düğümde ölçülmelidir. Bağlantı sayısıyla büyüyen `SHOW CLIENTS`, `SHOW SERVERS` ve `SHOW SOCKETS` kullanılmaz.
Ölçek (400 / 1000 / 1400 / 2000 VM): tümü yereldir, düğümler arası ortak yük ve belirli bir saate bağlı iş üretmez.

| Metrik (`<örnek>` = `yazma` ya da `okuma`) | Anlamı |
|---|---|
| `mmv.ha.pgb.<örnek>_erisim` | 1 = yönetim konsolu yanıt veriyor, 0 = vermiyor (süreç takılmış ya da durmuş) |
| `mmv.ha.pgb.<örnek>_istemci_aktif` / `_istemci_bekleyen` | arka uca bağlı istemci / arka uç bağlantısı için sırada bekleyen istemci |
| `mmv.ha.pgb.<örnek>_azami_bekleme_ms` | sırada en uzun bekleyen istemcinin bekleme süresi (ms) |
| `mmv.ha.pgb.<örnek>_sunucu_aktif` / `_sunucu_bosta` / `_sunucu_giris` | arka uç bağlantıları: kullanımda / boşta / giriş aşamasında |
| `mmv.ha.pgb.<örnek>_havuz_sayisi` | havuz (veritabanı x kullanıcı) sayısı; yönetim konsolunun kendi havuzu sayılmaz |
| `mmv.ha.pgb.<örnek>_istemci_kullanilan` / `_istemci_doluluk_binde` | bağlı istemci sayısı (toplayıcının kendi bağlantısı dahil) / `max_client_conn` sınırına oranı (binde) |
| `mmv.ha.pgb.<örnek>_db_doluluk_binde` | en dolu veritabanının arka uç bağlantısı / `max_db_connections` (binde) |
| `mmv.ha.pgb.<örnek>_toplam_islem` / `_toplam_sorgu` | birikimli işlem ve sorgu sayısı (sayaç) |
| `mmv.ha.pgb.<örnek>_toplam_bekleme_us` / `_toplam_islem_us` | birikimli havuz bekleme süresi ve işlem süresi (mikrosaniye, sayaç) |

| Alarm | Seviye | Koşul |
|---|---|---|
| PgBouncer yönetim konsolu yanıt vermiyor | kritik | `erisim` 2 dk boyunca 0 |
| PgBouncer istemci bekleme süresi yüksek | kritik | en uzun bekleme 5000 ms'yi aşar, 1 dk (`izleme_esik_pgb_bekleme_ms`) |
| PgBouncer havuzunda istemci bekliyor | uyarı | bekleyen istemci 5 dk boyunca 0'dan büyük |
| PgBouncer istemci sınırı doluyor | uyarı | bağlı istemci / `max_client_conn` 0,8'i aşar, 5 dk (`izleme_esik_pgb_istemci_doluluk`) |
| PgBouncer arka uç bağlantı sınırı doluyor | uyarı | arka uç bağlantısı / `max_db_connections` 0,9'u aşar, 5 dk (`izleme_esik_pgb_havuz_doluluk`) |
| PgBouncer durum metriği güncellenmiyor | uyarı | güncel metrik veren düğüm sayısı beklenenden az, 5 dk |

Laboratuvar sınaması: bir yük dengeleyici üzerinden 40 sn süren tek sorgu açıldı; havuz sayısı 1, aktif istemci
1, aktif arka uç bağlantısı 1, doluluk binde 16 (1 / 62) okundu. Aynı düğümde okuma örneğinin süreci
donduruldu (`kill -STOP`); toplayıcı 10 sn sonra "konsoluna erişilemiyor" yazdı, alarm 3 dk 21 sn sonra çaldı,
süreç 3 dk 23 sn sonra sürdürüldü; VIP yerinden oynamadı. Bekleme ve doluluk alarmları gerçek yük altında sınanmadı
(havuzu dolduracak yük üretilmedi).

**İşletim sistemi katmanı: disk, swap, ağ kartı, dosya sistemi, TCP:** panoda "Disk (aygıt
başına)", "Bellek ve swap", "Saat ve sertifika" ve "Ağ (kart başına)" satırları vardır. Metrikler sunucularda
zaten bulunan PCP çekirdek sayaçlarıdır; yeni ajan kurulmaz, mevcut 60 saniyelik pmproxy isteğine ad eklenir.

**Yük uyarısı:** istek büyür. Laboratuvar ölçümü: yük dengeleyicide (1 disk) ek 77 seri / 21 KB / 42-45 ms;
Veritabanı düğümünde (3 disk, 11 bölüm) isteğin tamamı 150 seri / 39 KB / 76-85 ms (dakikada bir). Seri sayısı disk ve
bölüm sayısıyla artar (aygıt başına 8, bölüm başına 3, ağ kartı başına 9). Bu adlarla küme toplamı 702 seriden 1451 seriye
çıkar (6 sunucu). 2000 sunucu için kabaca 300-500 bin seri eder; izleme sunucusunun bu ölçekteki
boyutlandırması **ölçülmedi**. Çok diskli ya da çok bölümlü sunucuda istek süresi **bilinmiyor**: çalışan sistemde önce
tek sunucuda ölçülmelidir.

| Alarm | Seviye | Koşul |
|---|---|---|
| Dosya sistemi 24 saat içinde dolacak | kritik | son 6 saatin eğilimiyle 24 saat sonraki doluluk %100'ü geçer (yalnız %60 üstü bölümde), 30 dk |
| Dosya sistemi salt okunur duruma geçti | kritik | herhangi bir bölüm, 1 dk |
| OOM killer devrede | kritik | son 10 dk içinde çekirdek süreç öldürdü |
| Ağ kartı kapalı | kritik | bir arayüz 1 dk boyunca kapalı (lo sayılmaz) |
| TCP dinleme kuyruğu taşıyor | kritik | taşma sayacı 5 dk boyunca artıyor |
| inode tükeniyor | uyarı | inode doluluğu %80'i aşar, 10 dk |
| Disk doydu | uyarı | meşgul oranı 0,9'u aşar, 15 dk |
| Disk gecikmesi yükseldi | uyarı | işlem başına ortalama 100 ms'yi aşar, 10 dk |
| Swap kullanılıyor / swap'a sürekli yazma var | uyarı | kullanılan swap %25'i aşar ya da 15 dk boyunca yazma var |
| Ağ arayüzünde hata oranı yüksek | uyarı | (hata + düşen paket) / paket %1'i aşar, 10 dk; yalnız saniyede 100 paketten çok taşıyan kartta |
| TCP yeniden iletim oranı yüksek | uyarı | %2'yi aşar, 15 dk |
| Açık dosya sayısı sınıra yaklaşıyor | uyarı | sınırın %80'i, 10 dk |
| Sunucu yeniden başladı | uyarı | çalışma süresi 10 dakikadan az |

Laboratuvar gözlemleri: disk meşguliyeti %0,1'in altında, gecikme 0,8-1,4 ms, inode en çok %0,35, TCP
yeniden iletim 0. Altı sunucunun hepsinde sanal ağ kartlarında gelen hata ve gelen düşen paket sayaçları
sürekli 0,4-0,5 adet/sn arttı: sanal köprüden gelip çekirdeğin işlemediği çerçeveler (ortamdan kaynaklanan sabit taban değer).
Bu taban değer düşük trafikli kartta %1,2 oran verip yanlış alarma yol açtığı için alarm yalnız saniyede 100 paketten
çok taşıyan kartta değerlendirilir. Swap alanı olmayan sunucuda panel 0 gösterir. Bu alarmlar yük
üretilerek sınanmadı; ifadeleri Prometheus'ta laboratuvar verisiyle doğrulandı.

**Saat eşitlemesi ve sertifika bitişi (mmv.ha.sistem.*):** her sunucuda `ha-metrik-yayinci`
yayınlar.

- **Saat:** çekirdekten okunur (`adjtimex`, salt okuma; `chronyc` çağrılmaz). `saat_esitli` çekirdeğin eşitlik
  işaretidir; `saat_azami_hata_us` çekirdeğin saat hata sınırıdır. chrony saati kendisi yönettiği için çekirdeğin
  "sapma" alanı hep 0 kalır ve kullanılmaz (laboratuvarda ölçüldü). Hata sınırı her eşitlemede küçülür (laboratuvar: 5-6 ms),
  eşitleme durunca saniyede 0,5 ms büyür: chronyd durursa ya da zaman sunucusuna ulaşamazsa yaklaşık 30 dakikada
  1 saniye eşiğini geçer. Çekirdek eşitlik işaretini ancak yaklaşık 9 saat sonra kaldırır.
- **Sertifika:** sertifika dizinleri (`/etc/<servis>/tls`, 0750) yalnız servis kullanıcılarına açıktır; `pcp`
  kullanıcısını bu gruplara eklemek özel anahtarları da açardı. Bu yüzden bitiş tarihlerini ayrı küçük bir servis
  okur: `ha-sertifika-durum` yalnız dosya okuma yetkisiyle (`CAP_DAC_READ_SEARCH`; ağ yok, sistem salt okunur)
  çalışır, 6 saatte bir `/etc/*/tls/*.crt` dosyalarını okur ve özetini `/run/ha-sertifika-durum/durum` dosyasına
  yazar. `openssl` çağrılmaz, alt süreç yoktur. Laboratuvar ölçümü: süreç belleği 6,7 MB; sunucu başına 2-6 dosya.
  Desenler: `izleme_sertifika_desenleri`.

| Alarm | Seviye | Koşul |
|---|---|---|
| Sertifika bitmek üzere | kritik | en yakın bitişe 7 günden az kaldı |
| Sertifika bitiş tarihi yaklaşıyor | uyarı | en yakın bitişe 30 günden az kaldı |
| Sertifika dosyası okunamıyor | uyarı | okunamayan dosya var ya da hiç sertifika bulunamadı, 30 dk |
| Sunucu saati eşitlenmiyor | uyarı | çekirdek eşitlik işareti 15 dk boyunca yok |
| Sunucu saati eşitlenemiyor (hata sınırı büyüyor) | uyarı | hata sınırı 1 saniyeyi aşar, 5 dk |
| Saat ve sertifika durum metriği güncellenmiyor | uyarı | güncel metrik veren sunucu sayısı beklenenden az, 5 dk |

Laboratuvarda okunan: en yakın sertifika bitişi 748-770 gün (`openssl x509 -enddate` ile karşılaştırıldı),
saat hata sınırı 4,6-6,0 ms. Saat alarmları chronyd durdurularak sınanmadı.

**Merkezi PCP arşivi (isteğe bağlı):** küme sunucularının PCP arşivi merkezi bir pmlogger sunucusunda da
toplanabilir. Yöntem, verinin merkezden çekilmesidir:
merkezdeki pmlogger sunucunun pmcd'sine (44321/tcp) bağlanır; sunucuda yeni servis kurulmaz,
yerel pmlogger çalışmaya ve 28 gün saklamaya devam eder (ağ kesintisinde merkezdeki boşluğu kapatır).

- Güvenlik duvarı kuralı bu projeden gelir (`izleme_pmlogger_kaynaklari`: merkezi pmlogger'ın kaynak adresleri).
  Merkezdeki pmlogger kaydı bu projenin kapsamı dışındadır; merkez sunucunun kendi yönetim yöntemiyle yapılır.
- **Merkez de daraltılmış listeyi kullanmalıdır.** Bu sunucular yerelde daraltılmış listeyi
  (`/etc/pcp/pmlogger/config.patroni-ha`; 242-291 metrik) kullanır. Merkezde paket varsayılanı `config.default`
  (yaklaşık 1420 metrik; zoneinfo, buddyinfo, süreç başına bellek) yerine aynı dosya kullanılır.
- Yerel saklamanın (`-k 28`) sahibi bu projedir; merkez kaydı ona dokunmamalıdır.
- **Yük:** merkez, yereldeki listeyi sunucudan ikinci kez okur; etkisi ölçülmedi. Geniş varsayılan listeyle
  çekmek bu yükü büyütür.
- Kaynak adresi değişikliği: rol, `izleme_pmlogger_kaynaklari` listesinden çıkarılan adresin kuralını
  kendiliğinden silmez; kaldırma komutu:
  `firewall-cmd --permanent --zone=public --remove-rich-rule='rule family="ipv4" source address="<ip>/32" port port="44321" protocol="tcp" accept'`
  ve aynısı `--permanent` olmadan.

**Bu kapsamda izlenmeyenler (bilinen sınırlar):** etcd'nin kendi metrikleri (lider, diske eşitleme süresi, veritabanı boyutu),
PostgreSQL ayrıntıları (bağlantı sınırına oran, uzun işlemler, kilitler, replikasyon slotları), keepalived VRRP
durumu, başarısız systemd birimleri ve AIDE denetim sonucu.

**Alarm e-postası:** `izleme_merkez_alarm_eposta` doluysa küme kendi bildirim hedefini (`patroni-<küme>`)
kullanır ve posta konusu `[FIRING:1] Patroni izleme [<küme>] - <alarm>` olur. Hedef ve kuralların ona
bağlanması kümenin kendi alarm dosyasındadır; izleme sunucusunun ortak yönlendirme politikasına dokunulmaz.
Değişken boşsa sunucunun varsayılan hedefi geçerlidir. Gönderen adı sunucunun genel SMTP ayarından gelir.
Bildirim sıklığı: kritik 10 sn bekleme / 1 saatte bir tekrar, uyarı 30 sn / 4 saatte bir.

```bash
# Hedef taraf (güvenlik duvarı kuralları + yayıncı)
ansible-playbook playbooks/04-pcp-setup.yml --tags izleme
# Merkez kaydı (hedefler, pano, alarm kuralları) - önce deneme çalıştırması (--check)
ansible-playbook playbooks/22-grafana-izleme.yml --check --diff
ansible-playbook playbooks/22-grafana-izleme.yml

# Düğümde elle bakış
pminfo -f mmv.ha
cat /run/pg-arsiv-bekcisi/durum
curl -s 'http://127.0.0.1:44322/metrics?names=mmv.ha' | grep -v '^#'
```

İzleme sunucusunda yalnız `patroni-<küme>` adlı dosyalar bu projeye aittir (`/etc/prometheus/scrape.d/`,
`/etc/prometheus/tls/`, `/etc/grafana/provisioning/alerting/`, `/var/lib/grafana/dashboards-patroni/`).
Hazırlama (provisioning) dosyası değişince Grafana yeniden BAŞLATILMAZ, dosyalar yeniden okutulur (yeniden
okutma başarısız olursa yedek yol olarak yeniden başlatılır). Kayıt, hiçbir dosya yazmadan önce izleme
sunucusundan her hedefe tek salt okunur istek gönderir: bir hedef HTTP 200 vermezse çalıştırma durur,
hedef düzeltilip çalıştırma yinelenir. Pano: "Patroni Izleme" klasörü,
"Patroni kume izleme"; içerik `tools/grafana-pano-uret.py` ile üretilir.

Alarm kuralları (küme başına 53; başlıcaları): izleme hedefi kaybı, lider sayısı, PostgreSQL kapalı, replika akmıyor,
replika gecikmesi, lider değişti, etcd görülmedi, bekleyen yeniden başlatma, bakım kipi, arşiv takılı, depo WAL
gecikmesi, son yedek yaşı, son tam yedek yaşı, depo durumu, arşiv ve yedek durum metriği güncel değil (iki kural), dosya sistemi doluluğu, bellek
baskısı, HAProxy yazma havuzunda sağlıklı sunucu yok. Eşikler: `roles/izleme_merkez_kaydi/defaults/main.yml`.

## 13. OS Performans Ayarları (pg_tune + auto_tune)

### 13.0 auto_tune - Donanım Bazlı Otomatik Parametre Hesaplama

`auto_tune` rolü kurulumun başında **her zaman** çalışır (`tags: always`). Sunucunun gerçek RAM ve vCPU sayısını okur, PostgreSQL + HAProxy için en uygun değerleri hesaplar ve `set_fact` ile sonraki rollere iletir.

**Küme geneli değerler en küçük düğüme göre hesaplanır.** PostgreSQL parametrelerinin çoğu DCS'e yazılır ve bütün
üyelerde aynı değerle geçerlidir. Veritabanı düğümleri özdeş değilse `auto_tune` kümenin en küçük belleğini ve vCPU
sayısını esas alır; böylece sonuç kümeyi hangi düğümün başlattığına bağlı kalmaz ve hiçbir üyede belleği aşmaz.
Laboratuvarda yaşanan örnek: 15732 / 15732 / 16059 MB'lik düğümlerde kümeyi büyük düğüm başlatınca `10-dcs-guncelle.yml`
deneme çalıştırması 4 fark göstermişti (`shared_buffers` 4014MB ile 3933MB). Çalıştırma `--limit` ile daraltılmışsa öbür
üyelerin donanımı da okunur (salt okunur). Eski davranış: `auto_tune_kume_en_kucuk: false`.

```bash
# Hesaplanan değerleri GÖRMEK (değişiklik yapmadan):
ansible-playbook playbooks/patroni-infra-kur.yml --tags auto_tune --check

# Çıktı örneği (256GB RAM / 32 vCPU):
# "shared_buffers         → 64GB"
# "effective_cache_size   → 192GB"
# "work_mem               → 81MB"
# "maintenance_work_mem   → 2GB"
# "max_worker_processes   → 32"
# "autovacuum_max_workers → 8"
# "haproxy_nbthread       → 8"
# "haproxy_maxconn        → 16000"
# "pgbouncer_max_client_conn   → 10000"
```

**Hesaplama formülleri:**

| Parametre | Formül |
|-----------|--------|
| `shared_buffers` | RAM x 0.25 |
| `effective_cache_size` | RAM x 0.75 |
| `work_mem` | shared_buffers / (max_connections x 4), en çok 256MB |
| `maintenance_work_mem` | min(2GB, RAM x 0.05) |
| `wal_buffers` | min(128MB, shared_buffers x 2%) |
| `max_wal_size` | max(4GB, RAM x 6.25%) |
| `max_worker_processes` | vCPU |
| `max_parallel_workers` | max(2, vCPU / 2) |
| `autovacuum_max_workers` | max(3, min(8, vCPU / 4)) |
| `haproxy_nbthread` | max(2, min(8, vCPU / 4)) |
| `haproxy_maxconn` | nbthread x 2000 |
| `pgbouncer_max_client_conn` | max(1000, min(10000, nbthread x 1500)) |

**Kurulum raporunda görme:** Her kurulum raporunun (`reports/patroni-kurulum-*.txt`, `reports/haproxy-kurulum-*.txt`) sonunda `AUTO-TUNE RAPORU` bölümü vardır. Her parametre için:
- Tespit edilen donanım (vCPU + RAM)
- Hesaplanan değer
- Formül açıklaması
- Neden o değerin seçildiği

**Kapatmak (elle sabit değer kullanmak için):**

```yaml
# inventory/group_vars/all/vars.yml
auto_tune_enabled: false

# Ardından BÖLÜM E değerlerini elle düzenleyin:
pg_shared_buffers: "32GB"
pg_work_mem: "64MB"
# ...
```

**Formül oranlarını değiştirmek:**

```yaml
# inventory/group_vars/all/vars.yml (veya host_vars/<host>.yml)
# roles/auto_tune/defaults/main.yml değerlerinin yerine geçer:
auto_tune_shared_buffers_ratio: 0.20    # %25 yerine %20 (başka işlemler için RAM bırak)
auto_tune_work_mem_max_mb: 512          # 256MB üst sınırını artır
auto_tune_haproxy_thread_divisor: 6     # vCPU/6 iş parçacığı (daha az)
auto_tune_maintenance_work_mem_max_mb: 4096  # en çok 4GB (büyük indeks yeniden oluşturma)
```

**Yeniden hesapla ve uygula (donanım değişikliğinden sonra):**

```bash
# Tüm parametreleri yeniden hesapla + uygula
ansible-playbook playbooks/patroni-infra-kur.yml --tags pg_tune,patroni

# Sadece HAProxy/PgBouncer için
ansible-playbook playbooks/02-haproxy.yml --tags haproxy,pgbouncer
```

> **UYARI:** `patroni-infra-kur.yml --tags pg_tune,patroni` ve `02-haproxy.yml --tags haproxy,pgbouncer` - çalışan
> sunucularda sysctl/OS ayarlarını, `patroni.yml`, HAProxy ve PgBouncer yapılandırmasını değiştirir; servislerin
> yeniden yüklenmesine ya da yeniden başlatılmasına ve bağlantı kesintisine yol açıp açmadığı ölçülmedi
> (etkisi bilinmiyor). Canlı sistemde onaysız çalıştırmayın.

> **DİKKAT - çalışan kümede PostgreSQL parametreleri:** `--tags patroni`
> yalnızca `patroni.yml` dosyasını günceller; `bootstrap.dcs` bölümü DCS'e
> **yalnızca ilk kurulumda (bootstrap)** yazıldığı için yeni auto_tune değerleri çalışan
> kümenin PostgreSQL parametrelerine YANSIMAZ (sessizce oluşan fark). Çalışan kümeye
> uygulamak için ayrıca DCS'in güncellenmesi gerekir (bkz. bölüm 17.5):
>
> ```bash
> ansible-playbook playbooks/10-dcs-guncelle.yml                    # deneme: farkı gör
> ansible-playbook playbooks/10-dcs-guncelle.yml -e dcs_apply=true  # uygula
> ```
>
> **UYARI:** `10-dcs-guncelle.yml -e dcs_apply=true` - yeniden başlatma gerektiren parametrelerde lider değişimi içeren
> sıralı yeniden başlatma yapar (bkz. 13.0b); PostgreSQL bağlantıları kesilir, lider değişir. Kesinti süresi burada
> ölçülmedi. Canlı sistemde onaysız çalıştırmayın.

---

`pg_tune` rolünün uyguladığı işletim sistemi ayarları.

### 13.0b Bellek değişimi - artış/azalış güvenli mi?

Kurulum ve yapılandırma bellekten **otomatik** türetilir (auto_tune).

| Durum | Ne olur | Ne yapılır |
|---|---|---|
| Yeni kurulum (herhangi bir bellek) | shared_buffers, hugepages, work_mem, bakım belleği bellekle orantılı; **bağlantı üst sınırı**, yoğun yükte ayrılan bellek (commit) CommitLimit'in %90'ını aşmayacak şekilde otomatik belirlenir - CommitLimit = (RAM - HugeTLB) x %90 + swap (laboratuvar, 4 GB swap ile: 8 GB için yaklaşık 170, 16 GB ve üstü için 250) | - |
| Kurulumdan sonra bellek **azaldı** | ayarlar eski belleğe göre kalır; ayrılan belleğin (commit) sınırı aşma riski doğar | `01-patroni` + `10-dcs-guncelle -e dcs_apply=true` (lider değişimi içeren sıralı yeniden başlatma; max_connections düşürülürken önce lider), ardından `02-haproxy` (yük dengeleyici kotaları çalışan kümenin max_connections değerinden türetilir) |
| Kurulumdan sonra bellek **arttı** | kapasite kullanılmaz | aynı adımlar |

Ayarın yapıldığı andaki bellek her düğümde `/etc/patroni-kurulum/auto-tune.json` dosyasındadır. Yük dengeleyici
kotaları (HAProxy sunucu tavanı, PgBouncer havuzu) sabit değişkenden değil **çalışan**
PostgreSQL'in `max_connections` değerinden türetilir; böylece iki taraf birbirinden farklılaşmaz.

### 13.1 Mevcut Ayarları Doğrulama

```bash
# sysctl dosyası
cat /etc/sysctl.d/90-postgresql.conf

# THP kipi
cat /sys/kernel/mm/transparent_hugepage/enabled
# Beklenen: always madvise [never], yani [never] seçili olmalı

# G/Ç zamanlayıcısı (I/O scheduler; tüm diskler)
for dev in $(lsblk -d -o NAME -n); do
  echo -n "$dev: "
  cat /sys/block/$dev/queue/scheduler 2>/dev/null || echo "N/A"
done

# Huge pages
grep -E "HugePages_Total|HugePages_Free|Hugepagesize" /proc/meminfo

# PAM limitleri
cat /etc/security/limits.d/20-postgresql.conf
```

### 13.2 Huge Pages - Manuel Ayar

```bash
# Gerekli sayıyı hesapla
# shared_buffers=1GB, huge_page_size=2MB
# 1024MB / 2MB x 1.15 = 590 huge page

# Geçici
echo 600 > /proc/sys/vm/nr_hugepages

# Kalıcı (ansible)
# inventory/group_vars/all/vars.yml:
#   pg_os_nr_hugepages: 600
ansible-playbook playbooks/patroni-infra-kur.yml --tags pg_tune

# PostgreSQL'in huge page kullandığını doğrula
grep HugePages /proc/meminfo
# HugePages_Total: 600
# HugePages_Free:  540  (PostgreSQL 60 huge page kullanıyor)
```

> **UYARI:** `echo N > /proc/sys/vm/nr_hugepages` ve `--tags pg_tune` - çalışan sistemde huge page ayırır; ayrılan
> bellek diğer süreçlerin kullanımından çıkar ve çekirdek bitişik bellek ararken gecikme yaşanabilir. Etkisi
> ölçülmedi (etkisi bilinmiyor). Canlı sistemde onaysız çalıştırmayın.

### 13.3 I/O Scheduler Değişikliği

```bash
# Geçici (yeniden başlatmaya kadar)
echo "none" > /sys/block/vdb/queue/scheduler  # NVMe için

# Kalıcı (udev + ansible)
# inventory/group_vars/all/vars.yml:
#   pg_os_io_scheduler: "none"
ansible-playbook playbooks/patroni-infra-kur.yml --tags pg_tune
```

> **UYARI:** `echo "none" > /sys/block/<aygıt>/queue/scheduler` - çalışan diskin G/Ç zamanlayıcısını yük altında
> değiştirir; G/Ç gecikmesine etkisi ölçülmedi (etkisi bilinmiyor). Canlı sistemde onaysız çalıştırmayın.

### 13.4 vm.swappiness

```bash
sysctl vm.swappiness     # 1 olmalı - TÜM sunucularda (veritabanı + yük dengeleyici + yedek), kesin kural

# PostgreSQL için en kritik ayar: swap kullanımı G/Ç gecikmesini artırır
# 0: swap kullanma (OOM riski), 1: son çare olarak kullan (önerilen)
```

---

## 14. Log Yönetimi

### 14.1 HA Servisleri

```bash
# Patroni düğümlerinde
journalctl -u patroni -u etcd --since "1 hour ago"

# HAProxy düğümlerinde
journalctl -u haproxy -u keepalived -u pgbouncer --since "1 hour ago"

# Kritik seviye (tüm sistemde)
journalctl -p crit..emerg --since "24 hours ago"

# Belirli olayı arama
journalctl --since "1 week ago" | grep -iE "promoted|failover|FATAL|panic"
```

### 14.2 PostgreSQL 18 Logları

```bash
# Journal üzerinden (varsayılan)
journalctl -u patroni | grep -iE "LOG|ERROR|FATAL|PANIC|checkpoint|replication"

# Doğrudan dosyadan (bu kurulumda log_directory=/var/lib/pgsql/log-audit,
# log_filename=postgresql-%Y-%m-%d.log - pgaudit ile ortak dizin)
ls /var/lib/pgsql/log-audit/
tail -f /var/lib/pgsql/log-audit/postgresql-$(date +%F).log
```

### 14.3 Önemli Log Mesajları

| Mesaj | Anlamı | Yapılacak iş |
|-------|--------|---------|
| `promoted to leader` | Bu düğüm lider oldu | Normal - TL arttı |
| `demoted` | Bu düğüm replikaya düştü | Normal switchover/failover |
| `DCS is not accessible` | etcd'ye erişilemiyor | etcd servisini kontrol et |
| `lost the leader lock` | Lider kilidi kaybedildi | etcd bağlantısını kontrol et |
| `no healthy members` | Sağlıklı replika yok | Replikaları kontrol et |
| `io_uring not available` | io_uring çekirdek desteği yok | `pg_io_method: "worker"` yap |
| `FATAL: database system identifier differs` | Yanlış PGDATA | Yeniden kurma (reinit) gerekebilir |
| `timeline does not match` | TL uyuşmazlığı | Yeniden kurma (reinit) gerekebilir |

### 14.4 Log Rotasyonu

```bash
ls /etc/logrotate.d/haproxy /etc/logrotate.d/pgbouncer

# Elle çalıştır
logrotate -f /etc/logrotate.d/haproxy

# Journal boyut yönetimi
journalctl --disk-usage
journalctl --vacuum-time=30d
journalctl --vacuum-size=500M
```

> **UYARI:** `journalctl --vacuum-time` / `--vacuum-size` - eski journal kayıtlarını kalıcı olarak siler (aşağıdaki
> 8-28 günlük saklama politikasının altına inebilir). `logrotate -f` zorla döndürme yapar; servislere etkisi
> ölçülmedi. Canlı sistemde onaysız çalıştırmayın.

**Journald boyut politikası (`logging` rolü).** `SystemMaxUse`
**yüzde kabul etmez** (systemd 252); değer MiB olarak Ansible'da hesaplanır
ve `/etc/systemd/journald.conf.d/` altına yazılır. Karar, journal dizininin
hangi dosya sistemine düştüğüne bakılarak verilir:

| Yerleşim | Tavan | Not |
|---|---|---|
| `/var/log/journal` **ayrı LV** | alanın **%85**'i (`logging_journald_dedicated_pct`) | Alan yalnız journal'a ait - geniş tutulur |
| `/var/log` veya `/var` ayrı LV, ya da hepsi **root** altında | alanın **%10**'u, en çok `logging_journald_shared_max_mb` (2 GB) | Alan paylaşımlı - `SystemKeepFree` %15 ile birlikte alanı kullanan diğer bileşenler korunur |

**Saklama süresi (proje kuralı):** **en az 8 gün**, alan
yetiyorsa **28 gün** - `MaxRetentionSec=28day` her iki kipte yazılır,
`MaxFileSec=1day` ile her gün ayrı dosyadır (saklama gün sınırında tam dosya
siler). Alt sınır ölçümle doğrulanır: günlük büyüme x 8 gün tavana sığmıyorsa
çalıştırma hata verir (tavan boyuttan türediği için journald aksi halde eski kayıtları
sessizce silip saklama süresini kısaltırdı).

**Sıkıştırma (proje kuralı):** journald'ın **yerleşik** sıkıştırması
yeterlidir (`Compress=yes`, dosyada `COMPRESSED-ZSTD` - kayıtlar yazılırken nesne
düzeyinde sıkıştırılır). Kapanmış günlük dosyaları ayrıca xz/zstd ile sıkıştırılmaz:
journalctl sıkıştırılmış dosyayı okuyamaz, olay incelemesinde kayıt anında okunabilir
olmalıdır. Laboratuvar ölçümü: bir günlük dosya 16 MB (xz ile 2 MB olurdu);
28 günlük veri yaklaşık 450 MB tutar, ayrılmış 2,9 GB LV'nin yaklaşık %15'i. Hesaplanan tavan
`logging_journald_uyari_mb` (256 MB) altına düşerse sağlık raporunda SORUN
olarak görünür; `logging_journald_min_mb` (64 MB) mutlak alt sınırdır.

```bash
# Etkin politika ve fiili kullanım
systemd-analyze cat-config systemd/journald.conf | grep -E "SystemMaxUse|SystemKeepFree|MaxRetentionSec|MaxFileSec"
journalctl --disk-usage
findmnt -no SOURCE,TARGET,SIZE,AVAIL --target /var/log/journal
```

> **`rc.local is not marked executable` gereksiz uyarısı (KB 7047932).** Bu uyarıyı
> `systemd-rc-local-generator` her açılışta yazar. Kurulumda dosya, RHEL'in
> önerdiği yordamla ele alınır ve günlük temiz kalır. Doğrulama:
> `journalctl -t systemd-rc-local-generator -b` çıktısı **boş** olmalıdır
> (günlük taramalarında kaynak süzgeci kullanın; genel `grep rc.local` kendi
> komutunuzu da yakalar).

---

### 14.5 AIDE dosya bütünlüğü (varsayılan açık)

Tüm sunucularda AIDE kuruludur; `aidecheck.timer` her gün sunucuya özgü sabit bir saatte
(01:00 + 0-299 dk; 2000 VM'de dakikada ortalama 6,7 sunucu başlar; sunucular arası çakışma bu düzende
bilinçli olarak kabul edilmiştir) düşük öncelikle
(`Nice=19`, G/Ç `idle`) kontrol eder. Fark yoksa **sessizdir**; fark bulunca çıktı
`journalctl -t aide-check`'e yazılır ve `aidecheck.service` **failed** görünür (merkezi syslog'a da gider).

- **Kapsam dışı** (sürekli değişen veri): PGDATA, WAL, pgBackRest deposu, etcd, `/backup`,
  PCP arşivi, journal, audit günlüğü, `/etc/patroni-kurulum`; olağan işletimde değişen dosyalar olarak root komut
  geçmişi (`/root/.bash_history*`), `/root/.lesshst` ve dnf günlükleri; abonelik yöneticisinin her Satellite
  içerik değişiminde yeniden yazdığı `/etc/yum.repos.d` ve `/etc/pki/entitlement` - `sec_aide_haric_tut`.
  UYARI (etki): `/etc/yum.repos.d` altına elle eklenen ya da değiştirilen depo tanımı AIDE ile yakalanmaz.
- **Karşılaştırma tabanı (baseline) otomatik güncellenir:** kurulum sonunda (13-stack-manifest) ve her yama sonunda
  (19-kontrollu-yama). Böylece projenin kendi meşru değişiklikleri alarm üretmez.
  **Bekleyen fark kuralı:** sunucuda önceki gece taramasından kalan çözülmemiş fark varsa
  (`/var/lib/aide/son-fark.ozet`) bu otomatik güncelleme tabanı DEĞİŞTİRMEZ, uyarı yazar ve çalıştırma sürer; böylece
  incelenmemiş bir fark kurulum ya da yama çalıştırmasıyla sessizce tabana girmez. Bedeli: o sunucuda alarm, fark incelenip
  `23-aide-taban-guncelle.yml` çalıştırılana kadar sürer ve çalıştırmanın kendi değişiklikleri de tabana alınmaz.
- **Onaylı değişiklik işareti:** sistemi değiştiren playbook'lar (00b, 01-04, 07-12, 20, 21) çalıştırma
  aralığını (başlangıç ve bitiş) sunucuya `/var/lib/aide/onayli-degisiklik` olarak yazar. Gece taraması işareti
  görünce tabanı ek okuma yapmadan günceller ve journal'a tek satır yazar (`onayli degisiklik tabana alindi: N kayit`).
  Koşullar: önceki geceden çözülmemiş fark yok; değişen yolların hepsi `aide_taban_beklenen_yollar` içinde
  (`/etc`, `/usr`, `/var/lib/rpm`, `/boot`, `/opt` ve altları); var olan her değişen dosyanın değişme zamanı
  (ctime) bir playbook çalıştırmasının aralığında (10 sn saat payı). Çalıştırma sırasında aynı sunucuda elle yapılan
  değişiklik de bu aralığa düşer; aralık dışındaki ya da önceden alarm vermiş değişiklik onaylı sayılmaz. Koşul tutmazsa
  taban güncellenmez, birim `failed` kalır ve journal'da gerekçe yazar (`onay isareti var ... taban GUNCELLENMEDI`).
  Kabul kayıtları `/var/lib/aide/gece-kabul-<zaman>.log` (0600, en yeni 30).
- **Elle değişiklik ya da işaretin kabul edilmediği fark sonrası** (inceleyip onaylayınca):
  `ansible-playbook playbooks/23-aide-taban-guncelle.yml --limit <grup>` çalıştırılır; bu playbook işareti de siler.
  Elle yapılan işlemler (ör. `sos report`: `/root/.gnupg` ve `/var/log/ipa` bırakır) işaret yazmaz;
  ertesi gece alarm verir, incelenip 23 ile tabana alınır. Fark listesi önce
  `/var/lib/aide/taban-guncelleme-<zaman>.log` dosyasına yazılır; beklenmeyen yol uyarısı çıkarsa kayıt incelenir.
  **Yük uyarısı:** `aide --update` kapsamdaki tüm dosyaları okur ve özetler (CPU + disk okuma, düşük öncelikle).
  Laboratuvar ölçümü 35-38 sn/sunucu; canlı ortam yükü altındaki etkisi bilinmiyor. **Aynı anda yalnız bir sunucuda çalışır** (proje
  kuralı; `serial`/`throttle` 1 sabit, artırılamaz). Bu sınır TEK ÇALIŞTIRMA içindir: AIDE taraması
  yapan iki çalıştırma (ör. iki AWX işi, farklı `--limit`) aynı anda başlatılmaz. Bu ölçüme göre 100-150 sunuculuk
  gruplarda tahmini süre: 100 sunucu yaklaşık 63 dk, 150 sunucu yaklaşık 95 dk.
- **Fark bulunduğunda:** `journalctl -t aide-check --since yesterday` ile değişen dosyaları
  değişiklik kaydıyla karşılaştır; açıklanamıyorsa **güvenlik olayı** olarak ele al.
- Durum: güvenlik raporu (03) ve kurulum sonu raporu (16) "AIDE" bölümü.

```bash
systemctl list-timers aidecheck.timer
systemctl status aidecheck.service --no-pager
journalctl -t aide-check -n 50 --no-pager
```

## 15. Kaynak İzleme ve cgroup Limitleri

### 15.1 Anlık Kaynak Kullanımı

```bash
infra-mem      # Bellek özeti
infra-cpu      # CPU yükü
infra-services # HA servis durumları

# Servis bazında kaynak
systemctl status patroni   # Memory: ve CPU: gösterir

# Gerçek zamanlı
top    # veya htop (dnf install htop)
iotop  # Disk I/O (dnf install iotop)
```

### 15.2 cgroup Limitlerini Kontrol (katmanlı)

```bash
infra-cgroup   # user.slice limitleri (takma ad)

# KENDİ kişisel limitiniz ve anlık kullanımınız (Memory high/max + Tasks görünür)
systemctl status user-$(id -u).slice

# Toplam üst sınır (tüm kullanıcıların toplamı)
systemctl show user.slice -p CPUQuota,CPUWeight,MemoryMax,TasksMax
cat /etc/systemd/system/user.slice.d/10-limits.conf

# Kullanıcı başına şablon (her UID'ye otomatik uygulanır)
cat /etc/systemd/system/user-.slice.d/50-user-limits.conf
# Root muafiyeti
cat /etc/systemd/system/user-0.slice.d/90-root-exempt.conf

# Doğrudan çekirdekten (kişisel slice)
cat /sys/fs/cgroup/user.slice/user-$(id -u).slice/memory.max
cat /sys/fs/cgroup/user.slice/user-$(id -u).slice/memory.current
cat /sys/fs/cgroup/user.slice/user-$(id -u).slice/memory.events  # high=yavaşlatma (throttle), oom_kill

# Anlık slice tüketimi
systemd-cgtop
```

### 15.3 Kullanıcı Bellek Limitleri (katmanlı - kullanıcı-başına)

Limitler kullanıcı başınadır (`user-.slice.d` şablonu sayesinde her UID otomatik kapsanır;
LDAP/SSSD'den gelen yüksek UID'ler dahil). Root (`user-0.slice`) muaftır. `user.slice`
toplamı yalnızca son önlemdir ve kullanıcı başına limitten büyüktür - bir
kullanıcı limitini doldursa da root'a ve diğer kullanıcılara pay kalır.

| RAM | Kullanıcı başına soft (yavaşlatma) / hard (OOM) | user.slice TOPLAM (hard) |
|-----|-----------------------------------------------|--------------------------|
| 4 GB ve altı | 512M / 768M | 1536M |
| > 4 GB | 768M / 1G | 3G |

```bash
# Limiti değiştirmek için
# inventory/group_vars/all/vars.yml:
#   user_slice_user_memory_max: "2G"      # kullanıcı başına hard
#   user_slice_user_memory_high: "1600M"  # kullanıcı başına soft
#   user_slice_memory_max: "6G"           # toplam (her zaman kullanıcı başına limitten büyük)
ansible-playbook playbooks/patroni-infra-kur.yml --tags limits
systemctl status user-$(id -u).slice      # kişisel limit + anlık kullanım
```

### 15.4 OOM Koruması Hiyerarşisi

| Bileşen | OOM Skoru | Sonuç |
|---------|-----------|-------|
| etcd, patroni, haproxy, keepalived, pgbouncer | -1000 | OOM Killer asla seçmez |
| sshd (dinleyici) | -1000 | Yönetim erişimi korunur |
| Root oturumu (kabuk + alt süreçleri) | 0 | Normal |
| Root dışı oturum (kabuk + alt süreçleri) | +500 | Bellek baskısında ilk öldürülecek aday |

> **Oturum skoru nasıl verilir.** **Tüm SSH oturumları sshd'den -1000 miras
> alır**; müdahale edilmezse OOM'a karşı tam bağışık kalır (laboratuvarda ölçüldü). Değer bu yüzden oturum kabuğunda
> `/etc/profile.d/zz-oom-skor.sh` ile **yükseltilir** (süreç kendi değerini ayrıcalıksız
> yükseltebilir). Kapsam: oturum açma (login) kabukları ve `ssh host komut` (bash). Ansible'ın `/bin/sh -c`
> komutları kapsam dışıdır.
> **Sınır:** çekirdek sürecin miras aldığı en düşük değere (-1000) geri inmesine izin verir.
> Bu nedenle bu ayar yalnız kazara bellek tüketimine karşı bir önceliklendirmedir, kötü niyetli kullanıcıya karşı sınır değildir; o sınır
> `user-*.slice` MemoryMax/TasksMax değerleridir.

```bash
# Oturum skoru (root dışı kullanıcıda 500, root'ta 0 beklenir)
cat /proc/self/oom_score_adj
# OOM skoru kontrolü
for svc in etcd patroni; do
  pid=$(systemctl show $svc -p MainPID | cut -d= -f2)
  echo "$svc (PID $pid): $(cat /proc/$pid/oom_score_adj)"
done
```

### 15.5 OOM Kill Sonrası

```bash
infra-oom-check
dmesg | grep "oom_kill" | tail -20

# Kişisel slice limiti yüzünden öldürüldüyse: root muaftır - root ile çalıştırmak
# genellikle yeterli. Root olmayan tek seferlik iş için geçici kapsam (scope):
systemd-run --scope --uid=0 -p MemoryMax=infinity -- <komut>

# Kalıcı: kullanıcı başına limiti artır (toplamı da büyütün - toplam, kullanıcı başına limitten büyük olmalı)
# inventory/group_vars/all/vars.yml içinde:
#   user_slice_user_memory_max: "2G"
#   user_slice_memory_max: "6G"
ansible-playbook playbooks/patroni-infra-kur.yml --tags limits
```

> **UYARI:** `systemd-run --scope --uid=0 -p MemoryMax=infinity` - komutu bellek sınırı olmadan çalıştırır; sınırsız
> bellek tüketimi sistemde bellek baskısına ve OOM'a yol açabilir. Etkisi ölçülmedi (etkisi bilinmiyor).
> Canlı sistemde onaysız çalıştırmayın.

### 15.6 Swap Yönetimi

> **UYARI:** `swapoff -a` - swap'taki tüm sayfaları belleğe geri çeker; yoğun G/Ç üretir, bellek yetmezse OOM'a yol
> açar (süresi ve etkisi ölçülmedi). `sed -i '/\bswap\b/d' /etc/fstab` swap'ı kalıcı olarak kaldırır.
> `sysctl -w vm.swappiness=...` çekirdek bellek davranışını anında değiştirir (etkisi bilinmiyor).
> Canlı sistemde onaysız çalıştırmayın.

```bash
# Swap durumu
swapon --show
free -h

# Swappiness değeri (çekirdek parametresi)
sysctl vm.swappiness
# TÜM sunucularda 1 olmalı (kesin kural; security + pg_tune + tuned profili)
# 0: swap kullanma (OOM riski yüksek)
# 1: son çare olarak kullan (PostgreSQL ortamları için önerilen)
# 10 ve üstü: swap daha çok kullanılır (varsayılan 60 - canlı ortam için uygun değil)

# Geçici swappiness değişikliği (yeniden başlatmaya kadar geçerli)
sysctl -w vm.swappiness=1

# Kalıcı düzeltme - dosyalar Ansible yönetimindedir; elle YAZMAYIN
# (echo > 90-postgresql.conf dosyadaki diğer tüm ayarları siler).
# Sapma varsa güvenlik rolünü çalıştırın: çakışan tanımı yoruma alır,
# 80-ha-security.conf'u yeniden yazar ve etkin değeri doğrular:
#   ansible-playbook -i inventory/infra.yml playbooks/03-security.yml --tags sysctl

# Swap kullanımını anlık izle
watch -n 2 free -h

# Hangi süreçler swap kullanıyor?
for pid in $(ls /proc | grep '^[0-9]'); do
  swap=$(grep VmSwap /proc/$pid/status 2>/dev/null | awk '{print $2}')
  if [ -n "$swap" ] && [ "$swap" -gt 0 ] 2>/dev/null; then
    comm=$(cat /proc/$pid/comm 2>/dev/null)
    echo "$pid ($comm): ${swap} kB"
  fi
done | sort -t: -k2 -rn | head -10

# user.slice'ta swap engeli (canlı ortamda tercih edilir)
# /etc/systemd/system/user.slice.d/10-limits.conf:
# MemorySwapMax=0   (SSH kullanıcı oturumları için swap yok)

# Geçici swap kapatma (dikkatli kullanın - OOM riski)
swapoff -a

# Swap'ı yeniden etkinleştir
swapon -a

# /etc/fstab'dan swap satırını kaldır (kalıcı olarak devre dışı bırakır)
sed -i '/\bswap\b/d' /etc/fstab
```

---

## 16. Yedekleme ve Geri Yükleme

### 16.1 etcd Snapshot

```bash
# Elle
etcd-snapshot

# Doğrulama
etcdutl snapshot status /backup/etcd-<tarih>.db --write-out=table   # (etcdctl 3.6+: "snapshot info" yok - `etcdutl` kullanılır)

# Otomatik cron (04:00)
crontab -u etcd -l

# Son anlık görüntüler
ls -lh /backup/etcd-*.db
find /backup -name "etcd-*.db" -mtime +14 -ls
```

### 16.2 etcd Geri Yükleme

**Dikkat:** Yalnız üç üyenin de etcd verisi kullanılamıyorsa uygulanır. İki ya da bir üyenin verisi sağlamsa
geri yükleme yapılmaz; [etcd-aksaklik-giderme-proseduru.md](etcd-aksaklik-giderme-proseduru.md) bölüm 7.5 ve 7.6
uygulanır. Aşağıdaki sıra laboratuvarda (2026-12-08, etcd 3.7.4, Patroni eşzamanlı çoğunluk kipi) baştan sona
uygulanmış ve veri kaybı olmadan tamamlanmıştır; adımların gerekçesi aynı belgenin bölüm 7.7'sindedir.

> **UYARI:** `systemctl stop patroni` - tüm düğümlerde PostgreSQL durur, okuma dahil veritabanı hizmeti tümüyle
> kesilir. `mv /var/lib/etcd/member ...` - etcd verisi devreden çıkar. `etcdutl snapshot restore` - etcd içeriği
> anlık görüntüdeki haline döner. Canlı sistemde onaysız çalıştırmayın.

```bash
# 1. Son lideri belirle: bu satırı yazan ve zaman damgası en yeni olan düğüm (her düğümde çalıştır)
journalctl -u patroni --since "6 hours ago" --no-pager \
  | grep "demoting self because DCS is not accessible and I was a leader" | tail -n 1

# 2. Her düğümde (önce replikalar, en son son lider): servisleri durdur, etcd verisini kenara al
systemctl stop patroni
systemctl stop etcd
systemctl reset-failed etcd
[ -d /var/lib/etcd/member ] && mv /var/lib/etcd/member /var/lib/etcd-member.onceki-$(date +%Y%m%d-%H%M)

# 3. Aynı anlık görüntü dosyasını üç düğüme kopyala, sha256sum ile aynı olduğunu denetle
etcdutl snapshot status /backup/etcd-<tarih>.db --write-out=table

# 4. Her düğümde geri yükle: değerler o düğümün kendi etcd.conf dosyasından okunur
AD=$(awk '/^name:/{print $2}' /etc/etcd/etcd.conf)
KUME=$(awk '/^initial-cluster:/{print $2}' /etc/etcd/etcd.conf)
BELIRTEC=$(awk '/^initial-cluster-token:/{print $2}' /etc/etcd/etcd.conf)
ES=$(awk '/^initial-advertise-peer-urls:/{print $2}' /etc/etcd/etcd.conf)
etcdutl snapshot restore /backup/etcd-<tarih>.db \
  --name "$AD" --initial-cluster "$KUME" --initial-cluster-token "$BELIRTEC" \
  --initial-advertise-peer-urls "$ES" --data-dir /var/lib/etcd
chown -R etcd:etcd /var/lib/etcd
restorecon -R /var/lib/etcd

# 5. Üç düğümde etcd başlat (kısa aralıkla), sağlığı doğrula
systemctl start etcd
etcd-health

# 6. Patroni: önce son liderde, sonra öbür düğümlerde tek tek başlat
systemctl start patroni
pt-list
```

Notlar (laboratuvar gözlemi):

- Geri yükleme `etcdutl` ile yapılır; etcd 3.7'de `etcdctl snapshot restore` yoktur.
- Belirteç ve üye adları kurulumdaki değerlerdir (`<patroni_scope>-etcd`, düğümün tam adı); elle yazılmaz,
  `etcd.conf` dosyasından okunur.
- Anlık görüntüdeki lider kilidi eskimişse `ttl` süresinde (20 sn) kendiliğinden düşer; anahtar silinmez.
- Eşzamanlı çoğunluk kipinde son lider tek başına yükselmez; ikinci düğümde Patroni başlatılınca 2 sn içinde
  lider seçilir.
- Anlık görüntü yoksa boş etcd kümesi `ansible-playbook playbooks/01-patroni.yml --tags etcd` ile kurulur ve
  Patroni önce son liderde başlatılır (aynı belge, bölüm 7.7 adım 3B).

### 16.3 PostgreSQL Yedekleme - pg_basebackup

> **UYARI:** `pg_basebackup --checkpoint=fast` - kaynak düğümde anında checkpoint ve tüm veri dizininin okunması (yoğun IO ve ağ yükü); etkisi ölçülmedi. Canlı sistemde onaysız çalıştırmayın.

```bash
pg_basebackup \
  -h 10.20.0.55 -p 5432 \
  -U replicator \
  -D /backup/pgbase/$(date +%F) \
  -Ft -Xs -P -z --checkpoint=fast
```

### 16.4 pgBackRest (OTOMATİK - 08-backup.yml kurar)

> **ELLE KURMAYIN** - bu altyapı Ansible ile yönetilir:
> envanterde `backup` grubu tanımlıysa `playbooks/08-backup.yml` ayrı bir
> depo sunucusu (`patroni-backup.example.com`, mTLS 8432, aes-256-cbc, backup-standby,
> async archive-push + spool, cron full/diff/check) ve Patroni arşiv
> bütünleştirmesini kurar. Yedek sunucusundaki dosyalar şablondan üretilir - elle yapılan
> düzenlemenin üzerine bir sonraki çalıştırmada yazılır. Yedeksiz kip: backup grubunu
> envanterden çıkarın (bkz. ana README, "Envanter ve yapılandırma").

**Ortak yedek sunucusu:** bir yedek sunucusu birden çok
kümeye hizmet verebilir. Her küme yalnız kendi `<stanza>` (= `patroni_scope`)
adlı dosya ve birimlerine yazar:

| Ne | Yer |
|---|---|
| Ortak ana dosya (kümeye özgü değer ve sır yok) | `/etc/pgbackrest/pgbackrest.conf` |
| Stanza ayarları (depo, şifre, saklama, düğümler) | `/etc/pgbackrest/conf.d/<stanza>.conf` |
| Kümenin TLS sunucusu (port, CA, yetki) | `/etc/pgbackrest/sunucu/<stanza>.conf` |
| Kümenin CA'sı ve sertifikası | `/etc/pgbackrest/tls-<stanza>/` |
| TLS sunucu birimi | `pgbackrest-tls-server@<stanza>.service` |
| Durum yazıcısı | `pg-yedek-durum@<stanza>.service`, `/run/pg-yedek-durum/<stanza>/durum` dosyasına yazar |
| Cron ve günlüğü | `pgbackrest-full/diff/check-<stanza>`, `/var/log/pgbackrest/cron-<stanza>.log` |
| Geri yükleme tatbikatı kaydı | `/etc/pgbackrest/restore-drill-<stanza>.json` |

Her kümenin yedek sunucusundaki TLS portu ayrıdır (`pgbackrest_repo_tls_port`:
8432, 8433, ...); kurulum portun başka stanzaya ait olmadığını denetler.
Eski düzen (tek `pgbackrest.conf`, `pgbackrest-tls-server.service`) başka bir
kümeye aitse ona dokunulmaz; o küme kendi 08 playbook'unu çalıştırınca yeni düzene geçer
(birkaç saniyelik arşiv gönderme hatası, otomatik yeniden deneme). Ortak sunucu
03 ve 19 tarafından yeniden başlatılmaz (`ortak_yedek_reboot_izni=true` ile
izin verilir, süren yedek beklenir); 19 ortak sunucuda `pgbackrest*` paketini
yama kapsamı dışında tutar.

> **UYARI:** `08-backup.yml` (özellikle `-e backup_enabled=false`) - arşiv kipini değiştirir; PostgreSQL'de sıralı yeniden başlatma tetikleyebilir (bkz. bölüm 18.14). `pgbackrest --type=full backup` - yedek süresince yoğun okuma IO'su ve ağ yükü üretir; etkisi ölçülmedi. Canlı sistemde onaysız çalıştırmayın.

```bash
# Kurulum / kip değişimi (açma ve kapatma yönünde de hedef durumu sağlar):
ansible-playbook playbooks/08-backup.yml
ansible-playbook playbooks/08-backup.yml -e backup_enabled=false  # arşivi kapat

# Günlük işletim (DEPO SUNUCUSUNDA, pgbackrest kullanıcısıyla):
sudo -u pgbackrest pgbackrest --stanza=pg-cluster info    # yedek listesi
sudo -u pgbackrest pgbackrest --stanza=pg-cluster check   # arşiv sağlığı
sudo -u pgbackrest pgbackrest --stanza=pg-cluster --type=full backup
cat /var/log/pgbackrest/cron-pg-cluster.log               # zamanlanmış çalıştırmalar (eski düzen: cron.log)
ls /etc/pgbackrest/conf.d/                                # bu sunucudaki stanzalar
systemctl status 'pgbackrest-tls-server@*'                # küme başına TLS sunucuları
```

**Kümeyi ortak yedek sunucusundan çıkarma** (küme kaldırılırken ya da aynı stanza adıyla
sıfırdan yeniden kurulmadan önce; yeni veritabanının sistem kimliği eski yedeklerle uyuşmaz).
DİKKAT: bu kümenin bütün yedekleri kalıcı olarak silinir; öbür stanzalara dokunulmaz.
Laboratuvarda uygulandı (öbür stanzanın dosyaları önce/sonra md5 aynı, `check` geçti).

> **UYARI:** `pgbackrest stanza-delete --force` ve ardındaki `rm` komutları - bu kümenin tüm yedeklerini ve yedek sunucusundaki yapılandırmasını kalıcı olarak siler (geri alınamaz); yanlış stanza adıyla çalıştırılırsa başka bir kümenin yedekleri silinir. Canlı sistemde onaysız çalıştırmayın.

```bash
# YEDEK SUNUCUSUNDA, root. S = çıkarılacak kümenin stanzası, K = onun yedek sunucusundaki portu
S=pg-cluster2; K=8433
systemctl disable --now pgbackrest-tls-server@$S.service pg-yedek-durum@$S.service
sudo -u pgbackrest pgbackrest --stanza=$S stop
sudo -u pgbackrest pgbackrest --stanza=$S stanza-delete --force     # yedekler SİLİNİR
rm -f /etc/pgbackrest/conf.d/$S.conf /etc/pgbackrest/sunucu/$S.conf /etc/pgbackrest/restore-drill-$S.json
rm -rf /etc/pgbackrest/tls-$S
crontab -u pgbackrest -l | grep -v "^#Ansible: pgbackrest-.*-$S\$" | grep -v -- "--stanza=$S " | crontab -u pgbackrest -
firewall-cmd --permanent --list-rich-rules | grep "port=\"$K\""        # bu kümenin düğümleri
#   her biri için: firewall-cmd --permanent --remove-rich-rule='<kural>'; sonra firewall-cmd --reload
# Doğrulama: öbür stanzalar için pgbackrest --stanza=<diğer> check; ha-metrik-yayinci stanza
# listesindeki değişikliği görüp kendiliğinden yeniden kaydolur.
```

**PITR kurtarma tek komut DEĞİLDİR** - Patroni koordinasyonu gerekir
(sırasıyla küme durdurulur, DCS temizlenir, geri yükleme yapılır, pg_ctl ile kurtarma (recovery) tamamlanır ve Patroni başlatılır).
Laboratuvar tatbikatında doğrulanmış adım adım işletim yönergesi (ölçülen RTO 4 dk 03 sn):
`yedekleme-pgbackrest-plani.md` bölüm 7 T2.

---

### 16.5 WAL arşiv bekçisi

**Gözlenen olay (laboratuvar):** toplu kapanma ve açılıştan sonra lider olan düğümün `pg_wal` dizininde eski
zaman çizgisinden kalan bir parça vardı. İlk checkpoint ona yeniden `.ready` yazdı; depoda aynı adla farklı
içerik bulunduğu için pgBackRest `[045] already exists in the repo1 archive with a different checksum` ile
reddetti. Arşivleyici sıradaki ilk parçada takıldı: 12 gün arşiv alınamadı, gece yedekleri `[082]` hatasıyla başarısız oldu.

`pg-arsiv-bekcisi` her veritabanı düğümünde sürekli çalışır (dakikada bir yerel tek SQL). Yalnız şu tür takılmayı kendiliğinden
onarır; koşulların hepsi birlikte sağlanmalıdır:

1. düğüm lider,
2. arşivleyici aynı parçada üç tur üst üste başarısız,
3. parça tam bir WAL parçası (`.partial`, `.history`, `.backup` değil),
4. parçanın zaman çizgisi şimdiki zaman çizgisinden küçük,
5. depo aynı adlı parçayı zaten veriyor (`pgbackrest archive-get` başarılı; repo2 açıksa her iki depo da).

Onarım: `archive_status/<parça>.ready` dosyasının adı `.done` olarak değiştirilir. Dosya silinmez; PostgreSQL onu sonraki checkpoint'te yeniden kullanıma alır.
Bunun dışındaki her takılma için yalnız uyarı verilir (`journalctl -t pg-arsiv-bekcisi`, öncelik err) ve Grafana'da
"WAL arsivleyicisi takili" alarmı üretir.

```bash
journalctl -t pg-arsiv-bekcisi --since -1d          # yalnız durum değişiminde satır vardır
cat /run/pg-arsiv-bekcisi/durum
sudo -u postgres /usr/local/sbin/pg-arsiv-bekcisi.sh --bir-kez --kuru   # yazmadan ne yapacağını söyler
sudo -u postgres psql -XAtc "select last_archived_wal, last_failed_wal, failed_count from pg_stat_archiver"
```

Kendiliğinden onarımı kapatmak: `pgbackrest_arsiv_bekcisi_onar: false` (yalnız uyarır). Saatte en çok beş
onarım yapılır; aşılırsa yalnız uyarı. **Toplu kapanma/açılıştan sonra denetim listesi:** arşivleyici durumu,
son yedek yaşı, `aidecheck.service` sonucu.

## 17. Güncelleme Prosedürleri

### 17.0 Kurulum anı işletim sistemi güncellemesi (otomatik)

Kurulum akışında preflight'tan hemen sonra `00b-kurulum-guncelleme.yml` çalışır: tüm paketler
güncellenir, `needs-restarting -r` gerekli derse düğümler **paralel** yeniden başlatılır
(küme henüz yok), sonuç `/etc/patroni-kurulum/os-guncelleme.json`'a yazılır ve kurulum
sonu raporunda (16) ile güvenlik raporunda (03) gösterilir. **Çalışan/kurulu düğümde
hiçbir şey yapmaz** (HA servisi çalışıyor ya da `stack.json` / `pgbackrest.conf` var) -
çalışan kümede güncelleme yalnız aşağıdaki kontrollü yolla yapılır (lider en son, her adımda sağlık
denetimli, yama sonrası PCP denetimi + AIDE karşılaştırma tabanı güncellemesi dahil).

### 17.1 Sistem Paketi Güncelleme (Rolling)

> **Tercih edilen yol:** `ansible-playbook playbooks/19-kontrollu-yama.yml -e yama_onay=EVET`
> (sıra, sağlık denetimleri, lider en son, yığın paketlerinin dışlanması otomatik).
>
> **Sürüm sabitlemesi yalnız KURULUMDA uygulanır.**
> `pkg_version_pins` kurulumda `pkg_spec` ile paket adına eklenir; sunucuda
> dnf'e kalıcı bir kilit (versionlock/excludepkgs) yazılmaz. Düz `dnf update`
> depodaki en yeni sürümü seçer ve **seri atlayabilir**: laboratuvarda
> bir yük dengeleyicide `pgbouncer` için 1.25.2'den 1.26.0'a yükseltme adayı görüldü.
> Bu yüzden OS güncellemesi **yığın paketlerini dışlayarak** yapılır
> (`yama_yigin_haric`). Yığın bileşenleri 17.2 ve 17.4'teki gibi
> grup grup güncellenir. Güncelleme sonrası sapma denetimi:
> `ansible-playbook playbooks/13-stack-manifest.yml` (veya sağlık raporundaki
> **PKG-01**). Seri değiştirmek isteniyorsa önce laboratuvar doğrulaması, sonra
> `pkg_version_pins` + `expected_pkg_major_versions` güncellenir ve yeni bir
> proje sürümü çıkarılır; sunucuda elle `dnf install <yeni seri>` **yapılmaz**.
>
> Neden dışlanır (özet; ayrıntı `patroni-mimari-ve-guncelleme-rehberi.md`):
> `patroni` RPM'i güncellemede `systemctl try-restart patroni.service`
> çalıştırır (liderde switchover'sız yeniden başlatma); `patroni-etcd` tam
> `patroni` sürümüne, Patroni Python 3.12 modüllerine bağlıdır; pgBackRest
> tüm düğümlerde aynı sürüm olmalıdır.

> **UYARI:** `19-kontrollu-yama.yml`, `dnf update ... && systemctl reboot`, `pt-pause` ve `pt-switchover` - düğümler sırayla yeniden başlatılır, `pt-pause` süresince otomatik failover kapalıdır, switchover yazma kesintisi üretir (laboratuvar ölçümü: bölüm 18.17). Yalnız bakım penceresinde. Canlı sistemde onaysız çalıştırmayın.

```bash
# Dışlama listesi: vars.yml yama_yigin_haric ile AYNI tutulur.
# Tek kaynak vars.yml'dir; 18 = postgres_version. Liste değişirse burası da
# güncellenir (güncel liste: ansible localhost -m debug -a var=yama_yigin_haric)
HARIC="--exclude='patroni*' --exclude='python3.12*' --exclude=py-consul \
  --exclude=python3-ydiff --exclude=python3-psycopg2 --exclude='postgresql18*' \
  --exclude='pgaudit*' --exclude=etcd --exclude='pgbackrest*' \
  --exclude=haproxy --exclude=keepalived --exclude=pgbouncer"

# Önce işlem listesini okuyun (hiçbir şey kurulmaz)
ssh patroni03 "dnf update --assumeno $HARIC"

pt-pause                            # Failover'ı durdur

# Replikalardan başla
ssh patroni03 "dnf update -y $HARIC && systemctl reboot"
# SSH erişiminin dönmesini bekle
ssh patroni03 "systemctl is-active patroni"
pt-list                             # streaming olduğunu doğrula

ssh patroni02 "dnf update -y $HARIC && systemctl reboot"
ssh patroni02 "systemctl is-active patroni"
pt-list

pt-resume                           # Failover'ı aç

# Lider (switchover ile)
pt-switchover
ssh patroni01 "dnf update -y $HARIC && systemctl reboot"
pt-list
```

Dışlama nedeniyle "bağımlılık çözülemedi" çıkarsa `--skip-broken` kullanılmaz;
durum incelenir. Güncellenen kütüphanelerden etkilenen servisleri bulmak için
`needs-restarting -s` **veritabanı düğümünde çalıştırılmaz**: her sürecin
`/proc/<pid>/smaps` dosyasını okur (büyük bellekli PostgreSQL süreçlerinde
`mmap_lock` ve sayfa tablosu dolaşımı; etkisi ölçülmedi). Yeniden
başlatma gerekip gerekmediği için hafif olan `needs-restarting -r` kullanılır.

### 17.2 PostgreSQL Minor Versiyon Güncelleme

> **UYARI:** `systemctl restart patroni` ve `pt-switchover` - PostgreSQL o düğümde yeniden başlar (bağlantılar kopar), switchover yazma kesintisi üretir (laboratuvar ölçümü: bölüm 18.17). Yalnız bakım penceresinde. Canlı sistemde onaysız çalıştırmayın.

```bash
# Mevcut sürüm
sudo -u postgres psql -c "SELECT version();"

# Mevcut paket kontrolü
dnf check-update postgresql18-server

# Sıralı güncelleme
# Grup: postgresql18* + pgaudit* (eklenti sunucuyla aynı anda güncellenir;
# pgaudit kurulu değilse desen boş eşleşir, komut hata vermez)
for node in patroni03 patroni02; do
  ssh $node "dnf update -y 'postgresql18*' 'pgaudit*' && systemctl restart patroni"
  sleep 30
  pt-list
done

# Lider
pt-switchover
ssh patroni01 "dnf update -y 'postgresql18*' 'pgaudit*' && systemctl restart patroni"
pt-list && sudo -u postgres psql -c "SELECT version();"
```

### 17.3 Ansible ile Yapılandırma Güncellemesi

> **UYARI:** `patroni-infra-kur.yml --tags patroni|pg_tune|limits` - çalışan düğümlerde yapılandırma dosyalarını, sysctl ve kaynak limiti ayarlarını değiştirir; servis yeniden yükleme/yeniden başlatma tetikleyebilir. Etkisi ölçülmedi; önce `--check --diff` ile önizleyin. Canlı sistemde onaysız çalıştırmayın.

```bash
# Patroni yapılandırması değişti
ansible-playbook playbooks/patroni-infra-kur.yml --tags patroni

# İşletim sistemi ayarları güncellendi
ansible-playbook playbooks/patroni-infra-kur.yml --tags pg_tune

# Kaynak limitleri değişti
ansible-playbook playbooks/patroni-infra-kur.yml --tags limits

# Tek düğüm
ansible-playbook playbooks/patroni-infra-kur.yml --tags patroni --limit patroni01

# Deneme çalıştırması (önizleme)
ansible-playbook playbooks/patroni-infra-kur.yml --check --diff
```

> **Not:** Bu komutlar dosyaları/servisleri günceller; çalışan kümenin
> **DCS'teki PostgreSQL parametrelerini** güncellemez. Bunun için bölüm 17.5'teki
> `10-dcs-guncelle.yml` akışını kullanın. Ana playbook
> (`patroni-infra-kur.yml`) bu doğrulamayı zaten içerir: 08-backup adımından
> sonra (03-security'den önce) `10-dcs-guncelle.yml` **deneme kipinde (dry-run)** çalışır
> (etiket: `dcs`). Sıfırdan kurulumda beklenen çıktı **"Değişiklik yok - DCS
> istenen durumla zaten uyumlu."** - bu, kurulumun tutarlılık KANITIDIR.
> Fark varsa tablo yazdırılır; uygulama kararı operatöre aittir
> (`-e dcs_apply=true` ana playbook çalıştırmasında da geçerlidir).

### 17.4 Patroni Güncelleme (Rolling)

Patroni güncelleme sırasında küme çalışmaya devam eder; önce replikalar, sonra lider güncellenir.

> **Grup halinde güncellenir:** `patroni`, `patroni-etcd` (tam
> `patroni` sürümüne bağlı) ve Patroni'nin Python 3.12 katmanı
> (`python3.12*`, `py-consul`, `python3-ydiff`, `python3-psycopg2`) aynı dnf
> işleminde. `patroni` RPM'i kurulumdan sonra kendisi
> `systemctl try-restart patroni.service` çalıştırır; ayrıca
> `systemctl restart patroni` YAPILMAZ (aksi halde PostgreSQL iki kez yeniden
> başlar). **Lider üzerinde switchover yapılmadan paket işlemi başlatılmaz.**

```bash
# 1. Mevcut Patroni sürümünü kontrol et
patronictl version   # veya: patroni --version

# 2. Yeni sürümü kontrol et
dnf check-update 'patroni*' 'python3.12*'

# 3. Küme durumunu doğrula (tüm düğümler sağlıklı olmalı)
pt-list

# 4. Replikalardan başla (birer birer)
for node in patroni03 patroni02; do
  echo "=== $node güncelleniyor ==="
  ssh $node "dnf update -y 'patroni*' 'python3.12*' py-consul python3-ydiff python3-psycopg2"
  # paket Patroni'yi kendisi yeniden başlatır (try-restart)
  sleep 15                    # Patroni'nin yeniden başlamasını bekle
  pt-list                     # Durum kontrolü
  # "streaming" durumuna döndüğünü doğrula
done

# 5. Lideri güncelle (önce switchover ile lideri değiştir)
pt-switchover                 # patroni03 veya patroni02'ye geç
ssh patroni01 "dnf update -y 'patroni*' 'python3.12*' py-consul python3-ydiff python3-psycopg2"
sleep 15
pt-list                       # patroni01 replika olarak döndü mü?

# 6. Son durum denetimi
pt-list && pt-history
patronictl version            # Tüm düğümler güncellendi mi?
```

**Geri alma (rollback):**

> **UYARI:** `dnf history undo` ve `systemctl restart patroni` - PostgreSQL o düğümde yeniden başlar (bağlantılar kopar); liderde switchover yapılmadan çalıştırılırsa yazma kesintisi olur. Canlı sistemde onaysız çalıştırmayın.

```bash
# Önceki pakete dön (yum geçmişi ile)
dnf history list patroni
dnf history undo <transaction_id>
systemctl restart patroni
```

### 17.5 vars.yml / auto_tune Değişikliğini Çalışan Kümeye Uygulama (10-dcs-guncelle.yml)

**Neden ayrı bir playbook gerekir:** `patroni.yml`'deki `bootstrap.dcs` bölümü
DCS'e **yalnızca ilk kurulumda (bootstrap)** yazılır. Sonradan yapılan `vars.yml` veya
auto_tune değişiklikleri, `01-patroni.yml` yeniden çalıştırılsa bile çalışan kümenin
DCS yapılandırmasına YANSIMAZ - sessizce fark (drift) oluşur (laboratuvarda gözlendi:
`vars.yml` `checkpoint_timeout=20min` iken DCS'te 15min, `effective_io_concurrency`
1000 iken 200 duruyordu; toplam 11 fark). `10-dcs-guncelle.yml` istenen durumu
(vars.yml ve auto_tune ile üretilen patroni.yml şablonu) çalışan kümenin DCS yapılandırmasıyla
karşılaştırır ve farkları `patronictl edit-config --apply` (MERGE/patch -
yalnızca istenen anahtarlar değişir, operatörün DCS'e elle eklediği anahtarlara
DOKUNULMAZ) ile uygular.

**Prosedür:**

> **UYARI:** `10-dcs-guncelle.yml -e dcs_apply=true` ve `patronictl restart ... --pending --force` - `[RESTART]` işaretli parametre varsa tüm üyelerde PostgreSQL sırayla yeniden başlatılır (bağlantılar kopar, liderde yazma kesintisi). Parametresiz çalıştırma (deneme, dry-run) hiçbir şey değiştirmez. Canlı sistemde onaysız çalıştırmayın.

```bash
# 1. Değişikliği vars.yml'de yap (asıl bilgi kaynağı)
vim inventory/group_vars/all/vars.yml

# 2. Deneme çalıştırması (dry-run) - hiçbir şey değiştirilmez, yalnız fark tablosu gösterilir
ansible-playbook playbooks/10-dcs-guncelle.yml

# 3. Fark tablosunu oku. Her satır:
#    <yol>  <eski>  ->  <yeni>  [nasıl]
#    [aninda]:  DCS/Patroni ayarı, anında etkili (ttl, loop_wait, ...)
#    [reload]:  SIGHUP ile kesintisiz uygulanır
#    [RESTART]: PostgreSQL yeniden başlatma gerektirir
#                (çalışan kümede pg_settings.context='postmaster' sorgusuyla tespit edilir)
#    Fark yoksa: "Değişiklik yok - DCS istenen durumla zaten uyumlu."

# 4. Uygula (sağlık ön denetimi + DCS yedeği + yama + geri okuyarak doğrulama)
ansible-playbook playbooks/10-dcs-guncelle.yml -e dcs_apply=true

# 5. RESTART işaretli parametre varsa güvenli sıralı yeniden başlatma otomatik çalışır
#    (bkz. bölüm 7.6 sıralama kuralı). Yeniden başlatmayı bakım penceresine bırakmak için:
ansible-playbook playbooks/10-dcs-guncelle.yml -e dcs_apply=true \
    -e dcs_rolling_restart=false
# Bakım penceresinde elle:
#   patronictl -c /etc/patroni/patroni.yml restart pg-cluster --pending --force

# 6. Doğrula
patronictl -c /etc/patroni/patroni.yml show-config
pt-list        # "Pending restart" bayrağı kalmamalı
```

**Uygulama sırasında otomatik güvenlik adımları:**
1. `patroni.yml` her düğümde güncel şablondan yeniden üretilir ve SIGHUP ile yeniden yüklenir
   (yerel dosya da istenen durumdan sapmasın diye).
2. Küme sağlığı doğrulanır: tam 1 lider + tüm üyeler running/streaming
   (sağlıksızsa playbook durur; gecikmesi bilinmeyen replika UYARI üretir).
3. Mevcut DCS yapılandırması denetleyiciye yedeklenir (aşağıya bakın).
4. Yama uygulanır ve **yamadaki her değer DCS'ten geri okunarak doğrulanır** -
   yansımayan değer varsa playbook hata vererek durur.
5. RESTART gereken parametre varsa ortak sıralı yeniden başlatma betiği çalışır (bölüm 7.6).

**Değişkenler (`-e` ile verilir):**

| Değişken | Varsayılan | Ne işe yarar |
|----------|------------|--------------|
| `dcs_apply` | `false` | `false` = deneme (dry-run; yalnız fark tablosu); `true` = değişiklikleri gerçekten uygula |
| `dcs_rolling_restart` | `true` | RESTART işaretli parametre sonrası otomatik güvenli sıralı yeniden başlatma; `false` = bayrakları bırak, bakım penceresinde elle başlat |
| `dcs_force` | `false` | `true` = küme sağlıksızken bile devam et (ÖNERİLMEZ - yalnız bilinçli müdahalede) |
| `dcs_backup_dir` | `logs/dcs-yedek` | Uygulama öncesi DCS yapılandırma yedeğinin denetleyicideki dizini |
| `dcs_size_tolerance_pct` | `1` | Yalnız boyut türündeki (kB/MB/GB/TB) değerlerde: fark yüzdesi bu eşiğin altındaysa formül yuvarlama farkı sayılır, raporlanmaz. `0` = tolerans kapalı (birebir kıyas). Neden gerekli: bölüm 18.12 |

**DCS yedeği ve geri dönüş:** Uygulamadan önce mevcut DCS yapılandırması denetleyicide
`logs/dcs-yedek/dcs-config-<tarih>-<saatdakikasaniye>.yml` dosyasına yedeklenir.
Geri almak için yedekteki ESKİ değerleri içeren bir yama dosyası hazırlayıp
aynı birleştirme mekanizmasıyla geri uygulayın:

> **UYARI:** `patronictl edit-config --force --apply` - DCS yapılandırmasını tüm kümede onay sormadan değiştirir; RESTART gerektiren parametrede üyeler yeniden başlatma bekler duruma geçer. Canlı sistemde onaysız çalıştırmayın.

```bash
# Yedekleri listele
ls -lt logs/dcs-yedek/

# Örnek: checkpoint_timeout'u eski değerine döndür
cat > /tmp/geri-al.json <<'EOF'
{"postgresql": {"parameters": {"checkpoint_timeout": "15min"}}}
EOF
patronictl -c /etc/patroni/patroni.yml edit-config pg-cluster \
  --force --apply /tmp/geri-al.json
# RESTART gerektiren parametre geri alındıysa sıralı yeniden başlatmayı unutmayın (bölüm 7.6)
```

**Kurulum akışındaki yeri:** Ana playbook (`patroni-infra-kur.yml`) sırası:
00 Preflight, 01 etcd+Patroni, 02 HAProxy, 08 Yedekleme (isteğe bağlı),
10 DCS tutarlılık doğrulaması (deneme, dry-run), 03 Güvenlik, 04 PCP, 05 DB testi,
06 Sağlık raporu ve son olarak 07 Takma adlar. Sıfırdan kurulumda 10. adımın "Değişiklik yok"
demesi beklenir - bu, kurulumun tutarlı olduğunu kanıtlar (bkz. bölüm 17.3 notu). Yalnız bu adımı
çalıştırmak için: `ansible-playbook playbooks/patroni-infra-kur.yml --tags dcs`

> **Kapsam dışı:** WAL arşivlemeyi AÇMA/KAPAMA (kip değişimi) bu playbook'un
> işi DEĞİLDİR - depo ön denetimi + stanza akışı `08-backup.yml`'dedir (bölüm 16.4).
> `10-dcs-guncelle.yml` arşiv parametrelerini yalnız mevcut kiple tutarlı
> duruma getirir.

---

## 18. Aksaklık Giderme Rehberi

### 18.1 Küme Primary Yok

**Belirtiler:** `pt-list` çıktısında `no leader` görünür, uygulama bağlanamaz.

> **UYARI:** `systemctl restart patroni` ve `pt-failover` - PostgreSQL yeniden başlar, bağlantılar kopar; zorla failover geride kalmış bir düğümü lider yaparsa veri kaybına yol açabilir (etkisi ölçülmedi). Canlı sistemde onaysız çalıştırmayın.

```bash
infra-diagnose # Otomatik analiz (düğüm tipine duyarlı)

# Elle:
pt-list
etcd-health
journalctl -u patroni -n 100 | tail -30

# etcd sağlıklıysa ama lider yoksa
systemctl restart patroni   # Tüm düğümlerde
pt-failover                 # Son çare

# etcd erişilebiliyor mu?
etcd-leader-key
```

### 18.2 Replica Lag Yüksek

> **UYARI:** `iperf3` - ölçüm süresince replikasyon ağını doyurur (etkisi ölçülmedi). `rm -rf /var/lib/pgwal/*` + `pt-reinit` - replikanın verisi silinir ve liderden yeniden kopyalanır (liderde yoğun okuma IO'su ve ağ yükü, etkisi ölçülmedi; süre boyunca küme bir replika eksik çalışır). Canlı sistemde onaysız çalıştırmayın.

```bash
pg-repl-status

# Replika üzerinde
ssh patroni02 "sudo -u postgres psql -c \"SELECT now() - pg_last_xact_replay_timestamp() AS delay;\""

# Ağ testi
ping -c 4 10.20.0.55
# iperf3 varsayılan olarak kurulu değildir: dnf install -y iperf3 (depoda mevcut)
iperf3 -s   # Replikada
iperf3 -c 10.20.0.55   # Liderden

# Son çare: yeniden kurma (reinit)
ssh patroni02 "rm -rf /var/lib/pgwal/*"
pt-reinit patroni02.example.com
```

### 18.3 etcd Quorum Kaybı

Ayrıntılı tespit ve çözüm: [etcd-aksaklik-giderme-proseduru.md](etcd-aksaklik-giderme-proseduru.md) bölüm 6 ve 7.6.
Bir üyenin veri dizini, üye kümeden çıkarılmadan **boşaltılmaz** (bölüm 8.5).

> **UYARI:** `systemctl start etcd` - neden giderilmeden art arda denenirse servis birimi başlatma sınırına takılır.
> Sağlam üyelerde `systemctl restart etcd` çalıştırılmaz: çoğunluk sınırdayken ikinci üyenin düşmesi yazmayı
> durdurur. Canlı sistemde onaysız çalıştırmayın.

```bash
# Hangi üyeler çevrimdışı?
etcd-health 2>&1

# Çevrimdışı düğümde: neden günlükten okunur
systemctl is-active etcd
journalctl -u etcd -n 50 --no-pager
ls -ld /var/lib/etcd/member

# Veri dizini yerindeyse üyeyi başlat (iki üye ayağa kalkınca çoğunluk oluşur)
systemctl reset-failed etcd
systemctl start etcd
etcd-health
```

Laboratuvarda iki üye başlatıldıktan 1 sn sonra yazma geri geldi; Patroni'ye dokunulmadı. Üye başlamıyorsa neden
tablosu prosedürün bölüm 7.1'inde, veri kayıpsa bölüm 7.5'te (tek üye) ve 7.6'da (iki üye) yer alır.

### 18.4 Split-Brain Şüphesi

> **UYARI:** `systemctl stop patroni` - o düğümde PostgreSQL durur; yanlış düğümde (gerçek liderde) çalıştırılırsa failover ve yazma kesintisi olur. Canlı sistemde onaysız çalıştırmayın.

```bash
# Her düğümün kendi rolü için ne söylediğine bak
for ip in 10.10.0.44 10.10.0.45 10.10.0.46; do
  echo -n "$ip: "
  curl -s --cacert /etc/patroni/tls/ca.crt https://$ip:8008/health | python3 -c \
    "import sys,json; d=json.load(sys.stdin); print(d.get('role','?'))"
done

# etcd'ye göre gerçek lider
etcd-leader-key

# Sahte lideri durdur (etcd'nin gösterdiği dışındaki)
systemctl stop patroni   # Sahte liderde

# Yeniden başlat (replika olarak gelecek)
systemctl start patroni
pt-list
```

### 18.5 VIP Yanıt Vermiyor

> **UYARI:** `systemctl restart keepalived` - VIP düğüm değiştirebilir, istemci bağlantıları kopar (laboratuvar ölçümü, VIP devri: bölüm 18.17). `firewall-cmd --reload` - güvenlik duvarı kurallarını yeniden yükler; etkisi ölçülmedi. Canlı sistemde onaysız çalıştırmayın.

```bash
infra-diagnose   # Otomatik analiz (düğüm tipine duyarlı)
kl-vip         # VIP nerede?

# Keepalived durumu
ssh haproxy01 "systemctl status keepalived"
ssh haproxy02 "systemctl status keepalived"

# VRRP olay günlüğü
kl-log-vrrp

# VRRP güvenlik duvarı kuralı
firewall-cmd --list-rich-rules | grep vrrp
# Eksikse:
firewall-cmd --add-rich-rule='rule protocol value="vrrp" accept' --permanent
firewall-cmd --reload

# Keepalived yeniden başlat
ssh haproxy01 "systemctl restart keepalived"
ssh haproxy02 "systemctl restart keepalived"
```

### 18.6 PgBouncer Bağlantı Hatası

```bash
infra-diagnose # Otomatik analiz (düğüm tipine duyarlı)
pb-pools       # cl_waiting > 0 ise pool_size artır

# Arka uç (PG) bağlantıları sağlıklı mı?
psql -h /var/run/pgbouncer -p 6432 -U postgres pgbouncer -c "SHOW SERVERS;"

# Kullanıcı userlist'te var mı?
grep "appuser" /etc/pgbouncer/userlist.txt

# Doğrudan PG bağlantısı çalışıyor mu?
psql -h 10.10.0.43 -p 5432 -U postgres
```

### 18.7 io_uring Hatası (PG 18 Özgü)

> **UYARI:** `pt-config-edit` ile `io_method` değişikliği ve `patroni-infra-kur.yml --tags patroni` - `io_method` PostgreSQL yeniden başlatması gerektirir (bağlantılar kopar); playbook'un çalışan kümedeki etkisi ölçülmedi. Canlı sistemde onaysız çalıştırmayın.

```bash
journalctl -u patroni | grep -i io_uring

# Çekirdek desteği
grep -i io_uring /boot/config-$(uname -r)   # (CONFIG_IO_URING - büyük harf)

# Güvenlik politikası
grep io_uring /etc/sysctl.d/90-security.conf

# Geçici: io_uring kapat
pt-config-edit
# parameters: io_method: worker

# Kalıcı:
# inventory/group_vars/all/vars.yml: pg_io_method: "worker"
ansible-playbook playbooks/patroni-infra-kur.yml --tags patroni
```

### 18.8 Huge Pages Yetersiz (PG 18 Özgü)

> **UYARI:** `echo 600 > /proc/sys/vm/nr_hugepages` - çekirdek bitişik bellek ayırmaya çalışır (bellek sıkıştırma, anlık donma olasılığı; etkisi ölçülmedi). `systemctl restart patroni` - PostgreSQL yeniden başlar; liderde failover/yazma kesintisi olur. `--tags pg_tune` sysctl ayarlarını değiştirir (etkisi ölçülmedi). Canlı sistemde onaysız çalıştırmayın.

```bash
grep HugePages /proc/meminfo
# HugePages_Total: 0  (bu bir sorundur!)

# pg_tune ile otomatik yeniden hesapla
ansible-playbook playbooks/patroni-infra-kur.yml --tags pg_tune

# Elle
# 1GB shared_buffers, 2MB huge page:
echo 600 > /proc/sys/vm/nr_hugepages

# PostgreSQL yeniden başlat
systemctl restart patroni

grep HugePages_Free /proc/meminfo
```

### 18.9 Disk Doldu

> **UYARI:** `VACUUM FULL` - her tabloda `ACCESS EXCLUSIVE` kilidi alır (tablo süre boyunca okunamaz/yazılamaz), tabloyu yeniden yazar ve geçici olarak ek disk alanı ister; dolu diskte başarısız olabilir. `CHECKPOINT` - anlık yoğun yazma IO'su. `du -sh .../data/*` - büyük veri dizininde yoğun üst veri (metadata) IO'su (etkisi ölçülmedi). `find ... -delete` - eski etcd anlık görüntülerini kalıcı olarak siler. Canlı sistemde onaysız çalıştırmayın.

```bash
# Hangi dizin?
df -h /var/lib/pgsql /var/lib/pgwal /var/lib/etcd /backup
du -sh /var/lib/pgsql/18/data/* | sort -rh | head -10

# WAL segment sayısı (data/pg_wal sembolik bağı DOĞRUDAN /var/lib/pgwal'a gider)
ls /var/lib/pgwal/ | wc -l

# Checkpoint zorla
sudo -u postgres psql -c "CHECKPOINT;"

# Eski yedekleri temizle
find /backup -name "etcd-*.db" -mtime +14 -delete

# Şişmiş tabloları temizle
sudo -u postgres psql -d mydb -c "VACUUM FULL VERBOSE;"
```

### 18.10 Yüksek CPU/Bellek

```bash
# En çok tüketen süreç
ps aux --sort=-%cpu | head -10

# Uzun sorgular
pg-slow

# Kilitler
pg-locks

# Tampon önbellek isabet oranı
pg-cache-hit
# 0.99 altındaysa shared_buffers artır

# cgroup bellek durumu
infra-cgroup
cat /sys/fs/cgroup/system.slice/patroni.service/memory.current
```

### 18.11 Senaryo: Patroni Timeline Uyuşmazlığı

**Belirtiler:** Replika lidere bağlanamıyor, günlükte şu ileti görünür:
`timeline X of the base backup is not in the history of the current timeline Y`

> **UYARI:** `pt-reinit`, `rm -rf /var/lib/pgsql/18/data/* /var/lib/pgwal/*`, `systemctl stop patroni` ve `pg_basebackup` - replikanın tüm verisi silinir ve liderden yeniden kopyalanır (liderde yoğun okuma IO'su ve ağ yükü; etkisi ölçülmedi). Yanlış düğümde çalıştırılırsa veri kaybı olur. Canlı sistemde onaysız çalıştırmayın.

```bash
# 1. TL uyuşmazlığını gör
pt-list
# TL sütunu: replikalar farklı TL gösteriyorsa yeniden kurma (reinit) gerekir

# 2. Her düğümün TL'sini kontrol et
for node in patroni01 patroni02 patroni03; do
  echo -n "$node TL: "
  curl -s --cacert /etc/patroni/tls/ca.crt https://patroni0${node: -1}.example.com:8008/health | \
    python3 -c "import sys,json; print(json.load(sys.stdin).get('timeline','?'))"
done

# 3. Hangi düğümün lider olduğunu doğrula
for ip in 10.10.0.44 10.10.0.45 10.10.0.46; do
  role=$(curl -s --cacert /etc/patroni/tls/ca.crt https://$ip:8008/health | python3 -c "import sys,json; print(json.load(sys.stdin).get('role','?'))" 2>/dev/null)
  echo "$ip: $role"
done

# 4. Sorunlu replikayı yeniden kur (reinit; separate_wal: true ise önce WAL dizinini temizle)
ssh patroni02 "rm -rf /var/lib/pgwal/*"
pt-reinit patroni02.example.com

# 5. Yeniden kurmanın ilerleyişini izle
ssh patroni02 "journalctl -u patroni -f" &
pt-list   # streaming olana kadar bekle

# 6. Reinit çalışmıyorsa - elle pg_basebackup
# Önce Patroni'yi durdur
ssh patroni02 "systemctl stop patroni"
# PGDATA ve WAL'ı temizle
ssh patroni02 "rm -rf /var/lib/pgsql/18/data/* /var/lib/pgwal/*"
# Liderden klonla
ssh patroni02 "pg_basebackup -h 10.20.0.54 -p 5432 -U replicator \
  -D /var/lib/pgsql/18/data -Fp -Xs -R -P"
# Patroni'yi başlat
ssh patroni02 "systemctl start patroni"
pt-list
```

**Kök neden:** Timeline uyuşmazlıkları genellikle şunlardan kaynaklanır:
- Replika kapalıyken birden fazla failover yaşandı
- Replikada WAL segmenti eksikliği
- Yanlış zaman noktasına geri yükleme yapıldı

### 18.12 10-dcs-guncelle Dry-Run Sahte shared_buffers Farkı Gösteriyor

**Belirtiler:** Hiçbir ayar değişikliği yapılmadığı halde deneme çalıştırması (dry-run)
`shared_buffers 2420MB -> 2421MB [RESTART]` gibi 1-2 MB'lık fark raporluyor;
her çalıştırmada değer birkaç MB oynuyor.

**Kök neden:** auto_tune, değerleri sunucunun GÜNCEL RAM/disk bilgilerinden (Ansible fact)
türetir. `MemTotal` yeniden başlatmalar arasında birkaç MB oynayabilir
(crashkernel/çekirdek ayrılmış belleği değişimi) - bu, formülden kaynaklanan küçük oynamadır; gerçek bir
ayar farkı değildir.

```bash
# MemTotal oynamasını gör
ansible patroni -m shell -a "grep MemTotal /proc/meminfo"

# Varsayılan koruma: boyut türündeki değerlerde %1 tolerans (dcs_size_tolerance_pct: 1)
# - 2420MB ile 2421MB arası gibi farklar yok sayılır, gerçek değişiklikler (%1'den büyük) raporlanır.
ansible-playbook playbooks/10-dcs-guncelle.yml
# Beklenen: "Değişiklik yok - DCS istenen durumla zaten uyumlu."

# Tolerans yalnız kB/MB/GB/TB değerlere uygulanır; int/bool birebir kıyaslanır.
# Birebir kıyas istersen (denetim amaçlı):
ansible-playbook playbooks/10-dcs-guncelle.yml -e dcs_size_tolerance_pct=0
```

**DİKKAT:** Bu sahte farkı `-e dcs_apply=true` ile "düzeltmeye" çalışmayın -
gereksiz bir sıralı yeniden başlatma tetikler; bir sonraki yeniden başlatmada fark yönü tersine
dönebilir.

### 18.13 WAL Arşivleyici failed Sayacı Sıfırlanmıyor ama Sistem Sağlıklı

**Belirtiler:** Sağlık raporunda arşivleyici satırı `failed=6` gibi bir değer
gösteriyor ama rozet yeşil: `ok-gecmis-hata` ("ok - geçmişte hata").
Yedeklemeler ve WAL arşivi sorunsuz çalışıyor.

**Kök neden:** `pg_stat_archiver.failed_count` KÜMÜLATİFTİR - kurulum
sırasındaki geçici hatalar (tipik örnek: pgBackRest `stanza-create`
tamamlanmadan önceki yaklaşık 10 saniyelik yeniden deneme aralığında biriken hatalar) sayaçta
sonsuza dek kalır. Bu bir arıza DEĞİLDİR.

```bash
# Zinciri kendin doğrula: son başarı son hatadan YENİ olmalı
sudo -u postgres psql -c "
SELECT archived_count, failed_count,
       last_archived_time, last_failed_time,
       last_archived_time > last_failed_time AS zincir_saglikli
FROM pg_stat_archiver;"

# Gerçek arıza yalnız şu durumdadır: last_failed_time > last_archived_time
# (rozet o zaman 'fail' olur); bu durumda pgBackRest deposuna erişimi denetle (bölüm 16.4)
```

**Yapılacak iş:** `zincir_saglikli = t` ise işlem gerekmez. Sayaç yalnızca
istatistik sıfırlama ile temizlenir (`pg_stat_reset_shared('archiver')`) -
geçmiş kaydı sildiği için rutin olarak ÖNERİLMEZ; sağlık kararı zaten zaman
kıyasıyla verilir (bkz. bölüm 4.8).

### 18.14 Rolling Restart Zaman Aşımı / Replika Tekrar Tekrar Restart Oluyor

**Belirtiler:** `10-dcs-guncelle.yml` (veya `08-backup.yml`) sonrası sıralı
yeniden başlatma adımı uzuyor; `pt-list`'te aynı replikanın `Pending restart` bayrağı
replika yeniden başlatıldığı halde geri geliyor; işlem zaman aşımıyla bitiyor.

**Kök neden:** controldata'ya bağlı bir parametre (`max_connections`,
`max_prepared_transactions`, `max_locks_per_transaction`,
`max_worker_processes`, `max_wal_senders`) DÜŞÜRÜLÜYOR ve lider hala eski
(yüksek) değerle çalışıyor. Replikanın bayrağı, lider düşük değerle yeniden
başlatılıp WAL'daki `XLOG_PARAMETER_CHANGE` kaydı replikaya ulaşmadan TEMİZLENEMEZ
(ayrıntı: bölüm 7.6). Liderin en sona bırakıldığı sıra bu senaryoda replikayı sonsuza dek
yeniden başlatır - ortak betik bu yüzden düşüşte önce lider sırasına geçer ve
üye başına en çok 2 yeniden başlatma sınırı uygular.

> **UYARI:** `patronictl restart ... --force` - PostgreSQL onay sormadan yeniden başlar; liderde süre boyunca yazma kesilir ve bağlantılar kopar. Canlı sistemde onaysız çalıştırmayın.

```bash
# 1. Bekleyen neden(ler)i gör - düşüş var mı?
patronictl -c /etc/patroni/patroni.yml list
# "Pending restart reason" örn: max_connections: 230->200  (bu bir DÜŞÜŞTÜR)

# 2. Doğru sırayla elle çöz: ÖNCE LİDER
patronictl -c /etc/patroni/patroni.yml restart pg-cluster patroni01.example.com --force
# lider running durumuna dönünce replikalar:
patronictl -c /etc/patroni/patroni.yml restart pg-cluster patroni02.example.com --force
patronictl -c /etc/patroni/patroni.yml restart pg-cluster patroni03.example.com --force

# 3. Bayrakların temizlendiğini doğrula
pt-list        # "Pending restart" sütunu boş olmalı
```

**Not:** Betik (`roles/patroni/files/patroni-rolling-restart.py`) düşüşü
otomatik algılar; bu senaryoya elle müdahale ancak betik yeniden başlatma sınırına ya da zaman aşımına
takılıp hata verdiyse gerekir. Betik başarısız olursa sıfırdan farklı çıkış koduyla
sonlanır - Ansible görevi açıkça FAILED olur (hata gizlenmez).

### 18.15 Yazma TPS'i 60-80 Saniye Sonra Kalıcı Düşüyor

**Belirti:** pgbench/uygulama yazma yükü ilk 1-1.5 dakika hızlı, sonra
TPS yarıdan fazla düşüp sabitleniyor; araya okuma ağırlıklı bir süre girince
aynı davranış baştan başlıyor. `patronictl list` sağlıklı, günlükte hata yok.

**Muhtemel neden:** depolama katmanındaki yazma önbelleğinin tükenmesi - VM
ortamlarında ana makinenin disk önbelleği (yüzlerce MB dolayında) ilk yoğun yazmayı karşılar,
dolunca gerçek cihazın fsync gecikmesi ortaya çıkar. PostgreSQL tarafında
kusur yoktur; commit yolu (WAL fsync + çoğunluk onayı) yavaş diski bekler.

**Doğrulama (PostgreSQL boştayken, 2-3 dk):** WAL dosya sisteminde
benzersiz bloklu dsync yazma testi - komut ve yorumu için `DBA-HANDBOOK.md`
bölüm 21.5. Ölçüm aralıkları arasında MB/s kalıcı olarak düşüyorsa neden depolamadır;
sabitse neden PostgreSQL tarafında aranır (checkpoint/autovacuum - bölüm 21.5
tanı sırası).

> **UYARI:** dsync yazma testi - WAL dosya sisteminde yoğun senkron yazma IO'su üretir; PostgreSQL çalışırken commit gecikmesini artırabilir (etkisi ölçülmedi). Canlı sistemde onaysız çalıştırmayın.

**Çözüm:** yapılandırma değil donanım/hipervizör konusudur - PLP'li gerçek
NVMe (bkz. `donanim-onerileri.md` bölüm 4) veya ana makine disk önbellek kipinin
gözden geçirilmesi. Kapasite planında kararlı durumdaki TPS esas alınır.

---

### 18.16 Lider Kendiliğinden Yeniden Başladı - Saat Sıçraması Sınıfı

**Belirti:** Lider düğüm sebepsiz yeniden başlamış; `uptime` sıfırlanmış,
PostgreSQL günlüklerinde temiz kapanış **yok**, donanım/OOM kaydı **yok**.
Küme failover ile toparlanmış; olay birkaç saniye içinde olup bitmiş.

**Bu tür olayın ayırt edici izleri** (gözlenen bir olaydan):

| Kanıt | Nerede aranır |
|---|---|
| **Geriye** saat sıçraması | `journalctl -t systemd-journald -b -1 \| grep -i "time jump\|monotonic"` |
| chronyd saat düzeltme (step) kaydı | `journalctl -t chronyd --since -7d \| grep -i "step\|slew"` |
| Patroni döngüsünün durması | `journalctl -u patroni -b -1 \| tail -50` (son satırdan sıfırlamaya kadar boşluk) |
| Watchdog sıfırlaması | `journalctl -u etcd -b -1` + `last -x reboot` |

> **Kaynak süzgeci kullanın.** `journalctl \| grep "time jump"` gibi genel
> tarama **kendi komutunuzu** da yakalar (journald komut satırlarını da
> kaydeder); sonuç yanıltıcı olur (yanlış eşleşme). Her zaman `-t <birim>` / `-u <servis>` ile
> daraltın.

**Mekanizma:** geriye doğru saat sıçraması Patroni'nin HA döngüsünü bekleyen
bir uykuda bırakır (uyku sistem saatiyle hesaplanır: `loop_wait + X`); gözcü
`ttl - safety_margin` = **15 sn** beslenmezse düğümü sıfırlar. Liderde uygulamadaki eşik
yaklaşık **10 sn**lik geri sıçramadır (15 - loop_wait - döngü süresi). Bu **doğru** davranıştır: veri bütünlüğü
korunur, split-brain oluşmaz. Hata saat kaynağındadır.

**Kalıcı çözüm (otomatik uygulanır):**
- **Tek saat düzenleyici:** `systemd-timesyncd` maskelenir, qemu-guest-agent'ın
  `guest-set-time` yeteneği kaldırılır, yalnız `chronyd` kalır (**TIME-03**
  kontrolü bunu her sağlık raporunda doğrular).
- **Liderde önce ölçüm:** `chrony` rolü düzeltme uygulamadan önce
  `chronyd -Q` ile sapmayı ÖLÇER; sapma `chrony_safe_offset_sec` (1 sn)
  üstündeyse ve düğüm liderse, kurulum düzeltmeyi uygulamadan **durur** -
  önce planlı switchover yapılır (`chrony_leader_force: true` bu korumayı bilerek
  atlamak içindir).
- **Olay izi denetimleri:** **TIME-04** (saat kanıtları) ve **PAT-07**
  (Patroni döngü boşluğu + watchdog) sağlık raporunda çıkar.

**Kanıt toplama:** `tools/olay-kanit-topla.sh` - dört kanıtı kaynak
süzgeciyle toplar, MD5 ile çapraz doğrular, tek dosyada raporlar.

> **UYARI:** `tools/olay-kanit-topla.sh` - her düğümde seçilen pencerenin tüm journal'ını okur, PostgreSQL günlük dizinini kopyalayıp tar+gzip ile sıkıştırır (disk okuma, CPU, `/tmp`'de geçici alan); etkisi ölçülmedi. Canlı sistemde onaysız çalıştırmayın.

#### 18.16b Donanım saati (RTC) yerel saatte tutuluyorsa

`timedatectl` çıktısında **`RTC in local TZ: yes`** görüyorsanız bu, saat
sıçraması olaylarının fark edilmeyen kaynağıdır:

- `rtcsync` çekirdeğin 11 dakikalık kipini açar; çekirdek RTC alanına **UTC**
  yazar, kullanıcı alanı ise RTC'yi **yerel saat** sanar. RTC, UTC farkı
  kadar (Europe/Istanbul için **3 saat**) kayar.
- Sonraki açılışta sistem bu kaymış saatle başlar, chronyd saati büyük bir **sıçramayla**
  düzeltir. Yani sorun her yeniden başlatmada tekrarlanır.
- Yaz saati uygulanan bölgelerde geçiş anında RTC ikinci kez kayar.

Doğru kip **UTC**'dir (`RTC in local TZ: no`). `chrony`
rolü bunu `timedatectl set-local-rtc 0` ile sabitler - bu komut **sistem
saatini değiştirmez**, yalnız RTC'yi UTC olarak yeniden yazar, dolayısıyla
lider düğümde de güvenlidir. Sağlık raporunda **TIME-03** satırındaki
`rtc=UTC` alanı bunu her çalıştırmada doğrular.

> **`leapsectz right/UTC` ne yapar, ne yapmaz?** Yalnızca chrony'ye sıçrama
> saniyesi (leap second) bilgisini nereden okuyacağını söyler; sistem saat
> dilimine ya da RTC'nin yorumlanmasına **karışmaz** (RHEL 9 varsayılanıdır).
> Tek koşulu `/usr/share/zoneinfo/right/UTC` dosyasının bulunmasıdır (tzdata);
> yoksa chronyd tek satır hata yazar ve sıçrama saniyesi bilgisi olmadan
> çalışır. TIME-03 bu dosyayı `leap_verisi=` alanında raporlar.

#### 18.16c Kurulum öncesi zaman kapısı (preflight)

`00-preflight.yml` kurulum başlamadan zamanı ölçer ve gerekirse **durdurur**:

| Kontrol | Kural |
|---|---|
| **ZAMAN-01** | Düğümler **arası** saat farkı en çok `preflight_saat_sapma_max_sn` (5 sn) - aşılırsa kurulum başlamaz |
| **ZAMAN-02** | Aynı anda birden fazla saat düzenleyici etkin olamaz |
| **ZAMAN-03** | Eşitleme/sapma/RTC/qemu-ga durumu (bilgi; chronyd henüz yoksa `chrony` rolü kuracaktır) |
| **ZAMAN-04** | Saat dilimi tutarlılığı (bilgi; `timezone` rolü eşitler) |

Karşılaştırmada esas alınan, denetleyicinin saati **değildir** - kümenin kendi içinde tutarlı
olması aranır. Kapalı ortamda `preflight_saat_check: false` ile atlanabilir.

### 18.16d Tekrarlayan tuzaklar ve denetçi

Playbook ve rol geliştirirken karşılaşılan bazı Ansible tuzakları
sessizdir (çalıştırma "başarılı" görünür, sonuç yanlış olur). Proje bunları statik
olarak arar (`tools/ansible-tuzak-denetle.py`, T1-T13 kuralları); dört örnek:

| # | Tuzak | Belirti |
|---|---|---|
| T1 | Kabuk bloğundaki **yorumda** tek kesme işareti (`RTC'ye`) | `ERROR! failed at splitting arguments` - satır numarası vermez |
| T2 | `delegate_to` görevinde `inventory_hostname` | Rapora delege edilen düğüm yerine **localhost** yazılır |
| T3 | Play düzeyinde `connection: local` + `delegate_to` | Düğüme gitmesi gereken görev **denetleyicide** çalışır (rc=127 / boş veri) |
| T4 | `pkill -f`/`pgrep -f`/`journalctl -g` deseninin **kendi komutuyla** eşleşmesi | Kabuk kendini öldürür; tarama kendi metnini bulur |

```bash
tools/ansible-tuzak-denetle.py      # depo taraması (0 bulgu beklenir)
tools/kalite-kapisi.sh              # sözdizimi + lint + tuzak, tek komut
tools/kalite-kapisi.sh --hizli      # lint atlanır (commit öncesi)
git config core.hooksPath .githooks # commit öncesi otomatik denetim
```

Bu denetim üç yerde yapılır: **commit öncesi** (git hook), **sürüm öncesi**
(`kalite-kapisi.sh`) ve **kurulum öncesi** (`00-preflight.yml` içinde
`preflight_tuzak_check`) - AWX bir dalı çektiğinde tuzak içeren kod 90 dakika
sonra değil, ilk saniyelerde yakalanır.

**Kural:** süreç ve journal desenleri daima ya kaynak süzgeciyle
(`-t birim`, `-u servis`, `-k`) ya da köşeli parantez yöntemiyle
(`"[e]tcd --name ..."`) yazılır.

### 18.16e Geri Dönen Düğüm `starting` Durumunda Bekliyor (boşta küme)

**Belirti:** güç kaybından ya da çökmeden sonra açılan eski lider `patronictl list` çıktısında `Replica` / `starting`
görünür; PostgreSQL çalışır ve liderden akış alır ama bağlantı kabul etmez (`pg_isready`: `rejecting connections`).
Patroni günlüğünde saniyede birkaç kez "establishing a new patroni heartbeat connection" satırı görülür.

**Neden:** düğümün tutarlılık noktası, döndüğü andaki liderin yazma konumudur. Lider o an boştaysa ve son yazmadan
sonra WAL parçası değişmişse o konumda henüz kayıt yoktur; düğüm var olmayan kaydı bekler. Yazma alan kümede ilk
yazma bunu kendiliğinden çözer. Bir laboratuvar güç kesme tatbikatında küme tamamen boştayken bekleme 5 dakika sürdü.

**Doğrulama (salt okunur, liderde):** yazma konumu diske yazılmış konumdan ileride ve değişmiyorsa durum budur.

```
psql -XAtc "select pg_current_wal_insert_lsn(), pg_current_wal_flush_lsn()"
```

**Çözüm (liderde tek küçük WAL kaydı; tablo ya da veri değişikliği YOK):**

```
psql -XAtc "select pg_logical_emit_message(false, 'hb', 'geri donen dugum')"
```

Düğüm birkaç on saniye içinde `streaming` olur (laboratuvar: 24 sn). ETKİ: tek 58 baytlık kayıt; boşta kümede
`archive_timeout` dolunca bir WAL parçası (16 MB) kapanıp arşivlenir. Tekrar tekrar çalıştırmayın: her çağrı boşta
kümede bir WAL parçasının kapanmasına yol açar.

**Lider kaydı servisi (isteğe bağlı, varsayılan kapalı):** `patroni_lider_kaydi_enabled: true` ile
her patroni düğümüne `lider-kaydi.service` kurulur (`postgres` kullanıcısı, 60 sn'lik iç döngü). Replikada hiçbir
şey yapmaz; liderde, `postgres` veritabanındaki `ha_izleme.lider_kaydi` tablosunun tek satırı kendisini ve güncel
zaman çizgisini göstermiyorsa satırı günceller. Aynı lider sürdükçe tabloya yazmaz.

```
ansible-playbook -i inventory/infra.yml playbooks/01-patroni.yml --tags lider_kaydi
psql -XAtc "select * from ha_izleme.lider_kaydi"          # güncel lider, zaman çizgisi, değişim zamanı
journalctl -u lider-kaydi                                 # yalnız durum değişiminde satır yazar
```

Bu servis tek başına beklemeyi ÖNLEMEZ (laboratuvar gözlemi: lider değişiminde yazıldı, düğüm 13 dk sonra döndü ve
yine 5 dk `starting` kaldı). Bunun için ikinci bir ayar vardır: `patroni_lider_kaydi_durtme_enabled: true` iken lider,
bir üye art arda 2 turda `starting` görünürse aynı satırın `son_durtme` alanını günceller (olay başına en çok 3 kez,
sonra tek uyarı satırı). Dürtmenin kod yolu laboratuvarda sahte Patroni yanıtıyla sınandı; gerçek bir beklemede
TETİKLENMEDİ (üç güç kesme tatbikatının ikisinde bekleme oluşmadı). Bekleme her dönüşte oluşmaz; hangi koşulda oluştuğu
kesin bilinmiyor. YÜK: düğüm başına 60 sn'de bir yerel HTTP isteği (liderde dürtme açıkken iki); veritabanına
yazma yalnız lider değişiminde ve dürtmede. Laboratuvar ölçümü (tek ölçüm): bellek 1,3 MB, ilk dakikada 75-90 ms CPU.
Laboratuvar dışında etkisi ölçülmedi. Kapatılınca servis ve betik kaldırılır, tablo SİLİNMEZ.

### 18.17 Tatbikatlar - HA tasarımını kanıtlamak

Tasarımın çalıştığını **iddia etmek** yetmez; bu tatbikatlar bakım
penceresinde çalıştırılır ve sonucu rapora kanıt olarak girer.

| Tatbikat | Komut | Ne kanıtlar |
|---|---|---|
| Kesinti ölçümü | `ansible-playbook playbooks/14-kesinti-olcumu.yml -e kesinti_onay=EVET -e kesinti_senaryo=hepsi` | Planlı geçiş, süreç çökmesi ve **düğüm kaybı** sınıflarında yazma kesintisinin kaç saniye sürdüğü |
| Bellek yetmezliği | `ansible-playbook playbooks/17-bellek-tatbikati.yml -e bellek_onay=EVET` | Bellek sızdıran ajanın kendi cgroup'unda öldüğü, düğümün panic vermediği, veritabanının etkilenmediği |
| etcd geri yükleme | `ansible-playbook playbooks/18-etcd-geri-yukleme-tatbikati.yml` | Anlık görüntünün **gerçekten** geri yüklenebildiği ve küme anahtarlarını içerdiği (çalışan kümeye dokunmaz) |
| Elle olay / güç kesme | `ansible-playbook playbooks/14-kesinti-olcumu.yml -e kesinti_onay=EVET -e kesinti_senaryo=elle -e kesinti_sure=900 -e kesinti_sonda_host=<lider olmayan düğüm>` | Playbook olay uygulamaz, yalnız ölçüm sondasını çalıştırır; operatör o süre içinde lider VM'nin gücünü hipervizörden keser. Gerçek düğüm kaybında yazma kesintisi (laboratuvar ölçümü: 20,57 sn). Sonda düğümüne ve ilk veritabanı düğümüne (rapor kopyası) dokunulmaz |
| Saat tatbikatı | `ansible-playbook playbooks/14-kesinti-olcumu.yml -e kesinti_onay=EVET -e kesinti_senaryo=saat_geri` | Liderde N sn (varsayılan 11) geri saat sıçramasının gözcüyü tetiklediği (boot_id), kesinti süresi, etcd raft lideri + lider kilidi lease TTL'si önce/sonra. **Lideri donanım sıfırlamasına götürür** - yalnız test ortamı/bakım penceresi |

> **UYARI:** `14-kesinti-olcumu.yml` - gerçek switchover, süreç öldürme ve düğüm yeniden başlatma uygular; yazma kesintisi üretir (ölçümler aşağıda). `17-bellek-tatbikati.yml` - düğümde bilerek bellek baskısı ve cgroup OOM öldürmesi üretir; etkisi laboratuvar dışında ölçülmedi. `18-etcd-geri-yukleme-tatbikati.yml` - çalışan kümeye dokunmaz, ancak anlık görüntü/geri yükleme IO'sunun etkisi ölçülmedi. Yalnız bakım penceresinde. Canlı sistemde onaysız çalıştırmayın.

**Kesinti sınıflarını karıştırmayın** (laboratuvar ölçümleri, 3 düğüm):

| Sınıf | Ölçülen | Alt sınır |
|---|---|---|
| Planlı switchover | **3,99 sn** | - (hedef en çok 5 sn) |
| Lider süreç çökmesi (`kill -9`) | **0,50 sn** | Patroni postgres'i yerinde başlatır |
| VIP devri (keepalived) | **0,52 sn** | - |
| **Lider düğüm kaybı (yeniden başlatma/güç)** | **23,20 sn** | **ttl (20 sn)** - bu sınıfta 3-5 sn hiçbir ayarla mümkün DEĞİLDİR |

> **Üç laboratuvar ölçümüyle doğrulandı:** sıfırlanan lider aynı zamanda **etcd raft lideri** ise raft
> seçimi lease TTL'lerini yeniler; bu yüzden lider kilidi eski liderde kalır, failover OLMAZ, eski lider dönüp yeniden
> yükselir (**23,41 sn**). Raft lideri başka düğümdeyse kilidin süresi zamanında dolar, failover **9,26 sn**. Bu
> davranış kabul edilmiştir (en çok 75 sn hedefi içinde, split-brain yok). Bilinen sınır: bu sınıfta "en çok 7 sn" kesinti
> mevcut ayarlarla sağlanamaz; `etcdctl move-leader` otomasyonu + ttl 15 ayrı bir çalışma gerektirir.
> ttl/loop_wait/retry_timeout **değiştirilmez**.

> **Sertleştirilmiş sistemde `/tmp` `noexec`'tir.** Elle betik çalıştırmanız
> gerekirse `/usr/local/sbin` altına koyun; `/tmp`'den çalıştırma
> "Permission denied" (rc=126) verir - izinle değil bağlama seçeneğiyle
> ilgilidir.

---

## 19. Disaster Recovery

### 19.1 Senaryo A: Tek Node Çöktü (Quorum Sağlam)

```bash
# Otomatik failover gerçekleşmiş olmalı
pt-list

# Düğümü geri getir
ssh patroni01 "systemctl start etcd && systemctl start patroni"

# Replika olarak klonlanacak
pt-list   # streaming olmasını bekle
```

### 19.2 Senaryo B: İki Node Çöktü (Quorum Kaybı)

Çoğunluk yokken etcd üyelik komutlarına yanıt vermez (`member list` ve `member remove`
`context deadline exceeded` hatasıyla döner); bu yüzden üye çıkararak ilerlenmez. Lider yaklaşık 12 sn sonra kendini
salt okunura düşürür, okuma sürer. Sıra, laboratuvarda (2026-12-08) uygulanan sıradır.

> **UYARI:** `systemctl start etcd` - neden giderilmeden art arda denenirse servis birimi başlatma sınırına takılır.
> Tek üyeden kurtarma (`force-new-cluster: true`) öbür üyelerin üyeliğini siler; yalnız öbür iki üyenin verisi
> gerçekten kayıpsa uygulanır. Canlı sistemde onaysız çalıştırmayın.

```bash
# Hangi üyeler çalışıyor?
etcd-health

# 1. Önce çöken düğümleri olduğu gibi geri getir: etcd verisi yerindeyse servisi başlatmak yeterlidir
ssh patroni02 "systemctl reset-failed etcd; systemctl start etcd"
ssh patroni03 "systemctl reset-failed etcd; systemctl start etcd"
etcd-health
pt-list
```

İki üye ayağa kalkınca çoğunluk oluşur ve yazma 1 sn içinde geri gelir; Patroni yeniden başlatılmaz, `pt-failover`
gerekmez. Çöken düğümlerde Patroni durmuşsa etcd sağlıklı olduktan sonra başlatılır (`systemctl start patroni`).

Çöken iki düğümün etcd verisi kayıpsa: [etcd-aksaklik-giderme-proseduru.md](etcd-aksaklik-giderme-proseduru.md)
bölüm 7.6 adım 3 (tek üyeden kurtarma, sonra üyelerin tek tek eklenmesi).

### 19.3 Senaryo C: Tüm Patroni Node'ları Çöktü

```bash
# 1. etcd'yi anlık görüntüden geri yükle (bkz. bölüm 16.2)
# 2. pg_basebackup / pgBackRest ile PG verisini geri yükle
# 3. WAL arşivleri varsa PITR uygula
# 4. Kümeyi başlat
for node in patroni01 patroni02 patroni03; do
  ssh $node "systemctl start etcd"
done
sleep 15
etcd-health

for node in patroni01 patroni02 patroni03; do
  ssh $node "systemctl start patroni"
done
pt-list
```

### 19.4 Senaryo D: HAProxy Katmanı Tamamen Çöktü

```bash
# Patroni düğümlerine doğrudan bağlan (geçici)
psql -h 10.10.0.44 -p 5432 -U postgres   # patroni01 lider ise

# Yeni lideri bul
pt-list | grep Leader

# HAProxy'yi yeniden kur
ansible-playbook playbooks/patroni-infra-kur.yml --tags haproxy
```

---

## 20. Güvenlik Yönetimi

### 20.1 Sertleştirme Uygulama

> **UYARI:** `patroni-infra-kur.yml --tags security` - çalışan düğümlerde sertleştirme ayarlarını (sysctl dahil) değiştirir; etkisi ölçülmedi. Canlı sistemde onaysız çalıştırmayın.

```bash
ansible-playbook playbooks/patroni-infra-kur.yml --tags security

# Raporu incele
ls -lt reports/security-report-*.html | head -1
# Hedef: 0 AVC, tüm sysctl kontrolleri başarılı
```

### 20.2 SELinux

```bash
getenforce       # Enforcing olmalı
setenforce 1     # Geçici permissive kipten geri dön

# Özel modüller
semodule -l | grep -E "haproxy-local|keepalived-local|my-rsyslogd|pcp"

# AVC günlüğü
ausearch -m avc -ts recent | tail -20
audit2why -a   # AVC açıklaması (betik/boru hattı içinde stdin'i tüketir - </dev/null verin)

# ASLA
# setenforce 0     (canlı ortamda yasak)
# selinux=0 çekirdek parametresi (yasak)
```

### 20.3 Ansible Vault - Üretim Geçişi

> **UYARI:** `patroni-infra-kur.yml --tags patroni` - parola değişikliğini çalışan kümeye uygular; servis yeniden yükleme/yeniden başlatma tetikleyebilir, eski parolayı kullanan istemciler bağlanamaz. Etkisi ölçülmedi. Canlı sistemde onaysız çalıştırmayın.

```bash
# 1. Vault şifresi
echo 'GuvenliVaultSifresi' > .vault_pass
chmod 0400 .vault_pass

# 2. Parolaları şifrele ve güncelle
ansible-vault encrypt_string 'YeniSuperParola' --name 'super_password'
# Çıktıyı vault.yml'e kopyala

ansible-vault edit inventory/group_vars/all/vault.yml

# 3. Değişiklikleri uygula
ansible-playbook playbooks/patroni-infra-kur.yml --tags patroni
```

### 20.4 SSH Güvenliği

> **UYARI:** `systemctl reload sshd` ve `firewall-cmd --remove-service=ssh` - yanlış ayar ya da yanlış alt ağ, düğüme SSH erişimini (Ansible dahil) tamamen keser. Açık oturumu kapatmadan ikinci bir oturumla doğrulayın. Canlı sistemde onaysız çalıştırmayın.

```bash
# SSH parola girişini kapat (kurulum tamamlandıktan sonra)
# /etc/ssh/sshd_config:
PasswordAuthentication no
PermitRootLogin prohibit-password
MaxAuthTries 3
ClientAliveInterval 300

systemctl reload sshd

# SSH erişimini belirli bir alt ağ ile kısıtla
firewall-cmd --add-rich-rule='rule family=ipv4 source address=10.10.0.0/23 service name=ssh accept' --permanent
firewall-cmd --remove-service=ssh --permanent
firewall-cmd --reload
```

### 20.5 Firewall Durumu

```bash
# Açık portlar
firewall-cmd --list-all

# Patroni düğümlerinde açık olması gerekenler
firewall-cmd --list-ports
# 5432/tcp 8008/tcp 2379/tcp 2380/tcp 44321/tcp

# HAProxy düğümlerinde
# 5432/tcp 5433/tcp 7000/tcp 6432/tcp 6433/tcp
```

### 20.6 Audit Log

```bash
# Auditd durumu
systemctl status auditd

# Yetki değişikliklerini ara
ausearch -m avc,USER_AUTH,USER_ROLE_CHANGE -ts recent

# PostgreSQL yapılandırma değişikliği (PG 18 dosyaları izleniyor)
ausearch -k pg_config -ts today

# Tüm kuralları listele
auditctl -l
```

### 20.7 TLS/SSL - Tek Ayar (otomatik, varsayılan: etkin)

TLS **elle yapılandırılmaz**. Dört katman tek değişkenle yönetilir ve
varsayılan olarak ETKİNDİR:

```yaml
# inventory/group_vars/all/vars.yml
infra_ssl_tls: enable      # enable | disable
```

> **UYARI:** `infra_ssl_tls` yalnız kurulumda seçilir; çalışan kümede değiştirilemez. Laboratuvarda (2026-12-08)
> çalışan kümede `disable` ile çalıştırıldığında etcd rolü, çalıştırmayı hiçbir dosya değiştirmeden durdurdu
> (`DURDU: calisan etcd uyesinin semasi hedeften (http) farkli`). Bu denetim devre dışı bırakılarak denendiğinde
> yeni şemayla açılan etcd üyeleri eşlerine ulaşamadı, çoğunluk kayboldu ve yazma yaklaşık 6 dakika kesildi; küme
> playbook eski değerle yeniden çalıştırılarak geri getirildi. Canlı sistemde bu değeri değiştirmeyin.

| Katman | Koruma (enable) |
|--------|-----------------|
| etcd (2379/2380) | mTLS - yalnızca CA imzalı eş (peer) ve istemci bağlanır |
| PostgreSQL (5432 + replikasyon) | Sunucu TLS'i + SCRAM; replikasyon mTLS (`clientcert=verify-ca`) |
| Patroni REST (8008) | HTTPS; switchover/restart gibi değişiklik yapan istekler istemci sertifikası ister |
| HAProxy (5432/5433, 7000) | Veri trafiği TCP olarak aynen geçirilir (TLS'i PG kendisi yapar); sağlık denetimi `check-ssl`; stats HTTPS |

Ek: PgBouncer `client_tls_sslmode=require` + `server_tls_sslmode=verify-ca`;
Keepalived stats kontrolü `https` + `--cacert`.

**Sertifika yönetimi (`tls` rolü):** İç CA (ECDSA) denetleyicide üretilir;
her düğüme tek sertifika (sunucu+istemci EKU) dağıtılır. **CA özel anahtarı
denetleyiciden çıkmaz** (`<repo>/tls/`, gitignore'da). Düğüm yolları:
etcd için `/etc/etcd/tls`, PG/Patroni için `/etc/patroni/tls`, HAProxy için `/etc/haproxy/tls`,
PgBouncer için `/etc/pgbouncer/tls`.

**Kurumsal CA kullanmak için:**

```yaml
tls_cert_source: provided
# <repo>/tls/ altına: ca.crt, <inventory_hostname>.crt, <inventory_hostname>.key
```

**Sertifika yenileme** (yapılandırma değişmeden):

Düğüm sertifikası iki durumda yenilenir: kalan ömrü `tls_yenileme_esigi_gun` (varsayılan 30 gün) altına
düştüğünde olağan çalıştırmada kendiliğinden, ya da `-e tls_yenile=true` ile bilerek. Bayraksız `--tags tls` çalıştırması
geçerli sertifikaya dokunmaz (changed=0). Servisler **yeniden başlatılmaz**; rol yeni sertifikayı çevrimiçi
yükletir ve Patroni REST portunun yeni sertifikayı sunduğunu doğrular.

> **UYARI:** `ansible-playbook ... --tags tls -e tls_yenile=true` - her düğümde sertifika dosyalarını değiştirir,
> PostgreSQL, Patroni, HAProxy ve PgBouncer'a yeniden yükleme (reload) yaptırır. Laboratuvarda (2026-12-08, 3
> veritabanı ve 2 HAProxy düğümü) veritabanı düğümleri 33 sn, HAProxy düğümleri 62 sn sürdü; liderde yazma
> kesilmedi, VIP üzerinden açık oturumlar ve yeni bağlantılar kopmadı, lider ve VIP yer değiştirmedi. Yük altında
> da sınandı: 4 çekirdekli liderde yük ortalaması 4,6 iken (VIP üzerinden 58 pgbench istemcisi) üç akışta başarısız
> işlem olmadı; 5 saniyelik aralıklarda ortalama gecikme en çok 132 ms oldu. Daha ağır yükte etkisi bilinmiyor.
> Canlı sistemde onaysız çalıştırmayın.

```bash
# Bilerek yenileme (ömrü eşiğin altındaysa -e tls_yenile=true gerekmez)
ansible-playbook playbooks/01-patroni.yml --tags tls -e tls_yenile=true
ansible-playbook playbooks/02-haproxy.yml --tags tls -e tls_yenile=true

# Doğrulama (veritabanı düğümünde): diskteki ve REST portunun sunduğu sertifika aynı olmalı
openssl x509 -noout -fingerprint -sha256 -enddate < /etc/patroni/tls/server.crt
openssl s_client -connect <düğüm adresi>:8008 </dev/null 2>/dev/null | openssl x509 -noout -fingerprint -sha256
```

Servis başına ölçülen davranış:

| Servis | Yeni sertifika nasıl devreye girer |
|---|---|
| etcd (2379, 2380) | Kendiliğinden; dosyayı bağlantı başına okur, işlem gerekmez |
| PostgreSQL (5432) | Rol `pg_reload_conf()` çağırır |
| Patroni REST (8008) | Rol `systemctl reload patroni` çalıştırır; yeni sertifika 4 ile 5 sn sonra sunulur, süreç ve PostgreSQL yeniden başlamaz |
| HAProxy (7000), PgBouncer (6432, 6433) | Rol `systemctl reload` çalıştırır; süreç kimlikleri değişmez |

`patronictl restart` Patroni REST sertifikasını **yüklemez** (yalnız PostgreSQL'i yeniden başlatır). pgBackRest
sertifikaları ayrı dizindedir (`/etc/pgbackrest/tls`) ve bu adımla yenilenmez; onların yenilenmesi sınanmadı.

**Doğrulama (dört katman):**

```bash
# etcd mTLS (oturum açma kabuğunda ETCDCTL_CACERT/CERT/KEY ortam değişkenleri hazır)
etcd-health          # veya: etcdctl --endpoints="$ETCD_ENDPOINTS" endpoint health

# PostgreSQL SSL (bağlantı şifreli mi?)
psql "host=10.10.0.43 port=5432 user=postgres sslmode=verify-ca sslrootcert=/etc/patroni/tls/ca.crt" \
  -c "SELECT ssl, version, cipher FROM pg_stat_ssl WHERE pid=pg_backend_pid();"

# Patroni REST HTTPS
curl --cacert /etc/patroni/tls/ca.crt https://10.10.0.44:8008/health

# HAProxy stats HTTPS
curl --cacert /etc/haproxy/tls/ca.crt -u admin:<vault_haproxy_stats_pass> https://10.10.0.43:7000/ -o /dev/null -w '%{http_code}\n'
```

**UYARI - çalışan kümede kapalıdan açığa ya da açıktan kapalıya geçiş yapılmaz:** etcd rolü,
çalışan üyenin şeması (http ya da https) hedeften farklıysa iki yönde de hiçbir dosyayı
değiştirmeden durur. Laboratuvarda açıktan kapalıya geçiş bu denetim kapatılarak denendi:
üyeler sırayla yeniden başlatılınca birbirine ulaşamadı ve çoğunluk kayboldu (bu bölümün
başındaki UYARI). Kapalıdan açığa geçiş sınanmadı. Değer yalnız kurulumda seçilir.

---

### 20.8 IPA-Yönetimli Kullanıcı Yaşam Döngüsü

Kurulum sonrası DBA/uygulama hesabı işlemleri TEK komutla yapılır; IPA ve
PostgreSQL birbiriyle tutarlı kalır (`12-kullanici-yonetimi.yml`):

```bash
# Yeni DBA (IPA hesabı + parola + grup + PG rolü + yetkiler):
ansible-playbook playbooks/12-kullanici-yonetimi.yml \
  -e kullanici_islem=ekle -e kullanici_ad=dba2 \
  -e kullanici_grup=ipa_dba -e kullanici_secenekler=CREATEDB,CREATEROLE

# Kapat (IPA'da devre dışı + PG NOLOGIN + oturumları kes) / yeniden aç:
ansible-playbook ... -e kullanici_islem=kapat -e kullanici_ad=dba2
ansible-playbook ... -e kullanici_islem=ac    -e kullanici_ad=dba2

# TÜM mimariden sil (onay zorunlu; nesneler postgres'e DEVREDİLİR):
ansible-playbook ... -e kullanici_islem=sil -e kullanici_ad=dba2 -e kullanici_onay=EVET
```

Korumalar: `postgres`/`replicator`/`pg_*` hedeflenemez; vars.yml
listesindeki kullanıcı için sil reddedilir. Parolalar
`~/.patroni-erisim/` altında (depo dışı, kalıcı - reports/
periyodik temizlenir). Parola değişikliği depoya dokunmaz: `kpasswd`
veya IPA web arayüzü. Ayrıntı: ipa-auth-el-kitabi.md.

## Ek A: Üretim Geçiş Kontrol Listesi

Kurulum tamamlanıp canlı ortama geçmeden önce her madde doğrulanmalıdır.

```
[ ] 1.  Tüm parolalar vault'ta üretim değerleriyle güncellendi
        ansible-vault edit inventory/group_vars/all/vault.yml
        # şablonla gelen hiçbir varsayılan değer kalmamalı - denetim:
        #   ansible-playbook playbooks/00-preflight.yml -e preflight_default_password_action=fail

[ ] 2.  .vault_pass dosyasının izni 0400 yapıldı
        ls -la .vault_pass   # -r-------- olmalı

[ ] 3.  pg_hba.conf'ta "0.0.0.0/0" kuralı kaldırıldı
        pt-config-edit ile pg_hba listesini kontrol et

[ ] 4.  HAProxy stats sayfasına kimlik doğrulama eklendi
        # /etc/haproxy/haproxy.cfg içinde: stats auth admin:GuvenliParola

[ ] 5.  TLS sertifikaları kuruldu (bölüm 20.7)
        - etcd TLS aktif
        - Patroni REST API TLS aktif
        - PostgreSQL SSL aktif
        - PgBouncer TLS aktif

[ ] 6.  SSH parola kimlik doğrulaması kapatıldı
        grep "PasswordAuthentication no" /etc/ssh/sshd_config

[ ] 7.  Yedekleme stratejisi kuruldu ve test edildi
        - etcd snapshot cron aktif: crontab -u etcd -l
        - pg_basebackup test geri yüklemesi başarılı
        - pgBackRest stanza kuruldu: pgbackrest --stanza=pg-cluster info

[ ] 8.  Failover testi başarıyla tamamlandı
        sırasıyla pt-switchover, pt-list ve pt-history

[ ] 9.  DR tatbikatı yapıldı (Ek C)

[ ] 10. İzleme ve alarm sistemi kuruldu
        - Prometheus scrape konfigürasyonu
        - Alertmanager alert kuralları
        - Grafana dashboard'lar

[ ] 11. SELinux Enforcing modda
        getenforce   # Enforcing

[ ] 12. Firewall kuralları sadece gerekli IP'lere ve portlara izin veriyor
        firewall-cmd --list-all   # Her node'da

[ ] 13. OOM koruması doğrulandı
        for svc in etcd patroni; do
          pid=$(systemctl show $svc -p MainPID | cut -d= -f2)
          echo "$svc: $(cat /proc/$pid/oom_score_adj)"
        done
        # Tümü -1000 olmalı

[ ] 14. pt-list: 1 Leader ve 2 Replica streaming olmalı
[ ] 15. etcd-health: 3/3 sağlıklı olmalı
[ ] 16. ha-backends: pg_primary UP ve pg_replicas UP olmalı
[ ] 17. kl-vip: VIP aktif olmalı
[ ] 18. pb-pools: cl_waiting = 0 olmalı
[ ] 19. Güvenlik raporu (reports/security-report-*.html): 0 AVC olmalı
[ ] 20. Sağlık raporu (reports/infra-health-*.html): tüm servisler yeşil olmalı
        # Replikasyon slotları: wal_status=reserved, arşivleyici: ok (bölüm 4.8)
[ ] 21. DCS tutarlılığı: ansible-playbook playbooks/10-dcs-guncelle.yml
        # (dry-run) çıktısı "Değişiklik yok - DCS istenen durumla zaten uyumlu." olmalı (bölüm 17.5)

```

---

## Ek B: Günlük Rutin Kontrol Listesi

Her sabah (sabah vardiyası başı) çalıştırılacak komutlar:

```bash
#!/bin/bash
# Günlük HA sağlık kontrolü - patroni01'de çalıştır

echo "===== $(date '+%Y-%m-%d %H:%M') HA GÜNLÜK KONTROL ====="

echo "--- KÜME DURUMU ---"
pt-list

echo "--- etcd SAĞLIK ---"
etcd-health

echo "--- HAProxy BACKEND ---"
ha-backends

echo "--- VIP ---"
kl-vip

echo "--- DİSK KULLANIMI ---"
infra-disk

echo "--- SERVİS DURUMLARI ---"
infra-services

echo "--- OOM KONTROL (son 24 saat) ---"
infra-oom-check

echo "--- REPLIKASYON DURUMU ---"
pg-repl-status

echo "--- KRİTİK SİSTEM MESAJLARI (son 24 saat) ---"
journalctl --since "24 hours ago" -p crit..emerg --no-pager | tail -20
```

Beklenen sağlıklı çıktı:
```
[ ] 1. pt-list: 1 Leader (running) ve 2 Replica (streaming) olmalı, aynı TL, Lag=0
[ ] 2. etcd-health: 3/3 sağlıklı olmalı
[ ] 3. ha-backends: pg_primary UP ve pg_replicas UP olmalı (en az 2 UP)
[ ] 4. kl-vip: 10.10.0.43 haproxy01 veya haproxy02'de olmalı
[ ] 5. infra-disk: /var/lib/pgsql ve /var/lib/pgwal %80'den az dolu olmalı
[ ] 6. infra-services: etcd, patroni, haproxy, keepalived, pgbouncer tümü active olmalı
[ ] 7. infra-oom-check: "OOM kill yok" çıkmalı
[ ] 8. pg-repl-status: Replica'lar streaming olmalı, lag < 10MB
[ ] 9. Kritik mesaj: çıktı boş olmalı (mesaj yoksa sağlıklı)
```

Olağan dışı bir durum bulunursa ilgili `*-diagnose` takma adını çalıştırın:
- Patroni/etcd/HAProxy/VIP/PgBouncer sorununda ilgili düğümde `infra-diagnose`
  (düğüm tipini algılar, tüm bileşenleri analiz eder); PG odaklı: `pg-diagnose`

---

## Ek C: DR Tatbikat Checklist (6 Ayda Bir)

DR tatbikatı, gerçek bir felaket anında prosedürlerin işleyeceğini doğrular.
Test ortamında her 6 ayda bir yapılması önerilir.

> **UYARI:** Bu listedeki `pt-switchover`, `systemctl stop patroni`, `systemctl stop keepalived`, `rm -rf /var/lib/pgwal/*` + `pt-reinit` ve `etcdctl member remove` adımları hizmet kesintisi üretir ve veri siler. Canlı sistemde onaysız çalıştırmayın.

```
[ ] 1.  etcd snapshot alındı ve doğrulandı (dosya adını etcd-snapshot yazdırır)
        etcd-snapshot && etcdutl snapshot status /backup/etcd-manual-<tarih-saat>.db

[ ] 2.  PostgreSQL basebackup test geri yüklemesi yapıldı
        pg_basebackup ile yeni dizine al, patroni'yi başlat, pt-list OK olmalı

[ ] 3.  Planlı switchover test edildi
        pt-switchover yapıldı, pt-list ile yeni leader doğrulandı, pt-history incelendi

[ ] 4.  Failover simülasyonu yapıldı (Primary'de Patroni durduruldu)
        ssh patroni01 "systemctl stop patroni"
        pt-list: yeni leader seçilmiş olmalı
        ssh patroni01 "systemctl start patroni" sonrası replica olarak dönmeli

[ ] 5.  VIP geçişi test edildi
        ssh haproxy01 "systemctl stop keepalived"
        kl-vip: haproxy02 MASTER olmalı
        ssh haproxy01 "systemctl start keepalived"

[ ] 6.  Replica reinit test edildi
        ssh patroni02 "rm -rf /var/lib/pgwal/*"
        pt-reinit patroni02.example.com sonrası pt-list'te streaming olmalı

[ ] 7.  etcd quorum kurtarma testi yapıldı
        Tek üyeden kurtarma (etcd-aksaklik-giderme-proseduru.md bölüm 7.6) test kümesinde uygulandı

[ ] 8.  HAProxy/VIP yeniden kurulumu test edildi
        ansible-playbook playbooks/02-haproxy.yml --check

[ ] 9.  RTO/RPO hedefleri ölçüldü ve belgelendi
        - Failover sonrası servis erişilebilir oluş süresi (RTO hedef: < 30sn)
        - Son başarılı checkpoint'ten itibaren veri kaybı (RPO hedef: < 60sn)

[ ] 10. Tüm prosedürler güncel ve çalışır durumda belgede yer alıyor
```

---

## Ek D: Performans Ayarı

### D.0 Disk Kalibrasyonu - Parametreler Tahminle Değil Ölçümle

Donanım sınıfına göre hazırlanmış tablolar ("NVMe için 1.0") yanıltabilir (ör. yazma
önbelleği etkisi - bölüm 18.15). Yeni depolamada (özellikle fiziksel FC-NVMe geçişinde):

> **UYARI:** `11-disk-kalibrasyon.yml -e disk_kalib_full=true` - `fio` ve dsync yazma testiyle veri/WAL disklerinde yoğun IO üretir; çalışan veritabanında sorgu ve commit gecikmesini artırabilir (etkisi ölçülmedi). Canlı sistemde onaysız çalıştırmayın.

```bash
ansible-playbook playbooks/11-disk-kalibrasyon.yml -e disk_kalib_full=true
# Rapor: reports/disk-kalibrasyon-<host>-<tarih>.txt
#   random_page_cost (8k rastgele/sıralı oranı), effective_io_concurrency
#   (IOPS'un artmayı bıraktığı düzey), fsync medyan/p95 + iki ayrı hız düzeyinin (önbellek tükenmesi) tespiti
# Uygulama: vars.yml güncellenir, sonra 10-dcs-guncelle.yml çalıştırılır (yeniden yükleme yeterli)
```

### D.1 PostgreSQL Parametre Optimizasyonu

Küme genelindeki parametre değişikliklerinin tümü Patroni DCS üzerinden tek komutla uygulanır:

```bash
pt-config-edit
```

```yaml
bootstrap:
  dcs:
    postgresql:
      parameters:
        # -- Bellek ----------------------------------------------------
        shared_buffers:             '1GB'     # RAM'in yaklaşık %25'i
        effective_cache_size:       '3GB'     # RAM'in yaklaşık %75'i (tahmini işletim sistemi önbelleği)
        work_mem:                   '16MB'    # max_connections x work_mem < RAM x 0.25
        maintenance_work_mem:       '256MB'   # VACUUM, CREATE INDEX, REINDEX için
        huge_pages:                 'try'     # Büyük sayfalar (HugeTLB - performans)

        # -- WAL -------------------------------------------------------
        wal_buffers:                '64MB'
        wal_compression:            'lz4'     # PG 15+: lz4 / zstd / pglz / off
        max_wal_size:               '2GB'
        min_wal_size:               '512MB'
        checkpoint_completion_target: 0.9

        # -- I/O -------------------------------------------------------
        random_page_cost:           1.1       # SSD için (HDD: 4.0)
        effective_io_concurrency:   200       # SSD için (HDD: 2)
        io_method:                  'io_uring' # PG 18: io_uring / worker / sync

        # -- Bağlantı --------------------------------------------------
        max_connections:            250
        idle_in_transaction_session_timeout: '10min'  # İşlem içinde boşta bekleyen oturumları sonlandır
        lock_timeout:               '5s'

        # -- Paralellik -----------------------------------------------
        max_parallel_workers:             4
        max_parallel_workers_per_gather:  2
        max_worker_processes:             8

        # -- Planlayıcı ---------------------------------------------------
        default_statistics_target:  100
        from_collapse_limit:        8
        join_collapse_limit:        8

        # -- Günlük kaydı ---------------------------------------------------
        log_min_duration_statement:   500     # 500ms üstü sorguları günlüğe yaz
        log_checkpoints:              'on'
        log_lock_waits:               'on'
        log_temp_files:               0       # Tüm geçici dosyaları günlüğe yaz
        log_autovacuum_min_duration:  250     # 250ms üstü autovacuum işlemlerini günlüğe yaz
        deadlock_timeout:             '1s'
```

> **UYARI:** `patronictl restart pg-cluster --scheduled now` - tüm üyelerde PostgreSQL yeniden başlar; bağlantılar kopar, yazma kesilir. Parametre değişikliklerinin (`pt-config-edit`, `patronictl reload`) çalışan yük üzerindeki etkisi ölçülmedi. Canlı sistemde onaysız çalıştırmayın.

```bash
# Değişiklik sonrası - hangi parametreler yeniden başlatma bekliyor?
pt-list   # "Pending restart" sütunu

# Yeniden yükleme yeterli olanlar (çoğu parametre)
patronictl -c /etc/patroni/patroni.yml reload pg-cluster

# Yeniden başlatma gerektirenler (shared_buffers, huge_pages, max_connections vb.)
patronictl -c /etc/patroni/patroni.yml restart pg-cluster --scheduled now
```

### D.2 HAProxy Performans Ayarı

```haproxy
# Projenin ürettiği değerler (kısaltılmış; tam örnek: bölüm 9.6). Değerler elle değil,
# vars.yml ve auto_tune üzerinden değiştirilir.
global
    maxconn 4000                    # auto_tune: nbthread x 2000
    nbthread 2                      # auto_tune: max(2, min(8, vCPU/4))

defaults
    timeout connect 5s
    timeout client  8h              # sessiz ve uzun veritabanı işlemleri kesilmesin
    timeout server  8h
    timeout check   2s
    timeout queue   5s              # Bağlantı kuyruğu zaman aşımı

backend pg_primary
    balance first                   # yazma trafiği tek lidere gider
    default-server inter 500ms downinter 250ms fastinter 250ms rise 1 fall 2 on-marked-down shutdown-sessions
```

```bash
# Mevcut bağlantı sayısını görüntüle
echo "show info" | socat stdio /var/run/haproxy/admin.sock | \
  grep -E "CurrConns|MaxConn|Uptime"

# İş parçacığı başına yük
echo "show info" | socat stdio /var/run/haproxy/admin.sock | grep Thread
```

### D.3 PgBouncer Boyutlandırma

```
Temel formül:
  default_pool_size = pg_max_connections / (veritabanı x kullanıcı)

Örnek: 200 PG bağlantısı, 5 kullanıcı, 2 veritabanı:
  default_pool_size = 200 / (5 x 2) = 20

max_client_conn = uygulama_thread_sayısı x 1.5-2
  500 thread için max_client_conn = 750-1000
```

```ini
pool_mode = transaction       # transaction kipi önerilir
max_client_conn = 1000
default_pool_size = 20
reserve_pool_size = 5
reserve_pool_timeout = 5
```

```bash
# Havuz doluluğunu izle (cl_waiting > 0 ise havuz doldu)
psql -h /var/run/pgbouncer -p 6432 -U postgres pgbouncer -c "SHOW POOLS;"
```

### D.4 Yavaş Sorgu Analizi

> **UYARI:** `shared_preload_libraries` değişikliği PostgreSQL yeniden başlatması gerektirir (bağlantılar kopar). `pg_stat_statements_reset()` birikmiş sorgu istatistiklerini kalıcı olarak siler. Canlı sistemde onaysız çalıştırmayın.

```sql
-- pg_stat_statements extension kur (bir kez, Primary'de)
CREATE EXTENSION IF NOT EXISTS pg_stat_statements;

-- pg_stat_statements'ı etkinleştir (patronictl edit-config)
-- shared_preload_libraries: 'pg_stat_statements'
-- pg_stat_statements.max = 10000
-- pg_stat_statements.track = all

-- En çok toplam süre harcayan 10 sorgu
SELECT
  round(total_exec_time::numeric, 2)  AS total_ms,
  calls,
  round(mean_exec_time::numeric, 2)   AS mean_ms,
  round((100 * total_exec_time / sum(total_exec_time) OVER ())::numeric, 2) AS pct,
  left(query, 120)                    AS query
FROM pg_stat_statements
ORDER BY total_exec_time DESC
LIMIT 10;

-- En yavaş ortalama süreli sorgular
SELECT calls, round(mean_exec_time::numeric, 2) AS mean_ms,
       stddev_exec_time::int AS stddev_ms, left(query, 120)
FROM pg_stat_statements
WHERE calls > 10
ORDER BY mean_exec_time DESC
LIMIT 10;

-- En çok çağrılan sorgular
SELECT calls, round(mean_exec_time::numeric, 2) AS mean_ms, left(query, 120)
FROM pg_stat_statements
ORDER BY calls DESC
LIMIT 10;

-- I/O baskısı olan sorgular (shared_blks_read yüksek)
SELECT shared_blks_read, shared_blks_hit,
       round(shared_blks_hit::numeric/(shared_blks_hit+shared_blks_read+1)*100,1) AS hit_pct,
       left(query, 120)
FROM pg_stat_statements
WHERE shared_blks_read > 1000
ORDER BY shared_blks_read DESC
LIMIT 10;

-- İstatistikleri sıfırla (analiz tamamlandıktan sonra)
SELECT pg_stat_statements_reset();
```

### D.5 Index Analizi

> **UYARI:** `pg_prewarm` - tablonun tamamını diskten okur (yoğun okuma IO'su) ve önbellekteki başka sayfaları dışarı itebilir; etkisi ölçülmedi. Canlı sistemde onaysız çalıştırmayın.

```sql
-- Kullanılmayan indexler (idx_scan = 0)
SELECT schemaname, relname, indexrelname,
       pg_size_pretty(pg_relation_size(indexrelid)) AS size
FROM pg_stat_user_indexes
WHERE idx_scan = 0
  AND indexrelname NOT LIKE '%pkey%'
  AND indexrelname NOT LIKE '%uniq%'
ORDER BY pg_relation_size(indexrelid) DESC;

-- Büyük indexler
SELECT schemaname, relname, indexrelname,
       pg_size_pretty(pg_relation_size(indexrelid)) AS index_size,
       idx_scan
FROM pg_stat_user_indexes
ORDER BY pg_relation_size(indexrelid) DESC
LIMIT 20;

-- Eksik index adayları (sıralı tarama > index taraması)
SELECT schemaname, relname,
       seq_scan, seq_tup_read,
       idx_scan,
       CASE WHEN seq_scan > 0
            THEN round(seq_tup_read::numeric / seq_scan, 0)
            ELSE 0
       END AS avg_seq_reads
FROM pg_stat_user_tables
WHERE seq_scan > 100
  AND seq_tup_read / GREATEST(seq_scan, 1) > 1000
ORDER BY seq_tup_read DESC
LIMIT 20;

-- Önbellek hit oranı (>0.99 olması lazım)
SELECT
  sum(heap_blks_hit)::float / NULLIF(sum(heap_blks_hit) + sum(heap_blks_read), 0) AS cache_hit_ratio
FROM pg_statio_user_tables;

-- Düşükse shared_buffers artır veya pg_prewarm ile tabloyu önbelleğe al
CREATE EXTENSION IF NOT EXISTS pg_prewarm;
SELECT pg_prewarm('public.my_large_table');
```

### D.6 Checkpoint ve WAL Analizi

```sql
-- Checkpoint istatistikleri (PG 17+: pg_stat_checkpointer;
-- eski pg_stat_bgwriter kolonları PG 18'de yoktur)
SELECT num_timed, num_requested,
       write_time / 1000 AS write_sec,
       sync_time / 1000  AS sync_sec,
       buffers_written, stats_reset
FROM pg_stat_checkpointer;

-- bgwriter tarafı:
SELECT buffers_clean, maxwritten_clean, buffers_alloc FROM pg_stat_bgwriter;

-- Backend'in kendi yazdığı buffer'lar (eski buffers_backend) artık pg_stat_io'da:
SELECT sum(writes) FROM pg_stat_io
WHERE backend_type='client backend' AND object='relation';

-- num_requested yüksekse max_wal_size artır
-- veya checkpoint_completion_target artır

-- WAL üretim hızı
SELECT pg_size_pretty(pg_wal_lsn_diff(pg_current_wal_lsn(), '0/0'::pg_lsn)) AS total_wal;

-- WAL istatistikleri (PG 18)
SELECT wal_records, wal_fpi,
       pg_size_pretty(wal_bytes::bigint)  AS wal_bytes,
       wal_buffers_full, stats_reset
FROM pg_stat_wal;

-- WAL yazma/fsync süreleri (PG 17+: pg_stat_io):
SELECT writes, fsyncs,
       round(write_time::numeric,2) AS write_ms,
       round(fsync_time::numeric,2) AS fsync_ms
FROM pg_stat_io WHERE object = 'wal' AND writes > 0;
```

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
| `etcd-leader-key` | etcd | `etcdctl --endpoints="$ETCD_ENDPOINTS" get /service/<patroni_scope>/leader` |
| `etcd-members` | etcd | `etcdctl --endpoints="$ETCD_ENDPOINTS" member list --write-out=table` |
| `etcd-snapshot` | etcd | `(f=/backup/etcd-manual-$(date +%F-%H%M%S).db; etcdctl --endpoints=<etcd_scheme>://<node_cluster_ip>:2379 snapshot save "$f" && echo "Snapshot: $f")` |
| `ha-backends` | HAProxy | kabuk işlevi (birden çok komut çalıştırır; tanımı `/etc/profile.d` altındaki takma ad dosyasındadır) |
| `ha-disable-server` | HAProxy | `ha-drain` |
| `ha-enable-server` | HAProxy | `ha-ready` |
| `ha-info` | HAProxy | `$_HA_CLI show info 2>/dev/null \|\| _pa_err "HAProxy socket bulunamadı"` |
| `ha-reload` | HAProxy | `systemctl reload haproxy` |
| `ha-status` | HAProxy | `systemctl status haproxy` |
| `infra-cgroup` | Sistem Kaynakları | `systemctl status user-$(id -u).slice --no-pager 2>/dev/null \| head -12` |
| `infra-cpu` | Sistem Kaynakları | `top -bn1 \| head -5` |
| `infra-diagnose` | Tam Tanı | kabuk işlevi (birden çok komut çalıştırır; tanımı `/etc/profile.d` altındaki takma ad dosyasındadır) |
| `infra-disk` | Sistem Kaynakları | `df -hT \| grep -E "Filesystem\|xfs\|ext4\|/dev/"` |
| `infra-mem` | Sistem Kaynakları | `free -h` |
| `infra-oom-check` | Güvenlik | `journalctl -k --no-pager \| grep -i "oom\\|out of memory" \| tail -10` |
| `infra-services` | Yerel Servisler | `infra-status` |
| `kl-log-vrrp` | Keepalived | `journalctl -u keepalived -n 50 --no-pager \| grep -iE "VRRP\|master\|backup\|priority"` |
| `kl-status` | Keepalived | `systemctl status keepalived` |
| `kl-vip` | Keepalived | `ip addr \| grep -q "<haproxy_vip>" && _pa_ok "VIP <haproxy_vip> bu düğümde AKTİF (MASTER)" \|\| _pa_warn "VIP bu düğümde YOK (BACKUP)"` |
| `pb-pools` | PgBouncer | `$_PB_ADMIN -c "SHOW POOLS;" 2>/dev/null` |
| `pb-reload` | PgBouncer | `$_PB_ADMIN -c "RELOAD;" 2>/dev/null && $_PB_RO_ADMIN -c "RELOAD;" 2>/dev/null && _pa_ok "Her iki havuz yeniden yüklendi"` |
| `pb-status` | PgBouncer | `systemctl status pgbouncer pgbouncer-ro` |
| `pg-cache-hit` | Önbellek / performans | `$_PSQL -c "SELECT datname, round(100*blks_hit/NULLIF(blks_hit+blks_read,0),2) AS cache_hit_pct, blks_hit, blks_read FROM pg_stat_database WHERE datname NOT LIKE 'template%' ORDER BY cache_hit_pct;" postgres` |
| `pg-diagnose` | Aksaklık Tespiti | kabuk işlevi (birden çok komut çalıştırır; tanımı `/etc/profile.d` altındaki takma ad dosyasındadır) |
| `pg-locks` | Kilitler | `$_PSQL -c "SELECT l.pid, mode, granted, relation::regclass AS table, left(a.query,80) AS query FROM pg_locks l JOIN pg_stat_activity a USING(pid) WHERE relation IS NOT NULL ORDER BY granted, pid;" postgres` |
| `pg-primary` | Bağlantı | `$PSQL_BIN -h <haproxy_vip> -p <haproxy_write_port> -U postgres postgres` |
| `pg-repl-status` | Replikasyon | `$_PSQL -c "SELECT application_name, client_addr, state, write_lag, flush_lag, replay_lag, sync_state FROM pg_stat_replication ORDER BY application_name;" postgres` |
| `pg-replica` | Bağlantı | `pg-connect-ro` |
| `pg-slow` | Yavaş sorgular / pg_stat_statements | `$_PSQL -c "SELECT pid, usename, now()-query_start AS duration, left(query,100) AS query, state, wait_event FROM pg_stat_activity WHERE state != 'idle' AND now()-query_start > interval '5 seconds' ORDER BY duration DESC;" postgres` |
| `pt-config-edit` | Yapılandırma | `patronictl -c $PATRONI_CONFIG edit-config` |
| `pt-config-show` | Yapılandırma | `patronictl -c $PATRONI_CONFIG show-config` |
| `pt-failover` | Lider / switchover / bakım | `patronictl -c $PATRONI_CONFIG failover` |
| `pt-history` | Küme Durumu | `patronictl -c $PATRONI_CONFIG history` |
| `pt-list` | Küme Durumu | `patronictl -c $PATRONI_CONFIG list` |
| `pt-pause` | Lider / switchover / bakım | `patronictl -c $PATRONI_CONFIG pause` |
| `pt-reinit` | Lider / switchover / bakım | `patronictl -c $PATRONI_CONFIG reinit <patroni_scope>` |
| `pt-resume` | Lider / switchover / bakım | `patronictl -c $PATRONI_CONFIG resume` |
| `pt-switchover` | Lider / switchover / bakım | `patronictl -c $PATRONI_CONFIG switchover` |

<!-- takma-ad-eki: son -->
