#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Linux Destek Ekibi, Remzi AKYUZ
"""Patroni Grafana panosunu üretir (roles/izleme_merkez_kaydi/files/patroni-pano.json).

Pano elle düzenlenmez; bu betik değiştirilir ve yeniden koşulur:
    tools/grafana-pano-uret.py
Veri kaynağı kimliği dosyada __DS_UID__ olarak durur; rol kurulumda değiştirir.
Sorgular: Patroni REST /metrics (patroni_*), pmproxy üzerinden PCP (kernel_*,
mem_*, filesys_*, haproxy_*, postgresql_*) ve mmv_ha_* (arşiv/yedek durumu).
"""
import json
import sys
import os

DS = {"type": "prometheus", "uid": "__DS_UID__"}
K = 'kume="$kume"'
# Ortak yedek sunucusunda yedek metrikleri stanza basina ornektir
# (instname = stanza). Bu suzgec v2.5.0'da pano dosyasina ELLE eklenmisti ve uretecte yoktu;
# uretec yeniden kosulsaydi suzgec kalkar, iki kumenin yedek yasi karisirdi. Artik burada.
# SINIR: pano kumeler icin ortaktir ve stanza adini bilmez; stanza adi = kume adi varsayilir
# (pgbackrest_stanza varsayilani patroni_scope). Stanza adi farkli verilen kumede bu uc panel
# BOS kalir; alarm kurallari etkilenmez (onlar pgbackrest_stanza degerini kullanir).
KS = 'kume="$kume", instname="$kume"'
paneller = []
_y = 0


def _hedef(expr, legend="{{dugum}}", instant=False):
    return {"datasource": DS, "editorMode": "code", "expr": expr, "legendFormat": legend,
            "instant": instant, "range": not instant, "refId": "A"}


def satir(baslik):
    global _y
    paneller.append({"type": "row", "title": baslik, "collapsed": False,
                     "gridPos": {"h": 1, "w": 24, "x": 0, "y": _y}, "panels": []})
    _y += 1


def stat(baslik, expr, x, w=4, birim="none", esikler=None, eslemeler=None, legend="{{dugum}}", aciklama=""):
    adimlar = esikler or [{"color": "green", "value": None}]
    paneller.append({
        "type": "stat", "title": baslik, "description": aciklama, "datasource": DS,
        "targets": [_hedef(expr, legend, instant=True)],
        "gridPos": {"h": 4, "w": w, "x": x, "y": _y},
        "fieldConfig": {"defaults": {"unit": birim, "color": {"mode": "thresholds"},
                                     "thresholds": {"mode": "absolute", "steps": adimlar},
                                     "mappings": eslemeler or []}, "overrides": []},
        "options": {"reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False},
                    "orientation": "auto", "textMode": "auto", "colorMode": "value",
                    "graphMode": "none", "justifyMode": "auto"}})


def grafik(baslik, hedefler, x, w=12, birim="none", aciklama="", h=8):
    ts = []
    for i, (expr, legend) in enumerate(hedefler):
        t = _hedef(expr, legend)
        t["refId"] = chr(ord("A") + i)
        ts.append(t)
    paneller.append({
        "type": "timeseries", "title": baslik, "description": aciklama, "datasource": DS,
        "targets": ts, "gridPos": {"h": h, "w": w, "x": x, "y": _y},
        "fieldConfig": {"defaults": {"unit": birim, "custom": {"lineWidth": 1, "fillOpacity": 8,
                                                              "showPoints": "never", "spanNulls": False}},
                        "overrides": []},
        "options": {"legend": {"displayMode": "list", "placement": "bottom"},
                    "tooltip": {"mode": "multi", "sort": "desc"}}})


def ileri(h):
    global _y
    _y += h


kirmizi_sifir_disi = [{"color": "green", "value": None}, {"color": "red", "value": 1}]
arsiv_esleme = [{"type": "value", "options": {
    "0": {"text": "normal", "color": "green"}, "1": {"text": "replika", "color": "blue"},
    "2": {"text": "TAKILI (bekleniyor)", "color": "orange"}, "3": {"text": "TAKILI", "color": "red"},
    "4": {"text": "PG yok", "color": "orange"}, "5": {"text": "onarildi", "color": "yellow"}}}]

satir("Kume durumu")
stat("Lider", 'patroni_primary{%s} == 1' % K, 0, 4, legend="{{dugum}}",
     eslemeler=[{"type": "value", "options": {"1": {"text": "LIDER", "color": "green"}}}],
     aciklama="patroni_primary = 1 olan dugum")
stat("Lider sayisi", 'sum(patroni_primary{%s})' % K, 4, 3, legend="lider",
     esikler=[{"color": "red", "value": None}, {"color": "green", "value": 1}, {"color": "red", "value": 2}],
     aciklama="1 olmali")
stat("Calisan PostgreSQL", 'sum(patroni_postgres_running{%s})' % K, 7, 3, legend="dugum",
     esikler=[{"color": "red", "value": None}, {"color": "orange", "value": 2}, {"color": "green", "value": 3}])
stat("Zaman cizgisi", 'max(patroni_postgres_timeline{%s})' % K, 10, 3, legend="TL",
     aciklama="Her lider degisiminde artar")
stat("En buyuk replika gecikmesi",
     'max((max by (kume) (patroni_xlog_location{%s}) * on (kume) group_right() patroni_replica{%s}) - patroni_xlog_replayed_location{%s})' % (K, K, K),
     13, 4, birim="bytes", legend="gecikme",
     esikler=[{"color": "green", "value": None}, {"color": "orange", "value": 67108864}])
stat("Bekleyen yeniden baslatma", 'sum(patroni_pending_restart{%s})' % K, 17, 3, legend="dugum",
     esikler=[{"color": "green", "value": None}, {"color": "orange", "value": 1}])
stat("Bakim kipi", 'max(patroni_is_paused{%s})' % K, 20, 4, legend="pause",
     eslemeler=[{"type": "value", "options": {"0": {"text": "kapali", "color": "green"},
                                               "1": {"text": "ACIK", "color": "orange"}}}])
ileri(4)

satir("Arsiv ve yedek")
stat("Arsivleyici durumu", 'mmv_ha_arsiv_durum_kodu{%s}' % K, 0, 6, eslemeler=arsiv_esleme,
     aciklama="pg-arsiv-bekcisi durum kodu (dugum basina)")
stat("Bekleyen WAL parcasi", 'max(mmv_ha_arsiv_bekleyen_parca{%s})' % K, 6, 3, legend="parca",
     esikler=[{"color": "green", "value": None}, {"color": "orange", "value": 4}, {"color": "red", "value": 16}])
stat("Depo WAL gecikmesi (parca)",
     'max by (kume) (patroni_xlog_location{%s}) / 16777216 - on (kume) max by (kume) (mmv_ha_yedek_arsiv_azami_parca{%s})' % (K, KS),
     9, 4, legend="parca",
     esikler=[{"color": "green", "value": None}, {"color": "orange", "value": 4}, {"color": "red", "value": 8}],
     aciklama="Liderin WAL parcasi - depodaki en yeni parca")
stat("Son yedek yasi", 'time() - max(mmv_ha_yedek_son_yedek_zamani{%s})' % KS, 13, 4, birim="s", legend="yas",
     esikler=[{"color": "green", "value": None}, {"color": "orange", "value": 93600}, {"color": "red", "value": 108000}])
stat("Son tam yedek yasi", 'time() - max(mmv_ha_yedek_son_tam_zamani{%s})' % KS, 17, 4, birim="s", legend="yas",
     esikler=[{"color": "green", "value": None}, {"color": "orange", "value": 691200}, {"color": "red", "value": 777600}])
stat("Kendiliginden onarim", 'sum(mmv_ha_arsiv_onarim_toplam{%s})' % K, 21, 3, legend="adet",
     esikler=[{"color": "green", "value": None}, {"color": "orange", "value": 1}],
     aciklama="Bekci baslangicindan beri onarilan takilma sayisi")
ileri(4)

satir("Replikasyon ve veritabani")
grafik("Replika gecikmesi (uygulama)",
       [('(max by (kume) (patroni_xlog_location{%s}) * on (kume) group_right() patroni_replica{%s}) - patroni_xlog_replayed_location{%s}' % (K, K, K), "{{dugum}}")],
       0, birim="bytes")
grafik("WAL uretim hizi (lider)", [('rate(patroni_xlog_location{%s}[5m]) > 0' % K, "{{dugum}}")], 12, birim="Bps")
ileri(8)
grafik("Baglanti sayisi (veritabani basina)",
       [('postgresql_stat_database_numbackends{%s}' % K, "{{dugum}} {{instname}}")], 0)
grafik("Islem hizi (commit/sn)",
       [('sum by (dugum) (rate(postgresql_stat_database_xact_commit{%s}[5m]))' % K, "{{dugum}}")], 12, birim="ops")
ileri(8)

satir("Isletim sistemi")
grafik("CPU kullanimi",
       [('1 - rate(kernel_all_cpu_idle{%s}[5m]) / (rate(kernel_all_cpu_idle{%s}[5m]) + rate(kernel_all_cpu_user{%s}[5m]) + rate(kernel_all_cpu_sys{%s}[5m]) + rate(kernel_all_cpu_wait_total{%s}[5m]) + rate(kernel_all_cpu_steal{%s}[5m]))' % (K, K, K, K, K, K), "{{dugum}}")],
       0, 8, birim="percentunit",
       aciklama="Bosta olmayan zamanin orani (sayaclarin kendi toplamina bolunur; birimden bagimsiz)")
grafik("Kullanilabilir bellek orani",
       [('mem_util_available{%s} / on (dugum) mem_physmem{%s}' % (K, K), "{{dugum}}")], 8, 8, birim="percentunit")
grafik("Bellek basinci (PSI some, 1 dk)",
       [('kernel_all_pressure_memory_some_avg{%s, instname="1 minute"}' % K, "{{dugum}}")], 16, 8, birim="percent")
ileri(8)
grafik("Dosya sistemi dolulugu", [('filesys_full{%s}' % K, "{{dugum}} {{instname}}")], 0, 12, birim="percent")
grafik("IO basinci (PSI some, 1 dk)",
       [('kernel_all_pressure_io_some_avg{%s, instname="1 minute"}' % K, "{{dugum}}")], 12, 6, birim="percent")
grafik("Yuk ortalamasi (1 dk)", [('kernel_all_load{%s, instname="1 minute"}' % K, "{{dugum}}")], 18, 6)
ileri(8)

satir("Disk (aygit basina)")
DL = "{{dugum}} {{instname}}"
grafik("Disk mesgul orani (iostat %util karsiligi)",
       [('rate(disk_dev_avactive{%s}[5m]) / 1000' % K, DL)], 0, 8, birim="percentunit",
       aciklama="Diskin is yaptigi surenin orani; surekli 0,9 ustu doygunluk")
grafik("Islem basina disk gecikmesi",
       [('rate(disk_dev_read_rawactive{%s}[5m]) / (rate(disk_dev_read{%s}[5m]) > 0)' % (K, K), DL + " okuma"),
        ('rate(disk_dev_write_rawactive{%s}[5m]) / (rate(disk_dev_write{%s}[5m]) > 0)' % (K, K), DL + " yazma")],
       8, 8, birim="ms", aciklama="iostat r_await / w_await karsiligi")
grafik("Disk kuyrugu (ortalama bekleyen istek)",
       [('rate(disk_dev_aveq{%s}[5m]) / 1000' % K, DL)], 16, 8,
       aciklama="iostat aqu-sz karsiligi")
ileri(8)
grafik("Disk is hacmi (bayt/sn)",
       [('rate(disk_dev_read_bytes{%s}[5m]) * 1024' % K, DL + " okuma"),
        ('rate(disk_dev_write_bytes{%s}[5m]) * 1024' % K, DL + " yazma")], 0, 8, birim="Bps")
grafik("Disk islem sayisi (islem/sn)",
       [('rate(disk_dev_read{%s}[5m])' % K, DL + " okuma"),
        ('rate(disk_dev_write{%s}[5m])' % K, DL + " yazma")], 8, 8, birim="iops")
grafik("inode dolulugu",
       [('100 * filesys_usedfiles{%s} / (filesys_maxfiles{%s} > 0)' % (K, K), DL)], 16, 5, birim="percent")
stat("Salt okunur bolum", 'sum by (dugum) (filesys_readonly{%s})' % K, 21, 3, legend="{{dugum}}",
     esikler=kirmizi_sifir_disi, aciklama="0 olmali; salt okunura dusen bolum sayisi")
ileri(8)

satir("Bellek ve swap")
grafik("Swap kullanimi",
       [('swap_used{%s}' % K, "{{dugum}} kullanilan"), ('swap_length{%s}' % K, "{{dugum}} boyut")], 0, 8, birim="bytes",
       aciklama="Swap alani olmayan sunucuda iki deger de 0 gorunur. vm.swappiness=1: kullanim bellek darligini gosterir")
grafik("Swap sayfa hareketi (sayfa/sn)",
       [('rate(swap_pagesout{%s}[5m])' % K, "{{dugum}} yazilan"), ('rate(swap_pagesin{%s}[5m])' % K, "{{dugum}} okunan")], 8, 8)
stat("OOM ile oldurulen surec (24 sa)", 'increase(mem_vmstat_oom_kill{%s}[24h])' % K, 16, 4, legend="{{dugum}}",
     esikler=kirmizi_sifir_disi, aciklama="0 olmali")
stat("Acik dosya / sinir", 'vfs_files_count{%s} / (vfs_files_max{%s} > 0)' % (K, K), 20, 4, birim="percentunit",
     legend="{{dugum}}", esikler=[{"color": "green", "value": None}, {"color": "orange", "value": 0.6}, {"color": "red", "value": 0.8}])
ileri(4)
stat("Calisma suresi", 'kernel_all_uptime{%s}' % K, 16, 8, birim="s", legend="{{dugum}}",
     esikler=[{"color": "orange", "value": None}, {"color": "green", "value": 600}],
     aciklama="Sunucunun acik kaldigi sure; kucuk deger yeni yeniden baslamayi gosterir")
ileri(4)

satir("Saat ve sertifika")
stat("Saat esitlemesi", 'mmv_ha_sistem_saat_esitli{%s}' % K, 0, 8, legend="{{dugum}}",
     eslemeler=[{"type": "value", "options": {"1": {"text": "esitli", "color": "green"},
                                              "0": {"text": "ESITLI DEGIL", "color": "red"}}}])
stat("Saat hata siniri", 'mmv_ha_sistem_saat_azami_hata_us{%s} / 1000' % K, 8, 8, birim="ms", legend="{{dugum}}",
     esikler=[{"color": "green", "value": None}, {"color": "orange", "value": 500}, {"color": "red", "value": 1000}],
     aciklama="Cekirdegin saat hata siniri; esitleme durunca buyur (saniyede 0,5 ms)")
stat("En yakin sertifika bitisi", 'mmv_ha_sistem_sertifika_en_yakin_bitis_gun{%s}' % K, 16, 8, birim="d", legend="{{dugum}}",
     esikler=[{"color": "red", "value": None}, {"color": "orange", "value": 7}, {"color": "green", "value": 30}],
     aciklama="Sunucudaki sertifikalardan bitisi en yakin olana kalan gun")
ileri(4)

satir("Ag (kart basina)")
stat("Ag karti durumu", 'network_interface_up{%s}' % K, 0, 24, legend=DL,
     eslemeler=[{"type": "value", "options": {"1": {"text": "acik", "color": "green"},
                                              "0": {"text": "KAPALI", "color": "red"}}}],
     aciklama="Her sunucunun her ag karti (lo haric)")
ileri(4)
grafik("Ag trafigi (bit/sn)",
       [('rate(network_interface_in_bytes{%s}[5m]) * 8' % K, DL + " gelen"),
        ('rate(network_interface_out_bytes{%s}[5m]) * 8' % K, DL + " giden")], 0, 8, birim="bps")
grafik("Ag hatalari ve dusen paket (adet/sn)",
       [('rate(network_interface_in_errors{%s}[5m]) + rate(network_interface_out_errors{%s}[5m])' % (K, K), DL + " hata"),
        ('rate(network_interface_in_drops{%s}[5m]) + rate(network_interface_out_drops{%s}[5m])' % (K, K), DL + " dusen")],
       8, 8, aciklama="Lab tabani: sanal kopruden gelen cerceveler nedeniyle kart basina yaklasik 0,5 adet/sn (ortam kaynakli); alarm oran uzerinden calisir")
grafik("Kart doluluk orani (trafik / kart hizi)",
       [('(rate(network_interface_in_bytes{%s}[5m]) + rate(network_interface_out_bytes{%s}[5m])) / (network_interface_speed{%s} * 1048576 > 0)' % (K, K, K), DL)],
       16, 8, birim="percentunit", aciklama="Kart hizini bildirmeyen arayuzde deger gorunmez")
ileri(8)
grafik("TCP yeniden iletim orani",
       [('rate(network_tcp_retranssegs{%s}[5m]) / (rate(network_tcp_outsegs{%s}[5m]) > 0)' % (K, K), "{{dugum}}")],
       0, 8, birim="percentunit")
grafik("Kurulu TCP baglanti sayisi", [('network_tcp_currestab{%s}' % K, "{{dugum}}")], 8, 8)
grafik("TCP dinleme kuyrugu tasmasi (adet/sn)",
       [('rate(network_tcp_listenoverflows{%s}[5m])' % K, "{{dugum}} tasma"),
        ('rate(network_tcp_listendrops{%s}[5m])' % K, "{{dugum}} dusen")], 16, 8, aciklama="0 olmali")
ileri(8)

satir("Yuk dengeleyici (HAProxy, keepalived, PgBouncer)")
servis_esleme = [{"type": "value", "options": {"1": {"text": "calisiyor", "color": "green"},
                                                "0": {"text": "DURDU", "color": "red"}}}]
stat("VIP sahibi", 'mmv_ha_lb_vip_sahibi{%s} == 1' % K, 0, 4, legend="{{dugum}}",
     eslemeler=[{"type": "value", "options": {"1": {"text": "VIP", "color": "green"}}}],
     aciklama="VIP adresini tasiyan yuk dengeleyici dugumu")
stat("VIP sahibi sayisi", 'sum(mmv_ha_lb_vip_sahibi{%s})' % K, 4, 3, legend="adet",
     esikler=[{"color": "red", "value": None}, {"color": "green", "value": 1}, {"color": "red", "value": 2}],
     aciklama="1 olmali. 0: VIP yok; 2: bolunme")
stat("Servisler", '{__name__=~"mmv_ha_lb_servis_.+", %s}' % K, 7, 11, legend="{{dugum}} {{__name__}}",
     eslemeler=servis_esleme, aciklama="haproxy, keepalived, pgbouncer, pgbouncer-ro, gecikme bekcisi (dugum basina)")
stat("Yazma havuzu (saglikli)", 'haproxy_stat_act{%s, instname="pg_primary::BACKEND"}' % K, 18, 3,
     esikler=[{"color": "red", "value": None}, {"color": "green", "value": 1}, {"color": "red", "value": 2}],
     aciklama="1 olmali (lider)")
stat("Okuma havuzu (saglikli)", 'haproxy_stat_act{%s, instname="pg_replicas::BACKEND"}' % K, 21, 3,
     esikler=[{"color": "red", "value": None}, {"color": "green", "value": 1}])
ileri(4)
grafik("On uc oturum dolulugu (oturum / sinir)",
       [('haproxy_stat_scur{%s, instname=~".*::FRONTEND"} / (haproxy_stat_slim{%s, instname=~".*::FRONTEND"} > 0)' % (K, K),
         "{{dugum}} {{instname}}")], 0, 8, birim="percentunit")
grafik("Baglanti hizi ve kuyruk",
       [('haproxy_stat_rate{%s, instname=~".*::FRONTEND"}' % K, "{{dugum}} {{instname}} hiz/sn"),
        ('haproxy_stat_qcur{%s, instname=~".*::BACKEND"}' % K, "{{dugum}} {{instname}} kuyruk")], 8, 8)
grafik("HAProxy sureci bosta (%)", [('haproxy_info_idle_pct{%s}' % K, "{{dugum}}")], 16, 8, birim="percent")
ileri(8)
grafik("Etkin oturum (havuz toplami)",
       [('haproxy_stat_scur{%s, instname=~".*::BACKEND"}' % K, "{{dugum}} {{instname}}")], 0, 8)
grafik("Saglikli sunucu sayisi (havuz)",
       [('haproxy_stat_act{%s, instname=~".*::BACKEND"}' % K, "{{dugum}} {{instname}}")], 8, 8)
grafik("Saglik denetimi dususleri (15 dk)",
       [('increase(haproxy_stat_chkdown{%s, instname!~".*::(BACKEND|FRONTEND)"}[15m])' % K, "{{dugum}} {{instname}}")], 16, 8)
ileri(8)

grafik("HAProxy sureleri (ortalama, son 1024 istek)",
       [('haproxy_stat_qtime{%s, instname=~".*::BACKEND"}' % K, "{{dugum}} {{instname}} kuyruk"),
        ('haproxy_stat_ctime{%s, instname=~".*::BACKEND"}' % K, "{{dugum}} {{instname}} baglanti")], 0, 8, birim="ms",
       aciklama="Kuyrukta bekleme ve arka uca baglanma suresi")
grafik("HAProxy trafigi (bit/sn)",
       [('rate(haproxy_stat_bin{%s, instname=~".*::FRONTEND"}[5m]) * 8' % K, "{{dugum}} {{instname}} gelen"),
        ('rate(haproxy_stat_bout{%s, instname=~".*::FRONTEND"}[5m]) * 8' % K, "{{dugum}} {{instname}} giden")], 8, 8, birim="bps")
grafik("Yeniden deneme ve yeniden dagitim (15 dk)",
       [('increase(haproxy_stat_wretr{%s, instname=~".*::BACKEND"}[15m])' % K, "{{dugum}} {{instname}} yeniden deneme"),
        ('increase(haproxy_stat_wredis{%s, instname=~".*::BACKEND"}[15m])' % K, "{{dugum}} {{instname}} yeniden dagitim")], 16, 8,
       aciklama="Arka uca baglanti kurulamayinca artar; 0 olmali")
ileri(8)

satir("PgBouncer havuzlari (ic istatistikler)")


def pgb(olcum, ek=""):
    # Ornek basina (yazma 6432, okuma 6433) ayri hedef: metrik adi ornegi tasir
    return [('mmv_ha_pgb_%s_%s{%s}' % (o, olcum, K), "{{dugum}} %s%s" % (o, ek)) for o in ("yazma", "okuma")]


def pgb_oran(olcum, bolen=None, carpan="", ek=""):
    if bolen:
        return [('rate(mmv_ha_pgb_%s_%s{%s}[5m]) / (rate(mmv_ha_pgb_%s_%s{%s}[5m]) > 0)%s' % (o, olcum, K, o, bolen, K, carpan),
                 "{{dugum}} %s%s" % (o, ek)) for o in ("yazma", "okuma")]
    return [('rate(mmv_ha_pgb_%s_%s{%s}[5m])' % (o, olcum, K), "{{dugum}} %s%s" % (o, ek)) for o in ("yazma", "okuma")]


stat("Yonetim konsolu", '{__name__=~"mmv_ha_pgb_.+_erisim", %s}' % K, 0, 8, legend="{{dugum}} {{__name__}}",
     eslemeler=[{"type": "value", "options": {"1": {"text": "yanit veriyor", "color": "green"},
                                              "0": {"text": "YANIT YOK", "color": "red"}}}],
     aciklama="PgBouncer ornegi yerel yonetim soketinden yanit veriyor mu (yazma 6432, okuma 6433)")
stat("Bekleyen istemci", '{__name__=~"mmv_ha_pgb_.+_istemci_bekleyen", %s}' % K, 8, 8, legend="{{dugum}} {{__name__}}",
     esikler=kirmizi_sifir_disi, aciklama="Arka uc baglantisi icin sirada bekleyen istemci sayisi; 0 olmali")
stat("En uzun bekleme", '{__name__=~"mmv_ha_pgb_.+_azami_bekleme_ms", %s}' % K, 16, 8, birim="ms",
     legend="{{dugum}} {{__name__}}",
     esikler=[{"color": "green", "value": None}, {"color": "orange", "value": 1000}, {"color": "red", "value": 5000}],
     aciklama="Sirada en uzun bekleyen istemcinin bekleme suresi")
ileri(4)
grafik("Istemciler (aktif ve bekleyen)", pgb("istemci_aktif", " aktif") + pgb("istemci_bekleyen", " bekleyen"), 0, 8)
grafik("Arka uc baglantilari (aktif ve bosta)", pgb("sunucu_aktif", " aktif") + pgb("sunucu_bosta", " bosta"), 8, 8)
grafik("Doluluk (istemci siniri ve arka uc siniri)",
       [(e + " / 1000", l) for e, l in pgb("istemci_doluluk_binde", " istemci") + pgb("db_doluluk_binde", " arka uc")],
       16, 8, birim="percentunit",
       aciklama="istemci: bagli istemci / max_client_conn; arka uc: en dolu veritabaninin baglantisi / max_db_connections")
ileri(8)
grafik("Islem ve sorgu hizi (saniyede)", pgb_oran("toplam_islem", ek=" islem") + pgb_oran("toplam_sorgu", ek=" sorgu"), 0, 8, birim="ops")
grafik("Ortalama havuz beklemesi (islem basina)", pgb_oran("toplam_bekleme_us", "toplam_islem", " / 1000"), 8, 8, birim="ms",
       aciklama="Istemcinin arka uc baglantisi icin bekledigi ortalama sure")
grafik("Ortalama islem suresi", pgb_oran("toplam_islem_us", "toplam_islem", " / 1000"), 16, 8, birim="ms")
ileri(8)

for i, p in enumerate(paneller, 1):
    p["id"] = i

pano = {
    "uid": "patroni-kume", "title": "Patroni kume izleme", "tags": ["patroni", "postgresql"],
    "schemaVersion": 39, "version": 1, "editable": False, "timezone": "browser",
    "refresh": "1m", "time": {"from": "now-6h", "to": "now"},
    "templating": {"list": [{
        "name": "kume", "label": "Kume", "type": "query", "datasource": DS,
        "query": {"query": "label_values(patroni_primary, kume)", "refId": "kume"},
        "refresh": 2, "sort": 1, "multi": False, "includeAll": False}]},
    "panels": paneller,
}
hedef = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "roles",
                     "izleme_merkez_kaydi", "files", "patroni-pano.json")
# "--cikti YOL" verilirse pano oraya yazilir (kalite kapisi uretec ciktisini depodaki
# dosyayla karsilastirir; depodaki dosyaya dokunmaz).
if "--cikti" in sys.argv:
    hedef = sys.argv[sys.argv.index("--cikti") + 1]
with open(hedef, "w") as f:
    json.dump(pano, f, indent=1, ensure_ascii=True)
    f.write("\n")
print("yazildi: %s (%d panel)" % (os.path.normpath(hedef), len(paneller)))
