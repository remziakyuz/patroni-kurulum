# patroni-kurulum

**English** | [Türkçe](README.tr.md)

Ansible playbooks and roles that install and operate a highly available
**PostgreSQL + Patroni** cluster on prebuilt RHEL 9 family servers:
etcd, HAProxy + Keepalived (VIP), PgBouncer, pgBackRest backups, PCP
monitoring, OS tuning and security hardening.

The PostgreSQL major version is selected with the `postgres_version` variable
in the inventory (`inventory/group_vars/all/vars.yml`, default `18`). The
project was developed with PostgreSQL 18 and has been tested only with that
version; installation with other versions has not been tested. The default
settings contain parameters specific to 18 (`io_method`, `summarize_wal`,
`allow_alter_system`); an older version does not recognise them.

**Version:** v2.6.1 (2026-12-09) | **Licence:** GPL-3.0-or-later | **Support:** destek@akyuz.tech

> The project was developed in Turkish. Playbook, role, tag and variable
> names, task names and code comments are Turkish and stay that way; the
> documentation is provided in both Turkish and English.

## What it does

- Builds a 3-node PostgreSQL cluster managed by Patroni 4 with etcd 3.7 as DCS
  (the version is selected with `postgres_version`, default 18).
- Puts two load balancers in front of it: HAProxy (write and read ports),
  Keepalived (floating VIP) and PgBouncer (connection pooling).
- Optionally adds a pgBackRest repository host (TLS, encryption, PITR,
  replica re-initialisation from the repository).
- Generates an internal CA and node certificates; etcd, Patroni REST,
  PostgreSQL, HAProxy stats and pgBackRest run over TLS.
- Tunes PostgreSQL, HAProxy and PgBouncer from the real RAM/CPU of each node
  (`auto_tune`), applies `tuned` profiles, cgroup memory isolation
  (`db.slice` / `lb.slice`) and self-fencing.
- Hardens the OS (SSH, firewalld zones, auditd, sysctl, optional AIDE/fail2ban).
- Installs PCP based monitoring, produces health and installation reports, and
  can register the cluster in a central Grafana/Prometheus.
- Pre-flight checks stop the run before anything is changed when the
  environment is not as expected (package series, VIP conflicts, default
  passwords in production mode, unreachable backup host, ...).

## Architecture

```
            clients
               │
        VIP 10.10.0.43
   ┌───────────┴────────────┐
haproxy01 (VIP owner)    haproxy02
  5432 → primary (write)     HAProxy + Keepalived + PgBouncer
  5433 → replicas (read)
  6432 / 6433 → PgBouncer
   └───────────┬────────────┘
     ┌─────────┼──────────┐
 patroni01  patroni02  patroni03        patroni-backup (optional)
 (leader)   (replica)  (replica)        pgBackRest repository host
     └──── etcd cluster ───┘
   public network 10.10.0.0/23 · cluster network 10.20.0.0/24
```

All host names (`*.example.com`) and addresses in this repository are
**examples**.

| Port | Service |
|---|---|
| 5432 | HAProxy, routes to the primary (write) / PostgreSQL on the nodes |
| 5433 | HAProxy, routes to the replicas (read) |
| 6432 / 6433 | PgBouncer, routes to the primary / replicas |
| 7000 | HAProxy stats (HTTPS, basic auth) |
| 8008 | Patroni REST API |
| 2379 / 2380 | etcd client / peer |
| 8432 | pgBackRest TLS server |

## Requirements

| | |
|---|---|
| Target servers | tested on RHEL 9 (x86_64); for AlmaLinux 9, Rocky Linux 9 and Oracle Linux 9 see "Tested environment and package repositories" below; prebuilt, reachable over SSH with a key |
| Layout | 3 database nodes, 2 load balancer nodes, optionally 1 backup node; two networks (public and cluster) |
| Disks | separate block devices for PGDATA and WAL on the database nodes (`pgdata_disk`, `pgwal_disk`) |
| Packages | PGDG and EPEL repositories reachable from the targets, or a Satellite content view that provides them; the repository list is in the section below |
| Control node | `ansible-core` 2.16 or newer, Python 3; `pandoc` is optional |
| Ansible collections | **shipped in this repository** under `collections/` (`community.general`, `ansible.posix`, `community.crypto`); nothing has to be downloaded from Galaxy |

> **WARNING:** The `pgdata_disk` and `pgwal_disk` paths in the sample inventory are examples; before installation
> find the right disks on every database node with `lsblk` and write them to the inventory. The `storage` role
> creates LVM and runs `mkfs.xfs` on these disks. For both, if a disk that is in use (file system, swap,
> partition table, foreign LVM) is given, the run stops without touching it. If an empty but wrong disk is given,
> that disk is formatted.

### Tested environment and package repositories

This project was tested **on RHEL 9.9, on servers that get their packages from Red Hat Satellite**
(the PGDG and EPEL content also comes through Satellite). A from-scratch installation and an update
with `19-kontrollu-yama.yml` were run end to end in this environment (2026-12-08).

| Environment | Status |
|---|---|
| RHEL 9 + Satellite (x86_64) | Tested end to end |
| AlmaLinux 9 (x86_64) | Only repository setup and package resolution were tested, in a container; the full installation was not tested |
| Rocky Linux 9, Oracle Linux 9, RHEL 9 without Satellite, aarch64 | Not tested |

If you install on an untested environment, try it on a test cluster first.

**Setting up the repositories correctly is the responsibility of the person doing the installation.**
The following repositories must be enabled and reachable on the target servers (the names are those
seen on AlmaLinux 9; on Satellite the names differ, the content is the same):

| Repository | Packages that come from it |
|---|---|
| `baseos`, `appstream` | operating system packages, `watchdog`, `pcp`, `aide`, `chrony` |
| `pgdg-common` | `patroni`, `patroni-etcd`, `pgbackrest`, `pgbouncer` and their Python dependencies |
| `pgdg18` | `postgresql18-server`, `postgresql18-contrib`, `pgaudit_18` |
| `pgdg-rhel9-extras` | `etcd`, `haproxy`, `keepalived` (this repository is DISABLED in the PGDG repo package and must be enabled separately) |
| EPEL | `fail2ban` (if `sec_fail2ban_enabled` is on) |

To enable the repositories by hand on AlmaLinux 9 and Rocky Linux 9 (on every target server, as
`root`; in an AlmaLinux 9.9 container all the packages above resolved after these commands):

```bash
dnf install -y dnf-plugins-core
dnf install -y https://download.postgresql.org/pub/repos/yum/reporpms/EL-9-x86_64/pgdg-redhat-repo-latest.noarch.rpm
dnf install -y epel-release
dnf config-manager --set-enabled pgdg-rhel9-extras
dnf -qy module disable postgresql
```

On Oracle Linux 9 the EPEL package is named `oracle-epel-release-el9`; this environment was not
tested. The servers must be on the current minor release: PGDG packages are built for the latest
RHEL 9 minor release.

**What the playbooks do to the repositories** (the `setup_repos` variable in
`inventory/group_vars/all/vars.yml`):

- `setup_repos: false` (default): the playbooks do not install, enable or remove any repository.
  If the required packages do not resolve from the repositories on the server, the run stops
  without changing anything and lists the missing packages ("DURDURULDU ... gerekli paketler bu
  sunucudaki depolardan çözümlenemiyor"). Enable the repositories above and run again.
- `setup_repos: auto`: if the required packages resolve from the existing repositories, the
  repositories are not touched; if they do not, the PGDG repo package and EPEL are installed from
  the internet and the `pgdg-rhel9-extras` and `crb` repositories are enabled. If the server is
  registered with Satellite and the packages also resolve without the external repositories, the
  `pgdg-redhat-repo` and `epel-release` packages are removed (so that Satellite stays the single
  source). This mode was tested with RHEL 9 and Satellite; the path that installs the repositories
  from the internet was tested only in an AlmaLinux 9 container, at package resolution level.
- `setup_repos: true`: PGDG and EPEL are always installed.
- In all three modes `dnf module disable postgresql` is run (so that the operating system's own
  PostgreSQL module does not shadow the PGDG packages).

The control node itself is never modified: plays that change system state
target `all:!localhost`.

## Quick start

```bash
git clone https://github.com/remziakyuz/patroni-kurulum.git
cd patroni-kurulum

# 1. Describe your servers (names, addresses, VIP, disks, NTP/DNS ...)
$EDITOR inventory/infra.yml
$EDITOR inventory/group_vars/all/vars.yml

# 2. Secrets: vault password + encrypted values
umask 077; printf '%s\n' 'your-vault-password' > .vault_pass
cp inventory/group_vars/all/vault.yml.example inventory/group_vars/all/vault.yml
ansible-vault encrypt_string 'NewValue' --name 'vault_repl_password'   # repeat per variable

# 3. One-time: create the internal CA (stored encrypted in vault.yml)
ansible-playbook playbooks/15-pki-kalici.yml

# 4. Check, then install
ansible-playbook playbooks/00-preflight.yml
ansible-playbook playbooks/patroni-infra-kur.yml
```

A full installation takes about 65-75 minutes (including the operating system update and two
reboots); this is normal, do not interrupt the run. The durations measured per stage are in the
"How long the installation takes" section of [docs/en/QUICKSTART.md](docs/en/QUICKSTART.md).

`.vault_pass`, `reports/`, `logs/` and the generated `tls/` directory are
git-ignored. Never commit a `vault.yml` that contains plain-text values; the
pre-commit hook (`git config core.hooksPath .githooks`) runs a secret scan.

Step-by-step instructions: [docs/en/QUICKSTART.md](docs/en/QUICKSTART.md) and
the operator checklist [docs/en/OPERATOR-KURULUM-CEKLISTI.md](docs/en/OPERATOR-KURULUM-CEKLISTI.md).

## Reinstalling a cluster from scratch: setting the old stanza aside

A cluster that is reinstalled from scratch gets a new database identifier
(system-id). If a stanza with the same name is still present on the backup
server, `00-preflight.yml` stops without changing anything and prints the
"DURDURULDU ..." (stopped) message saying that the stanza already exists. The
automation never touches the old stanza; keeping, setting aside or deleting
the old backups is the database team's decision.

To keep the old backups, set the stanza aside. On the backup server as `root`
(the `pgbackrest` command refuses to run as `root`, hence `runuser`; replace
`<stanza>` with the cluster name and `<date>` with today's date):

```bash
# 1. Check: no backup or archive job may be running for this stanza.
#    Only "server" lines should be listed.
pgrep -a pgbackrest

# 2. Check: both directories must be on the same file system (same number).
stat -c '%d %n' /var/lib/pgbackrest/archive /var/lib/pgbackrest/backup

# 3. Stop the stanza, rename both directories, start the stanza.
runuser -u pgbackrest -- pgbackrest --stanza=<stanza> stop
runuser -u pgbackrest -- mv /var/lib/pgbackrest/archive/<stanza> /var/lib/pgbackrest/archive/<stanza>.onceki-<date>
runuser -u pgbackrest -- mv /var/lib/pgbackrest/backup/<stanza>  /var/lib/pgbackrest/backup/<stanza>.onceki-<date>
runuser -u pgbackrest -- pgbackrest --stanza=<stanza> start

# 4. Verify: the other stanzas on the same server must report "status: ok".
runuser -u pgbackrest -- pgbackrest --stanza=<other-stanza> info
```

WARNING (impact):

- `pgbackrest stop` interrupts running backup and archive jobs of this
  stanza. Do not run it while a job is active. If the old cluster is still
  running, its archiving fails and WAL accumulates; do this only after the old
  cluster has been shut down.
- `mv` only renames within one file system; no data is copied. If the
  directories are on different file systems, `mv` copies the whole backup and
  causes heavy disk load; do not run it in that case.
- Other stanzas are not affected (applied on a lab backup server with two
  stanzas; the other stanza stayed `status: ok`, duration below one second).
- The directories set aside keep using disk space and are outside the
  retention rules; deleting them is a separate decision.

Rollback: `stop`, rename both directories back, `start`.

Then run `00-preflight.yml` again. Details and the second gate:
[backup design, section 9c](docs/en/yedekleme-pgbackrest-plani.md).

## Inventory and configuration

| File | Purpose |
|---|---|
| `inventory/infra.yml` | example inventory: groups `patroni`, `haproxy`, `backup` (optional) |
| `inventory/group_vars/all/vars.yml` | every tunable of the installation, with comments |
| `inventory/group_vars/all/vault.yml.example` | template for the secrets file `vault.yml` |
| `roles/*/defaults/main.yml` | role defaults (lowest precedence) |

`kurulum_ortami: lab | uretim` (environment: lab or production) selects how
strict the pre-flight gates are. In `uretim` the run stops on template
passwords, plain-text SSH passwords in the inventory and disabled host key
checking.

The backup mode follows the inventory: if the `backup` group has a host, the
pgBackRest repository and WAL archiving are configured; if the group is empty
the cluster is installed without backups.

Optional integrations are **off** in the example configuration and are enabled
by filling in your own addresses: central syslog and PCP
(`izleme_syslog_sunucu`, `izleme_pmlogger_kaynaklari`), Grafana/Prometheus
(`izleme_grafana_sunucu`), FreeIPA/IdM authentication (`ipa_auth_enabled`).

A second cluster can be installed from the same checkout with its own
inventory directory (`-i inventory/<name>/infra.yml`); `patroni_scope`,
`nodes`, `haproxy_vip` and `keepalived_vrid` must be unique per cluster.

## Playbooks

| Playbook | Purpose |
|---|---|
| `patroni-infra-kur.yml` | full installation chain (runs the numbered playbooks in order) |
| `asama-kapisi.yml` | runs between the stages of the installation chain: stops the chain if a server failed in an earlier stage (not run on its own) |
| `00-preflight.yml` | checks only; changes nothing |
| `00b-kurulum-guncelleme.yml` | OS update at installation time (does nothing on an installed node) |
| `01-patroni.yml` | etcd + PostgreSQL + Patroni |
| `02-haproxy.yml` | HAProxy + Keepalived + PgBouncer |
| `08-backup.yml` | pgBackRest repository and archiving (optional) |
| `03-security.yml` | security hardening (conditional reboot on first run) |
| `04-pcp-setup.yml` | PCP monitoring |
| `05-db-test.yml` | pgbench test through the VIP |
| `06-health-report.yml` | infrastructure health report (HTML + text) |
| `07-admin-aliases.yml` | administrator shell shortcuts |
| `09-ipa-auth.yml`, `12-kullanici-yonetimi.yml` | FreeIPA authentication and user life cycle |
| `10-dcs-guncelle.yml` | day-2: apply `vars.yml` changes to the running cluster (dry-run by default) |
| `11-disk-kalibrasyon.yml` | storage measurement and a PostgreSQL I/O parameter proposal based on it |
| `13-stack-manifest.yml` | as-built package manifest |
| `14-kesinti-olcumu.yml` | outage measurement (switchover, crash, reboot, clock step) |
| `15-pki-kalici.yml` | one-time: persist the internal CA in the vault |
| `16-teslim-belgeleri.yml` | installation report and hand-over form (ODT/A4) |
| `17-bellek-tatbikati.yml` | out-of-memory isolation drill |
| `18-etcd-geri-yukleme-tatbikati.yml`, `20-yedek-geri-yukleme-tatbikati.yml` | etcd snapshot and pgBackRest restore drills |
| `19-kontrollu-yama.yml` | controlled OS security patching of a running cluster |
| `21-zaman-ve-dns.yml` | NTP and DNS alignment |
| `22-grafana-izleme.yml` | register the cluster in a central Grafana/Prometheus |
| `23-aide-taban-guncelle.yml` | refresh the AIDE baseline after an approved change |
| `24-pgbouncer-guncelle.yml` | update the PgBouncer package on a running cluster, one load balancer at a time with gates (VIP owner last) |

Roles live under `roles/` (32 roles); each playbook header and each
`defaults/main.yml` documents its variables.

## Operations that load or interrupt a running system

Read this before running anything against a production cluster. Durations are
lab measurements on small virtual machines unless stated otherwise; where no
measurement exists the impact is **unknown**, not "harmless". Measure on a
test system first.

| Command | Effect |
|---|---|
| `14-kesinti-olcumu.yml -e kesinti_onay=EVET` | **Deliberately interrupts the service**: switchover, `kill -9` of the postmaster, optionally node reboot and a clock step on the leader. Lab: 3.6 s (switchover) to about 23 s (clock step) of write outage. Maintenance window only. |
| `17-bellek-tatbikati.yml -e bellek_onay=EVET` | Creates memory pressure on one replica until the kernel OOM-kills the test process. Refuses to run on the leader. Impact on a loaded production node not measured. |
| `11-disk-kalibrasyon.yml` | `fio` and an fsync probe write to the PGDATA and WAL file systems for 90 s (300 s with `disk_kalib_full=true`): heavy disk I/O. Run before go-live, not on a busy cluster. |
| `05-db-test.yml` | `pgbench` load through the VIP (CPU, I/O, connections) and a test database of roughly `scale x 16 MB`. |
| `19-kontrollu-yama.yml` | Patches and reboots nodes one at a time; includes a planned switchover (about 5 s write outage in the lab). |
| `03-security.yml` | May reboot nodes serially on the first run (`sec_reboot_policy`). |
| `10-dcs-guncelle.yml -e dcs_apply=true` | Rolling restart of PostgreSQL when a changed parameter requires it. Without `dcs_apply` it only prints the difference. |
| `01-patroni.yml`, `02-haproxy.yml`, `08-backup.yml` on a running cluster | Idempotent, but a changed template restarts the affected service; enabling archiving performs a rolling restart. |
| `20-yedek-geri-yukleme-tatbikati.yml` | Restores the latest backup to a separate directory on a replica: disk space, disk I/O and CPU on that replica and on the repository host. Impact on a large database not measured. |
| `18-etcd-geri-yukleme-tatbikati.yml` | Restores a snapshot into a temporary single-member etcd on 127.0.0.1; does not touch the cluster. Load not measured. |
| `23-aide-taban-guncelle.yml`, first AIDE run in `03-security.yml` | `aide --update` reads and hashes every file in scope (CPU + disk reads), one server at a time, `nice 19` + `ionice idle`. Lab: 35-38 s per server; on large or slow file systems the impact is unknown. |
| `24-pgbouncer-guncelle.yml` | Restarts the write and read pools once on each load balancer; open client connections on that server are dropped. Lab: the port refused new connections for less than 0.4 s per pool; the effect of dropped connections on applications was not measured. Requires `-e pgbouncer_guncelle_onay=EVET`. |
| `06-health-report.yml` | Read-only collection from every node (journal of the last 24 h, PCP samples, catalog queries). Load not measured on large systems. |
| `tools/olay-kanit-topla.sh` | Reads the whole journal of the chosen window in several passes and tars + gzips the PostgreSQL log directory on every node: disk reads, CPU, temporary space in `/tmp`. Impact not measured. |
| `tools/kesinti-sonda.sh` | Opens a new connection and runs one `INSERT` about every 100 ms against the VIP for the chosen duration. |

The handbooks carry the same kind of warning next to individual commands.
In particular: anything that reads `/proc/<pid>/smaps` or `smaps_rollup` of a
PostgreSQL process (`pmap -x`, `smem`, `ps_mem`, and `sos report --all-logs`)
holds the process `mmap_lock` and has caused slowness and momentary freezes on
servers with large memory. Do not run these on a production database without
explicit approval.

## Documentation

| Document | English | Türkçe |
|---|---|---|
| Quick start | [QUICKSTART](docs/en/QUICKSTART.md) | [QUICKSTART](docs/tr/QUICKSTART.md) |
| Operator installation checklist | [OPERATOR-KURULUM-CEKLISTI](docs/en/OPERATOR-KURULUM-CEKLISTI.md) | [OPERATOR-KURULUM-CEKLISTI](docs/tr/OPERATOR-KURULUM-CEKLISTI.md) |
| System administrator handbook | [ADMIN-HANDBOOK](docs/en/ADMIN-HANDBOOK.md) | [ADMIN-HANDBOOK](docs/tr/ADMIN-HANDBOOK.md) |
| DBA handbook | [DBA-HANDBOOK](docs/en/DBA-HANDBOOK.md) | [DBA-HANDBOOK](docs/tr/DBA-HANDBOOK.md) |
| PostgreSQL memory guide | [POSTGRESQL-MEMORY-GUIDE](docs/en/POSTGRESQL-MEMORY-GUIDE.md) | [POSTGRESQL-MEMORY-GUIDE](docs/tr/POSTGRESQL-MEMORY-GUIDE.md) |
| Architecture and update guide | [patroni-mimari-ve-guncelleme-rehberi](docs/en/patroni-mimari-ve-guncelleme-rehberi.md) | [patroni-mimari-ve-guncelleme-rehberi](docs/tr/patroni-mimari-ve-guncelleme-rehberi.md) |
| etcd troubleshooting procedure (during updates) | [etcd-aksaklik-giderme-proseduru](docs/en/etcd-aksaklik-giderme-proseduru.md) | [etcd-aksaklik-giderme-proseduru](docs/tr/etcd-aksaklik-giderme-proseduru.md) |
| pgBackRest backup design | [yedekleme-pgbackrest-plani](docs/en/yedekleme-pgbackrest-plani.md) | [yedekleme-pgbackrest-plani](docs/tr/yedekleme-pgbackrest-plani.md) |
| FreeIPA authentication handbook | [ipa-auth-el-kitabi](docs/en/ipa-auth-el-kitabi.md) | [ipa-auth-el-kitabi](docs/tr/ipa-auth-el-kitabi.md) |
| Hardware recommendations | [donanim-onerileri](docs/en/donanim-onerileri.md) | [donanim-onerileri](docs/tr/donanim-onerileri.md) |

Every document is available as Markdown and as ODT (A4) next to it.
Release information: [RELEASE.md](RELEASE.md); history: [CHANGELOG.md](CHANGELOG.md).

Identifiers such as `PKG-01` or `PAT-07` in code comments and documents
are the check identifiers of the health check (`roles/infra_health`). They are used
so that a report line can be matched to the code that produces it and to the
related document section.

## Tools (`tools/`)

| Tool | Purpose |
|---|---|
| `kalite-kapisi.sh` | quality gate: syntax check, `ansible-lint`, trap check, secret scan, document freshness |
| `ansible-tuzak-denetle.py` | static check for Ansible pitfalls that failed silently in the past (also run by the pre-commit hook) |
| `sir-taramasi.py` | checks that no current vault value appears in tracked files |
| `operator-kontrol.sh` | runs one checklist step and judges it from that run's own log |
| `kesinti-sonda.sh` | client-side outage probe used by `14-kesinti-olcumu.yml` |
| `olay-kanit-topla.sh` | collects incident evidence from the nodes (see the warning above) |
| `odt-uret.py`, `belge-odt-uret.sh`, `odt-a4-dogrula.py`, `belge-bicim-denetle.py` | ODT/A4 generation from Markdown and its verification |
| `odt-sayfa-duzeni.py` | applies the document format rules to a generated ODT (font sizes 10 to 18 pt, blocks and tables not split across pages, wide diagrams on a landscape page) |
| `belge-takma-ad-eki.py` | generates the "aliases used in this document" table at the end of each document from the alias template |
| `grafana-pano-uret.py`, `izleme-tutarlilik-denetle.py` | generate and check the Grafana dashboard shipped with the monitoring role |
| `vault-pass.sh` | vault password provider called by `ansible.cfg` |

## Upstream documentation

The project relies on, and its documents refer to, the official documentation
of the components. These are not redistributed here:

- PostgreSQL: <https://www.postgresql.org/docs/18/>
- Patroni: <https://patroni.readthedocs.io/>
- etcd: <https://etcd.io/docs/>
- HAProxy: <https://docs.haproxy.org/>
- Keepalived: <https://www.keepalived.org/manpage.html>
- PgBouncer: <https://www.pgbouncer.org/config.html>
- pgBackRest: <https://pgbackrest.org/user-guide-rhel.html>, <https://pgbackrest.org/configuration.html>
- Performance Co-Pilot: <https://pcp.readthedocs.io/>
- Ansible: <https://docs.ansible.com/>

## Contributing and security

See [CONTRIBUTING.md](CONTRIBUTING.md). Please report security problems
privately as described in [SECURITY.md](SECURITY.md), not in a public issue.

## Licence

Copyright (C) 2026 Linux Destek Ekibi, Remzi AKYUZ

This program is free software: you can redistribute it and/or modify it under
the terms of the GNU General Public License as published by the Free Software
Foundation, either version 3 of the License, or (at your option) any later
version. It is distributed in the hope that it will be useful, but WITHOUT ANY
WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR
A PARTICULAR PURPOSE. See [LICENSE](LICENSE) for the full text.

The Ansible collections under `collections/` are third-party works distributed
under their own licences (GPL-3.0-or-later and compatible); see
[collections/README.md](collections/README.md).
