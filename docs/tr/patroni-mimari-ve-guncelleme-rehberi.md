# Patroni mimarisi ve güncelleme rehberi

[English](../en/patroni-mimari-ve-guncelleme-rehberi.md) | **Türkçe**

**Sürüm:** v2.6.1 (2026-12-09) | **Destek:** destek@akyuz.tech

Hazırlayan: Linux Destek Ekibi

## 1. Amaç

Bu belge iki şeyi kısa yoldan anlatır:

1. Patroni kümesinin parçaları nelerdir, birbirleriyle nasıl konuşur (şemalarla).
2. Güncellemede hangi paketler işletim sistemi (OS) güncellemesiyle, hangileri ayrı bir
   "bileşen (yığın) güncellemesi" ile yapılır ve neden.

Ayrıntılı işletim adımları `ADMIN-HANDBOOK.md` bölüm 17'de, otomasyon
`playbooks/19-kontrollu-yama.yml` içindedir. Paket ve sürüm bilgileri laboratuvar düğümlerinde
salt okunur `rpm -q` sorgularıyla doğrulanmıştır.

> **UYARI:** `playbooks/19-kontrollu-yama.yml` - düğümleri sırayla günceller ve yeniden başlatır; LB
> düğümünde VIP geçişi (6-9 sn), liderde switchover (yaklaşık 1,5 sn yazma kesintisi) üretir. Canlı
> sistemde onaysız çalıştırmayın.

## 2. Mimari tek bakışta

Bir küme 6 sunucudan oluşur: 2 yük dengeleyici, 3 veritabanı düğümü, 1 yedek sunucusu.

```
                         Uygulamalar
                              │
                              ▼
               ┌──────── VIP 10.10.0.43 ────────┐
               │   (keepalived: VIP tek düğümde)   │
     ┌─────────┴──────────┐            ┌───────────┴────────┐
     │ haproxy01          │            │ haproxy02          │
     │  keepalived        │            │  keepalived        │
     │  HAProxy           │            │  HAProxy           │
     │  PgBouncer         │            │  PgBouncer         │
     └─────────┬──────────┘            └───────────┬────────┘
               │  5432 yazma -> yalnız LİDER       │
               │  5433 okuma -> replikalar         │
               │  6432/6433 PgBouncer üzerinden    │
               └──────────┬────────────────────────┘
                          │  sağlık denetimi: Patroni REST 8008 (/patroni)
        ┌─────────────────┼─────────────────────┐
        ▼                 ▼                     ▼
 ┌─────────────┐   ┌─────────────┐       ┌─────────────┐
 │ patroni01   │   │ patroni02   │       │ patroni03   │
 │  Patroni    │   │  Patroni    │       │  Patroni    │
 │  PostgreSQL │◄──│  PostgreSQL │       │  PostgreSQL │
 │  (LİDER)    │──►│  (replika)  │       │  (replika)  │
 │  etcd üye   │◄─►│  etcd üye   │◄─────►│  etcd üye   │
 └──────┬──────┘   └─────────────┘       └─────────────┘
        │  WAL arşivi + yedek (pgBackRest, TLS)
        ▼
 ┌──────────────────┐
 │ patroni-backup   │
 │  pgBackRest depo │
 └──────────────────┘
```

| Parça | Nerede | Görevi |
|---|---|---|
| keepalived | LB düğümleri | VIP adresini sağlam LB düğümünde tutar |
| HAProxy | LB düğümleri | Bağlantıyı lidere (yazma) ya da replikalara (okuma) yönlendirir |
| PgBouncer | LB düğümleri | Bağlantı havuzu |
| Patroni | DB düğümleri | PostgreSQL'i başlatır, durdurur, lider seçimini yönetir |
| PostgreSQL 18 | DB düğümleri | Veritabanı; lider yazar, replikalar streaming replikasyonla kopyalar |
| etcd 3.7 | DB düğümleri (3 üye) | Kümenin ortak hafızası (DCS): "lider kim" bilgisi burada |
| pgBackRest | DB düğümleri + yedek | WAL arşivi ve yedek |

## 3. Bir veritabanı düğümünün içi

```
 systemd
   ├── etcd.service ─────────────── 3 üyeli DCS (çoğunluk: 2/3)
   │
   └── patroni.service  (Python 3.12 ile çalışır)
          │   ├─ etcd'ye "lider anahtarı"nı yazar / yeniler (ttl 20 sn)
          │   ├─ REST API 8008  ◄── HAProxy sağlık denetimi buradan
          │   └─ gözcü (watchdog): Patroni donarsa düğümü sıfırlar
          ▼
       postgres  (Patroni'nin alt süreci; postgresql-18.service KULLANILMAZ)
          └─ archive_command -> pgBackRest -> yedek sunucusu
```

Bu şemadan güncelleme için çıkan iki sonuç:

- PostgreSQL'i Patroni yönetir. Patroni durursa ya da yeniden başlarsa o düğümdeki
  PostgreSQL de durur ya da yeniden başlar.
- Patroni bir Python programıdır ve OS'in Python 3.9'unu değil, ayrı kurulan
  **Python 3.12**'yi kullanır. Bu Python ve modülleri Patroni'nin parçası sayılır.

## 4. Akışlar

### 4.1 Normal bağlantı akışı

```
 Uygulama ──► VIP:5432 ──► HAProxy ──(GET /patroni, rol=primary mi?)──► LİDER:5432
 Uygulama ──► VIP:5433 ──► HAProxy ──(rol=replica mı?)───────────────► replikalar
```

### 4.2 Lider kaybı (failover) akışı

```
 ┌───────────────────────────┐
 │ Lider düğüm çöker / donar │
 └─────────────┬─────────────┘
               ▼
 ┌───────────────────────────────────────────┐
 │ etcd'deki lider anahtarı yenilenmez       │
 │ ttl (20 sn) dolar, anahtar silinir        │
 └─────────────┬─────────────────────────────┘
               ▼
 ┌───────────────────────────────────────────┐
 │ Replikalardaki Patroni'ler yarışır;       │
 │ en güncel ve sağlıklı replika anahtarı    │
 │ alır ve PostgreSQL'i "promote" eder       │
 └─────────────┬─────────────────────────────┘
               ▼
 ┌───────────────────────────────────────────┐
 │ HAProxy sağlık denetimi yeni lideri görür │
 │ 5432 trafiği yeni lidere akar             │
 └─────────────┬─────────────────────────────┘
               ▼
 ┌───────────────────────────────────────────┐
 │ Eski lider dönünce replika olarak katılır │
 │ (gerekirse pg_rewind)                     │
 └───────────────────────────────────────────┘
```

Planlı geçişte (switchover) bu bekleme olmaz. Laboratuvar ölçümü: switchover 1,5 sn, failover
29-31 sn, VIP geçişi 6-9 sn ([SURUM.md](../../SURUM.md)). Güncellemede lidere dokunmadan önce
**her zaman switchover** yapılmasının nedeni budur.

## 5. Paketler iki katmandır

```
 ┌─────────────────────────────────────────────────────────────────┐
 │ B. BİLEŞEN (YIĞIN) KATMANI - PGDG depoları + Python 3.12        │
 │    Patroni + Python 3.12 modülleri, PostgreSQL 18, etcd,        │
 │    pgBackRest, HAProxy, keepalived, PgBouncer                   │
 │    -> küme farkındalığıyla, sıralı, ayrı işle güncellenir       │
 ├─────────────────────────────────────────────────────────────────┤
 │ A. İŞLETİM SİSTEMİ KATMANI - BaseOS / AppStream                 │
 │    kernel, glibc, openssl-libs, systemd, chrony, Python 3.9     │
 │    (dnf/ansible), pcp, selinux, ağ kütüphaneleri ...            │
 │    -> OS güncellemesiyle, bileşenler HARİÇ tutularak            │
 └─────────────────────────────────────────────────────────────────┘
```

Ayrımın ölçütü paketin **deposu** değil, **kümeyi doğrudan etkileyip etkilemediğidir**.
Python 3.12 AppStream deposundan gelir ama yalnız Patroni'yi çalıştırdığı için B katmanındadır.

## 6. OS güncellemesinde hariç tutulanlar ve nedenleri

### 6.1 Hariç tutulacak paketler

| Grup | Paket deseni | Düğüm |
|---|---|---|
| Patroni | `patroni*` (`patroni`, `patroni-etcd`) | DB |
| Patroni Python bağımlılıkları | `python3.12*`, `py-consul`, `python3-ydiff`, `python3-psycopg2` | DB (psycopg2 LB'de de var) |
| PostgreSQL | `postgresql18*`, `pgaudit*` | DB |
| etcd | `etcd` | DB |
| pgBackRest | `pgbackrest*` | DB + yedek |
| Yük dengeleyici | `haproxy`, `keepalived`, `pgbouncer` | LB |

Bu liste `inventory/group_vars/all/vars.yml` içindeki `yama_yigin_haric` değişkenidir (tek
kaynak); `19-kontrollu-yama.yml` onu kullanır. Elle güncelleme örneği (bir düğümde, sırası gelince):

```bash
dnf update --exclude='patroni*' --exclude='python3.12*' --exclude='py-consul' \
           --exclude='python3-ydiff' --exclude='python3-psycopg2' \
           --exclude='postgresql18*' --exclude='pgaudit*' --exclude='etcd' \
           --exclude='pgbackrest*' --exclude='haproxy' --exclude='keepalived' \
           --exclude='pgbouncer'
```

> **UYARI:** `dnf update` - depo üst verisi indirme (ağ), RPM işlemi sırasında CPU ve disk IO üretir;
> güncellenen kütüphaneler için düğümün yeniden başlatılması gerekir. Etkisi ölçülmedi (bölüm 11).
> Canlı sistemde onaysız çalıştırmayın; kümede aynı anda tek düğüm, liderde önce switchover.

Önce aynı komut `--assumeno` ile çalıştırılıp işlem listesi okunur; dışlama yüzünden
"bağımlılık çözülemedi" çıkarsa `--skip-broken` **kullanılmaz**, durum incelenir.

### 6.2 Neden hariç tutulur

| No | Neden | Açıklama |
|---|---|---|
| 1 | **Paket kendini yeniden başlatır** | `patroni` RPM'i güncellenince `systemctl try-restart patroni.service` çalıştırır (laboratuvarda doğrulandı). Liderde dışlamasız `dnf update` çalıştırılırsa switchover yapılmadan Patroni ve PostgreSQL yeniden başlar; sonuç **yazma kesintisi ve plansız lider değişimidir**. `pgbackrest` paketi de benzer betik taşır. |
| 2 | **Sürümler birbirine kilitli** | `patroni-etcd` tam olarak aynı `patroni` sürümünü ister. `python3.12-psycopg2` ve `python3.12-psutil` derlenmiş modüllerdir, Python 3.12 ile uyumlu olmalıdır. Biri güncellenip öbürü kalırsa Patroni bir sonraki başlangıçta açılamayabilir ve düğüm kümeden düşer. |
| 3 | **Sürüm seti birlikte doğrulanır** | Yığın sürümleri [SURUM.md](../../SURUM.md) içinde set olarak doğrulanmıştır (`pkg_version_pins`, seri düzeyinde). OS deposu bu bağı bilmez. |
| 4 | **Küme sırası gerekir** | etcd üyeleri tek tek (çoğunluk 2/3 korunur), PostgreSQL'de önce replikalar, en son lider; pgBackRest'te tüm düğümlerde ve yedek sunucusunda aynı sürüm; HAProxy/keepalived'de VIP sahibi en son. OS güncellemesi bu sırayı bilmez. |
| 5 | **Geri alma dar kapsamlı olur** | Yığın ayrı bir dnf işlemi olunca `dnf history undo` yalnız yığını geri alır; çekirdek ve glibc ile karışmaz. |
| 6 | **Sorun ayrımı** | Güncelleme sonrası sorun çıkarsa hangi katmandan kaynaklandığı açıkça bilinir. |
| 7 | **Seri kilidi yalnız kurulumdadır** | `pkg_version_pins` kurulumda uygulanır; sunucuda kalıcı kilit yoktur. Dışlamasız `dnf update` seri atlayabilir: bir laboratuvar gözleminde `pgbouncer` için 1.25.2'den 1.26.0'a yükseltme adayı görüldü. Dışlama bunu önler. |

### 6.3 Hariç tutulmayanlar (dikkat)

- **Python 3.9 (`python3`, `python3-libs`)**: dnf, ansible ve OS araçlarının dilidir; OS ile
  güncellenir. Dışlanan yalnız `python3.12*`'dir.
- **openssl-libs, glibc, kernel, systemd**: OS ile güncellenir. Ancak PostgreSQL, HAProxy ve
  PgBouncer bunları kullanır. Yeni kütüphane, süreç yeniden başlayana kadar devreye girmez.
  Bu yüzden OS güncellemesi de **küme sırasıyla ve yeniden başlatmayla** yapılır (bölüm 8).
- **chrony**: OS ile güncellenir. Saat Patroni için kritiktir (liderde saatin yaklaşık 10 sn'den fazla
  geriye atlaması lideri sıfırlatır). Güncelleme sonrası `chronyc tracking` denetlenir.

## 7. Bileşen (yığın) güncellemesi - grup grup

> **UYARI:** Bu bölümdeki işlemler (`patroni`/`postgresql18` paket güncellemesi, `patronictl restart`,
> `patronictl switchover`, etcd üyesinin yeniden başlatılması, `haproxy`/`keepalived`/`pgbouncer`
> güncellemesi) servis yeniden başlatır; etkileri tablonun "Etki" sütunundadır (bağlantı kopması,
> yaklaşık 1,5 sn yazma kesintisi, 6-9 sn VIP geçişi; yanlış sırada yazmanın durması). Canlı sistemde
> onaysız çalıştırmayın.

| Grup | Birlikte güncellenen paketler | Sıra | Etki |
|---|---|---|---|
| Patroni | `patroni`, `patroni-etcd`, `python3.12*`, `py-consul`, `python3-ydiff`, `python3-psycopg2` | Replikalar tek tek, sonra switchover, sonra eski lider | Her düğümde PostgreSQL yeniden başlar; switchover yaklaşık 1,5 sn yazma kesintisi |
| PostgreSQL küçük sürüm | `postgresql18*`, `pgaudit_18` (eklenti sunucuyla aynı anda) | Replikalar önce (`patronictl restart`), switchover, eski lider | Aynı |
| etcd | `etcd` | Önce `etcdctl snapshot save`; üyeler tek tek: paketi güncelle, sonra `systemctl restart etcd` (paket servisi yeniden başlatmaz, üye eski çalıştırılabilir dosyayla çalışmayı sürdürür), her adımda `etcd-health` 3/3 | Doğru sırada kesinti yok; iki üye aynı anda kapanırsa yazma durur. Aksaklıkta: [etcd-aksaklik-giderme-proseduru.md](etcd-aksaklik-giderme-proseduru.md) |
| pgBackRest | `pgbackrest` | Yedek sunucusu ve tüm DB düğümleri kısa aralıkla | Sürüm farklıysa arşiv gönderme (archive-push) hata verir, WAL birikir. Ortak yedek sunucusunda öbür kümeler de etkilenir |
| Yük dengeleyici | `haproxy`, `keepalived`, `pgbouncer` | Önce VIP sahibi OLMAYAN LB, sonra VIP sahibi | O LB'deki bağlantılar kopar; VIP geçişi 6-9 sn |

**PgBouncer güncellemesi playbook ile yapılır:** `pkg_version_pins` içindeki `pgbouncer` değeri değiştirildikten sonra
`ansible-playbook playbooks/24-pgbouncer-guncelle.yml -e pgbouncer_guncelle_onay=EVET` çalıştırılır. Aynı anda tek yük
dengeleyici işlenir, önce VIP sahibi olmayan; VIP sahibine geçmeden önce eşin hazır olduğu, her sunucudan sonra dört servisin
ve iki havuzun yeni çalıştırılabilir dosyayla çalıştığı denetlenir. Olağan `02-haproxy.yml` çalıştırması kurulu sürümü
değiştirmez, sabitlenen sürüm kurulu olandan farklıysa hiçbir şey değiştirmeden durur. Neden: paket güncellenince RPM betiği yazma havuzunu o anda yeniden başlatır,
okuma havuzu (`pgbouncer-ro`) ise eski çalıştırılabilir dosyayla çalışmayı sürdürür; laboratuvarda 1.25.2'den 1.26.1'e yükseltmede görüldü.
Sabitleme PGDG derlemesiyle sınırlı yazılır (`"1.26.*PGDG"`): EPEL aynı sürümü sunuyorsa yalnız `"1.26"` yazmak EPEL derlemesini seçer.

> **UYARI:** `24-pgbouncer-guncelle.yml` her yük dengeleyicide yazma ve okuma havuzlarını birer kez yeniden başlatır;
> o sunucudaki açık istemci bağlantıları kopar. Laboratuvar ölçümü: portun yeni bağlantı kabul etmediği süre havuz
> başına 0,4 sn altında; açık bağlantıların kopmasının uygulamaya etkisi ölçülmedi. Canlı sistemde onaysız çalıştırmayın.

Seri değişimi (örneğin etcd 3.7'den 3.8'e, PostgreSQL 18'den 19'a) bu tablonun kapsamı dışındadır:
önce laboratuvarda doğrulanır, sonra `pkg_version_pins` ve `expected_pkg_major_versions` birlikte güncellenir, yeni
proje sürümü çıkarılır. Sunucuda elle `dnf install <yeni seri>` yapılmaz.

## 8. Güncelleme sırası (OS ve yığın için aynı)

```
 ┌──────────────────────────────┐
 │ 0. Ön kontrol                │  patronictl list: tüm üyeler streaming, gecikme düşük
 │                              │  etcd-health 3/3, son yedek başarılı
 └──────────────┬───────────────┘
                ▼
 ┌──────────────────────────────┐
 │ 1. Yedek sunucusu            │  arşiv itme kısa süre kuyrukta bekler
 └──────────────┬───────────────┘
                ▼
 ┌──────────────────────────────┐
 │ 2. LB: VIP sahibi OLMAYAN    │
 └──────────────┬───────────────┘
                ▼
 ┌──────────────────────────────┐
 │ 3. LB: VIP sahibi            │  VIP eşe geçer (6-9 sn)
 └──────────────┬───────────────┘
                ▼
 ┌──────────────────────────────┐
 │ 4. Replika 1                 │──┐
 └──────────────┬───────────────┘  │ her düğümden sonra KAPI:
                ▼                  │  - düğüm SSH ile döndü
 ┌──────────────────────────────┐  │  - patroni, etcd çalışıyor
 │ 5. Replika 2                 │──┤  - üye streaming, gecikme eşik altında
 └──────────────┬───────────────┘  │  - etcd 3/3
                ▼                  │  kapı geçilmeden sonrakine GEÇİLMEZ
 ┌──────────────────────────────┐  │
 │ 6. switchover -> eski lider  │──┘  lider her adımda YENİDEN okunur
 └──────────────┬───────────────┘
                ▼
 ┌──────────────────────────────┐
 │ 7. Son durum                 │  13-stack-manifest / PKG-01: seri sapması yok
 └──────────────────────────────┘
```

Kural: bir kümede aynı anda **tek düğüm**. İki DB düğümü aynı anda kapanırsa etcd
çoğunluğu (2/3) kaybolur ve küme yazmayı durdurur.

## 9. Dikkat edilecekler (kısa liste)

1. Liderde hiçbir paket işlemi switchover yapılmadan başlatılmaz (bölüm 6.2, neden 1).
2. OS güncellemesi ile yığın güncellemesi **aynı bakım zaman diliminde, aynı düğümde
   art arda** yapılabilir, ama **ayrı dnf işlemleri** olarak.
3. Yığın paketleri grup halinde güncellenir (bölüm 7); `dnf update patroni` tek başına
   çalıştırılmaz, `patroni-etcd` ve Python 3.12 modülleri birlikte gelir.
4. pgBackRest sürümü yedek sunucusu ve tüm istemcilerde aynı tutulur.
5. Güncellemeden sonra sürüm serisi teyidi: `13-stack-manifest.yml` ya da sağlık raporundaki PKG-01.
6. Çekirdek komut satırı (`/proc/cmdline`) yeniden başlatmadan sonra korunmuş olmalıdır.
7. `dnf-automatic` küme sunucularında kurulu değildir (laboratuvarda doğrulandı) ve kurulmaz.
8. Güncellenen kütüphaneyi eski haliyle kullanan servisler için bölüm 11'deki uyarıya bakın.

## 10. Yük ve ölçek (400 - 2000 VM)

Bir küme 6 VM'dir. Küme içinde iş sırayla yapılır (aynı anda tek düğüm). Kümeler arasında eşzamanlılık
**depo sunucusunun (Satellite/ayna) taşıyabileceği** kadar tutulur.

| VM sayısı | Küme sayısı (6 VM) | Dalga başına 20 küme ile dalga sayısı | Aynı anda depodan indiren en çok VM |
|---|---|---|---|
| 400 | 67 | 4 | 20 |
| 1000 | 167 | 9 | 20 |
| 1400 | 234 | 12 | 20 |
| 2000 | 334 | 17 | 20 |

- Dalga başına 20 küme bir **başlangıç önerisidir**. Depo sunucusunun yükü ve düğüm başına
  süre **ölçülmedi**; önce laboratuvarda, sonra küçük bir test grubunda ölçülmeli ve dalga boyutu
  ölçüme göre belirlenmelidir.
- Toplam indirme yaklaşık "VM sayısı x (depo üst verisi + paket boyutu)" kadardır; aynı
  saatte başlatılmaz, dalgalar arasında depo sunucusu yükü izlenir.
- Sıra: önce laboratuvar, sonra küçük test grubu, ardından dalgalar. Karışık sürüm varsayılır: dalga sürerken bazı
  kümeler eski, bazıları yeni sürümdedir; bu durum her küme kendi içinde tutarlı olduğu
  sürece sorun değildir.

## 11. Yük üretebilecek komutlar (uyarı)

| Komut | Etki | Not |
|---|---|---|
| `dnf update` | Depo üst verisi indirme (ağ), RPM işlemi sırasında CPU ve disk IO | Etkisi ölçülmedi; küme içinde tek düğüm, kümeler arasında dalga dalga |
| `needs-restarting -s` ve seçeneksiz `needs-restarting` | Her sürecin `/proc/<pid>/smaps` dosyasını okur. Büyük bellekli süreçlerde (PostgreSQL arka uçları, paylaşımlı bellek) çekirdekte `mmap_lock` alır ve sayfa tablolarını dolaşır; sıçrama ve gecikme üretebilir | **Etkisi bilinmiyor.** `dnf-plugins-core` 4.3.0 kodunda doğrulandı. DB düğümlerinde çalıştırılmamalıdır |
| `needs-restarting -r` | Yalnız RPM veritabanını okur | Hafif; smaps okumaz |
| `etcdctl snapshot save` | etcd veritabanı boyutunda tek seferlik disk yazma | Laboratuvarda 1 MB altı veritabanında 0,06 sn; büyük veritabanında etkisi bilinmiyor |
| `pgbackrest backup` (güncelleme öncesi ek yedek) | Yoğun disk ve ağ IO | Gerekmedikçe çalıştırılmaz; son zamanlanmış yedeğin başarısı yeterlidir |
| `sos report --all-logs` | smaps okuma kaynaklı yavaşlık ve anlık donma yaşandı | Güncelleme kanıtı için kullanılmaz |

## 12. Bilinen sınırlar

- **Yığın güncellemesi için yalnız PgBouncer'ın playbook'u vardır** (`24-pgbouncer-guncelle.yml`). Diğer bileşenler
  için bölüm 7 tablosu ve ADMIN-HANDBOOK 17.2 / 17.4 elle uygulanır. Dışlanan paketlerin güvenlik yamaları (örnek: python3.12 için Important düzeyindeki duyurular)
  bu güncelleme yapılana kadar bekler.
- **Yığın dışlaması yalnız `19-kontrollu-yama.yml` içinde uygulanır** (`yama_yigin_haric`);
  playbook özeti "yığına kalan" paket sayısını yazar. Sunucuda kalıcı bir kilit yoktur: elle çalıştırılan
  dışlamasız `dnf update` bu korumadan yararlanmaz (bölüm 6.1 ve 6.2, neden 7).
- **Eski kütüphaneyi kullanan servislerin taraması varsayılan olarak kapalıdır**
  (`yama_servis_taramasi: false`) ve açılsa bile DB düğümlerinde hiç çalışmaz, çünkü
  `needs-restarting -s` her sürecin smaps dosyasını okur (bölüm 11). DB düğümlerinde yalnız
  `needs-restarting -r` (yeniden başlatma gerekir mi) sonucu raporlanır.
- **Proje kodundaki kalıcı önlem yalnız proje dosyalarını kapsar.** Tuzak denetçisi
  (`tools/ansible-tuzak-denetle.py`) T15 (`needs-restarting` -r'siz) ve T16 (dışlamasız tüm sistem
  dnf) kurallarıyla playbook ve rolleri denetler; sunucuda elle yazılan komutları denetlemez.
- **Depo sunucusu yükü ve düğüm başına süre ölçülmemiştir** (bölüm 10); dalga boyutu bir başlangıç
  önerisidir.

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

<!-- takma-ad-eki: son -->
