# Sürüm - patroni-kurulum

[English](RELEASE.md) | **Türkçe**

**Sürüm:** v2.6.0 | **Tarih:** 2026-12-08 | **Destek:** destek@akyuz.tech

Bu, projenin herkese açık ilk yayınıdır. İçeriği için
[CHANGELOG.tr.md](CHANGELOG.tr.md) dosyasına bakın.

## Doğrulanmış yığın

Bu sürüm aşağıdaki paket setiyle laboratuvarda sıfırdan kurulmuş ve
doğrulanmıştır (RHEL 9.8, x86_64, PGDG depoları).

| Bileşen | Sabitlenen seri | Kurulan sürüm |
|---|---|---|
| PostgreSQL | 18 | 18.6 |
| Patroni | 4 | 4.1.5 |
| etcd | 3.7 | 3.7.2 |
| pgBackRest | 2 | 2.59.1 |
| HAProxy | 3.4 | 3.4.6 |
| Keepalived | 2.4 | 2.4.3 |
| PgBouncer | 1.26 | 1.26.1 |
| İşletim sistemi | - | çekirdek 5.14.0-687.60.1.el9_8, systemd 252, chrony 4.8, PCP 6.3.7 |

Kritik bileşenler `pkg_version_pins` ile **seri düzeyinde** sabitlenir: seri
"o serinin en yenisi" demektir, böylece güvenlik yamaları gelmeye devam eder.
Seri değişimi bilinçli bir karardır; `pkg_version_pins` ve
`expected_pkg_major_versions` birlikte güncellenir. Sapma her koşuda `PKG-01`
sağlık denetimiyle raporlanır; `13-stack-manifest.yml` kurulan tam sürümleri
her düğümde `/etc/patroni-kurulum/stack.json` dosyasına yazar.

Denetim düğümü: `ansible-core` 2.16; depoyla gelen koleksiyonlar
`community.general` 11.4.10, `ansible.posix` 1.6.2, `community.crypto` 2.26.9.

## Laboratuvar ölçümleri (v2.6.0)

Küçük sanal makinelerde, boşta kümede ölçülmüştür; sizin donanımınız ve
yükünüz için **geçerli değildir**, kendi ortamınızda ölçün
(`14-kesinti-olcumu.yml` - kümeyi bilerek keser, bakım penceresi gerekir).

| Senaryo | İstemci gözünden yazma kesintisi |
|---|---|
| Planlı geçiş (switchover) | 3,58 sn |
| Süreç çökmesi (postmaster `kill -9`) | 4,04 sn |
| Liderin yeniden başlatılması | 18,81 sn |
| Liderde saatin geri alınması | 22,60 sn |
| Hipervizörden güç kesme | 20,57 sn |

Sıfırdan kurulum zinciri (`patroni-infra-kur.yml`) altı sunucuda müdahalesiz
61 dakikada `failed=0` ile tamamlanmıştır. Bellek yetmezliği, etcd geri
yükleme ve yedek geri yükleme tatbikatları başarıyla geçmiştir.

## Bu sürümde öne çıkanlar

- pgBackRest stanza kimlik kapıları: yedek deposundaki stanza başka bir kümeye
  aitse kurulum, küme kurulmadan önce durur (yalnız okur).
- Denetim (auditd) kaydı seline karşı SELinux politika deposu dışlaması.
- AIDE için onaylı değişiklik işareti ve aynı anda tek sunucu taraması.
- Merkezi syslog kapalıyken yerel günlüklemenin durmaması
  (`queue.timeoutEnqueue="0"`).
- Grafana kaydında dosya yazmadan önce hedef ön denetimi.
- pmproxy bekçisi (varsayılan **kapalı**).
- Lider kaydı servisi (varsayılan **kapalı**).

## Bilinen sınırlar

- **Boşta kümede geri dönen düğüm** bir süre `starting` durumunda bekleyebilir.
  Yönerge: sistem yöneticisi el kitabı 18.16e. Lider kaydı servisinin
  dürtme özelliği gerçek bir beklemede sınanmamıştır.
- **İlk koşu hugepages havuzunu küçültebilir**; ikinci koşuda yakınsar.
- **pmproxy** uzun süreli çalışmada bağlam sızıntısı nedeniyle çökebilir
  (üst kaynak hatası); bekçi servisi isteğe bağlıdır.
- **pgBackRest ilk kurulum uyarısı (kozmetik):** ilk replika, yedekleme
  yapılandırılmadan önce kurulduğundan `pg1-path` uyarısı görülebilir; işlevsel
  etkisi yoktur.
- Proje yalnız laboratuvar ortamlarında sınanmıştır. Büyük bellekli ve yoğun
  yüklü sistemlerdeki davranışı, özellikle toplama ve ölçüm adımlarının yükü,
  **ölçülmemiştir**. Bkz. README, "Çalışan sisteme yük bindiren ya da kesinti
  üreten işlemler".
- Yalnız RHEL 9 ailesi desteklenir.

## Sürüm politikası

Sürüm numaraları [SemVer](https://semver.org/lang/tr/) yaklaşımını izler.
Geliştirme `main` dalında sürer; yayımlanan sürümler etiketlenir (`v2.6.0`).
