# patroni-kurulum

[English](README.md) | **Türkçe**

Hazır kurulmuş RHEL 9 ailesi sunuculara yüksek erişilebilir
**PostgreSQL + Patroni** kümesi kuran ve işleten Ansible playbook ve
rolleri: etcd, HAProxy + Keepalived (VIP), PgBouncer, pgBackRest yedekleme,
PCP izleme, işletim sistemi ayarları ve güvenlik sertleştirmesi.

PostgreSQL ana sürümü envanterdeki `postgres_version` değişkeniyle seçilir
(`inventory/group_vars/all/vars.yml`, varsayılan `18`). Proje PostgreSQL 18
ile geliştirilmiş ve yalnız bu sürümle sınanmıştır; öteki sürümlerle kurulum
sınanmadı. Varsayılan ayarlar 18'e özgü parametreler içerir (`io_method`,
`summarize_wal`, `allow_alter_system`); daha eski bir sürüm bu parametreleri
tanımaz.

**Sürüm:** v2.6.1 (2026-12-09) | **Lisans:** GPL-3.0-or-later | **Destek:** destek@akyuz.tech

> Proje Türkçe geliştirilmiştir. Playbook, rol, etiket ve değişken adları,
> görev adları ve kod yorumları Türkçedir ve öyle kalır; belgeler Türkçe ve
> İngilizce olarak sunulur.

## Ne yapar

- etcd 3.7'yi DCS olarak kullanan, Patroni 4 ile yönetilen 3 düğümlü
  PostgreSQL kümesi kurar (sürüm `postgres_version` ile seçilir, varsayılan 18).
- Önüne iki yük dengeleyici koyar: HAProxy (yazma ve okuma portları),
  Keepalived (yüzen VIP) ve PgBouncer (bağlantı havuzu).
- İsteğe bağlı olarak pgBackRest yedek sunucusu ekler (TLS, şifreleme, PITR,
  replikanın depodan yeniden kurulması).
- İç CA ve düğüm sertifikalarını üretir; etcd, Patroni REST, PostgreSQL,
  HAProxy stats ve pgBackRest TLS ile çalışır.
- PostgreSQL, HAProxy ve PgBouncer parametrelerini her düğümün gerçek
  RAM/CPU değerinden hesaplar (`auto_tune`); `tuned` profilleri, cgroup bellek
  yalıtımı (`db.slice` / `lb.slice`) ve kendini kümeden yalıtma (self-fencing) uygular.
- İşletim sistemini sertleştirir (SSH, firewalld bölgeleri, auditd, sysctl,
  isteğe bağlı AIDE/fail2ban).
- PCP tabanlı izleme kurar, sağlık ve kurulum raporları üretir, kümeyi merkezi
  Grafana/Prometheus'a kaydedebilir.
- Ön denetimler (preflight), ortam beklendiği gibi değilse hiçbir şey
  değiştirilmeden çalıştırmayı durdurur (paket serisi, VIP çakışması, canlı ortam
  kipinde şablon parola, erişilemeyen yedek sunucusu vb.).

## Mimari

```
            istemciler
               │
        VIP 10.10.0.43
   ┌───────────┴────────────┐
haproxy01 (VIP sahibi)   haproxy02
  5432 → birincil (yazma)    HAProxy + Keepalived + PgBouncer
  5433 → replikalar (okuma)
  6432 / 6433 → PgBouncer
   └───────────┬────────────┘
     ┌─────────┼──────────┐
 patroni01  patroni02  patroni03        patroni-backup (isteğe bağlı)
 (lider)    (replika)  (replika)        pgBackRest depo sunucusu
     └───── etcd kümesi ───┘
   genel ağ 10.10.0.0/23 · küme ağı 10.20.0.0/24
```

Bu depodaki tüm sunucu adları (`*.example.com`) ve adresler **örnektir**.

| Port | Servis |
|---|---|
| 5432 | HAProxy, lidere yönlendirir (yazma) / düğümlerde PostgreSQL |
| 5433 | HAProxy, replikalara yönlendirir (okuma) |
| 6432 / 6433 | PgBouncer, lidere / replikalara yönlendirir |
| 7000 | HAProxy stats (HTTPS, temel kimlik doğrulama) |
| 8008 | Patroni REST API |
| 2379 / 2380 | etcd istemci / eş |
| 8432 | pgBackRest TLS sunucusu |

## Gereksinimler

| | |
|---|---|
| Hedef sunucular | RHEL 9 (x86_64) üzerinde sınandı; AlmaLinux 9, Rocky Linux 9 ve Oracle Linux 9 için aşağıdaki "Sınanan ortam ve paket depoları" bölümüne bakın; hazır kurulmuş, SSH anahtarıyla erişilebilir |
| Yerleşim | 3 veritabanı düğümü, 2 yük dengeleyici düğümü, isteğe bağlı 1 yedek düğümü; iki ağ (genel (public) ağ ve küme ağı) |
| Diskler | veritabanı düğümlerinde PGDATA ve WAL için ayrı blok aygıtları (`pgdata_disk`, `pgwal_disk`) |
| Paketler | hedeflerden erişilebilen PGDG ve EPEL depoları ya da bunları sunan bir Satellite içerik görünümü; depo listesi aşağıdaki bölümdedir |
| Denetleyici | `ansible-core` 2.16 veya üzeri, Python 3; `pandoc` isteğe bağlıdır |
| Ansible koleksiyonları | **bu depoyla birlikte gelir** (`collections/`: `community.general`, `ansible.posix`, `community.crypto`); Galaxy'den indirme gerekmez |

> **UYARI:** Örnek envanterdeki `pgdata_disk` ve `pgwal_disk` yolları örnektir; kurulumdan önce her veritabanı
> düğümünde `lsblk` ile doğru diskleri bulup envantere yazın. `storage` rolü bu disklerde LVM kurar ve `mkfs.xfs`
> çalıştırır. İkisinde de dolu disk (dosya sistemi, takas, bölüm tablosu, yabancı LVM) verilirse çalıştırma
> diske dokunmadan durur. Boş ama yanlış bir disk verilirse o disk biçimlendirilir.

### Sınanan ortam ve paket depoları

Bu proje **RHEL 9.9 üzerinde, paketleri Red Hat Satellite'tan alan sunucularda** sınanmıştır
(PGDG ve EPEL içerikleri de Satellite üzerinden). Sıfırdan kurulum ve `19-kontrollu-yama.yml` ile
güncelleme bu ortamda baştan sona çalıştırılmıştır (2026-12-08).

| Ortam | Durum |
|---|---|
| RHEL 9 + Satellite (x86_64) | Baştan sona sınandı |
| AlmaLinux 9 (x86_64) | Yalnız depo kurulumu ve paket çözümlemesi bir konteynerde sınandı; kurulumun tamamı sınanmadı |
| Rocky Linux 9, Oracle Linux 9, Satellite'sız RHEL 9, aarch64 | Sınanmadı |

Sınanmamış bir ortamda kurulum yapacaksanız önce bir test kümesinde deneyin.

**Depoların doğru ayarlanması kurulumu yapanın sorumluluğundadır.** Hedef sunucularda aşağıdaki
depolar açık ve erişilebilir olmalıdır (depo adları AlmaLinux 9 üzerinde görülen adlardır; Satellite
üzerinde ad farklı, içerik aynıdır):

| Depo | Buradan gelen paketler |
|---|---|
| `baseos`, `appstream` | işletim sistemi paketleri, `watchdog`, `pcp`, `aide`, `chrony` |
| `pgdg-common` | `patroni`, `patroni-etcd`, `pgbackrest`, `pgbouncer` ve bunların Python bağımlılıkları |
| `pgdg18` | `postgresql18-server`, `postgresql18-contrib`, `pgaudit_18` |
| `pgdg-rhel9-extras` | `etcd`, `haproxy`, `keepalived` (PGDG depo paketinde bu depo KAPALI gelir, ayrıca açılmalıdır) |
| EPEL | `fail2ban` (`sec_fail2ban_enabled` açıksa) |

AlmaLinux 9 ve Rocky Linux 9 üzerinde depoları elle açmak için (her hedef sunucuda, `root` olarak;
AlmaLinux 9.9 konteynerinde bu komutlardan sonra yukarıdaki paketlerin tamamı çözümlenmiştir):

```bash
dnf install -y dnf-plugins-core
dnf install -y https://download.postgresql.org/pub/repos/yum/reporpms/EL-9-x86_64/pgdg-redhat-repo-latest.noarch.rpm
dnf install -y epel-release
dnf config-manager --set-enabled pgdg-rhel9-extras
dnf -qy module disable postgresql
```

Oracle Linux 9 üzerinde EPEL paketi `oracle-epel-release-el9` adını taşır; bu ortam sınanmamıştır.
Sunucular güncel alt sürümde olmalıdır: PGDG paketleri en son RHEL 9 alt sürümü için derlenir.

**Playbook'ların depolara yaptığı işlemler** (`inventory/group_vars/all/vars.yml` içindeki
`setup_repos` değişkeni):

- `setup_repos: false` (varsayılan): playbook depo kurmaz, açmaz ve kaldırmaz. Gerekli paketler
  sunucudaki depolardan çözümlenemiyorsa kurulum hiçbir şey değiştirmeden durur ve eksik
  paketleri yazar ("DURDURULDU ... gerekli paketler bu sunucudaki depolardan çözümlenemiyor").
  Yukarıdaki depoları açtıktan sonra yeniden çalıştırın.
- `setup_repos: auto`: gerekli paketler mevcut depolardan çözümlenebiliyorsa depolara dokunulmaz;
  çözümlenemiyorsa PGDG depo paketi ve EPEL internetten kurulur, `pgdg-rhel9-extras` ile `crb`
  depoları açılır. Sunucu Satellite'a kayıtlıysa ve paketler harici depolar olmadan da
  çözümlenebiliyorsa `pgdg-redhat-repo` ve `epel-release` paketleri kaldırılır (tek kaynak
  Satellite kalsın diye). Bu kip RHEL 9 ve Satellite ile sınandı; depoların internetten kurulduğu
  yol yalnız AlmaLinux 9 konteynerinde, paket çözümlemesi düzeyinde sınandı.
- `setup_repos: true`: PGDG ve EPEL her zaman kurulur.
- Üç kipte de `dnf module disable postgresql` çalıştırılır (işletim sisteminin kendi PostgreSQL
  modülü PGDG paketlerini gölgelemesin diye).

Denetleyicinin (controller) kendisine dokunulmaz: sistem durumunu
değiştiren play'ler `all:!localhost` hedefler.

## Hızlı başlangıç

```bash
git clone https://github.com/remziakyuz/patroni-kurulum.git
cd patroni-kurulum

# 1. Sunucularınızı tanımlayın (adlar, adresler, VIP, diskler, NTP/DNS ...)
$EDITOR inventory/infra.yml
$EDITOR inventory/group_vars/all/vars.yml

# 2. Sırlar: vault parolası + şifreli değerler
umask 077; printf '%s\n' 'vault-parolaniz' > .vault_pass
cp inventory/group_vars/all/vault.yml.example inventory/group_vars/all/vault.yml
ansible-vault encrypt_string 'YeniDeger' --name 'vault_repl_password'   # her değişken için

# 3. Tek seferlik: iç CA'yı üretin (vault.yml içinde şifreli saklanır)
ansible-playbook playbooks/15-pki-kalici.yml

# 4. Önce denetleyin, sonra kurun
ansible-playbook playbooks/00-preflight.yml
ansible-playbook playbooks/patroni-infra-kur.yml
```

Tam kurulum yaklaşık 65-75 dakika sürer (işletim sistemi güncellemesi ve iki yeniden başlatma
dahil); bu olağandır, çalıştırmayı kesmeyin. Aşama aşama ölçülen süreler
[docs/tr/QUICKSTART.md](docs/tr/QUICKSTART.md) içindeki "Kurulum ne kadar sürer" bölümündedir.

`.vault_pass`, `reports/`, `logs/` ve üretilen `tls/` dizini git dışındadır.
Düz metin değer içeren bir `vault.yml` dosyasını asla depoya işlemeyin;
commit kancası (`git config core.hooksPath .githooks`) sır taraması yapar.

Adım adım anlatım: [docs/tr/QUICKSTART.md](docs/tr/QUICKSTART.md) ve operatör
çeklisti [docs/tr/OPERATOR-KURULUM-CEKLISTI.md](docs/tr/OPERATOR-KURULUM-CEKLISTI.md).

## Kümeyi sıfırdan yeniden kurarken: eski stanzayı kenara alma

Bir küme sıfırdan yeniden kurulduğunda yeni bir veritabanı kimliği
(system-id) alır. Yedek sunucusunda aynı adlı eski stanza duruyorsa
`00-preflight.yml` hiçbir şey değiştirmeden durur ve
"DURDURULDU ... adlı bir stanza zaten var" iletisini yazar. Otomasyon eski
stanzaya dokunmaz; eski yedeklerin saklanması, kenara alınması ya da silinmesi
veritabanı ekibinin kararıdır.

Eski yedekler saklanacaksa stanza kenara alınır. Yedek sunucusunda `root`
olarak (`pgbackrest` komutu `root` ile çalışmaz, bu yüzden `runuser`
kullanılır; `<stanza>` yerine küme adını, `<tarih>` yerine günün tarihini
yazın):

```bash
# 1. Denetim: bu stanza için çalışan yedek ya da arşiv işi olmamalı.
#    Yalnız "server" satırları görünmeli.
pgrep -a pgbackrest

# 2. Denetim: iki dizin aynı dosya sisteminde olmalı (iki sayı aynı olmalı).
stat -c '%d %n' /var/lib/pgbackrest/archive /var/lib/pgbackrest/backup

# 3. Stanzayı durdur, iki dizini yeniden adlandır, stanzayı başlat.
runuser -u pgbackrest -- pgbackrest --stanza=<stanza> stop
runuser -u pgbackrest -- mv /var/lib/pgbackrest/archive/<stanza> /var/lib/pgbackrest/archive/<stanza>.onceki-<tarih>
runuser -u pgbackrest -- mv /var/lib/pgbackrest/backup/<stanza>  /var/lib/pgbackrest/backup/<stanza>.onceki-<tarih>
runuser -u pgbackrest -- pgbackrest --stanza=<stanza> start

# 4. Doğrulama: aynı sunucudaki diğer stanzalar "status: ok" olmalı.
runuser -u pgbackrest -- pgbackrest --stanza=<diger-stanza> info
```

UYARI (etki):

- `pgbackrest stop` bu stanzanın çalışan yedek ve arşiv işlerini keser.
  Çalışan iş varken uygulanmaz. Eski küme hala çalışıyorsa arşivi başarısız
  olur ve WAL birikir; işlem yalnız eski küme kapatıldıktan sonra yapılır.
- `mv` aynı dosya sisteminde yalnız ad değiştirir, veri kopyalanmaz. Dizinler
  farklı dosya sistemindeyse `mv` tüm yedeği kopyalar ve yoğun disk yükü
  üretir; o durumda uygulanmaz.
- Diğer stanzalar etkilenmez (iki stanzalı laboratuvar yedek sunucusunda
  uygulandı; diğer stanza `status: ok` kaldı, süre bir saniyenin altında).
- Kenara alınan dizinler yer kaplamayı sürdürür ve saklama (retention)
  kurallarının dışındadır; silinmeleri ayrı bir karardır.

Geri alma: `stop`, iki dizini eski adına döndür, `start`.

Ardından `00-preflight.yml` yeniden çalıştırılır. Ayrıntı ve ikinci denetim:
[yedekleme planı, bölüm 9c](docs/tr/yedekleme-pgbackrest-plani.md).

## Envanter ve yapılandırma

| Dosya | Amaç |
|---|---|
| `inventory/infra.yml` | örnek envanter: `patroni`, `haproxy`, `backup` (isteğe bağlı) grupları |
| `inventory/group_vars/all/vars.yml` | kurulumun tüm ayarları, açıklamalarıyla |
| `inventory/group_vars/all/vault.yml.example` | sır dosyası `vault.yml` için şablon |
| `roles/*/defaults/main.yml` | rol varsayılanları (en düşük öncelik) |

`kurulum_ortami: lab | uretim` ön denetimlerin ne kadar sıkı olacağını
belirler. `uretim` değerinde şablon parola, envanterde düz metin SSH parolası
ve kapatılmış sunucu anahtarı (host key) doğrulaması çalıştırmayı durdurur.

Yedekleme kipi envantere göre belirlenir: `backup` grubunda sunucu varsa
pgBackRest deposu ve WAL arşivlemesi kurulur; grup boşsa küme yedeksiz kurulur.

İsteğe bağlı bütünleştirmeler örnek yapılandırmada **kapalıdır**; kendi
adreslerinizi yazarak açarsınız: merkezi syslog ve PCP (`izleme_syslog_sunucu`,
`izleme_pmlogger_kaynaklari`), Grafana/Prometheus (`izleme_grafana_sunucu`),
FreeIPA/IdM kimlik doğrulama (`ipa_auth_enabled`).

İkinci bir küme aynı depodan, kendi envanter diziniyle kurulabilir
(`-i inventory/<ad>/infra.yml`); `patroni_scope`, `nodes`, `haproxy_vip` ve
`keepalived_vrid` her kümede farklı olmalıdır.

## Playbook'lar

| Playbook | Amaç |
|---|---|
| `patroni-infra-kur.yml` | tam kurulum zinciri (numaralı playbook'ları sırayla çalıştırır) |
| `asama-kapisi.yml` | kurulum zincirinin aşamaları arasında çalışır: önceki aşamada hata veren sunucu varsa zinciri durdurur (tek başına çalıştırılmaz) |
| `00-preflight.yml` | yalnız denetim; hiçbir şey değiştirmez |
| `00b-kurulum-guncelleme.yml` | kurulum anında işletim sistemi güncellemesi (kurulu düğümde hiçbir şey yapmaz) |
| `01-patroni.yml` | etcd + PostgreSQL + Patroni |
| `02-haproxy.yml` | HAProxy + Keepalived + PgBouncer |
| `08-backup.yml` | pgBackRest deposu ve arşivleme (isteğe bağlı) |
| `03-security.yml` | güvenlik sertleştirmesi (ilk çalıştırmada koşullu yeniden başlatma) |
| `04-pcp-setup.yml` | PCP izleme |
| `05-db-test.yml` | VIP üzerinden pgbench sınaması |
| `06-health-report.yml` | altyapı sağlık raporu (HTML + metin) |
| `07-admin-aliases.yml` | yönetici kabuk kısayolları |
| `09-ipa-auth.yml`, `12-kullanici-yonetimi.yml` | FreeIPA kimlik doğrulama ve kullanıcı yaşam döngüsü |
| `10-dcs-guncelle.yml` | kurulum sonrası (gün-2): `vars.yml` değişikliklerini çalışan kümeye uygular (varsayılan: yalnız fark gösterir) |
| `11-disk-kalibrasyon.yml` | depolama ölçümü ve buna dayalı PostgreSQL G/Ç parametre önerisi |
| `13-stack-manifest.yml` | kurulan paket seti kaydı |
| `14-kesinti-olcumu.yml` | kesinti ölçümü (planlı geçiş, çökme, yeniden başlatma, saat sıçraması) |
| `15-pki-kalici.yml` | tek seferlik: iç CA'yı vault'a yazar |
| `16-teslim-belgeleri.yml` | kurulum sonu raporu ve teslim formu (ODT/A4) |
| `17-bellek-tatbikati.yml` | bellek yetmezliği yalıtımı tatbikatı |
| `18-etcd-geri-yukleme-tatbikati.yml`, `20-yedek-geri-yukleme-tatbikati.yml` | etcd anlık görüntüsü ve pgBackRest geri yükleme tatbikatları |
| `19-kontrollu-yama.yml` | çalışan kümede kontrollü işletim sistemi güvenlik yaması |
| `21-zaman-ve-dns.yml` | NTP ve DNS hizası |
| `22-grafana-izleme.yml` | kümeyi merkezi Grafana/Prometheus'a kaydeder |
| `23-aide-taban-guncelle.yml` | onaylı değişiklikten sonra AIDE tabanını yeniler |
| `24-pgbouncer-guncelle.yml` | çalışan kümede PgBouncer paketini sırayla ve her adımda denetleyerek günceller (VIP sahibi en son) |

Roller `roles/` altındadır (32 rol); her playbook başlığı ve her
`defaults/main.yml` kendi değişkenlerini açıklar.

## Çalışan sisteme yük bindiren ya da kesinti üreten işlemler

Canlı ortam kümesinde herhangi bir şey çalıştırmadan önce bu bölümü okuyun. Süreler,
aksi belirtilmedikçe küçük sanal makinelerde yapılmış laboratuvar ölçümleridir; ölçüm
olmayan yerde etki "zararsız" değil, **bilinmiyor** demektir. Önce test
sisteminde ölçün.

| Komut | Etki |
|---|---|
| `14-kesinti-olcumu.yml -e kesinti_onay=EVET` | **Hizmeti bilerek keser**: planlı geçiş, postmaster'a `kill -9`, isteğe bağlı düğüm yeniden başlatma ve liderde saat sıçraması. Laboratuvar: 3,6 sn (planlı geçiş) ile yaklaşık 23 sn (saat sıçraması) arası yazma kesintisi. Yalnız bakım zaman diliminde çalıştırılır. |
| `17-bellek-tatbikati.yml -e bellek_onay=EVET` | Bir replikada, çekirdek sınama sürecini OOM ile sonlandırana kadar bellek baskısı üretir. Liderde çalışmayı reddeder. Yük altındaki canlı ortam düğümündeki etkisi ölçülmedi. |
| `11-disk-kalibrasyon.yml` | `fio` ve fsync sondası PGDATA ve WAL dosya sistemlerine 90 sn (`disk_kalib_full=true` ile 300 sn) yazar: yoğun disk G/Ç. Canlıya geçmeden önce çalıştırılır; yük altındaki kümede çalıştırılmaz. |
| `05-db-test.yml` | VIP üzerinden `pgbench` yükü (CPU, G/Ç, bağlantı) ve yaklaşık `scale x 16 MB` sınama veritabanı. |
| `19-kontrollu-yama.yml` | Düğümleri birer birer yamalar ve yeniden başlatır; planlı geçiş içerir (laboratuvar: yaklaşık 5 sn yazma kesintisi). |
| `03-security.yml` | İlk çalıştırmada düğümleri sırayla yeniden başlatabilir (`sec_reboot_policy`). |
| `10-dcs-guncelle.yml -e dcs_apply=true` | Değişen parametre gerektiriyorsa PostgreSQL'i sırayla yeniden başlatır. `dcs_apply` verilmezse yalnız farkı gösterir. |
| Çalışan kümede `01-patroni.yml`, `02-haproxy.yml`, `08-backup.yml` | Yinelenebilir (idempotent), ancak değişen şablon ilgili servisi yeniden başlatır; arşivlemenin açılması sıralı yeniden başlatma yapar. |
| `20-yedek-geri-yukleme-tatbikati.yml` | Son yedeği bir replikada ayrı dizine geri yükler: o replikada ve yedek sunucusunda disk alanı, disk G/Ç ve CPU. Büyük veritabanındaki etkisi ölçülmedi. |
| `18-etcd-geri-yukleme-tatbikati.yml` | Anlık görüntüyü 127.0.0.1 üzerinde geçici tek üyeli etcd'ye geri yükler; kümeye dokunmaz. Yükü ölçülmedi. |
| `23-aide-taban-guncelle.yml`, `03-security.yml` içindeki ilk AIDE çalıştırması | `aide --update` kapsamdaki her dosyayı okur ve özetini hesaplar (CPU + disk okuma); aynı anda tek sunucu, `nice 19` + `ionice idle`. Laboratuvar: sunucu başına 35-38 sn; büyük ya da yavaş dosya sistemlerinde etkisi bilinmiyor. |
| `24-pgbouncer-guncelle.yml` | Her yük dengeleyicide yazma ve okuma havuzlarını birer kez yeniden başlatır; o sunucudaki açık istemci bağlantıları kopar. Laboratuvar: portun yeni bağlantı kabul etmediği süre havuz başına 0,4 sn altında; açık bağlantıların kopmasının uygulamaya etkisi ölçülmedi. `-e pgbouncer_guncelle_onay=EVET` ister. |
| `06-health-report.yml` | Her düğümden salt okunur veri toplar (son 24 saatin sistem günlüğü (journal), PCP örnekleri, katalog sorguları). Büyük sistemlerdeki yükü ölçülmedi. |
| `tools/olay-kanit-topla.sh` | Seçilen zaman aralığının tüm sistem günlüğünü (journal) birkaç geçişte okur, her düğümde PostgreSQL günlük dizinini tar + gzip ile sıkıştırır: disk okuma, CPU, `/tmp` altında geçici alan. Etkisi ölçülmedi. |
| `tools/kesinti-sonda.sh` | Seçilen süre boyunca VIP'e yaklaşık 100 ms'de bir yeni bağlantı açar ve tek `INSERT` çalıştırır. |

El kitaplarında aynı türden uyarılar tek tek komutların yanında yer alır.
Özellikle: bir PostgreSQL sürecinin `/proc/<pid>/smaps` ya da `smaps_rollup`
dosyasını okuyan her şey (`pmap -x`, `smem`, `ps_mem` ve
`sos report --all-logs`) sürecin `mmap_lock` kilidini tutar; büyük bellekli
sunucularda yavaşlığa ve anlık donmalara yol açmıştır. Bunları canlı ortam
veritabanında açık onay olmadan çalıştırmayın.

## Belgeler

| Belge | Türkçe | English |
|---|---|---|
| Hızlı başlangıç | [QUICKSTART](docs/tr/QUICKSTART.md) | [QUICKSTART](docs/en/QUICKSTART.md) |
| Operatör kurulum çeklisti | [OPERATOR-KURULUM-CEKLISTI](docs/tr/OPERATOR-KURULUM-CEKLISTI.md) | [OPERATOR-KURULUM-CEKLISTI](docs/en/OPERATOR-KURULUM-CEKLISTI.md) |
| Sistem yöneticisi el kitabı | [ADMIN-HANDBOOK](docs/tr/ADMIN-HANDBOOK.md) | [ADMIN-HANDBOOK](docs/en/ADMIN-HANDBOOK.md) |
| DBA el kitabı | [DBA-HANDBOOK](docs/tr/DBA-HANDBOOK.md) | [DBA-HANDBOOK](docs/en/DBA-HANDBOOK.md) |
| PostgreSQL bellek rehberi | [POSTGRESQL-MEMORY-GUIDE](docs/tr/POSTGRESQL-MEMORY-GUIDE.md) | [POSTGRESQL-MEMORY-GUIDE](docs/en/POSTGRESQL-MEMORY-GUIDE.md) |
| Mimari ve güncelleme rehberi | [patroni-mimari-ve-guncelleme-rehberi](docs/tr/patroni-mimari-ve-guncelleme-rehberi.md) | [patroni-mimari-ve-guncelleme-rehberi](docs/en/patroni-mimari-ve-guncelleme-rehberi.md) |
| etcd aksaklık giderme prosedürü (güncelleme sırasında) | [etcd-aksaklik-giderme-proseduru](docs/tr/etcd-aksaklik-giderme-proseduru.md) | [etcd-aksaklik-giderme-proseduru](docs/en/etcd-aksaklik-giderme-proseduru.md) |
| pgBackRest yedekleme tasarımı | [yedekleme-pgbackrest-plani](docs/tr/yedekleme-pgbackrest-plani.md) | [yedekleme-pgbackrest-plani](docs/en/yedekleme-pgbackrest-plani.md) |
| FreeIPA kimlik doğrulama el kitabı | [ipa-auth-el-kitabi](docs/tr/ipa-auth-el-kitabi.md) | [ipa-auth-el-kitabi](docs/en/ipa-auth-el-kitabi.md) |
| Donanım önerileri | [donanim-onerileri](docs/tr/donanim-onerileri.md) | [donanim-onerileri](docs/en/donanim-onerileri.md) |

Her belge Markdown olarak ve yanında ODT (A4) olarak bulunur.
Sürüm bilgisi: [SURUM.md](SURUM.md); değişiklik geçmişi: [CHANGELOG.tr.md](CHANGELOG.tr.md).

Kod yorumlarında ve belgelerde geçen `PKG-01`, `PAT-07` gibi kimlikler
sağlık denetiminin (`roles/infra_health`) denetim kimlikleridir. Bir rapor satırının,
onu üreten kodla ve ilgili belge bölümüyle eşleştirilebilmesi için
kullanılır.

## Araçlar (`tools/`)

| Araç | Amaç |
|---|---|
| `kalite-kapisi.sh` | kalite kapısı: sözdizimi, `ansible-lint`, tuzak denetimi, sır taraması, belge tazeliği |
| `ansible-tuzak-denetle.py` | geçmişte fark edilmeden hataya yol açmış Ansible tuzaklarını statik olarak arar (commit kancası da çalıştırır) |
| `sir-taramasi.py` | güncel vault değerlerinin izlenen dosyalarda geçmediğini denetler |
| `operator-kontrol.sh` | bir çeklist adımını çalıştırır ve yalnız o çalıştırmanın günlüğüne göre sonucu belirler |
| `kesinti-sonda.sh` | `14-kesinti-olcumu.yml` tarafından kullanılan istemci tarafı kesinti sondası |
| `olay-kanit-topla.sh` | düğümlerden olay kanıtı toplar (yukarıdaki uyarıya bakın) |
| `odt-uret.py`, `belge-odt-uret.sh`, `odt-a4-dogrula.py`, `belge-bicim-denetle.py` | Markdown'dan ODT/A4 üretimi ve doğrulaması |
| `odt-sayfa-duzeni.py` | üretilen ODT belgesine biçim kurallarını uygular (yazı boyutu 10 ile 18 punto arası, sayfalar arasında bölünmeyen blok ve tablo, geniş diyagram için yatay sayfa) |
| `belge-takma-ad-eki.py` | her belgenin sonundaki "bu belgede kullanılan takma adlar" tablosunu takma ad şablonundan üretir |
| `grafana-pano-uret.py`, `izleme-tutarlilik-denetle.py` | izleme rolüyle gelen Grafana panosunu üretir ve denetler |
| `vault-pass.sh` | `ansible.cfg` tarafından çağrılan vault parola sağlayıcısı |

## Üst kaynak belgeleri

Proje, bileşenlerin resmi belgelerine dayanır ve belgelerinde bunlara atıf
yapar. Bu belgeler burada yeniden dağıtılmaz:

- PostgreSQL: <https://www.postgresql.org/docs/18/>
- Patroni: <https://patroni.readthedocs.io/>
- etcd: <https://etcd.io/docs/>
- HAProxy: <https://docs.haproxy.org/>
- Keepalived: <https://www.keepalived.org/manpage.html>
- PgBouncer: <https://www.pgbouncer.org/config.html>
- pgBackRest: <https://pgbackrest.org/user-guide-rhel.html>, <https://pgbackrest.org/configuration.html>
- Performance Co-Pilot: <https://pcp.readthedocs.io/>
- Ansible: <https://docs.ansible.com/>

## Katkı ve güvenlik

[CONTRIBUTING.md](CONTRIBUTING.md) dosyasına bakın. Güvenlik sorunlarını
herkese açık kayıt (issue) olarak değil, [SECURITY.md](SECURITY.md) dosyasında
anlatıldığı gibi özel olarak bildirin.

## Lisans

Telif hakkı (C) 2026 Linux Destek Ekibi, Remzi AKYUZ

Bu program özgür yazılımdır: Free Software Foundation tarafından yayımlanan
GNU Genel Kamu Lisansı'nın 3. sürümü ya da (tercihinize bağlı olarak) daha
sonraki bir sürümü koşulları altında yeniden dağıtabilir ve/veya
değiştirebilirsiniz. Bu program yararlı olacağı umuduyla dağıtılmaktadır,
ancak HİÇBİR GARANTİSİ YOKTUR; SATILABİLİRLİK ya da BELİRLİ BİR AMACA UYGUNLUK
için örtük garanti dahi verilmez. Tam metin için [LICENSE](LICENSE) dosyasına
bakın (bağlayıcı olan İngilizce lisans metnidir).

`collections/` altındaki Ansible koleksiyonları, kendi lisansları
(GPL-3.0-or-later ve uyumlu lisanslar) altında dağıtılan üçüncü taraf
çalışmalardır; bkz. [collections/README.md](collections/README.md).
