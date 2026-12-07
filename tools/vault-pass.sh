#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Linux Destek Ekibi, Remzi AKYUZ
# =====================================================================
#  vault-pass.sh — Ansible Vault parola sağlayıcısı (ansible.cfg çağırır)
#
#  Yerel çalıştırma : depo kökündeki .vault_pass dosyasını okur (gitignore'lu).
#  AWX / EE         : .vault_pass checkout'ta YOKTUR — betik sahte bir değer
#                     basar ki ansible açılışta "file not found" ile düşmesin;
#                     gerçek parola job template'e bağlı Vault credential'dan
#                     (CLI --vault-id) gelir. Ansible 'default' kimliğindeki
#                     tüm parolaları sırayla dener — sahte değer zararsızdır.
#                     (vault.yml bu yüzden SATIR-İÇİ vault'tur: envanter
#                     senkronu şifre çözmeden ciphertext'i taşır.)
# =====================================================================
d="$(cd "$(dirname "$0")/.." && pwd)"
if [ -f "$d/.vault_pass" ]; then
  cat "$d/.vault_pass"
else
  echo "awx-ee-vault-credential-kullanilir"
fi
exit 0
