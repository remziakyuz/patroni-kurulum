#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Linux Destek Ekibi, Remzi AKYUZ
# =====================================================================
#  izleme-tutarlilik-denetle.py - izleme kaydının yerel tutarlılık denetimi
#  Sürüm 1.0
#
#  Neden var: aşağıdaki üç tutarsızlık bir kez yaşandı; yinelenmesin diye
#  kalite kapısı (tools/kalite-kapisi.sh) her koşuda çağırır.
#
#  Denetimler:
#    D1  tools/grafana-pano-uret.py çıktısı depodaki pano dosyasıyla
#        aynı mı (pano elle düzenlenmiş ya da üreteç koşulmamış).
#    D2  alarm şablonu 1-30 karakterlik küme adlarıyla derlenir: her
#        kimlik (uid) en çok 40 karakter ve küme içinde tekil mi;
#        şablondaki EN_UZUN_KURAL gerçek en uzun kural adına eşit mi.
#    D3  zamanlanmış işlerin sunucuya özgü kaydırmaları birbirinden
#        bağımsız mı: 2000 örnek sunucu adında iki işin aynı dakikaya
#        düşme oranı, rastgele beklenenin iki katını aşmamalı.
#
#  SALT OKUNUR: sunucuya bağlanmaz, depoda dosya değiştirmez (pano geçici
#  dizine üretilir). Yük: yerelde birkaç saniyelik CPU.
#  Çıkış kodu = başarısız denetim sayısı.
# =====================================================================
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile

import jinja2
import yaml

KOK = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
ROL = os.path.join(KOK, "roles", "izleme_merkez_kaydi")
HATA = 0


def ok(m):
    print("  OK    " + m)


def ha(m):
    global HATA
    HATA += 1
    print("  HATA  " + m)


def oku(yol):
    with open(yol, encoding="utf-8") as f:
        return f.read()


# --- D1: pano üreteci çıktısı = depodaki pano -------------------------
def d1():
    with tempfile.TemporaryDirectory() as d:
        cikti = os.path.join(d, "pano.json")
        r = subprocess.run([sys.executable, os.path.join(KOK, "tools", "grafana-pano-uret.py"), "--cikti", cikti],
                           capture_output=True, text=True)
        if r.returncode != 0:
            ha("D1 pano üreteci çalışmadı: %s" % (r.stderr.strip()[-200:]))
            return
        if oku(cikti) == oku(os.path.join(ROL, "files", "patroni-pano.json")):
            ok("D1 pano üreteci çıktısı depodaki pano ile aynı")
        else:
            ha("D1 depodaki pano üreteç çıktısından farklı (pano elle düzenlenmiş ya da üreteç koşulmamış): "
               "değişiklik tools/grafana-pano-uret.py içinde yapılır, sonra betik koşulur")


# --- D2: alarm kimlikleri ---------------------------------------------
def degiskenler():
    v = {}
    for yol in (os.path.join(ROL, "defaults", "main.yml"),
                os.path.join(KOK, "roles", "merkezi_izleme", "defaults", "main.yml"),
                os.path.join(KOK, "roles", "pgbackrest", "defaults", "main.yml"),
                os.path.join(KOK, "inventory", "group_vars", "all", "vars.yml")):
        if os.path.exists(yol):
            v.update(yaml.safe_load(oku(yol)) or {})
    for k in list(v):   # başka değişkene bağlı değerler yerelde çözülmez; örnek değer yeter
        if isinstance(v[k], str) and "{{" in v[k]:
            v[k] = re.sub(r"\{\{.*?\}\}", "1", v[k], flags=re.S)
    v.update(backup_enabled=True, izleme_merkez_alarm_eposta="ornek@ornek", groups={})
    return v


def d2():
    env = jinja2.Environment(trim_blocks=True)
    env.filters.update(
        to_json=lambda x: json.dumps(x, ensure_ascii=False),
        bool=lambda x: x is True or str(x).lower() in ("true", "yes", "1"),
        hash=lambda x, tur="md5": hashlib.new(tur, str(x).encode()).hexdigest(),
        regex_replace=lambda x, a, b="": re.sub(a, b, str(x)),
    )
    kaynak = oku(os.path.join(ROL, "templates", "patroni-alarm-kurallari.yml.j2"))
    sablon = env.from_string(kaynak)
    v = degiskenler()
    adlar = re.findall(r"kural\('([a-z0-9-]+)'", kaynak)
    m = re.search(r"set EN_UZUN_KURAL = (\d+)", kaynak)
    if not adlar or not m:
        ha("D2 şablonda kural adları ya da EN_UZUN_KURAL bulunamadı")
        return
    gercek = max(len(a) for a in adlar)
    if int(m.group(1)) != gercek:
        ha("D2 EN_UZUN_KURAL=%s ama en uzun kural adı %d karakter (%s)"
           % (m.group(1), gercek, max(adlar, key=len)))
    else:
        ok("D2 EN_UZUN_KURAL = %d (en uzun kural adı: %s)" % (gercek, max(adlar, key=len)))
    en_uzun, kotu = 0, []
    for n in range(1, 31):
        kume = ("pg-kume-ornek-uzun-ad-0123456789")[:n]
        try:
            y = yaml.safe_load(sablon.render(**dict(v, izleme_merkez_kume=kume, patroni_scope=kume,
                                                      pgbackrest_stanza=kume)))
        except Exception as e:   # derleme ya da YAML hatası: Grafana dosyayı okuyamaz
            ha("D2 küme adı %d karakterken şablon derlenemedi: %s" % (n, str(e)[:160]))
            return
        uidler = [r["uid"] for g in y["groups"] for r in g["rules"]]
        en_uzun = max(en_uzun, max(len(u) for u in uidler))
        if max(len(u) for u in uidler) > 40 or len(set(uidler)) != len(uidler):
            kotu.append("%d karakter: en uzun uid %d, %d kural / %d tekil"
                        % (n, max(len(u) for u in uidler), len(uidler), len(set(uidler))))
    if kotu:
        ha("D2 alarm kimliği sınırı aşılıyor ya da yineleniyor: %s" % "; ".join(kotu[:4]))
    else:
        ok("D2 1-30 karakterlik küme adlarında %d kuralın kimliği en çok %d karakter ve tekil"
           % (len(uidler), en_uzun))


# --- D3: zamanlama kaydırmalarının bağımsızlığı ------------------------
def ozet(ad, tuz=""):
    """vars.yml yuk_sunucu_ozet ile aynı: md5(ad [+ tuz]) ilk 8 onaltılık hane."""
    return int(hashlib.md5((ad + tuz).encode()).hexdigest()[:8], 16)


def d3():
    # (iş, başlangıç dakikası, aralık dakikası, tuz): kodla AYNI tutulur
    #   AIDE:           roles/security/tasks/aide.yml
    #   etcd snapshot:  roles/etcd/tasks/main.yml
    #   PG günlük budama: roles/logging/tasks/pg_logs.yml
    kaynak = {
        "aide": oku(os.path.join(KOK, "roles", "security", "tasks", "aide.yml")),
        "etcd": oku(os.path.join(KOK, "roles", "etcd", "tasks", "main.yml")),
        "pglog": oku(os.path.join(KOK, "roles", "logging", "tasks", "pg_logs.yml")),
    }
    tuzlar = {}
    for ad, s in kaynak.items():
        m = re.search(r"yuk_sunucu_ozet_%s\b" % ad, s)
        tuzlar[ad] = "-" + ad if m else ""
    isler = {"aide": (60, 300), "etcd": (240, 120), "pglog": (180, 60)}
    N = 2000
    sunucular = ["sunucu%04d" % i for i in range(N)]
    kotu = []
    for a, b in (("aide", "etcd"), ("aide", "pglog"), ("etcd", "pglog")):
        (ta, aa), (tb, ab) = isler[a], isler[b]
        cakisan = sum(1 for s in sunucular
                      if ta + ozet(s, tuzlar[a]) % aa == tb + ozet(s, tuzlar[b]) % ab)
        # iki aralığın kesişimindeki dakika sayısı / (aralık a x aralık b) = rastgele beklenen oran
        kesisim = max(0, min(ta + aa, tb + ab) - max(ta, tb))
        beklenen = N * kesisim / float(aa * ab)
        if cakisan > 2 * beklenen + 5:
            kotu.append("%s ile %s: %d/%d sunucuda aynı dakika (bağımsız olsaydı ~%.0f)"
                        % (a, b, cakisan, N, beklenen))
    if kotu:
        ha("D3 zamanlama kaydırmaları bağımlı (aynı özetten türüyor): %s" % "; ".join(kotu))
    else:
        ok("D3 zamanlanmış işlerin kaydırmaları bağımsız (2000 örnek sunucu, 3 iş çifti)")


d1()
d2()
if "--zamanlama-atla" not in sys.argv:
    d3()
print("== IZLEME TUTARLILIK: %s" % ("TUMU GECTI" if HATA == 0 else "%d HATA" % HATA))
sys.exit(HATA)
