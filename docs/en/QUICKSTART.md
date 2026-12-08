# QUICKSTART - patroni-kurulum

**English** | [Türkçe](../tr/QUICKSTART.md)

**Version:** v2.6.0 (2026-12-08) | **Support:** destek@akyuz.tech

One-page operator quick start guide. All commands are run from the
`patroni-kurulum/` directory. The playbooks are **idempotent**: running them
again on an installed system is safe - if nothing changed, no service is
restarted and no reboot happens. No system change is applied to the controller
(localhost).

> Prerequisite: `ansible-core` and `python3` are installed on the control node;
> the target servers are powered on, the OS is installed and the disks are
> mounted (prebuilt mode). `sshpass` is needed only if password-based SSH is
> going to be used (the example inventory is key based).
>
> Package repositories: the project was tested with RHEL 9 and Satellite. On AlmaLinux 9, Rocky Linux 9
> or Oracle Linux 9 enable the required repositories before installing; the repository list and the
> commands are in the "Tested environment and package repositories" section of `README.md`.

---

## 1. Edit the inventory

`inventory/infra.yml` - the **single inventory**, combining the patroni + haproxy groups.
Ansible uses this file by default (`ansible.cfg: inventory = inventory/infra.yml`).

Fields to edit:
- `patroni` group: for each node `ansible_host`, `ansible_user`, `ansible_ssh_private_key_file`, `node_name`, `node_public_ip`, `node_cluster_ip`
- `haproxy` group: for each node `ansible_host`, `ansible_user`, `ansible_ssh_private_key_file`, `keepalived_state` (MASTER/BACKUP), `keepalived_priority`
- SSH access in the example inventory is **key based** (`ansible_ssh_private_key_file`);
  there is no `ansible_password` in the inventory (with `kurulum_ortami: uretim`
  preflight stops on a plain-text `ansible_password` in the inventory).
- `backup` group (**OPTIONAL** - the backup mode switch): if it is defined, the
  whole architecture is installed with pgBackRest backup (PITR); **for an
  installation without backup, comment out/delete this group**. The backup server
  must be powered on - if it is off, 00-preflight stops the installation before it starts.
- `node_name` must be exactly identical to `nodes[].name` in `inventory/group_vars/all/vars.yml` (etcd initial-cluster).

## 2. Edit the variables

`inventory/group_vars/all/vars.yml` (all settings are in this file):
- `kurulum_ortami` (installation environment): `lab` (the value in the example
  inventory) or `uretim` (production) - with `uretim`, preflight stops on template passwords and on laboratory conveniences
- `vm_arch`: `x86_64` or `aarch64`
- `nodes`: name/IP/MAC triplet (consistent with the inventory)
- `networks`: public and cluster subnet/gateway
- `postgres_version`: 18 (default; installed from the PGDG repository)
- `haproxy_vip`, `keepalived_vrid`: the VIP and a VRID that is unique on the network
- ports (haproxy_*_port, pgbouncer_*_port) and PgBouncer pool settings
- `ntp_servers` (at least 3, IP) + `ntp_minsources` (2) - the chrony role writes them to all nodes
- `dns_servers` + `dns_search` + `resolver_dogrulama_adi` (resolver verification name) - the resolver role writes them to the NM connection of the public NIC
- The optional integrations are **off** in the example inventory: `ipa_auth_enabled: false`;
  the central syslog / PCP / Grafana addresses (`izleme_syslog_sunucu`,
  `izleme_pmlogger_kaynaklari`, `izleme_pmproxy_kaynaklari`, `izleme_grafana_sunucu`)
  are empty. If you are going to use them, enter your own addresses.

## 3. Set the vault passwords

Secrets are kept in the `inventory/group_vars/all/vault.yml` file. This file is
not in the repository; it is created by copying `vault.yml.example`, and each
value is encrypted with `ansible-vault encrypt_string` (inline vault, AES256).
The vault password is read automatically from the `.vault_pass` file in the
repository root (ignored by git) via `tools/vault-pass.sh`
(the `vault_password_file` setting in `ansible.cfg`):

```bash
cp inventory/group_vars/all/vault.yml.example inventory/group_vars/all/vault.yml
echo 'StrongVaultPassword' > .vault_pass && chmod 0400 .vault_pass
# For each variable: paste the output in place of the corresponding value in vault.yml
ansible-vault encrypt_string 'RealPassword' --name '<variable_name>'
```

**Internal certificate root (ONE-TIME).** TLS is enabled by default. If the CA
is not in the vault, every run (especially on AWX, because the container is
ephemeral) generates a new CA and the certificates do not match each other:

```bash
grep -q vault_tls_ca_key inventory/group_vars/all/vault.yml || \
  ansible-playbook playbooks/15-pki-kalici.yml     # writes the CA into vault.yml
# commit vault.yml only to YOUR OWN PRIVATE repository (never a public one), and only with encrypted values:
git add inventory/group_vars/all/vault.yml && git commit -m "PKI: iç CA kalıcı"
```

## 4. Collections and connectivity check

The required Ansible collections ship inside the repository under
`collections/` (`ansible.cfg: collections_path = ./collections`); nothing is
installed from Galaxy and no separate installation step is needed.

```bash
# NO collection installation is needed (collections/ ships with the repository).
# sshpass: only if you are going to use password-based SSH (the example inventory is key based):
#   dnf install -y sshpass
ls collections/ansible_collections     # ansible/ and community/ must be listed
```

Verify connectivity:

```bash
ansible all -m ping
```

## 4b. Operating system update (automatic)

```bash
ansible-playbook playbooks/00b-kurulum-guncelleme.yml
# All packages are updated; the servers are rebooted if necessary (there is no cluster yet).
# Does nothing on a running/installed cluster; use playbooks/19-kontrollu-yama.yml there
```

> **WARNING:** `playbooks/00b-kurulum-guncelleme.yml` - updates all packages and
> reboots the servers if necessary. `playbooks/19-kontrollu-yama.yml` -
> patches/restarts the nodes of a running cluster one after another; its impact
> was not measured in this document. Do not run on a live system without approval.

## 5. Install Patroni

```bash
ansible-playbook playbooks/01-patroni.yml
# Verification: reports/patroni-kurulum-*.html
```

## 6. Install HAProxy / Keepalived / PgBouncer

```bash
ansible-playbook playbooks/02-haproxy.yml
# Verification: reports/haproxy-kurulum-*.html
```

## 6b. Install backup (OPTIONAL - if the `backup` group is defined in the inventory)

> **WARNING:** `playbooks/08-backup.yml` - applies a sequential rolling restart
> to the PostgreSQL nodes while enabling archiving, and takes the first FULL
> backup (IO load for the duration of the backup; impact not measured). Do not
> run on a live system without approval.

```bash
ansible-playbook playbooks/08-backup.yml
# Repo host + archiving (sequential rolling restart) + stanza + FIRST FULL backup.
# In an installation without backup this step is skipped (if there is no backup group the plays pass empty).
# Temporary disable: -e backup_enabled=false (also disables archiving on an existing cluster)
# OPTION 3 - a SECOND copy to a central pgBackRest server (hybrid):
#   repo2 variables are in vars.yml SECTION G (BÖLÜM G); configuration package for
#   the central server: --tags repo2 -e pgbackrest_repo2_enabled=true
#   (details: yedekleme-pgbackrest-plani.md section 9b)
# Verification (on the repo host): sudo -u pgbackrest pgbackrest --stanza=pg-cluster info
# PITR runbook: yedekleme-pgbackrest-plani.md
```

## 7. Apply security hardening (serial reboot only on the FIRST run)

> **WARNING:** `playbooks/03-security.yml` - on the first hardening it reboots
> the nodes one after another; on later runs it applies a rolling restart to
> services whose drop-in changed. Its impact on a running cluster was not
> measured. Do not run on a live system without approval.

```bash
ansible-playbook playbooks/03-security.yml
# On the first hardening the nodes are rebooted ONE AFTER ANOTHER (boot verification).
# On LATER runs there is NO reboot (sec_reboot_policy: auto): if nothing changed
# nothing is done; services whose drop-in changed get a rolling restart.
# If a reboot on every run is wanted: -e sec_reboot_policy=always
# Slow hardware: -e sec_reboot_timeout=600 -e sec_reboot_stabilize=60
# Output: reports/security-report-*.html
```

## 8. PCP performance monitoring (optional but recommended)

```bash
ansible-playbook playbooks/04-pcp-setup.yml
```

Default: application-based monitoring - hotproc (only processes exceeding the
threshold are archived; ADMIN-HANDBOOK section 12.4) + bcc netproc (per-process
TCP/UDP; section 12.5). For full-process logging: `-e pcp_proc_logging=full`.

## 8.5 Disk calibration (MANDATORY on physical environments)

> **WARNING:** `playbooks/11-disk-kalibrasyon.yml` (especially `-e disk_kalib_full=true`)
> - puts a heavy IO load on the disk in order to measure the storage; it can
> slow down a running database, impact not measured. Do not run on a live
> system without approval.

```bash
# MEASURES the storage and suggests parameters for vars.yml (random_page_cost,
# effective_io_concurrency, fsync/commit ceiling, write cache detection):
ansible-playbook playbooks/11-disk-kalibrasyon.yml -e disk_kalib_full=true
# Report: reports/disk-kalibrasyon-<host>-<date>.txt
# Applying: update vars.yml, then run playbooks/10-dcs-guncelle.yml
```

## 9. Performance test (pgbench)

> **WARNING:** `playbooks/05-db-test.yml` (`pgbench`) - puts real CPU/IO/WAL
> load on the cluster; it can slow down applications on the same cluster,
> impact not measured. Do not run on a live system without approval.

```bash
ansible-playbook playbooks/05-db-test.yml \
  -e db_test_scale=200 -e db_test_duration=120
# Output: reports/db-test-*.html
```

## 10. Get the health report

```bash
ansible-playbook playbooks/06-health-report.yml
# Output: reports/infra-health-*.html  and  .txt
```

The reports are also copied to `/var/log/patroni-kurulum/` on the **first
patroni node** of the cluster (in AWX/EE runs this is the persistent copy).

## 10b. As-built package manifest + outage measurement

```bash
ansible-playbook playbooks/13-stack-manifest.yml
# Output: reports/stack-*.json + /etc/patroni-kurulum/stack.json on every node
#         Any deviation from the declared series (pkg_version_pins) is listed.

# Failover/switchover outage duration measurement (maintenance window - shakes the cluster)
ansible-playbook playbooks/14-kesinti-olcumu.yml -e kesinti_onay=EVET
```

> **WARNING:** `playbooks/13-stack-manifest.yml` - also updates the
> end-of-installation AIDE baseline: it runs `aide --update` on every node (at
> the lowest CPU/IO priority: `nice -n 19 ionice -c3`); it reads the whole file
> tree watched by AIDE and produces disk read load. Impact not measured. Do not
> run on a live system without approval.

> **WARNING:** `playbooks/14-kesinti-olcumu.yml` - deliberately triggers a
> failover/switchover; the leader changes and connections are dropped (short
> write outage). Maintenance window only; do not run on a live system without
> approval.

## 10c. End-of-installation documents (ODT/A4)

The HTML reports are for on-screen review; for sharing and printing an ODT is
generated (from the same data; the HTML/TXT reports are kept):

```bash
ansible-playbook playbooks/16-teslim-belgeleri.yml
# Output: reports/odt/kurulum-sonu-raporu-*.odt (summary report)  and
#         reports/odt/teslim-raporu-*.odt (signable acceptance form)
#         (.md copies with the same names also stay under reports/odt/; the ODTs are
#         also copied to the first patroni node; the page size is verified to be A4)

# Organisation/environment information comes from the teslim_* variables in vars.yml.
# If it is to be passed one-off, a MULTI-WORD value is given as JSON:
ansible-playbook playbooks/16-teslim-belgeleri.yml \
  -e '{"teslim_kurum":"ABC Kurumu","teslim_ortam":"Üretim"}'
```

## 11. FreeIPA authentication (opt-in - AFTER the system has been tested)

> **WARNING:** `playbooks/01-patroni.yml` (with `ipa_auth_enabled: true`) - on a
> running cluster it regenerates `patroni.yml` and reloads Patroni
> (`pg_hba.conf` is rewritten); `playbooks/09-ipa-auth.yml` - switches PgBouncer
> to `auth_type=hba` and reloads/restarts it. The impact on open connections
> was not measured. Do not run on a live system without approval.

```bash
# PREREQUISITE 1 - the nodes must be enrolled in IPA (the role does NOT enrol):
#   If the servers were reinstalled, clean up the old host records on idm01 and
#   re-enrol on every node:
#     ipa host-del <fqdn>          (on idm01, if an old record exists)
#     ipa-client-install --domain=example.com --realm=EXAMPLE.COM -p admin
# PREREQUISITE 2 - IPA admin identity (for object provisioning):
#   add ipa_auth_admin_password to the vault OR run 'kinit admin'
#   on the first patroni node.

# vars.yml SECTION H (BÖLÜM H): ipa_auth_enabled: true (off in the example inventory; turn it on) +
# the human user list. Then run 01 for the pg_hba IPA (pam) rule, followed by 09:
ansible-playbook playbooks/01-patroni.yml     # patroni.yml is refreshed, Patroni reload
ansible-playbook playbooks/09-ipa-auth.yml
# IPA accounts/groups are created AUTOMATICALLY; the passwords are written under
# ~/.patroni-erisim/ (outside the repo - if the file exists the passwords do NOT change on a re-run).

# Quick verification:
#   psql -h <VIP> -p 6432 -U svc_app_rw -d postgres   # PgBouncer authenticates through LDAP with PAM
#   psql -h <VIP> -p 5432 -U dba1 -d postgres          # direct PG PAM
# Details: ipa-auth-el-kitabi.md
```

## 12. User management (day-2)

```bash
# New DBA/application user - IPA + PG in a single command:
ansible-playbook playbooks/12-kullanici-yonetimi.yml \
  -e kullanici_islem=ekle -e kullanici_ad=dba2 -e kullanici_grup=ipa_dba
# kapat / ac / sil (disable / enable / delete; sil: -e kullanici_onay=EVET is
# mandatory; removes the user from the whole architecture, objects are
# reassigned to postgres). Passwords:
# ~/.patroni-erisim/ (outside the repo, persistent - reports/ gets cleaned)
```

---

## Full installation with a single command

```bash
ansible-playbook playbooks/patroni-infra-kur.yml
```

> **WARNING:** `playbooks/patroni-infra-kur.yml` - runs all the steps below,
> including the OS update (+reboot), the serial reboot of the first security
> hardening and the `pgbench` load test (`05`). Its impact on a running cluster
> was not measured. Do not run on a live system without approval.

### How long the installation takes

A full installation takes **about 65-75 minutes**. The long duration is normal: during the
installation the operating system is updated, the servers are rebooted twice and some steps run for
minutes without printing anything. Do not interrupt the run; follow the progress on the `TASK [...]`
lines on the screen.

The durations below were measured on 2026-12-08 in two separate from-scratch installations (66 and
74 minutes in total). Environment: 3 database servers, 2 load balancers and 1 backup server; each a
virtual server with 4 CPU cores and 16 GB of memory; including the update from RHEL 9.8 to 9.9;
packages from a local Satellite.

| Stage | What it does | Measured duration |
|---|---|---|
| `00` | preflight checks | 2-3 min |
| `00b` | operating system update and reboot | 15-17 min |
| `01` | etcd, PostgreSQL and Patroni | 6 min |
| `02` | HAProxy, Keepalived and PgBouncer | 5-6 min |
| `08` | pgBackRest and the first full backup | 2-3 min |
| `10` | DCS consistency check | less than 1 min |
| `03` | security hardening and the serial reboot of the servers | 14-17 min |
| `04` | PCP monitoring | 9-12 min |
| `05` | `pgbench` database test | 4 min |
| `06` | health report | 4 min |
| `07`, `13`, `16` | aliases, package inventory, handover documents | 4 min |
| | **Total** | **66-74 min** |

The duration may differ in your environment. The items that vary most: the number of pending
operating system updates (`00b`), the speed of access to the package repository and the disk speed.
If the servers are already up to date, stage `00b` is shorter. A later update with
`19-kontrollu-yama.yml` took 9 minutes in the same environment, with one security patch and a reboot
on every server.

Order: `00` preflight, `00b` OS update (+reboot), `01`, `02`, `08`, `10`, `03`
(including AIDE), `04`, `05`, `06`, `07`, `13` (as-built + AIDE baseline) and finally `16`
(end-of-installation report + acceptance form, md + ODT/A4). In the operator checklist
each step is run with `tools/operator-kontrol.sh <step> calistir`.

After the backup step, the master flow automatically runs `10-dcs-guncelle.yml`
as a **DRY-RUN**: on a from-scratch installation the expected output is
**"Değişiklik yok"** ("No change"; proof of installation consistency). If a
difference appears a table is printed - applying it is the operator's decision
(`-e dcs_apply=true`).

**Day-2 parameter change:** `bootstrap.dcs` is written to the DCS only at the
FIRST bootstrap; later `vars.yml`/auto_tune changes reach the running cluster
through `10-dcs-guncelle.yml`:

```bash
ansible-playbook playbooks/10-dcs-guncelle.yml                    # DRY-RUN (difference table)
ansible-playbook playbooks/10-dcs-guncelle.yml -e dcs_apply=true  # apply (+ safe rolling restart)
```

> **WARNING:** `playbooks/10-dcs-guncelle.yml -e dcs_apply=true` - applies the
> parameters to the running cluster; for parameters that require a restart it
> applies a rolling restart to the nodes (connections are dropped; impact not
> measured). Do not run on a live system without approval. The DRY-RUN (no
> parameter) makes no change.

Details: `DBA-HANDBOOK.md` section 2.4 and `ADMIN-HANDBOOK.md`.

Run a specific step:

```bash
ansible-playbook playbooks/patroni-infra-kur.yml --tags haproxy
ansible-playbook playbooks/patroni-infra-kur.yml --tags patroni,haproxy
```

## Quick verification

```bash
# Cluster status (on a patroni node)
ssh root@10.10.0.44 'patronictl -c /etc/patroni/patroni.yml list'

# VIP write test
psql -h 10.10.0.43 -p 6432 -U postgres -c 'select pg_is_in_recovery();'
# Expected result: f (false, meaning Primary)

# VIP read test
psql -h 10.10.0.43 -p 6433 -U postgres -c 'select pg_is_in_recovery();'
# Expected result: t (true, meaning Replica)

# HAProxy stats panel (https, because TLS is enabled by default; user: admin)
curl -sk -u 'admin:<vault_haproxy_stats_pass>' https://10.10.0.43:7000/ -o /dev/null -w '%{http_code}\n'

# etcd health (certificate flags are ready on the node - the alias envs do the same)
ssh root@10.10.0.44 'etcdctl \
  --endpoints=https://10.20.0.54:2379,https://10.20.0.55:2379,https://10.20.0.56:2379 \
  --cacert=/etc/etcd/tls/ca.crt --cert=/etc/etcd/tls/server.crt --key=/etc/etcd/tls/server.key \
  endpoint health'
# if infra_ssl_tls: disable: the scheme is http, the certificate flags are unnecessary

# Verify the PG 18 features
psql -h 10.10.0.43 -p 6432 -U postgres \
  -c "SHOW io_method; SHOW wal_compression; SHOW huge_pages;"
```

---

## Post-installation checklist

```
[ ] pt-list: 1 Leader (running) and 2 Replica (streaming), same TL, Lag=0
[ ] etcd-health: 3/3 healthy
[ ] ha-backends: pg_primary UP and pg_replicas UP
[ ] kl-vip: VIP active (10.10.0.43)
[ ] pb-pools: cl_waiting = 0
[ ] SHOW io_method: io_uring
[ ] SHOW wal_compression: lz4
[ ] HugePages_Free greater than 0 (grep HugePages /proc/meminfo)
[ ] Security report (reports/security-report-*.html): 0 AVC
[ ] Health report (reports/infra-health-*.html): all green
[ ] Update the vault passwords with production values
[ ] Disable SSH password auth (PasswordAuthentication no)
[ ] Verify TLS (ENABLED by default - infra_ssl_tls: enable)
[ ] If a corporate CA is required: tls_cert_source: provided
[ ] As-built manifest (reports/stack-*.json): no series deviation
[ ] Persistent reports on the first patroni node: /var/log/patroni-kurulum/
[ ] MGLRU disabled: cat /sys/kernel/mm/lru_gen/enabled prints 0x0000
[ ] PSI enabled: cat /proc/pressure/memory must produce output
[ ] No rc.local warning: journalctl -t systemd-rc-local-generator prints nothing

```

---

> **Note (audit log directory):** because pgaudit is enabled by default, the
> audit logs are written to a separate directory (`pg_log_dir`, default
> `/var/lib/pgsql/log-audit`). For installations intended for production, mount
> this path on a separate LV BEFORE the installation and set
> `pg_log_require_separate_mount: true` (so that a log flood does not take
> down PGDATA).

---

## Common Errors

| Error | Cause | Solution |
|------|-------|-------|
| `node_name is defined` assert | `node_name` missing in the inventory | Add it to every host in `infra.yml` |
| `Connection refused` port 5432 | The VM did not start or Patroni is not running | `systemctl start patroni` |
| `etcd cluster not healthy` | Problem on the cluster network (10.20.0.x) | `ping -I <cluster_NIC> 10.20.0.55` |
| `HAProxy 503 Backend` | Patroni has not elected a leader yet | Wait, checking with `pt-list` |
| `rc: 137` (OOM kill) | Per-user MemoryMax too low (root is exempt) | `user_slice_user_memory_max: "2G"` + increase the total |
| `io_uring not supported` | Kernel < 5.1 or SELinux | `pg_io_method: "worker"` |
| `huge_pages does not start` | nr_hugepages insufficient | `pg_huge_pages: "try"` or run pg_tune |
| `sshpass not found` | Password-based SSH was chosen and sshpass is not installed | Use key-based SSH or `dnf install -y sshpass` |

<!-- takma-ad-eki: bu bolumu tools/belge-takma-ad-eki.py uretir, elle duzenlemeyin -->

## Appendix: Aliases used in this document

The aliases are defined in interactive sessions on the nodes; they do not work inside scripts or in
the `ssh node command` form. The table shows the command each alias used in this document runs. Some
aliases are defined differently per node type (on a load balancer the same job is done over `ssh` or
REST); the table gives the definition on a database node, and for aliases that exist only on a load
balancer the definition there. Values inside `<...>` are filled in from the inventory at
installation; variables such as `$_PSQL` and `$_PA_SSH` are defined in the alias file. For the full
list run `infra-help` on a node.

| Alias | Group | Command it runs |
|--------------------|----------------|----------------------------------------------------------------|
| `etcd-health` | etcd | `etcdctl --endpoints="$ETCD_ENDPOINTS" endpoint health --write-out=table` |
| `ha-backends` | HAProxy | shell function (runs several commands; defined in the alias file under `/etc/profile.d`) |
| `kl-vip` | Keepalived | `ip addr \| grep -q "<haproxy_vip>" && _pa_ok "VIP <haproxy_vip> bu düğümde AKTİF (MASTER)" \|\| _pa_warn "VIP bu düğümde YOK (BACKUP)"` |
| `pb-pools` | PgBouncer | `$_PB_ADMIN -c "SHOW POOLS;" 2>/dev/null` |
| `pt-list` | Cluster status | `patronictl -c $PATRONI_CONFIG list` |

<!-- takma-ad-eki: son -->
