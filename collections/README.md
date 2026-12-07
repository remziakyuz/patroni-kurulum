# Vendored Ansible collections / Depoyla gelen Ansible koleksiyonları

These collections are third-party works, copied unmodified from Ansible Galaxy
so that the project runs without Internet access to Galaxy. `ansible.cfg`
points `collections_path` here. Only the upstream `tests/` directories were
left out to keep the repository small (therefore `ansible-galaxy collection
verify` reports those files as missing).

Bu koleksiyonlar üçüncü taraf çalışmalardır; projenin Galaxy'ye İnternet
erişimi olmadan çalışabilmesi için Ansible Galaxy'den değiştirilmeden
kopyalanmıştır. `ansible.cfg` içindeki `collections_path` burayı gösterir.
Depoyu küçük tutmak için yalnız üst kaynağın `tests/` dizinleri alınmamıştır
(bu nedenle `ansible-galaxy collection verify` bu dosyaları eksik gösterir).

| Collection | Version | Licence | Source |
|---|---|---|---|
| `community.general` | 11.4.10 | GPL-3.0-or-later (some files BSD-2-Clause, MIT, PSF-2.0; see its `LICENSES/`) | <https://github.com/ansible-collections/community.general> |
| `ansible.posix` | 1.6.2 | GPL-3.0-or-later | <https://github.com/ansible-collections/ansible.posix> |
| `community.crypto` | 2.26.9 | GPL-3.0-or-later (some files Apache-2.0, BSD-2-Clause, BSD-3-Clause, PSF-2.0; see its `LICENSES/`) | <https://github.com/ansible-collections/community.crypto> |

Each collection keeps its own `COPYING` / `LICENSES/` files and copyright
notices. Copyright belongs to the respective authors, not to this project.

Refresh / yenileme (requires Galaxy access / Galaxy erişimi gerekir):

```bash
ansible-galaxy collection install -r requirements.yml -p ./collections --force
```
