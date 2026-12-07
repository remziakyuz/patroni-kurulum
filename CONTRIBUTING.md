# Contributing / Katkı

## English

Contributions are welcome: bug reports, fixes, documentation and translations.

- **Issues:** describe the environment (OS release, `ansible-core` version,
  component versions from `/etc/patroni-kurulum/stack.json`), the playbook and
  tags you ran, and the relevant output. Remove host names, addresses and
  secrets from anything you paste.
- **Security problems** are reported privately; see [SECURITY.md](SECURITY.md).
- **Pull requests:** one topic per request, against `main`.
  - Run the quality gate first: `tools/kalite-kapisi.sh` (syntax check,
    `ansible-lint`, trap check, secret scan, document freshness).
  - Enable the commit hook once: `git config core.hooksPath .githooks`.
  - Never commit `.vault_pass`, a `vault.yml` with plain-text values, keys,
    certificates, real host names or real addresses.
  - New collection, measurement or diagnostic steps must state what load they
    put on the target (CPU, I/O, memory, locks). If the load is not known, the
    step ships **disabled by default** and the documentation says "impact
    unknown" - never "harmless".
  - Code identifiers, task names and comments are Turkish; keep that
    convention inside the code. Documentation changes go into both
    `docs/tr/` and `docs/en/`, then regenerate the ODT copies with
    `tools/belge-odt-uret.sh`.
- **Licence:** by contributing you agree that your contribution is licensed
  under GPL-3.0-or-later, like the rest of the project.

## Türkçe

Katkılar memnuniyetle karşılanır: hata bildirimi, düzeltme, belge ve çeviri.

- **Kayıtlar (issue):** ortamı (işletim sistemi sürümü, `ansible-core` sürümü,
  `/etc/patroni-kurulum/stack.json` içindeki bileşen sürümleri), çalıştırdığınız
  playbook ve etiketleri, ilgili çıktıyı yazın. Yapıştırdığınız her şeyden
  sunucu adlarını, adresleri ve sırları çıkarın.
- **Güvenlik sorunları** özel olarak bildirilir; bkz. [SECURITY.md](SECURITY.md).
- **Değişiklik istekleri (pull request):** istek başına tek konu, `main` dalına.
  - Önce kalite kapısını çalıştırın: `tools/kalite-kapisi.sh` (sözdizimi,
    `ansible-lint`, tuzak denetimi, sır taraması, belge tazeliği).
  - Commit kancasını bir kez etkinleştirin: `git config core.hooksPath .githooks`.
  - `.vault_pass`, düz metin değer içeren `vault.yml`, anahtar, sertifika,
    gerçek sunucu adı ya da gerçek adres asla depoya işlenmez.
  - Yeni toplama, ölçüm ya da tanı adımları hedef sistemde ürettiği yükü (CPU,
    G/Ç, bellek, kilit) belirtmelidir. Yük bilinmiyorsa adım **varsayılan
    olarak kapalı** gelir ve belgede "etkisi bilinmiyor" yazılır - asla
    "zararsız" denmez.
  - Kod içi adlar, görev adları ve yorumlar Türkçedir; kod içinde bu düzeni
    koruyun. Belge değişiklikleri hem `docs/tr/` hem `docs/en/` altında
    yapılır, ardından ODT kopyaları `tools/belge-odt-uret.sh` ile yenilenir.
- **Lisans:** katkıda bulunarak, katkınızın projenin geri kalanı gibi
  GPL-3.0-or-later ile lisanslanmasını kabul etmiş olursunuz.
