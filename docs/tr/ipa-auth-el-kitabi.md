# IPA Auth El Kitabı - FreeIPA/IdM ile PostgreSQL Kimlik Doğrulaması

[English](../en/ipa-auth-el-kitabi.md) | **Türkçe**

**Sürüm:** v2.6.1 (2026-12-09) | **Destek:** destek@akyuz.tech

**Rol:** `roles/ipa_auth` | **Playbook:** `playbooks/09-ipa-auth.yml`

Bu el kitabı, çalışan bir Patroni + PgBouncer kümesinde uygulama servis
hesaplarını ve insan kullanıcıları **merkezi olarak FreeIPA/IdM'den**
doğrulamak için kullanılan `ipa_auth` rolünün ayrıntılarını, devreye alınmasını
ve sorun giderme adımlarını kapsar.

> **ÖNEMLİ - isteğe bağlıdır (opt-in):** `ipa_auth` **ana kuruluma dahil değildir**. Sistem
> (01'den 08'e kadar) kurulup **test edildikten sonra** elle devreye alınır. Varsayılan
> değer `ipa_auth_enabled: false` olduğu için yanlışlıkla çalıştırılırsa hiçbir değişiklik
> yapmadan hemen durur.

---

## İçindekiler

1. [Genel Bakış](#1-genel-bakış)
2. [Mimari - hibrit LDAP+PAM](#2-mimari---hibrit-ldappam)
3. [Ön Koşullar](#3-ön-koşullar)
4. [Rol / Yetki Modeli](#4-rol--yetki-modeli)
5. [Değişkenler](#5-değişkenler)
6. [Devreye Alma (adım adım)](#6-devreye-alma-adım-adım)
7. [Doğrulama](#7-doğrulama)
8. [İşletim Notları](#8-işletim-notları)
9. [Sorun Giderme](#9-sorun-giderme)
10. [Geri Alma (rollback)](#10-geri-alma-rollback)
11. [Başka Patroni Kümelerinde Kullanım](#11-başka-patroni-kümelerinde-kullanım)
12. [Gün-2: Kullanıcı Yaşam Döngüsü](#12-gün-2-kullanıcı-yaşam-döngüsü)

---

## 1. Genel Bakış

**Amaç:** Parolaları tek merkezden (IdM) yönetmek - kullanıcı ekleme/çıkarma,
parola yenileme ve erişim iptali IdM'de yapılır; PostgreSQL düğümlerinde parola
saklanmaz.

**Ne yapar:**

- **PG düğümleri (patroni grubu):** PostgreSQL için PAM servisi kurar,
  `pg_hba`'daki IPA (pam) kuralının (genel scram kuralından **önce**) etkin
  olduğunu doğrular ve **lider düğümde** IPA ile eşleşen rolleri ve yetkileri oluşturur.
  Bu projenin kurduğu kümede pam kuralını `ipa_auth_enabled: true` iken
  `patroni.yml` şablonu üretir (bkz. [bölüm 6](#6-devreye-alma-adım-adım)); başka
  kümelerde rol kuralı `pg_hba.conf`'a kendisi ekler ve yeniden yükler
  (bkz. [bölüm 11](#11-başka-patroni-kümelerinde-kullanım)).
- **LB düğümleri (haproxy grubu):** PgBouncer'ı `auth_type=hba` yapar; IPA
  kullanıcıları `ldap` yöntemiyle (FreeIPA LDAP sunucusuna StartTLS ile simple bind), yerel
  admin/stats kullanıcıları scram ile doğrulanır.

**Neyi değiştirmez:** `postgres` (superuser) ve `replicator` **daima yerel
scram** kalır - kümenin kendini kurtarması (failover, replikanın yeniden kurulması) IdM'e
bağımlı olmaz. Rol bu satırlara dokunmaz.

---

## 1.5 IPA-Tarafı Otomatik Provizyon

Rol IPA nesnelerini de OTOMATİK oluşturur (`ipa_auth_provision_ipa:
true` varsayılan): servis hesapları, insan kullanıcılar ve IPA grupları
yoksa oluşturulur; `krbPasswordExpiration=2038` ile ilk girişte parola
değiştirme zorunluluğu kaldırılır; sssd önbellekleri yenilenir.

**Kimlik doğrulama sırası:** (1) vault'ta `ipa_auth_admin_password` varsa
(`vars.yml` BÖLÜM H bunu rolün `ipa_auth_ipa_admin_password` değişkenine
eşler) onunla `kinit`; (2) yoksa hedef düğümde geçerli admin Kerberos
bileti aranır (`kinit admin`); (3) ikisi de yoksa anlaşılır hatayla durur.

**Parolalar:** denetleyicide `lookup('password')` ile üretilir ve
`~/.patroni-erisim/ipa/<hesap>.pass` dosyalarında saklanır -
dosya mevcutsa parola DEĞİŞMEZ (yinelenebilir, idempotent; hesap silinip yeniden
oluşturulsa bile aynı parola atanır). Okunabilir özet:
`~/.patroni-erisim/ipa-hesaplari.md`. Bu dizin **depo dışındadır**:
parolalar depo içinde yalnız `.gitignore` korumasına bırakılmaz. Dizin
0700, dosyalar 0600. Canlı ortamda test parolalarını IPA üzerinden
değiştirin.

**Not (FreeIPA 4.12.5):** `ipa group-add-member` çıktısı "Number of
members added 1" yazar (iki nokta YOK) - desen eşleşmesi her iki biçimi
kabul eder.

## 2. Mimari - hibrit LDAP+PAM

> **Tasarım notu:** İki aşamada (hop) da PAM (double-PAM) kullanılamaz: PgBouncer
> HBA `pam` yöntemini DESTEKLEMEZ (laboratuvarda 1.25.2 ile doğrulandı:
> "unsupported method: buf=pam" - `auth_type=pam` ise tüm kullanıcılara uygulanırdı ve
> postgres/scram ayrımını yok ederdi). Hop-1 bu nedenle HBA `ldap`
> (FreeIPA LDAP'ına StartTLS simple bind) yöntemini kullanır.

```
Uygulama / DBA
     │  (parola)
     ▼
HAProxy VIP → PgBouncer   [auth_type=hba → ldap (StartTLS) → IdM]   (hop 1)
                  │  transaction pooling: backend bağlantısı SEYREK açılır
                  ▼
             PostgreSQL   [pg_hba: pam → SSSD → IdM]                (hop 2)
```

- **Parola hiçbir düğümde saklanmaz** - yalnızca IdM'de. Hop-2 **SSSD
  önbelleğini kullanır** (idm01 kısa süre kesilse de kimlik doğrulama sürer); hop-1 LDAP bağlantısı
  IdM'e DOĞRUDAN (önbelleksiz) gider (StartTLS, sunucu adı doğrulamalı).
- **`ldapserver` sunucu adı (hostname) olmalı, IP değil**: StartTLS sertifika doğrulaması
  sunucu adını sertifikadaki adla karşılaştırır (IP verilirse "hostname does
  not match" hatasıyla başarısız olur); ayrıca eskimiş ya da LDAP dinlemeyen bir IP'ye bağlanma
  riski önlenir (sunucu adı kullanılınca DNS erişilebilir adresi verir).
- **Transaction pooling** sayesinde hop-2 (PgBouncer'dan PG'ye) doğrulaması her
  istemcide değil, havuz büyüdükçe (en çok `default_pool_size` kadar) yapılır. Sonuç: 3 servis
  hesabı ve havuz ile IdM yükünün düşük kalması beklenir (yük ölçülmedi). **Yüksek istemci bağlantı
  sayılarıyla uyumlu bir tasarımdır.**
- **pg_hba'da yalnızca `+ipa_login` çatı (umbrella) grubuna üye roller `pam` kuralıyla eşleşir**;
  yerel roller (postgres/replicator dahil) genel scram kuralıyla eşleşir. IPA kuralı
  public ağ scram satırından **önce** eklenir (ilk eşleşen kural geçerlidir).
- **TLS:** TLS açıkken (`infra_ssl_tls: enable`) IPA pg_hba satırı `hostssl`
  olur; böylece parola şifreli kanaldan gider (PAM'in düz metin parola iletimi TLS ile korunur).

---

## 3. Ön Koşullar

| Koşul | Doğrulama | Not |
|---|---|---|
| Düğümler IPA'ya kayıtlı | `realm list` çıktısında `configured: kerberos-member` | `ipa-client-install` (bu rolün kapsamı DIŞINDA) |
| SSSD aktif | `systemctl is-active sssd` | rol denetler |
| PostgreSQL `--with-pam` | `pg_config --configure \| grep pam` | PGDG RPM'i bu seçenekle derlenir |
| PgBouncer HBA `ldap` desteği | `pgbouncer --version` | Laboratuvarda 1.25.2 ile doğrulandı; HBA `pam` yöntemi desteklenmez |
| PAM yığını (authselect) | `authselect current` çıktısında `sssd` | `password-auth` içinde `pam_sss` |
| Saat eşitlemesi | `chronyc tracking` | **Kerberos/SSSD için ZORUNLU** (saat farkı > 5 dk olursa kimlik doğrulama bozulur). Bkz. `chrony` rolü |
| IdM replikası (canlı ortam) | idm02 | Kimlik doğrulamanın tek hata noktası (SPOF) olmasını önler - canlı ortamda şart |

---

## 4. Rol / Yetki Modeli

IPA kimlik adı ile PG rolü **birebir aynı** olmalıdır. Yetkiler PostgreSQL 18
**önceden tanımlı (predefined)** rolleriyle verilir (veritabanından bağımsız, yalın):

| IPA kimliği | PG rolü tipi | Yetki | Kullanım |
|---|---|---|---|
| `svc_app_ro` | LOGIN | `pg_read_all_data` | Uygulama - sadece sorgulama |
| `svc_app_report` | LOGIN | `pg_read_all_data` | Uygulama - raporlama |
| `svc_app_rw` | LOGIN | `pg_read_all_data` + `pg_write_all_data` | Uygulama - kayıt oluştur/güncelle |
| `ipa_dba` | grup (NOLOGIN) | `pg_read_all_data` + `pg_write_all_data` + `pg_monitor` + `pg_maintain` (PG17+: ANALYZE/VACUUM) | DBA'lar (üye) |
| `ipa_appteam` | grup (NOLOGIN) | `pg_read_all_data` | Uygulama ekibi (üye) |
| `ipa_login` | çatı grup (NOLOGIN) | - | pg_hba `+ipa_login` eşleşmesi; tüm LOGIN rolleri üye |

- Tüm LOGIN rolleri `ipa_login` çatı grubunun üyesidir.
- **Rol öznitelikleri (CREATEDB/CREATEROLE) grup üyeliğiyle MİRAS EDİLMEZ**;
  bunlar gerekli kişilere `ipa_auth_human_users[].options` ile tanımlanır.
- Provizyon (rol ve yetki oluşturma) yalnızca **lider düğümde** çalışır; roller streaming
  replikasyonla replikalara kendiliğinden yayılır. İşlem yinelenebilir (değişiklik olduğunda
  `NOTICE 'ipa_auth:changed ...'` yazar).

---

## 5. Değişkenler

Tam liste: `roles/ipa_auth/defaults/main.yml`. Öne çıkanlar:

| Değişken | Varsayılan | Açıklama |
|---|---|---|
| `ipa_auth_enabled` | `false` | **Ana anahtar** - false ise hemen durur, hiçbir değişiklik yapılmaz |
| `ipa_auth_realm` | `domain_suffix`'ten türetilir (örnek envanterde `EXAMPLE.COM`) | Beklenen IPA realm'i (kayıt doğrulaması) |
| `ipa_auth_pg_source_cidrs` | public ağ | IPA bağlantılarının **geldiği** kaynak ağ(lar) |
| `ipa_auth_pg_hba_type` | TLS'e göre `hostssl`/`host` | pg_hba satır tipi |
| `ipa_auth_umbrella_role` | `ipa_login` | pg_hba `+role` eşleşmesi (NOLOGIN) |
| `ipa_auth_pam_service_pg` | `postgresql-ipa` | PG PAM servisi (`/etc/pam.d/...`) |
| `ipa_auth_pg_hba_via_patroni` | `true` | `true`: pam kuralını `patroni.yml` şablonu üretir, rol yalnız doğrular; `false`: rol kuralı `pg_hba.conf`'a blockinfile ile yazar (bu projenin kurmadığı kümeler) |
| `ipa_auth_pgb_ldap_server` | `idm01.<domain_suffix>` (örnek envanterde `idm01.example.com`) | **Sunucu adı (hostname) olmalı** (TLS sertifika doğrulaması + doğru arayüz) |
| `ipa_auth_pgb_ldap_basedn` | realm'den türetilir | `cn=users,cn=accounts,dc=example,dc=com` |
| `ipa_auth_pgb_ldap_tls` | `true` | StartTLS (IPA-kayıtlı istemcide CA güveni hazır) |
| `ipa_auth_service_accounts` | 3 örnek | Uygulama servis hesapları ({name, grants}) |
| `ipa_auth_group_roles` | ipa_dba, ipa_appteam | İnsan yetki grupları ({name, grants}); adlar `pg_` ile BAŞLAYAMAZ (PostgreSQL'e ayrılmış önek - `CREATE ROLE` reddeder) |
| `ipa_auth_human_users` | `[]` (örnek `vars.yml`: `dba1`, `app1`) | İnsan LOGIN rolleri ({name, group, options?}) |
| `ipa_auth_pgbouncer_inis` | 2 ini | Değiştirilecek PgBouncer ini dosyaları |
| `ipa_auth_pgbouncer_local_users` | `[postgres]` | IPA DIŞI (scram) kalan konsol kullanıcıları |
| `ipa_auth_protected_local_roles` | postgres, replicator | Asla IPA'ya taşınmayan yerel roller |

**Devreye alırken** `ipa_auth_service_accounts` / `ipa_auth_group_roles` /
`ipa_auth_human_users` değerlerini **gerçek IPA hesap/grup adlarıyla**
doldurun (`inventory/group_vars/all/vars.yml` BÖLÜM H veya `-e`). Varsayılan
adlar örnektir.

---

## 6. Devreye Alma (adım adım)

Bu projenin kurduğu kümede (`ipa_auth_pg_hba_via_patroni: true`, varsayılan)
pg_hba'daki IPA (pam) kuralını `09-ipa-auth.yml` değil, `ipa_auth_enabled: true`
iken `patroni.yml` şablonu üretir: Patroni `pg_hba.conf`'u `postgresql.pg_hba`
listesinden yeniden yazdığı için dosyaya elle/blockinfile ile eklenen satır
kalıcı olmaz. Bu yüzden anahtar **`vars.yml` içinde kalıcı olarak** açılır
(yalnız `-e` ile verilirse sonraki `01`/`02` çalıştırmaları IPA ayarını geri alır) ve
`09`'dan önce `01-patroni.yml` bir kez çalıştırılır. Kural yokken `09` hiçbir
değişiklik yapmadan "pg_hba'da pam kuralı yok" hatasıyla durur.

**Ön denetim (deneme çalıştırması, dry-run - çalışan kümede değişiklik yapmaz):**

```bash
# Ne değişeceğini uygulamadan gör (pam kuralı henüz üretilmediyse bu noktada durur)
ansible-playbook playbooks/09-ipa-auth.yml -i inventory/infra.yml \
  -e ipa_auth_enabled=true --check --diff
```

**Devreye alma:**

> **UYARI:** `playbooks/01-patroni.yml` (`ipa_auth_enabled: true` ile) - çalışan
> kümede `patroni.yml`'i yeniden üretir ve Patroni'yi yeniden yükler
> (`systemctl try-reload-or-restart patroni`; `pg_hba.conf` yeniden yazılır).
> `playbooks/09-ipa-auth.yml` - PgBouncer'ı `auth_type=hba`'ya çevirip yeniden
> yükler/başlatır (`systemctl try-reload-or-restart pgbouncer`). Açık
> bağlantılara etkisi ölçülmedi. Canlı sistemde onaysız çalıştırmayın.

```bash
# 1) inventory/group_vars/all/vars.yml BÖLÜM H: ipa_auth_enabled: true yapın ve
#    IPA hesap/grup adlarını yazın:
#    ipa_auth_service_accounts, ipa_auth_group_roles, ipa_auth_human_users
# 2) pg_hba IPA (pam) kuralını üret (patroni.yml yenilenir, Patroni yeniden yüklenir):
ansible-playbook playbooks/01-patroni.yml
# 3) Uygula:
ansible-playbook playbooks/09-ipa-auth.yml

# Yalnız bir taraf:
ansible-playbook playbooks/09-ipa-auth.yml --tags ipa_pg
ansible-playbook playbooks/09-ipa-auth.yml --tags ipa_pgb
```

**IdM tarafı (ön hazırlık - IdM yöneticisi):** `ipa_auth_provision_ipa: true`
(varsayılan) iken hesaplar ve gruplar rol tarafından oluşturulur
(bkz. [bölüm 1.5](#15-ipa-tarafı-otomatik-provizyon)). Otomatik provizyon
kapalıysa `svc_app_ro`, `svc_app_report`, `svc_app_rw` servis kullanıcılarını
ve `ipa_dba` / `ipa_appteam` gruplarını IdM'de oluşturun; DBA/uygulama ekibi
kullanıcılarını ilgili gruplara ekleyin. İsteğe bağlı: veritabanı sunucusuna erişimi
**IPA HBAC** kuralıyla sınırlayın (PAM `account` aşaması HBAC'ı uygular).

---

## 7. Doğrulama

**Devreye aldıktan sonra:**

```bash
# 1) pg_hba IPA kuralı yerinde mi (her PG düğümü)
sudo -u postgres psql -tAc "SELECT type,database,user_name,address,auth_method \
  FROM pg_hba_file_rules WHERE auth_method='pam';"

# 2) PG rolleri oluştu mu ve üyelikler doğru mu (lider)
sudo -u postgres psql -c "\du+ svc_app_rw"
sudo -u postgres psql -tAc "SELECT rolname FROM pg_roles WHERE rolname='ipa_login';"

# 3) Uçtan uca giriş - PgBouncer üzerinden IPA kullanıcısıyla
#    (PgBouncer yazma havuzu 6432, okuma havuzu 6433; VIP:5432/5433 ise
#    HAProxy üzerinden doğrudan PostgreSQL'e gider - yalnız hop-2/pam sınanır)
psql "host=<VIP> port=6432 dbname=postgres user=svc_app_rw" -c "SELECT current_user;"

# 4) PgBouncer hba kipinde mi
grep -E "auth_type|auth_hba_file" /etc/pgbouncer/pgbouncer.ini

# 5) SSSD kullanıcıyı çözüyor mu
id svc_app_rw
```

**Yinelenebilirlik (idempotency):** 2. çalıştırma `changed=0` vermeli (şablon/ini_file görevleri
yinelendiğinde değişiklik yapmaz; provizyon SQL'i değişikliği NOTICE iletisiyle bildirir).

---

## 8. İşletim Notları

- **PgBouncer ayarının kalıcılığı (ÖNEMLİ):** `pgbouncer.ini` pgbouncer rolünün
  şablonuyla üretilir. Şablon, `vars.yml`'de `ipa_auth_enabled: true` **ve**
  düğümde PgBouncer HBA dosyası varsa (09 en az bir kez çalıştırılmışsa)
  `auth_type=hba` + `auth_hba_file` satırlarını kendisi yazar; `02-haproxy.yml`
  yeniden çalıştırılsa da IPA girişi korunur. Anahtar yalnız `-e` ile verilmişse `02` yeniden
  çalıştırıldığında ayar `auth_type=scram-sha-256` değerine döner ve IPA kullanıcıları
  PgBouncer'dan giriş yapamaz. Çözüm: anahtarı `vars.yml`'de açıp **09'u
  yeniden çalıştırın** (yinelenebilir).
- **pg_hba kalıcılığı:** Bu projede Patroni `pg_hba.conf`'u `patroni.yml`
  içindeki `postgresql.pg_hba` listesinden yeniden yazar; IPA (pam) kuralı
  `ipa_auth_enabled: true` iken bu listede üretilir ve `01` yeniden çalıştırılsa da
  korunur. Dosyaya elle eklenen satır ise kalıcı değildir.
- **IdM erişilemezse:** IPA kullanıcılarının yeni girişleri durur (SSSD önbellek süresi
  dolduğunda). **Küme scram ile çalışmaya devam eder** (postgres/replicator,
  mevcut açık bağlantılar). Canlı ortamda idm02 replikası bu riski kaldırır.
- **Saat:** Kerberos/SSSD saat kaymasına duyarlıdır - chrony/`idm01` eşitlemesi
  daima açık olmalı.

---

## 9. Sorun Giderme

### 9.1 Belirti, neden ve çözüm

| Belirti | Olası neden | Çözüm |
|---|---|---|
| `FATAL: no pg_hba.conf entry for host ...` | IPA kuralı eksik/yanlış sırada; kaynak IP `ipa_auth_pg_source_cidrs` dışında | pg_hba'da `+ipa_login ... pam` satırı public ağ scram satırından **önce** mi? `pg_hba_file_rules` ile bak; kaynak ağı ekle; `SELECT pg_reload_conf();` |
| `FATAL: PAM authentication failed for user "x"` | Parola yanlış; SSSD çalışmıyor; **saat kayması**; IPA HBAC reddi | `journalctl -u sssd`; `chronyc tracking` (fark < 5 dk); `id x`; IPA HBAC kuralına host+kullanıcı ekli mi |
| `FATAL: role "x" does not exist` | PG rolü kurulmadı (provizyon lider dışında çalıştı / isim IPA ile eşleşmiyor) | Lider düğümde `\du x`; adı IPA uid ile birebir eşleştir; 09'u yeniden çalıştır (lider provizyonu) |
| PgBouncer başlamıyor ya da yeniden yükleme hata veriyor | ini'de geçersiz parametre; hba dosyası yok | `journalctl -u pgbouncer`; `systemctl status pgbouncer`; `auth_hba_file` yolu var mı; **`auth_pam_service` parametresi YOKTUR** (kullanmayın) |
| IPA kullanıcısı psql'e giriyor ama PgBouncer'dan giremiyor | PgBouncer hala scram kipinde (`vars.yml`'de `ipa_auth_enabled` kapalıyken 02 yeniden çalıştırıldı) | `grep auth_type /etc/pgbouncer/*.ini`; `vars.yml`'de anahtarı aç, 09'u `--tags ipa_pgb` ile yeniden çalıştır |
| SELinux AVC (pgbouncer'dan sssd'ye) | Politika PAM/SSSD erişimini reddediyor | `ausearch -m avc -ts recent`; gerekliyse modül üret: `ausearch ... \| audit2allow -M pgbouncer_pam && semodule -i pgbouncer_pam.pp` |
| Admin/stats konsolu (postgres) giremiyor | Yerel scram kullanıcısı hba'da yok | `pgbouncer_hba.conf`'ta `host all postgres ... scram-sha-256` satırı var mı; `ipa_auth_pgbouncer_local_users`'a ekle |
| DBA yetkisi yetersiz (CREATEDB yok) | Öznitelikler grup üyeliğiyle miras edilmez | `ipa_auth_human_users[].options: "CREATEDB CREATEROLE"` ile kişiye ver |
| Yetki var ama tablolar görünmüyor | INHERIT zinciri kopuk | Üyelikler `WITH INHERIT TRUE` mi (`\du+`); rol NOINHERIT ise düzelt |

### 9.2 Teşhis komutları

```bash
# SSSD / Kerberos
systemctl status sssd
sssctl user-checks svc_app_rw          # SSSD kullanıcı + HBAC değerlendirmesi
id svc_app_rw                          # çözümleme
journalctl -u sssd -n 100 --no-pager
klist -k /etc/krb5.keytab              # host keytab

# Saat (Kerberos ön koşulu)
chronyc tracking; chronyc sources -v

# PostgreSQL pg_hba
sudo -u postgres psql -c "TABLE pg_hba_file_rules;" | grep -i pam
sudo -u postgres psql -c "SELECT pg_reload_conf();"
journalctl -u patroni -n 50 --no-pager | grep -i hba

# PgBouncer
grep -E "auth_type|auth_hba_file|auth_file" /etc/pgbouncer/pgbouncer.ini
cat /etc/pgbouncer/pgbouncer_hba.conf
journalctl -u pgbouncer -u pgbouncer-ro -n 80 --no-pager

# SELinux
ausearch -m avc -ts recent | grep -iE "pgbouncer|postgres|sssd"
```

---

## 10. Geri Alma (rollback)

> **UYARI:** aşağıdaki `sed -i` + `systemctl reload pgbouncer pgbouncer-ro`,
> `playbooks/01-patroni.yml` (Patroni'yi yeniden yükler, `pg_hba.conf` yeniden
> yazılır) ve `pg_reload_conf()` adımları IPA kullanıcılarının yeni girişlerini
> keser; `DROP ROLE` geri alınamaz. Açık bağlantılara etkisi ölçülmedi. Canlı
> sistemde onaysız çalıştırmayın.

```bash
# 0) inventory/group_vars/all/vars.yml BÖLÜM H: ipa_auth_enabled: false yapın
#    (yoksa sonraki 01/02 çalıştırmaları IPA ayarını geri getirir)

# 1) PgBouncer'ı scram'a döndür (her LB düğümü)
sed -i 's/^auth_type=hba/auth_type=scram-sha-256/' /etc/pgbouncer/pgbouncer.ini /etc/pgbouncer/pgbouncer-ro.ini
systemctl reload pgbouncer pgbouncer-ro

# 2a) pg_hba IPA (pam) kuralını kaldır - bu projenin kurduğu küme
#     (denetleyicide; kural patroni.yml'den çıkar, Patroni yeniden yüklenir):
ansible-playbook playbooks/01-patroni.yml
# 2b) Yalnız ipa_auth_pg_hba_via_patroni=false ile kurulmuş kümelerde:
#     pg_hba IPA bloğunu kaldır (her PG düğümü)
sed -i '/# BEGIN ANSIBLE MANAGED ipa_auth/,/# END ANSIBLE MANAGED ipa_auth/d' \
  /var/lib/pgsql/18/data/pg_hba.conf
sudo -u postgres psql -c "SELECT pg_reload_conf();"

# 3) (İsteğe bağlı) IPA rollerini kaldır - lider (yerel roller ETKİLENMEZ)
sudo -u postgres psql -c "DROP ROLE IF EXISTS svc_app_ro, svc_app_report, svc_app_rw;"
```

Rolün ayrı bir geri-alma kipi yoktur (yalnız uygulama yönünde tasarlanmıştır);
geri alma yukarıdaki adımlarla yapılır. Yerel scram kullanıcıları
(postgres/replicator) tüm süreç boyunca çalışır.

---

## 11. Başka Patroni Kümelerinde Kullanım

Rol tek başına kullanılabilir; envanter olarak hedef kümeyi verip farklı yolları `-e` ile
değiştirin. Bu projenin kurmadığı kümede pam kuralını `patroni.yml` şablonu
üretmediğinden `ipa_auth_pg_hba_via_patroni=false` verilir; rol kuralı
`pg_hba.conf`'a kendisi ekler ve PostgreSQL'i yeniden yükler:

```bash
ansible-playbook playbooks/09-ipa-auth.yml -i <hedef-envanter> \
  -e ipa_auth_enabled=true \
  -e ipa_auth_pg_hba_via_patroni=false \
  -e ipa_auth_realm=EXAMPLE.COM \
  -e ipa_auth_pgb_ldap_server=idm01.example.com \
  -e '{"ipa_auth_pg_source_cidrs":["10.0.0.0/24"]}' \
  -e ipa_auth_pg_hba_file=/var/lib/pgsql/16/data/pg_hba.conf
```

`-e` ile değiştirilebilecek başlıca yollar/adlar: `ipa_auth_pg_hba_file`,
`ipa_auth_pgbouncer_inis`, `ipa_auth_pg_group`, `ipa_auth_pgb_group`,
`ipa_auth_realm`, `ipa_auth_pgb_ldap_server`, `ipa_auth_postgres_version`.

> **Dikkat:** Hedef kümede pg_hba'yı **Patroni** yönetiyorsa (`patroni.yml`
> içindeki `postgresql.pg_hba` ya da dinamik yapılandırma), dosyaya eklenen blok bir
> sonraki yeniden yüklemede silinebilir. O durumda IPA kurallarını `postgresql.pg_hba`
> listesine taşıyın (dinamik yapılandırmada `patronictl edit-config` ile).

---

## 12. Gün-2: Kullanıcı Yaşam Döngüsü

Kurulum sonrası DBA/uygulama kullanıcısı açma, kapatma ve silme işlemleri
`playbooks/12-kullanici-yonetimi.yml` ile TEK komutla, IPA ve PostgreSQL
tarafında tutarlı biçimde yapılır:

```bash
# Yeni DBA (IPA hesabı + parola + grup + PG rolü + yetkiler):
ansible-playbook playbooks/12-kullanici-yonetimi.yml \
  -e kullanici_islem=ekle -e kullanici_ad=dba2 \
  -e kullanici_grup=ipa_dba -e kullanici_secenekler=CREATEDB,CREATEROLE

# Kapat / yeniden aç (IPA hesabı devre dışı + PG NOLOGIN / tersi; kapat işlemi oturumları da keser):
ansible-playbook ... -e kullanici_islem=kapat -e kullanici_ad=dba2
ansible-playbook ... -e kullanici_islem=ac    -e kullanici_ad=dba2

# TÜM mimariden sil (onay zorunlu):
ansible-playbook ... -e kullanici_islem=sil -e kullanici_ad=dba2 -e kullanici_onay=EVET
```

> **UYARI:** `12-kullanici-yonetimi.yml -e kullanici_islem=kapat|sil` -
> kullanıcının açık oturumlarını sonlandırır; `sil` geri alınamaz (rol ve IPA
> hesabı silinir, nesneler `postgres`'e devredilir). Canlı sistemde onaysız
> çalıştırmayın.

Silme akışı: önce oturumlar sonlandırılır, sonra HER veritabanında `REASSIGN OWNED
... TO postgres` ve `DROP OWNED` çalıştırılır (nesneler silinmez, DEVREDİLİR; veri kaybı
yok). Ardından `DROP ROLE`, IPA `user-del` çalıştırılır ve son olarak parola dosyası kaldırılır.


Koruma önlemleri: postgres/replicator ve `pg_*` adları hedeflenemez;
`sil` onay ister; vars.yml listesindeki kullanıcı silinmek istenirse
reddedilir (önce listeden çıkarın - yoksa 09 çalıştırmasında yeniden oluşturulur).
Yeni kullanıcının parolası `~/.patroni-erisim/ipa/<ad>.pass`
dosyasına yazılır; IPA'da zaten var olan kullanıcının parolasına
dokunulmaz. Kalıcı kullanıcıları vars.yml `ipa_auth_human_users`
listesine de ekleyin (sıfırdan kurulumda otomatik oluşsun).

### 12.1 PG 15+ notu: `public` şemasında DDL (permission denied for schema public)

`pg_write_all_data` yalnız **DML** verir (INSERT/UPDATE/DELETE); PG 15
itibarıyla `public` şemasında `CREATE` yetkisi herkese açık DEĞİLDİR.
IPA ile yönetilen bir DBA mevcut bir veritabanında tablo oluşturacaksa o
veritabanında şema yetkisi verilmelidir (veritabanı başına bir kez):

```sql
-- lider düğümde, postgres olarak:
GRANT CREATE ON SCHEMA public TO ipa_dba;
-- doğrulama:
SELECT has_schema_privilege('dba1', 'public', 'CREATE');
```

Alternatif: kullanıcı `CREATEDB` sahibiyse kendi veritabanını oluşturup
orada serbestçe çalışır (sahibi olduğu için şema kısıtı yoktur).
(Laboratuvar gözlemi: bir performans testinin `CREATE TABLE sample_ids`
adımı bu nedenle reddedilmiştir.)

---

*Ayrıntı: `roles/ipa_auth/README.md`*
