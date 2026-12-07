#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Linux Destek Ekibi, Remzi AKYUZ
# =====================================================================
#  odt-sayfa-duzeni.py - uretilen ODT belgesine proje bicim kurallarini uygular
#
#  Kurallar (kullanici karari, 2026-12-08):
#    1. Yazi boyutu: belge basligi 18 punto, baska hicbir yazi 18 puntodan
#       buyuk ya da 10 puntodan kucuk olamaz.
#    2. Kod blogu, diyagram ve tablo kalan sayfaya sigmiyorsa yeni sayfadan
#       baslar (bir sayfaya sigacak boyuttaysa bolunmez).
#    3. Dik sayfaya sigmayan genis diyagram yatay sayfaya alinir (10 puntoda
#       dik sayfa 85, yatay sayfa 126 karakter alir); boylece satirlar kirilmaz.
#
#  Kullanim:  tools/odt-sayfa-duzeni.py belge.odt [--yalniz-dogrula]
#  Cikis kodu: 0 kurallar saglandi, 1 saglanmadi ya da islenemedi.
#  Yalniz standart kitaplik kullanir. Yuk: tek dosya, bellek ici islem.
# =====================================================================
import re
import sys
import zipfile
import shutil
import tempfile
import os
import xml.etree.ElementTree as ET

EN_KUCUK, EN_BUYUK, BASLIK = 10.0, 18.0, 18.0
KENAR = "1.5cm"
DIK_KARAKTER = 85          # 18 cm metin genisligi, 10 punto es aralikli yazi
YATAY_KARAKTER = 126       # 26,7 cm metin genisligi
KOD_EN_COK_SATIR = 50      # bundan uzun blok bir sayfaya sigmaz, bolunmesine izin verilir
TABLO_EN_COK_SATIR = 38    # tahmini satir sayisi bundan azsa tablo bolunmez

# Stil adina gore yazi boyutu (punto). Burada olmayan stil sinirlara cekilir.
BOYUT = {
    "Title": 18, "Subtitle": 14, "Heading": 14,
    "Heading_20_1": 16, "Heading_20_2": 14, "Heading_20_3": 13,
    "Heading_20_4": 12, "Heading_20_5": 11, "Heading_20_6": 11,
    "Standard": 11, "Text_20_body": 11, "First_20_paragraph": 11,
    "Preformatted_20_Text": 10, "Source_Text": 10, "Source_20_Text": 10,
    "Table_20_Contents": 10, "Table_20_Heading": 10,
    "Footnote": 10, "Caption": 10, "Horizontal_20_Line": 10,
    "Quotations": 11, "Author": 11, "Date": 11,
}
VARSAYILAN_BOYUT = 11
KOD_STILLERI = ("Preformatted_20_Text", "PKod")   # pandoc ve dahili uretici

NS = {}


def ad_alanlarini_kaydet(xml_metni):
    for on_ek, uri in re.findall(r'xmlns:([A-Za-z0-9_]+)="([^"]+)"', xml_metni):
        NS[on_ek] = uri
        ET.register_namespace(on_ek, uri)


def q(ad):
    on_ek, yerel = ad.split(":")
    return "{%s}%s" % (NS[on_ek], yerel)


def punto(deger):
    """'12pt' gibi bir degeri sayiya cevirir; yuzde ya da bilinmeyen icin None."""
    m = re.fullmatch(r"([0-9.]+)pt", deger or "")
    return float(m.group(1)) if m else None


def metin_ozellikleri(stil):
    oz = stil.find(q("style:text-properties"))
    if oz is None:
        oz = ET.SubElement(stil, q("style:text-properties"))
    return oz


def paragraf_ozellikleri(stil):
    oz = stil.find(q("style:paragraph-properties"))
    if oz is None:
        oz = ET.Element(q("style:paragraph-properties"))
        stil.insert(0, oz)
    return oz


def boyut_yaz(stil, pt):
    oz = metin_ozellikleri(stil)
    for a in ("fo:font-size", "style:font-size-asian", "style:font-size-complex"):
        oz.set(q(a), "%gpt" % pt)


def boyutlari_duzelt(kok):
    """Bir XML agacindaki tum stillerde yazi boyutunu kurala cek."""
    for stil in kok.iter():
        if stil.tag not in (q("style:style"), q("style:default-style")):
            continue
        ad = stil.get(q("style:name"), "")
        if ad in BOYUT:
            boyut_yaz(stil, BOYUT[ad])
            continue
        oz = stil.find(q("style:text-properties"))
        if oz is None:
            continue
        mevcut = oz.get(q("fo:font-size"))
        asya = oz.get(q("style:font-size-asian"))
        if mevcut is None and asya is None:
            continue
        pt = punto(mevcut or asya)
        if pt is None:                       # yuzde: acik degere cevir
            pt = VARSAYILAN_BOYUT
        pt = min(max(pt, EN_KUCUK), EN_BUYUK)
        if stil.tag == q("style:default-style"):
            pt = VARSAYILAN_BOYUT
        boyut_yaz(stil, pt)


def stil_bul(kap, ad, aile):
    for stil in kap.findall(q("style:style")):
        if stil.get(q("style:name")) == ad and stil.get(q("style:family")) == aile:
            return stil
    return None


def stil_ekle(kap, ad, aile, ust=None):
    stil = stil_bul(kap, ad, aile)
    if stil is None:
        stil = ET.SubElement(kap, q("style:style"))
        stil.set(q("style:name"), ad)
        stil.set(q("style:family"), aile)
    if ust:
        stil.set(q("style:parent-style-name"), ust)
    return stil


def stilleri_isle(styles_xml):
    ad_alanlarini_kaydet(styles_xml)
    kok = ET.fromstring(styles_xml)
    genel = kok.find(q("office:styles"))
    # Tanimli olmayan temel stiller eklenir (pandoc bunlari adiyla kullanir).
    for ad, ust in (("Title", "Heading"), ("Text_20_body", "Standard"),
                    ("First_20_paragraph", "Text_20_body"),
                    ("Table_20_Contents", "Standard"),
                    ("Table_20_Heading", "Table_20_Contents"),
                    ("Preformatted_20_Text", "Standard"), ("Heading", "Standard")):
        if stil_bul(genel, ad, "paragraph") is None:
            stil_ekle(genel, ad, "paragraph", ust)
    baslik = stil_bul(genel, "Title", "paragraph")
    metin_ozellikleri(baslik).set(q("fo:font-weight"), "bold")
    paragraf_ozellikleri(baslik).set(q("fo:text-align"), "center")
    metin_ozellikleri(stil_bul(genel, "Table_20_Heading", "paragraph")).set(q("fo:font-weight"), "bold")
    boyutlari_duzelt(kok)

    # Sayfa duzenleri: dik sayfanin kenar boslugu ve yatay ana sayfa.
    oto = kok.find(q("office:automatic-styles"))
    ana = kok.find(q("office:master-styles"))
    dik_ad = None
    for mp in ana.findall(q("style:master-page")):
        if mp.get(q("style:name")) == "Standard":
            dik_ad = mp.get(q("style:page-layout-name"))
    dik = None
    for pl in oto.findall(q("style:page-layout")):
        if pl.get(q("style:name")) == dik_ad:
            dik = pl
    if dik is None:
        raise SystemExit("HATA: Standard ana sayfasinin duzeni bulunamadi")
    oz = dik.find(q("style:page-layout-properties"))
    for k in ("top", "bottom", "left", "right"):
        oz.set(q("fo:margin-" + k), KENAR)
    for pl in oto.findall(q("style:page-layout")):
        if pl.get(q("style:name")) == "YatayDuzen":
            oto.remove(pl)
    yatay = ET.fromstring(ET.tostring(dik))
    yatay.set(q("style:name"), "YatayDuzen")
    yoz = yatay.find(q("style:page-layout-properties"))
    yoz.set(q("fo:page-width"), oz.get(q("fo:page-height")))
    yoz.set(q("fo:page-height"), oz.get(q("fo:page-width")))
    yoz.set(q("style:print-orientation"), "landscape")
    oto.append(yatay)                         # dik duzen dosyada once kalir
    for mp in ana.findall(q("style:master-page")):
        if mp.get(q("style:name")) == "Yatay":
            ana.remove(mp)
    ymp = ET.SubElement(ana, q("style:master-page"))
    ymp.set(q("style:name"), "Yatay")
    ymp.set(q("style:page-layout-name"), "YatayDuzen")
    return kok


def duz_metin(el):
    """Bir paragrafin gorunen metni (text:s bosluklari acilmis)."""
    parca = [el.text or ""]
    for c in el:
        if c.tag == q("text:s"):
            parca.append(" " * int(c.get(q("text:c"), "1")))
        elif c.tag == q("text:tab"):
            parca.append("    ")
        elif c.tag == q("text:line-break"):
            parca.append("\n")
        else:
            parca.append(duz_metin(c))
        parca.append(c.tail or "")
    return "".join(parca)


def diyagram_mi(satirlar):
    return any(re.search("[─-╿▲-◄]", s) for s in satirlar)


def icerigi_isle(content_xml):
    ad_alanlarini_kaydet(content_xml)
    kok = ET.fromstring(content_xml)
    oto = kok.find(q("office:automatic-styles"))
    govde = kok.find(q("office:body")).find(q("office:text"))
    boyutlari_duzelt(kok)

    ust_stil = {}
    for stil in oto.findall(q("style:style")):
        ust_stil[stil.get(q("style:name"))] = stil.get(q("style:parent-style-name"), "")

    def kod_mu(el):
        if el.tag != q("text:p"):
            return False
        ad = el.get(q("text:style-name"), "")
        return ad in KOD_STILLERI or ust_stil.get(ad) in KOD_STILLERI

    def kod_tabani(el):
        ad = el.get(q("text:style-name"), "")
        return ad if ad in KOD_STILLERI else ust_stil.get(ad)

    def birlikte_stili(taban):
        ad = "KodBirlikte_" + taban
        st = stil_ekle(oto, ad, "paragraph", taban)
        paragraf_ozellikleri(st).set(q("fo:keep-with-next"), "always")
        ust_stil[ad] = taban
        return ad

    # Yeni otomatik stiller
    s = stil_ekle(oto, "DikeDon", "paragraph", "Standard")
    s.set(q("style:master-page-name"), "Standard")
    paragraf_ozellikleri(s).set(q("fo:margin-top"), "0cm")
    paragraf_ozellikleri(s).set(q("fo:margin-bottom"), "0cm")
    boyut_yaz(s, EN_KUCUK)
    s = stil_ekle(oto, "SatirBolunmez", "table-row")
    soz = s.find(q("style:table-row-properties"))
    if soz is None:
        soz = ET.SubElement(s, q("style:table-row-properties"))
    soz.set(q("fo:keep-together"), "always")

    # Tablo hucrelerine ince cerceve ve ic bosluk (cercevesiz tablo zor okunur).
    for stil in oto.findall(q("style:style")):
        if stil.get(q("style:family")) == "table-cell":
            hoz = stil.find(q("style:table-cell-properties"))
            if hoz is None:
                hoz = ET.SubElement(stil, q("style:table-cell-properties"))
            hoz.set(q("fo:border"), "0.5pt solid #808080")
            hoz.set(q("fo:padding"), "0.05cm")

    # Belge basligi iki kez gorunmesin: Title ile ayni metni tasiyan ilk
    # birinci duzey baslik kaldirilir (pandoc basligi hem ust veri hem govdeden alir).
    baslik = None
    for el in govde:
        if el.tag == q("text:p") and el.get(q("text:style-name")) == "Title":
            baslik = duz_metin(el).strip()
            break
    if baslik:
        for el in list(govde):
            if el.tag == q("text:h") and el.get(q("text:outline-level")) == "1":
                if duz_metin(el).strip() == baslik:
                    govde.remove(el)
                break

    sayac = {"kod": 0, "yatay": 0, "tablo_bolunmez": 0, "tablo": 0, "genis": 0}

    def kap_isle(kap, ust_duzey):
        cocuklar = list(kap)
        i = 0
        while i < len(cocuklar):
            el = cocuklar[i]
            if kod_mu(el):
                j = i
                while j < len(cocuklar) and kod_mu(cocuklar[j]):
                    j += 1
                blok = cocuklar[i:j]
                satirlar = [duz_metin(p) for p in blok]
                en = max(len(x) for x in satirlar)
                sayac["kod"] += 1
                yatay = ust_duzey and diyagram_mi(satirlar) and DIK_KARAKTER < en <= YATAY_KARAKTER
                if en > (YATAY_KARAKTER if diyagram_mi(satirlar) else 10 ** 6):
                    sayac["genis"] += 1
                if len(blok) <= KOD_EN_COK_SATIR:
                    for p in blok[:-1]:
                        p.set(q("text:style-name"), birlikte_stili(kod_tabani(p)))
                if yatay:
                    sayac["yatay"] += 1
                    onceki = cocuklar[i - 1] if i > 0 else None
                    if onceki is not None and onceki.tag == q("text:h"):
                        ad = "YatayBaslik_" + onceki.get(q("text:style-name"), "Heading")
                        hs = stil_ekle(oto, ad, "paragraph", onceki.get(q("text:style-name"), "Heading"))
                        hs.set(q("style:master-page-name"), "Yatay")
                        onceki.set(q("text:style-name"), ad)
                    else:
                        ad = "KodYatayBas_" + kod_tabani(blok[0])
                        ys = stil_ekle(oto, ad, "paragraph", kod_tabani(blok[0]))
                        ys.set(q("style:master-page-name"), "Yatay")
                        paragraf_ozellikleri(ys).set(q("fo:keep-with-next"), "always")
                        blok[0].set(q("text:style-name"), ad)
                    don = ET.Element(q("text:p"))
                    don.set(q("text:style-name"), "DikeDon")
                    kap.insert(list(kap).index(blok[-1]) + 1, don)
                    cocuklar = list(kap)
                    j += 1
                i = j
                continue
            if el.tag == q("table:table"):
                sayac["tablo"] += 1
                # Sutun genisligi icerige gore: uzun komut tasiyan sutun genis olur.
                sutunlar = el.findall(q("table:table-column"))
                agirlik = [8] * len(sutunlar)
                for satir in el.iter(q("table:table-row")):
                    for k, hucre in enumerate(satir.findall(q("table:table-cell"))):
                        if k < len(agirlik):
                            uz = max([len(duz_metin(p)) for p in hucre.iter(q("text:p"))] or [0])
                            agirlik[k] = max(agirlik[k], min(uz, 60))
                tstil = stil_bul(oto, el.get(q("table:style-name"), ""), "table")
                if tstil is not None:
                    tp = tstil.find(q("style:table-properties"))
                    if tp is None:
                        tp = ET.SubElement(tstil, q("style:table-properties"))
                    tp.set(q("table:align"), "margins")
                    tp.set(q("style:width"), "18cm")
                if len(sutunlar) > 1 and len(sutunlar) == len(agirlik):
                    for k, sut in enumerate(sutunlar):
                        ad = "SutunGen%d_%d" % (sayac["tablo"], k)
                        ss = stil_ekle(oto, ad, "table-column")
                        soz2 = ss.find(q("style:table-column-properties"))
                        if soz2 is None:
                            soz2 = ET.SubElement(ss, q("style:table-column-properties"))
                        soz2.set(q("style:rel-column-width"), "%d*" % (agirlik[k] * 100))
                        sut.set(q("table:style-name"), ad)
                        sut.attrib.pop(q("table:number-columns-repeated"), None)
                satir_sayisi = 0
                sutun = max(1, len(el.findall(q("table:table-column"))))
                genislik = max(8, DIK_KARAKTER // sutun - 2)
                for satir in el.iter(q("table:table-row")):
                    satir.set(q("table:style-name"), "SatirBolunmez")
                    enb = 1
                    for hucre in satir.findall(q("table:table-cell")):
                        uz = sum(len(duz_metin(p)) for p in hucre.iter(q("text:p")))
                        enb = max(enb, -(-uz // genislik))
                    satir_sayisi += enb
                if satir_sayisi <= TABLO_EN_COK_SATIR:
                    eski = stil_bul(oto, el.get(q("table:style-name"), ""), "table")
                    if eski is not None:
                        # Stil baska tablolarla ortak olabilir: bu tabloya ozel kopya
                        ts = ET.fromstring(ET.tostring(eski))
                        ts.set(q("style:name"), "TabloBolunmez%d" % sayac["tablo"])
                        oto.append(ts)
                        el.set(q("table:style-name"), "TabloBolunmez%d" % sayac["tablo"])
                        toz = ts.find(q("style:table-properties"))
                        if toz is None:
                            toz = ET.SubElement(ts, q("style:table-properties"))
                        toz.set(q("style:may-break-between-rows"), "false")
                        sayac["tablo_bolunmez"] += 1
            elif el.tag in (q("text:list"), q("text:list-item"), q("text:section")):
                kap_isle(el, False)
            i += 1

    kap_isle(govde, True)
    return kok, sayac


def dogrula(stiller, icerik):
    """Yazi boyutu kuralini denetler; aykiriliklarin listesini dondurur."""
    hata = []
    for kok, dosya in ((stiller, "styles.xml"), (icerik, "content.xml")):
        for stil in kok.iter():
            if stil.tag not in (q("style:style"), q("style:default-style")):
                continue
            oz = stil.find(q("style:text-properties"))
            if oz is None:
                continue
            for a in ("fo:font-size", "style:font-size-asian", "style:font-size-complex"):
                d = oz.get(q(a))
                if d is None:
                    continue
                pt = punto(d)
                ad = stil.get(q("style:name"), "(varsayilan)")
                if pt is None or pt < EN_KUCUK or pt > EN_BUYUK:
                    hata.append("%s: %s %s=%s" % (dosya, ad, a, d))
                if ad == "Title" and pt != BASLIK:
                    hata.append("%s: Title %s (18pt olmali)" % (dosya, d))
    return hata


def xml_yaz(kok):
    return b'<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(kok, encoding="utf-8")


def main():
    if len(sys.argv) < 2:
        print(__doc__ or "kullanim: odt-sayfa-duzeni.py belge.odt [--yalniz-dogrula]")
        return 1
    yol = sys.argv[1]
    yalniz = "--yalniz-dogrula" in sys.argv[2:]
    with zipfile.ZipFile(yol) as z:
        adlar = z.infolist()
        veri = {i.filename: z.read(i.filename) for i in adlar}
    styles = veri["styles.xml"].decode("utf-8")
    content = veri["content.xml"].decode("utf-8")
    if yalniz:
        ad_alanlarini_kaydet(styles)
        ad_alanlarini_kaydet(content)
        hata = dogrula(ET.fromstring(styles), ET.fromstring(content))
        for h in hata:
            print("  AYKIRI", h)
        return 1 if hata else 0
    skok = stilleri_isle(styles)
    ikok, sayac = icerigi_isle(content)
    hata = dogrula(skok, ikok)
    if hata:
        for h in hata:
            print("  AYKIRI", h)
        return 1
    veri["styles.xml"] = xml_yaz(skok)
    veri["content.xml"] = xml_yaz(ikok)
    gecici = tempfile.NamedTemporaryFile(delete=False, suffix=".odt", dir=os.path.dirname(os.path.abspath(yol)))
    gecici.close()
    with zipfile.ZipFile(gecici.name, "w") as z:
        # mimetype ilk ve sikistirilmamis olmali (ODF kurali)
        z.writestr(zipfile.ZipInfo("mimetype"), veri["mimetype"], zipfile.ZIP_STORED)
        for i in adlar:
            if i.filename == "mimetype":
                continue
            z.writestr(i.filename, veri[i.filename], zipfile.ZIP_DEFLATED)
    shutil.move(gecici.name, yol)
    print("bicim: kod blogu %(kod)d, yatay sayfa %(yatay)d, tablo %(tablo)d (bolunmez %(tablo_bolunmez)d), sigmayan %(genis)d" % sayac)
    return 0


if __name__ == "__main__":
    sys.exit(main())
