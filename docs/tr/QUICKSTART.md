# QUICKSTART - patroni-kurulum

[English](../en/QUICKSTART.md) | **Türkçe**

**Sürüm:** v2.6.1 (2026-12-09) | **Destek:** destek@akyuz.tech

Tek sayfalık operatör başlangıç rehberi. Tüm komutlar `patroni-kurulum/`
dizininden çalıştırılır. Playbook'lar **idempotenttir**: kurulu sistemde
yeniden çalıştırmak güvenlidir - değişiklik yoksa hiçbir servis yeniden başlamaz,
sunucu yeniden başlatılmaz. Denetleyiciye (localhost) hiçbir sistem değişikliği uygulanmaz.

> Ön koşul: denetleyicide `ansible-core` ve `python3` kurulu; hedef sunucular
> açık, işletim sistemi kurulu, diskler bağlanmış (prebuilt kipi). `sshpass` yalnız parola
> tabanlı SSH kullanılacaksa gerekir (örnek envanter anahtar tabanlıdır).
>
> Paket depoları: proje RHEL 9 ve Satellite ile sınanmıştır. AlmaLinux 9, Rocky Linux 9 ya da
> Oracle Linux 9 üzerinde kurulumdan önce gerekli depoları açın; depo listesi ve komutlar
> `README.tr.md` içindeki "Sınanan ortam ve paket depoları" bölümündedir.

---

## 1. Envanteri düzenle

`inventory/infra.yml` - **tek envanter**, patroni + haproxy gruplarını birleştirir.
Ansible varsayılan olarak bu dosyayı kullanır (`ansible.cfg: inventory = inventory/infra.yml`).

Düzenlenecek alanlar:
- `patroni` grubu: her düğüm için `ansible_host`, `ansible_user`, `ansible_ssh_private_key_file`, `node_name`, `node_public_ip`, `node_cluster_ip`
- `haproxy` grubu: her düğüm için `ansible_host`, `ansible_user`, `ansible_ssh_private_key_file`, `keepalived_state` (MASTER/BACKUP), `keepalived_priority`
- SSH erişimi örnek envanterde **anahtar tabanlıdır** (`ansible_ssh_private_key_file`);
  envanterde `ansible_password` yoktur (`kurulum_ortami: uretim` iken preflight
  envanterdeki düz metin `ansible_password` değerinde durur).
- `backup` grubu (**İSTEĞE BAĞLI** - yedekleme kipini belirler): tanımlıysa tüm
  mimari pgBackRest yedeklemesiyle kurulur (PITR); **yedeksiz kurulum için
  bu grubu yorum satırına çevirin ya da silin**. Yedekleme sunucusu açık olmalı - kapalıysa
  00-preflight kurulumu başlamadan durdurur.
- `node_name`, `inventory/group_vars/all/vars.yml` içindeki `nodes[].name` ile birebir aynı olmalı (etcd initial-cluster).

## 2. Değişkenleri düzenle

`inventory/group_vars/all/vars.yml` (tüm ayarlar bu dosyadadır):
- `kurulum_ortami`: `lab` (örnek envanterdeki değer) veya `uretim` - `uretim`
  iken preflight şablon parolalarda ve laboratuvar kolaylıklarında durur
- `vm_arch`: `x86_64` veya `aarch64`
- `nodes`: isim/IP/MAC üçlüsü (envanterle tutarlı)
- `networks`: public ağ ve küme ağı için alt ağ ve ağ geçidi
- `postgres_version`: 18 (varsayılan; PGDG deposundan kurulur)
- `haproxy_vip`, `keepalived_vrid`: VIP ve ağda benzersiz VRID
- portlar (haproxy_*_port, pgbouncer_*_port) ve PgBouncer havuz ayarları
- `ntp_servers` (en az 3, IP) + `ntp_minsources` (2) - chrony rolü tüm düğümlere yazar
- `dns_servers` + `dns_search` + `resolver_dogrulama_adi` - resolver rolü public ağ arayüzünün NetworkManager bağlantısına yazar
- İsteğe bağlı bütünleştirmeler örnek envanterde **kapalıdır**: `ipa_auth_enabled: false`;
  merkezi syslog / PCP / Grafana adresleri (`izleme_syslog_sunucu`,
  `izleme_pmlogger_kaynaklari`, `izleme_pmproxy_kaynaklari`, `izleme_grafana_sunucu`)
  boştur. Kullanacaksanız kendi adreslerinizi yazın.

## 3. Vault parolalarını ayarla

Sırlar `inventory/group_vars/all/vault.yml` dosyasında tutulur. Bu dosya depoda
yoktur; `vault.yml.example` kopyalanarak oluşturulur ve her değer
`ansible-vault encrypt_string` ile şifrelenir (satır içi vault, AES256). Vault
parolası depo kökündeki `.vault_pass` dosyasından (git tarafından yok sayılır)
`tools/vault-pass.sh` ile otomatik okunur (`ansible.cfg` içindeki `vault_password_file` ayarı):

```bash
cp inventory/group_vars/all/vault.yml.example inventory/group_vars/all/vault.yml
echo 'GüçlüVaultParolası' > .vault_pass && chmod 0400 .vault_pass
# Her değişken için: çıktıyı vault.yml içindeki ilgili değerin yerine yapıştır
ansible-vault encrypt_string 'GerçekParola' --name '<değişken_adı>'
```

**İç sertifika kökü (TEK SEFERLİK).** TLS varsayılan olarak etkindir. CA
kasada yoksa her çalıştırma (özellikle AWX'te, konteyner geçici olduğu için) yeni
CA üretir ve sertifikalar birbirini tutmaz:

```bash
grep -q vault_tls_ca_key inventory/group_vars/all/vault.yml || \
  ansible-playbook playbooks/15-pki-kalici.yml     # CA'yı vault.yml'e yazar
# vault.yml yalnız ŞİFRELİ değerler içeriyorsa KENDİ ÖZEL deponuza işleyin (herkese açık depoya değil):
git add inventory/group_vars/all/vault.yml && git commit -m "PKI: iç CA kalıcı"
```

## 4. Koleksiyonlar ve bağlantı doğrulaması

Gerekli Ansible koleksiyonları depoda `collections/` altında gelir
(`ansible.cfg: collections_path = ./collections`); Galaxy'den hiçbir şey
kurulmaz, ayrı bir kurulum adımı gerekmez.

```bash
# Koleksiyon kurulumu GEREKMEZ (collections/ depoyla birlikte gelir).
# sshpass: yalnız parola tabanlı SSH kullanacaksanız (örnek envanter anahtar tabanlıdır):
#   dnf install -y sshpass
ls collections/ansible_collections     # ansible/ ve community/ görünmeli
```

Bağlantıyı doğrula:

```bash
ansible all -m ping
```

## 4b. İşletim sistemi güncellemesi (otomatik)

```bash
ansible-playbook playbooks/00b-kurulum-guncelleme.yml
# Tüm paketler güncellenir; gerekirse sunucular yeniden başlatılır (küme henüz yok).
# Çalışan/kurulu kümede hiçbir şey yapmaz; orada playbooks/19-kontrollu-yama.yml kullanılır
```

> **UYARI:** `playbooks/00b-kurulum-guncelleme.yml` - tüm paketleri günceller ve
> gerekirse sunucuları yeniden başlatır. `playbooks/19-kontrollu-yama.yml` -
> çalışan kümede düğümleri sırayla yamalar/yeniden başlatır; etkisi bu belgede
> ölçülmedi. Canlı sistemde onaysız çalıştırmayın.

## 5. Patroni kur

```bash
ansible-playbook playbooks/01-patroni.yml
# Doğrulama: reports/patroni-kurulum-*.html
```

## 6. HAProxy / Keepalived / PgBouncer kur

```bash
ansible-playbook playbooks/02-haproxy.yml
# Doğrulama: reports/haproxy-kurulum-*.html
```

## 6b. Yedekleme kur (OPSİYONEL - inventory'de `backup` grubu tanımlıysa)

> **UYARI:** `playbooks/08-backup.yml` - arşivlemeyi açarken PostgreSQL
> düğümlerine sıralı yeniden başlatma (rolling restart) uygular ve ilk FULL yedeği alır (yedek
> süresince IO yükü; etkisi ölçülmedi). Canlı sistemde onaysız çalıştırmayın.

```bash
ansible-playbook playbooks/08-backup.yml
# Yedek sunucusu + arşivleme (sıralı yeniden başlatma) + stanza + İLK FULL yedek.
# Yedeksiz kurulumda bu adım atlanır (backup grubu yoksa play'ler hiçbir şey yapmadan geçer).
# Geçici kapatma: -e backup_enabled=false (mevcut kümede arşivi de kapatır)
# SEÇENEK 3 - merkezi pgBackRest sunucusuna İKİNCİ kopya (hibrit):
#   repo2 değişkenleri vars.yml BÖLÜM G içindedir; merkezi sunucu için yapılandırma
#   paketi: --tags repo2 -e pgbackrest_repo2_enabled=true
#   (ayrıntı: yedekleme-pgbackrest-plani.md bölüm 9b)
# Doğrulama (yedek sunucusunda): sudo -u pgbackrest pgbackrest --stanza=pg-cluster info
# PITR prosedürü: yedekleme-pgbackrest-plani.md
```

## 7. Güvenlik sertleştirme uygula (yalnız İLK koşuda seri reboot)

> **UYARI:** `playbooks/03-security.yml` - ilk sertleştirmede düğümleri sırayla
> yeniden başlatır; sonraki çalıştırmalarda ek dosyası (drop-in) değişen servislere
> sıralı yeniden başlatma uygular. Çalışan kümedeki etkisi ölçülmedi. Canlı sistemde onaysız
> çalıştırmayın.

```bash
ansible-playbook playbooks/03-security.yml
# İlk sertleştirmede düğümler SIRAYLA yeniden başlatılır (açılış doğrulaması).
# SONRAKİ çalıştırmalarda yeniden başlatma YOK (sec_reboot_policy: auto): değişiklik yoksa
# hiçbir şey yapılmaz; ek dosyası (drop-in) değişen servisler sırayla yeniden başlatılır.
# Her çalıştırmada yeniden başlatma istenirse: -e sec_reboot_policy=always
# Yavaş donanım: -e sec_reboot_timeout=600 -e sec_reboot_stabilize=60
# Çıktı: reports/security-report-*.html
```

## 8. PCP performans izleme (opsiyonel ama önerilir)

```bash
ansible-playbook playbooks/04-pcp-setup.yml
```

Varsayılan: uygulama bazlı izleme - hotproc (yalnızca eşiği aşan süreçler
arşivlenir; ADMIN-HANDBOOK bölüm 12.4) + bcc netproc (süreç başına TCP/UDP;
bölüm 12.5). Tüm süreçlerin kaydı için: `-e pcp_proc_logging=full`.

## 8.5 Disk kalibrasyonu (fiziksel ortamda ZORUNLU)

> **UYARI:** `playbooks/11-disk-kalibrasyon.yml` (özellikle `-e disk_kalib_full=true`)
> - depolamayı ölçmek için diske yoğun IO yükü bindirir; çalışan veritabanını
> yavaşlatabilir, etkisi ölçülmedi. Canlı sistemde onaysız çalıştırmayın.

```bash
# Depolamayı ÖLÇER, vars.yml için parametre önerir (random_page_cost,
# effective_io_concurrency, fsync/commit üst sınırı, yazma önbelleği tespiti):
ansible-playbook playbooks/11-disk-kalibrasyon.yml -e disk_kalib_full=true
# Rapor: reports/disk-kalibrasyon-<host>-<tarih>.txt
# Uygulama: vars.yml güncellenir, sonra playbooks/10-dcs-guncelle.yml çalıştırılır
```

## 9. Performans testi (pgbench)

> **UYARI:** `playbooks/05-db-test.yml` (`pgbench`) - kümeye gerçek CPU/IO/WAL
> yükü bindirir; aynı kümedeki uygulamaları yavaşlatabilir, etkisi ölçülmedi.
> Canlı sistemde onaysız çalıştırmayın.

```bash
ansible-playbook playbooks/05-db-test.yml \
  -e db_test_scale=200 -e db_test_duration=120
# Çıktı: reports/db-test-*.html
```

## 10. Sağlık raporu al

```bash
ansible-playbook playbooks/06-health-report.yml
# Çıktı: reports/infra-health-*.html  ve  .txt
```

Raporlar ayrıca kümenin **ilk patroni düğümünde** `/var/log/patroni-kurulum/`
altına kopyalanır (AWX/EE çalıştırmalarında kalıcı kopya budur).

## 10b. As-built paket manifesti + kesinti ölçümü

```bash
ansible-playbook playbooks/13-stack-manifest.yml
# Çıktı: reports/stack-*.json + her düğümde /etc/patroni-kurulum/stack.json
#        Beyan edilen serilerden (pkg_version_pins) sapma varsa listelenir.

# Failover/switchover kesinti süresi ölçümü (bakım zaman diliminde - kümede kesintiye yol açar)
ansible-playbook playbooks/14-kesinti-olcumu.yml -e kesinti_onay=EVET
```

> **UYARI:** `playbooks/13-stack-manifest.yml` - kurulum sonu AIDE taban
> çizgisini de günceller: her düğümde `aide --update` çalıştırır (en düşük
> CPU/IO önceliğiyle: `nice -n 19 ionice -c3`); AIDE'nin izlediği tüm dosya
> ağacını okur, disk okuma yükü üretir. Etkisi ölçülmedi. Canlı sistemde
> onaysız çalıştırmayın.

> **UYARI:** `playbooks/14-kesinti-olcumu.yml` - bilerek failover/switchover
> yaptırır; lider değişir, bağlantılar kopar (kısa yazma kesintisi). Yalnız
> bakım zaman diliminde çalıştırılır; canlı sistemde onaysız çalıştırmayın.

## 10c. Kurulum sonu belgeleri (ODT/A4)

HTML raporlar ekranda inceleme içindir; paylaşım ve baskı için ODT üretilir
(aynı veriden, HTML/TXT raporlar korunur):

```bash
ansible-playbook playbooks/16-teslim-belgeleri.yml
# Çıktı: reports/odt/kurulum-sonu-raporu-*.odt (özet rapor)  ve
#        reports/odt/teslim-raporu-*.odt (imzalanabilir kabul formu)
#        (aynı adla .md kopyaları da reports/odt/ altında kalır; ODT'ler ilk
#        patroni düğümüne de kopyalanır; sayfa boyutu A4 doğrulanır)

# Kurum/ortam bilgisi vars.yml'deki teslim_* değişkenlerinden gelir.
# Değer yalnız bu çalıştırma için verilecekse ÇOK KELİMELİ değer JSON ile yazılır:
ansible-playbook playbooks/16-teslim-belgeleri.yml \
  -e '{"teslim_kurum":"ABC Kurumu","teslim_ortam":"Üretim"}'
```

## 11. FreeIPA kimlik doğrulama (opt-in - sistem test edildikten SONRA)

> **UYARI:** `playbooks/01-patroni.yml` (`ipa_auth_enabled: true` ile) -
> çalışan kümede `patroni.yml`'i yeniden üretir ve Patroni'yi yeniden yükler
> (`pg_hba.conf` yeniden yazılır); `playbooks/09-ipa-auth.yml` - PgBouncer'ı
> `auth_type=hba`'ya çevirip yeniden yükler/başlatır. Açık bağlantılara etkisi
> ölçülmedi. Canlı sistemde onaysız çalıştırmayın.

```bash
# ÖN KOŞUL 1 - düğümler IPA'ya kayıtlı olmalı (rol kayıt YAPMAZ):
#   Sunucular yeniden kurulduysa idm01'de eski host kayıtlarını temizleyip
#   her düğümde yeniden kaydedin:
#     ipa host-del <fqdn>          (idm01'de, eski kayıt varsa)
#     ipa-client-install --domain=example.com --realm=EXAMPLE.COM -p admin
# ÖN KOŞUL 2 - IPA admin kimliği (IPA nesnelerini oluşturmak için):
#   vault'a ipa_auth_admin_password ekleyin YA DA ilk patroni
#   düğümünde 'kinit admin' çalıştırın.

# vars.yml BÖLÜM H: ipa_auth_enabled: true (örnek envanterde kapalıdır; açın) + insan
# kullanıcı listesi. Sonra pg_hba IPA (pam) kuralı için 01'i, ardından 09'u çalıştırın:
ansible-playbook playbooks/01-patroni.yml     # patroni.yml yenilenir, Patroni yeniden yüklenir
ansible-playbook playbooks/09-ipa-auth.yml
# IPA hesap/grupları OTOMATİK oluşur; parolalar ~/.patroni-erisim/ altına
# yazılır (depo dışı - dosya mevcutsa parolalar yeniden çalıştırmada DEĞİŞMEZ).

# Hızlı doğrulama:
#   psql -h <VIP> -p 6432 -U svc_app_rw -d postgres   # PgBouncer, LDAP üzerinden PAM ile doğrular
#   psql -h <VIP> -p 5432 -U dba1 -d postgres          # doğrudan PG PAM
# Ayrıntı: ipa-auth-el-kitabi.md
```

## 12. Kullanıcı yönetimi (gün-2)

```bash
# Yeni DBA/uygulama kullanıcısı - IPA + PG tek komutta:
ansible-playbook playbooks/12-kullanici-yonetimi.yml \
  -e kullanici_islem=ekle -e kullanici_ad=dba2 -e kullanici_grup=ipa_dba
# kapat / ac / sil (sil: -e kullanici_onay=EVET zorunlu; tüm mimariden
# temizler, nesneler postgres'e devredilir). Parolalar:
# ~/.patroni-erisim/ (depo dışı, kalıcı - reports/ temizlenir)
```

---

## Tek komutla tam kurulum

```bash
ansible-playbook playbooks/patroni-infra-kur.yml
```

> **UYARI:** `playbooks/patroni-infra-kur.yml` - aşağıdaki tüm adımları çalıştırır: işletim sistemi
> güncellemesi (yeniden başlatma dahil), ilk güvenlik sertleştirmesinde sunucuların sırayla yeniden başlatılması ve
> `pgbench` yük testi (`05`) dahil. Çalışan kümedeki etkisi ölçülmedi. Canlı
> sistemde onaysız çalıştırmayın.

### Kurulum ne kadar sürer

Tam kurulum **yaklaşık 65-75 dakika** sürer. Sürenin uzun olması olağandır: kurulum sırasında işletim
sistemi güncellenir, sunucular iki kez yeniden başlatılır ve bazı adımlar dakikalarca çıktı vermeden
çalışır. Çalıştırmayı kesmeyin; ilerlemeyi ekrandaki `TASK [...]` satırlarından izleyin.

Aşağıdaki süreler 2026-12-08 tarihinde iki ayrı sıfırdan kurulumda ölçülmüştür (toplam 66 ve 74
dakika). Ortam: 3 veritabanı, 2 yük dengeleyici ve 1 yedek sunucusu; her biri 4 işlemci çekirdekli ve
16 GB bellekli sanal sunucu; RHEL 9.8 üzerinden 9.9 sürümüne güncelleme dahil; paketler yerel
Satellite üzerinden.

| Aşama | Yaptığı iş | Ölçülen süre |
|---|---|---|
| `00` | ön denetim | 2-3 dk |
| `00b` | işletim sistemi güncellemesi ve yeniden başlatma | 15-17 dk |
| `01` | etcd, PostgreSQL ve Patroni | 6 dk |
| `02` | HAProxy, Keepalived ve PgBouncer | 5-6 dk |
| `08` | pgBackRest ve ilk tam yedek | 2-3 dk |
| `10` | DCS tutarlılık denetimi | 1 dakikadan az |
| `03` | güvenlik sertleştirmesi ve sunucuların sırayla yeniden başlatılması | 14-17 dk |
| `04` | PCP izleme | 9-12 dk |
| `05` | `pgbench` veritabanı testi | 4 dk |
| `06` | sağlık raporu | 4 dk |
| `07`, `13`, `16` | takma adlar, paket dökümü, teslim belgeleri | 4 dk |
| | **Toplam** | **66-74 dk** |

Süre sizin ortamınızda farklı olabilir. En çok değişen kalemler: bekleyen işletim sistemi
güncellemelerinin sayısı (`00b`), paket deposuna erişim hızı ve disk hızı. Sunucular zaten güncelse
`00b` aşaması kısalır. `19-kontrollu-yama.yml` ile sonradan yapılan güncelleme aynı ortamda, her
sunucuda bir güvenlik yaması ve yeniden başlatma ile 9 dakika sürmüştür.

Sıra: `00` ön denetim (preflight), `00b` işletim sistemi güncellemesi (yeniden başlatma dahil), `01`, `02`, `08`, `10`, `03`
(AIDE dahil), `04`, `05`, `06`, `07`, `13` (kurulan paket listesi + AIDE taban çizgisi) ve son olarak `16`
(kurulum sonu raporu + kabul formu, md + ODT/A4). Operatör çeklistinde her adım
`tools/operator-kontrol.sh <adım> calistir` ile çalıştırılır.

Ana akış, yedekleme adımından sonra `10-dcs-guncelle.yml`'i **deneme çalıştırması
(DRY-RUN)** olarak kendiliğinden çalıştırır: sıfırdan kurulumda beklenen çıktı **"Değişiklik yok"**
(kurulumun tutarlı olduğunun kanıtı). Fark çıkarsa tablo yazdırılır - uygulama kararı
operatöründür (`-e dcs_apply=true`).

**Kurulum sonrası (gün-2) parametre değişikliği:** `bootstrap.dcs` yalnız İLK kurulumda
(bootstrap) DCS'e yazılır; sonraki `vars.yml`/auto_tune değişiklikleri çalışan kümeye
`10-dcs-guncelle.yml` ile uygulanır:

```bash
ansible-playbook playbooks/10-dcs-guncelle.yml                    # deneme çalıştırması (dry-run): fark tablosu
ansible-playbook playbooks/10-dcs-guncelle.yml -e dcs_apply=true  # uygula (+ güvenli sıralı yeniden başlatma)
```

> **UYARI:** `playbooks/10-dcs-guncelle.yml -e dcs_apply=true` - parametreleri
> çalışan kümeye uygular; yeniden başlatma gerektiren parametrelerde düğümlere
> sıralı yeniden başlatma uygular (bağlantılar kopar; etkisi ölçülmedi). Canlı sistemde
> onaysız çalıştırmayın. Deneme çalıştırması (DRY-RUN, parametresiz) değişiklik yapmaz.

Ayrıntı: `DBA-HANDBOOK.md` bölüm 2.4 ve `ADMIN-HANDBOOK.md`.

Belirli adımı çalıştır:

```bash
ansible-playbook playbooks/patroni-infra-kur.yml --tags haproxy
ansible-playbook playbooks/patroni-infra-kur.yml --tags patroni,haproxy
```

## Hızlı doğrulama

```bash
# Küme durumu (bir patroni düğümünde)
ssh root@10.10.0.44 'patronictl -c /etc/patroni/patroni.yml list'

# VIP yazma testi
psql -h 10.10.0.43 -p 6432 -U postgres -c 'select pg_is_in_recovery();'
# Beklenen sonuç: f (false, yani lider)

# VIP okuma testi
psql -h 10.10.0.43 -p 6433 -U postgres -c 'select pg_is_in_recovery();'
# Beklenen sonuç: t (true, yani replika)

# HAProxy stats paneli (TLS varsayılan olarak etkin olduğu için https; kullanıcı: admin)
curl -sk -u 'admin:<vault_haproxy_stats_pass>' https://10.10.0.43:7000/ -o /dev/null -w '%{http_code}\n'

# etcd sağlık (sertifika dosyaları düğümde hazırdır; takma adların ortam değişkenleri de aynı işi görür)
ssh root@10.10.0.44 'etcdctl \
  --endpoints=https://10.20.0.54:2379,https://10.20.0.55:2379,https://10.20.0.56:2379 \
  --cacert=/etc/etcd/tls/ca.crt --cert=/etc/etcd/tls/server.crt --key=/etc/etcd/tls/server.key \
  endpoint health'
# infra_ssl_tls: disable ise: şema http, sertifika bayrakları gereksiz

# PG 18 özelliklerini doğrula
psql -h 10.10.0.43 -p 6432 -U postgres \
  -c "SHOW io_method; SHOW wal_compression; SHOW huge_pages;"
```

---

## Kurulum sonrası kontrol listesi

```
[ ] pt-list: 1 Leader (running) ve 2 Replica (streaming) olmalı, aynı TL, Lag=0
[ ] etcd-health: 3/3 sağlıklı olmalı
[ ] ha-backends: pg_primary UP ve pg_replicas UP olmalı
[ ] kl-vip: VIP aktif olmalı (10.10.0.43)
[ ] pb-pools: cl_waiting = 0 olmalı
[ ] SHOW io_method: io_uring olmalı
[ ] SHOW wal_compression: lz4 olmalı
[ ] HugePages_Free 0'dan büyük olmalı (grep HugePages /proc/meminfo)
[ ] Güvenlik raporu (reports/security-report-*.html): 0 AVC olmalı
[ ] Sağlık raporu (reports/infra-health-*.html): tümü yeşil olmalı
[ ] Vault parolaları üretim değerleriyle güncellensin
[ ] SSH parola auth kapatılsın (PasswordAuthentication no)
[ ] TLS doğrulansın (varsayılan ETKİN - infra_ssl_tls: enable)
[ ] Kurumsal CA gerekiyorsa tls_cert_source: provided
[ ] As-built manifest (reports/stack-*.json): seri sapması olmamalı
[ ] Kalıcı raporlar ilk patroni düğümünde olmalı: /var/log/patroni-kurulum/
[ ] MGLRU kapalı olmalı: cat /sys/kernel/mm/lru_gen/enabled çıktısı 0x0000
[ ] PSI etkin olmalı: cat /proc/pressure/memory çıktı vermeli
[ ] rc.local uyarısı olmamalı: journalctl -t systemd-rc-local-generator çıktısı boş

```

---

> **Not (denetim günlüğü dizini):** pgaudit varsayılan açık olduğundan denetim
> günlükleri ayrı bir dizine yazılır (`pg_log_dir`, varsayılan
> `/var/lib/pgsql/log-audit`). Canlı ortam kurulumlarında bu yolu kurulum
> ÖNCESİ ayrı bir LV'ye bağlayın ve `pg_log_require_separate_mount: true`
> yapın (aşırı günlük üretimi PGDATA diskini doldurup veritabanını durdurmasın).

---

## Sık Karşılaşılan Hatalar

| Hata | Neden | Çözüm |
|------|-------|-------|
| `node_name is defined` assert | envanterde `node_name` eksik | `infra.yml`'de her sunucuya ekle |
| `Connection refused` port 5432 | VM başlamadı veya Patroni çalışmıyor | `systemctl start patroni` |
| `etcd cluster not healthy` | Küme ağı (10.20.0.x) sorunlu | `ping -I <küme_NIC> 10.20.0.55` |
| `HAProxy 503 Backend` | Patroni henüz lider seçmedi | `pt-list` ile izleyerek bekle |
| `rc: 137` (OOM kill) | Kullanıcı başına MemoryMax düşük (root muaftır) | `user_slice_user_memory_max: "2G"` + toplamı büyüt |
| `io_uring not supported` | Çekirdek < 5.1 veya SELinux | `pg_io_method: "worker"` |
| `huge_pages başlamıyor` | nr_hugepages yetersiz | `pg_huge_pages: "try"` veya pg_tune çalıştır |
| `sshpass not found` | Parola tabanlı SSH seçilmiş, sshpass kurulu değil | Anahtar tabanlı SSH kullan ya da `dnf install -y sshpass` |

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
| `ha-backends` | HAProxy | kabuk işlevi (birden çok komut çalıştırır; tanımı `/etc/profile.d` altındaki takma ad dosyasındadır) |
| `kl-vip` | Keepalived | `ip addr \| grep -q "<haproxy_vip>" && _pa_ok "VIP <haproxy_vip> bu düğümde AKTİF (MASTER)" \|\| _pa_warn "VIP bu düğümde YOK (BACKUP)"` |
| `pb-pools` | PgBouncer | `$_PB_ADMIN -c "SHOW POOLS;" 2>/dev/null` |
| `pt-list` | Küme Durumu | `patronictl -c $PATRONI_CONFIG list` |

<!-- takma-ad-eki: son -->
