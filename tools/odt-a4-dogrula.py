#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Linux Destek Ekibi, Remzi AKYUZ
"""ODT dosyasının sayfa boyutunu SAYISAL olarak doğrular (A4 = 21,0 x 29,7 cm).

Neden: pandoc'un `-V papersize` seçeneği ODT çıktısında ETKİSİZDİR; A4
yalnızca --reference-doc ile gelir. "A4 istedim" demek yetmez, üretilen
dosyanın styles.xml'indeki ölçü okunur.

Kullanım:  tools/odt-a4-dogrula.py <dosya.odt> [<dosya.odt> ...]
Çıkış kodu: 0 hepsi A4 · 2 en az biri A4 değil · 3 okunamadı
"""
import re
import sys
import zipfile


def boyut_cm(deger: str) -> float:
    sayi = float(re.sub("[a-z]", "", deger))
    return sayi * 2.54 if deger.endswith("in") else sayi


def dogrula(yol: str) -> bool:
    s = zipfile.ZipFile(yol).read("styles.xml").decode("utf-8", errors="ignore")
    g = boyut_cm(re.search(r'fo:page-width="([^"]+)"', s).group(1))
    y = boyut_cm(re.search(r'fo:page-height="([^"]+)"', s).group(1))
    tamam = abs(g - 21.0) < 0.2 and abs(y - 29.7) < 0.2
    print(f"{yol}: {g:.1f}x{y:.1f} cm {'A4-OK' if tamam else 'A4-DEGIL'}")
    return tamam


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Kullanım: tools/odt-a4-dogrula.py <dosya.odt> ...")
        sys.exit(3)
    try:
        sonuc = [dogrula(y) for y in sys.argv[1:]]
    except Exception as hata:  # noqa: BLE001 — okunamayan dosya tek satır bildirilir
        print(f"okunamadi: {hata}")
        sys.exit(3)
    sys.exit(0 if all(sonuc) else 2)
