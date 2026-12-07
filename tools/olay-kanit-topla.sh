#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Linux Destek Ekibi, Remzi AKYUZ
# =====================================================================
#  olay-kanit-topla.sh — Patroni/PostgreSQL olay kanıt paketi
#
#  NEDEN: sosreport /var/log/patroni'yi ve PostgreSQL log_directory'sini
#  TOPLAMAZ. Bu projede Patroni journald'a yazar —
#  journal penceresi sınırlıdır ve PG denetim logları yaş bazlı silinir;
#  kanıt GECİKMEDEN, makine adı etiketli arşivle alınmalıdır.
#
#  YÖNTEM (olay incelemesi kuralları uygulanır):
#   • Günlükler DOSYA İÇİ SIRAYLA alınır; 'sort' KULLANILMAZ — geri
#     adımlanmış damga kronolojik yerinden kayar ve olayı GİZLER.
#   • Dört bağımsız saat tanığı ayrı ayrı çıkarılır (journald / chronyd
#     gözlem / chronyd eylem / etcd drift).
#   • Toplanan setler arasında MD5 ÇAPRAZ KONTROLÜ yapılır: iki
#     sunucunun günlüğü birebir aynı olamaz — aynıysa TOPLAMA HATASI.
#   • journald sıçrama satırındaki PID kaydedilir (çalışırken mi, yoksa
#     sıfırlamadan önce mi olduğunun ayrımı için).
#
#  YÜK UYARISI:
#   • Her düğümde SON <saat> saatlik TÜM journal okunur (journalctl
#     --since, 7 geçiş) ve PG log dizini kopyalanıp tar+gzip ile
#     sıkıştırılır → disk okuma + CPU (gzip) + /tmp'de geçici alan.
#     ETKİSİ ÖLÇÜLMEDİ ("etkisi bilinmiyor"); büyük pencere (168 sa) ve
#     büyük PG denetim logu yükü artırır.
#   • Önlemler: düğümler SIRAYLA toplanır (aynı anda tek düğüm); uzak
#     betik nice 19 + ionice idle (-c3) ile koşar; /proc/<pid>/smaps
#     okunmaz, sos çağrılmaz; geçici dizin iş bitince silinir.
#   • Bedel: ionice idle sınıfı, disk doyduğunda (olayın kendisi G/Ç
#     kaynaklıysa) toplamayı ÇOK uzatabilir — kasıtlıdır: önce sistem.
#     Acil durumda betik içindeki 'ionice -c3' satırı '-c2 -n7' yapılabilir.
#   • Olay sırasında kanıt kaybını önlemek önceliklidir ama çalışan
#     kümede önce REPLİKA düğümlerden başlanması önerilir.
#
#  Kullanım:
#     tools/olay-kanit-topla.sh [saat]      # varsayılan 72 saat geriye
#     tools/olay-kanit-topla.sh 168         # son 7 gün
#  Çıktı: logs/olay-kanit/<damga>/ (düğüm başına .tar.gz + MANIFEST.txt)
#
#  Sürüm: v1.1 (yük uyarısı, nice/ionice, geçici dizin temizliği; v1.0) · Destek: destek@akyuz.tech
# =====================================================================
set -uo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
SAAT="${1:-72}"
DAMGA="$(date +%Y%m%d-%H%M%S)"
CIKTI="$ROOT/logs/olay-kanit/$DAMGA"
mkdir -p "$CIKTI"

echo "=== Patroni olay kanıt paketi — son ${SAAT} saat — $(date -Is) ==="
echo "Çıktı: $CIKTI"

# Düğüm başında uzaktan koşacak toplama betiği. ÖNEMLİ: hiçbir yerde
# 'sort' yok; journalctl çıktısı dosya içi (kronolojik yazım) sırasındadır.
read -r -d '' UZAK <<'REMOTE' || true
set -uo pipefail
SAAT="$1"
# Düşük öncelik: bu kabuk ve tüm alt süreçleri (journalctl, cp, tar/gzip)
# CPU'da nice 19, diskte idle sınıfında koşar (yük kuralı).
renice -n 19 -p $$ >/dev/null 2>&1 || true
ionice -c3 -p $$ >/dev/null 2>&1 || true
H=$(hostname -s)
D=$(mktemp -d /tmp/kanit-${H}-XXXX)
cd "$D"

journalctl -u patroni   --since "${SAAT} hours ago" --no-pager -o short-iso > patroni.journal 2>/dev/null
journalctl -u etcd      --since "${SAAT} hours ago" --no-pager -o short-iso > etcd.journal 2>/dev/null
journalctl -u chronyd   --since "${SAAT} hours ago" --no-pager -o short-iso > chronyd.journal 2>/dev/null
# NOT: '-k' ile '-u' birlikte VE olarak çalışır ve boş küme verir
# (17 baytlık '-- No entries --' üretir) → ayrı dosyalar.
journalctl -u patroni -u etcd -u chronyd --since "${SAAT} hours ago" --no-pager -o short-iso > birlesik.journal 2>/dev/null
journalctl -k --since "${SAAT} hours ago" --no-pager -o short-iso > kernel.journal 2>/dev/null
# journald'in KENDI kayitlari (saat sicramasi taniklarindan biri)
journalctl -t systemd-journald --since "${SAAT} hours ago" --no-pager -o short-iso > journald.journal 2>/dev/null
journalctl --since "${SAAT} hours ago" --no-pager -o short-iso > tum.journal 2>/dev/null

# --- Dört bağımsız saat tanığı ---------------------------------------
# KAYNAK DARALTMA: tanik desenleri
# 'tum.journal' uzerinde aranirsa, saglik kosumlarinin journal'a dusen
# ANSIBLE KOMUT METNI de eslesir ve rapora tanik gibi girer. Her tanik
# KENDI kaynagindan okunur.
{
  echo "## journald  (bagimsiz gozlem; satirdaki PID onemli)"
  grep -n "Time jumped backwards" journald.journal 2>/dev/null || echo "(yok)"
  echo
  echo "## chronyd GOZLEM (chronyd fark etti, YAPMADI)"
  grep -n "time jump detected" chronyd.journal 2>/dev/null || echo "(yok)"
  echo
  echo "## chronyd EYLEM (chronyd kendisi adimladi)"
  grep -n "System clock was stepped" chronyd.journal 2>/dev/null || echo "(yok)"
  echo
  echo "## etcd akranlar arasi olcum"
  grep -n "clock drift" etcd.journal 2>/dev/null || echo "(yok)"
  echo
  echo "## gozcu (watchdog) aktivasyonu — timeout = ttl - safety_margin"
  echo "   (pencere: calisan Patroni surecinin baslangici)"
  BASZ=$(systemctl show patroni -p ActiveEnterTimestamp --value 2>/dev/null)
  if [ -n "$BASZ" ]; then
    journalctl -u patroni --since "$BASZ" --no-pager -o short-iso \
      -g 'Software Watchdog activated with' 2>/dev/null | tail -1 || echo "(yok)"
  else
    echo "(patroni servisi yok)"
  fi
  echo
  echo "## rol ve gecis tarihcesi"
  grep -nE "the leader with the lock|a secondary, and following|standby leader|promoted self|Demoting self|switchover request" patroni.journal 2>/dev/null | tail -50 || echo "(yok)"
  echo
  echo "## journald PID ayrimi: simdiki journald PID"
  systemctl show systemd-journald -p MainPID --value 2>/dev/null
} > saat-tanik-ozeti.txt 2>&1

# --- Anlık durum -----------------------------------------------------
{
  echo "### tarih: $(date -Is)  (uptime: $(uptime -p 2>/dev/null))"
  echo "### chronyc tracking"; chronyc tracking 2>&1
  echo "### chronyc sources -v"; chronyc sources -v 2>&1
  echo "### chronyc sourcestats"; chronyc sourcestats 2>&1
  echo "### saat duzenleyiciler"
  systemctl is-active systemd-timesyncd 2>&1 | sed 's/^/timesyncd=/'
  systemctl is-active qemu-guest-agent 2>&1 | sed 's/^/qemu-guest-agent=/'
  grep -o 'guest-set-time' /etc/sysconfig/qemu-ga 2>/dev/null | head -1 | sed 's/^/qemu-ga-rpc=/'
  echo "### softdog / watchdog"
  lsmod 2>/dev/null | grep -E '^softdog' || echo "(softdog yuklu degil)"
  ls -l /dev/watchdog 2>&1
  echo "### patronictl list"; patronictl -c /etc/patroni/patroni.yml list 2>&1
  echo "### patronictl history"; patronictl -c /etc/patroni/patroni.yml history 2>&1
  echo "### patronictl show-config"; patronictl -c /etc/patroni/patroni.yml show-config 2>&1
  echo "### son acilislar"; journalctl --list-boots --no-pager 2>&1 | tail -10
  echo "### journal penceresi"; journalctl --disk-usage 2>&1
} > durum.txt 2>&1

# --- PostgreSQL log dizini (sosreport TOPLAMAZ) ----------------------
PGLOG=$(awk -F"'" '/^[[:space:]]*log_directory:/{print $2}' /etc/patroni/patroni.yml 2>/dev/null | head -1)
[ -z "$PGLOG" ] && PGLOG=$(grep -oP '(?<=log_directory: ")[^"]+' /etc/patroni/patroni.yml 2>/dev/null | head -1)
[ -z "$PGLOG" ] && PGLOG=/var/lib/pgsql/log-audit
if [ -d "$PGLOG" ]; then
  mkdir -p pg-log
  find "$PGLOG" -maxdepth 1 -type f -mtime -$(( (SAAT + 23) / 24 + 1 )) -exec cp -a {} pg-log/ \; 2>/dev/null
  echo "$PGLOG" > pg-log-dizini.txt
fi

md5sum ./*.journal pg-log/* 2>/dev/null > MD5SUMS.txt
ARS="/tmp/kanit-${H}-$(date +%Y%m%d-%H%M%S).tar.gz"
tar czf "$ARS" -C "$D" . 2>/dev/null
sha256sum "$ARS" | awk '{print $1}'
# Geçici çalışma dizini silinir (yalnız mktemp'in ürettiği /tmp/kanit-* yolu)
cd /
case "$D" in /tmp/kanit-${H}-*) rm -rf -- "$D" ;; esac
echo "$ARS"
REMOTE

# --- Toplama ----------------------------------------------------------
cd "$ROOT" || exit 1
HOSTS=$(ansible patroni --list-hosts 2>/dev/null | tail -n +2 | tr -d ' ')
if [ -z "$HOSTS" ]; then
  echo "HATA: envanterden patroni düğümleri okunamadı (ansible.cfg / inventory)."
  exit 1
fi

# Uzak betik bir kez diske yazılır; her düğümde 'script' modülüyle
# koşturulur (uzun komut satırı kaçış sorunlarından kaçınmak için).
printf '%s\n' "$UZAK" > "$CIKTI/.uzak.sh"
chmod +x "$CIKTI/.uzak.sh"

for h in $HOSTS; do
  echo "--- $h"
  # Tüm çıktı taranır: script modülü JSON basar, arşiv yolu stdout alanındadır
  OUT=$(ansible "$h" -m script -a "$CIKTI/.uzak.sh ${SAAT}" 2>&1)
  ARS=$(printf '%s\n' "$OUT" | grep -o '/tmp/kanit-[^ "]*\.tar\.gz' | tail -1)
  if [ -n "$ARS" ]; then
    ansible "$h" -m fetch -a "src=$ARS dest=$CIKTI/ flat=yes" >/dev/null 2>&1 \
      && echo "    alındı: $(basename "$ARS")" \
      || echo "    UYARI: arşiv çekilemedi ($ARS)"
    ansible "$h" -m file -a "path=$ARS state=absent" >/dev/null 2>&1
  else
    echo "    UYARI: $h üzerinde arşiv üretilemedi"
  fi
done
rm -f "$CIKTI/.uzak.sh"

# --- MD5 çapraz kontrolü ---------------------------------------------
# İki sunucunun günlük dosyası BİREBİR AYNI OLAMAZ.
# Aynıysa toplama hatası vardır.
{
  echo "# Patroni olay kanıt paketi — $DAMGA (son ${SAAT} saat)"
  echo "# Toplama: $(date -Is) — $(whoami)@$(hostname -s)"
  echo
  echo "## Arşivler (sha256)"
  sha256sum "$CIKTI"/*.tar.gz 2>/dev/null || echo "(arşiv yok)"
  echo
  echo "## MD5 çapraz kontrolü"
  TMPX=$(mktemp -d)
  for a in "$CIKTI"/*.tar.gz; do
    [ -f "$a" ] || continue
    b=$(basename "$a" .tar.gz)
    mkdir -p "$TMPX/$b" && tar xzf "$a" -C "$TMPX/$b" 2>/dev/null
  done
  # Aynı ada sahip günlüklerin md5'leri düğümler arasında farklı olmalı
  # BOŞ dosyalar (journalctl "-- No entries --", ~17 bayt) karşılaştırmanın
  # DIŞINDA tutulur: iki düğümde de kayıt yoksa md5'leri doğal olarak aynıdır
  # ve bu bir toplama hatası DEĞİLDİR.
  for dosya in patroni.journal etcd.journal chronyd.journal; do
    echo "- $dosya"
    DOLU=0; BOS=0
    : > "$TMPX/.md5liste"
    for f in "$TMPX"/*/"$dosya"; do
      [ -f "$f" ] || continue
      BOYUT=$(stat -c %s "$f" 2>/dev/null || echo 0)
      if [ "$BOYUT" -le 32 ]; then
        echo "    (bos — bu pencerede kayit yok) $(basename "$(dirname "$f")")"
        BOS=$((BOS+1))
      else
        md5sum "$f" | awk '{print "    "$0}'
        md5sum "$f" | awk '{print $1}' >> "$TMPX/.md5liste"
        DOLU=$((DOLU+1))
      fi
    done
    TEK=$(sort -u "$TMPX/.md5liste" 2>/dev/null | wc -l)
    if [ "$DOLU" -gt 1 ] && [ "$TEK" -lt "$DOLU" ]; then
      echo "    [!!] TOPLAMA ŞÜPHESİ: farklı düğümlerde AYNI dosya içeriği"
    elif [ "$DOLU" -gt 1 ]; then
      echo "    [ok] içerikler düğümlere özgü ($DOLU dolu / $BOS boş)"
    else
      echo "    [bilgi] karşılaştırma için yeterli dolu dosya yok ($DOLU dolu / $BOS boş)"
    fi
  done
  rm -rf "$TMPX"
  echo
  echo "## Hatırlatmalar"
  echo " - Bu günlükler DOSYA İÇİ sırayla alınmıştır; 'sort' ile işlemeyin."
  echo " - Saat adımı varsa süre hesabında hangi eksende ölçüldüğünü yazın."
  echo " - sosreport bu dizinleri toplamaz; olay raporuna bu paketi ekleyin."
} > "$CIKTI/MANIFEST.txt"

echo
echo "=== Tamamlandı: $CIKTI"
sed -n '1,40p' "$CIKTI/MANIFEST.txt"
