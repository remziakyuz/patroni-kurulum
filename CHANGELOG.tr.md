# Değişiklik Geçmişi

[English](CHANGELOG.md) | **Türkçe**

Bu projedeki önemli değişiklikler. Biçim
[Keep a Changelog](https://keepachangelog.com/) yaklaşımını, sürümleme
[SemVer](https://semver.org/lang/tr/) yaklaşımını izler.

## [Yayımlanmamış]

## [2.6.1] - 2026-12-09

### Değişti

- Belgelere kurulum süresi eklendi: toplam yaklaşık 65-75 dakika ve aşama aşama ölçülen
  süreler (hızlı başlangıç belgesi, "Kurulum ne kadar sürer"); README kısa bir not içerir.
- `setup_repos` varsayılanı `auto` yerine `false` oldu: playbook depolara dokunmaz, depoların
  ayarlanması kurulumu yapanın sorumluluğundadır. Paketler çözümlenemiyorsa kurulum hiçbir
  şey değiştirmeden durur ve eksik paketleri yazar. Depoları playbook'un kurmasını isteyen
  ortamlar envanterlerinde `setup_repos: auto` yazmalıdır.
- README: sınanan ortam açıkça yazıldı (RHEL 9 ve Satellite ile baştan sona; AlmaLinux 9
  yalnız paket çözümlemesi düzeyinde; Rocky Linux 9 ve Oracle Linux 9 sınanmadı). Gerekli
  depoların listesi, AlmaLinux ve Rocky için açma komutları ve playbook'ların depolara
  yaptığı işlemler eklendi; depoların ayarlanması kurulumu yapanın sorumluluğundadır.
- Sağlık raporu: WAL arşivleyici rozeti `ok-gecmis-hata` olduğunda rozetin altında "Beklenen
  durum, işlem gerekmez" açıklaması yazılır. Yönetici el kitabındaki açıklama ölçüme göre
  düzeltildi: sıfır kurulumda küme `01` aşamasında arşiv açık başlar, stanza `08` aşamasında
  oluşturulur; aradaki denemeler başarısız olur (laboratuvarda 36 ve 39 deneme).
- Güvenlik raporu: "Uygulama Sürecinde Tespit Edilen ve Giderilen Sorunlar" tablosu çıkarıldı.
  Tablo sunucudan okunmuyordu; her kurulumun raporunda aynı sabit 12 satır görünüyordu.
- Sağlık raporu ve özeti: "Doğrulama Kontrolleri (v2 katalog)" başlığı "Doğrulama Kontrolleri"
  oldu.

### Düzeltildi

- Satellite kullanmayan sunucuda yük dengeleyici kurulumu `No match for argument:
  haproxy-3.4*` hatasıyla duruyordu: haproxy ve keepalived'in sabitlenen serileri
  PGDG'nin `pgdg-rhel9-extras` deposundadır ve bu depo yük dengeleyici düğümlerinde
  etkinleştirilmiyordu. Artık etkinleştiriliyor; depo yoklaması sabitlenmiş paket
  adlarıyla yapılıyor (AlmaLinux 9 konteynerinde doğrulandı).
- Tam kurulum zinciri (`patroni-infra-kur.yml`), bir sunucu bir aşamada hata verdiğinde
  kalan sunucularla sonraki aşamalara geçiyordu; bütün düğümler düşse bile yalnız denetleyici
  ve yedek sunucusuyla dakikalarca çalışıyor, asıl hata iletisi yukarıda kalıyordu. Artık
  temel aşamaların arasında bir denetim var (`asama-kapisi.yml`): düşen sunucu varsa zincir
  bir sonraki aşamaya geçmeden durur ve düşen sunucuları adıyla yazar. İzleme, test ve rapor
  aşamalarının (`04` ve sonrası) arasına denetim konmadı; oradaki davranış değişmedi.
- `setup_repos: false` ve `setup_repos: true` değerleri etkisizdi, ikisi de `auto` gibi
  davranıyordu (değer mantıksal türe çevrildiği için karşılaştırma hiç tutmuyordu). Artık üç
  kip de yazıldığı gibi çalışıyor.
- Doğrudan Red Hat'e kayıtlı (Satellite'sız) sunucuda her ikinci çalıştırma PGDG ve
  EPEL depo paketlerini kaldırıyordu. Artık yalnız paketler bu depolar olmadan da
  çözümlenebiliyorsa kaldırılıyor.
- Denetim (audit) günlüğü bölüme sığmayabiliyordu: rol auditd'yi bölüm boyutuna bakmadan
  10 x 100 MB günlük tutacak biçimde ayarlıyordu. Günlük bölümü bundan küçükse (örnek: 960 MB)
  günlükler dolduğunda boş yer `admin_space_left` altına düşer ve auditd, varsayılan `halt`
  eylemiyle sunucuyu durdurur. Yeni `sec_audit_boyuta_sigdir` anahtarı açıldığında rol bölümdeki
  alanı okuyup günlük sayısını (gerekirse dosya boyutunu ve `space_left` eşiğini) bölüme sığacak
  biçimde küçültür ve bunu uyarı olarak yazar. Anahtar varsayılan olarak kapalıdır: 10 x 100 MB
  ve `halt` bilinçli tasarımdır, varsayılan davranış değişmedi. Anahtar açılıp değer değişirse
  auditd bir kez yeniden başlatılır.
- README girişi "PostgreSQL 18 + Patroni" diyerek sürümün sabit olduğu izlenimini veriyordu.
  Sürümün `postgres_version` değişkeniyle seçildiği ve projenin yalnız 18 ile sınandığı yazıldı.

## [2.6.0] - 2026-12-08

GPL-3.0-or-later altında herkese açık ilk yayın.

### Eklendi
- RHEL 9 üzerinde PostgreSQL 18 + Patroni 4 yüksek erişilebilirlik kümesi için
  kurulum ve işletim playbook'ları: etcd, HAProxy, Keepalived, PgBouncer.
- pgBackRest ile yedekleme ve belirli bir ana geri dönüş; tek yedek sunucusu
  birden çok kümeye hizmet verebilir.
- İç CA ile tüm bileşenler arasında TLS/mTLS.
- Güvenlik sertleştirmesi: yalnız anahtarla SSH, firewalld bölge ayrımı,
  SELinux, AIDE, denetim (audit) kuralları.
- PCP izleme, isteğe bağlı merkezi syslog iletimi ve isteğe bağlı
  Grafana/Prometheus kaydı.
- İsteğe bağlı FreeIPA kimlik doğrulama.
- Ön denetimler, sağlık ve kurulum raporları, kesinti ölçümü playbook'u.
- `example.com` adları ve örnek adreslerle örnek envanter; sır şablonu
  `vault.yml.example`. İsteğe bağlı bütünleştirmeler varsayılan olarak kapalı.
- Gerekli Ansible koleksiyonları `collections/` altında depoyla birlikte gelir.
- etcd rolünde sağlık kapısı (`etcd_saglik_kapisi`, varsayılan açık): bir üye
  sağlıksızken yapılandırma değiştirilmez ve öbür üyeler yeniden başlatılmaz.
- etcd aksaklık giderme prosedürü: güncelleme sırasında etcd sorununun tespiti
  ve giderilmesi; her adım test kümesinde uygulanmıştır.
- Veri diski için dolu disk denetimi: `pgdata_disk` boş değilse (dosya sistemi,
  takas, bölüm tablosu, yabancı LVM) depolama rolü diske dokunmadan durur
  (`pgwal_disk` denetiminin eşi).
- `etcd-snapshot` takma adı düzeltildi: düğümün kendi uç noktasından alır (tüm uç
  noktalarla `snapshot save` hata veriyordu) ve dosya adını bir kez üretir.
- Belge biçim kuralları: yazı boyutu 10 ile 18 punto arasında (belge başlığı 18);
  bir sayfaya sığan kod bloğu, diyagram ve tablo sayfalar arasında bölünmez; dik
  sayfaya sığmayan diyagram yatay sayfaya alınır (`tools/odt-sayfa-duzeni.py`,
  kalite kapısında denetlenir).
- Her belgenin sonunda o belgede kullanılan takma adların tablosu
  (`tools/belge-takma-ad-eki.py`; takma ad şablonundan üretilir, kalite kapısında
  denetlenir).
- Belgelerin dili baştan sona gözden geçirildi: yabancı ve iç jargon ifadeler
  (örnek: "yeşil saha" yerine "sıfırdan kurulum") düz Türkçeyle yazıldı.
- Belgeler Türkçe ve İngilizce, Markdown ve ODT olarak; çalışan sisteme yük
  bindiren ya da kesinti üreten işlemler için açık uyarılarla.
