#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Linux Destek Ekibi, Remzi AKYUZ
# =====================================================================
#  kalite-kapisi.sh — commit/sürüm öncesi TEK komutluk kalite kapısı
#
#  Katmanlar:
#    1. Sözdizimi   : tüm playbook'lar --syntax-check
#    2. Lint        : ansible-lint --profile=production
#    3. TUZAKLAR    : tools/ansible-tuzak-denetle.py (daha önce yaşanmış
#                     tuzaklar T1-T7 — bkz. o dosyanın başlığı)
#    4. SIRLAR      : tools/sir-taramasi.py — güncel vault değerleri
#                     izlenen dosyalarda (ve tam modda git geçmişinde)
#    5. Belge biçim tazeliği
#    6. İZLEME      : tools/izleme-tutarlilik-denetle.py:
#                     pano üreteci = depodaki pano, alarm kimliği sınırı,
#                     zamanlama kaydırmalarının bağımsızlığı
#
#  Kullanım:  tools/kalite-kapisi.sh [--hizli]
#             --hizli : lint ve geçmiş taraması atlanır (commit öncesi için)
#  Çıkış kodu: 0 temiz · 1 en az bir katman düştü
# =====================================================================
set -o pipefail
KOK="$(cd "$(dirname "$0")/.." && pwd)"
cd "$KOK" || exit 1
HIZLI=0
[ "${1:-}" = "--hizli" ] && HIZLI=1
HATA=0

echo "── 1/6  Sözdizimi ────────────────────────────────────────────"
SAYI=0
for f in playbooks/*.yml; do
  SAYI=$((SAYI + 1))
  if ! ansible-playbook "$f" --syntax-check >/dev/null 2>&1; then
    echo "  HATALI: $f"; HATA=1
  fi
done
[ "$HATA" = "0" ] && echo "  $SAYI playbook temiz"

echo "── 2/6  Lint (production profili) ────────────────────────────"
if [ "$HIZLI" = "1" ]; then
  echo "  atlandı (--hizli)"
elif command -v ansible-lint >/dev/null 2>&1; then
  if ! ansible-lint --offline --profile=production playbooks/ roles/ 2>&1 | tail -3; then
    HATA=1
  fi
else
  echo "  ansible-lint yok — atlandı"
fi

echo "── 3/6  Tuzak denetimi ───────────────────────────────────────"
if ! python3 tools/ansible-tuzak-denetle.py; then
  HATA=1
fi

echo "── 4/6  Sır taraması ─────────────────────────────────────────"
if [ "$HIZLI" = "1" ]; then
  tools/sir-taramasi.py || HATA=1
else
  tools/sir-taramasi.py --gecmis || HATA=1
fi

echo "── 5/6  Belge biçim tazeliği (md ↔ ODT) ─────────────────────"
if ! python3 tools/belge-bicim-denetle.py; then
  HATA=1
fi
# Yazi boyutu kurali (baslik 18, digerleri 10-18 punto): her ODT denetlenir.
BICIM_HATA=0
while IFS= read -r odt; do
  python3 tools/odt-sayfa-duzeni.py "$odt" --yalniz-dogrula || { echo "  yazi boyutu kurali: $odt"; BICIM_HATA=1; }
done < <(git ls-files '*.odt' | grep -v '^templates/')
[ "$BICIM_HATA" = "0" ] && echo "yazi boyutu denetimi: 0 bulgu" || HATA=1
# Belge sonundaki takma ad tablolari sablonla ve belgeyle uyumlu mu?
python3 tools/belge-takma-ad-eki.py || HATA=1

echo "── 6/6  İzleme tutarlılığı (pano, alarm kimliği, zamanlama) ──"
if ! python3 tools/izleme-tutarlilik-denetle.py; then
  HATA=1
fi

echo "──────────────────────────────────────────────────────────────"
if [ "$HATA" = "0" ]; then
  echo "KALİTE KAPISI: GEÇTİ"
else
  echo "KALİTE KAPISI: DÜŞTÜ — yukarıdaki bulguları giderin"
fi
exit $HATA
