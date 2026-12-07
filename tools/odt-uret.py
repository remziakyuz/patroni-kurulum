#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Linux Destek Ekibi, Remzi AKYUZ
"""Markdown → ODT/A4 üretici — YALNIZ Python standart kitaplığı.

NEDEN: ODT üretimi için pandoc/LibreOffice kullanmak, playbook'u ortama
bağımlı kılıyordu. pandoc RHEL 9 temel depolarında YOKTUR (EPEL) ve AWX
yürütme ortamı (EE) imajlarında da bulunmaz. ODT bir ZIP + XML olduğundan
belge, stdlib ile üretilebilir: böylece komut satırı ve AWX AYNI çıktıyı
verir, minimal RHEL 9'da ek paket gerekmez.

Sayfa boyutu (A4) referans belgenin styles.xml'inden gelir; içerik
content.xml olarak burada üretilir.

Kullanım:
    tools/odt-uret.py <girdi.md> <cikti.odt> [--referans templates/referans-a4.odt]

Desteklenen Markdown alt kümesi (rapor şablonlarının kullandığı kadarı):
    % Başlık / % altbaşlık / % tarih     (pandoc başlık bloğu)
    #, ##, ### başlıklar
    | boru | tablolar |                  (ikinci satır ayraç)
    ``` kod blokları ```
    > alıntı
    - madde  /  1. madde
    **kalın**, *eğik*, `kod`
"""
import html
import os
import re
import sys
import zipfile

NS = (
    'xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
    'xmlns:style="urn:oasis:names:tc:opendocument:xmlns:style:1.0" '
    'xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0" '
    'xmlns:table="urn:oasis:names:tc:opendocument:xmlns:table:1.0" '
    'xmlns:fo="urn:oasis:names:tc:opendocument:xmlns:xsl-fo-compatible:1.0"'
)

# Otomatik stiller: referans belgenin adlandırılmış stillerine (Standard,
# Heading, Text_20_body) bağlanır; böylece sayfa/metin temeli korunur.
STILLER = """
 <style:style style:name="PBaslik" style:family="paragraph" style:parent-style-name="Standard">
  <style:paragraph-properties fo:margin-top="0cm" fo:margin-bottom="0.2cm" fo:text-align="center"/>
  <style:text-properties fo:font-size="18pt" fo:font-weight="bold"/></style:style>
 <style:style style:name="PAltBaslik" style:family="paragraph" style:parent-style-name="Standard">
  <style:paragraph-properties fo:margin-bottom="0.15cm" fo:text-align="center"/>
  <style:text-properties fo:font-size="11pt" fo:font-style="italic"/></style:style>
 <style:style style:name="PH1" style:family="paragraph" style:parent-style-name="Heading">
  <style:paragraph-properties fo:margin-top="0.5cm" fo:margin-bottom="0.2cm" fo:keep-with-next="always"/>
  <style:text-properties fo:font-size="16pt" fo:font-weight="bold"/></style:style>
 <style:style style:name="PH2" style:family="paragraph" style:parent-style-name="Heading">
  <style:paragraph-properties fo:margin-top="0.4cm" fo:margin-bottom="0.15cm" fo:keep-with-next="always"/>
  <style:text-properties fo:font-size="14pt" fo:font-weight="bold"/></style:style>
 <style:style style:name="PH3" style:family="paragraph" style:parent-style-name="Heading">
  <style:paragraph-properties fo:margin-top="0.3cm" fo:margin-bottom="0.1cm" fo:keep-with-next="always"/>
  <style:text-properties fo:font-size="13pt" fo:font-weight="bold"/></style:style>
 <style:style style:name="PGovde" style:family="paragraph" style:parent-style-name="Text_20_body">
  <style:paragraph-properties fo:margin-bottom="0.15cm"/></style:style>
 <style:style style:name="PListe" style:family="paragraph" style:parent-style-name="Text_20_body">
  <style:paragraph-properties fo:margin-left="0.6cm" fo:margin-bottom="0.05cm"/></style:style>
 <style:style style:name="PAlinti" style:family="paragraph" style:parent-style-name="Text_20_body">
  <style:paragraph-properties fo:margin-left="0.6cm" fo:margin-bottom="0.1cm"
   fo:border-left="0.06cm solid #808080" fo:padding-left="0.25cm"/>
  <style:text-properties fo:font-style="italic"/></style:style>
 <style:style style:name="PKod" style:family="paragraph" style:parent-style-name="Standard">
  <style:paragraph-properties fo:margin-bottom="0cm" fo:background-color="#f2f2f2"
   fo:padding="0.05cm" fo:border="0.002cm solid #d0d0d0"/>
  <style:text-properties style:font-name="Courier New" fo:font-size="10pt"/></style:style>
 <style:style style:name="PHucre" style:family="paragraph" style:parent-style-name="Standard">
  <style:text-properties fo:font-size="10pt"/></style:style>
 <style:style style:name="PHucreBas" style:family="paragraph" style:parent-style-name="Standard">
  <style:text-properties fo:font-size="10pt" fo:font-weight="bold"/></style:style>
 <style:style style:name="TKalin" style:family="text">
  <style:text-properties fo:font-weight="bold"/></style:style>
 <style:style style:name="TEgik" style:family="text">
  <style:text-properties fo:font-style="italic"/></style:style>
 <style:style style:name="TKod" style:family="text">
  <style:text-properties style:font-name="Courier New" fo:font-size="10pt"/></style:style>
 <style:style style:name="Tablo" style:family="table">
  <style:table-properties style:width="17cm" table:align="margins"/></style:style>
 <style:style style:name="TabloSutun" style:family="table-column">
  <style:table-column-properties style:use-optimal-column-width="true"/></style:style>
 <style:style style:name="HucreBas" style:family="table-cell">
  <style:table-cell-properties fo:background-color="#e8e8e8" fo:padding="0.1cm"
   fo:border="0.002cm solid #808080"/></style:style>
 <style:style style:name="Hucre" style:family="table-cell">
  <style:table-cell-properties fo:padding="0.1cm" fo:border="0.002cm solid #808080"/></style:style>
"""


def satir_ici(metin: str) -> str:
    """**kalın**, *eğik*, `kod` → ODT span'leri (XML kaçışı yapılır)."""
    parcalar = re.split(r"(\*\*[^*]+\*\*|`[^`]+`|(?<!\*)\*[^*]+\*(?!\*))", metin)
    cikti = []
    for p in parcalar:
        if not p:
            continue
        if p.startswith("**") and p.endswith("**"):
            cikti.append(f'<text:span text:style-name="TKalin">{html.escape(p[2:-2])}</text:span>')
        elif p.startswith("`") and p.endswith("`"):
            cikti.append(f'<text:span text:style-name="TKod">{html.escape(p[1:-1])}</text:span>')
        elif p.startswith("*") and p.endswith("*"):
            cikti.append(f'<text:span text:style-name="TEgik">{html.escape(p[1:-1])}</text:span>')
        else:
            cikti.append(html.escape(p))
    return "".join(cikti)


def p(stil: str, metin: str) -> str:
    return f'<text:p text:style-name="{stil}">{metin}</text:p>'


def tablo_uret(satirlar, sayac):
    """Boru tablosu → ODT tablosu (ilk satır başlık)."""
    def hucreler(s):
        return [h.strip() for h in s.strip().strip("|").split("|")]

    basliklar = hucreler(satirlar[0])
    govde = [hucreler(s) for s in satirlar[2:]]
    sutun = len(basliklar)
    x = [f'<table:table table:name="T{sayac}" table:style-name="Tablo">',
         f'<table:table-column table:style-name="TabloSutun" '
         f'table:number-columns-repeated="{sutun}"/>',
         '<table:table-header-rows><table:table-row>']
    for b in basliklar:
        x.append('<table:table-cell table:style-name="HucreBas" office:value-type="string">'
                 + p("PHucreBas", satir_ici(b)) + "</table:table-cell>")
    x.append("</table:table-row></table:table-header-rows>")
    for satir in govde:
        satir = (satir + [""] * sutun)[:sutun]
        x.append("<table:table-row>")
        for h in satir:
            x.append('<table:table-cell table:style-name="Hucre" office:value-type="string">'
                     + p("PHucre", satir_ici(h)) + "</table:table-cell>")
        x.append("</table:table-row>")
    x.append("</table:table>")
    return "".join(x)


def markdown_cevir(metin: str) -> str:
    satirlar = metin.split("\n")
    govde, i, tablo_sayac = [], 0, 0
    # Başlık bloğu (% ile başlayan ilk satırlar)
    basliklar = []
    while i < len(satirlar) and satirlar[i].startswith("% "):
        basliklar.append(satirlar[i][2:].strip())
        i += 1
    for n, b in enumerate(basliklar):
        govde.append(p("PBaslik" if n == 0 else "PAltBaslik", satir_ici(b)))

    while i < len(satirlar):
        s = satirlar[i]
        d = s.strip()
        if not d:
            i += 1
            continue
        if d.startswith("```"):                                  # kod bloğu
            i += 1
            while i < len(satirlar) and not satirlar[i].strip().startswith("```"):
                govde.append(p("PKod", html.escape(satirlar[i]) or "<text:s/>"))
                i += 1
            i += 1
            continue
        if d.startswith("|") and i + 1 < len(satirlar) and \
                re.match(r"^\s*\|[\s:|-]+\|\s*$", satirlar[i + 1]):
            blok = []
            while i < len(satirlar) and satirlar[i].strip().startswith("|"):
                blok.append(satirlar[i])
                i += 1
            tablo_sayac += 1
            govde.append(tablo_uret(blok, tablo_sayac))
            continue
        if re.match(r"^#{1,6}\s", d):                            # başlık
            seviye = len(d) - len(d.lstrip("#"))
            govde.append(p(f"PH{min(seviye, 3)}", satir_ici(d.lstrip('#').strip())))
            i += 1
            continue
        if d.startswith(">"):                                    # alıntı
            govde.append(p("PAlinti", satir_ici(d.lstrip('>').strip())))
            i += 1
            continue
        if re.match(r"^([-*]|\d+\.)\s+", d):                      # madde
            govde.append(p("PListe", "• " + satir_ici(re.sub(r"^([-*]|\d+\.)\s+", "", d))))
            i += 1
            continue
        if re.match(r"^-{3,}$", d):                               # yatay çizgi
            i += 1
            continue
        govde.append(p("PGovde", satir_ici(d)))                   # düz paragraf
        i += 1
    return "".join(govde)


def uret(md_yolu: str, odt_yolu: str, referans: str) -> None:
    metin = open(md_yolu, encoding="utf-8").read()
    icerik = ('<?xml version="1.0" encoding="UTF-8"?>\n'
              f'<office:document-content {NS} office:version="1.2">'
              f"<office:automatic-styles>{STILLER}</office:automatic-styles>"
              f"<office:body><office:text>{markdown_cevir(metin)}"
              "</office:text></office:body></office:document-content>")
    ref = zipfile.ZipFile(referans)
    # mimetype ZIP'in İLK girdisi ve SIKIŞTIRILMAMIŞ olmalıdır (ODF kuralı).
    with zipfile.ZipFile(odt_yolu, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(zipfile.ZipInfo("mimetype"),
                   "application/vnd.oasis.opendocument.text",
                   compress_type=zipfile.ZIP_STORED)
        for ad in ("styles.xml", "meta.xml", "settings.xml", "META-INF/manifest.xml"):
            if ad in ref.namelist():
                z.writestr(ad, ref.read(ad))
        z.writestr("content.xml", icerik)


if __name__ == "__main__":
    if len(sys.argv) < 3:
        print(__doc__)
        sys.exit(2)
    kok = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    ref_yolu = os.path.join(kok, "templates", "referans-a4.odt")
    if "--referans" in sys.argv:
        ref_yolu = sys.argv[sys.argv.index("--referans") + 1]
    uret(sys.argv[1], sys.argv[2], ref_yolu)
    print(f"{sys.argv[2]} uretildi")
