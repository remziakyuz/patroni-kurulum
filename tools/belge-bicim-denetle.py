#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Linux Destek Ekibi, Remzi AKYUZ
"""Belge biçim tazeliği — md ile ODT biçimi birlikte mi güncel?

Proje kuralı: tüm belgeler markdown'a ek
olarak ODT biçiminde de bulunur; bir belge güncellenince aynı belgenin
ODT biçimi de güncellenir.

Tazelik zaman damgasıyla DEĞİL içerik özetiyle ölçülür: git checkout dosya
zamanlarını sıfırlar, zaman karşılaştırması ya boşuna düşer ya bayatı
kaçırırdı. tools/belge-odt-uret.sh her dönüşümde md'nin sha256'sını
docs/.bicim-ozet.json'a yazar (--kaydet); denetim, md'nin ŞİMDİKİ
özeti kayıtlıdan farklıysa ya da ODT biçimi eksikse bulgu verir.

Kullanım:
  tools/belge-bicim-denetle.py                 # denetle (kalite kapısı)
  tools/belge-bicim-denetle.py --kaydet X.md   # dönüşüm sonrası özet kaydı
Çıkış: 0 temiz · 1 bulgu
"""
import glob
import hashlib
import json
import os
import sys

KOK = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OZET = os.path.join(KOK, "docs", ".bicim-ozet.json")
KOK_BELGELER = ["README.md", "README.tr.md", "RELEASE.md", "SURUM.md", "CHANGELOG.md",
                "CHANGELOG.tr.md", "CONTRIBUTING.md", "SECURITY.md"]


def ozet(yol):
    with open(yol, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def yukle():
    try:
        with open(OZET, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def belgeler():
    liste = [b for b in KOK_BELGELER if os.path.exists(os.path.join(KOK, b))]
    for dil in ("tr", "en"):
        liste += sorted(os.path.relpath(p, KOK) for p in glob.glob(os.path.join(KOK, "docs", dil, "*.md")))
    return liste


def main(argv):
    if len(argv) >= 2 and argv[0] == "--kaydet":
        kayit = yukle()
        for md in argv[1:]:
            rel = os.path.relpath(os.path.abspath(md), KOK)
            kayit[rel] = ozet(os.path.join(KOK, rel))
        with open(OZET, "w", encoding="utf-8") as f:
            json.dump(dict(sorted(kayit.items())), f, ensure_ascii=False, indent=1)
            f.write("\n")
        return 0
    kayit = yukle()
    bulgu = []
    for rel in belgeler():
        tam = os.path.join(KOK, rel)
        taban = os.path.splitext(tam)[0]
        if not os.path.exists(taban + ".odt"):
            bulgu.append(f"{rel}: ODT biçimi YOK")
            continue
        if kayit.get(rel) != ozet(tam):
            bulgu.append(f"{rel}: md değişti, ODT yenilenmedi")
    for b in bulgu:
        print(f"  BİÇİM  {b}")
    print(f"belge biçim denetimi: {len(bulgu)} bulgu"
          + ("" if not bulgu else " — tools/belge-odt-uret.sh ile yenileyin"))
    return 1 if bulgu else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
