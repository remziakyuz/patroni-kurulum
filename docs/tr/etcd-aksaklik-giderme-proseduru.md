# etcd aksaklık giderme prosedürü (güncelleme sırasında)

[English](../en/etcd-aksaklik-giderme-proseduru.md) | **Türkçe**

**Sürüm:** v2.6.0 (2026-12-08) | **Destek:** destek@akyuz.tech

Hazırlayan: Linux Destek Ekibi

## 1. Amaç ve kapsam

Bu belge, Patroni kümesinde güncelleme yapılırken (işletim sistemi yaması, bileşen güncellemesi ya
da Ansible ile yapılandırma değişikliği) etcd servisinde bir aksaklık çıkarsa ne yapılacağını
anlatır: aksaklığın nasıl fark edileceği, hangi senaryo olduğunun nasıl ayırt edileceği ve her
senaryonun nasıl giderileceği.

Kapsam: bu projenin kurduğu 3 üyeli etcd kümesi (etcd 3.7 serisi, her veritabanı düğümünde bir
üye, küme ağı üzerinden, TLS açık, Patroni eşzamanlı çoğunluk kipinde). Güncellemenin kendisi
[patroni-mimari-ve-guncelleme-rehberi.md](patroni-mimari-ve-guncelleme-rehberi.md) ve
`ADMIN-HANDBOOK.md` bölüm 17 içinde anlatılır; bu belge yalnız "etcd'de sorun çıktı" durumunu ele alır.

Örneklerde düğüm adları `patroni01`, `patroni02`, `patroni03`, küme ağı adresleri `10.20.0.54`,
`10.20.0.55`, `10.20.0.56`, küme adı (`patroni_scope`) `pg-cluster` olarak yazılmıştır. etcd üye adı
kurulumda düğümün tam adıdır (örnek: `patroni01.example.com`); komutlarda `/etc/etcd/etcd.conf`
içindeki `name` değeri ve `etcd-members` çıktısındaki ad aynen kullanılır.

> **UYARI:** Bu belgedeki çözüm adımlarının bir bölümü servis durdurur, etcd üyeliğini değiştirir ya da
> veri dizinini kenara alır. Her adımın etkisi bölüm 3'teki tabloda ve ilgili senaryonun başında
> adıyla yazılıdır. Tespit adımları (bölüm 6) salt okunurdur ve hafiftir. Çözüm adımlarını canlı
> sistemde onaysız çalıştırmayın.

**Doğrulama durumu:** Bu belgedeki her komut ve her senaryo 2026-12-08 tarihinde laboratuvar
kümesinde gerçekten uygulanmış, arızalar bilerek üretilmiş ve çözüm adımları baştan sona
çalıştırılmıştır. Ortam: 3 veritabanı düğümü, etcd 3.7.4, Patroni 4.1.5, PostgreSQL 18, `ttl` 20,
`loop_wait` 5, `retry_timeout` 5, eşzamanlı kip `quorum`. Belgedeki süreler bu ortamda, küçük bir
etcd veritabanıyla (1 MB altı) ölçülmüştür; başka ortamda farklı olabilir. Sınanmamış hiçbir
yöntem belgeye alınmamıştır; sınanamayan durumlar bölüm 12'de "bu belgenin dışında" diye sayılır.

## 2. Temel kurallar

Bir etcd kümesi, üyelerinin çoğunluğu çalıştığı sürece hizmet verir. 3 üyeli kümede çoğunluk 2'dir.

| Çalışan üye | etcd durumu | Patroni ve veritabanı (laboratuvar ölçümü) |
|---|---|---|
| 3 / 3 | Sağlıklı | Normal |
| 2 / 3 | Çalışır, yedeği kalmamıştır | Normal, kesinti yok. Bir üye daha giderse yazma durur |
| 1 / 3 ya da 0 / 3 | Çoğunluk yok, etcd yanıt vermez | Lider yaklaşık 12 sn sonra kendini salt okunura düşürür. Yazma durur, okuma sürer. PostgreSQL verisi zarar görmez |

Bu yüzden kurallar şunlardır:

1. **Güncellemeyi durdurun.** etcd'de sorun görülen anda sıradaki düğüme geçilmez. Playbook
   kendiliğinden durmuşsa yeniden başlatılmaz; elle ilerleniyorsa bir sonraki komut verilmez.
2. **Sağlam üyelere dokunmayın.** Bir üye arızalıyken ikinci bir üyede `systemctl restart etcd`,
   paket güncellemesi ya da yeniden başlatma yapılmaz.
3. **Önce tespit, sonra müdahale.** Bölüm 6'daki salt okunur komutlarla hangi senaryo olduğu
   belirlenmeden servis yeniden başlatılmaz, üye çıkarılmaz, dizin taşınmaz.
4. **Veri dizini silinmez, `/var/lib/etcd` dışına kenara alınır.** Dizin `/var/lib/etcd` içinde
   başka adla bırakılırsa etcd her açılışta "found invalid file under data directory" uyarısı yazar;
   bu yüzden `/var/lib/etcd-member.onceki-<tarih>` gibi bir ada taşınır. Silme kararı sorun
   kapandıktan sonra ayrıca verilir.
5. **Üye çıkarılmadan veri dizini boşaltılmaz.** Kümeden çıkarılmamış bir üye boş dizinle
   başlatılırsa etcd çöker (`tocommit(...) is out of range [lastIndex(0)]`) ve yeniden başlatma
   döngüsüne girer. Doğru sıra bölüm 7.5'tedir.
6. **Başarısız her başlatma denemesinden sonra temizlik yapılır.** Deneme, yarım bir `member` dizini
   bırakabilir ve servis birimi başlatma sınırına takılabilir. Yeniden denemeden önce
   `systemctl reset-failed etcd` çalıştırılır ve yarım dizin kenara alınır.
7. **Liderde Patroni yeniden başlatılmaz.** etcd sorunu Patroni yeniden başlatılarak çözülmez.
   etcd geri geldiğinde Patroni kendiliğinden toparlanır (ölçüm: 1 sn içinde).
8. **Kanıt gecikmeden alınır.** Müdahaleden önce `journalctl -u etcd` çıktısı bir dosyaya
   kaydedilir (bölüm 10).

## 3. Yük ya da kesinti üretebilecek komutlar

Bu belgede geçen ve sistemi etkileyebilecek her komut aşağıdadır. Ölçümler bölüm 1'deki
laboratuvar ortamına aittir; büyük etcd veritabanında ya da yavaş diskte süreler uzar.

| Komut | Etki | Laboratuvar ölçümü |
|---|---|---|
| `systemctl restart etcd` (tek üye) | O üye kümeden düşer ve döner. Raft lideriyse yeni lider seçilir | Üye 1,2 ile 3,9 sn'de sağlıklı. Patroni lideri kilidi korudu, yazma kesilmedi |
| `systemctl stop etcd` (ikinci üye) | Çoğunluk kaybolur, yazma durur | Lider 12 sn sonra salt okunura düştü |
| `etcdctl member remove`, `member add` | etcd üyeliğini kalıcı olarak değiştirir. Yanlış kimlik sağlam üyeyi çıkarır | 3 üyeli kümede bir üyenin çıkarılıp eklenmesi 1 sn altında, kesinti yok |
| `etcdctl member add` (tek üyeli kümeye, `--learner` olmadan) | Küme 2 üyeli sayılır, yeni üye başlayana kadar çoğunluk kalmaz, yazma durur | Görüldü. Bu yüzden bölüm 7.6'da `--learner` kullanılır |
| `mv /var/lib/etcd/member ...` | O üyenin etcd verisi devreden çıkar. Aynı dosya sisteminde yeniden adlandırmadır | IO üretmez |
| `etcdctl defrag` | Defrag süresince o üye istekleri bekletir | Küçük veritabanında üye başına 0,06 sn; raft liderinde de yazma kesintisi görülmedi. Büyük veritabanında etkisi bilinmiyor |
| `etcdctl compact` | Eski revizyonları geri alınamaz biçimde siler | 0,04 sn |
| `etcdctl snapshot save` | etcd veritabanı boyutunda tek seferlik disk okuma ve yazma | 0,06 sn (1 MB altı veritabanı). Büyük veritabanında etkisi bilinmiyor |
| `etcdutl snapshot restore` | Boş veri dizinine anlık görüntüyü yazar | 1 sn altında |
| `force-new-cluster: true` (etcd.conf) | Tek üyeden yeni küme kurar, öbür üyelerin üyeliğini siler | Tek üyeli küme 6 sn'de hazır |
| `systemctl stop patroni` | O düğümde PostgreSQL durur (okuma dahil) | Yalnız bölüm 7.7 ve 7.8'de, yazma zaten kesikken |
| `dnf downgrade etcd`, `dnf history undo` | Paket değişir; depo üst verisi indirme, CPU ve disk IO | 10 sn. Paket servisi yeniden başlatmaz |
| `ansible-playbook playbooks/01-patroni.yml --tags etcd` | Yapılandırma değişirse üyeleri sırayla yeniden başlatır | Üyeler 5 sn arayla; kesinti yok. Bir üye sağlıksızsa hiçbir şey değiştirmeden durur |
| `nmcli device connect <arayüz>` | Küme ağı arayüzünü açar | Üye 1 sn'de sağlıklı |
| `tools/olay-kanit-topla.sh` | Her düğümde günlük okuma, kopyalama ve sıkıştırma (disk okuma, CPU) | Son 1 saat için 3 düğümde toplam 22 sn. Geniş aralıkta etkisi bilinmiyor |
| `playbooks/18-etcd-geri-yukleme-tatbikati.yml` | Bir düğümde anlık görüntü alır, geçici dizine geri yükler | 7 sn. Çalışan kümeye dokunmaz |
| `journalctl -u etcd --since ...` | Günlük dosyalarını okur | Dar aralık verin (örnek: son 2 saat). Geniş aralıkta etkisi bilinmiyor |
| `sos report --all-logs` | Her sürecin `/proc/<pid>/smaps` dosyasını okur; büyük bellekli PostgreSQL süreçlerinde çekirdekte `mmap_lock` alır. Yavaşlık ve anlık donma yaşandı | Kullanılmaz |

Bu belgede `du`, `find` ile geniş dizin taraması, `/proc/<pid>/smaps` okuyan araç ve
`needs-restarting -s` kullanılmaz.

## 4. Güncellemede etcd'ye dokunan anlar

| Güncelleme işi | etcd'ye etkisi | Aksaklık belirtisi |
|---|---|---|
| `19-kontrollu-yama.yml` (işletim sistemi yaması) | Veritabanı düğümü yeniden başlarken o düğümdeki etcd üyesi kapanır ve açılır. `etcd` paketi dışlandığı için sürüm değişmez | "Son kapı" görevi 40 deneme (yaklaşık 7 dakika) sonunda başarısız olur |
| etcd paket güncellemesi (aynı seri içinde) | Paket değişir ama **servis yeniden başlamaz**: üye, silinmiş eski çalıştırılabilir dosyayla çalışmayı sürdürür. Yeni dosya ancak `systemctl restart etcd` ile devreye girer | `rpm -q etcd` yeni sürümü, `etcd-status` VERSION sütunu eski sürümü gösterir |
| Patroni grup güncellemesi | etcd servisine dokunmaz | etcd 3 / 3, Patroni günlüğünde `waiting on etcd` (bölüm 7.8) |
| Ansible çalıştırması (`01-patroni.yml`, `patroni-infra-kur.yml`) | `/etc/etcd/etcd.conf` ya da servis birimi değişirse `restart etcd` işleyicisi üyeleri sırayla yeniden başlatır | Sağlık kapısı görevi başarısız olur ya da işleyici `RESTARTED_UNHEALTHY` / `DURDU` yazar |

**Paket davranışı (sınandı):** 3.7.4 kuruluyken paket 3.7.3'e indirildi; servis yeniden başlamadı,
süreç `/usr/bin/etcd (deleted)` ile çalışmayı sürdürdü. Yeniden başlatılınca üye 3.7.3 ile kümeye
katıldı; 3.7.3 ve 3.7.4 üyeler birlikte sağlıklı çalıştı. Bu yüzden etcd güncellemesi her üyede iki
adımdır: paketi güncelle, sonra `systemctl restart etcd`, sonra `etcd-health` 3 / 3.

**Ansible çalıştırmasındaki korumalar (sınandı):** etcd rolü, çalışan bir üyede dosya değiştirmeden önce
tüm uç noktaların sağlıklı olduğunu denetler; değilse hiçbir şey değiştirmeden durur. İşleyici de her
üyeyi yeniden başlatmadan önce aynı denetimi yapar: bir üye sağlıksız dönerse sıradaki üyeler
yeniden başlatılmaz (`DURDU: kumede sagliksiz uc nokta var; bu uye yeniden baslatilmadi`). Yarıda
kalan yeniden başlatma `/run/etcd-yeniden-baslatma-bekliyor` dosyasıyla işaretlenir; sorun
giderildikten sonraki çalıştırma kalan üyeleri tamamlar. Kapı yalnız bilerek kapatılır:
`-e etcd_saglik_kapisi=false`.

Seri değişimi (örnek: 3.7'den 3.8'e) bu belgenin kapsamı dışındadır (`ADMIN-HANDBOOK.md` bölüm 8.7).

## 5. etcd aksaklığının Patroni'ye yansıması (ölçümler)

Patroni üç etcd uç noktasına birden bağlanır. Yerel etcd üyesinin durması o düğümdeki Patroni'yi
durdurmaz; Patroni öbür iki üyeden devam eder.

| etcd durumu | Patroni günlüğü ve `pt-list` | Veritabanı hizmeti |
|---|---|---|
| Tek üye durdu ya da yeniden başladı | `Request to server ... failed`, ardından `Selected new etcd server`. `pt-list` değişmez | Kesinti yok |
| Raft lideri olan üye yeniden başladı | Aynı iletiler | Kesinti yok, lider değişmedi |
| Bir üyenin küme ağı kesildi (servis çalışıyor) | O düğümde `EtcdConnectionFailed('No more machines in the cluster')` | Küme etkilenmez. O düğümdeki replikada okuma sürer |
| Çoğunluk yok | Liderde `demoting self because DCS is not accessible and I was a leader`. `pt-list`: `Etcd3Error: Etcd is not responding properly` | Çoğunluk gittikten 12 sn sonra yazma durdu. Liderde 1,6 sn okuma da kesildi (PostgreSQL replika olarak yeniden açıldı), sonra okuma sürdü. Replikalarda okuma hiç kesilmedi |
| Çoğunluk geri geldi | `promoted self to leader because I had the session lock` | Yazma 1 sn içinde geri geldi. Aynı düğüm lider kaldı, zaman çizgisi bir arttı |
| NOSPACE alarmı (etcd yazmaya kapalı) | Her döngüde `ERROR: <ResourceExhausted error: 'etcdserver: mvcc: database space exceeded', code: 8>` | **Mevcut lider yazmayı sürdürür** (2 dakika gözlendi). Ancak switchover reddedilir (`failed to write failover key into DCS`) ve lider düşerse **yeni lider seçilemez** (45 sn boyunca seçilemedi) |

`failsafe_mode` bu projede kapalıdır: çoğunluk kaybında liderin kendini salt okunura düşürmesi
bilinçli davranıştır (`ADMIN-HANDBOOK.md` bölüm 7).

## 6. Tespit

Bu bölümdeki komutların tamamı salt okunurdur ve hafiftir. Veritabanı düğümünde, etkileşimli
oturumda (takma adlar yüklü) çalıştırılır.

### 6.1 Playbook'un kendi işaretleri

| İşaret | Anlamı |
|---|---|
| `Ön kapı: küme sağlıklı (...)` görevi başarısız olur | Düğüme dokunulmadan önce küme sağlıksız. O düğümde henüz hiçbir şey değişmedi |
| `Son kapı: üye streaming + ... + etcd tam` görevi başarısız olur | Düğüm işlendi ama küme toparlanmadı. Sorun büyük olasılıkla az önce işlenen düğümdedir |
| `etcd - sağlık kapısı (çalışan üyede tüm uç noktalar sağlıklı olmalı)` görevi başarısız olur | Bir üye sağlıksız; rol hiçbir dosyayı değiştirmedi |
| `restart etcd` işleyicisinde `RESTARTED_UNHEALTHY: 60s içinde sağlıklı olmadı` | O üye yeniden başladı ama sağlıklı olmadı |
| `restart etcd` işleyicisinde `DURDU: kumede sagliksiz uc nokta var; bu uye yeniden baslatilmadi` | Önceki üye sağlıksız döndüğü için bu üyeye dokunulmadı |

### 6.2 İlk bakış (5 dakika)

```bash
# 1. Üyelerin sağlığı: her uç nokta için bir satır (HEALTH sütunu)
etcd-health

# 2. Üye durumu: VERSION, DB SIZE, QUOTA, IS LEADER, RAFT INDEX ve ERRORS sütunları
etcd-status

# 3. Üye listesi: ID, STATUS, NAME, PEER ADDRS, IS LEARNER sütunları
etcd-members

# 4. Alarm var mı (boş çıktı: alarm yok)
etcdctl --endpoints="$ETCD_ENDPOINTS" alarm list

# 5. Patroni kümeyi nasıl görüyor
pt-list

# 6. Sorunlu düğümde servis ve son günlük satırları
systemctl status etcd --no-pager
journalctl -u etcd -n 100 --no-pager
journalctl -u patroni -n 50 --no-pager
```

etcd günlüğü JSON biçimindedir ve varsayılan düzey `warn` olduğu için normalde çok az satır
yazar. Hata nedeni satırın `"level"`, `"msg"` ve `"error"` alanlarından okunur:

```bash
journalctl -u etcd --since "30 minutes ago" --no-pager | grep -E '"level":"(error|fatal|panic)"'
```

Servis her kapanışta `"level":"error"` düzeyinde `http: Server closed` ve
`use of closed network connection` satırları yazar; bunlar olağandır, arıza değildir.

Komutlar yanıt vermeden bekliyorsa uç noktaları tek tek sorgulayın:

```bash
for ep in https://10.20.0.54:2379 https://10.20.0.55:2379 https://10.20.0.56:2379; do
  etcdctl --endpoints="$ep" --dial-timeout=3s --command-timeout=5s endpoint status --write-out=table
done
```

Takma adlar yalnız etkileşimli oturumda yüklenir. Betikte ya da `ssh düğüm komut` biçiminde
sertifika bayrakları açıkça verilir:

```bash
etcdctl --endpoints=https://10.20.0.54:2379,https://10.20.0.55:2379,https://10.20.0.56:2379 \
  --cacert /etc/etcd/tls/ca.crt --cert /etc/etcd/tls/server.crt --key /etc/etcd/tls/server.key \
  endpoint health --write-out=table
```

Etkileşimli oturumda `ETCDCTL_CACERT`, `ETCDCTL_CERT`, `ETCDCTL_KEY` değişkenleri zaten tanımlıdır.
Aynı oturumda bayraklar da verilirse etcdctl "conflicting environment variable is shadowed by
corresponding command-line flag" hatasıyla durur. Bu hata etcd arızası değildir: bayrakları kaldırın.

### 6.3 Çıktı nasıl okunur (görülen gerçek çıktılar)

| Görülen | Anlamı | Bölüm |
|---|---|---|
| `etcd-health`: bir uç nokta `connection refused` ya da `unhealthy`, öbür ikisi `healthy` | Tek üye sorunu | 7.1 ile 7.5 arası |
| `etcd-health`: üç uç nokta da `unhealthy: failed to commit proposal: context deadline exceeded`; tek uç nokta `endpoint status` ERRORS sütununda `etcdserver: no leader`; `member list` ve `alarm list` `context deadline exceeded` | Çoğunluk kaybı | 7.6 |
| `etcd-health`: üç uç nokta da `unhealthy: failed to commit proposal: Active Alarm(s): NOSPACE`; `alarm list`: `memberID:... alarm:NOSPACE` | etcd yazmaya kapalı | 7.4 |
| `etcd-status` VERSION sütunu `rpm -q etcd` ile farklı | Paket güncellendi, servis yeniden başlatılmadı | 7.2 |
| Bir düğümde servis `active`, ama o düğümün uç noktası `connection refused`; `ss -ltnp` yalnız `127.0.0.1:2379` gösteriyor | Servis birimi ek dosyası (`override.conf`) devrede değil | 7.1 |
| Bir düğümde servis `active`, yerel `endpoint status` ERRORS `etcdserver: no leader`, öbür iki üye sağlıklı | O düğümün küme ağı kesik | 7.3 |
| etcd 3 / 3 sağlıklı, bir düğümde Patroni `waiting on etcd` yazıyor, `pt-list` o üyeyi `stopped` gösteriyor | Sorun Patroni tarafında | 7.8 |

### 6.4 Karar akışı

```
                 ┌──────────────────────────────┐
                 │ Güncellemeyi durdur          │
                 │ etcd-health, etcd-status,    │
                 │ alarm list, pt-list          │
                 └──────────────┬───────────────┘
                                ▼
                 ┌──────────────────────────────┐   evet   ┌───────────────────────┐
                 │ NOSPACE alarmı var mı?       ├─────────►│ 7.4 yazmaya kapalı    │
                 └──────────────┬───────────────┘          └───────────────────────┘
                                │ hayır
                                ▼
                 ┌──────────────────────────────┐
                 │ Kaç üye sağlıklı?            │
                 └───┬───────────┬──────────┬───┘
                 3/3 │       2/3 │          │ 1/3 ya da 0/3
                     ▼           ▼          ▼
     ┌───────────────────┐ ┌──────────────────────┐ ┌──────────────────────────┐
     │ Patroni etcd'yi   │ │ Sorunlu üyede servis │ │ 7.6 çoğunluk kaybı       │
     │ görüyor mu?       │ │ çalışıyor mu?        │ │ önce üyeleri geri getir  │
     └───┬───────────┬───┘ └───┬──────────────┬───┘ └────────────┬─────────────┘
    evet │     hayır │   hayır │         evet │                  │ gelmiyor
         ▼           ▼         ▼              ▼                  ▼
   ┌──────────┐ ┌─────────┐ ┌──────────────┐ ┌────────────┐ ┌──────────────────┐
   │ 8 çıkış  │ │ 7.8     │ │ 7.1 başlamı- │ │ 7.1 ek     │ │ 7.6 tek üyeden,  │
   │ kapısı   │ │ Patroni │ │ yor (neden   │ │ dosya ya   │ │ 7.7 anlık        │
   │          │ │ tarafı  │ │ tablosu),    │ │ da 7.3 ağ  │ │ görüntüden ya da │
   │          │ │         │ │ 7.2, 7.5     │ │ kesik      │ │ boş kümeden      │
   └──────────┘ └─────────┘ └──────────────┘ └────────────┘ └──────────────────┘
```

## 7. Senaryolar ve çözümleri

Her senaryodan sonra bölüm 8'deki çıkış kapısı uygulanır. Kapı geçilmeden güncellemeye dönülmez.

### 7.1 Tek üyede etcd servisi başlamıyor ya da yanlış başlıyor

**Belirti:** Bir düğümün uç noktası sağlıksız, öbür iki üye sağlıklı. Veritabanı hizmeti çalışıyor.

**Önce:** Küme çalışıyor, acele gerekmez. Öbür iki düğüme dokunulmaz. Neden, sorunlu düğümün
günlüğünden okunur:

```bash
systemctl is-active etcd
journalctl -u etcd -b --no-pager | grep -E '"level":"(error|fatal|panic)"' | tail -n 10
systemctl cat etcd --no-pager | grep ExecStart
ss -ltnp | grep etcd
```

Aşağıdaki nedenlerin her biri laboratuvarda bilerek üretilmiş, günlük iletisi oradan alınmış ve
çözüm uygulanmıştır:

| Günlükte ya da sistemde görülen | Neden | Çözüm |
|---|---|---|
| `"msg":"failed to verify flags","error":"error converting YAML to JSON: yaml: line N: ..."` | `/etc/etcd/etcd.conf` bozuk | Dosya düzeltilir ya da rolle yeniden yazılır (aşağıdaki komut) |
| Servis `active`, ama yalnız `127.0.0.1:2379` ve `127.0.0.1:2380` dinliyor; `/var/lib/etcd/default.etcd` dizini oluşmuş; `systemctl cat etcd` çıktısında `--config-file` yok | Servis birimi ek dosyası `/etc/systemd/system/etcd.service.d/override.conf` yok ya da devrede değil. etcd, yapılandırma dosyasını okumadan ayrı, boş, tek üyeli bir küme olarak açılmıştır | O düğümde `systemctl stop etcd`; sonra rol yalnız o düğüm için çalıştırılır (aşağıdaki komut): ek dosyayı geri yazar ve servisi başlatır. Ardından `/var/lib/etcd/default.etcd` dizini `/var/lib/etcd` dışına kenara alınır. Servis durdurulmadan çalıştırılırsa rol sağlık kapısında durur |
| `"msg":"creating peer listener failed","error":"open /etc/etcd/tls/server.key: permission denied"` | Anahtar dosyası izni bozuk | Doğru izinler: `server.key` `0640 root:etcd`, `server.crt` ve `ca.crt` `0644 root:etcd`. `chmod 640 /etc/etcd/tls/server.key; chown root:etcd /etc/etcd/tls/server.key` |
| `"msg":"bootstrap failed","error":"cannot access member directory: open /var/lib/etcd/member/.touch: permission denied"` | Veri dizini sahipliği bozuk | `chown -R etcd:etcd /var/lib/etcd/member` (etcd verisi küçüktür) |
| `"msg":"creating peer listener failed","error":"listen tcp <adres>:2380: bind: address already in use"` | Port başka bir süreçte | `ss -ltnp` ile süreç bulunur ve durdurulur |
| `panic: tocommit(N) is out of range [lastIndex(0)]. Was the raft log corrupted, truncated, or lost?` ve yeniden başlatma döngüsü | Üye kümeden çıkarılmadan veri dizini boşaltılmış ya da veri kaybolmuş | Bölüm 7.5 |
| `"msg":"listener failed","error":"server is stopping"`, `/etc/etcd/etcd.conf` içinde `initial-cluster-state: new` ve veri dizini boş | Boş dizinli üye yeni küme kurmaya çalışıyor | Değer `existing` yapılır, sonra bölüm 7.5 |

`initial-cluster-state: new` değeri veri dizini yerindeyken sorun çıkarmaz (etcd yok sayar, üye
olağan biçimde başlar); yalnız veri dizini boşken zararlıdır.

Yapılandırma dosyasını ya da ek dosyayı rolle geri yazmak (yalnız o düğümde):

```bash
# Önce ne değişeceğine bakın (hiçbir şey değiştirmez)
ansible-playbook playbooks/01-patroni.yml --tags etcd --limit '<düğüm>,localhost' --check --diff

# Uygula: yalnız bu düğümdeki üye yeniden başlar
ansible-playbook playbooks/01-patroni.yml --tags etcd --limit '<düğüm>,localhost'
```

Neden giderildikten sonra:

```bash
systemctl reset-failed etcd
systemctl start etcd
etcd-health
```

> **UYARI:** `systemctl start etcd` - neden giderilmeden art arda denenirse servis birimi başlatma
> sınırına takılır (sonraki denemeler anında düşer) ve boş veri dizininde yarım bir `member` dizini
> kalabilir. Sağlam üyelerde `systemctl restart etcd` çalıştırılmaz. `ansible-playbook ... --tags etcd`
> - dosya değişirse o üyeyi yeniden başlatır. Canlı sistemde onaysız çalıştırmayın.

### 7.2 etcd paket güncellemesinden sonra sürüm sorunu

**Belirti:** Üyeler farklı sürüm gösteriyor ya da güncellenen üye beklenen sürümle çalışmıyor.

**Denetim:**

```bash
# Kurulu paket (her düğümde)
rpm -q etcd

# Çalışan sürüm: VERSION sütunu her üyenin o an çalışan dosyasının sürümünü gösterir
etcd-status

# Süreç eski (silinmiş) çalıştırılabilir dosyayla mı çalışıyor
ls -l /proc/$(systemctl show etcd -p MainPID --value)/exe
```

| Durum | Anlamı | Çözüm |
|---|---|---|
| `rpm -q` yeni sürümü, `etcd-status` eski sürümü gösteriyor; `exe` satırı `(deleted)` ile bitiyor | Paket güncellendi, servis yeniden başlatılmadı. Bu paketle beklenen durumdur | O üyede `systemctl restart etcd`, ardından `etcd-health` 3 / 3. Aynı anda tek üye |
| Üyeler aynı seri içinde farklı sürümde ve hepsi sağlıklı | Güncelleme yarıda. Karışık sürüm (3.7.3 ile 3.7.4) sağlıklı çalışır | Güncellemeye kalınan üyeden devam edilir ya da güncellenen üye geri alınır |

Geri alma (aynı seri içinde; laboratuvarda 3.7.4 ile 3.7.3 arasında iki yönde sınandı):

```bash
# etcd paketini değiştiren dnf işlemlerini listele
dnf history list etcd

# Son işlem etcd güncellemesiyse onu geri al
dnf history undo last

# Paket servisi yeniden başlatmaz: elle yeniden başlat ve doğrula
systemctl restart etcd
rpm -q etcd
etcd-status
```

> **UYARI:** `dnf history undo` - paketi değiştirir, depo üst verisi indirir (ağ), RPM işlemi
> sırasında CPU ve disk IO üretir (laboratuvarda 10 sn). `systemctl restart etcd` - o üye 1 ile 4 sn
> kümeden düşer. Yalnız sorunlu üyede, aynı anda tek üyede çalıştırılır. Eski sürüm depoda yoksa
> işlem başarısız olur. Canlı sistemde onaysız çalıştırmayın.

### 7.3 Üye çalışıyor ama kümeye ulaşamıyor (küme ağı kesik)

**Belirti:** Servis `active`. O düğümde yerel sorgu ERRORS sütununda `etcdserver: no leader`
gösteriyor; öbür iki üye sağlıklı. O düğümün etcd günlüğünde `prober detected unhealthy status` ve
`waiting for ReadIndex response took too long`; Patroni günlüğünde
`EtcdConnectionFailed('No more machines in the cluster')`.

**Denetim:**

```bash
# Küme ağı arayüzünde adres var mı
ip -4 -br addr

# Yerel üye ne görüyor
etcdctl --endpoints=https://127.0.0.1:2379 --command-timeout=3s endpoint status --write-out=table

# Eş üyelere ulaşılıyor mu
ping -c 3 10.20.0.54
```

**Çözüm (sınandı):** Küme ağı arayüzü kapalıysa açılır:

```bash
nmcli device status
nmcli device connect <küme ağı arayüzü>
etcd-health
```

Arayüz açıldıktan 1 sn sonra üye sağlıklı duruma döndü; etcd ya da Patroni yeniden başlatılmadı.
Arayüz açıldığı halde eşlere ulaşılamıyorsa sorun ağ katmanındadır ve bu belgenin dışındadır
(bölüm 12); öbür iki üye sağlıklı kaldıkça küme çalışır, o düğüme başka müdahale yapılmaz.

### 7.4 etcd yazmaya kapalı (NOSPACE alarmı)

**Belirti:** `alarm list` çıktısında `alarm:NOSPACE`. `etcd-health` üç uç noktada
`Active Alarm(s): NOSPACE`. etcd günlüğünde `message exceeded backend quota; raising alarm`.
Patroni günlüğünde her döngüde `etcdserver: mvcc: database space exceeded`.

**Etki (ölçüldü):** Mevcut lider çalışmayı ve yazmayı sürdürür. Ancak etcd'ye hiçbir şey
yazılamadığı için switchover yapılamaz ve lider herhangi bir nedenle düşerse yeni lider seçilemez.
Alarm sürerken güncellemeye devam edilmez, hiçbir düğüm yeniden başlatılmaz.

**Neden:** etcd veritabanı kota sınırına (varsayılan 2 GB) ulaşmıştır. Normalde saatlik otomatik
sıkıştırma ve haftalık defrag bunu önler.

**Çözüm (sınandı; 32 MB dolu veritabanında toplam 0,5 sn sürdü, 32 MB 1 MB'a indi):**

```bash
# 1. Güncel revizyonu al
REV=$(etcdctl --endpoints=https://10.20.0.54:2379 endpoint status --write-out=json \
  | python3 -c "import sys,json; print(json.load(sys.stdin)[0]['Status']['header']['revision'])")
echo "$REV"

# 2. Eski revizyonları sıkıştır
etcdctl --endpoints="$ETCD_ENDPOINTS" compact "$REV"

# 3. Raft liderini öğren (IS LEADER sütunu true olan üye en sona bırakılır)
etcd-status

# 4. Üyeleri tek tek defrag et: önce lider olmayan iki üye, en son lider
etcdctl --endpoints=https://10.20.0.55:2379 defrag --command-timeout=60s
etcdctl --endpoints=https://10.20.0.56:2379 defrag --command-timeout=60s
etcdctl --endpoints=https://10.20.0.54:2379 defrag --command-timeout=60s

# 5. Alarmı kaldır ve doğrula (alarm list boş çıktı vermeli)
etcdctl --endpoints="$ETCD_ENDPOINTS" alarm disarm
etcdctl --endpoints="$ETCD_ENDPOINTS" alarm list

# 6. Boyut düştü mü, üyeler sağlıklı mı
etcd-status
etcd-health
```

> **UYARI:** `etcdctl defrag` - defrag süresince o üye istekleri bekletir. Laboratuvarda 32 MB
> veritabanında üye başına 0,05 sn sürdü; 2 GB'a ulaşmış bir veritabanında süresi ve etkisi
> bilinmiyor. `etcdctl compact` eski revizyonları geri alınamaz biçimde siler. `--cluster` bayrağıyla
> tüm üyelerde aynı anda defrag yapılmaz. Canlı sistemde onaysız çalıştırmayın.

Alarm kalktıktan sonra Patroni kendiliğinden toparlanır; lider yoksa yaklaşık 12 sn içinde yeni
lider seçilir. `systemctl is-active etcd-defrag.timer` ile haftalık zamanlayıcının etkin olduğu
denetlenir.

### 7.5 Tek üyenin verisi kayıp ya da bozuk (üyeyi yeniden kurma)

**Ne zaman:** Bölüm 7.1'de üye geri getirilemedi ya da günlükte `tocommit(...) is out of range`
çöküşü var; öbür iki üye sağlıklı.

**İlke:** Bozuk üye kümeden çıkarılır, veri dizini kenara alınır, üye yeniden eklenir ve boş dizinle
başlatılır. Veriyi öbür iki üyeden kendiliğinden alır. Laboratuvarda işlemin tamamı 1 sn altında
sürdü; veritabanı hizmetinde kesinti olmadı.

> **UYARI:** `etcdctl member remove` - üyeliği kalıcı olarak değiştirir; yanlış kimlik verilirse
> sağlam üye çıkarılır ve küme çoğunluğu kaybeder (yazma durur). `systemctl stop etcd` - üye durur.
> `mv /var/lib/etcd/member ...` - o düğümdeki etcd verisi devreden çıkar. Adımlar yalnız bozuk üyenin
> düğümünde ve yalnız öbür iki üye sağlıklıyken uygulanır. Canlı sistemde onaysız çalıştırmayın.

```bash
# --- Sağlam bir düğümde (örnek: patroni01) ---

# 1. Öbür iki üye sağlıklı mı (iki satır da "is healthy" olmalı)
etcdctl --endpoints=https://10.20.0.54:2379,https://10.20.0.55:2379 endpoint health

# 2. Bozuk üyenin kimliğini ve adını oku (ID ve NAME sütunları)
etcd-members

# --- Bozuk üyenin düğümünde (patroni03) ---

# 3. Kanıt için günlüğü kaydet, servisi durdur
journalctl -u etcd --since "2 hours ago" --no-pager > /root/etcd-$(hostname -s)-$(date +%Y%m%d-%H%M).log
systemctl stop etcd
systemctl reset-failed etcd

# --- Sağlam düğümde ---

# 4. Kimliği bir kez daha oku, sonra üyeyi çıkar
etcd-members
etcdctl --endpoints=https://10.20.0.54:2379,https://10.20.0.55:2379 member remove <ID>

# --- Bozuk üyenin düğümünde ---

# 5. Veri dizinini /var/lib/etcd dışına kenara al (silme yok; yeniden adlandırma)
mv /var/lib/etcd/member /var/lib/etcd-member.onceki-$(date +%Y%m%d-%H%M)
ls -A /var/lib/etcd

# 6. Yapılandırma mevcut kümeye katılacak biçimde mi (existing olmalı)
grep '^initial-cluster-state' /etc/etcd/etcd.conf

# --- Sağlam düğümde ---

# 7. Üyeyi aynı ad ve eş adresiyle yeniden ekle (ad: o düğümün etcd.conf dosyasındaki name değeri)
etcdctl --endpoints=https://10.20.0.54:2379,https://10.20.0.55:2379 \
  member add patroni03.example.com --peer-urls=https://10.20.0.56:2380

# --- Bozuk üyenin düğümünde ---

# 8. Servisi başlat
systemctl start etcd

# --- Herhangi bir düğümde ---

# 9. Üç üye de sağlıklı ve başlamış (STATUS started) görünmeli; üye yeni bir ID almıştır
etcd-health
etcd-members
```

Adım 5'te `ls -A` çıktısı boş olmalıdır. Adım 6'da değer `new` ise elle `existing` yapılır.

### 7.6 Çoğunluk kaybı (iki ya da üç üye çalışmıyor)

**Belirti:** `etcd-health` üç uç noktada `context deadline exceeded`. Çalışan üyede tek uç nokta
sorgusu `etcdserver: no leader` gösteriyor. `pt-list` `Etcd is not responding properly` hatası
veriyor. Yazma durmuş, okuma sürüyor.

**Adım 1 - Üyeleri olduğu gibi geri getirin.** Güncelleme sırasında çoğunluk kaybının en olası
nedeni iki üyenin aynı anda kapalı olmasıdır. Veri dizinleri yerindeyse servisleri başlatmak yeterlidir:

```bash
# Her düğümde: servis ve veri dizini durumu
systemctl is-active etcd
ls -ld /var/lib/etcd/member

# Durmuş üyelerde
systemctl reset-failed etcd
systemctl start etcd

# İki üye çalışmaya başlayınca çoğunluk oluşur
etcd-health
pt-list
```

Laboratuvarda iki üye başlatıldıktan 1 sn sonra yazma geri geldi; Patroni'ye dokunulmadı.

**Adım 2 - Başlamayan üyelerin nedenini giderin.** Her biri için bölüm 7.1 tablosu uygulanır. Bu
aşamada hiçbir veri dizini kenara alınmaz.

**Adım 3 - Yalnız bir üyenin verisi sağlam kaldıysa: tek üyeden kurtarma.**

Öbür iki üyenin verisi gerçekten kayıpsa uygulanır. Sağlam üyenin verisiyle tek üyeli bir küme
kurulur (Patroni bu anda yazmaya döner), sonra öbür iki üye sıfırdan eklenir. Laboratuvar ölçümü:
tek üyeli küme 6 sn'de hazır oldu, yazma 1 sn sonra geri geldi, üye eklemeleri sırasında yeni
kesinti olmadı.

> **UYARI:** `force-new-cluster: true` - sağlam üyenin verisiyle tek üyeli yeni bir küme kurar ve öbür
> üyelerin üyeliğini siler; yanlış (verisi eski) üyede uygulanırsa Patroni'nin son durumu kaybolur.
> Bu seçenek **yapılandırma dosyasına** yazılır: `etcd --config-file ... --force-new-cluster` biçiminde
> komut satırından verilirse etcd onu yok sayar ve eşlerini beklemeye devam eder (laboratuvarda
> görüldü). `etcdctl member add` tek üyeli kümede `--learner` olmadan verilirse yeni üye başlayana
> kadar çoğunluk kalmaz ve yazma yeniden durur. Canlı sistemde onaysız çalıştırmayın.

```bash
# --- Verisi sağlam olan düğümde (örnek: patroni01) ---

# 1. Servisi durdur, veri dizininin bir kopyasını al (etcd verisi küçüktür)
systemctl stop etcd
systemctl reset-failed etcd
cp -a /var/lib/etcd/member /var/lib/etcd-member.kopya-$(date +%Y%m%d-%H%M)

# 2. Seçeneği yapılandırma dosyasına ekle ve servisi başlat
echo 'force-new-cluster: true' >> /etc/etcd/etcd.conf
systemctl start etcd

# 3. Üye listesi tek üye göstermeli
etcdctl --endpoints=https://10.20.0.54:2379 member list --write-out=table

# 4. Seçeneği dosyadan kaldır ve servisi yeniden başlat (seçenek dosyada kalmamalı)
sed -i '/^force-new-cluster: true$/d' /etc/etcd/etcd.conf
systemctl restart etcd
etcdctl --endpoints=https://10.20.0.54:2379 endpoint health
pt-list

# --- İkinci üyeyi öğrenci (learner) olarak ekle: çoğunluğu etkilemez ---

# 5. Sağlam düğümde: üyeyi ekle. Çıktıdaki ETCD_INITIAL_CLUSTER satırını not et
etcdctl --endpoints=https://10.20.0.54:2379 member add patroni02.example.com \
  --peer-urls=https://10.20.0.55:2380 --learner

# 6. İkinci düğümde (patroni02): eski veriyi kenara al, üye listesini geçici olarak daralt, başlat.
#    Katılan üyenin initial-cluster listesi kümenin o anki üyeleriyle aynı olmalıdır;
#    üç üyeli listeyle etcd "member count is unequal" hatasıyla başlamaz.
systemctl stop etcd; systemctl reset-failed etcd
[ -d /var/lib/etcd/member ] && mv /var/lib/etcd/member /var/lib/etcd-member.onceki-$(date +%Y%m%d-%H%M)
cp -a /etc/etcd/etcd.conf /root/etcd.conf.asil
sed -i 's|^initial-cluster: .*|initial-cluster: patroni01.example.com=https://10.20.0.54:2380,patroni02.example.com=https://10.20.0.55:2380|' /etc/etcd/etcd.conf
systemctl start etcd

# 7. İkinci düğümde: yapılandırma dosyasını asıl haline getir (yeniden başlatma gerekmez)
cp -a /root/etcd.conf.asil /etc/etcd/etcd.conf
rm -f /root/etcd.conf.asil

# 8. Sağlam düğümde: öğrenci üyeyi tam üyeliğe terfi ettir (ID: member list çıktısından)
etcdctl --endpoints=https://10.20.0.54:2379 member list --write-out=table
etcdctl --endpoints=https://10.20.0.54:2379 member promote <ID>

# --- Üçüncü üyeyi ekle (küme iki üyeli olduğu için olağan ekleme yeterlidir) ---

# 9. Sağlam düğümde
etcdctl --endpoints=https://10.20.0.54:2379 member add patroni03.example.com \
  --peer-urls=https://10.20.0.56:2380

# 10. Üçüncü düğümde (patroni03): eski veriyi kenara al ve başlat (yapılandırma değişmez)
systemctl stop etcd; systemctl reset-failed etcd
[ -d /var/lib/etcd/member ] && mv /var/lib/etcd/member /var/lib/etcd-member.onceki-$(date +%Y%m%d-%H%M)
systemctl start etcd

# 11. Doğrula: üç üye started, IS LEARNER false, üç uç nokta sağlıklı
etcd-members
etcd-health
pt-list
```

Adım 6'da ikinci üyenin başlaması laboratuvarda 10 sn sürdü. Adım 9'da `re-configuration failed due
to not enough started members` hatası çıkarsa önceki üye henüz başlamamıştır; önce o tamamlanır.

**Adım 4 - Hiçbir üyenin verisi sağlam değilse:** bölüm 7.7.

### 7.7 Hiçbir üyenin verisi yok: anlık görüntüden ya da boş kümeden kurtarma

**Ne zaman:** Üç üyenin de etcd veri dizini kullanılamıyor.

**Neyi geri getirir:** etcd yalnız Patroni'nin küme durumunu tutar (yapılandırma, lider kilidi, üye
kayıtları, zaman çizgisi geçmişi). PostgreSQL verisi etcd'de değildir ve bu işlemden etkilenmez;
laboratuvarda iki yol da veri kaybı olmadan tamamlandı.

Bu bölüm Patroni eşzamanlı çoğunluk kipindeyken (`synchronous_mode: quorum`) sınanmıştır.

> **UYARI:** `systemctl stop patroni` - tüm düğümlerde PostgreSQL durur, okuma dahil veritabanı
> hizmeti tümüyle kesilir. `mv /var/lib/etcd/member ...` - etcd verisi devreden çıkar.
> `etcdutl snapshot restore` - etcd içeriği anlık görüntüdeki haline döner. Patroni'nin başlatılma
> sırası yanlış uygulanırsa geride kalmış bir düğüm lider olabilir. Canlı sistemde onaysız
> çalıştırmayın.

**Adım 1 - Son lideri belirleyin ve not edin.** etcd yokken `pt-list` çalışmaz. Güvenilir kaynak
Patroni günlüğüdür: son lider, çoğunluk kaybolduğunda şu satırı yazan düğümdür:

```bash
# Her düğümde çalıştırın; satırı yazan ve zaman damgası en yeni olan düğüm son liderdir
journalctl -u patroni --since "6 hours ago" --no-pager \
  | grep "demoting self because DCS is not accessible and I was a leader" | tail -n 1
```

`pg_controldata` çıktısındaki zaman çizgisi bu iş için kullanılmaz: laboratuvarda replikalar eski
zaman çizgisi numarası gösterdi ve yanıltıcı oldu. Hiçbir düğümde bu satır yoksa devam edilmez,
destek ekibine danışılır.

**Adım 2 - Patroni ve etcd servislerini tüm düğümlerde durdurun, etcd verisini kenara alın.**

```bash
# Önce replikalarda, en son son liderde
systemctl stop patroni
systemctl stop etcd
systemctl reset-failed etcd
[ -d /var/lib/etcd/member ] && mv /var/lib/etcd/member /var/lib/etcd-member.onceki-$(date +%Y%m%d-%H%M)
ls -A /var/lib/etcd
```

`ls -A` çıktısı boş olmalıdır; geri yükleme boş veri dizini ister.

**Adım 3A - Anlık görüntü varsa: geri yükleme.**

```bash
# Anlık görüntüyü seç ve denetle
ls -lh /backup/etcd-*.db
etcdutl snapshot status /backup/etcd-<tarih>.db --write-out=table
```

Üç düğümde de **aynı** dosya kullanılır: seçilen dosya öbür iki düğüme kopyalanır ve `sha256sum`
ile aynı olduğu denetlenir. Sonra her düğümde, o düğümün kendi `etcd.conf` değerleriyle:

```bash
# Değerler bu düğümün yapılandırma dosyasından okunur (ad ve eş adresi düğüme özgüdür)
AD=$(awk '/^name:/{print $2}' /etc/etcd/etcd.conf)
KUME=$(awk '/^initial-cluster:/{print $2}' /etc/etcd/etcd.conf)
BELIRTEC=$(awk '/^initial-cluster-token:/{print $2}' /etc/etcd/etcd.conf)
ES=$(awk '/^initial-advertise-peer-urls:/{print $2}' /etc/etcd/etcd.conf)
echo "$AD | $KUME | $BELIRTEC | $ES"

etcdutl snapshot restore /backup/etcd-<tarih>.db \
  --name "$AD" \
  --initial-cluster "$KUME" \
  --initial-cluster-token "$BELIRTEC" \
  --initial-advertise-peer-urls "$ES" \
  --data-dir /var/lib/etcd

chown -R etcd:etcd /var/lib/etcd
restorecon -R /var/lib/etcd
```

Geri yükleme `etcdutl` ile yapılır; etcd 3.7'de `etcdctl snapshot` altında yalnız `save` vardır.
Ardından etcd üç düğümde art arda başlatılır:

```bash
systemctl start etcd        # üç düğümde, kısa aralıkla
etcd-health                 # üç uç nokta healthy
etcd-members
```

**Adım 3B - Anlık görüntü yoksa: boş küme.** Denetleyiciden etcd rolü çalıştırılır. Rol, hiçbir uç
nokta yanıt vermediği ve veri dizini boş olduğu için yeni bir küme kurar:

```bash
ansible-playbook playbooks/01-patroni.yml --tags etcd
```

Çalıştırma bitince `etcd-health` üç uç noktayı sağlıklı, anahtar listesi boş gösterir. Patroni
başlatıldığında küme durumunu yeniden yazar; küme yapılandırması her düğümdeki
`/etc/patroni/patroni.yml` dosyasının `bootstrap.dcs` bölümünden alınır.

**Adım 4 - Patroni'yi önce son liderde başlatın.**

```bash
# Son liderde
systemctl start patroni
pt-list
```

- Boş kümede (3B) son lider tek başına 2 sn içinde lider oldu.
- Anlık görüntüde (3A) lider kilidi eski kalmış olabilir (görüntü alındıktan sonra lider değişmişse eski
  lideri gösterir). Bu kilidi kimse yenilemediği için kilit `ttl` süresinde (20 sn) kendiliğinden düşer.
  Eşzamanlı çoğunluk kipinde son lider **tek başına yükselmez** (günlükte `following a different
  leader because i am not the healthiest node`); bu beklenen durumdur, anahtar silinmez.

**Adım 5 - Öbür düğümlerde Patroni'yi tek tek başlatın.**

```bash
# İkinci düğümde
systemctl start patroni
pt-list                     # bir lider (running) görünmeli

# Lider göründükten sonra üçüncü düğümde
systemctl start patroni
pt-list                     # iki replika streaming
```

Anlık görüntü yolunda ikinci düğüm başlatıldıktan 2 sn sonra lider seçildi. Lider, WAL konumu en
ileride olan eşzamanlı üyeler arasından seçilir; son lider olmak zorunda değildir (laboratuvarda
konumlar eşitti ve ikinci başlatılan düğüm lider oldu, veri kaybı olmadı).

**Adım 6 - Yapılandırma farkını denetleyin.**

```bash
ansible-playbook playbooks/10-dcs-guncelle.yml      # deneme çalıştırması (dry-run): yalnız farkı gösterir
```

Laboratuvarda boş küme yolundan sonra sonuç "Değişiklik yok" idi. Fark çıkarsa uygulama kararı
ayrıca verilir (`ADMIN-HANDBOOK.md` bölüm 17.5).

### 7.8 etcd sağlıklı ama Patroni ulaşamıyor

**Belirti:** `etcd-health` 3 / 3, alarm yok. Bir düğümde Patroni günlüğünde
`Failed to get list of machines from https://...:2379/v3beta` ve `INFO: waiting on etcd` yineleniyor.
Patroni servisi `active`, ama o düğümde PostgreSQL başlamamış; `pt-list` üyeyi `stopped` gösteriyor.

**Denetim:**

```bash
journalctl -u patroni -n 40 --no-pager
stat -c "%a %U:%G %n" /etc/patroni/tls/*
```

**Sınanan neden ve çözüm:** Patroni'nin anahtar dosyası `postgres` kullanıcısınca okunamıyor.
Doğru izinler: `/etc/patroni/tls/server.key` `0640 root:postgres`, `server.crt` ve `ca.crt`
`0644 root:postgres`.

```bash
chmod 640 /etc/patroni/tls/server.key
chown root:postgres /etc/patroni/tls/server.key
systemctl restart patroni
pt-list
```

> **UYARI:** `systemctl restart patroni` - o düğümde PostgreSQL yeniden başlar. Bu senaryoda
> PostgreSQL o düğümde zaten çalışmıyordur. Düğüm lider ise ve hala yazıyorsa Patroni yeniden
> başlatılmaz; önce `pt-switchover` ile lider sağlam bir düğüme alınır. Canlı sistemde onaysız
> çalıştırmayın.

İzin düzeltilip Patroni yeniden başlatıldıktan 15 sn sonra düğüm `streaming` durumuna döndü.
İzinler doğru olduğu halde Patroni ulaşamıyorsa neden bu belgenin dışındadır (bölüm 12).

## 8. Çıkış kapısı (güncellemeye dönmeden önce)

Aşağıdakilerin tamamı sağlanmadan güncellemeye devam edilmez:

| No | Denetim | Komut | Beklenen |
|---|---|---|---|
| 1 | Üç üye sağlıklı | `etcd-health` | Üç satırda HEALTH `true` |
| 2 | Tek raft lideri, RAFT INDEX değerleri eşit ya da yakın, ERRORS sütunu boş | `etcd-status` | Tek üyede IS LEADER `true` |
| 3 | Üç üye, hepsi başlamış, öğrenci üye yok | `etcd-members` | Üç satırda STATUS `started`, IS LEARNER `false` |
| 4 | Alarm yok | `etcdctl --endpoints="$ETCD_ENDPOINTS" alarm list` | Boş çıktı |
| 5 | Kurulu ve çalışan sürüm üyelerde aynı | `rpm -q etcd`, `etcd-status` | Aynı sürüm |
| 6 | Patroni kümesi sağlıklı | `pt-list` | 1 lider `running`, replikalar `streaming`, gecikme 0 ya da düşük |
| 7 | Lider kilidi var | `etcd-leader-key` | Lider düğümün adı |
| 8 | Yapılandırma mevcut küme kipinde, geçici satır kalmamış | `grep -E '^(initial-cluster-state|initial-cluster:|force-new-cluster)' /etc/etcd/etcd.conf` (her düğümde) | `existing`; üç üyeli liste; `force-new-cluster` satırı yok |
| 9 | Servisler açılışta etkin | `systemctl is-enabled etcd patroni` | `enabled` |
| 10 | Bekleyen yeniden başlatma işareti yok | `ls /run/etcd-yeniden-baslatma-bekliyor` | Dosya yok |
| 11 | Dosya izinleri yerinde | `stat -c "%a %U:%G %n" /etc/etcd/tls/* /etc/patroni/tls/*` | Anahtarlar `640`, sertifikalar `644`; grup `etcd` ve `postgres` |
| 12 | Son 10 dakikada yeni etcd hatası yok | `journalctl -u etcd --since "10 minutes ago" --no-pager` çıktısında `"level":"fatal"` ve `panic` aranır | Yok |

Kapı geçildikten sonra taze bir anlık görüntü alınır (`etcd-snapshot`; laboratuvarda 0,06 sn).

> **UYARI:** `etcd-snapshot` (`etcdctl snapshot save`) - etcd veritabanı boyutunda tek seferlik disk
> IO'su üretir; büyük veritabanında etkisi bilinmiyor. Canlı sistemde onaysız çalıştırmayın.

Dosyalarda elle yapılan değişiklikler (izin, yapılandırma) dosya bütünlüğü denetiminde (AIDE) fark
olarak görünür; olay kapandıktan sonra taban çizgisi `23-aide-taban-guncelle.yml` ile güncellenir.

## 9. Güncellemeye dönüş

1. Aksaklığın nedeni yazılı olarak kayda geçirilir (hangi düğüm, hangi adım, günlükteki ilk hata).
   Neden bilinmiyorsa güncellemeye aynı bakım zaman diliminde devam edilmez.
2. Neden güncellemenin kendisiyse (örnek: yeni paket sürümü sorunlu) kalan düğümler güncellenmez;
   güncellenen düğüm geri alınır (bölüm 7.2) ve konu laboratuvara taşınır.
3. Neden güncellemeden bağımsızsa ve çıkış kapısı geçildiyse güncelleme kaldığı düğümden
   sürdürülür. Ansible çalıştırması yarıda kaldıysa aynı komut yeniden çalıştırılır: bekleyen
   yeniden başlatmalar tamamlanır, sonraki çalıştırmada değişiklik kalmaz.
4. Güncelleme bitince sürüm serisi teyidi yapılır: `ansible-playbook playbooks/13-stack-manifest.yml`.

## 10. Kanıt toplama

Müdahaleden önce, sorunlu düğümde:

```bash
journalctl -u etcd -u patroni --since "2 hours ago" --no-pager -o short-iso \
  > /root/etcd-olay-$(hostname -s)-$(date +%Y%m%d-%H%M).log
```

Olay kapandıktan sonra, tüm veritabanı düğümlerinden toplu kanıt için denetleyiciden:

```bash
tools/olay-kanit-topla.sh 2     # son 2 saat
```

> **UYARI:** `tools/olay-kanit-topla.sh` - her düğümde verilen saat aralığındaki tüm günlüğü okur,
> PostgreSQL günlük dizinini kopyalar ve sıkıştırır (disk okuma, CPU, geçici alan). Laboratuvarda son
> 1 saat için üç düğümde toplam 22 sn sürdü; geniş aralıkta ve büyük günlükte etkisi bilinmiyor.
> Düğümler sırayla ve düşük öncelikle işlenir. Arıza sürerken değil, küme toparlandıktan sonra
> çalıştırın. `sos report --all-logs` kullanılmaz: her sürecin smaps dosyasını okur, `mmap_lock`
> kaynaklı yavaşlık ve anlık donma yaşanmıştır.

## 11. Aksaklığı önleyen hazırlık (güncellemeden önce)

1. Güncelleme ancak üçü birden sağlanıyorsa başlatılır: `etcd-health` 3 / 3, `alarm list` boş,
   `pt-list` sağlıklı.
2. Son anlık görüntü taze mi: `etcd-snapshot-list` (her düğümde günlük dosya beklenir). etcd paketi
   güncellenecekse hemen öncesinde elle bir anlık görüntü alınır.
3. Anlık görüntünün geri yüklenebildiği yakın zamanda kanıtlanmış olmalıdır:
   `ansible-playbook playbooks/18-etcd-geri-yukleme-tatbikati.yml` (çalışan kümeye dokunmaz;
   laboratuvarda 7 sn).
4. Güncellemeye başlamadan önce liderin hangi düğüm olduğu not edilir (`pt-list`); etcd tümüyle
   kaybolursa bu bilgi yalnız Patroni günlüğünden okunabilir.
5. Aynı anda tek düğüm kuralı: bir veritabanı düğümü işlenirken öbür ikisinde hiçbir bakım işi
   çalışmamalıdır. Haftalık defrag Pazar sabahı 05:00 ile 08:00 arasında çalışır; güncelleme bu
   aralığa denk getirilmez.
6. `pt-pause` etcd arızasına karşı koruma **sağlamaz**: bakım kipi de etcd'de tutulur.

## 12. Bu belgenin dışında kalanlar

Aşağıdaki durumlar laboratuvarda üretilemediği ya da sınanmadığı için bu belge onlara yöntem
vermez. Böyle bir durumda sağlam üyelere dokunulmaz, kanıt toplanır (bölüm 10) ve destek ekibine
başvurulur.

- Süresi dolmuş ya da yanlış sertifika otoritesinden gelen etcd ve Patroni sertifikaları.
- etcd diskinin dolması ve disk gecikmesi kaynaklı sorunlar (`slow fdatasync`, sık lider değişimi).
- Saat sapması kaynaklı sorunlar.
- Küme ağında arayüz açıkken oluşan erişim sorunları (güvenlik duvarı, anahtarlama).
- etcd seri yükseltmesi (örnek: 3.7'den 3.8'e) ve seri geri dönüşü.
- Patroni paket grubunun yarım güncellenmesinden doğan Python modül uyumsuzlukları.
- Patroni eşzamansız kipteyken (`synchronous_mode: false`) bölüm 7.7'nin uygulanması: lider seçimi
  yalnız eşzamanlı çoğunluk kipinde sınandı.
- 3 üyeden farklı üye sayısına sahip etcd kümeleri.
- Büyük etcd veritabanında (yüzlerce MB ve üzeri) defrag, anlık görüntü ve geri yükleme süreleri:
  ölçümler 1 MB altı ve 32 MB veritabanıyla yapıldı.

Ayrıca: etcd'nin kendi ölçümleri (disk eşzamanlama süresi, raft lideri değişim sayısı) izleme
kapsamında değildir; izleme yalnız Patroni'nin DCS erişimini görür.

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
| `etcd-snapshot-list` | etcd | `ls -lh /backup/etcd-*.db 2>/dev/null \|\| echo "Snapshot bulunamadı"` |
| `etcd-status` | etcd | `etcdctl --endpoints="$ETCD_ENDPOINTS" endpoint status --write-out=table` |
| `pt-list` | Küme Durumu | `patronictl -c $PATRONI_CONFIG list` |
| `pt-pause` | Lider / switchover / bakım | `patronictl -c $PATRONI_CONFIG pause` |
| `pt-switchover` | Lider / switchover / bakım | `patronictl -c $PATRONI_CONFIG switchover` |

<!-- takma-ad-eki: son -->
