# Backup Design - pgBackRest + PITR

**English** | [Türkçe](../tr/yedekleme-pgbackrest-plani.md)

**Version:** v2.6.0 (2026-12-08) | **Support:** destek@akyuz.tech

> **Summary.** This document describes the backup design installed by the `pgbackrest` role and
> `playbooks/08-backup.yml`: a dedicated backup server (repo host, example:
> `patroni-backup.example.com`, 10.10.0.47), mTLS between the PG nodes and the backup server
> (TCP 8432), full/diff backups taken from a replica, continuous WAL archiving, an encrypted
> repository (aes-256-cbc), cron scheduling, logrotate, and rebuilding replicas from the repo.
> The installation is idempotent (changed=0 on the second run).
>
> **The backup mode is selected by the inventory `backup` group:** no group means an installation
> without backup; `-e backup_enabled=false` also TURNS OFF archiving on an existing cluster
> (two-way convergence, ordered rolling restart, the result is verified with the actual
> `SHOW archive_mode` value). If the group is defined but the backup server is down,
> `00-preflight.yml` stops the installation BEFORE it starts (archiving to a dead repo = risk of
> `pg_wal` filling up). The cycle of ON, ON again (idempotent), OFF and ON again has been verified in the laboratory.
>
> **Rolling restart rule:** `08-backup.yml` uses the script
> `roles/patroni/files/patroni-rolling-restart.py`, SHARED with `10-dcs-guncelle.yml`. When a
> controldata-bound parameter (max_connections etc.) is DECREASED the leader is restarted FIRST;
> in all other cases (including archive_mode) replicas first / leader LAST. The script fails with
> a non-zero code on error; a ceiling of 2 restarts per member breaks an infinite loop.
>
> **Laboratory measurements** (1.5 GB database; not a production measurement): first full backup
> went from 1.5GB to 87.3MB encrypted, 11 s | **T1** reinit from the repo with `--delta restore`: 1.5GB /
> 10.3 s, mTLS | **T2** full-cluster PITR: deliberate DELETE, then return to the target time; 1000 rows
> came back; **RTO: 4 min 03 s** (from stop to a writable leader; full recovery of 3 nodes ~4 min 40 s -
> the replicas recovered on their own through Patroni's automatic pg_rewind, no manual reinit was
> needed) | **T3** switchover TL5, 6 and 7; WAL + .history uninterrupted from the new leader | **T4**
> repo loss ~100 s: the cluster was NOT AFFECTED (writes continued), the queue (.ready from 2 to 0)
> drained automatically on return, check clean. Sources: [K9]-[K12] at the end of the document.
>
> **WARNING:** `playbooks/08-backup.yml` - when `archive_mode` changes (turning archiving on, or
> turning it off with `-e backup_enabled=false`) it performs an ordered PostgreSQL restart
> (rolling restart) on all members; connections drop on each member. Impact not measured. Do not
> run it on a live system without approval.

- - -
## 0. Why a backup is needed

Streaming replication is **NOT a backup**: a wrong `DELETE`/`DROP TABLE`
is applied to all replicas within milliseconds. Quorum sync (RPO=0) protects only against
*hardware/node loss*; it does not protect against a *logical error*, *loss of the whole cluster* or a
*ransomware/sabotage* scenario. For Point-in-Time Recovery (PITR) a
**base backup + WAL archive** is mandatory.

In this project the archiving state follows the inventory `backup` group (`backup_enabled`,
`inventory/group_vars/all/vars.yml` SECTION G):

- **If the group is defined** the cluster is installed with `archive_mode=on`, `archive_command`
  and `restore_command` (`roles/patroni/templates/patroni.yml.j2`); the backup server, the stanza
  and the first full backup come with `08-backup.yml`.
- **If there is no group** (or with `-e backup_enabled=false`) `archive_mode=off` stays: the
  architecture has no backup and there is NO PITR.

## 1. Targets

|Metric|Test target|Production target|
|-|-|-|
|RPO (logical error / total loss)|at most 5 min|at most 1 min (`archive_timeout=60`)|
|RTO (full cluster recovery)|< 30 min (laboratory measurement: 4 min 03 s, 1.5 GB database)|< 1 hour, proven by a drill|
|PITR window|7 days (7-14 days with the default `pgbackrest_retention_full: 2` + weekly full)|14 days (repo1; the default of 2 fulls guarantees only 7 days, the value must be raised) + 90 days offsite (repo2)|
|Backup verification|daily `check` (cron) + weekly restore drill|+ monthly full DR drill|

## 2. Tool selection: pgBackRest 2 series (PGDG repository)

- PG18 support has been official since v2.55.0 ([K11] release notes - "PostgreSQL 18
  Support", 2025-04-21). The project pins pgBackRest at series level
  (`pkg_version_pins.pgbackrest: "2"`); the exact version verified together with the stack is in
  the [RELEASE.md](../../RELEASE.md) table (2.59.1). The installation checks that the version
  on the node and on the backup server is the same.
- Reasons it fits this architecture ([K9], [K10]):
  - `backup-standby=y`: the backup is taken **from a replica**, so no I/O load is put on the primary.
  - Multiple `pg-host` definitions: after a failover pgBackRest finds the primary/standby
    by itself - a natural fit with Patroni.
  - Block-incremental + bundle (`repo1-block=y`, `repo1-bundle=y`): small and fast
    incremental backups (PG18's `summarize_wal` is not needed; it stays `off`).
  - Repo encryption (`repo1-cipher-type=aes-256-cbc`) + zstd compression.
  - `tls-server` mode: mTLS with the project's internal CA - without distributing
    SSH keys, consistent with the "four layers of TLS" architecture; faster than SSH [K9].
  - WAL push mode: the default is **direct push + zst-1** (`pgbackrest_archive_async: false`,
    `pgbackrest_archive_compress_level: 1`). Laboratory measurement: direct push of a single
    segment 223-246 ms, async + gz 1131 ms; serial direct push keeps up with about 68 MB/s of WAL
    generation. For heavier WAL generation, parallel archiving (`archive-async=y` + spool) is
    enabled with `pgbackrest_archive_async: true`. Async mode does NOT protect against a repo
    outage: while the repo is down WAL accumulates under `pg_wal` in both modes.
- Alternatives: `pg_basebackup` (no retention/PITR management - emergency backup
  only), Barman (mature, but in this architecture pgBackRest's standby-backup + Patroni
  integration is more direct).

## 3. Architecture

```
                    (backup traffic: PUBLIC network — the cluster network is reserved for etcd/replication)
 patroni01..03  ── mTLS:8432 ──►  patroni-backup.example.com (pgBackRest repo host)
   │ archive-push (every WAL)           repo1: /var/lib/pgbackrest (SEPARATE disk, LVM+XFS)
   │ backup-standby (full/diff from a replica)
   └ restore / archive-get  ◄──────  source for PITR + replica reinit
                                     [optional] repo2: central pgBackRest server (§9b)
```
- **Pull model**: backup commands run from the repo host (cron). The PG nodes only do
  `archive-push`. A single point of authority = easy to audit.
- **Backup traffic is on the public network**: the cluster network (10.20.0.x) is for the etcd heartbeat +
  replication; the backup wave is NOT put there (the principle in `donanim-onerileri.md` section 5).
  In production a separate backup VLAN is recommended.
- The pgBackRest TLS server units (`pgbackrest-tls-server` on the PG nodes,
  `pgbackrest-tls-server@<stanza>` on the backup server) run with `Nice=10`,
  `IOSchedulingClass=best-effort`, `IOSchedulingPriority=7`. There is deliberately no OOM
  protection: under memory pressure the backup dies, the DB does not.
- The backup server can serve more than one cluster: each cluster owns only its own files named
  after `<stanza>`, its own TLS port and its own cron lines (section 5.1).

## 4. Backup server specifications (test size)

|Property|Value|Rationale|
|-|-|-|
|Name / FQDN|`patroni-backup.example.com`|the `backup` group in the example inventory|
|OS|RHEL 9 (same as the cluster nodes)|single platform, same hardening|
|vCPU|**4** (min 2)|zstd compression + `process-max=3` parallel backup; restore drill speed|
|RAM|**4 GB**|pgBackRest is light|
|OS disk|25 GB|operating system|
|**Repo disk**|**SEPARATE 100 GB** (`pgbackrest_repo_disk`): LVM `vg_backup/lv_repo`, XFS, `/var/lib/pgbackrest`|2 full + 7 days of diff + WAL come to about 3-4 times the test DB; it is separate from the OS disk, so the OS keeps running if the repo fills up|
|Network|public: **10.10.0.47/23** (backup traffic flows on this network)|the example inventory also defines a cluster address (10.20.0.57); it is NOT USED for backup traffic|
|Port to open|TCP **8432** (pgbackrest tls-server) - only from the cluster's PG nodes (10.10.0.44-46)|firewalld rich rule, /32 per node|
|Additional software|pgbackrest (PGDG, 2 series), chrony, pcp (monitoring)|the repositories come with the `repo_setup` role|
|Security|`03-security.yml` is applied as is; SELinux enforcing; OOMScoreAdjust: pgbackrest is not protected (the backup dies, the DB does not)|project standard|
|Additional on PG nodes|`/var/spool/pgbackrest` (spool, ~2 GB allowance, on the PGDATA disk)|used only when `pgbackrest_archive_async: true`|

> Production sizing differences: 8-16 cores, 32 GB RAM, repo =
> 3-5 times the DB on NVMe/SAS (RAID6 acceptable - backup is sequential I/O), 10/25GbE + a separate
> backup VLAN, a second copy (repo2, section 9b; retention 90 days) + evaluation of a retention
> lock (immutability).

## 5. Configuration

The files below are generated by the `pgbackrest` role; they are not edited by hand. The examples
are for the `pg-cluster` cluster with the default values.

### 5.1 Backup server (repo host)

Because the backup server can serve more than one cluster, the settings are in separate files per
cluster (stanza): the repository and stanza settings are in `/etc/pgbackrest/conf.d/<stanza>.conf`
and the cluster's TLS server is in `/etc/pgbackrest/sunucu/<stanza>.conf`
(`pgbackrest-tls-server@<stanza>.service`); the main file `/etc/pgbackrest/pgbackrest.conf`
carries only the common logging settings. When a second cluster is added to the same server it
gets its own port (`pgbackrest_repo_tls_port`: 8432, 8433, ...); the installation checks that the
port does not belong to another stanza.

`/etc/pgbackrest/conf.d/pg-cluster.conf`:

```ini
[pg-cluster]
repo1-path=/var/lib/pgbackrest
repo1-retention-full=2            # 2 full = PITR window (7-14 days with a weekly full)
repo1-bundle=y                    # bundle small files (fewer inodes, fast)
repo1-block=y                     # block-incremental (delta restore speed)
repo1-cipher-type=aes-256-cbc
repo1-cipher-pass=<VAULT: vault_pgbackrest_cipher_pass>
compress-type=zst
compress-level=3
process-max=3
start-fast=y                      # do not wait for the checkpoint - the backup starts immediately
backup-standby=y                  # the backup is taken FROM A REPLICA
link-all=y                        # separate_wal: the pg_wal symlink is preserved on restore
pg1-host=10.10.0.44
pg1-host-type=tls
pg1-host-port=8432
pg1-host-ca-file=/etc/pgbackrest/tls-pg-cluster/ca.crt
pg1-host-cert-file=/etc/pgbackrest/tls-pg-cluster/server.crt
pg1-host-key-file=/etc/pgbackrest/tls-pg-cluster/server.key
pg1-path=/var/lib/pgsql/18/data
# pg2-* (10.10.0.45) and pg3-* (10.10.0.46) are written in the same form
```

`/etc/pgbackrest/sunucu/pg-cluster.conf`:

```ini
[global]
log-level-console=info
log-level-file=detail
log-path=/var/log/pgbackrest
tls-server-address=*
tls-server-port=8432
tls-server-ca-file=/etc/pgbackrest/tls-pg-cluster/ca.crt
tls-server-cert-file=/etc/pgbackrest/tls-pg-cluster/server.crt
tls-server-key-file=/etc/pgbackrest/tls-pg-cluster/server.key
tls-server-auth=patroni01.example.com=pg-cluster   # stanza authorization for the client CN (node_name)
tls-server-auth=patroni02.example.com=pg-cluster
tls-server-auth=patroni03.example.com=pg-cluster
```
### 5.2 PG nodes - `/etc/pgbackrest/pgbackrest.conf` (patroni01-03)

```ini
[global]
repo1-host=10.10.0.47
repo1-host-type=tls
repo1-host-port=8432
repo1-host-ca-file=/etc/pgbackrest/tls/ca.crt
repo1-host-cert-file=/etc/pgbackrest/tls/server.crt   # CN = the node's node_name value
repo1-host-key-file=/etc/pgbackrest/tls/server.key
process-max=2
compress-type=zst
compress-level=1                  # WAL push: zst-1 (backups use the level set on the backup server)
link-all=y
log-level-console=info
log-level-file=detail
log-path=/var/log/pgbackrest
tls-server-address=*
tls-server-port=8432
tls-server-ca-file=/etc/pgbackrest/tls/ca.crt
tls-server-cert-file=/etc/pgbackrest/tls/server.crt
tls-server-key-file=/etc/pgbackrest/tls/server.key
tls-server-auth=patroni-backup.example.com=pg-cluster
[pg-cluster]
pg1-path=/var/lib/pgsql/18/data
pg1-port=5432
pg1-socket-path=/var/run/postgresql
```
If `pgbackrest_archive_async: true` is set, the lines `archive-async=y` and
`spool-path=/var/spool/pgbackrest` are added to the `[global]` section. Every PG node also has a
`tls-server` section (so that the repo host can connect to the nodes for `backup-standby` and
`check` - [K9] "Setup TLS Server"). The certificates are issued from the project's **internal CA**
(`roles/pgbackrest/tasks/certs.yml`; the CA private key never leaves the controller); the
repository passphrase is kept in `vault.yml` as `vault_pgbackrest_cipher_pass`. Port 8432 on a PG
node is opened only to the address of the backup server.

### 5.3 Patroni integration

In a new installation these parameters come with the `patroni.yml` template; on an existing
cluster `08-backup.yml` writes the same values to the DCS with `patronictl edit-config`:

```yaml
postgresql:
  parameters:
    archive_mode: "on"            # requires a RESTART (rolling: shared script patroni-rolling-restart.py - replicas first, leader last)
    archive_command: pgbackrest --stanza=pg-cluster archive-push %p
    archive_timeout: 60           # a WAL segment is closed at least every 60 s; this is the RPO ceiling
    restore_command: pgbackrest --stanza=pg-cluster archive-get %f "%p"
```
> **WARNING:** `archive_mode` change - requires a PostgreSQL restart; during the rolling restart
> connections drop on each member and the leader restarts last (write interruption). Impact not
> measured. Do not run it on a live system without approval.

Replica rebuild (reinit) from the repo - without putting load on the primary ([K12]
Patroni "replica imaging"); if the repo is unreachable it falls back to the `basebackup` method:

```yaml
postgresql:
  create_replica_methods: [pgbackrest, basebackup]
  pgbackrest:
    command: /usr/bin/pgbackrest --stanza=pg-cluster --delta restore
    keep_data: true
    no_leader: true
    no_params: true
```
### 5.4 Scheduling (cron, repo host, `pgbackrest` user)

|Job|Default schedule|Variable|
|-|-|-|
|full|Sunday, hour 01|`pgbackrest_cron_full_dow`, `pgbackrest_cron_backup_hour`|
|diff|Mon-Sat, hour 01|`pgbackrest_cron_diff_dow`, `pgbackrest_cron_backup_hour`|
|incr|not scheduled (the role installs no incr job)|-|
|check|every day, hour 06|`pgbackrest_cron_check_hour`|
|status summary (`pgbackrest info`)|every 300 s; not cron but the continuous process `pg-yedek-durum@<stanza>`|`pgbackrest_yedek_durum_aralik_sn`|

The hour is set by the variable; the **minute** is a fixed offset (0-59) derived from a hash of
the cluster and the server, so that the backups of many clusters do not hit shared storage in the
same minute. The `check` minute is shifted 29 minutes from the backup minute. Cron output is
written to `/var/log/pgbackrest/cron-<stanza>.log` (logrotate: weekly, 8 copies).

> **WARNING:** `pgbackrest backup` (full/diff/incr) - produces heavy disk and network IO on the replica
> the backup is taken from and on the backup server, and CPU for zstd compression. The impact on a
> large database was not measured (laboratory measurement: 1.5GB full in 11 s). Do not run it on a
> live system outside the schedule without approval.

## 6. Monitoring and alerting

- **Backup status:** on the backup server the `pg-yedek-durum@<stanza>` process summarises the
  output of `pgbackrest --stanza=<stanza> info --output=json` every 300 s and writes it to
  `/run/pg-yedek-durum/<stanza>/durum` (time of the last backup, time of the last full, stanza
  status code, newest WAL segment in the repository); these values are published as PCP metrics
  (`mmv.ha.yedek.*`). Load: it reads only the info files and the archive directory names, not the
  backup data; laboratory measurement: process memory 0.7 MB, start + first round 60 ms CPU. If the
  repository is on shared storage (NFS/S3) it generates directory listing requests: impact unknown.
- **Archive watchdog:** on every PG node the `pg-arsiv-bekcisi` process notices a stuck
  archiver; it repairs the class "old-timeline segment already exists in the repository" on its
  own and only warns about every other kind of stall (`journalctl -t pg-arsiv-bekcisi`).
- **Alerts** (the rules written by `playbooks/22-grafana-izleme.yml`): last successful backup > 30
  hours (critical) | last full > 9 days (warning) | stanza status code not 0 for 15 min (critical) | 
  newest WAL segment in the repository more than 8 segments behind the leader for 15 min
  (critical) | WAL archiver stuck for 10 min (critical) | status metric not refreshed for 15
  minutes (warning).
- If the WAL archive has STOPPED, `pg_wal` starts to fill; the `max_slot_wal_keep_size` disk
  protection is critical here too. The fill level of the repo disk on the backup server should be
  monitored separately.

## 7. PITR / restore drill runbook

> **WARNING:** The drills in this section can cause an outage and data loss. `patronictl reinit` (T1) -
> deletes the member's data directory and rebuilds it from the repo. T2 (`systemctl stop patroni` on all
> nodes, `patronictl remove`, `pgbackrest ... restore`) - stops the cluster COMPLETELY, deletes the DCS
> record and returns the database to the target time; all transactions after the target time are LOST.
> `patronictl switchover` (T3) - a short write interruption and dropped connections. T4 (shutting down
> the backup server) - the archive queue accumulates on the PG nodes. Do not run them on a live system
> without approval.

For a regular drill that does not touch the running cluster, use
`playbooks/20-yedek-geri-yukleme-tatbikati.yml`: it restores the last backup into a separate
directory on a replica, opens the copy on its own Unix socket only and verifies it, writes the
duration (RTO) to `/etc/pgbackrest/restore-drill-<stanza>.json` on the backup server (the record
is kept as evidence of the last drill) and deletes the directory.

> **WARNING:** `playbooks/20-yedek-geri-yukleme-tatbikati.yml` - for the duration of the restore it
> produces disk and network IO on the selected replica and uses space on the replica's PGDATA file
> system. The impact on a large database is unknown. Do not run it on a live system without approval.

**T1 - Single node reinit (the most frequent scenario):** `patronictl reinit pg-cluster
patroniXX` is run; thanks to `create_replica_methods` it comes back from the repo with `--delta restore`;
note the duration.

**T2 - PITR after a wrong DELETE (full cluster recovery)** *(the procedure verified in a
laboratory drill - measured RTO: 4 min 03 s):*

1.  Record the target time: `SELECT now()` (the moment BEFORE the disastrous operation).
2.  `systemctl stop patroni` on all nodes (the cluster is stopped deliberately).
3.  DCS cleanup: `patronictl remove pg-cluster` - as confirmation the cluster name and
    then EXACTLY `Yes I am aware` are typed.
4.  On the chosen node (as postgres):
    `pgbackrest --stanza=pg-cluster --delta --type=time --target='<target time>' --target-action=promote restore`
5.  Complete the recovery OUTSIDE Patroni (CRITICAL - Patroni, seeing the DCS empty, manages
    recovery.signal while starting the datadir as leader; the PITR
    replay must finish in a controlled way): first `pg_ctl -D /var/lib/pgsql/18/data start`,
    then wait until `pg_is_in_recovery()` = f, VERIFY THE DATA (row count)
    and finally `pg_ctl stop`.
6.  `systemctl start patroni` is run on that node; it becomes leader with the existing datadir (it writes
    the DCS initialize key itself).
7.  `systemctl start patroni` on the other nodes - Patroni sees the divergence and
    AUTOMATICALLY runs `pg_rewind` (observed in the laboratory: rewind to the common checkpoint
    + stream, ~30 s). If the rewind fails, the fallback is:
    `patronictl reinit <cluster> <member> --force` (the T1 path - delta restore from the repo).
8.  `pgbackrest check` + take a `--type=diff backup` immediately after the PITR (the first backup
    of the new timeline); `pgbackrest info` shows the chain.

**T3 - Archive continuity under failover:** after `patronictl switchover`, that the new
primary does `archive-push` is verified from the journal (there must be NO archive
gap: `pgbackrest check`).

**T4 - Repo host loss:** the backup server is shut down; WAL that cannot be archived accumulates
under `pg_wal` on the PG side (the `.ready` queue), the cluster is NOT AFFECTED; when the backup
server returns the queue drains on its own. If the outage lasts, `pg_wal` usage must be watched.

## 8. Verification checklist (before saying "backup EXISTS")

After the installation the items below are verified in order. The values in parentheses are
laboratory measurements; the warning in section 7 applies to T1-T4.

- [ ] `stanza-create` + `check` clean (WAL is archived end to end)
- [ ] the full + diff chain is being taken; that the backup is taken from a replica
  (`backup-standby`) was verified from the log
- [ ] T1 passed (reinit from the repo - laboratory: 1.5GB / 10.3 s)
- [ ] T2 passed: DELETE, then PITR, and the data came back (laboratory: 1000 rows; RTO 4 min 03 s
  writable leader / ~4 min 40 s 3 nodes; replicas automatic pg_rewind)
- [ ] T3 passed (archive + .history uninterrupted across timeline changes; laboratory: TL5, 6 and 7)
- [ ] T4 passed (laboratory: repo down ~100 s, writes continued, the queue drained automatically)
- [ ] Encryption evidence: NO plain text in the repo files including backup.info (laboratory: strings
  scan 0 matches, aes-256-cbc)
- [ ] Retention: after the 3rd full the oldest full + dependent diffs were deleted automatically
- [ ] Alert chain: the alert fired when archive-push was deliberately broken (wrong passphrase)
- [ ] Failover + nightly backup collision: the behaviour of a backup running during a switchover
  was observed (continuing from the new primary / error handling)

The last three items (retention, alert chain, failover + backup collision) have not been tested
in the laboratory; their behaviour is unknown.

## 9. Installation order

Backup is part of the full installation chain (`playbooks/patroni-infra-kur.yml`); to add it to a
running cluster later, `playbooks/08-backup.yml` is run on its own.

1. **Preparation:** the backup server is added to the `backup` group in `inventory/infra.yml`
   (`node_public_ip` is mandatory), the repository passphrase is written to `vault.yml` as
   `vault_pgbackrest_cipher_pass`, and `pgbackrest_repo_disk` is set if needed (section 4).
2. **`00-preflight.yml`:** checks access to the backup server, the completeness of the repo2
   settings (section 9b) and, for a cluster about to be installed, the presence of an old stanza (section 9c);
   if there is a problem it stops without making any change.
3. **`01-patroni.yml`:** the cluster is installed with archiving on if the `backup` group is defined.
4. **`08-backup.yml`**, in order:
   - backup server preparation (time zone, chrony, name resolution, kernel settings, log
     management);
   - backup server installation (`--tags pgbackrest`): repo disk (LVM + XFS), package, `pgbackrest`
     user, certificates, per-cluster configuration and TLS server, firewalld rule, cron,
     logrotate, `pg-yedek-durum@<stanza>`;
   - client installation on the PG nodes (`--tags pgbackrest`): package, version equality check,
     configuration, TLS server, firewalld rule, `pg-arsiv-bekcisi`;
   - Patroni archive convergence (`--tags patroni_archive`): stanza identity gate (section 9c),
     `patroni.yml`, DCS parameters, a rolling restart if needed and verification of the actual
     `SHOW archive_mode`;
   - stanza and first backup (`--tags stanza`): `stanza-create`, `check`, the first full backup if
     the repository has none, `info`.
5. **`03-security.yml`:** because it is `hosts: all`, the backup server is included in the security
   hardening too.
6. **Verification:** the section 7 drills and the section 8 list.

## 9b. OPTION 3 - Central backup system (repo2, hybrid)

A corporate/central pgBackRest server is added as a second copy **NEXT TO, not instead of**,
the local repo (`patroni-backup`). It is entirely optional; three
backup modes: (1) no backup, (2) local repo [default], (3) local + central.

**Basis in official behaviour** ([K9] "Multiple Repositories"):
`archive-push` pushes WAL to ALL repos; if one repo is unreachable it keeps pushing to
the others (for this to work effectively `archive-async=y` is required; it is off in the project
default, so `pgbackrest_archive_async: true` must be set if repo2 is going to be used);
pg_wal grows only if the WAL cannot be pushed to ANY repo; **backups are scheduled separately
for each repo**; with multiple repos a restore specifies the repo; replica reinit uses `--repo=1`
(local/fast), and returning from the central one in a disaster is done by hand with `--repo=2`.

**Implementation** (NOT tested end to end with a real central server - what was checked is listed below):

- `vars.yml` SECTION G / OPTION 3: `pgbackrest_repo2_enabled`, `pgbackrest_repo2_host` (IPv4),
  `pgbackrest_repo2_host_cn`, `pgbackrest_repo2_tls_port`.
- Client template: conditional repo2 block + tls-server-auth for the central CN + permission for the
  central IP in the node firewall. When disabled the template output is IDENTICAL to an installation without repo2.
- `preflight`: completeness gate (group requirement, IPv4 requirement, CN) - if something is missing,
  an actionable error before the installation starts.
- **Package for the other side** (`--tags repo2`): central server certificate from the internal CA (CN
  + IP SAN), configuration fragment for the other side (auth lines + stanza section +
  backup-standby), step-by-step README (gate for version 2.55 or later, network, TLS option A/B,
  cron/retention recommendation, commissioning ORDER, rollback). Output: on the controller,
  `tls/repo2-paket/` (gitignored; the .key is passed on only over a secure channel).

**Commissioning order** (wrong order = the archive queue accumulates): generate the package,
pass it to the person responsible for the central server, the other side applies it and runs stanza-create and says "we are ready",
then set `pgbackrest_repo2_enabled: true`, run 08-backup and compare `check`/`info` on both

sides.

**Verified** (laboratory): lint/syntax check clean; negative preflight
(missing host) gives a clear error; package generation + certificate CA verification (openssl
verify, SAN=CN+IP) + merged-INI test of the configuration fragment; on/off render diff of the client
template; `--repo=1` condition test. **The first end-to-end test with the other side
must be done once a real central server is allocated** (acceptance: check ok on both repos
+ a full on the central one).

## 9c. Stanza identity pre-check

**Problem:** when a cluster is reinstalled from scratch it gets a new database identity (system-id). If an
old stanza with the same name still exists on the backup server, `stanza-create` fails with an identity mismatch. Because
archiving has already been turned on by then, `archive_command` keeps failing and WAL accumulates under `pg_wal`.

**Measure (two gates):**

1. **Early check - the main protection for a new installation.** `00-preflight.yml` (before the
   operating system update in the chain) and `01-patroni.yml` look before the cluster is
   installed: if no node of the cluster has a PostgreSQL data directory (the cluster is about to be installed) and a
   stanza with the same name exists on the backup server (`backup.info` or `archive.info`, including their copies), the run STOPS in
   this playbook without changing anything (`roles/pgbackrest/tasks/stanza_erken_denetim.yml`). It only reads: one existence
   check per node and one on the backup server. It does not stop on an installed cluster or when adding a node to an installed cluster. Limits: if a
   node or the backup server cannot be read it warns, it does NOT STOP (an old stanza can slip through); it looks only at the first
   repository (repo1); it runs in every `00` and `01` run (including `--tags` and `--check`). Tested in the laboratory in a
   from-scratch installation: with an old stanza present the chain stopped in the pre-check without making any change.
2. **Identity gate.** Before writing the `patroni.yml` file, `08-backup.yml` compares the cluster's system-id value with
   the system-id value of the stanza of the same name on the backup server
   (`roles/pgbackrest/tasks/stanza_kimlik_denetimi.yml`). It catches mismatches on an installed cluster.

**Why two gates:** the identity gate comes TOO LATE in a from-scratch installation. The cluster is
installed in step `01` with archiving on (`backup_enabled`); because the stanza is created in step `08`, in between
`archive-push` fails temporarily in every from-scratch installation. If an old stanza exists the `08` gate stops, the stanza
is never created and the failure becomes PERMANENT. Laboratory measurement: when the gate stopped there were 36 failed archive
attempts on the leader and 0 archived WAL (not compared with the temporary count in an installation without an old stanza). If the identity gate has stopped, WAL
is accumulating: `pg_wal` usage is watched and the decision is not delayed.

| State | Behaviour |
|---|---|
| No stanza | The run continues (the stanza is created in the next step) |
| Identities match | The run continues |
| Identities differ | The run STOPS; `patroni.yml` and the DCS do not change in this step (the backup server and client installation steps have already run at this point). If the cluster was installed with archiving on, archiving fails and WAL accumulates |
| Stanza identity could not be read | A warning is written, the run continues (the check could not be done) |

**Load:** read-only. One query on the node, `pgbackrest info` on the backup server (the stanza's info files
and the archive directory listing; backup data is not read). Laboratory measurement: the two reads take 0.9 - 2.0 s in total, once per cluster.

**If the run stopped (the decision belongs to the DB team; the automation does not touch the old stanza):**

1. Determine the cause: was the cluster reinstalled, is another cluster using the same stanza name, or was a major version
   upgrade done (in that case `stanza-upgrade` is needed; the stanza is not set aside).
2. If the old backups are to be kept, the stanza is set aside (reversible; applied twice in the laboratory).
   On the backup server as `root`; the commands are run on behalf of the `pgbackrest` user with `runuser`
   (the `pgbackrest` command refuses to run as `root`: "must not be run as the root user"). The first two
   lines are pre-checks: `pgrep` must list only the `server` line for this stanza (no running backup or
   archive job), and `stat` must print the same number for both directories (same file system):

   ```
   pgrep -a pgbackrest
   stat -c '%d %n' /var/lib/pgbackrest/archive /var/lib/pgbackrest/backup
   runuser -u pgbackrest -- pgbackrest --stanza=<stanza> stop
   runuser -u pgbackrest -- mv /var/lib/pgbackrest/archive/<stanza> /var/lib/pgbackrest/archive/<stanza>.onceki-<tarih>
   runuser -u pgbackrest -- mv /var/lib/pgbackrest/backup/<stanza>  /var/lib/pgbackrest/backup/<stanza>.onceki-<tarih>
   runuser -u pgbackrest -- pgbackrest --stanza=<stanza> start
   ```

   WARNING (effect): `stop` cuts the running backup and archive jobs of this stanza; it is not applied while a job is running.
   `mv` only renames within the same file system (no data is copied). If the directories are on different file
   systems, `mv` copies the whole backup and causes heavy disk load; it is not applied in that case. Other stanzas are not affected.
   Rollback: `stop`, rename the two directories back, `start`.
   (`.onceki-<tarih>` means `.previous-<date>`.)
3. `08-backup.yml` is run again.

The directories set aside keep taking up space and are outside the retention rules; deleting them
is a separate decision.

**Disabling the check (deliberate):** `-e pgbackrest_stanza_kimlik_denetimi=false` (turns off both gates).

**`pgbackrest info` without a stanza name:** on a multi-cluster backup server the repository encryption settings are in each cluster's
own section (`/etc/pgbackrest/conf.d/<stanza>.conf`). If no stanza name is given these sections are not loaded,
the encrypted info file is read without being decrypted, and for every stanza `status: error (other)`, `cipher: none` and
`FormatError ... Salted__` are shown. This is NOT a fault; the command is always run with `--stanza=<stanza>`.
Directories that were set aside (`.onceki-<tarih>`) are also listed like stanzas in the output without a name.

**Not tested:** the state after a major version upgrade (more than one db record), the output with the second repository (repo2)
enabled, the case where the stanza directory exists but the info file does not, RHEL 8 and 10.

## REFERENCES

- **[K9]** pgBackRest User Guide (RHEL) - TLS server setup, backup-standby,
  async archiving, multiple repositories, PITR restore examples
  <https://pgbackrest.org/user-guide-rhel.html>
- **[K10]** pgBackRest Configuration Reference - repo1-block/bundle/cipher,
  retention, process-max, tls-server-* options
  <https://pgbackrest.org/configuration.html>
- **[K11]** pgBackRest Releases - v2.55.0 "PostgreSQL 18 Support" (2025-04-21)
  <https://pgbackrest.org/release.html>
- **[K12]** Patroni - Replica imaging & bootstrap (`create_replica_methods:
  pgbackrest`) <https://patroni.readthedocs.io/en/latest/replica_bootstrap.html>
