#!/usr/bin/env python3
"""Patroni pending-restart üyelerini GÜVENLİ SIRAYLA yeniden başlatır.

Kullanım (Ansible ansible.builtin.script ile gönderilir):
    patroni-rolling-restart.py --scope pg-cluster [--bayrak-bekle]
        [--config /etc/patroni/patroni.yml] [--zaman-asimi 600]

SIRALAMA KURALI (kaynak: patroni/postgresql/config.py
effective_configuration — 4.1.4 kaynağından doğrulandı):
  Replikada controldata değeri DCS değerinden BÜYÜKSE Patroni şu
  parametreler için yüksek (eski) değerle çalışmayı sürdürür ve
  'Pending restart' bayrağını koyar:
    max_connections, max_prepared_transactions, max_locks_per_transaction,
    max_worker_processes, max_wal_senders
  Bu bayrak, LEADER yeni (düşük) değerle çalışıp WAL'daki
  XLOG_PARAMETER_CHANGE kaydı replikaya ulaşmadan replika restart'ıyla
  TEMİZLENEMEZ. Bu yüzden:
    - bu parametrelerden biri DÜŞÜYORSA  → leader ÖNCE, replikalar sonra
    - aksi halde (artış / diğer paramlar) → replikalar önce, leader EN SON
  (Laboratuvar bulgusu: leader-en-son döngüsü max_connections
  230→200 düşüşünde replikayı sonsuz restart ediyordu.)

LİDER DEVRİ: normal sırada (replikalar önce) lider
  yeniden başlatılmadan ÖNCE planlı SWITCHOVER yapılır — aday: streaming,
  bekleyen restart'ı olmayan (zaten yeniden başlatılmış) replika. Eski
  lider replika olur ve sonraki turda REPLİKA olarak yeniden başlatılır:
  yazma kesintisi PG kapanış+açılış süresi (büyük kirli tamponda dakikalar)
  yerine switchover süresi (~5 sn) olur. Eskiden lider YERİNDE restart
  ediliyordu (TL değişmiyordu). İstisna: controldata parametresi
  düşüyorsa lider ÖNCE ve yerinde başlatılmak ZORUNDADIR (yukarıdaki kural)
  — uyarı basılır. Uygun aday yoksa yerinde restart + uyarı.
  --lider-yerinde: eski davranış (bilinçli bakım penceresi).

GÜVENLİK AĞLARI:
  - Üye başına en fazla 2 restart; bayrağı yine temizlenmiyorsa net
    hata mesajıyla ÇIKILIR (sonsuz döngü yok).
  - Her restart sonrası: tüm üyeler running/streaming olana VE restart
    edilen üyenin bayrağı temizlenene (veya 90 sn) kadar beklenir —
    bayrak tazelenme yarışına (bir HA döngüsü gecikme) karşı.
  - Toplam süre tavanı (varsayılan 600 sn) aşılırsa hata ile çıkılır.
  - Betik başarısızlıkta sıfır-olmayan kodla çıkar; Ansible görevi
    DÜŞER (eski gömülü desen, sondaki echo yüzünden hatayı yutuyordu).
"""
import argparse
import json
import subprocess
import sys
import time

# patroni/postgresql/config.py effective_configuration options_mapping
KONTROL_PARAMLARI = {
    'max_connections',
    'max_prepared_transactions',
    'max_locks_per_transaction',
    'max_worker_processes',
    'max_wal_senders',
}


def uyeler(cfg):
    out = subprocess.run(
        ['patronictl', '-c', cfg, 'list', '--format', 'json'],
        capture_output=True, text=True, check=True).stdout
    return json.loads(out)


def bekleyenler(cfg):
    return [u for u in uyeler(cfg) if u.get('Pending restart')]


def hepsi_saglikli(cfg):
    return all(u['State'] in ('running', 'streaming') for u in uyeler(cfg))


def gecikme(u):
    v = u.get('Replay Lag', u.get('Lag in MB'))
    return v if isinstance(v, (int, float)) else float('inf')


def lider_devret(cfg, scope, lider, zaman_asimi):
    """Lideri planlı devret. Dönüş:
      ('ok', yeni)   — lider artık aday (yalnız 'lider == aday' ölçütü)
      ('yok', neden) — aday yok ya da Patroni AÇIKÇA reddetti; hiçbir şey
                       değişmedi → yerinde restart güvenli
      ('belirsiz', neden) — zaman aşımı ya da DCS'e düşme: devir SONRADAN
                       gerçekleşebilir → çağıran DURMALI (eşzamanlı işlem riski)
    patronictl switchover hatada da 0 döner — sonuç çıktı ve lider
    değişimiyle doğrulanır. Aday: nofailover/nosync etiketsiz, bekleyen
    restart'ı olmayan streaming replika; en düşük gecikmeli önce."""
    adaylar = sorted(
        [u for u in uyeler(cfg)
         if u.get('Role') != 'Leader' and u.get('State') == 'streaming'
         and not u.get('Pending restart')
         and not (u.get('Tags') or {}).get('nofailover')
         and not (u.get('Tags') or {}).get('nosync')],
        key=gecikme)
    if not adaylar:
        return ('yok', 'uygun aday yok')
    for u in adaylar:
        aday = u['Member']
        print(f">> planlı switchover: {lider} -> {aday} (lider restart öncesi)", flush=True)
        r = subprocess.run(['patronictl', '-c', cfg, 'switchover', scope,
                            '--leader', lider, '--candidate', aday, '--force'],
                           capture_output=True, text=True)
        cikti = (r.stdout + r.stderr).strip()
        if 'falling back to DCS' in cikti:
            dcs = True
        elif 'failed' in cikti.lower() or r.returncode != 0:
            print(f"!! switchover reddedildi ({aday}): {cikti[-200:]}", flush=True)
            continue                      # açık ret — sıradaki aday
        else:
            dcs = False
        son = time.time() + zaman_asimi
        while time.time() < son:
            time.sleep(2)
            try:
                yeni = [x['Member'] for x in uyeler(cfg) if x.get('Role') == 'Leader']
            except Exception:
                continue
            if yeni == [aday]:
                print(f">> yeni lider: {aday}", flush=True)
                print(f"SWITCHOVER={lider}->{aday}", flush=True)
                return ('ok', aday)
        return ('belirsiz', f"{zaman_asimi} sn içinde lider {aday} olmadı"
                + (" (DCS'e düşüldü — bekleyen /failover anahtarı olabilir)" if dcs else ""))
    return ('yok', 'tüm adaylar reddetti')


def dusurme_var(bekleyen):
    """Bekleyen nedenler içinde controldata-bağlı bir parametrenin
    DÜŞÜRÜLMESİ var mı? ('Pending restart reason' çok satırlı string:
    'max_connections: 230->200\\nwal_buffers: 38MB->47MB')"""
    for u in bekleyen:
        for satir in str(u.get('Pending restart reason') or '').splitlines():
            ad, _, fark = satir.partition(':')
            if ad.strip() not in KONTROL_PARAMLARI or '->' not in fark:
                continue
            eski, _, yeni = fark.partition('->')
            try:
                if int(eski.strip()) > int(yeni.strip()):
                    return True
            except ValueError:
                continue
    return False


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--scope', required=True)
    p.add_argument('--config', default='/etc/patroni/patroni.yml')
    p.add_argument('--zaman-asimi', type=int, default=600)
    p.add_argument('--devir-zaman-asimi', type=int, default=400,
                   help='switchover sonrası lider değişimini bekleme (sn) — eski '
                        'liderin kapanış checkpoint süresini kapsamalı '
                        '(çağıranlar patroni_timeout_stop_sec + 60 verir)')
    p.add_argument('--lider-yerinde', action='store_true',
                   help='lideri switchover yapmadan yerinde yeniden başlat '
                        '(eski davranış — bilinçli bakım penceresi)')
    p.add_argument('--bayrak-bekle', action='store_true',
                   help='DCS az önce değişti: bayrakların görünmesini bekle '
                        '(bayrak bir HA döngüsü — loop_wait — sonra görünür)')
    a = p.parse_args()

    if a.bayrak_bekle:
        for _ in range(12):
            if bekleyenler(a.config):
                break
            print('.. pending-restart bayrağı bekleniyor', flush=True)
            time.sleep(5)
        else:
            sys.exit('ZAMAN AŞIMI: DCS değişti ama pending-restart bayrağı '
                     'görünmedi')

    son_tarih = time.time() + a.zaman_asimi
    sayac = {}
    yeniden = []
    while True:
        bekleyen = bekleyenler(a.config)
        if not bekleyen:
            break
        if time.time() > son_tarih:
            sys.exit('ZAMAN AŞIMI: pending-restart yakınsamadı: '
                     + ', '.join(u['Member'] for u in bekleyen))

        leader_once = dusurme_var(bekleyen)
        # leader_once=True → Leader listenin BAŞINA, değilse SONUNA
        bekleyen.sort(key=lambda u: (u.get('Role') == 'Leader') != leader_once)
        hedef = bekleyen[0]
        ad = hedef['Member']

        # Normal sırada lider önce devredilir; eski lider sonraki
        # turda replika olarak yeniden başlatılır (sayaç artmaz).
        if hedef.get('Role') == 'Leader' and not leader_once and not a.lider_yerinde:
            sonuc, bilgi = lider_devret(a.config, a.scope, ad, a.devir_zaman_asimi)
            if sonuc == 'ok':
                continue                  # durumu YENİDEN oku — eski 'hedef' kullanılmaz
            if sonuc == 'belirsiz':
                sys.exit(f"HATA: lider devri belirsiz — {bilgi}. Yerinde restart "
                         f"YAPILMADI (eşzamanlı işlem riski). Durumu inceleyin: "
                         f"patronictl list; bekleyen devir bitince betiği yeniden koşun.")
            print(f"!! UYARI: {ad} devredilemedi ({bilgi}) — lider YERİNDE yeniden "
                  f"başlatılıyor (yazma kesintisi = restart süresi)", flush=True)
        elif hedef.get('Role') == 'Leader' and leader_once:
            print(f"!! UYARI: controldata parametresi düşüyor — lider {ad} ÖNCE ve "
                  f"YERİNDE yeniden başlatılmak zorunda (yazma kesintisi = restart süresi)",
                  flush=True)

        sayac[ad] = sayac.get(ad, 0) + 1
        if sayac[ad] > 2:
            sys.exit(f"HATA: {ad} 2 kez yeniden başlatıldı ama bayrağı "
                     f"temizlenmedi (neden: "
                     f"{hedef.get('Pending restart reason', '?')}). "
                     f"Elle inceleyin: journalctl -u patroni")

        print(f">> yeniden başlatılıyor: {ad} ({hedef.get('Role')})"
              f"{' [leader-önce: controldata parametresi düşüyor]' if leader_once and hedef.get('Role') == 'Leader' else ''}",
              flush=True)
        subprocess.run(['patronictl', '-c', a.config, 'restart', a.scope,
                        ad, '--force'], check=True)
        yeniden.append(ad)

        # Sağlık + restart edilen üyenin bayrağının temizlenmesini bekle
        # (≤90 sn). Düşürme senaryosunda replika bayrağı leader'dan önce
        # temizlenemez — o durumda süre dolar, döngü leader'ı seçer.
        for _ in range(18):
            time.sleep(5)
            if hepsi_saglikli(a.config) and \
                    ad not in [u['Member'] for u in bekleyenler(a.config)]:
                break

    print('YENIDEN_BASLATILAN=' + (','.join(yeniden) or 'yok'))
    print('SON DURUM:')
    subprocess.run(['patronictl', '-c', a.config, 'list'], check=True)


if __name__ == '__main__':
    main()
