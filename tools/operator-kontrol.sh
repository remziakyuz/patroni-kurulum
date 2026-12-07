#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Linux Destek Ekibi, Remzi AKYUZ
# =====================================================================
#  operator-kontrol.sh — Operatör kurulum çeklisti adım kontrolü
#
#  Operatör her çeklist adımını BU ARAÇLA çalıştırır; araç playbook'u
#  kendisi başlatır, koşunun günlüğünü koşu kimliğiyle kendisi üretir ve
#  YALNIZ O KOŞUNUN günlüğünü ve o koşuda üretilen raporu değerlendirir:
#      [ADIM XX] SONUC: BASARILI  → bir sonraki adıma geçilebilir
#      [ADIM XX] SONUC: HATALI   → DUR, log dosyasını destek'e gönder
#
#  Kullanım:
#    tools/operator-kontrol.sh 0                    # ön kontrol (erişim)
#    tools/operator-kontrol.sh <adım> calistir [ek ansible argümanları]
#    tools/operator-kontrol.sh <adım> --log <dosya> # yalnız değerlendirme
#  Adımlar :  00 00b 01 02 08 03 04 05 06 07 16   kurulum playbook adımları
#             13  as-built paket manifesti   15  PKI kalıcılığı (tek seferlik)
#
#  KOŞU KİMLİĞİ: eski sürüm sabit adlı günlüğü okuyordu;
#  koşu tee'lenmeyince eski günlüğü değerlendirip failed=1 olan adıma
#  "BASARILI" dedi. Zaman penceresiyle yamamak yanlıştı — koşunun günlüğü
#  koşu anında bellidir. Artık:
#    logs/operator-adim-<adım>-<YYYYmmdd-HHMMSS>.log     koşu günlüğü
#    logs/operator-adim-<adım>-<YYYYmmdd-HHMMSS>.basla   başlangıç işareti
#  Rapor denetimi "bu koşunun başlangıcından SONRA üretilen" rapora bakar
#  (find -newer işaret) — saat penceresi yok. logs/operator-adim-<adım>.log
#  son koşuya sembolik bağdır (yalnız kolaylık; değerlendirmede kullanılmaz).
#
#  Çeklist: docs/tr/OPERATOR-KURULUM-CEKLISTI.md
#  Sürüm: v2.4.3 · Destek: destek@akyuz.tech
# =====================================================================

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
STEP="${1:-}"
KIP="${2:-}"
DESTEK="destek@akyuz.tech"
LOG=""; ISARET=""

hukum_hatali() {
  echo
  echo "  [ADIM ${STEP}] SONUC: HATALI  —  DUR!"
  echo "  Neden      : $1"
  echo "  Yapılacak  : $2"
  echo "  Sonraki adıma GEÇME. Yukarıdaki dosyayı ${DESTEK} adresine gönder"
  echo "  ve talimat bekle."
  echo
  exit 1
}

hukum_basarili() {
  echo
  echo "  [ADIM ${STEP}] SONUC: BASARILI  —  bir sonraki adıma geçebilirsin."
  [ -n "${1:-}" ] && echo "  Kanıt      : $1"
  echo
  exit 0
}

[ -z "$STEP" ] && { echo "Kullanım: tools/operator-kontrol.sh <adım>"; exit 2; }
mkdir -p "$ROOT/logs"

# ── Ortak: playbook adımı log denetimi ────────────────────────────────
recap_kontrol() {
  if [ -z "$LOG" ] || [ ! -f "$LOG" ]; then
    hukum_hatali "Bu koşunun günlüğü yok (${LOG:-belirtilmedi})" \
      "Adımı 'tools/operator-kontrol.sh ${STEP} calistir' ile çalıştır"
  fi
  if ! grep -q "PLAY RECAP" "$LOG"; then
    hukum_hatali "Çalışma sonuna kadar tamamlanmamış görünüyor ($LOG)" \
      "Log dosyasını destek'e gönder"
  fi
  if grep -qE "failed=[1-9]|unreachable=[1-9]" "$LOG"; then
    hukum_hatali "En az bir sunucuda hata oluştu ($LOG)" \
      "Log dosyasını destek'e gönder"
  fi
}

# ── Ortak: bugün üretilmiş rapor dosyası var mı ──────────────────────
rapor_kontrol() {  # $1=dizin $2=dosya deseni — BU KOŞUDA üretilen rapor → $R
  # DİKKAT: $(…) içinde ÇAĞRILMAZ — alt kabukta hukum_hatali yalnız alt
  # kabuğu sonlandırırdı ve ret hiç uygulanmazdı.
  [ -f "$ISARET" ] || hukum_hatali "Koşu başlangıç işareti yok (${ISARET:-?})" \
      "Adımı 'tools/operator-kontrol.sh ${STEP} calistir' ile çalıştır"
  R=$(find "$1" -maxdepth 1 -name "$2" -newer "$ISARET" 2>/dev/null | sort | tail -1)
  if [ -z "$R" ]; then
    hukum_hatali "Bu koşuda beklenen rapor üretilmemiş: $1/$2" \
      "$LOG dosyasını destek'e gönder"
  fi
}

# ── Adım → komut eşlemesi (çalıştırma kipi) ──────────────────────────
adim_komutu() {
  case "$1" in
    00) echo "$ROOT|playbooks/00-preflight.yml" ;;   00b) echo "$ROOT|playbooks/00b-kurulum-guncelleme.yml" ;;
    01) echo "$ROOT|playbooks/01-patroni.yml" ;;
    02) echo "$ROOT|playbooks/02-haproxy.yml" ;;     08) echo "$ROOT|playbooks/08-backup.yml" ;;
    03) echo "$ROOT|playbooks/03-security.yml" ;;    04) echo "$ROOT|playbooks/04-pcp-setup.yml" ;;
    05) echo "$ROOT|playbooks/05-db-test.yml" ;;     06) echo "$ROOT|playbooks/06-health-report.yml" ;;
    07) echo "$ROOT|playbooks/07-admin-aliases.yml" ;; 13) echo "$ROOT|playbooks/13-stack-manifest.yml" ;;
    15) echo "$ROOT|playbooks/15-pki-kalici.yml" ;;  16) echo "$ROOT|playbooks/16-teslim-belgeleri.yml" ;;
    *) echo "" ;;
  esac
}

if [ "$STEP" != "0" ]; then
  case "$KIP" in
    calistir)
      K=$(adim_komutu "$STEP"); [ -n "$K" ] || { echo "Bilinmeyen adım: $STEP"; exit 2; }
      DIZIN=${K%%|*}; KOMUT=${K#*|}
      KID=$(date +%Y%m%d-%H%M%S)
      LOG="$ROOT/logs/operator-adim-${STEP}-${KID}.log"; ISARET="${LOG%.log}.basla"
      : > "$ISARET"
      shift 2
      echo "  [ADIM ${STEP}] çalıştırılıyor: ansible-playbook ${KOMUT} $* (günlük: $LOG)"
      # shellcheck disable=SC2086
      ( cd "$DIZIN" && ansible-playbook $KOMUT "$@" ) 2>&1 | tee "$LOG"
      ln -sfn "$(basename "$LOG")" "$ROOT/logs/operator-adim-${STEP}.log"
      ;;
    --log)
      LOG="${3:-}"; ISARET="${LOG%.log}.basla"
      [ -f "$LOG" ] || { echo "Günlük bulunamadı: ${LOG:-belirtilmedi}"; exit 2; }
      ;;
    *)
      echo "Kullanım: tools/operator-kontrol.sh ${STEP} calistir [ek argümanlar]"
      echo "          tools/operator-kontrol.sh ${STEP} --log <koşu günlüğü>"
      exit 2 ;;
  esac
fi

case "$STEP" in
  # ── ADIM 0: ön kontrol ─────────────────────────────────────────────
  0)
    command -v ansible-playbook >/dev/null 2>&1 || \
      hukum_hatali "ansible-playbook komutu bulunamadı" "Bu bilgisayar kurulum bilgisayarı değil olabilir — destek'e bildir"
    # sshpass yalnız envanter parola ile bağlanıyorsa gerekir (anahtar tabanlı
    # erişimde gerekmez).
    if grep -qE '^[[:space:]]*ansible_(ssh_)?pass(word)?:' "$ROOT/inventory/infra.yml" 2>/dev/null; then
      command -v sshpass >/dev/null 2>&1 || \
        hukum_hatali "sshpass komutu bulunamadı (envanter parola ile bağlanıyor)" "Destek'e bildir"
    fi
    [ -f "$ROOT/.vault_pass" ] || \
      hukum_hatali "Parola kasası dosyası yok (.vault_pass)" "Destek'e bildir"
    [ -f "$ROOT/inventory/infra.yml" ] || \
      hukum_hatali "Envanter dosyası yok (inventory/infra.yml)" "Destek'e bildir"
    PINGLOG="$ROOT/logs/operator-adim-0.log"
    ( cd "$ROOT" && ansible 'all:!localhost' -m ping -o ) >"$PINGLOG" 2>&1
    TOPLAM=$(grep -c . "$PINGLOG")
    BASARAN=$(grep -c SUCCESS "$PINGLOG")
    if [ "$TOPLAM" -lt 1 ] || [ "$BASARAN" -ne "$TOPLAM" ]; then
      hukum_hatali "Sunucu erişim testi: $BASARAN/$TOPLAM başarılı ($PINGLOG)" \
        "Log dosyasını destek'e gönder"
    fi
    hukum_basarili "araçlar tamam, kasa tamam, $BASARAN/$TOPLAM sunucuya erişildi"
    ;;

  # ── Kurulum playbook adımları ──────────────────────────────────────
  00) recap_kontrol; hukum_basarili "ön uçuş (preflight) temiz" ;;
  00b) recap_kontrol
      if grep -q "Bekleyen güvenlik yaması yok" "$LOG" || grep -q "düğümde toplu güncelleme/reboot YAPILMAZ" "$LOG"; then
        hukum_basarili "işletim sistemi güncel (gerekiyorsa yeniden başlatıldı)"
      fi
      hukum_hatali "Güncelleme sonucu günlükte bulunamadı ($LOG)" "Log dosyasını destek'e gönder" ;;
  01) recap_kontrol; rapor_kontrol "$ROOT/reports" "patroni-kurulum-*.txt"
      hukum_basarili "küme kuruldu; rapor: $(basename "$R")" ;;
  02) recap_kontrol; rapor_kontrol "$ROOT/reports" "haproxy-kurulum-*.txt"
      hukum_basarili "yük dengeleyici kuruldu; rapor: $(basename "$R")" ;;
  08) recap_kontrol; hukum_basarili "yedekleme kuruldu ve ilk tam yedek alındı" ;;
  03) recap_kontrol; rapor_kontrol "$ROOT/reports" "security-report-*.html"
      hukum_basarili "güvenlik sertleştirme tamam; rapor: $(basename "$R")" ;;
  04) recap_kontrol; hukum_basarili "izleme (PCP) kuruldu" ;;
  05) recap_kontrol; rapor_kontrol "$ROOT/reports" "db-test-*.html"
      hukum_basarili "performans testi tamam; rapor: $(basename "$R")" ;;
  06) recap_kontrol; rapor_kontrol "$ROOT/reports" "infra-health-*.txt"
      hukum_basarili "sağlık raporu üretildi: $(basename "$R")" ;;
  07) recap_kontrol; hukum_basarili "yönetim kısayolları kuruldu" ;;
  16) recap_kontrol; rapor_kontrol "$ROOT/reports/odt" "kurulum-sonu-raporu-*.odt"
      hukum_basarili "kurulum sonu + teslim raporu (md + ODT/A4): $(basename "$R")" ;;

  # ── ADIM 13: as-built paket manifesti (sürüm sapması) ──────────────
  13)
    recap_kontrol
    rapor_kontrol "$ROOT/reports" "stack-*.json"
    SAPMA=$(grep -c '(beklenen seri' "$R")
    if [ "$SAPMA" -gt 0 ]; then
      echo "  Sapma satırları:"; grep -o '"[^"]*: [^"]*(beklenen seri[^"]*"' "$R" | sort -u | sed 's/^/    /'
      hukum_hatali "Paket seri sapması var ($SAPMA satır): $R" \
        "Sapan düğümde ilgili rolü yeniden koş; sürmüyorsa dosyayı destek'e gönder"
    fi
    hukum_basarili "as-built manifest temiz (seri sapması yok): $(basename "$R")"
    ;;

  # ── ADIM 15: PKI kalıcılığı — TEK SEFERLİK, kurulumdan ÖNCE ────────
  15)
    recap_kontrol
    V="$ROOT/inventory/group_vars/all/vault.yml"
    [ -f "$V" ] || hukum_hatali "vault.yml bulunamadı: $V" "Destek'e bildir"
    if ! grep -q "vault_tls_ca_key" "$V"; then
      hukum_hatali "İç CA vault'a yazılmamış (vault_tls_ca_key yok)" \
        "logs/operator-adim-15.log dosyasını destek'e gönder"
    fi
    hukum_basarili "iç CA vault'ta kalıcı — CLI ve AWX aynı CA'yı kullanır"
    ;;

  *)
    echo "Bilinmeyen adım: $STEP"
    echo "Geçerli adımlar: 0 00 00b 01 02 08 03 04 05 06 07 13 15 16"
    exit 2
    ;;
esac
