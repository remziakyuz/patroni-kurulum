# OPERATÖR KURULUM ÇEKLİSTİ - Patroni PostgreSQL HA Kümesi

[English](../en/OPERATOR-KURULUM-CEKLISTI.md) | **Türkçe**

**Sürüm:** v2.6.0 (2026-12-08) | **Destek:** destek@akyuz.tech

Bu çeklist, **Ansible veya sistem bilgisi olmayan** bir operatörün Patroni HA
kümesini adım adım, güvenle kurması içindir. Hiçbir çıktıyı yorumlamanız
gerekmez: her adımdan sonra çalıştıracağınız **KONTROL komutu**, sonucu sizin
yerinize değerlendirir ve ekrana yalnızca **`BASARILI`** ya da **`HATALI`** yazar.

---

## ALTIN KURALLAR - kuruluma başlamadan önce okuyun

1. **Komutları birebir kopyala-yapıştır ile çalıştırın.** Elle yazmayın,
   hiçbir harfini değiştirmeyin. Her gri kutu tek seferde kopyalanıp
   yapıştırılabilir.
2. **Aynı anda TEK terminal penceresi, TEK komut.** İkinci bir pencere
   açmayın, bir komut biterken diğerini başlatmayın. (Sunucular art arda
   gelen bağlantıları güvenlik gereği engeller ve yanıltıcı hata oluşur.)
3. Bir komutun bittiğini, **ekranda yeni bir satırda `$` işaretinin
   belirmesinden** anlarsınız. `$` görünmeden hiçbir şeye basmayın.
4. Her adımın sonunda KONTROL komutunu çalıştırın.
   **`SONUC: BASARILI` görmeden bir sonraki adıma GEÇMEYİN.**
5. **`SONUC: HATALI` görürseniz: DURUN.** Hiçbir komutu tekrarlamayın, kendi
   başınıza hiçbir şey denemeyin. Ekranda "Yapılacak" satırında yazan dosyayı
   **destek@akyuz.tech** adresine e-posta ile gönderin ve talimat bekleyin.
6. Uzun adımlarda ekranda dakikalarca yazı akması, renkli satırlar ve
   beklemeler **normaldir**. Pencereyi kapatmayın, `Ctrl+C`'ye basmayın.
7. **Bu çeklistte olmayan hiçbir komutu çalıştırmayın.**

---

## SÜRE PLANI

| Bölüm | İçerik | Tahmini süre |
|-------|--------|--------------|
| A | Hazırlık, PKI (tek seferlik), ön kontroller ve işletim sistemi güncellemesi (Adım 1-2b) | ~8-18 dk |
| B | Kurulum (Adım 3-10c; manifest ve kurulum sonu belgeleri dahil) | ~55-85 dk |
| C | Kapanış ve kanıt toplama (Adım 11) | ~2 dk |
| **Toplam** | | **~65-105 dk** |

Süreler adım başlıklarındaki tahminlerin toplamıdır; donanıma ve güncellenecek
paket sayısına göre değişir.

Kuruluma başlamadan kurulum sorumlusundan şu bilgiyi almış olmalısınız:
**"Sunucular kuruluma hazır; envanter ve parola kasası hazırlandı."** Bu bilgi
yoksa başlamayın. (Hazırlık adımları: `QUICKSTART.md` bölüm 1-bölüm 3.)

---

## BÖLÜM A - HAZIRLIK

> **Her adım TEK komuttur:** `tools/operator-kontrol.sh <adım> calistir`.
> Araç playbook'u kendisi başlatır, bu çalıştırmanın günlüğünü
> `logs/operator-adim-<adım>-<tarih-saat>.log` adıyla kendisi yazar ve yalnız
> **bu çalıştırmanın** günlüğüne ve bu çalıştırmada üretilen rapora bakarak sonucu belirler.
> Böylece önceki bir çalıştırmadan kalan günlük yanlışlıkla değerlendirilip hatalı
> bir adıma "BASARILI" denmesi önlenir.

### [ ] ADIM 1 - Terminali aç, kurulum klasörüne geç (~1 dk)

Kurulum bilgisayarında bir terminal penceresi açın ve şunu yapıştırın:

```bash
cd patroni-kurulum
tools/operator-kontrol.sh 0
```

**Beklenen:** `[ADIM 0] SONUC: BASARILI`
(Kanıt satırında örnek envanter için `6/6 sunucuya erişildi` yazar; sayı
envanterinizdeki sunucu sayısıdır.)

> Not: bu ön kontrol kurulum bilgisayarında `ansible-playbook` komutunu,
> `.vault_pass` dosyasını ve `inventory/infra.yml` envanterini arar; biri eksikse
> `HATALI` verir. `sshpass` yalnız envanter parola ile bağlanıyorsa aranır.

- [ ] BASARILI gördüm, şimdi Adım 1B'ye geç.
- HATALI ise **Altın Kural 5**.

### [ ] ADIM 1B - İç sertifika kökü (PKI) - **TEK SEFERLİK** (~1 dk)

Bu adım her kurulumda değil, bir projede **yalnızca bir kez** yapılır: iç CA
üretilip parola kasasına (`vault.yml`) yazılır. Böylece komut satırından da
AWX üzerinden de **aynı** sertifika kökü kullanılır; her çalıştırmada yeni CA
üretilip sertifikaların birbirini tutmaması engellenir.

```bash
cd patroni-kurulum
grep -q vault_tls_ca_key inventory/group_vars/all/vault.yml && echo "ZATEN VAR - bu adımı ATLA"
# yoksa:
tools/operator-kontrol.sh 15 calistir
```

**Beklenen:** `[ADIM 15] SONUC: BASARILI` (ya da "ZATEN VAR"; bu durumda adımı atlayın)
> Not: komutun sonundaki sayı **playbook numarasıdır**, çeklistteki adım
> numarası değildir - olduğu gibi kopyalayın.


- [ ] Kasada CA var, şimdi Adım 2'ye geç.
  (Yeni üretildiyse `vault.yml` - yalnız şifreli değerlerle - **kendi özel
  deponuza** işlenmelidir (commit); herkese açık bir depoya değil.)

---

### [ ] ADIM 2 - Ön uçuş kontrolü / preflight (~1 dk)

Kurulum başlamadan sunuculardaki paket depoları ve sürümler denetlenir.
Sürümler beklenenden farklıysa kurulum **hiç başlamadan** burada durur - bu
bir korumadır.

```bash
cd patroni-kurulum
tools/operator-kontrol.sh 00 calistir
```

**Beklenen:** `[ADIM 00] SONUC: BASARILI`

- [ ] BASARILI gördüm, şimdi Adım 2b'ye geç.

### [ ] ADIM 2b - İşletim sistemi güncellemesi (~5-15 dk, sunucular yeniden başlayabilir)

Sunucuların tüm paketleri güncellenir; çekirdek güncellendiyse sunucular
**kendiliğinden yeniden başlatılır** ve araç geri gelmelerini bekler. Bu
aşamada küme henüz kurulmadığı için kesinti etkisi yoktur. Küme zaten
çalışıyorsa araç hiçbir şey yapmaz (çalışan kümede güncelleme ayrı ve
kontrollü yapılır - `19-kontrollu-yama.yml`).

> **UYARI:** `tools/operator-kontrol.sh 00b calistir` (`00b-kurulum-guncelleme.yml`)
> - tüm paketleri günceller ve gerekirse sunucuları yeniden başlatır. Canlı
> sistemde onaysız çalıştırmayın.

```bash
cd patroni-kurulum
tools/operator-kontrol.sh 00b calistir
```

**Beklenen:** `[ADIM 00b] SONUC: BASARILI` - "işletim sistemi güncel".

- [ ] BASARILI gördüm, şimdi Adım 3'e geç.

---

## BÖLÜM B - KURULUM

### [ ] ADIM 3 - Veritabanı kümesi: etcd + PostgreSQL + Patroni (~5 dk)

Bu adım 3 veritabanı sunucusunu kurar. Ekranda uzun süre yazı akar.

```bash
cd patroni-kurulum
tools/operator-kontrol.sh 01 calistir
```

**Beklenen:** `[ADIM 01] SONUC: BASARILI`
(Kanıt satırında `rapor: patroni-kurulum-...txt` yazar.)

- [ ] BASARILI gördüm, şimdi Adım 4'e geç.

### [ ] ADIM 4 - Yük dengeleyici: HAProxy + Keepalived + PgBouncer (~5 dk)

```bash
cd patroni-kurulum
tools/operator-kontrol.sh 02 calistir
```

**Beklenen:** `[ADIM 02] SONUC: BASARILI`

- [ ] BASARILI gördüm, şimdi Adım 5'e geç.

### [ ] ADIM 5 - Yedekleme: pgBackRest + ilk tam yedek (~5 dk)

> **UYARI:** `tools/operator-kontrol.sh 08 calistir` (`08-backup.yml`) -
> arşivlemeyi açarken veritabanı sunucularını sırayla yeniden başlatır ve ilk
> tam yedeği alır (yedek süresince disk yükü; etkisi ölçülmedi). Canlı
> sistemde onaysız çalıştırmayın.

```bash
cd patroni-kurulum
tools/operator-kontrol.sh 08 calistir
```

**Beklenen:** `[ADIM 08] SONUC: BASARILI`

- [ ] BASARILI gördüm, şimdi Adım 6'ya geç.

### [ ] ADIM 6 - Güvenlik sertleştirme (~10-25 dk) UYARI: UZUN ADIM

**DİKKAT:** Bu adımda sunucular sırayla **yeniden başlatılır**. Ekranda
`Rebooting...` benzeri satırlar ve **dakikalarca sessiz bekleme normaldir.**
Sabırla bekleyin; pencereyi kapatmayın, `Ctrl+C`'ye basmayın.

> **UYARI:** `tools/operator-kontrol.sh 03 calistir` (`03-security.yml`) - ilk
> sertleştirmede sunucuları sırayla yeniden başlatır; çalışan kümedeki etkisi
> ölçülmedi. Canlı sistemde onaysız çalıştırmayın.

```bash
cd patroni-kurulum
tools/operator-kontrol.sh 03 calistir
```

**Beklenen:** `[ADIM 03] SONUC: BASARILI`

- [ ] BASARILI gördüm, şimdi Adım 7'ye geç.

### [ ] ADIM 7 - İzleme: PCP / Performance Co-Pilot (~15-20 dk) UYARI: EN UZUN ADIM

```bash
cd patroni-kurulum
tools/operator-kontrol.sh 04 calistir
```

**Beklenen:** `[ADIM 04] SONUC: BASARILI`

- [ ] BASARILI gördüm, şimdi Adım 8'e geç.

### [ ] ADIM 8 - Performans testi: pgbench (~5-15 dk)

Kümeye gerçek yük bindirilip ölçüm alınır. Ekranın uzun süre aynı satırda
beklemesi normaldir.

> **UYARI:** `tools/operator-kontrol.sh 05 calistir` (`05-db-test.yml`, `pgbench`)
> - kümeye gerçek CPU/IO yükü bindirir; küme üzerinde çalışan uygulama varsa
> yavaşlatabilir, etkisi ölçülmedi. Canlı sistemde onaysız çalıştırmayın.

```bash
cd patroni-kurulum
tools/operator-kontrol.sh 05 calistir
```

**Beklenen:** `[ADIM 05] SONUC: BASARILI`

- [ ] BASARILI gördüm, şimdi Adım 9'a geç.

### [ ] ADIM 9 - Altyapı sağlık raporu (~5 dk)

```bash
cd patroni-kurulum
tools/operator-kontrol.sh 06 calistir
```

**Beklenen:** `[ADIM 06] SONUC: BASARILI`

- [ ] BASARILI gördüm, şimdi Adım 10'a geç.

---

### [ ] ADIM 10 - Yönetim kısayolları (~2 dk)

```bash
cd patroni-kurulum
tools/operator-kontrol.sh 07 calistir
```

**Beklenen:** `[ADIM 07] SONUC: BASARILI`

- [ ] BASARILI gördüm, şimdi Adım 10b'ye geç.

### [ ] ADIM 10b - Kurulan paket seti (as-built manifest) (~1 dk)

Hangi bileşenden **tam olarak hangi sürümün** kurulduğu kayda geçer ve
beyan edilen serilerden sapma olup olmadığı denetlenir. Bu adım kurulumun
yaptığı tüm `/etc` değişikliklerini AIDE taban çizgisine de alır; bu yüzden
kurulum adımlarının **sonunda** (Adım 10'dan sonra) çalıştırılır.

> **UYARI:** `tools/operator-kontrol.sh 13 calistir` (`13-stack-manifest.yml`) -
> her sunucuda `aide --update` çalıştırır (en düşük CPU/IO önceliğiyle: `nice -n 19
> ionice -c3`); AIDE'nin izlediği tüm dosya ağacını okur ve özetler, disk okuma
> yükü üretir. Etkisi ölçülmedi. Canlı sistemde onaysız çalıştırmayın.

```bash
cd patroni-kurulum
tools/operator-kontrol.sh 13 calistir
```

**Beklenen:** `[ADIM 13] SONUC: BASARILI` - "seri sapması yok".
> Not: komutun sonundaki sayı **playbook numarasıdır**, çeklistteki adım
> numarası değildir - olduğu gibi kopyalayın.

Sapma varsa betik hangi düğümde hangi paketin saptığını satır satır yazar.
Manifest her düğümde `/etc/patroni-kurulum/stack.json` olarak da kalır.

- [ ] BASARILI gördüm, şimdi Adım 10c'ye geç.

### [ ] ADIM 10c - Kurulum sonu belgeleri (md + ODT/A4) (~1 dk)

Kurulumun özeti (küme durumu, sürümler, küme koruması, **AIDE dosya
bütünlüğü** ve **kurulum anı işletim sistemi güncellemesi** dahil) yazdırılabilir
ODT/A4 ve markdown olarak `reports/odt/` altına üretilir: özet rapor
`kurulum-sonu-raporu-<tarih-saat>` ve imzalanabilir kabul formu
`teslim-raporu-<tarih-saat>` (her biri `.odt` ve `.md`).

```bash
cd patroni-kurulum
tools/operator-kontrol.sh 16 calistir
```

**Beklenen:** `[ADIM 16] SONUC: BASARILI`

- [ ] BASARILI gördüm, **kurulum bitti.** Şimdi Bölüm C'ye geç.

---

## BÖLÜM C - KAPANIŞ VE KANIT TOPLAMA

Bu bölümde yeni bir kurulum işlemi yapılmaz; kurulum sırasında üretilen
raporlar ve çalıştırma günlükleri kurulumun kanıtı olarak bir araya getirilir.

> **Raporlar nerede?** Kurulum sırasında üretilen tüm raporlar
> (`patroni-kurulum-*`, `haproxy-kurulum-*`, `security-report-*`,
> `db-test-*`, `infra-health-*`, `stack-*`) kurulum bilgisayarındaki
> `reports/` dizinine **ve** kümenin **ilk patroni düğümünde**
> `/var/log/patroni-kurulum/` altına yazılır. AWX ile çalıştırıldığında kurulum
> konteyneri geçici olduğundan **kalıcı kopya düğümdekidir**.
>
> **Belge biçimi:** kurulum sonu belgelerinin temel biçimi **ODT/A4**'tür
> (aynı içerik markdown olarak da yazılır). Kurulum sonu raporu ve kabul formu
> Adım 10c'de üretilmiştir (HTML raporlar yerinde kalır); o adımın çalıştırdığı
> playbook ve çıktıları:
>
> ```bash
> ansible-playbook playbooks/16-teslim-belgeleri.yml
> # reports/odt/kurulum-sonu-raporu-<tarih-saat>.odt + .md
> # reports/odt/teslim-raporu-<tarih-saat>.odt       + .md
> # (ODT'ler ilk patroni düğümünde /var/log/patroni-kurulum/ altına da kopyalanır)
> ```

### [ ] ADIM 11 - Kapanış: kurulum kanıtlarını topla (~2 dk)

Aşağıdaki dosyalar kurulumun kanıtıdır; bir klasörde toplayıp kurulum
sorumlusuna iletin (e-posta veya paylaşım klasörü):

1. `reports/odt/` içindeki **en yeni** `kurulum-sonu-raporu-...odt` ve
   `teslim-raporu-...odt` dosyaları (Adım 10c'nin çıktısı)
2. `logs/` içindeki tüm `operator-adim-*.log` dosyaları (her adımın çalıştırma günlüğü)

Dosyaları tek komutla bir klasörde toplamak için:

```bash
cd patroni-kurulum
mkdir -p /tmp/kurulum-kanitlari
cp logs/operator-adim-*.log /tmp/kurulum-kanitlari/
cp "$(ls -t reports/odt/kurulum-sonu-raporu-*.odt | head -1)" /tmp/kurulum-kanitlari/
cp "$(ls -t reports/odt/teslim-raporu-*.odt | head -1)" /tmp/kurulum-kanitlari/
ls /tmp/kurulum-kanitlari/
```

**Beklenen:** ekranda kopyalanan dosyaların adları listelenir.
Kanıt klasörü: `/tmp/kurulum-kanitlari`

- [ ] Dosyalar iletildi. **KURULUM TAMAMLANDI.** 

---

## HATA DURUMUNDA - kısa özet

1. `SONUC: HATALI` gördüğünüz anda durun.
2. Ekrandaki **"Neden"** ve **"Yapılacak"** satırlarını okuyun.
3. İlgili `logs/operator-adim-XX.log` dosyasını **destek@akyuz.tech**
   adresine gönderin. E-postaya hangi adımda olduğunuzu yazın
   (örnek: "Adım 6 / güvenlik sertleştirme HATALI verdi").
4. Talimat gelmeden hiçbir komut çalıştırmayın; bilgisayarı ve sunucuları
   kapatmayın.
