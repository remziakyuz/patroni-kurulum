#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Linux Destek Ekibi, Remzi AKYUZ
"""Ansible tuzak denetçisi — AYNI TUZAĞA İKİNCİ KEZ DÜŞMEMEK İÇİN.

Bu projede canlı koşumlarda ya da denetimlerde daha önce gerçekten yaşanmış hataları (tuzakları)
statik olarak arar.
Hepsi SESSİZ hatalardır: koşum "başarılı" görünür, sonuç yanlış olur.

  T1  Kabuk bloğunda DENGESİZ TIRNAK
      `shell: |` bloğundaki bir YORUM satırında tek kesme işareti
      (ör. "RTC'ye") ansible argüman ayırıcısını bozar:
        ERROR! failed at splitting arguments, either an unbalanced
        jinja2 block or quotes
      Hata satır numarası vermez, blok başını gösterir.
      (Örnek: preflight zaman kontrolü ve infra_health)

  T2  delegate_to görevinde inventory_hostname
      Görev başka düğüme delege edilirken `inventory_hostname` DELEGE
      EDİLEN değil ÇAĞIRAN host'tur. Rapora "localhost" yazılır.
      Doğrusu: `item` (loop) ya da hedefi açıkça geçirmek.
      (Örnek: teslim belgesi gözcü tablosu)

  T3  Play düzeyinde `connection: local` + `delegate_to`
      Play düzeyindeki `connection: local`, delegasyonu EZER; düğüme
      gitmesi gereken görev controller'da koşar (rc=127 / boş veri).
      (Örnek: ODT üretici ve kesinti ölçümü playbook'ları)

  T4  Kendi komutunu eşleştirme
      `pkill -f "desen"` / `pgrep -f "desen"` komutun KENDİ satırıyla
      eşleşir → kabuk kendini öldürür. Köşeli parantez hilesi gerekir:
      "[d]esen". Aynı sınıf: `journalctl -g` ile kaynak süzgeci (-t/-u/-k)
      olmadan tarama, koşumun kendi komut metnini yakalar.
      (Projede DÖRT kez tekrarlandı: journal taramaları, olay kanıt
       aracı, rc.local doğrulaması, pcp süreç temizliği)

  T5  sshd drop-in sırası
      sshd her anahtar için İLK okunan değeri kullanır; glob sırası
      sözlükseldir. sshd_config.d/ altına 04-ipa.conf'tan SONRA okunan adla
      yazılan dosya, 04-ipa.conf ve 50-redhat.conf'un değerlerini EZEMEZ;
      dosya doğru görünür, ayar etkisizdir.

  T6  Sır işleyen görevde no_log yok
      Parola/sır içeren şablonu (içinde {{ ...pass/password/secret... }})
      işleyen template görevi `diff: false` ya da no_log olmadan --diff
      çıktısında; PGPASSWORD ortam değişkenli görev (kendisinde veya üst
      block'unda) no_log olmadan -vvv / AWX iş çıktısında sırrı basar.
      PGPASSWORD yerine 0600 geçici PGPASSFILE tercih edilir (db_test).

  T6b Sır değişkeni kabuk bloğunun METNİNDE
      Betik 'sh -c' argümanıdır → ps'te görünür; no_log ÖRTMEZ. stdin: +
      'IFS= read -r X' ya da 0600 geçici dosya kullanılır.

  T6c Şablonda (.j2) komut satırına gömülü sır
      Yapılandırmanın çalıştırdığı komut (keepalived 'script "curl -u
      k:{{ parola }}"') her çalışmada argv'ye düşer. curl -K / PGPASSFILE
      ile 0600 dosyadan okunur.

  T7  Kabukta /tmp altında SABİT dosya adı
      Kabuk bloğunda, tek satırlık shell/command'da ya da dest/path/src
      değeri olarak /tmp/<sabit ad> öngörülebilirdir: yerel bir kullanıcı
      dosyayı önceden yaratıp içeriği değiştirebilir (fs.protected_regular
      root'un yazmasını engeller, komut devam ederse saldırganın dosyası
      kullanılır). Doğrusu: mktemp / mktemp -d.

  T8  Ara komutun çıkış kodu YUTULUR (set -e yok)
      `set -o pipefail` yalnız boru hattının içini korur; `set -e` yoksa
      kabuk bloğunun çıkış kodu SON komutundur. Ortadaki bir denetim
      (python `assert`, tek başına `systemctl is-active --quiet`) düşse de
      görev başarılı görünür — retries/until kapısı etkisizleşir.
      Doğrusu: `set -eo pipefail` ya da denetimleri `&&` ile zincirlemek.
      (Örnek: 19-kontrollu-yama sağlık kapılarında yalnız etcd
       sağlığı sayılıyordu; Patroni koşulları etkisizdi)

  T9  Görev ADINDA {{ inventory_hostname }}
      Ansible görev adını play'deki ilk hostla bir kez şablonlar; çok
      hostlu / serial koşuda log her düğüm için İLK hostun adını basar.
      (Örnek: patroni02 yeniden başlarken log
       "patroni01 — yeniden başlat" der — operatörü yanıltır)

  T10 regex_replace geri başvurusunda ÇİFT ters bölü (blok skaler/tırnaksız)
      YAML kaçış işlemez, Jinja bir katman çözer → '\\\\1' motora düz metin
      olarak gider; eşleşme sessizce bozulur. Blok skalerde tek '\\1'.
      (Örnek: güvenlik duvarı temizliği tüm kaynakları silecekti)

  T11 pipefail altında erken çıkan okuyucu + '|| echo varsayılan'
      $(… | grep -m1 …  || echo 0) / $(… | head -1 … || echo 0): grep/head
      erken çıkınca yazan SIGPIPE alır, pipefail boru hattını başarısız sayar
      ve '|| echo' değere İKİNCİ SATIR ekler ("1786469585\n0" → aritmetik
      sözdizimi hatası). Doğrusu: X=$(… | grep -m1 …); X=${X:-0}.
      (Örnek: journald kapasite ölçümü --check koşusunda düştü)

  T12 Yük kuralı: kod/betikte /proc/<pid>/smaps
      (smaps_rollup dahil), 'pidstat -s', 'sos report … --all-logs' → bulgu
      (mmap_lock; sos --all-logs donmaya yol açar). Belgede (.md) smaps geçiyorsa
      aynı belgede 'mmap_lock' uyarısı bulunmalı.
      (Örnek: bellek rehberi uyarısız smaps öneriyordu)

  T13 Ölçek kuralı: sabit saatli OnCalendar (ör. 03:30:00,
      'hourly') ya da RandomizedDelaySec → aynı saate kilitli ya da her gece
      değişen iş. Doğrusu: sunucuya özgü SABİT kaydırma (yuk_sunucu_ozet).
      Gerekçeli istisna: satıra '# T13-istisna: <gerekçe>' yorumu.
      (Örnek: AIDE 03:30+15dk, PG log budama 03:20)

  T15 Yük kuralı: 'needs-restarting' -r/--reboothint olmadan (seçeneksiz
      ya da -s/-u) her sürecin /proc/<pid>/smaps dosyasını okur (mmap_lock,
      büyük bellekli PostgreSQL). -r yalnız RPM veritabanını okur.
      Gerekçeli istisna: satıra '# T15-istisna: <gerekçe>'.

  T16 Yığın dışlama: tüm sistemi güncelleyen dnf görevi (name: "*",
      state: latest) 'exclude' içinde yama_yigin_haric kullanmalı; yoksa
      patroni RPM'i try-restart ile lideri switchover'sız yeniden başlatır,
      sürüme kilitli gruplar (patroni + patroni-etcd + python3.12) ayrışır.
      Gerekçeli istisna: görevde '# T16-istisna: <gerekçe>'.

  T17 Çıkış kodu komut ikamesinden SONRA okunuyor: aynı satırda '$(...)' ya da
      ters tırnak, ardından '$?'. Kabuk soldan sağa genişletir; '$?' önceki
      komutun değil İKAMENİN çıkış kodunu verir (çoğunlukla 0). Örnek:
      echo "BITIS $(date) rc=$?"  -> her zaman rc=0. Doğrusu: önce 'rc=$?',
      sonra yazdır. Gerekçeli istisna: satıra '# T17-istisna: <gerekçe>'.
      (Örnek: hatalı koşu günlüğe rc=0 yazıldı)

  T18 AIDE:
      a) Sistemi değiştiren her playbook (playbooks/[0-9]*.yml) İLK play olarak
         ortak/aide-onay-baslangic.yml'yi, SON play olarak ortak/aide-onay-isareti.yml'yi
         içe alır (YAML ayrıştırılır) ya da AIDE_ONAY_MUAF listesinde gerekçesiyle durur. Yeni playbook bu karar verilmeden kapıdan geçmez.
         (Eski hali: tek başına koşulan playbook'lar tabanı güncellemiyor,
          ertesi gece meşru değişiklik kalıcı kırmızı alarm üretiyordu.)
      b) 'aide --init/--update/--check' koşan her Ansible görevi 'throttle: 1'
         taşır (tam okuma aynı anda tek sunucuda).

Kullanım:  tools/ansible-tuzak-denetle.py [dizin ...]   (varsayılan: proje kökü)
Çıkış kodu: 0 temiz · 1 bulgu var
"""
import os
import re
import sys

BLOK = re.compile(r"ansible\.builtin\.(shell|command):\s*[|>]|^\s+cmd:\s*[|>]")
# copy/template ile yazılıp sonra ÇALIŞTIRILAN betik: `content: |` + #! satırı
BETIK_BLOK = re.compile(r"^\s+content:\s*[|>]")
GOREV_BAS = re.compile(r"^\s*-\s+name:")


def _kabuk_bloklari(satirlar, betikler=False):
    """(baslangic_satiri, taban_girinti, [satirlar]) üretir.

    betikler=True: `content: |` ile başlayan ve ilk satırı #! olan gömülü
    betikleri de kabuk bloğu sayar (T7 — betik diske yazılıp çalıştırılır).
    T1 bunları taramaz: content değeri ansible argüman ayırıcısından geçmez."""
    icinde, taban, bas, govde = False, 0, 0, []
    for n, s in enumerate(satirlar, 1):
        betik = betikler and BETIK_BLOK.search(s) and n < len(satirlar) \
            and satirlar[n].lstrip().startswith("#!")
        if BLOK.search(s) or betik:
            if icinde:
                yield bas, taban, govde
            icinde, taban, bas, govde = True, len(s) - len(s.lstrip()), n, []
            continue
        if not icinde:
            continue
        if s.strip() and (len(s) - len(s.lstrip())) <= taban:
            yield bas, taban, govde
            icinde, govde = False, []
            continue
        govde.append(s)
    if icinde:
        yield bas, taban, govde


def t1_dengesiz_tirnak(satirlar):
    for bas, _taban, govde in _kabuk_bloklari(satirlar):
        # Çift tırnaklı bölgeler ayırıcı için bütündür → sayımdan düşülür.
        sayac = sum(re.sub(r'"[^"]*"', "", s).count("'") for s in govde)
        if sayac % 2 == 1:
            ornek = next((s.strip() for s in govde if s.lstrip().startswith("#") and "'" in s), "")
            yield bas, "T1 kabuk blogunda TEK sayida tirnak", ornek[:70]


def _gorev_bloklari(satirlar):
    """YAML görevlerini kabaca ayırır: '- name:' satırından sonrakine kadar."""
    bas, govde = None, []
    for n, s in enumerate(satirlar, 1):
        if GOREV_BAS.match(s):
            if bas is not None:
                yield bas, govde
            bas, govde = n, [s]
            continue
        if bas is not None:
            govde.append(s)
    if bas is not None:
        yield bas, govde


def t2_delege_inventory_hostname(satirlar):
    for bas, govde in _gorev_bloklari(satirlar):
        # Yorum satırları sayılmaz: açıklamada 'inventory_hostname' geçmesi
        # tuzak değildir (yoksa denetçi kendi uyarı notunu yakalar).
        metin = "".join(x for x in govde if not x.lstrip().startswith("#"))
        if "delegate_to:" not in metin:
            continue
        # delegate_to: localhost zararsızdır (zaten çağıran bağlam).
        if re.search(r"delegate_to:\s*localhost\s*$", metin, re.M):
            continue
        if "inventory_hostname" in metin:
            yield bas, "T2 delegate_to gorevinde inventory_hostname", "item kullanin"


def t3_connection_local_delegate(satirlar):
    metin = "".join(satirlar)
    for blok in re.split(r"\n(?=- name:.*\n\s+hosts:)", metin):
        # include_role/import_role de sayılır: delege eden görev ROLÜN
        # İÇİNDE olabilir; play dosyasında 'delegate_to' görünmez.
        # (Örnek: 14-kesinti-olcumu.yml rapor play'i — rapor_yayin rolü
        #  delegasyonu kendi içinde yapıyor.)
        if re.search(r"^\s+hosts:\s*localhost", blok, re.M) \
           and re.search(r"^\s+connection:\s*local", blok, re.M) \
           and re.search(r"delegate_to:|include_role:|import_role:", blok):
            ilk = blok.strip().split("\n")[0]
            yield 0, "T3 play'de connection: local + delegate_to", ilk[:60]


def t4_kendi_komutunu_eslestirme(satirlar):
    for n, s in enumerate(satirlar, 1):
        d = s.strip()
        if d.startswith("#"):
            continue
        m = re.search(r"\b(pkill|pgrep)\s+[-a-z]*f[a-z]*\s+[\"']?([^\"'\s|;]+)", d)
        if m and "[" not in m.group(2):
            yield n, "T4 pkill/pgrep -f deseni kendi komutuyla eslesir", m.group(0)[:60]
        if "journalctl" in d and (" -g " in d or "--grep" in d):
            if not re.search(r"\s-(t|u|k)\s|--identifier|--unit", d):
                yield n, "T4 journalctl taramasinda kaynak suzgeci (-t/-u/-k) yok", d[:60]


def t5_sshd_dropin_sirasi(satirlar, _yol):
    # glob sırası SÖZLÜKSELDİR (100-x < 50-y): sayısal değil, ad karşılaştırılır.
    # 04-ipa.conf'tan sonra okunan her dosya onun GSSAPI/Kbd değerini ezemez.
    for n, s in enumerate(satirlar, 1):
        d = s.strip()
        if d.startswith("#"):
            continue
        m = re.search(r"sshd_config\.d/([\w.-]+\.conf)", d)
        if m and re.match(r"(dest|path):", d) and m.group(1) >= "04-ipa.conf":
            if "state: absent" in "".join(satirlar[n:n + 3]):
                continue  # eski adı temizleyen görev
            yield n, "T5 sshd drop-in 04-ipa.conf'tan sonra okunur: ayarlari ezilir", m.group(0)


# pgpass: dosya YOLU (ör. _sonda_pgpass.path) — sır değil.
SIR_SABLON = re.compile(r"\{\{[^}]*(?<!pg)(pass|password|secret)(?!\w*_auth\b)[^}]*\}\}", re.I)


def _sablon_sir_iceriyor(yol, src):
    """Rol templates/ altındaki şablon sır değişkeni içeriyor mu?"""
    parca = yol.split(os.sep)
    if "roles" not in parca:
        return False
    kok = os.sep.join(parca[:parca.index("roles") + 2])
    tam = os.path.join(kok, "templates", src)
    try:
        metin = open(tam, encoding="utf-8").read()
    except OSError:
        return False
    # İfade içindeki TIRNAKLI SABİTLER değişken adı değildir: rapor şablonunda
    # selectattr('durum','equalto','PASS') sır sayılıyordu (yanlış pozitif).
    # Sabitler boşaltılıp sonra aranır.
    ifadeler = re.findall(r"\{\{[^}]*\}\}", metin)
    return any(SIR_SABLON.search(re.sub(r"'[^']*'|\"[^\"]*\"", "''", x)) for x in ifadeler)


def _girinti(s):
    return len(s) - len(s.lstrip())


def _ust_blokta_no_log(satirlar, n):
    """n. satırdaki görevin üst block'larından biri no_log: true mu?"""
    g = _girinti(satirlar[n - 1])
    for i in range(n - 2, -1, -1):
        s = satirlar[i]
        if not s.strip() or s.lstrip().startswith("#"):
            continue
        if _girinti(s) < g and GOREV_BAS.match(s):
            g = _girinti(s)
            for b in satirlar[i + 1:n]:
                if _girinti(b) <= g and b.strip():
                    break
                if re.match(r"\s*block:", b):
                    break
                if re.match(r"\s*no_log:\s*true", b):
                    return True
    return False


def t6_sir_no_log(satirlar, yol):
    for bas, govde in _gorev_bloklari(satirlar):
        metin = "".join(g for g in govde if not g.lstrip().startswith("#"))
        if re.search(r"no_log:\s*true", metin):
            continue
        # Gerçek sızıntı deseni: PGPASSWORD'e Jinja ifadesi doğrudan yazılmış
        # (betik metnine gömülü → ps/-vvv). stdin'den 'read' ile okunan ya da
        # "$DEGISKEN"den atanan PGPASSWORD sızıntı değildir.
        sir = bool(re.search(r"PGPASSWORD\s*[=:]\s*[\"']?\{\{", metin))
        diff_kapali = re.search(r"diff:\s*false", metin)
        # Şablonda sızıntı yolu --diff'tir (modül argümanı yalnız yol taşır):
        # diff: false yeterli ve validate hata iletisini gizlemez.
        if re.search(r"^\s*(ansible\.builtin\.)?template:", metin, re.M):
            m = re.search(r"^\s+src:\s*[\"']?([^\s\"']+)", metin, re.M)
            if m and _sablon_sir_iceriyor(yol, m.group(1)) and not diff_kapali:
                sir = True
        # copy content: içinde sır değişkeni — içerik hem --diff'te hem
        # -vvv modül argümanında görünür; yalnız no_log korur.
        if re.search(r"^\s*(ansible\.builtin\.)?copy:", metin, re.M):
            m = re.search(r"^\s+content:(.*?)(?=^\s+\w+:|\Z)", metin, re.M | re.S)
            if m and SIR_SABLON.search(m.group(1)):
                sir = True
        if sir and not _ust_blokta_no_log(satirlar, bas):
            yield bas, "T6 sir isleyen gorevde no_log yok", satirlar[bas - 1].strip()[:60]


TMP_SABIT = re.compile(r"(?:^|[\s\"'=>(:])(/tmp/[A-Za-z0-9_.-]+)")


def t6b_sir_betik_metninde(satirlar, _yol):
    """Sır değişkeni kabuk bloğunun METNİNDE: betik 'sh -c' argümanıdır →
    çalıştığı süre boyunca ps'te görünür; no_log bunu ÖRTMEZ (yalnız
    Ansible çıktısını gizler). Doğrusu: stdin: + 'IFS= read -r X' ya da
    0600 geçici dosya."""
    for bas, _taban, govde in _kabuk_bloklari(satirlar):
        for k, s in enumerate(govde, bas + 1):
            if s.lstrip().startswith("#"):
                continue
            m = SIR_SABLON.search(s)
            if m:
                yield k, "T6b sir kabuk metninde (ps'te gorunur) — stdin: kullanin", m.group(0)[:50]


def t7_tmp_sabit_ad(satirlar, _yol):
    # Satır başına: aynı blokta mktemp geçmesi ikinci bir sabit adı aklamaz.
    for bas, _taban, govde in _kabuk_bloklari(satirlar, betikler=True):
        for k, s in enumerate(govde, bas + 1):
            if s.lstrip().startswith("#") or "mktemp" in s:
                continue
            m = TMP_SABIT.search(s)
            if m:
                yield k, "T7 /tmp altinda sabit dosya adi (mktemp kullanin)", m.group(1)
    for n, s in enumerate(satirlar, 1):
        d = s.strip()
        if d.startswith("#"):
            continue
        # Tek satırlık shell/command ve dosya hedefi olarak /tmp/<sabit>
        if re.match(r"(ansible\.builtin\.)?(shell|command|cmd):\s*[^|>\s]", d) \
                or re.match(r"(dest|path|src):\s", d):
            m = TMP_SABIT.search(d)
            if m:
                yield n, "T7 /tmp altinda sabit dosya adi (mktemp kullanin)", m.group(1)


def t8_ara_cikis_kodu_yutulur(satirlar, _yol):
    for bas, _taban, govde in _kabuk_bloklari(satirlar):
        komut = [(k, x.strip()) for k, x in enumerate(govde, bas + 1)
                 if x.strip() and not x.strip().startswith("#")]
        if not komut or any(re.search(r"\bset\s+-[a-zA-Z]*e", x) for _, x in komut):
            continue
        son = komut[-1][1]
        python_sonda = son.endswith(("'", '"')) or re.match(r"^[A-Z_]*EOF$", son)
        for i, (k, x) in enumerate(komut[:-1]):
            ara_assert = re.match(r"^assert\s", x) and not python_sonda
            yalniz_is_active = re.match(r"^systemctl\s+is-active\s+--quiet\s+\S+\s*$", x)
            if ara_assert or yalniz_is_active:
                yield k, "T8 ara denetimin cikis kodu yutulur (set -e yok; son komut sayilir)", x[:60]
                break


def t9_gorev_adinda_host(satirlar):
    """Görev adında inventory_hostname: Ansible görev adını play'deki İLK
    hostun değişkenleriyle BİR KEZ şablonlar — çok hostlu/serial koşuda log
    her düğüm için ilk hostun adını basar (örnek: patroni02 yeniden
    başlarken log 'patroni01 — yeniden başlat' der).
    Host adı zaten sonuç satırında yazılır; ada koymayın."""
    # Yalnız GÖREV düzeyi '- name:' (liste öğesi); 'add_host: name: ...' gibi
    # modül parametreleri meşrudur (yanlış pozitif olurdu). Filtreli
    # biçimler ve hosta özgü diğer değişkenler de yakalanır.
    # Hosta özgü KAYITLI değer de yakalanır —
    # register/set_fact ile üretilen '_x.alan' biçimi ve '.stdout'/'.rc'/'.stdout_lines'
    # alanları (ör. "DNS durumu: {{ _res.con }}", "{{ _chrony_kaynak.stdout }}").
    # Döngü değişkeni gibi noktasız özel adlar ('{{ _olay }}') hosta özgü
    # sayılmaz ve yakalanmaz.
    desen = re.compile(r"^\s*-\s+name:.*\{\{[^}]*(\b(inventory_hostname|inventory_hostname_short"
                       r"|node_name|ansible_host|ansible_hostname|ansible_fqdn|hostvars)\b"
                       r"|\b_\w+\.\w+|\.(stdout|stdout_lines|stderr|rc)\b)")
    for n, s in enumerate(satirlar, 1):
        if desen.match(s):
            yield n, "T9 gorev adinda host degiskeni (ilk hostla sablonlanir — log yaniltir)", s.strip()[:60]


def t10_regex_geri_basvuru_cift_kacis(satirlar):
    """Blok skalerde (>-, |) ya da tırnaksız YAML değerinde regex_replace geri
    başvurusu ÇİFT ters bölüyle ('\\\\1'): YAML kaçış işlemez, Jinja bir katman
    çözer → düzenli ifade motoruna '\\1' değil düz metin gider; eşleşme
    SESSİZCE bozulur. Doğrusu blok skalerde tek ters bölü ('\\1'); çift ters
    bölü yalnız ÇİFT TIRNAKLI YAML değerinde doğrudur. (Örnek: güvenlik
    duvarı temizliği TÜM kaynakları 'fazla' saydı — kuru koşu yakaladı)"""
    for n, s in enumerate(satirlar, 1):
        d = s.strip()
        if d.startswith("#") or re.search(r':\s*"', s):
            continue
        # 'regex_replace(' ve map('regex_replace', ...) biçimlerinin ikisi de;
        # desen içindeki ')' aralığı kesmesin diye satır bazlı arama.
        if re.search(r"regex_replace.*'[^']*\\\\[0-9g]", s):
            yield n, "T10 regex_replace geri basvurusu cift ters bolu (blok skalerde tek '\\1' olmali)", d[:60]


def t11_pipefail_erken_okuyucu_varsayilan(satirlar):
    """pipefail açık kabuk bloğunda $(… | grep -m1|head … || echo …): erken
    çıkan okuyucu yazanı SIGPIPE ile öldürür, boru hattı başarısız sayılır ve
    '|| echo' çıktıya ikinci satır ekler (örnek: journald ölçümü)."""
    # Erken çıkan okuyucular: grep -m1, head, sed -n 1p / 1q, awk …exit.
    desen = re.compile(r"\|\s*(grep\s+[^|]*-m\s*1\b|grep\s+-m1\b|head\b|sed\s+-n\s*['\"]?1[pq]|sed\s+['\"]?1q|awk\b[^|]*\bexit\b)"
                       r"[^|]*(\|[^|]+)*\|\|\s*(echo|printf)\b")
    # grep -c eşleşme yokken "0" BASAR ve 1 döner: '|| echo 0' pipefail
    # olmadan da ikinci satır ekler (örnek: AIDE kapsam sayımı).
    # Hem $(grep -c …) hem borulu "… | grep -c … || echo" biçimi.
    grepc = re.compile(r"(\$\(\s*|\|\s*)grep\s+(-[a-zA-Z]*c[a-zA-Z]*|--count)\b[^|)]*\|\|\s*(echo|printf)\b")
    for bas, _taban, govde in _kabuk_bloklari(satirlar):
        pf = any(re.search(r"\bset\s+-[a-zA-Z]*o\s+pipefail|\bpipefail\b", x) for x in govde)
        for k, x in enumerate(govde, bas + 1):
            if x.strip().startswith("#"):
                continue
            if pf and desen.search(x):
                yield k, "T11 pipefail + erken okuyucu (grep -m1/head) + '|| echo' → cift satir", x.strip()[:60]
            elif grepc.search(x):
                yield k, "T11 grep -c zaten 0 basar; '|| echo' ikinci satir ekler", x.strip()[:60]


YUK_KOD = re.compile(r"/smaps|smaps_rollup|\bpidstat\b[^\n]*\s-s\b|\bsos(report|\s+report)\b[^\n]*--all-logs")
SABIT_TAKVIM = re.compile(r"OnCalendar\s*=\s*(hourly|daily|weekly|(\S+\s+)?\*-\*-\*\s+[0-9*]{1,2}:[0-9]{2}(:[0-9]{2})?)\s*$")


def t12_yuk_kurali_kod(satirlar, _yol=None):
    """Kod/betik/şablonda smaps, pidstat -s, sos --all-logs (yorum satırı hariç)."""
    for n, s in enumerate(satirlar, 1):
        d = s.strip()
        if not d or d.startswith(("#", "{#", ";")):
            continue
        if YUK_KOD.search(d):
            yield n, "T12 yuk kurali: smaps/pidstat -s/sos --all-logs (mmap_lock, donma)", d[:60]


def t13_sabit_takvim(satirlar, _yol=None):
    """Sabit saatli OnCalendar ya da RandomizedDelaySec (ölçek kuralı)."""
    for n, s in enumerate(satirlar, 1):
        d = s.strip()
        if d.startswith("#") or "T13-istisna" in d:
            continue
        if "{{" in d:
            continue  # şablonla hesaplanan saat (kaydırma) — kural dışı
        if SABIT_TAKVIM.search(d):
            yield n, "T13 olcek kurali: sabit saatli OnCalendar (tum sunucular ayni dakikada)", d[:60]
        elif re.match(r"minute:\s*[\"']?[0-9]+[\"']?\s*$", d) and any(
                "cron:" in x for x in satirlar[max(0, n - 8):n]):
            yield n, "T13 olcek kurali: cron sabit dakika (tum sunucular ayni dakikada)", d[:60]
        elif re.search(r"^RandomizedDelaySec\s*=", d):
            yield n, "T13 olcek kurali: RandomizedDelaySec (her gece degisen gecikme; sabit kaydirma kullanin)", d[:60]


def t14_reboot_komutu(satirlar):
    """ansible.builtin.reboot reboot_command'sız: 'shutdown -r 0' sudo use_pty
    altında oturumu komut dönmeden keser -> "Reboot command failed: Shared
    connection closed" (düğüm yeniden başlamıştır; PCI-DSS imajında görülür).
    --no-wall da şart: yayın iletisi boot_id okumasına karışır."""
    for bas, govde in _gorev_bloklari(satirlar):
        metin = "\n".join(govde)
        if re.search(r"^\s*(ansible\.builtin\.)?reboot:\s*$", metin, re.M) \
                and "T14-istisna" not in metin:
            if "reboot_command:" not in metin:
                yield bas, "T14 reboot_command yok (systemd-run --on-active ile devredin)", govde[0].strip()[:60]
            elif "--no-wall" not in metin:
                # Yayın iletisi use_pty terminaline düşüp boot_id okumasını bozar
                yield bas, "T14 reboot_command'da --no-wall yok (yayin iletisi boot_id okumasini bozar)", govde[0].strip()[:60]


def t15_needs_restarting(satirlar, _yol=None):
    """needs-restarting -r'siz (smaps okur). Görev adı ve 'which' hariç."""
    for n, s in enumerate(satirlar, 1):
        d = s.strip()
        # ters bölü ile sürdürülen satırlar birleştirilir (needs-restarting \ -s)
        k = n
        while d.endswith("\\") and k < len(satirlar):
            d = d[:-1] + " " + satirlar[k].strip()
            k += 1
        if not d or d.startswith(("#", "{#")) or "T15-istisna" in d:
            continue
        if re.match(r"^-?\s*name:", d) or re.search(r"\b(which|command\s+-v)\s+needs-restarting", d):
            continue
        if re.search(r"(?<![\w-])needs-restarting\b", d) \
                and not re.search(r"needs-restarting\s+(-r|--reboothint)\b", d):
            yield n, "T15 yuk kurali: needs-restarting -r'siz (her surecin smaps'ini okur)", d[:60]


def t17_cikis_kodu_ikameden_sonra(satirlar, _yol=None):
    """Aynı satırda komut ikamesinden sonra okunan $? ikamenin kodudur."""
    for n, s in enumerate(satirlar, 1):
        d = s.strip()
        if not d or d.startswith(("#", "{#")) or "T17-istisna" in d:
            continue
        # ikame ile $? arasında komut ayırıcı (; & |) varsa $? ayrı bir komutun
        # kodudur ("x=$(komut); rc=$?" DOĞRUDUR) - yalnız aynı komut içindeki okunur.
        if re.search(r"(\$\([^()]*\)|`[^`]+`)[^;&|]*\$\?", d):
            yield n, "T17 $? komut ikamesinden sonra okunuyor (ikamenin kodunu verir)", d[:60]


def t16_yigin_dislama(satirlar):
    """Tüm sistemi güncelleyen dnf görevi yama_yigin_haric dışlaması kullanmalı."""
    for bas, govde in _gorev_bloklari(satirlar):
        metin = "\n".join(govde)
        if "T16-istisna" in metin:
            continue
        modul = re.search(r"^\s*(ansible\.builtin\.)?(dnf|yum|package):\s*$", metin, re.M)
        yildiz = re.search(r"^\s*name:\s*\[?\s*[\"']?\*[\"']?\s*\]?\s*$", metin, re.M) \
            or re.search(r"^\s*name:\s*$\n^\s*-\s*[\"']?\*[\"']?\s*$", metin, re.M)
        enson = re.search(r"^\s*state:\s*[\"']?latest[\"']?\s*$", metin, re.M)
        dislama = re.search(r"^\s*exclude:.*(yama_haric_tum|yama_yigin_haric)", metin, re.M)
        if modul and yildiz and enson and not dislama:
            yield bas, "T16 tum sistem dnf guncellemesi yigin dislamasiz (yama_yigin_haric)", govde[0].strip()[:60]
            continue
        # kabukta paket adsız 'dnf update/upgrade' (tüm sistem) dışlamasız
        for s in govde:
            d = s.strip()
            if d.startswith("#"):
                continue
            m = re.search(r"\b(dnf|yum)\s+((-\S+\s+)*)(update|upgrade)\b([^;&|\n]*)", d)
            if m and "--exclude" not in d and "--assumeno" not in d \
                    and not re.search(r"[\w*'\"]", re.sub(r"(^|\s)-\S+", " ", m.group(5))):
                yield bas, "T16 kabukta tum sistem dnf update yigin dislamasiz", d[:60]
                break


def t12_belge(metin):
    """Belgede smaps geçiyorsa mmap_lock uyarısı da olmalı."""
    if re.search(r"smaps", metin) and "mmap_lock" not in metin:
        yield 0, "T12 belge: smaps geciyor ama mmap_lock uyarisi yok (kural 1)", ""


KURALLAR = (t1_dengesiz_tirnak, t2_delege_inventory_hostname,
            t3_connection_local_delegate, t4_kendi_komutunu_eslestirme,
            t9_gorev_adinda_host, t10_regex_geri_basvuru_cift_kacis,
            t11_pipefail_erken_okuyucu_varsayilan, t14_reboot_komutu,
            t16_yigin_dislama)
YOLLU_KURALLAR = (t5_sshd_dropin_sirasi, t6_sir_no_log, t6b_sir_betik_metninde,
                  t7_tmp_sabit_ad, t8_ara_cikis_kodu_yutulur,
                  t12_yuk_kurali_kod, t13_sabit_takvim, t15_needs_restarting,
                  t17_cikis_kodu_ikameden_sonra)


def dosyayi_tara(yol):
    satirlar = open(yol, encoding="utf-8", errors="ignore").read().split("\n")
    satirlar = [s + "\n" for s in satirlar]
    for kural in KURALLAR:
        yield from kural(satirlar)
    for kural in YOLLU_KURALLAR:
        yield from kural(satirlar, yol)


KOMUT_SATIRI = re.compile(r"\b(curl|wget|psql|mysql|sshpass|pg_dump|pg_basebackup)\b|^\s*script\s+\"")


def t6c_sablonda_komut_satiri_sirri(satirlar):
    """Şablonda (.j2) komut satırına gömülü sır: yapılandırmanın ÇALIŞTIRDIĞI
    komut (ör. keepalived vrrp_script 'script "curl -u k:{{ parola }}"')
    her çalışmada süreç argv'sine düşer. Kimlik 0600 dosyadan (curl -K,
    PGPASSFILE) okunmalı."""
    for n, s in enumerate(satirlar, 1):
        d = s.strip()
        if d.startswith(("#", "!", ";", "{#")):
            continue
        if KOMUT_SATIRI.search(d) and SIR_SABLON.search(d):
            yield n, "T6c sablonda komut satirina gomulu sir (argv'de gorunur)", d[:60]


# T18a: işaret play'i GEREKMEYEN playbook'lar ve gerekçeleri
AIDE_ONAY_MUAF = {
    "00-preflight.yml": "yalniz okur",
    "05-db-test.yml": "yalniz veritabani icinde yazar (AIDE kapsami disi)",
    "06-health-report.yml": "yalniz okur",
    "13-stack-manifest.yml": "tabani kendisi gunceller ve isareti siler",
    "14-kesinti-olcumu.yml": "sonda /var/tmp altinda (AIDE kapsami disi)",
    "15-pki-kalici.yml": "yalniz denetleyicide",
    "16-teslim-belgeleri.yml": "yalniz denetleyicide",
    "17-bellek-tatbikati.yml": "dosya yazmaz (bellek baskisi)",
    "18-etcd-geri-yukleme-tatbikati.yml": "yalniz /var/tmp ve etcd verisi (kapsam disi)",
    "19-kontrollu-yama.yml": "tabani kendisi gunceller ve isareti siler",
    "22-grafana-izleme.yml": "kume sunucusunda yalniz okur; izleme sunuculari bu projenin AIDE'sinde degil",
    "23-aide-taban-guncelle.yml": "tabani kendisi gunceller ve isareti siler",
}


def t18_aide(kok):
    """T18a işaret play'i / muafiyet; T18b AIDE taraması koşan görevde throttle 1."""
    pdir = os.path.join(kok, "playbooks")
    if not os.path.isdir(pdir):
        return
    for d in sorted(os.listdir(pdir)):
        if not re.match(r"^[0-9].*\.yml$", d):
            continue
        # YAML ayrıştırılır (yorum satırındaki yol sayılmaz): ilk öğe başlangıç,
        # son öğe işaret play'i olmalı.
        try:
            import yaml
            belge = yaml.safe_load(open(os.path.join(pdir, d), encoding="utf-8")) or []
        except Exception as e:  # ayrıştırılamayan dosyayı sözdizimi katmanı yakalar
            yield f"playbooks/{d}", 0, f"T18a YAML ayristirilamadi: {str(e)[:40]}"
            continue

        def _imp(o):
            return (o or {}).get("ansible.builtin.import_playbook") or (o or {}).get("import_playbook") or ""

        alanlar = [_imp(o) for o in belge if isinstance(o, dict)]
        var = any(a.endswith("ortak/aide-onay-isareti.yml") for a in alanlar)
        if d in AIDE_ONAY_MUAF:
            if var:
                yield f"playbooks/{d}", 0, "T18a hem isaret play'i var hem muafiyet listesinde (birini kaldirin)"
            continue
        if not alanlar or not alanlar[-1].endswith("ortak/aide-onay-isareti.yml"):
            yield f"playbooks/{d}", 0, "T18a son play ortak/aide-onay-isareti.yml degil ve muafiyet listesinde degil"
        if not alanlar or not alanlar[0].endswith("ortak/aide-onay-baslangic.yml"):
            yield f"playbooks/{d}", 0, "T18a ilk play ortak/aide-onay-baslangic.yml degil (isaret araligi baslangici yok)"
    for dizin, _alt, dosyalar in os.walk(kok):
        if any(p in dizin for p in (".git", "collections", "reports", "logs", "molecule", "arsiv")):
            continue
        for d in dosyalar:
            if not d.endswith((".yml", ".yaml")):
                continue
            yol = os.path.join(dizin, d)
            satirlar = open(yol, encoding="utf-8", errors="ignore").read().split("\n")
            for bas, govde in _gorev_bloklari(satirlar):
                metin = "\n".join(x for x in govde if not x.strip().startswith("#"))
                # Ansible'ın KOŞTURDUĞU tarama (copy/template ile yazılan betik metni değil)
                if not re.search(r"aide\s+--(init|update|check)\b", metin) \
                        or not re.search(r"^\s*(ansible\.builtin\.)?(shell|command):", metin, re.M):
                    continue
                m = re.search(r"^\s*throttle:\s*([^#\n]+?)\s*(#.*)?$", metin, re.M)
                if not m or m.group(1).strip("\"'") != "1":
                    yield os.path.relpath(yol, kok), bas, "T18b AIDE taramasi kosan gorevde 'throttle: 1' yok (ayni anda tek sunucu)"


def main(hedefler):
    toplam = 0
    kok = hedefler[0]
    for hedef in hedefler:
        for dizin, _alt, dosyalar in os.walk(hedef):
            # molecule/: birim testi iskelesi — her şey bilerek localhost'ta
            # koşar, gerçek delegasyon hedefi yoktur (yanlış pozitif kaynağı).
            if any(p in dizin for p in (".git", "collections", "reports",
                                        "logs", "molecule")):
                continue
            for d in sorted(dosyalar):
                yol = os.path.join(dizin, d)
                if d.endswith(".j2"):
                    satirlar = open(yol, encoding="utf-8", errors="ignore").read().split("\n")
                    bulgular = list(t6c_sablonda_komut_satiri_sirri(satirlar)) \
                        + list(t12_yuk_kurali_kod(satirlar)) + list(t13_sabit_takvim(satirlar)) \
                        + list(t15_needs_restarting(satirlar))
                elif d.endswith((".yml", ".yaml")):
                    bulgular = dosyayi_tara(yol)
                elif d.endswith(".sh"):
                    satirlar = open(yol, encoding="utf-8", errors="ignore").read().split("\n")
                    bulgular = list(t12_yuk_kurali_kod(satirlar)) + list(t13_sabit_takvim(satirlar)) \
                        + list(t15_needs_restarting(satirlar))
                elif d.endswith(".md") and "arsiv" not in dizin \
                        and not d.startswith(("CHANGELOG", "kalite-", "gelistirme-", "iyilestirme_")):
                    # tarihçe/defter/rapor metinleri hariç: yalnız operasyonel belgeler
                    bulgular = t12_belge(open(yol, encoding="utf-8", errors="ignore").read())
                else:
                    continue
                for n, kural, ornek in bulgular:
                    rel = os.path.relpath(yol, kok)
                    yer = f"{rel}:{n}" if n else rel
                    print(f"{yer}: {kural}" + (f" -> {ornek}" if ornek else ""))
                    toplam += 1
    for rel, n, kural in t18_aide(kok):
        print((f"{rel}:{n}" if n else rel) + f": {kural}")
        toplam += 1
    print(f"ansible tuzak denetimi: {toplam} bulgu")
    return 1 if toplam else 0


if __name__ == "__main__":
    kok = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    sys.exit(main(sys.argv[1:] or [kok]))
