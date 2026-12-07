#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Linux Destek Ekibi, Remzi AKYUZ
# =====================================================================
#  belge-odt-uret.sh — Markdown belgeleri ODT/A4 olarak üretir
#
#  Proje standardı: belgeler Markdown'a ek olarak ODT / A4 biçiminde de
#  bulunur (LibreOffice).
#
#  Kullanım:
#    tools/belge-odt-uret.sh                 # kök belgeler + docs/tr + docs/en
#    tools/belge-odt-uret.sh docs/tr/X.md    # tek belge
#
#  Yöntem: pandoc ile ODT üretilir, sayfa boyutu A4 olarak DOĞRULANIR
#  (varsayılmaz — styles.xml içindeki fo:page-width/height ölçülür).
#  Gerekli: pandoc + (doğrulama için) python3.
# =====================================================================
set -uo pipefail

KOK="$(cd "$(dirname "$0")/.." && pwd)"
cd "$KOK" || exit 1

# pandoc yoksa depo içindeki stdlib üreticiye düşülür (tools/odt-uret.py).
# pandoc RHEL 9 temel depolarında YOKTUR; el kitapları pandoc ile daha iyi
# biçimlenir, ama bu araç pandoc olmadan da çalışmalıdır.
URETICI=pandoc
if ! command -v pandoc >/dev/null 2>&1; then
  URETICI=dahili
  echo "NOT: pandoc yok — dahili üretici (tools/odt-uret.py) kullanılacak."
fi

# Proje kuralı: tüm belgeler markdown'a ek olarak ODT biçiminde de bulunur;
# bir belge güncellenince ODT'si de güncellenir. Argüman verilmezse kök
# belgeleri + docs/tr/*.md + docs/en/*.md üretilir. Her üretimde md'nin
# sha256 özeti docs/.bicim-ozet.json'a yazılır; kalite kapısı
# (tools/belge-bicim-denetle.py) özet değişmişse "biçimler bayat" der.
VARSAYILAN=(README.md README.tr.md RELEASE.md SURUM.md CHANGELOG.md CHANGELOG.tr.md CONTRIBUTING.md SECURITY.md)
while IFS= read -r f; do VARSAYILAN+=("$f"); done < <(ls docs/tr/*.md docs/en/*.md 2>/dev/null | sort)
if [ "$#" -gt 0 ]; then BELGELER=("$@"); else BELGELER=("${VARSAYILAN[@]}"); fi

a4_dogrula() {
  python3 - "$1" <<'PYEOF'
import sys, zipfile, re
p = sys.argv[1]
try:
    s = zipfile.ZipFile(p).read('styles.xml').decode('utf-8', errors='ignore')
    w = re.search(r'fo:page-width="([^"]+)"', s).group(1)
    h = re.search(r'fo:page-height="([^"]+)"', s).group(1)
    def cm(v):
        x = float(re.sub('[a-z]', '', v))
        return x * 2.54 if v.endswith('in') else x
    ok = abs(cm(w) - 21.0) < 0.2 and abs(cm(h) - 29.7) < 0.2
    print(f"{cm(w):.1f}x{cm(h):.1f} cm {'A4-OK' if ok else 'A4-DEGIL'}")
    sys.exit(0 if ok else 2)
except Exception as e:
    print(f"okunamadi: {e}")
    sys.exit(3)
PYEOF
}

HATA=0
for md in "${BELGELER[@]}"; do
  [ -f "$md" ] || { echo "  atlandı (yok): $md"; continue; }
  # .txt belge: biçimi korunarak (düz metin bloğu) ODT'ye çevrilir.
  kaynak="$md"
  if [ "${md%.txt}" != "$md" ]; then
    odt="${md%.txt}.odt"
    tmpmd=$(mktemp --suffix=.md)
    { echo "# $(basename "$md" .txt)"; echo; echo '```'; cat "$md"; echo '```'; } > "$tmpmd"
    md="$tmpmd"
  else
    odt="${md%.md}.odt"
  fi
  printf '%-48s ' "$(basename "$kaynak") -> $(basename "$odt")"
  # NOT: pandoc'ta -V papersize ODT için ETKİSİZDİR (yalnız LaTeX/PDF).
  # Sayfa boyutu referans belgeden gelir → templates/referans-a4.odt
  if [ "$URETICI" = "pandoc" ]; then
    uretildi=0
    pandoc "$md" -f gfm -t odt -o "$odt" \
       --reference-doc="$KOK/templates/referans-a4.odt" \
       --metadata title="$(head -1 "$md" | sed 's/^#\+ *//')" 2>/dev/null && uretildi=1
  else
    uretildi=0
    python3 "$KOK/tools/odt-uret.py" "$md" "$odt" \
       --referans "$KOK/templates/referans-a4.odt" >/dev/null 2>&1 && uretildi=1
  fi
  # Bicim kurallari (yazi boyutu 10-18 punto, bolunmeyen blok ve tablo,
  # genis diyagram icin yatay sayfa): tools/odt-sayfa-duzeni.py
  if [ "$uretildi" = "1" ]; then
    python3 "$KOK/tools/odt-sayfa-duzeni.py" "$odt" >/dev/null || { echo -n "BICIM HATASI "; HATA=1; }
    sonuc=$(a4_dogrula "$odt") || HATA=1
    python3 "$KOK/tools/belge-bicim-denetle.py" --kaydet "$kaynak" || HATA=1
    echo "$sonuc"
  else
    echo "URETIM HATASI ($URETICI)"; HATA=1
  fi
  [ "$md" != "$kaynak" ] && rm -f "$md"
done
exit $HATA
