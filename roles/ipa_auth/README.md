# ipa_auth - FreeIPA/IdM tabanlı kimlik doğrulama (PAM/SSSD)

Çalışan bir **Patroni + PgBouncer** kümesinde uygulama servis hesaplarını ve
insan kullanıcıları **merkezi olarak FreeIPA/IdM'den** doğrular. Parolalar
yalnızca IPA'da tutulur; düğümlerde saklanmaz.

> **Ana kuruluma dahil değildir.** Ayrı playbook (`playbooks/09-ipa-auth.yml`)
> ile, sistem kurulup **test edildikten sonra** elle devreye alınır. Başka aktif
> Patroni kümelerinde de bağımsız kullanılabilir.

## Kimlik doğrulama akışı (hibrit LDAP+PAM)

> PgBouncer HBA `pam` desteklemediğinden (laboratuvar bulgusu) hop-1
> HBA `ldap` (FreeIPA LDAP, StartTLS) olarak değiştirildi; hop-2 pg_hba `pam`.

```
İstemci ─(parola)→ PgBouncer  [auth_type=hba → pam → SSSD → IdM]   (hop 1)
                       │ transaction pooling: backend bağlantısı seyrek açılır
                       ▼
                  PostgreSQL  [pg_hba: pam → SSSD → IdM]            (hop 2)
```

- **Parola hiçbir düğümde saklanmaz** - yalnızca IdM'de. Her iki hop SSSD
  önbellekli (idm01 kısa kesintide auth sürer).
- **superuser (postgres)** ve **replicator** DAİMA yerel scram kalır - rol o
  satırlara dokunmaz (küme kendini kurtarması IPA'ya bağımlı olmaz).
- pg_hba'da yalnızca **`+ipa_login`** umbrella grubuna üye roller `pam`'e düşer;
  yerel roller scram catch-all'a düşer.

## Rol / yetki modeli

| IPA kimliği | PG rolü | Yetki (PG18 predefined) |
|---|---|---|
| `svc_app_ro` | LOGIN | `pg_read_all_data` |
| `svc_app_report` | LOGIN | `pg_read_all_data` |
| `svc_app_rw` | LOGIN | `pg_read_all_data`, `pg_write_all_data` |
| `pg_dba` (grup, 2 DBA) | NOLOGIN | `pg_read_all_data`, `pg_write_all_data`, `pg_monitor` |
| `pg_appteam` (grup, 5 kişi) | NOLOGIN | `pg_read_all_data` |

Tüm LOGIN rolleri `ipa_login` umbrella grubunun üyesidir. İsimler **IPA
hesap/grup adlarıyla birebir** eşleşmelidir; devreye alırken gerçek adları
`ipa_auth_service_accounts` / `ipa_auth_human_users` ile verin.

> Rol **attribütleri** (CREATEDB/CREATEROLE) grup üyeliğiyle MİRAS edilmez;
> bunları gerekli kişilere `ipa_auth_human_users[].options` ile tanımlayın.

## Ön koşullar

- Düğümler IPA'ya kayıtlı (`ipa-client-install`) ve `sssd` aktif - rol bunu
  **doğrular**, kayıt yapmaz.
- PostgreSQL `--with-pam` derlenmiş (PGDG RPM'i öyle), `/etc/pam.d` yazılabilir.
- PgBouncer `libpam` linkli (1.7+), iki ini: `pgbouncer.ini` + `pgbouncer-ro.ini`.
- **Saat senkronu** (chrony) - SSSD/Kerberos için zorunlu (bkz. `common` rolü).
- **Üretim:** en az bir IPA replikası (idm02) - auth SPOF'u önler.

## Kullanım

```bash
# Devreye alma (gerçek IPA adlarını master vars veya -e ile verin)
ansible-playbook playbooks/09-ipa-auth.yml -e ipa_auth_enabled=true

# Yalnız bir taraf
ansible-playbook playbooks/09-ipa-auth.yml -e ipa_auth_enabled=true --tags ipa_pg
ansible-playbook playbooks/09-ipa-auth.yml -e ipa_auth_enabled=true --tags ipa_pgb
```

## En önemli değişkenler

Tam liste `defaults/main.yml`. Öne çıkanlar:

| Değişken | Varsayılan | Açıklama |
|---|---|---|
| `ipa_auth_enabled` | `false` | Ana anahtar (false ise hemen durur, hiçbir değişiklik yapılmaz) |
| `ipa_auth_realm` | `domain_suffix` büyük harf (ör. `EXAMPLE.COM`) | Beklenen IPA realm'i (kayıt doğrulaması); LDAP base DN buradan türetilir |
| `ipa_auth_pg_source_cidrs` | public ağ | IPA bağlantılarının geldiği kaynak ağ(lar) |
| `ipa_auth_service_accounts` | 3 örnek | Uygulama servis hesapları (LOGIN) |
| `ipa_auth_group_roles` | pg_dba, pg_appteam | İnsan yetki grupları (NOLOGIN) |
| `ipa_auth_human_users` | `[]` | İnsan LOGIN rolleri ({name, group, options?}) |
| `ipa_auth_pgbouncer_local_users` | `[postgres]` | IPA DIŞI (scram) kalan konsol kullanıcıları |

## İşletim notları

- **PgBouncer:** `pgbouncer.ini` pgbouncer rolünün şablonuyla üretilir;
  `ipa_auth_enabled: true` ve HBA dosyası varken şablon `auth_type=hba`
  yazar. `02-haproxy.yml` tekrar koşulduğunda ayar geri dönmez. PgBouncer
  HBA'sında IPA kullanıcıları `ldap` ile doğrulanır (PgBouncer HBA `pam`
  metodunu desteklemez); PgBouncer'dan PostgreSQL'e geçen adımda pg_hba `pam` geçerlidir.
- **pg_hba kalıcılığı:** Patroni `pg_hba.conf` dosyasını `postgresql.pg_hba`
  listesinden yeniden üretir. Bu projede pam kuralı `patroni.yml.j2`
  şablonundadır (`ipa_auth_pg_hba_via_patroni: true`, varsayılan): önce
  `vars.yml` içinde `ipa_auth_enabled: true` yapılıp `01-patroni.yml`
  koşulur, sonra `09`. `09` kuralın varlığını yalnız doğrular.
- **SELinux:** AVC görülürse (`ausearch -m avc -ts recent`), devreye alma
  test penceresinde inceleyin.
- **İdempotency:** 2. koşu `changed=0` (blockinfile/ini_file marker'lı;
  provizyon SQL'i NOTICE tabanlı değişiklik tespiti yapar).

## Geri alma (rollback)

1. `vars.yml` içinde `ipa_auth_enabled: false` yapın.
2. `02-haproxy.yml --tags pgbouncer` koşun (PgBouncer `auth_type=scram-sha-256`
   değerine döner; servis yeniden yüklenir).
3. `01-patroni.yml --tags patroni` koşun (pam kuralı `postgresql.pg_hba`
   listesinden çıkar; Patroni yeniden yüklenir). Patroni dışı kümede
   (`ipa_auth_pg_hba_via_patroni: false`) pg_hba.conf'taki
   `# BEGIN/END ANSIBLE MANAGED ipa_auth` bloğunu silip
   `SELECT pg_reload_conf();` çalıştırın.

> **UYARI:** Geri alma IPA kullanıcılarının girişini keser; servis yeniden
> yüklemelerinin çalışan bağlantılara etkisi ölçülmedi. Bakım penceresinde yapın.

4. İsteğe bağlı: IPA rollerini `DROP ROLE` ile kaldırın (geri alınamaz; yerel
   roller etkilenmez).

## Diğer kümeler (bağımsız kullanım)

Envanteri hedef kümeye çevirin; farklıysa `-e` ile override edin:
`ipa_auth_pg_hba_file`, `ipa_auth_pgbouncer_inis`, `ipa_auth_pg_group`,
`ipa_auth_pgb_group`, `ipa_auth_realm`, `ipa_auth_pg_source_cidrs`.
Hedef kümede pg_hba'yı **Patroni dinamik config** yönetiyorsa (bootstrap değil),
blok reload'da ezilebilir; bu durumda kuralları
 `patronictl edit-config` ile
`postgresql.pg_hba` altına taşıyın.
