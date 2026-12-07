#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Linux Destek Ekibi, Remzi AKYUZ
# =====================================================================
#  pgbackrest-coklu-stanza-sinama.sh - tek yedek sunucusunda birden cok
#  kume (stanza) tasariminin pgBackRest davranis sinamasi.
#
#  NEREDE: YALNIZ geri donulebilir (anlik kopyasi alinmis) BOS bir lab
#  sunucusunda, root (sudo) ile. Uretim/canli sunucuda KOSULMAZ.
#  Sunucuya paket kurar (pgbackrest, postgresql18-server), gecici kullanici
#  ve dizin acar (/var/tmp/pgbt); is bitince sunucu anlik kopyaya dondurulur.
#
#  YUK: iki kucuk PostgreSQL ornegi (initdb, ~40 MB), iki pgBackRest
#  sunucu sureci, iki tam yedek (birkac MB). Etkisi: birkac saniye CPU/IO,
#  sunucu bossa ihmal edilebilir. Kurulu kume uzerinde KOSULMAZ.
#
#  SINANANLAR:
#   S1  conf.d/<stanza>.conf icindeki stanza bolumunden repo1-* (yol,
#       sifre, saklama) secenekleri okunuyor mu (ana dosyada yokken)
#   S2  ayni repo yolunda iki stanza, FARKLI repo1-cipher-pass ile
#       stanza-create + backup + info calisiyor mu, birbirini bozmuyor mu
#   S3  kume basina ayri TLS sunucu sureci (ayri kapi, ayri CA, ayri
#       sertifika, ayri tls-server-auth) --config + --config-include-path
#       ile calisiyor mu
#   S4  yetki ayrimi: A kumesinin istemcisi B stanzasina erisemiyor mu,
#       B'nin istemcisi A'nin kapisinda TLS dogrulamasindan geciyor mu
# =====================================================================
set -u
K=/var/tmp/pgbt
PGB=/usr/bin/pgbackrest
PGBIN=/usr/pgsql-18/bin
SONUC=0
gec() { echo "GECTI  $*"; }
kal() { echo "KALDI  $*"; SONUC=1; }

dnf -q -y install pgbackrest postgresql18-server openssl >/dev/null 2>&1 || { echo "paket kurulamadi"; exit 2; }
rm -rf $K; mkdir -p $K/{etc/conf.d,sunucu,tls,log,repo,spool,lock}
chown postgres:postgres $K
cd $K/tls || exit 2

# --- iki ayri CA (A ve B), sunucu ve istemci sertifikalari -----------
ca() { openssl ecparam -name prime256v1 -genkey -noout -out $1.key 2>/dev/null
       openssl req -x509 -new -key $1.key -days 2 -subj "/CN=$1" -out $1.crt 2>/dev/null; }
sert() { # ad CN CA
  openssl ecparam -name prime256v1 -genkey -noout -out $1.key 2>/dev/null
  openssl req -new -key $1.key -subj "/CN=$2" -out $1.csr 2>/dev/null
  printf "subjectAltName=IP:127.0.0.1,DNS:localhost,DNS:%s\nextendedKeyUsage=serverAuth,clientAuth\n" "$2" > $1.ext
  openssl x509 -req -in $1.csr -CA $3.crt -CAkey $3.key -CAcreateserial -days 2 -extfile $1.ext -out $1.crt 2>/dev/null; }
ca caA; ca caB
sert srvA yedek.lab caA; sert srvB yedek.lab caB
sert dugumA dugumA.lab caA; sert dugumB dugumB.lab caB

# --- iki PostgreSQL ornegi --------------------------------------------
for s in 1 2; do
  sudo -u postgres $PGBIN/initdb -D $K/pg$s -A trust >/dev/null 2>&1 || { echo initdb hata; exit 2; }
  cat >> $K/pg$s/postgresql.conf <<EOF
port=550$s
listen_addresses=''
unix_socket_directories='$K/lock'
archive_mode=on
archive_command='$PGB --config=$K/etc/pgbackrest.conf --config-include-path=$K/etc/conf.d --stanza=s$s archive-push %p'
EOF
done

# --- yapilandirma: ana dosyada YALNIZ ortak ayar; repo ayarlari stanza bolumunde
cat > $K/etc/pgbackrest.conf <<EOF
[global]
log-path=$K/log
lock-path=$K/lock
log-level-console=warn
log-level-file=detail
compress-type=zst
start-fast=y
EOF
for s in 1 2; do
cat > $K/etc/conf.d/s$s.conf <<EOF
[s$s]
repo1-path=$K/repo
repo1-retention-full=2
repo1-cipher-type=aes-256-cbc
repo1-cipher-pass=sinama-parola-$s-$(openssl rand -hex 8)
pg1-path=$K/pg$s
pg1-port=550$s
pg1-socket-path=$K/lock
EOF
done
chown -R postgres:postgres $K; chmod 700 $K/pg1 $K/pg2
for s in 1 2; do sudo -u postgres $PGBIN/pg_ctl -D $K/pg$s -l $K/log/pg$s.log -w start >/dev/null || { echo pg baslamadi; exit 2; }; done

B="sudo -u postgres $PGB --config=$K/etc/pgbackrest.conf --config-include-path=$K/etc/conf.d"

# --- S1 + S2 ------------------------------------------------------------
for s in 1 2; do
  $B --stanza=s$s stanza-create >/dev/null 2>$K/log/sc$s.err && gec "S2 stanza-create s$s" || kal "S2 stanza-create s$s: $(tail -2 $K/log/sc$s.err)"
  $B --stanza=s$s check >/dev/null 2>$K/log/ck$s.err && gec "S2 check s$s (arsiv itme)" || kal "S2 check s$s: $(tail -2 $K/log/ck$s.err)"
  $B --stanza=s$s --type=full backup >/dev/null 2>$K/log/bk$s.err && gec "S2 full backup s$s" || kal "S2 backup s$s: $(tail -2 $K/log/bk$s.err)"
done
for s in 1 2; do
  n=$($B --stanza=s$s info --output=json 2>/dev/null | python3 -c 'import sys,json; d=json.load(sys.stdin); print(len(d[0]["backup"]), d[0]["status"]["code"])')
  [ "$n" = "1 0" ] && gec "S1/S2 info s$s: 1 yedek, durum ok" || kal "S1/S2 info s$s: '$n'"
done
# Yanlis parola ile s1 okunamamali (sifreler gercekten ayri)
sed "s/^repo1-cipher-pass=.*/repo1-cipher-pass=yanlis/" $K/etc/conf.d/s1.conf > $K/s1-yanlis.conf
mkdir -p $K/yanlis.d; cp $K/s1-yanlis.conf $K/yanlis.d/s1.conf; chown -R postgres $K/yanlis.d
sudo -u postgres $PGB --config=$K/etc/pgbackrest.conf --config-include-path=$K/yanlis.d --stanza=s1 info --output=json 2>/dev/null | grep -q '"code":0' \
  && kal "S2 yanlis parola ile s1 OKUNDU (sifre ayrimi yok)" || gec "S2 yanlis parola ile s1 okunamiyor"
ls $K/repo/backup $K/repo/archive | tr '\n' ' '; echo

# --- S3 + S4: kume basina ayri TLS sunucu sureci ------------------------
for x in A:1:18432 B:2:18433; do IFS=: read k s p <<<"$x"
cat > $K/sunucu/s$s.conf <<EOF
[global]
log-path=$K/log
lock-path=$K/lock
log-level-file=detail
log-level-console=warn
tls-server-address=127.0.0.1
tls-server-port=$p
tls-server-ca-file=$K/tls/ca$k.crt
tls-server-cert-file=$K/tls/srv$k.crt
tls-server-key-file=$K/tls/srv$k.key
tls-server-auth=dugum$k.lab=s$s
EOF
done
chown -R postgres:postgres $K; chmod 600 $K/tls/*.key
# shellcheck disable=SC2024  # yönlendirme bilerek çağıran kabukta (root) yapılır; günlük dosyası root yazar
for s in 1 2; do sudo -u postgres nohup $PGB --config=$K/sunucu/s$s.conf --config-include-path=$K/etc/conf.d server >$K/log/srv$s.out 2>&1 & done
sleep 2
ss -ltn | grep -E ':1843[23] ' | awk '{print "dinleyen:",$4}'

# Istemci: dugum gibi davranir (repo ayari yok, yalniz repo1-host)
istemci() { # dugum stanza kapi ca
  printf "[global]\nlog-path=$K/log\nlock-path=$K/lock\nlog-level-console=error\nlog-level-file=off\n[%s]\npg1-path=$K/yok\n" "$2" > $K/istemci-$1-$2.conf
  chown postgres $K/istemci-$1-$2.conf
  sudo -u postgres $PGB --config=$K/istemci-$1-$2.conf --config-include-path=$K/bos.d --stanza=$2 \
    --repo1-host=127.0.0.1 --repo1-host-type=tls --repo1-host-port=$3 \
    --repo1-host-ca-file=$K/tls/$4.crt --repo1-host-cert-file=$K/tls/$1.crt --repo1-host-key-file=$K/tls/$1.key \
    info --output=json 2>&1; }
mkdir -p $K/bos.d; chown postgres $K/bos.d
o=$(istemci dugumA s1 18432 caA); echo "$o" | grep -q '"code":0' && gec "S3 A dugumu -> A kapisi, s1 info" || kal "S3 A->s1: $(echo "$o" | tail -1)"
o=$(istemci dugumB s2 18433 caB); echo "$o" | grep -q '"code":0' && gec "S3 B dugumu -> B kapisi, s2 info" || kal "S3 B->s2: $(echo "$o" | tail -1)"
o=$(istemci dugumA s2 18432 caA); echo "$o" | grep -q '"code":0' && kal "S4 A dugumu s2'ye ERISTI" || gec "S4 A dugumu s2'ye erisemiyor: $(echo "$o" | grep -oE 'ERROR: \[[0-9]+\][^.]*' | head -1)"
o=$(istemci dugumB s2 18432 caA); echo "$o" | grep -q '"code":0' && kal "S4 B dugumu A kapisinda kabul edildi" || gec "S4 B dugumu A kapisinda reddedildi: $(echo "$o" | grep -oE 'ERROR: \[[0-9]+\][^.]*' | head -1)"
o=$(istemci dugumA s1 18433 caA); echo "$o" | grep -q '"code":0' && kal "S4 A dugumu B kapisinda kabul edildi" || gec "S4 A dugumu B kapisinda reddedildi: $(echo "$o" | grep -oE 'ERROR: \[[0-9]+\][^.]*' | head -1)"

# --- temizlik (sunucu zaten anlik kopyaya donulecek) ---------------------
pkill -u postgres -f "pgbackrest --config=$K/sunucu" 2>/dev/null
for s in 1 2; do sudo -u postgres $PGBIN/pg_ctl -D $K/pg$s -m fast stop >/dev/null 2>&1; done
$PGB version
echo "SONUC=$SONUC (0 = hepsi gecti)"
exit $SONUC
