#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Linux Destek Ekibi, Remzi AKYUZ
# =====================================================================
#  belge-takma-ad-eki.py - belgelerin sonuna "kullanilan takma adlar" tablosu
#
#  Kural (kullanici karari, 2026-12-08): bir belgede gecen her takma ad
#  (ornek: etcd-health, pt-list) belgenin sonunda, calistirdigi komutla
#  birlikte tablo halinde verilir.
#
#  Kaynak: roles/admin_aliases/templates/patroni-aliases.sh.j2 (tek dogru
#  kaynak). Tablo elle yazilmaz; bu arac uretir ve iki isaret satiri
#  arasinda tutar. Belge ya da sablon degisince yeniden calistirilir.
#
#  Kullanim:
#    tools/belge-takma-ad-eki.py            # denetle (bayat ek varsa cikis 1)
#    tools/belge-takma-ad-eki.py --yaz      # ekleri yaz / guncelle
#  Yalniz standart kitaplik kullanir; yalniz depo dosyalarini okur.
# =====================================================================
import glob
import os
import re
import sys
import textwrap

KOK = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SABLON = os.path.join(KOK, "roles/admin_aliases/templates/patroni-aliases.sh.j2")
BAS = "<!-- takma-ad-eki: bu bolumu tools/belge-takma-ad-eki.py uretir, elle duzenlemeyin -->"
SON = "<!-- takma-ad-eki: son -->"

GRUP_EN = {
    "Küme Durumu": "Cluster status",
    "Yapılandırma": "Configuration",
    "Leader / Switchover / Bakım": "Leader / switchover / maintenance",
    "Servis Yönetimi": "Service management",
    "Log": "Logs",
    "Watchdog": "Watchdog",
    "Yönetim komutları": "Management commands",
    "REST API": "REST API",
    "Bağlantı": "Connection",
    "Replikasyon": "Replication",
    "Bağlantılar": "Connections",
    "Yavaş Sorgular / pg_stat_statements": "Slow queries / pg_stat_statements",
    "Kilitler": "Locks",
    "Boyutlar": "Sizes",
    "Cache / Performans": "Cache / performance",
    "Bakım: Bloat / Vacuum / Wraparound": "Maintenance: bloat / vacuum / wraparound",
    "Checkpoint / Ayarlar": "Checkpoint / settings",
    "Aksaklık Tespiti": "Troubleshooting",
    "Güvenlik": "Security",
    "etcd": "etcd",
    "HAProxy": "HAProxy",
    "PgBouncer": "PgBouncer",
    "Keepalived": "Keepalived",
    "pgBackRest": "pgBackRest",
    "Genel": "General",
    "Sistem Kaynakları": "System resources",
    "Yerel Servisler": "Local services",
    "Küme Genel Görünümü": "Cluster overview",
    "TLS Sertifika Ömrü": "TLS certificate lifetime",
    "Sürümler": "Versions",
    "Tam Tanı": "Full diagnosis",
    "Bağlantı Noktaları Tablosu": "Port table",
}

# Sablondaki bolum basliklarinin belgede kullanilan Turkce karsiliklari
GRUP_TR = {
    "Leader / Switchover / Bakım": "Lider / switchover / bakım",
    "Log": "Günlük",
    "Cache / Performans": "Önbellek / performans",
    "Bakım: Bloat / Vacuum / Wraparound": "Bakım: şişme / vacuum / wraparound",
    "Yavaş Sorgular / pg_stat_statements": "Yavaş sorgular / pg_stat_statements",
    "Checkpoint / Ayarlar": "Checkpoint / ayarlar",
}

METIN = {
    "tr": {
        "baslik": "## Ek: Bu belgede kullanılan takma adlar",
        "giris": ("Takma adlar düğümlerde etkileşimli oturumda tanımlıdır; betik içinde ya da "
                  "`ssh düğüm komut` biçiminde çalışmaz. Tablo, bu belgede geçen her takma adın "
                  "çalıştırdığı komutu gösterir. Bazı takma adlar düğüm türüne göre farklı tanımlanır "
                  "(yük dengeleyicide aynı iş `ssh` ya da REST üzerinden yapılır); tabloda veritabanı "
                  "düğümündeki tanım, yalnız yük dengeleyicide bulunan takma adlar için oradaki tanım "
                  "verilir. `<...>` içindeki değerler kurulumda envanterden doldurulur; `$_PSQL` ve "
                  "`$_PA_SSH` gibi değişkenler takma ad dosyasında tanımlıdır. Tam liste için düğümde "
                  "`infra-help` çalıştırın."),
        "sutun": "| Takma ad | Grup | Çalıştırdığı komut |",
        "islev": "kabuk işlevi (birden çok komut çalıştırır; tanımı `/etc/profile.d` altındaki takma ad dosyasındadır)",
    },
    "en": {
        "baslik": "## Appendix: Aliases used in this document",
        "giris": ("The aliases are defined in interactive sessions on the nodes; they do not work "
                  "inside scripts or in the `ssh node command` form. The table shows the command each "
                  "alias used in this document runs. Some aliases are defined differently per node type "
                  "(on a load balancer the same job is done over `ssh` or REST); the table gives the "
                  "definition on a database node, and for aliases that exist only on a load balancer the "
                  "definition there. Values inside `<...>` are filled in from the inventory at "
                  "installation; variables such as `$_PSQL` and `$_PA_SSH` are defined in the alias file. "
                  "For the full list run `infra-help` on a node."),
        "sutun": "| Alias | Group | Command it runs |",
        "islev": "shell function (runs several commands; defined in the alias file under `/etc/profile.d`)",
    },
}


def sablonu_oku():
    """Takma ad ve islevleri ilk tanimlariyla dondurur: ad -> (komut ya da None, grup)."""
    tanim = {}
    grup = "Genel"
    buyuk = None
    satirlar = open(SABLON, encoding="utf-8").read().split("\n")
    for i, satir in enumerate(satirlar):
        m = re.match(r"^# ── (.*?) ─*$", satir)
        if m:
            grup = re.sub(r"\s*\(.*?\)\s*$", "", m.group(1)).strip()
            grup = re.sub(r"\s*\(.*$", "", grup).strip()
            continue
        if satir.startswith("# ====") and i + 2 < len(satirlar) and satirlar[i + 2].startswith("# ===="):
            buyuk = satirlar[i + 1].lstrip("# ").strip()
            for anahtar in ("etcd", "HAProxy", "PgBouncer", "Keepalived", "pgBackRest"):
                if anahtar.lower() in buyuk.lower().split()[0:3] or buyuk.lower().startswith(anahtar.lower()):
                    grup = anahtar
            continue
        m = re.match(r"^alias ([A-Za-z0-9_-]+)=(.*)$", satir)
        if m:
            ad, deger = m.group(1), m.group(2).strip()
            if ad in tanim:
                continue
            if deger[:1] in "'\"" and deger[-1:] == deger[:1]:
                deger = deger[1:-1]
            deger = deger.replace("'\"'\"'", "'")
            deger = re.sub(r"\{\{\s*([^}]*?)\s*\}\}", r"<\1>", deger)
            tanim[ad] = (deger, grup)
            continue
        m = re.match(r"^([a-z][a-z0-9-]*)\(\) *\{", satir)
        if m and m.group(1) not in tanim:
            tanim[m.group(1)] = (None, grup)
    return tanim


def kullanilanlar(metin, tanim):
    bulunan = []
    for ad in tanim:
        if re.search(r"(?<![A-Za-z0-9_./-])" + re.escape(ad) + r"(?![A-Za-z0-9_-])", metin):
            bulunan.append(ad)
    return sorted(bulunan)


def ek_uret(dil, adlar, tanim):
    t = METIN[dil]
    giris = textwrap.fill(t["giris"], width=100, break_long_words=False, break_on_hyphens=False)
    satirlar = [BAS, "", t["baslik"], "", giris, "", t["sutun"], "|" + "-" * 20 + "|" + "-" * 16 + "|" + "-" * 64 + "|"]
    for ad in adlar:
        komut, grup = tanim[ad]
        if dil == "en":
            grup = GRUP_EN.get(grup, grup)
        else:
            grup = GRUP_TR.get(grup, grup)
        if komut is None:
            hucre = t["islev"]
        else:
            hucre = "`" + komut.replace("|", "\\|") + "`"
        satirlar.append("| `%s` | %s | %s |" % (ad, grup, hucre))
    satirlar += ["", SON]
    return "\n".join(satirlar) + "\n"


def govde_ve_ek(metin):
    i = metin.find(BAS)
    if i < 0:
        return metin.rstrip("\n") + "\n", ""
    return metin[:i].rstrip("\n") + "\n", metin[i:]


def belgeler():
    liste = sorted(glob.glob(os.path.join(KOK, "docs/tr/*.md")) + glob.glob(os.path.join(KOK, "docs/en/*.md")))
    for ad in ("README.md", "README.tr.md"):
        liste.append(os.path.join(KOK, ad))
    return liste


def dil_bul(yol):
    if "/docs/tr/" in yol or yol.endswith(".tr.md"):
        return "tr"
    return "en"


def main():
    yaz = "--yaz" in sys.argv[1:]
    tanim = sablonu_oku()
    bayat = 0
    for yol in belgeler():
        metin = open(yol, encoding="utf-8").read()
        govde, eski = govde_ve_ek(metin)
        adlar = kullanilanlar(govde, tanim)
        yeni = ek_uret(dil_bul(yol), adlar, tanim) if adlar else ""
        hedef = govde + ("\n" + yeni if yeni else "")
        goreli = os.path.relpath(yol, KOK)
        if hedef == metin:
            continue
        if yaz:
            open(yol, "w", encoding="utf-8").write(hedef)
            print("  yazildi: %s (%d takma ad)" % (goreli, len(adlar)))
        else:
            print("  bayat takma ad eki: %s (tools/belge-takma-ad-eki.py --yaz)" % goreli)
            bayat += 1
    if not yaz:
        print("takma ad eki denetimi: %d bulgu" % bayat)
    return 1 if bayat else 0


if __name__ == "__main__":
    sys.exit(main())
