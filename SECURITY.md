# Security Policy / Güvenlik Politikası

## English

**Reporting a vulnerability.** Please do not open a public issue for a security
problem. Send the details to **destek@akyuz.tech** (subject: `patroni-kurulum
security`). Include the affected file or role, the version or commit, and how
the problem can be reproduced. Do not include real passwords, keys or
production host details. We aim to acknowledge a report within a few working
days; this is a best-effort commitment, not a guarantee.

**Supported versions.** Only the latest release on `main` receives fixes.

**What this repository must never contain.** Vault passwords, plain-text
secrets, private keys, certificates of real environments, real host names or
addresses. The example inventory uses `example.com` and example addresses, and
`inventory/group_vars/all/vault.yml.example` holds placeholders only. If you
find anything that looks like a real secret, report it as above.

**Using the project safely.**
- Create your own vault password and encrypt every value; pre-flight detects
  the template placeholders and stops in production mode
  (`kurulum_ortami: uretim`).
- Keep `.vault_pass` and your `vault.yml` out of public repositories.
- The example `ansible.cfg` disables SSH host key checking for lab
  convenience; enable it for production (pre-flight reports it).
- Read "Operations that load or interrupt a running system" in the README
  before running drills or measurement playbooks.

## Türkçe

**Açık bildirimi.** Güvenlik sorunu için lütfen herkese açık kayıt (issue)
açmayın. Ayrıntıları **destek@akyuz.tech** adresine gönderin (konu:
`patroni-kurulum güvenlik`). Etkilenen dosya ya da rolü, sürümü ya da commit'i
ve sorunun nasıl yeniden üretileceğini yazın. Gerçek parola, anahtar ya da
üretim sunucusu bilgisi eklemeyin. Bildirimi birkaç iş günü içinde
yanıtlamayı hedefleriz; bu bir iyi niyet taahhüdüdür, garanti değildir.

**Desteklenen sürümler.** Yalnız `main` dalındaki son sürüm düzeltme alır.

**Bu depoda asla bulunmaması gerekenler.** Vault parolaları, düz metin sırlar,
özel anahtarlar, gerçek ortam sertifikaları, gerçek sunucu adları ya da
adresleri. Örnek envanter `example.com` ve örnek adresler kullanır;
`inventory/group_vars/all/vault.yml.example` yalnız yer tutucu içerir. Gerçek
sır gibi görünen bir şey bulursanız yukarıdaki yolla bildirin.

**Projeyi güvenli kullanma.**
- Kendi vault parolanızı oluşturun ve her değeri şifreleyin; ön denetim şablon
  yer tutucularını tanır ve üretim kipinde (`kurulum_ortami: uretim`) durur.
- `.vault_pass` ve kendi `vault.yml` dosyanızı herkese açık depolara koymayın.
- Örnek `ansible.cfg`, lab kolaylığı için SSH host anahtarı doğrulamasını
  kapatır; üretimde açın (ön denetim bunu raporlar).
- Tatbikat ve ölçüm playbook'larını çalıştırmadan önce README'deki "Çalışan
  sisteme yük bindiren ya da kesinti üreten işlemler" bölümünü okuyun.
