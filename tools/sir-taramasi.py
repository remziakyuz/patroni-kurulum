#!/usr/bin/python3.12
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Linux Destek Ekibi, Remzi AKYUZ
"""Sır taraması — vault'taki GÜNCEL sırlar depoda ya da git geçmişinde açıkta mı?

Kalıcı önlem: `.vault_pass` gibi sır dosyaları ya da parolalar git
geçmişine girebilir, güncel parolalar listelerde ve belgelerde düz metin
kalabilir. Diğer denetim katmanları bunu yakalamaz, çünkü dosyaların
İÇERİĞİNE değil ADINA ya da biçimine bakar.

Üç denetim:
  1. ADLAR   : git'in izlediği dosyalarda sır dosyası adı (.vault_pass,
               *.pass, *.key, erisim-bilgileri/) → bulgu
  2. İÇERİK  : vault çözülür (bellekte), her değer izlenen dosyalarda aranır
  3. GEÇMİŞ  : (--gecmis) aynı değerler `git log --all -p` akışında aranır.
               Karşılaştırma GÜNCEL değerlerle yapılır: sırlar döndürülünce
               geçmişteki eski değerler bu denetimi artık düşürmez.
               UYARIDIR, çıkış kodunu etkilemez: giderilmesi (parola
               rotasyonu) veritabanı ekibinin sorumluluğundadır — kurulum
               ekibi tavsiye eder. --gecmis-hata ile hata sayılır.

Değerler HİÇBİR ZAMAN basılmaz ve komut satırına verilmez (ps'te görünmez);
yalnız dosya:satır / commit ve değişken adı basılır.

İÇERİK git İNDEKSİNDEN okunur (çalışma ağacından değil): pre-commit'te
commit'e girecek olan taranır; stage'lenip çalışma kopyasından silinen
sır kaçmaz.

Bilinen sınır: geçmiş taramasında ikili dosyaların (ODT) diff'i yoktur;
yalnız ODT'de kalmış eski bir sır geçmişte görülmez (güncel ağaçta görülür).

Kullanım:  tools/sir-taramasi.py [--gecmis] [--gecmis-hata]
Çıkış kodu: 0 temiz · 1 bulgu · vault çözülemezse içerik/geçmiş atlanır (0)
"""
import io
import os
import re
import subprocess
import sys
import zipfile

KOK = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VAULT_DOSYASI = os.path.join(KOK, "inventory/group_vars/all/vault.yml")
SIR_ADI = re.compile(r"(^|/)\.vault_pass$|\.pass$|\.key$|(^|/)erisim-bilgileri/")
EN_KISA = 6  # daha kısa değerler rastgele eşleşme üretir


def git(*args, **kw):
    return subprocess.run(["git", "-C", KOK, *args], capture_output=True,
                          check=True, **kw).stdout


def vault_degerleri():
    """{değişken_adı: [aranacak parçalar]} — çözülemezse None."""
    try:
        from ansible.parsing.vault import VaultLib, VaultSecret
        from ansible.parsing.yaml.loader import AnsibleLoader
    except ImportError:
        return None
    try:
        parola = subprocess.run([os.path.join(KOK, "tools/vault-pass.sh")],
                                capture_output=True, check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return None
    if not os.path.isfile(VAULT_DOSYASI):
        return None
    from ansible.errors import AnsibleError
    try:
        vault = VaultLib([("default", VaultSecret(parola))])
        loader = AnsibleLoader(open(VAULT_DOSYASI, encoding="utf-8").read(),
                               vault_secrets=vault.secrets)
        veri = loader.get_single_data() or {}
    except AnsibleError:  # yanlış parola (EE'deki sahte değer) → atla
        return None
    # Başka her hata (ör. ansible-core API değişikliği) SESSİZCE atlanmaz:
    # yakalanmaz, taramayı düşürür — koruma fark edilmeden kapanmasın.
    sonuc = {".vault_pass": [parola.decode()]}
    for ad, deger in veri.items():
        if not hasattr(deger, "_ciphertext"):
            continue  # düz metin alan (ör. tls_ca_crt — açık sertifika)
        try:
            metin = str(deger)
        except AnsibleError:  # yanlış parola: çözme str() anında yapılır
            return None
        # Çok satırlı değer (PEM anahtar): her uzun satır ayrı aranır.
        parcalar = [s.strip() for s in metin.splitlines()
                    if len(s.strip()) >= 40 and "-----" not in s] \
            if "\n" in metin.strip() else [metin]
        parcalar = [p for p in parcalar if len(p) >= EN_KISA]
        if parcalar:
            sonuc[ad] = parcalar
    return sonuc


def _metin_coz(yol, veri):
    """Metin ya da ODF/OOXML belgesinin XML içeriği; ikiliyse None.

    .odt/.docx zip'tir: düz okumada ikili görünür ve atlanırdı; oysa
    belgeler .md kaynaklarından üretildiği için aynı sırları taşır."""
    if yol.endswith((".odt", ".ods", ".docx", ".xlsx")):
        try:
            with zipfile.ZipFile(io.BytesIO(veri)) as z:
                return "\n".join(z.read(a).decode("utf-8", "ignore")
                                 for a in z.namelist() if a.endswith(".xml"))
        except zipfile.BadZipFile:
            return None
    try:
        return veri.decode("utf-8")
    except UnicodeDecodeError:
        return None


def _indeks_dosyalari():
    """(yol, içerik) — git indeksindeki (stage'lenmiş) hâl, tek süreçte."""
    girdiler = []
    for satir in git("ls-files", "-s", "-z").decode().split("\0"):
        if satir:
            bilgi, yol = satir.split("\t", 1)
            kip, sha = bilgi.split()[:2]
            if kip != "160000":  # alt modül değil
                girdiler.append((yol, sha))
    toplu = subprocess.Popen(["git", "-C", KOK, "cat-file", "--batch"],
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    toplu.stdin.write("".join(sha + "\n" for _, sha in girdiler).encode())
    toplu.stdin.close()
    for yol, _sha in girdiler:
        baslik = toplu.stdout.readline().split()
        boy = int(baslik[2])
        veri = toplu.stdout.read(boy)
        toplu.stdout.read(1)  # satır sonu
        yield yol, veri
    toplu.wait()


def ad_denetimi():
    bulgu = 0
    for yol in git("ls-files", "-z").decode().split("\0"):
        if yol and SIR_ADI.search(yol):
            print(f"  ADLAR   {yol}: sır dosyası git'te izleniyor")
            bulgu += 1
    return bulgu


def icerik_denetimi(degerler):
    bulgu = 0
    vault_rel = os.path.relpath(VAULT_DOSYASI, KOK)
    for yol, veri in _indeks_dosyalari():
        if yol == vault_rel:
            continue
        metin = _metin_coz(yol, veri)
        if metin is None:
            continue  # ikili dosya
        for ad, parcalar in degerler.items():
            for p in parcalar:
                i = metin.find(p)
                if i >= 0:
                    satir = metin.count("\n", 0, i) + 1
                    print(f"  İÇERİK  {yol}:{satir}: {ad} değeri düz metin")
                    bulgu += 1
                    break
    return bulgu


def gecmis_denetimi(degerler):
    """Tek geçişte tüm geçmiş. git log yeniden eskiye akar: her eşleşmede
    üzerine yazılır → sonuçta değerin göründüğü EN ESKİ commit kalır."""
    bulunan = {}
    commit = "?"
    akis = subprocess.Popen(["git", "-C", KOK, "log", "--all", "-p",
                             "--format=commit %h %ad", "--date=short"],
                            stdout=subprocess.PIPE)
    for ham in akis.stdout:
        satir = ham.decode("utf-8", "ignore")
        if satir.startswith("commit "):
            commit = satir[7:].strip()
            continue
        if not satir.startswith("+"):
            continue  # yalnız EKLENEN satırlar
        for ad, parcalar in degerler.items():
            if any(p in satir for p in parcalar):
                bulunan[ad] = commit
    akis.wait()
    for ad, c in sorted(bulunan.items()):
        print(f"  GEÇMİŞ  {ad}: güncel değer geçmişte (en eski: {c})")
    return len(bulunan)


def main(argv):
    toplam = ad_denetimi()
    degerler = vault_degerleri()
    if degerler is None:
        print("  vault çözülemedi (parola yok/sahte) — içerik ve geçmiş atlandı")
    else:
        toplam += icerik_denetimi(degerler)
        if "--gecmis" in argv or "--gecmis-hata" in argv:
            gecmis = gecmis_denetimi(degerler)
            if gecmis and "--gecmis-hata" not in argv:
                print(f"  UYARI: {gecmis} güncel sır git geçmişinde — sırları döndürün "
                      "(rotasyon); geçmişteki değerler ancak o zaman geçersiz olur")
            else:
                toplam += gecmis
    print(f"sır taraması: {toplam} bulgu")
    if toplam:
        print("  Kalıcı çözüm: değeri depodan çıkarın (vault/yer tutucu).")
    return 1 if toplam else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
