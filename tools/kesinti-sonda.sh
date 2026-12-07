#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Linux Destek Ekibi, Remzi AKYUZ
# =====================================================================
#  kesinti-sonda.sh — istemci gözünden hizmet kesintisi ölçümü
#
#  Küme DIŞI bir makineden VIP'e her ~100 ms'de bir YENİ bağlantı açıp
#  tek INSERT çalıştırır (uygulamanın yeniden bağlanma davranışını taklit
#  eder). Kesinti = ardışık iki BAŞARILI yazma arasındaki en uzun pencere.
#  playbooks/14-kesinti-olcumu.yml ölçümlerinde kullanılan sonda yöntemidir.
#
#  Kullanım:
#    PGPASSWORD=... tools/kesinti-sonda.sh <host> <port> <etiket> [süre_sn]
#  Ortam: PGUSER (vars. postgres), PGDATABASE (vars. postgres),
#         KESINTI_SONDA_CIKTI (vars. <depo>/logs/kesinti-sonda)
#  Çıktı: logs/kesinti-sonda/sonda-<etiket>-<damga>.log (ham, ms damgalı)
#         + stdout'a özet (deneme/başarı/hata + en uzun N pencere)
#
#  Tablo: public.kesinti_sonda (yoksa oluşturulur) — test sonrası
#  temizlik: DROP TABLE kesinti_sonda;
# =====================================================================
set -u

HOST=${1:?kullanım: kesinti-sonda.sh <host> <port> <etiket> [süre_sn]}
PORT=${2:?port gerekli}
LABEL=${3:?etiket gerekli}
DURATION=${4:-600}
export PGUSER=${PGUSER:-postgres}
export PGDATABASE=${PGDATABASE:-postgres}
export PGCONNECT_TIMEOUT=1

REPO_DIR=$(cd "$(dirname "$0")/.." && pwd)
# KESINTI_SONDA_CIKTI: uzak sondada (14-kesinti-olcumu) /var/tmp altındaki geçici dizin
OUT_DIR="${KESINTI_SONDA_CIKTI:-$REPO_DIR/logs/kesinti-sonda}"
mkdir -p "$OUT_DIR"
OUT="$OUT_DIR/sonda-${LABEL}-$(date +%Y%m%d-%H%M%S).log"

CONN="host=$HOST port=$PORT"

# Sonda tablosu (idempotent; başarısızsa sonda yine koşar, INSERT'ler FAIL yazar)
psql "$CONN" -Atqc "CREATE TABLE IF NOT EXISTS kesinti_sonda(etiket text, ts timestamptz DEFAULT now())" >/dev/null 2>&1

echo "# sonda: $HOST:$PORT etiket=$LABEL süre=${DURATION}s başlangıç=$(date -Is)" | tee "$OUT"
END=$(( $(date +%s) + DURATION ))

while [ "$(date +%s)" -lt "$END" ]; do
  T0=$(date +%s%3N)
  if timeout 2 psql "$CONN" -Atqc "INSERT INTO kesinti_sonda(etiket) VALUES ('$LABEL')" >/dev/null 2>&1; then
    R=OK
  else
    R=FAIL
  fi
  T1=$(date +%s%3N)
  echo "$T1 $R $((T1-T0))ms" >> "$OUT"
  # ~100 ms kadans: geçen süreyi düş
  EL=$((T1-T0))
  if [ "$EL" -lt 100 ]; then
    sleep "0.$(printf '%03d' $((100-EL)))"
  fi
done

# ── Özet: ardışık OK'ler arasındaki en uzun pencereler ───────────────
awk '
  $2=="OK"  { if (last>0) { gap=$1-last; if (gap>maxg) maxg=gap
                            if (gap>1000) printf "  pencere: %.2f sn (bitiş @%s)\n", gap/1000, strftime("%H:%M:%S", $1/1000) }
              last=$1; ok++ }
  $2=="FAIL"{ fail++ }
  END { printf "deneme=%d başarı=%d hata=%d — EN UZUN KESİNTİ: %.2f sn\n", ok+fail, ok, fail, maxg/1000 }
' "$OUT"
echo "ham kayıt: $OUT"
