# PATRONI HA CLUSTER - SYSTEM ADMINISTRATOR HANDBOOK

**English** | [Türkçe](../tr/ADMIN-HANDBOOK.md)

**Version:** v2.6.1 (2026-12-09) | **Support:** destek@akyuz.tech

**Scope:** Linux Server Administration | Patroni | etcd | HAProxy | Keepalived | PgBouncer | PCP

---

## Table of Contents

1. [Environment Information and Architecture](#1-environment-information-and-architecture)
2. [Quick Reference Card](#2-quick-reference-card)
3. [Admin Alias System](#3-admin-alias-system)
4. [Daily Routine Checks](#4-daily-routine-checks)
5. [Linux Service Management](#5-linux-service-management)
6. [PostgreSQL 18 Administration](#6-postgresql-18-administration)
7. [Patroni Administration](#7-patroni-administration)
8. [etcd Management](#8-etcd-management)
9. [HAProxy Management](#9-haproxy-management)
10. [Keepalived Management](#10-keepalived-management)
11. [PgBouncer Management](#11-pgbouncer-management)
12. [PCP Monitoring](#12-pcp-monitoring)
13. [OS Performance Settings (pg_tune + auto_tune)](#13-os-performance-settings-pg_tune--auto_tune)
14. [Log Management](#14-log-management)
15. [Resource Monitoring and cgroup Limits](#15-resource-monitoring-and-cgroup-limits)
16. [Backup and Restore](#16-backup-and-restore)
17. [Upgrade Procedures](#17-upgrade-procedures)
18. [Troubleshooting Guide](#18-troubleshooting-guide)
19. [Disaster Recovery](#19-disaster-recovery)
20. [Security Management](#20-security-management)

**Appendices:**
- [Appendix A: Production Go-Live Checklist](#appendix-a-production-go-live-checklist)
- [Appendix B: Daily Routine Checklist](#appendix-b-daily-routine-checklist)
- [Appendix C: DR Drill Checklist (Every 6 Months)](#appendix-c-dr-drill-checklist-every-6-months)
- [Appendix D: Performance Tuning](#appendix-d-performance-tuning)

---

## 1. Environment Information and Architecture

### 1.1 Server Inventory

| Role | Hostname | Public IP | Cluster IP | OS |
|-----|----------|-----------|------------|----|
| Patroni / etcd | patroni01.example.com | 10.10.0.44 | 10.20.0.54 | RHEL 9 / OEL 9 |
| Patroni / etcd | patroni02.example.com | 10.10.0.45 | 10.20.0.55 | RHEL 9 / OEL 9 |
| Patroni / etcd | patroni03.example.com | 10.10.0.46 | 10.20.0.56 | RHEL 9 / OEL 9 |
| HAProxy / Keepalived / PgBouncer | haproxy01 | 10.10.0.41 | - | RHEL 9 / OEL 9 |
| HAProxy / Keepalived / PgBouncer | haproxy02 | 10.10.0.42 | - | RHEL 9 / OEL 9 |
| Virtual IP (VIP) | - | **10.10.0.43** | - | Managed by Keepalived |

### 1.2 Port Map

| Service | Port | Protocol | Description |
|--------|------|----------|----------|
| PostgreSQL 18 | 5432 | TCP | Direct PG connection |
| Patroni REST API | 8008 | HTTP | Health check, management |
| etcd client | 2379 | HTTP | DCS client (cluster network) |
| etcd peer | 2380 | HTTP | Inter-node (cluster network) |
| HAProxy write | 5432 | TCP | Primary via the VIP |
| HAProxy read | 5433 | TCP | Replicas via the VIP |
| HAProxy stats | 7000 | HTTP | Statistics panel |
| PgBouncer write | 6432 | TCP | Connection pool, to the Primary |
| PgBouncer read | 6433 | TCP | Connection pool, to the Replica |
| PCP pmcd | 44321 | TCP | Performance metrics agent |

### 1.3 Network Design

```
                    ┌───────────────────────────────────────┐
   Application      │   VIP: 10.10.0.43                   │
   Servers ─────────┤   PgBouncer :6432 (write → Primary)   │
                    │   PgBouncer :6433 (read → Replica)    │
                    └──────────────┬────────────────────────┘
                                   │ Public Network (10.10.0.0/23)
                 ┌─────────────────┼─────────────────┐
                 │                 │                 │
          haproxy01           haproxy02         [direct]
          10.10.0.41        10.10.0.42      10.10.0.44-46
          (VRRP MASTER)       (VRRP BACKUP)
                 │                 │
                 └────────┬────────┘
                          │ Health Check: GET /patroni → body "role" (8008)
              ┌───────────┼───────────┐
              │           │           │
        patroni01    patroni02    patroni03
        10.10.0.44  .45         .46  ← Public NIC (pub0)
        10.20.0.54 .55         .56  ← Cluster NIC (clu0)
        [LEADER]     [Replica]    [Replica]
        etcd peer    etcd peer    etcd peer
              │           │           │
              └───────────┴───────────┘
                   Cluster Network (10.20.0.0/24)
                   etcd peer :2380 | etcd client :2379
                   PostgreSQL replication :5432
```

**Purpose of the two-network design:**
- **pub0** (`patroni-public`, 10.10.0.0/23): Client traffic + Patroni REST API (8008)
- **clu0** (`patroni-cluster`, 10.20.0.0/24): etcd DCS + PostgreSQL replication

This separation ensures that replication traffic does not affect application traffic.

---

### 1.4 Critical File Locations

| File | Location | Description |
|-------|-------|----------|
| Patroni config | `/etc/patroni/patroni.yml` | Cluster, PG 18, etcd, watchdog |
| etcd config | `/etc/etcd/etcd.conf` | Listen addresses, peer, data-dir |
| etcd override | `/etc/systemd/system/etcd.service.d/override.conf` | Forces ExecStart |
| HAProxy config | `/etc/haproxy/haproxy.cfg` | Backends, health check |
| PgBouncer write | `/etc/pgbouncer/pgbouncer.ini` | Primary pool :6432 |
| PgBouncer read | `/etc/pgbouncer/pgbouncer-ro.ini` | Replica pool :6433 |
| PgBouncer users | `/etc/pgbouncer/userlist.txt` | MD5 hash credentials |
| PG data | `/var/lib/pgsql/18/data/` | PGDATA |
| PG WAL | `/var/lib/pgwal/` | Separate WAL disk |
| PG binary | `/usr/pgsql-18/bin/` | PG 18 tools |
| Admin aliases | `/etc/profile.d/99-patroni-aliases.sh` | 50+ system-wide aliases |
| PG sysctl | `/etc/sysctl.d/90-postgresql.conf` | pg_tune optimisations |
| Huge pages sysctl | `/etc/sysctl.d/91-postgresql-hugepages.conf` | vm.nr_hugepages (pg_tune, separate file) |
| Security sysctl | `/etc/sysctl.d/80-ha-security.conf` | Security hardening (security role) |
| PG PAM limits | `/etc/security/limits.d/20-postgresql.conf` | postgres user limits |
| user.slice (total) | `/etc/systemd/system/user.slice.d/10-limits.conf` | Aggregate safety net for all users |
| Per-user | `/etc/systemd/system/user-.slice.d/50-user-limits.conf` | Automatic CPU/memory/process limit for EVERY UID |
| Root exemption | `/etc/systemd/system/user-0.slice.d/90-root-exempt.conf` | Root is exempt from the user limits |
| OOM protection | `/etc/systemd/system/<svc>.service.d/oom-protect.conf` | Service OOM score |

**How the separate WAL disk (`separate_wal: true`) is set up.** The `storage` role sets up the WAL disk
independently of the data disk: even if `/var/lib/pgsql` comes mounted from the image, `vg_pgwal/lv_pgwal` is
created on `pgwal_disk` and mounted on `/var/lib/pgwal`. If `/var/lib/pgwal` is already mounted, nothing is
touched. There are two gates:

- With `separate_wal: true`, if `/var/lib/pgwal` is not mounted and `pgwal_disk` does not exist, the run stops
  (so that WAL is not silently written to the root file system).
- If `pgwal_disk` is not empty (a file system, swap, a partition table or the LVM signature of another volume
  group), the run stops without touching the disk. The automation does not wipe signatures; if the disk is
  really reserved for WAL, clean it by hand.

> **WARNING:** Device names and `by-path` paths differ between environments. The default `pgwal_disk` path in
> the sample inventory may point to a different disk elsewhere (laboratory case: the same path pointed to the
> swap disk; the gate stopped the run). Before installation, find the right disk on every node with `lsblk` and
> write it to the inventory. The role creates LVM and runs `mkfs.xfs` on an empty disk; an empty disk given by
> a wrong path will be formatted.

An interrupted installation can be run again: if the disk is a member of `vg_pgwal` it is treated as our own
disk, it is not formatted again, and only the missing step (for example the mount) is completed.

---

## 2. Quick Reference Card

```bash
# --- CLUSTER STATUS ---
pt-list

# --- etcd HEALTH ---
etcd-health

# --- PATRONI REST API (all nodes) ---
for ip in 10.10.0.44 10.10.0.45 10.10.0.46; do
  echo -n "$ip: "
  curl -s --cacert /etc/patroni/tls/ca.crt https://$ip:8008/health | python3 -c \
    "import sys,json; d=json.load(sys.stdin); print(d.get('role','?').upper(), d.get('state','?'))"
done

# --- HAProxy BACKEND ---
ha-backends

# --- VIP OWNER ---
kl-vip

# --- SERVICE STATUS ---
# On Patroni nodes:
systemctl status patroni etcd
# On HAProxy nodes:
systemctl status haproxy keepalived pgbouncer pgbouncer-ro

# --- REPLICATION (via psql on the Primary) ---
pg-repl-status

# --- LOG FOLLOWING ---
journalctl -u patroni -f
journalctl -u etcd -f
journalctl -u haproxy -f

# --- PLANNED SWITCHOVER ---
pt-switchover

# --- EMERGENCY FAILOVER ---
pt-failover

# --- TROUBLESHOOTING ANALYSIS ---
infra-diagnose   # Runs on every node; fully automatic analysis by node type
```

> **WARNING:** `pt-switchover` / `pt-failover` - the leader changes; write connections are cut for the duration of the change, and `pt-failover` can additionally lose transactions that have not yet reached the replica (the outage duration was not measured in this document). Do not run on a live system without approval.

---

## 3. Admin Alias System

During installation `/etc/profile.d/99-patroni-aliases.sh` is distributed to all nodes.
It is loaded automatically in every new SSH session.

```bash
# Load in the current session
source /etc/profile.d/99-patroni-aliases.sh

# Update the aliases (with Ansible)
ansible-playbook playbooks/patroni-infra-kur.yml --tags aliases
```

### Environment Variables (Set Automatically)

| Variable | Value |
|----------|-------|
| `PATRONI_CONFIG` | `/etc/patroni/patroni.yml` |
| `ETCD_ENDPOINTS` | `https://10.20.0.54:2379,...` (`http` if TLS is disabled) |
| `ETCDCTL_CACERT/CERT/KEY` | `/etc/etcd/tls/{ca.crt,server.crt,server.key}` - used automatically by etcdctl (only when TLS is enabled) |
| `PGPASSWORD` | super_password from the vault |
| `PSQL_BIN` | `/usr/pgsql-18/bin/psql` |

### Alias Groups

**Patroni nodes:** `pt-*` (Patroni), `pg-*` (PostgreSQL), `etcd-*` (etcd)
**HAProxy nodes:** `ha-*` (HAProxy), `kl-*` (Keepalived), `pb-*` (PgBouncer)
**All nodes:** `infra-*`

Each group contains a `*-diagnose` function - it analyses problems automatically.

---

## 4. Daily Routine Checks

### 4.1 Overall Cluster Health

```bash
# Patroni cluster status
pt-list

# Expected output:
# + Cluster: pg-cluster ---+-----------+-----+
# | Member              | Role    | State     | TL | Lag |
# | patroni01.example.com | Leader  | running   |  2 |   0 |
# | patroni02.example.com | Replica | streaming |  2 |   0 |
# | patroni03.example.com | Replica | streaming |  2 |   0 |

# What to watch for:
# - State: running (Leader) / streaming (Replica) - any other value signals a problem
# - TL: must be the same on all nodes
# - Lag: must be 0 or low on the replicas (MB)
```

### 4.2 etcd Health

```bash
etcd-health      # Status of all members
etcd-members     # Member list and Raft roles
```

### 4.3 Replication Lag

```bash
pg-repl-status   # Alias (run on the primary)

# Manual (a bare 'psql -U postgres' from root gets a PEER rejection - the OS user
# must be postgres):
sudo -u postgres psql -c "
SELECT client_addr, state,
       pg_size_pretty(sent_lsn - replay_lsn) AS lag,
       sync_state
FROM pg_stat_replication;"
```

### 4.4 HAProxy and VIP

```bash
ha-backends   # UP/DOWN state of the backends
kl-vip        # Which node holds the VIP
```

### 4.5 Disk Usage

```bash
infra-disk     # Alias

# Manual:
df -h /var/lib/pgsql /var/lib/pgwal /var/lib/etcd
# Warning: take action when usage reaches 80%
```

### 4.6 OOM and System Events

```bash
infra-oom-check     # OOM kill check

# Detailed:
journalctl --since "24 hours ago" | grep -iE "oom|killed process|out of memory"
journalctl --since "24 hours ago" -p crit..emerg
```

### 4.7 PCP Metrics

```bash
# Instantaneous system metrics
pmstat -s 3 -t 2sec

# PostgreSQL metrics (connection count - numbackends per DB)
pminfo -f postgresql.stat.database.numbackends
```

### 4.8 Reading the Health Report Badges (infra_health)

```bash
# Generate the health report (HTML and TXT, written into the reports/ directory)
ansible-playbook playbooks/06-health-report.yml
# or through the master playbook:
ansible-playbook playbooks/patroni-infra-kur.yml --tags health
```

The report (`reports/infra-health-*.html`) contains two checks in the PostgreSQL
section; interpreting the badges correctly is critical for telling a false alarm from a real one.

**Replication Slots (pg_replication_slots) table:**

| Column / Badge | Meaning | Action |
|---------------|--------|---------|
| `aktif` (active; green) | The slot is being consumed by a replica | - |
| `pasif` (inactive; yellow) | The slot is not being consumed - it accumulates WAL (up to the `max_slot_wal_keep_size` ceiling) | If the replica is down, bring it back; if permanent, remove the slot |
| `wal_status: reserved` / `extended` (green) | The WAL the slot needs is guaranteed | - |
| `wal_status: unreserved` (yellow) | The slot is approaching the `max_slot_wal_keep_size` ceiling | Investigate the replica's lag/connection (section 18.2) |
| `wal_status: lost` (red) | The WAL the slot needs has been removed - the slot is broken | A replica reinit is required (section 7.5) |
| `Tutulan WAL` (retained WAL) | Amount of WAL kept on the primary because of the slot | Inactive slot + growing value = risk of the disk filling up (section 18.9) |

**WAL Archiver (pg_stat_archiver) badge:**

| Badge | Meaning | Action |
|-------|--------|---------|
| `ok` (green) | `failed_count=0`, the chain is intact | - |
| `ok-gecmis-hata` ("ok - past failure", green) | The chain is healthy RIGHT NOW; the counter holds failures left over from the past | **No action required** (see below) |
| `fail` (red) | The archive chain is broken RIGHT NOW (the last failure is newer than the last success) | Check access to the pgBackRest repo (section 16.4) |
| `off` (yellow) | Archiving is disabled - no PITR | Expected state in an architecture without backups |

**Why "ok - past failure" is NOT a false alarm:** `pg_stat_archiver.failed_count`
is a CUMULATIVE counter - transient errors during installation stay in the counter
forever. In a fresh installation these failures always occur: the cluster starts with
archiving on in stage `01`, while the pgBackRest stanza is created in stage `08`; every
archive attempt in between fails (36 and 39 failed attempts were counted in the two fresh
lab installations; the number did not grow after the stanza was created). The health
report explains this under the badge with the note "Beklenen durum, işlem gerekmez"
(expected state, no action required). For this reason the health decision is made not from the
counter but by a **time comparison**: the state counts as `fail` only if
`last_failed_time > last_archived_time` (that is, if the most recent attempts are still
failing). If there has been a successful archive after the last failure, the system has
recovered by itself - do not try to reset the counter (see section 18.13).

---

## 5. Linux Service Management

### 5.1 Basic systemctl Commands

```bash
# Status (detailed - including cgroup limits)
systemctl status patroni
systemctl status etcd
systemctl status haproxy
systemctl status keepalived
systemctl status pgbouncer pgbouncer-ro

# Control
systemctl start|stop|restart|reload patroni

# Reload (without dropping connections - supported by HAProxy and PgBouncer)
systemctl reload haproxy
systemctl reload pgbouncer
systemctl reload pgbouncer-ro

# Boot
systemctl enable|disable patroni

# Use in scripts
systemctl is-active patroni && echo "running" || echo "stopped"
```

> **WARNING:** `systemctl stop|restart patroni` - triggers a failover on the LEADER node (write outage; see section 5.3). `systemctl stop|restart` of `etcd`, `haproxy`, `keepalived`, `pgbouncer`, `pgbouncer-ro` - loss of a DCS member, dropped client connections or a VIP move; impact not measured. Do not run on a live system without approval.

### 5.2 systemd Journal

```bash
# Last N lines
journalctl -u patroni -n 100

# Live follow
journalctl -u patroni -f

# Time range
journalctl -u patroni --since "2026-06-28 08:00" --until "2026-06-28 09:00"

# Errors and above only
journalctl -u patroni -p err

# Multiple services
journalctl -u patroni -u etcd -f

# Since boot
journalctl -u patroni -b

# Disk usage
journalctl --disk-usage

# Clean-up (older than 30 days)
journalctl --vacuum-time=30d
journalctl --vacuum-size=500M
```

### 5.3 Drop-in Files

```bash
# Show the existing drop-ins
ls /etc/systemd/system/patroni.service.d/
# OOM protection: oom-protect.conf
# etcd ExecStart enforcement: override.conf

# Add a new drop-in (without modifying the existing unit)
mkdir -p /etc/systemd/system/patroni.service.d/
cat > /etc/systemd/system/patroni.service.d/custom.conf << 'EOF'
[Service]
Environment="PATRONI_SCOPE=pg-cluster"
EOF
systemctl daemon-reload && systemctl restart patroni
# CAUTION: 'systemctl restart patroni' on the LEADER node triggers a failover!
# First do a planned handover with 'patronictl switchover --leader <this-node> --force'.
# If it is only a patroni.yml config change, a restart is NOT needed:
# 'systemctl reload patroni' (SIGHUP) applies it without interruption.
```

### 5.4 Systemd Timers (Scheduled Jobs)

systemd timers replace cron; they offer journal integration and dependency management.

```bash
# List the existing timers
systemctl list-timers

# Check the etcd snapshot cron (installed by ansible)
crontab -u etcd -l

# Manual test run of the cron job
# NOTE: in an interactive shell the ETCDCTL_* env variables are exported; if they
# remain alongside the flags, etcdctl 3.6+ stops with a "conflicting environment variable" error.
# Run it in a clean environment with env -i (identical to the environment cron sees):
env -i su -s /bin/bash etcd -c "etcdctl \
  --endpoints=https://10.20.0.54:2379 \
  --cacert=/etc/etcd/tls/ca.crt --cert=/etc/etcd/tls/server.crt --key=/etc/etcd/tls/server.key \
  snapshot save /backup/etcd-test.db"
# With infra_ssl_tls: disable: the scheme is http, the certificate flags are unnecessary
```

> **WARNING:** `etcdctl snapshot save` - generates disk IO on the etcd member (etcd is sensitive to disk latency); impact not measured. Do not run on a live system without approval.

Custom timer example (weekly VACUUM ANALYZE):

```bash
# /etc/systemd/system/pg-weekly-vacuum.service
cat > /etc/systemd/system/pg-weekly-vacuum.service << 'EOF'
[Unit]
Description=PostgreSQL Weekly VACUUM ANALYZE

[Service]
Type=oneshot
User=postgres
ExecStart=/usr/pgsql-18/bin/psql -c "VACUUM ANALYZE;"
EOF

# /etc/systemd/system/pg-weekly-vacuum.timer
cat > /etc/systemd/system/pg-weekly-vacuum.timer << 'EOF'
[Unit]
Description=Weekly PostgreSQL VACUUM ANALYZE
After=patroni.service

[Timer]
OnCalendar=Sun 03:00:00
Persistent=true

[Install]
WantedBy=timers.target
EOF

systemctl enable --now pg-weekly-vacuum.timer
systemctl list-timers pg-weekly-vacuum.timer
```

> **WARNING:** A scheduled database-wide `VACUUM ANALYZE` - scans all tables and generates heavy disk IO; impact not measured. Do not schedule `VACUUM FULL`: it takes an exclusive lock (section 6.8). Do not enable on a live system without approval.

### 5.5 Changing the NTP (chrony) and DNS (resolver) settings

Time sources and DNS servers are managed **from a single place**: in `inventory/group_vars/all/vars.yml`,
`ntp_servers` (at least 3 recommended) + `ntp_minsources`, `dns_servers` + `dns_search`
(+ `resolver_dogrulama_adi`, the name used to verify the resolver). Do not edit `chrony.conf` / `nmcli` by hand on the nodes - the installation and
the playbook below **overwrite** them (hand-written entries are replaced by the role with the
`vars.yml` values).

```bash
# 1) what will change (writes nothing)
ansible-playbook -i inventory/infra.yml playbooks/21-zaman-ve-dns.yml --check --diff
# 2) safe order: first the backup node, then the LBs and replicas, the leader last
ansible-playbook -i inventory/infra.yml playbooks/21-zaman-ve-dns.yml --limit patroni-backup.example.com
ansible-playbook -i inventory/infra.yml playbooks/21-zaman-ve-dns.yml --limit 'haproxy01,haproxy02,<replicas>'
ansible-playbook -i inventory/infra.yml playbooks/21-zaman-ve-dns.yml --limit <leader>
# 3) second-run proof: changed=0
ansible-playbook -i inventory/infra.yml playbooks/21-zaman-ve-dns.yml
```

Safeguards: on the leader the offset is measured with `chronyd -Q`; if it is > 1 s, chronyd is not restarted (a SORUN ("problem") line;
`-e chrony_leader_force=true` only in a maintenance window). If `resolver_dogrulama_adi` does not resolve after the DNS
settings are written, the old DNS is written back and the task fails. A source count that falls below `minsources` is
reported as SORUN (`chronyc sources -v`: `x` falseticker, `~` unstable, `?` insufficient samples).

> **WARNING:** `playbooks/21-zaman-ve-dns.yml` - restarts `chronyd` and rewrites the DNS settings; a clock step on the leader can cause a watchdog reset (section 7.9a), and `-e chrony_leader_force=true` disables this safeguard. The impact beyond the safeguards above was not measured. Do not run on a live system without approval; start with `--check --diff`.

Manual check:

```bash
chronyc -n sources            # 3 sources; one '*' (selected), the others '+'/'-'
grep -E '^(server|minsources)' /etc/chrony.conf
grep -E '^(nameserver|search)' /etc/resolv.conf
nmcli -g ipv4.dns,ipv4.dns-search,ipv4.ignore-auto-dns con show eth0
```

---

## 6. PostgreSQL 18 Administration

### 6.1 Connecting

```bash
# Primary via the VIP (PgBouncer pool)
psql -h 10.10.0.43 -p 6432 -U postgres

# Replica via the VIP
psql -h 10.10.0.43 -p 6433 -U postgres

# Directly to a Patroni node (development/debug)
psql -h 10.10.0.44 -p 5432 -U postgres

# With aliases
pg-primary   # Primary psql
pg-replica   # Replica psql
```

### 6.2 PostgreSQL 18 New Features - Administration Commands

```sql
-- io_method check
SHOW io_method;        -- io_uring | worker | sync

-- WAL compression
SHOW wal_compression;  -- lz4 | pglz | zstd | off

-- WAL summarisation status (incremental backup)
SHOW summarize_wal;
SELECT * FROM pg_stat_recovery_prefetch;

-- Huge pages status
SHOW huge_pages;
SELECT name, setting FROM pg_settings WHERE name LIKE '%huge%';

-- ALTER SYSTEM restriction
SHOW allow_alter_system;

-- pg_stat_io (PG 16+, extended in PG 18)
SELECT backend_type, object, context, reads, writes,
       pg_size_pretty(read_bytes) AS read_bytes,
       pg_size_pretty(write_bytes) AS write_bytes
FROM pg_stat_io
WHERE reads > 0 OR writes > 0
ORDER BY reads + writes DESC;

-- WAL statistics (PG 18: generation counters only;
-- wal_write/wal_sync + their timings moved to pg_stat_io in PG 17)
SELECT wal_records, wal_fpi, wal_bytes, wal_buffers_full, stats_reset
FROM pg_stat_wal;
```

### 6.3 Basic Administration Queries

```sql
-- Version and build information
SELECT version();

-- Current configuration
SELECT name, setting, unit, context
FROM pg_settings
WHERE name IN ('shared_buffers','work_mem','io_method','wal_compression',
               'huge_pages','max_connections','summarize_wal');

-- Connection state
SELECT count(*), state FROM pg_stat_activity GROUP BY state;

-- Active long-running queries (>10s)
SELECT pid, now() - query_start AS duration, query, state, client_addr
FROM pg_stat_activity
WHERE now() - query_start > interval '10 seconds'
  AND state != 'idle'
ORDER BY duration DESC;

-- Locks
SELECT pid, wait_event_type, wait_event, query
FROM pg_stat_activity WHERE wait_event IS NOT NULL;

-- Database sizes
SELECT datname, pg_size_pretty(pg_database_size(datname))
FROM pg_database ORDER BY pg_database_size(datname) DESC;

-- Replication status (on the Primary)
SELECT client_addr, state, pg_size_pretty(sent_lsn-replay_lsn) AS lag, sync_state
FROM pg_stat_replication;

-- Recovery status (on a Replica)
SELECT pg_is_in_recovery(),
       now() - pg_last_xact_replay_timestamp() AS replication_delay;
```

### 6.4 Changing Parameters (Through Patroni)

In a Patroni cluster `postgresql.conf` is not edited directly - everything goes through the DCS:

```bash
pt-config-edit                       # Edit
pt-list                              # Is there a pending restart?
patronictl -c /etc/patroni/patroni.yml reload pg-cluster      # A reload is enough
patronictl -c /etc/patroni/patroni.yml restart pg-cluster --scheduled now  # Restart
```

> **WARNING:** `patronictl restart pg-cluster` - restarts the PostgreSQL instances in the cluster; open connections are dropped and writes stop while the leader restarts (duration not measured in this document). Do not run on a live system without approval; see section 7.6 for the order.

```bash
# Which parameters need a restart, and which a reload?
sudo -u postgres psql -c "
SELECT name, context FROM pg_settings
WHERE context = 'postmaster'    -- restart required
ORDER BY name;" | head -20
```

> **For permanent/bulk changes:** a change made by hand with `pt-config-edit` is
> NOT reflected in `vars.yml` - drift appears on the next installation run. The source
> of truth is `inventory/group_vars/all/vars.yml`; make the change there and
> apply it to the running cluster with `10-dcs-guncelle.yml` (see section 17.5).

### 6.5 pg_hba.conf Management

`pg_hba.conf` is managed through the Patroni DCS - the file is not edited directly.

```bash
# Show the current hba configuration
patronictl -c /etc/patroni/patroni.yml show-config | grep -A 30 pg_hba

# pg_hba change - through the DCS
pt-config-edit
```

```yaml
# pg_hba example inside edit-config:
bootstrap:
  dcs:
    postgresql:
      pg_hba:
        - local  all          postgres                     peer
        - local  all          all                          scram-sha-256
        - host   all          all         127.0.0.1/32     scram-sha-256
        - host   replication  replicator  10.20.0.0/24  scram-sha-256
        - host   all          appuser     10.10.0.0/23   scram-sha-256
        # !! "host all all 0.0.0.0/0 trust" MUST NOT be present - security hole
```

```bash
# A reload is enough for pg_hba (no restart needed)
patronictl -c /etc/patroni/patroni.yml reload pg-cluster

# Verify that the change has been applied
sudo -u postgres psql -c "SELECT * FROM pg_hba_file_rules;" | head -20
```

### 6.6 User Management

```sql
-- Create an application user
CREATE USER appuser WITH PASSWORD 'GuvenliParola123!'
  NOSUPERUSER NOCREATEDB NOCREATEROLE CONNECTION LIMIT 100;

-- Create a read-only role and grant it
CREATE ROLE readonly;
GRANT CONNECT ON DATABASE mydb TO readonly;
GRANT USAGE ON SCHEMA public TO readonly;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO readonly;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT ON TABLES TO readonly;
GRANT readonly TO appuser;

-- Replication user (Patroni creates it automatically, but it can also be done by hand)
CREATE USER replicator WITH REPLICATION PASSWORD 'ReplicatorParola!';

-- Change a password (enforce scram-sha-256)
ALTER USER appuser PASSWORD 'YeniGuvenliParola!';

-- List the users
\du
SELECT rolname, rolsuper, rolcreatedb, rolcreaterole, rolvaliduntil, rolconnlimit
FROM pg_roles WHERE rolcanlogin ORDER BY rolname;
-- (the pg_user view does NOT have the usecreaterole/connlimit columns)

-- Number of open connections per user
SELECT u.usename, u.valuntil, COALESCE(s.baglanti, 0) AS baglanti
FROM pg_user u
LEFT JOIN (SELECT usename, count(*) AS baglanti
           FROM pg_stat_activity GROUP BY usename) s USING (usename);

-- Drop a user (close the connections first)
SELECT pg_terminate_backend(pid)
FROM pg_stat_activity WHERE usename = 'eski_kullanici';
DROP USER eski_kullanici;
```

> **WARNING:** `pg_terminate_backend()` / `DROP USER` - cuts the user's open connections and in-flight transactions; `DROP USER` cannot be undone. Do not run on a live system without approval.

### 6.7 Database Management

```sql
-- Create a database
CREATE DATABASE mydb
  OWNER appuser
  ENCODING 'UTF8'
  LC_COLLATE 'en_US.UTF-8'
  LC_CTYPE   'en_US.UTF-8'
  TEMPLATE template0;

-- Grant privileges
GRANT ALL PRIVILEGES ON DATABASE mydb TO appuser;

-- Create a schema
\c mydb
CREATE SCHEMA IF NOT EXISTS app AUTHORIZATION appuser;

-- Restrict connections to the database (maintenance mode)
UPDATE pg_database SET datallowconn = false WHERE datname = 'mydb';

-- Close the existing connections
SELECT pg_terminate_backend(pid)
FROM pg_stat_activity
WHERE datname = 'mydb' AND pid <> pg_backend_pid();

-- Drop a database
DROP DATABASE mydb;

-- Rename
ALTER DATABASE oldname RENAME TO newname;

-- Connection limit
ALTER DATABASE mydb CONNECTION LIMIT 50;

-- Table sizes (top 10)
SELECT schemaname, tablename,
       pg_size_pretty(pg_total_relation_size(schemaname||'.'||tablename)) AS total_size,
       pg_size_pretty(pg_relation_size(schemaname||'.'||tablename)) AS table_size,
       pg_size_pretty(pg_indexes_size(schemaname||'.'||tablename)) AS index_size
FROM pg_tables
WHERE schemaname NOT IN ('pg_catalog','information_schema')
ORDER BY pg_total_relation_size(schemaname||'.'||tablename) DESC
LIMIT 10;
```

> **WARNING:** `DROP DATABASE` - deletes the database irreversibly (data loss). `UPDATE pg_database SET datallowconn = false` and `pg_terminate_backend()` - block new connections to the database and cut open connections and in-flight transactions (application outage). Do not run on a live system without approval.

### 6.8 VACUUM and ANALYZE

```sql
-- Monitor autovacuum status
SELECT schemaname, relname,
       n_dead_tup, n_live_tup,
       round(n_dead_tup::numeric/(n_live_tup+n_dead_tup+1)*100,1) AS dead_pct,
       last_autovacuum, last_autoanalyze
FROM pg_stat_user_tables
ORDER BY n_dead_tup DESC
LIMIT 20;

-- Manual vacuum (does not lock the table)
VACUUM VERBOSE ANALYZE public.my_table;

-- FULL vacuum (takes an exclusive lock - be careful)
VACUUM FULL public.my_table;

-- List long-running queries (is VACUUM being blocked?)
SELECT pid, now() - query_start AS duration, query, state
FROM pg_stat_activity
WHERE state != 'idle'
ORDER BY duration DESC LIMIT 10;
```

```bash
# Is autovacuum enabled?
sudo -u postgres psql -c "SHOW autovacuum;"

# Autovacuum workload
sudo -u postgres psql -c "
SELECT pid, datname, usename, application_name, state, query
FROM pg_stat_activity
WHERE application_name LIKE '%autovacuum%';" 
```

### 6.9 Terminating Long-Running Queries

```sql
-- Queries running for more than 10 minutes
SELECT pid, usename, now() - query_start AS duration, query, state, client_addr
FROM pg_stat_activity
WHERE now() - query_start > interval '10 minutes'
  AND state != 'idle'
ORDER BY duration DESC;

-- Cancel the query (SIGINT - stops only the query, the connection stays)
SELECT pg_cancel_backend(12345);

-- Close the connection entirely (SIGTERM)
SELECT pg_terminate_backend(12345);

-- Clean up idle connections (idle for more than 1 hour)
SELECT pg_terminate_backend(pid)
FROM pg_stat_activity
WHERE state = 'idle'
  AND now() - state_change > interval '1 hour';
```

> **WARNING:** `pg_cancel_backend()` / `pg_terminate_backend()` - cancels the running query / cuts the connection (the transaction is rolled back); the bulk `idle` clean-up also closes the connections of connection pools, and its impact on the application was not measured. Do not run on a live system without approval.

---

## 7. Patroni Administration

### 7.1 Basic patronictl Commands

```bash
# With aliases (all patronictl commands)
pt-list                              # Cluster status
pt-config-show                            # DCS configuration
pt-config-edit                       # Edit the configuration
pt-history                           # Past switchovers/failovers
patronictl -c /etc/patroni/patroni.yml list --member patroni01.example.com
```

### 7.2 Planned Switchover

```bash
pt-list                              # Check the current state
pt-switchover                        # Interactive

# To a specific node
patronictl -c /etc/patroni/patroni.yml switchover pg-cluster \
  --primary patroni01.example.com --candidate patroni02.example.com --force

pt-list                              # Verify
```

**Switchover process:**
1. `pg_ctl stop -m fast` on the primary, which does a clean shutdown
2. The candidate replica is elected leader, a new timeline starts
3. The old primary is cloned as a replica

> **WARNING:** `patronictl switchover` / `pt-switchover` - the primary is stopped; writes are interrupted until the new leader is elected and open connections on the primary are dropped (duration not measured in this document). Do not run on a live system without approval.

### 7.3 Emergency Failover

```bash
pt-list
pt-failover   # Patroni picks the most suitable candidate

# To a specific node
patronictl -c /etc/patroni/patroni.yml failover pg-cluster \
  --primary patroni01.example.com --candidate patroni03.example.com
pt-list && pt-history
```

> **WARNING:** `patronictl failover` / `pt-failover` - forcibly changes the leader; writes are interrupted, connections are dropped, and with asynchronous replication transactions that have not yet reached the candidate can be lost (impact not measured). Do not run on a live system without approval.

### 7.4 Maintenance Mode

```bash
pt-pause             # Stop automatic failover
pt-list              # Should show "paused"
# Maintenance work...
pt-resume            # Resume
```

**Warning:** in `pause` mode no failover happens even if the Leader goes down. Keep it short.

### 7.5 Re-cloning a Replica

```bash
pt-list

# If separate_wal: true, clean the WAL directory
ssh patroni02 "rm -rf /var/lib/pgwal/*"

# Reinit
pt-reinit patroni02.example.com

# Watch the progress
ssh patroni02 "journalctl -u patroni -f"
pt-list
```

> **WARNING:** `rm -rf /var/lib/pgwal/*` + `pt-reinit` (`patronictl reinit`) - DELETES the target member's WAL and data directory, and the member is cloned from the leader from scratch; if run on the wrong node (the leader) it causes data loss. Cloning generates read IO and network load on the leader; impact not measured. Do not run on a live system without approval.

### 7.6 Rolling Restart

```bash
pt-pause

# Start with the replicas
patronictl -c /etc/patroni/patroni.yml restart pg-cluster patroni03.example.com
patronictl -c /etc/patroni/patroni.yml restart pg-cluster patroni02.example.com

# Switchover + Primary restart
pt-switchover
patronictl -c /etc/patroni/patroni.yml restart pg-cluster patroni01.example.com

pt-resume
pt-list
```

> **WARNING:** `patronictl restart` / `pt-switchover` (rolling restart) - PostgreSQL restarts on each member and the connections on that member are dropped; writes are interrupted during the switchover. There is no automatic failover while `pt-pause` is in effect (section 7.4). The impact (duration) was not measured in this document. Do not run on a live system without approval.

**ORDERING RULE - leader FIRST when a controldata-bound parameter is DECREASED:**

The rule "start with the replicas, Primary last" has one EXCEPTION. The following five
parameters are carried to the replicas through WAL/controldata (source: Patroni
`postgresql/config.py effective_configuration`):

```
max_connections, max_prepared_transactions, max_locks_per_transaction,
max_worker_processes, max_wal_senders
```

If one of these parameters is being **DECREASED** (e.g. `max_connections` from 230 to 200):
- As long as the controldata value on the replica stays larger than the DCS value, Patroni
  runs the replica with the OLD (higher) value and sets the `Pending restart` flag.
- This flag CANNOT be CLEARED by restarting the replica **before the leader has restarted
  with the new (lower) value and the `XLOG_PARAMETER_CHANGE` record in the WAL has reached
  the replica**. If you restart the replica first, the flag comes back -
  the replica restarts again and again and the operation times out (section 18.14).
- Correct order: **leader FIRST**, replicas afterwards. For increases and for all other
  parameters the classic order applies: replicas first, leader last.

In the automation this rule is applied by a shared script
(`roles/patroni/files/patroni-rolling-restart.py` - used by both `08-backup.yml` and
`10-dcs-guncelle.yml`): if it detects a decrease it switches to leader-first order,
performs **at most 2 restarts per member** (infinite-loop breaker), waits after each
restart until all members are running/streaming and the flag is cleared,
and exits with a non-zero exit code on failure. Follow the same rule when restarting
by hand:

```bash
# Show the members with the pending-restart flag
pt-list                                   # "Pending restart" column

# Manual, in bulk: this is enough if there is NO decrease (Patroni does not manage the
# order itself - giving the members one by one according to the rule above is safer)
patronictl -c /etc/patroni/patroni.yml restart pg-cluster --pending --force
```

> **WARNING:** `patronictl restart pg-cluster --pending --force` - restarts ALL flagged members without asking for confirmation (including the leader: write outage, dropped connections); impact not measured. Do not run on a live system without approval.

### 7.7 Patroni REST API

```bash
# Node state and role (full JSON)
curl -s --cacert /etc/patroni/tls/ca.crt https://10.10.0.44:8008/patroni | python3 -m json.tool

# Short role check
curl -s --cacert /etc/patroni/tls/ca.crt https://10.10.0.44:8008/patroni | grep -o '"role": "[^"]*"'
curl -s --cacert /etc/patroni/tls/ca.crt https://10.10.0.45:8008/patroni | grep -o '"role": "[^"]*"'
curl -s --cacert /etc/patroni/tls/ca.crt https://10.10.0.46:8008/patroni | grep -o '"role": "[^"]*"'

# HTTP status check (all healthy nodes return 200)
curl -o /dev/null -w "%{http_code}\n" --cacert /etc/patroni/tls/ca.crt https://10.10.0.44:8008/patroni

# All nodes (similar function via alias)
infra-diagnose
```

### 7.8 TTL and Timeout Settings

```bash
pt-config-edit
```

```yaml
bootstrap:
  dcs:
    ttl: 20               # Validity period of the leader lock (s)
    loop_wait: 5          # Patroni control loop
    retry_timeout: 5      # etcd operation timeout
    maximum_lag_on_failover: 1048576  # Max lag (1MB) at failover
    synchronous_mode: quorum          # quorum = majority-acknowledged synchronous replication
```

**Recommended values:**
- The project default (`ttl: 20`, `loop_wait: 5`, `retry_timeout: 5`) is for a cluster on a single network layer (LAN, < 1 ms) and is **not changed** (reason: section 18.17).
- A layout with nodes separated over a WAN (> 10 ms) has not been tested in this project; the impact of these values in such an environment has not been measured.

### 7.9 Watchdog

```bash
lsmod | grep softdog           # Is the module loaded?
ls -la /dev/watchdog           # Does the device exist?
grep -i watchdog /etc/patroni/patroni.yml  # Is Patroni using it?
```

> **Scope warning:** the Patroni watchdog (softdog) is armed **only on the leader**
> and is disarmed at the moment of demote/leader-key release - its purpose is
> to prevent split-brain, NOT to recover a node. A replica or a demoted
> node will never be rebooted by this mechanism.

### 7.9a Watchdog modes and the "full protection" layers

#### What does the watchdog do?

The watchdog is opened **only on the leader**. When Patroni becomes leader it
opens the `/dev/watchdog` device and "feeds" it on every iteration of its loop. If the
Patroni loop stops for any reason (process hang, clock jump, I/O
lock-up, memory pressure) the watchdog is not fed and, after
**`ttl - safety_margin` = 15 s**, it **reboots** the machine.

> **The clock-step threshold is about 10 s, not 15.** Patroni computes the sleep of its loop
> from the wall clock. After a **backward** step of X seconds on the leader, the interval between two feeds
> becomes roughly `loop_wait (5) + X + loop duration`. A backward step exceeding ~10 s therefore
> resets the leader. A forward step shortens the sleep; it is not expected to trigger the watchdog (not measured on the leader). No drill has been run on the leader;
> the laboratory drill was run on a replica.

The purpose in one sentence: **to guarantee that the old leader is definitely
dead before the new leader takes over.** Otherwise two nodes can both say
"I am the leader" and write - split-brain - and the data diverges into two branches.
This is the class of failure that is most expensive to undo.

#### Three modes

| Mode | If the device can be opened | If the device CANNOT be opened | Result |
|---|---|---|---|
| `off` | not used | - | No protection. **Not recommended.** |
| `automatic` | used | Patroni logs a warning and **becomes leader anyway** | Protection can **disappear silently**; nobody notices |
| **`required`** | used | The node **refuses to become leader** | Protection is **guaranteed**; the price is below |

**The price of `required`:** if the device cannot be opened on any of the three nodes, the
cluster is left **leaderless**. A leaderless cluster is not healthy:

- **No UP server remains** in the HAProxy `pg_primary` backend, so **write
  connections** arriving through the VIP **go unanswered**.
- The replicas stay UP in the `pg_replicas` backend, so **read-only** queries
  keep working (`transaction_read_only=on`; a write attempt returns
  `ERROR: cannot execute ... in a read-only transaction`).
- Because no new WAL is generated, replication stops where it is.

Therefore the precondition of the `required` mode is that the presence of the device
**on every node** is verified BEFORE installation: the **GÖZCÜ-01** ("watchdog-01")
gate in `00-preflight.yml` does exactly this (**without opening** the device - opening it starts the counter).

> **Project default: `patroni_watchdog_mode: required`.**
> The software watchdog (softdog) is persistent on every node
> (`/etc/modules-load.d/softdog.conf`), so the risk of being left leaderless
> is reduced to a configuration error, and that too is caught by the
> preflight gate.

#### What "full protection" means - three layers

`required` alone is not "full protection"; the protection is layered:

| Layer | What it catches | What it does NOT catch | In the sample configuration |
|---|---|---|---|
| **1. Software watchdog (softdog)** | Patroni process hangs/dies, the loop stops, clock jump | A complete kernel lock-up, the VM freezing in the hypervisor (the timer stops too) | **Enabled** (`patroni_watchdog_mode: required`) |
| **2. Hardware watchdog** (iTCO / iLO / IPMI / virtual `i6300esb` / VMware vWDT) | Kernel lock-up, VM freeze - a counter **independent** of the operating system | Physical power/network failure (the node is gone anyway in that case) | **Absent** (`self_fencing_hw_watchdog_enabled: false`) |
| **3. Panic sysctls** (`vm.panic_on_oom`, `hung_task_panic`, `softlockup_panic`, `kernel.panic=10`) | Half-dead node: global OOM, hung task, softlockup | The case where the kernel does not respond at all | **Enabled** (`1/1/1/10`) |

**Full protection** means layers 1+2+3 being enabled together. The hardware
watchdog does not require a purchase:

- **Physical server:** `iTCO_wdt` is already present in the chipset; only
  `self_fencing_hw_watchdog_enabled: true` is needed.
- **KVM/QEMU:** a virtual watchdog device is added to the VM definition
  (`-device i6300esb` + `watchdog-action=reset`).
- **VMware:** the vWDT device is enabled.

> **The order matters:** first the device is guaranteed, then you switch
> to `required`. The reverse leaves the cluster leaderless when the device
> cannot be opened. (In this project `required` is the default because
> softdog is guaranteed; the hardware layer is off in the sample inventory and is
> enabled separately depending on the platform - section 7.9c.)

#### DCS or member liveness? - BOTH

A frequently asked question: in Patroni 4, is the leader decision based on the DCS or on
member liveness, and do we have to choose one?

**No choice is made - both work at the same time, in different roles:**

| | Normal operation | When DCS access is CUT |
|---|---|---|
| **DCS (etcd)** | **Primary** mechanism: the leader lock is held here and renewed throughout `ttl` | Unreachable |
| **Member liveness** (`failsafe_mode`) | Not used | **Safety net**: the leader keeps leadership if it can reach **ALL** known members through the REST `/failsafe` endpoint |

In other words, `failsafe_mode` is **not** an alternative decision mechanism that
replaces the DCS; it is only a safety net that comes into play on DCS loss.

- **When off (the default):** if the etcd
  majority is lost, the leader cannot renew its lock and **demotes itself to
  read-only**; the cluster is left leaderless, writes stop. This behaviour is deliberate:
  no split-brain risk is taken without the DCS.
- **When on:** the leader keeps writing as long as it can get a response from
  **all** of the members. If even a single member does not respond it still demotes -
  that is, the rule is conservative.

**When is it turned on?** When a write outage during etcd maintenance or network
fluctuation is unacceptable. The price: because the decision is based on member liveness
instead of the DCS, the safety margin narrows in network-partition scenarios. This is a
separate decision; it must not be turned on before both behaviours have been
measured in a test environment by deliberately bringing down the etcd majority.

### 7.9b Node Self-Fencing (self-reboot of a half-dead node)

In an incident that occurred in the past, a leader that went into global OOM was left
without a watchdog after the demote and stayed hung, half-dead, for ~10.5 hours until a
manual reboot. The `self_fencing` role (01-patroni.yml Play 2d + 02-haproxy.yml
Play 3c - on HAProxy it prevents a half-dead node from holding the VIP hostage)
sets up two independent safety nets:

1. **PID1 hardware watchdog** - iTCO, `/dev/watchdog-hw` mapped by udev
   identity; if PID1 cannot feed it for 60 s, the hardware resets.
2. **Panic sysctls** - global OOM / hung task (300 s) / softlockup
   cause a kernel panic and an automatic reboot after 10 s
   (`/etc/sysctl.d/92-self-fencing.conf`).

```bash
# Status check
systemctl show -p RuntimeWatchdogUSec -p RebootWatchdogUSec   # 1min / 10min
readlink -f /dev/watchdog-hw    # iTCO device (patroni: watchdog1, haproxy: watchdog0)
cat /sys/class/watchdog/$(basename $(readlink -f /dev/watchdog-hw))/state   # active
sysctl vm.panic_on_oom kernel.panic kernel.hung_task_panic \
       kernel.hung_task_timeout_secs kernel.softlockup_panic   # 1 10 1 300 1

# Field test (do it on a REPLICA; on the leader it triggers a failover):
# drive the node into global OOM with a memory-consuming load; the node should
# panic + reboot within ~10 s and rejoin Patroni as a replica.
```

> In performance/resilience tests a deliberate OOM turns into a node
> reboot (`vm.panic_on_oom=1`) - take this into account when planning tests.
> Temporary disable: `sysctl -w vm.panic_on_oom=0` (not persistent;
> the next `self_fencing` run/boot brings it back).

> **WARNING:** The OOM field test (memory-consuming load) - deliberately drives the node into global OOM: the node panics + reboots, and on the leader it triggers a failover. `sysctl -w vm.panic_on_oom=0` - turns off self-fencing on global OOM (the half-dead-node risk returns). Do not run on a live system without approval.

### 7.9c Self-Fencing Platform Compatibility Matrix

The two layers of the role are affected differently by the platform:

- **The panic sysctl layer** (the layer that solves the class of OOM incident in section 7.9b) lives
  entirely inside the kernel - **it works on every platform without any change**.
- **The PID1 hardware watchdog layer** depends on the watchdog device the
  platform offers. With `self_fencing_hw_watchdog_enabled: false` this
  layer can be turned off on its own (the drop-in + udev rule are removed,
  the sysctl layer keeps being installed - two-way convergence).

| Platform | Hardware watchdog | What to do |
|---|---|---|
| KVM/QEMU Q35 | `iTCO_wdt` (emulated) | Default - no change |
| VMware vSphere 7.0+ (VM HW v17+) | vWDT, with the `wdat_wdt` driver | Add vWDT to the VM + identity override (below) |
| VMware vSphere <7 / no vWDT | NONE | `self_fencing_hw_watchdog_enabled: false` + vSphere HA VM Monitoring |
| Physical Intel (chipset TCO) | real `iTCO_wdt` | Usually no change; WDT must be enabled in the BIOS |
| Physical HPE (iLO) | `hpwdt` | Module + identity override; iLO ASR conflict (below) |
| Physical, BMC/IPMI only | `ipmi_watchdog` (NOT VISIBLE in sysfs) | Strategy A/B (below) - the identity method cannot be applied |

On every platform change **verification at the source is mandatory**: the identity strings
can change with the driver version and are confirmed on the target system on installation day -

```bash
grep . /sys/class/watchdog/*/identity     # existing devices + their identities
```

and **the OOM field test is repeated on the new platform** (with systemd-run in the
system slice, with runtime `overcommit=1`, on a REPLICA/BACKUP node).

#### VMware vSphere 7.0+ - vWDT (Virtual Watchdog Timer)

The virtual watchdog device of vSphere 7.0 implements the WDAT/WDRT ACPI
specification; with the `wdat_wdt` driver in RHEL 9 it is visible through
watchdog-core (kernel 4.9 or later). Steps:

1. With the VM powered off, upgrade the **hardware version to at least 17**.
2. In Edit Settings, use Add New Device to add a **Watchdog Timer**. For the start
   option choose **"Start with Guest OS"**. **WARNING:** if "Start with
   BIOS/EFI" is chosen, the watchdog starts running before the guest boots -
   if it is not fed before systemd takes over, the VM is reset in a boot loop.
3. Verification on the target system after boot: `grep . /sys/class/watchdog/*/identity`
   should show `wdat_wdt` (the driver is loaded automatically from ACPI; if it is not,
   `/etc/modules-load.d/wdat_wdt.conf`).
4. Inventory override (`inventory/group_vars/all/vars.yml` or the environment
   file):
   ```yaml
   self_fencing_hw_identity: wdat_wdt
   ```
5. Run the playbooks (`--tags self_fencing`) - the role's assert verifies the device
   and the `state=active` status; then run the OOM field test.
6. As an additional layer, turn on **VM Monitoring under vSphere HA** (when the VMware Tools
   heartbeat + I/O activity stop, ESXi resets the VM - the hypervisor-side
   complement of the PID1 layer).

#### VMware vSphere <7 - no vWDT

A hardware watchdog cannot be set up from inside the guest (VMware does not
emulate iTCO/i6300esb). What to do:

```yaml
self_fencing_hw_watchdog_enabled: false   # panic sysctl layer only
```

- OOM / hung-task / softlockup incidents are still caught by the panic
  sysctls (the incident described in section 7.9b was in this class).
- Compensating for a **full freeze** (the case where not even the kernel can run) is
  left to the hypervisor: **VM Monitoring** (Tools heartbeat) under vSphere HA must be turned on.
- Patroni's softdog (leader fencing) is not affected - it is software-based.

#### Physical HPE - iLO watchdog (`hpwdt`)

`hpwdt` uses the watchdog-core framework, so it is visible in sysfs and the identity
method works:

1. `modprobe hpwdt` + persistence: `/etc/modules-load.d/hpwdt.conf`.
2. Read the identity ON THE TARGET SYSTEM (it varies by version):
   run `grep . /sys/class/watchdog/*/identity` and write the resulting string verbatim
   into the `self_fencing_hw_identity` value.
3. **iLO ASR conflict:** iLO's own Automatic Server Recovery
   timer also resets the server. If both are enabled, the timeout
   hierarchy must be chosen deliberately (e.g. ASR 10 min > RuntimeWatchdogSec
   60 s) or only one of them should be used - two independent reset
   decisions must not race on the same failure.
4. If kdump is in use, the `hpwdt` pretimeout/NMI parameters
   (`allow_kdump`) are evaluated separately.

#### Physical, BMC/IPMI only - `ipmi_watchdog`

**Critical limitation:** `ipmi_watchdog` does NOT USE the watchdog-core framework
(old-style misc driver): it is not visible in `/sys/class/watchdog`, the identity
udev mapping cannot be applied, and it only offers `/dev/watchdog` (10,130) -
therefore **it conflicts with softdog for the same device number**: if softdog
is loaded, `ipmi_watchdog` cannot register (and vice versa).

- **Strategy A - Patroni nodes (recommended):** use `ipmi_watchdog`
  instead of softdog; Patroni's `/dev/watchdog` is bound to real
  hardware and leader fencing becomes STRONGER than with softdog (the BMC
  resets even if the kernel freezes completely):
  1. Skip/condition the softdog tasks in `roles/common` in this environment
     (if softdog is loaded it must be removed first: `modprobe -r softdog`).
  2. `/etc/modprobe.d/ipmi_watchdog.conf`:
     `options ipmi_watchdog timeout=45 action=reset start_now=0 nowayout=0`
     (timeout consistent with the Patroni ttl) + `/etc/modules-load.d/` persistence.
  3. The udev ownership rule already grants access to postgres through the
     `KERNEL=="watchdog"` pattern (60-watchdog-postgres.rules) - no change needed.
  4. PID1 layer: `self_fencing_hw_watchdog_enabled: false` (the device is
     single-open and Patroni is using it; the panic sysctl layer stays).
- **Strategy B - nodes without Patroni (LB):** `/dev/watchdog` is free;
  it can be given directly to PID1:
  ```yaml
  self_fencing_hw_device_path: /dev/watchdog   # identity mode is skipped
  ```
  (In this mode the role skips the sysfs `state` verification - only the PID1
  RuntimeWatchdogUSec check is performed.)
- In both strategies the watchdog action on the BMC side must be verified
  to be `Hard Reset`: `ipmitool mc watchdog get`.
- **These strategies have NOT BEEN TESTED** (the project has been verified in a
  virtual laboratory environment only) - on the first physical installation the OOM field test + the full-freeze test
  (`echo c > /proc/sysrq-trigger`, from the console) are mandatory.

> **WARNING:** `echo c > /proc/sysrq-trigger` - crashes the kernel IMMEDIATELY (the node goes down/reboots; failover on the leader). `modprobe -r softdog` and watchdog module changes - impact on a running Patroni node unknown/not measured. Do not run on a live system without approval.

---

## 8. etcd Management

### 8.1 Health Check

```bash
etcd-health    # Health status of all members (alias)
etcd-members   # Member list and leader information

# Manual:
etcdctl \
  --endpoints="$ETCD_ENDPOINTS" \
  endpoint status --write-out=table
```

### 8.2 Inspecting the Patroni Keys

```bash
etcd-leader-key    # Alias

# Manual:
etcdctl \
  --endpoints="$ETCD_ENDPOINTS" \
  get /service/pg-cluster/leader

etcdctl \
  --endpoints="$ETCD_ENDPOINTS" \
  get /service/pg-cluster/ --prefix --keys-only
```

### 8.3 Snapshot Backup

```bash
etcd-snapshot    # Alias (manual on-demand backup)

# Manual:
etcdctl \
  --endpoints="$ETCD_ENDPOINTS" \
  snapshot save /backup/etcd-$(date +%F-%H%M).db

# Verification
etcdutl snapshot status /backup/etcd-<date>.db --write-out=table   # (etcdctl 3.6+: there is no "snapshot info" - use `etcdutl`)

# See the automatic cron status
crontab -u etcd -l
```

### 8.4 Compaction and Defrag

```bash
# Get the revision
LATEST_REV=$(etcdctl \
  --endpoints="$ETCD_ENDPOINTS" \
  endpoint status --write-out=json | \
  python3 -c "import sys,json; print(json.load(sys.stdin)[0]['Status']['header']['revision'])")

# Compaction
etcdctl \
  --endpoints="$ETCD_ENDPOINTS" \
  compact $LATEST_REV

# Defrag (separately for each member)
for ep in https://10.20.0.54:2379 https://10.20.0.55:2379 https://10.20.0.56:2379; do
  echo "Defrag: $ep"
  etcdctl --endpoints=$ep defrag
done
```

**Note:** Run a monthly defrag once the etcd DB exceeds 100MB.

> **WARNING:** `etcdctl defrag` - while the defrag runs, the etcd member concerned holds requests back; the impact on
> Patroni's DCS access was not measured in this environment (impact unknown). `etcdctl compact` deletes old revisions
> irreversibly. Process the members one at a time. Do not run on a live system without approval.

### 8.5 etcd Member Management

**Attention:** Removing and adding members affects the majority. In a 3-member cluster work on only one member at
a time. Order matters: the member is removed from the cluster **first**, **then** its data directory is moved
aside. If a member that was not removed is started with an empty data directory, etcd crashes with
`tocommit(...) is out of range [lastIndex(0)]` and enters a restart loop (observed in the lab).

> **WARNING:** `etcdctl member remove` - changes membership permanently; with a wrong ID a healthy member is removed
> and the majority is lost (writes stop). `systemctl stop etcd` - the member stops. `mv /var/lib/etcd/member ...` -
> the etcd data on that node is taken out of service. In the lab (2026-12-08, etcd database under 1 MB) the whole
> operation took under 1 second with no interruption of the database service. Do not run on a live system without
> approval.

```bash
# Member list (ID, STATUS, NAME, PEER ADDRS)
etcdctl --endpoints="$ETCD_ENDPOINTS" member list --write-out=table

# Step 1: stop the service on the node of the broken member
ssh patroni03 "systemctl stop etcd; systemctl reset-failed etcd"

# Step 2: on a healthy node remove the member (hex ID, through the two healthy endpoints)
etcdctl --endpoints=https://10.20.0.54:2379,https://10.20.0.55:2379 member remove <ID>

# Step 3: on the node of the broken member move the data directory out of /var/lib/etcd (no deletion)
ssh patroni03 'mv /var/lib/etcd/member /var/lib/etcd-member.onceki-$(date +%Y%m%d-%H%M)'

# Step 4: add the member again (name: the name value in that node's /etc/etcd/etcd.conf, the node's full name)
etcdctl --endpoints=https://10.20.0.54:2379,https://10.20.0.55:2379 \
  member add patroni03.example.com --peer-urls=https://10.20.0.56:2380

# Step 5: start the member (etcd.conf must have initial-cluster-state: existing)
ssh patroni03 "systemctl start etcd"

# Step 6: verify (three endpoints healthy, three members started)
etcdctl --endpoints="$ETCD_ENDPOINTS" endpoint health
etcdctl --endpoints="$ETCD_ENDPOINTS" member list --write-out=table
```

Details and failure cases: [etcd-aksaklik-giderme-proseduru.md](etcd-aksaklik-giderme-proseduru.md) section 7.5.

### 8.6 etcd Configuration Summary

```bash
# Current configuration
cat /etc/etcd/etcd.conf

# systemd override (forces the ExecStart command)
cat /etc/systemd/system/etcd.service.d/override.conf
```

### 8.7 Version and Upgrade Policy

The installation is pinned to the **etcd 3.7** series (`pkg_version_pins.etcd: "3.7"`);
new installations install 3.7 directly. The "install 3.6 first, then upgrade" method
is **wrong** for a new installation - the upgrade procedure is only for existing
clusters and brings a mixed-version window, a snapshot backup and
irreversibility; none of these has any benefit on a fresh cluster.

> WARNING: **No way back.** Once all members have moved to v3.7 it is **not possible** to go
> back by replacing the binary with the old version. The only recovery path is
> **restoring from the snapshot** taken before the upgrade (section 8.3).

```bash
# Compare the installed version with the declared series (on every node)
rpm -q etcd
python3 -c "import json;d=json.load(open('/etc/patroni-kurulum/stack.json'));print(d)" 2>/dev/null

# Drift audit for the whole environment (from the controller)
ansible-playbook playbooks/13-stack-manifest.yml
```

Changing the series is a **deliberate** decision: first laboratory validation,
then `pkg_version_pins` + `expected_pkg_major_versions` are updated together
and a new release is cut. Drift caused by a later `dnf update` on a running
system is shown by the **PKG-01** row of the health report.

---

## 9. HAProxy Management

> **Package version - HAProxy 3.4 series (pgdg-rhel9-extras).** HAProxy is
> installed from the **3.4** series of the `pgdg-rhel9-extras` repository
> instead of 2.4.17 from AppStream. The series
> is **pinned** with `pkg_version_pins.haproxy: "3.4"` (`3.4.4` in the laboratory installation), so
> `dnf` cannot jump to 4.x on its own. The 3.4 series brings two operational
> differences; both are handled in the project:
> - The **chroot** directory `/var/lib/haproxy` is created with mode **0700**, so the systemd unit
>   needs **`CAP_DAC_READ_SEARCH`** in `CapabilityBoundingSet`. If it is missing:
>   `[ALERT] Cannot chroot(/var/lib/haproxy)` appears, the service becomes `failed` and VIP:5432 goes down.
> - `haproxy.cfg` must not contain the **`daemon`** directive (it conflicts with the
>   systemd `-Ws` master-worker mode).
> The series pin is applied by the installation itself (`pkg_version_pins`); drift
> is reported on every run by the **PKG-01** health check. Restricting it additionally
> on the repository side (e.g. a Satellite Content View) is optional.

### 9.1 Service Control

```bash
ha-status     # Alias: systemctl status haproxy
ha-reload     # Reload without dropping connections
ha-backends   # Backend UP/DOWN status

# Validate the configuration (before a reload)
haproxy -c -f /etc/haproxy/haproxy.cfg
```

### 9.2 Stats Socket

```bash
ha-info          # General status + CurrConns (active connections)
ha-backends      # Backend status (alias)

# Manual CSV:
echo "show stat" | socat stdio /var/run/haproxy/admin.sock | \
  cut -d',' -f1,2,18,19 | grep -E "pg_primary|pg_replicas"
```

### 9.3 Stats Web Panel

```
https://10.10.0.43:7000/   (user: admin - http if TLS is disabled)
```

### 9.4 Backend Server Control

```bash
# Take out of the backend for maintenance
ha-disable-server pg_primary patroni01

# Put back
ha-enable-server pg_primary patroni01

# Status
ha-backends | grep patroni01
```

> **WARNING:** `ha-disable-server` - takes the server out of the HAProxy backend; if the server that is currently primary is
> taken out of `pg_primary`, the write endpoint (VIP:5432) cannot serve. The impact on open connections was not measured. Do not run on a live system without approval.

### 9.5 Health Check Logic

Every Patroni node always returns **HTTP 200** on the `/patroni` endpoint. The role information is carried in the `"role"` field of the HTTP response body:

```
/patroni endpoint: HTTP 200 (always, all healthy nodes)
  body: {"state":"running","role":"primary",...}  (primary)
  body: {"state":"running","role":"replica",...}  (replica)

pg_primary backend:  UP/DOWN from /patroni and a body match on "role\":\"primary\""
pg_replicas backend: UP/DOWN from /patroni and a body match on "role\":\"replica\""
```

**Why `/patroni`?** With the `/master` + `/replica` approach every node returns 503 in one of the backends. HAProxy closes the connection with a TCP RST on a failed check; Patroni gets a `ConnectionResetError` while trying to send the body. Since the `/patroni` endpoint returns HTTP 200 on every node, Patroni always sends the full body + FIN and HAProxy answers with FIN - no RST ever occurs.

Direct test:
```bash
# Full response (role + state)
curl -s --cacert /etc/patroni/tls/ca.crt https://10.10.0.44:8008/patroni | python3 -m json.tool

# Short check
curl -s --cacert /etc/patroni/tls/ca.crt https://10.10.0.44:8008/patroni | grep -o '"role": "[^"]*"'
curl -s --cacert /etc/patroni/tls/ca.crt https://10.10.0.45:8008/patroni | grep -o '"role": "[^"]*"'
curl -s --cacert /etc/patroni/tls/ca.crt https://10.10.0.46:8008/patroni | grep -o '"role": "[^"]*"'
```

### 9.6 HAProxy Configuration

```bash
# View the configuration file
cat /etc/haproxy/haproxy.cfg
```

Critical configuration sections (abridged excerpt - the `maxconn` quotas and the
`check-ssl verify required ca-file /etc/haproxy/tls/ca.crt verifyhost <FQDN>` options
added to the `server` lines when TLS is enabled are not shown):

```haproxy
global
    maxconn 4000               # auto_tune: nbthread x 2000
    nbthread 2                 # auto_tune: max(2, min(8, vCPU/4))
    log /dev/log local0
    chroot /var/lib/haproxy
    stats socket /run/haproxy/admin.sock mode 660 level admin expose-fd listeners
    user haproxy
    group haproxy
    hard-stop-after 8h         # maximum lifetime of the old worker after a reload
    # NO 'daemon': the systemd unit starts haproxy with -Ws (master-worker)

defaults
    mode tcp
    option tcplog
    option tcpka               # dead peers are detected by kernel TCP keepalive
    timeout connect 5s
    timeout client  8h         # so that silent long DB operations (CREATE INDEX, pg_dump) are not cut
    timeout server  8h
    timeout check   2s
    timeout queue   5s
    retries 3

frontend pgb_write             # PgBouncer write pool - 127.0.0.1 only
    bind 127.0.0.1:15432
    default_backend pg_primary

frontend pg_write              # direct clients (small quota)
    bind *:5432
    default_backend pg_primary

frontend pgb_read              # PgBouncer read pool - 127.0.0.1 only
    bind 127.0.0.1:15433
    default_backend pg_replicas

frontend pg_read               # direct clients (small quota)
    bind *:5433
    default_backend pg_replicas

# /patroni returns HTTP 200 on every node; UP/DOWN decided by the "role" (and "state") field in the body
backend pg_primary
    balance first
    option httpchk
    http-check send meth GET uri /patroni ver HTTP/1.1 hdr Connection close
    http-check expect min-recv -1 string "role\": \"primary\""
    http-check expect min-recv -1 string "state\": \"running\""
    server patroni01 10.10.0.44:5432 check port 8008 inter 500ms downinter 250ms fastinter 250ms rise 1 fall 2 on-marked-down shutdown-sessions
    server patroni02 10.10.0.45:5432 check port 8008 inter 500ms downinter 250ms fastinter 250ms rise 1 fall 2 on-marked-down shutdown-sessions
    server patroni03 10.10.0.46:5432 check port 8008 inter 500ms downinter 250ms fastinter 250ms rise 1 fall 2 on-marked-down shutdown-sessions

backend pg_replicas
    balance leastconn
    option httpchk
    http-check send meth GET uri /patroni ver HTTP/1.1 hdr Connection close
    http-check expect min-recv -1 string "role\": \"replica\""
    http-check expect min-recv -1 string "state\": \"running\""
    http-check expect min-recv -1 string "replication_state\": \"streaming\""
    server patroni01 10.10.0.44:5432 check port 8008 inter 500ms downinter 250ms fastinter 250ms rise 1 fall 2 on-marked-down shutdown-sessions
    server patroni02 10.10.0.45:5432 check port 8008 inter 500ms downinter 250ms fastinter 250ms rise 1 fall 2 on-marked-down shutdown-sessions
    server patroni03 10.10.0.46:5432 check port 8008 inter 500ms downinter 250ms fastinter 250ms rise 1 fall 2 on-marked-down shutdown-sessions

listen stats
    bind *:7000 ssl crt /etc/haproxy/tls/stats.pem   # when TLS is enabled
    mode http
    stats enable
    stats uri /
    stats refresh 5s
    stats auth admin:<stats_password>
    stats admin if TRUE
```

> **What is `min-recv -1`?** It tells HAProxy "read the response until the server closes the connection (until FIN is received), then evaluate". With the `Connection: close` header Patroni sends the whole body and then FIN; HAProxy evaluates the body pattern after receiving the FIN and closes with a clean FIN - no RST is ever sent.

```bash
# Validate the configuration (always do this before a reload)
haproxy -c -f /etc/haproxy/haproxy.cfg && echo "Configuration valid"

# Reload without dropping connections
systemctl reload haproxy
```

### 9.7 HAProxy Logging

```bash
# HAProxy access logs
journalctl -u haproxy -f

# Connection errors in the last hour
journalctl -u haproxy --since "1 hour ago" | grep -i "error\|timeout\|refused"

# Backend UP/DOWN transitions (critical events)
journalctl -u haproxy | grep -i "UP\|DOWN\|health\|Server"

# Connection count changes
journalctl -u haproxy | grep -E "CurrConns|maxconn"

# All events since boot
journalctl -u haproxy -b | grep -E "server|backend"
```

---

## 10. Keepalived Management

### 10.1 Service and VIP Control

```bash
kl-status     # systemctl status keepalived
kl-vip        # Which node holds the VIP?
kl-log-vrrp   # VRRP event log (journal)

journalctl -u keepalived | grep -E "MASTER|BACKUP|FAULT"
```

### 10.2 Manual VIP Move (Maintenance)

```bash
# Stop keepalived on the MASTER node
systemctl stop keepalived

# The BACKUP node becomes MASTER - verify
ssh haproxy02 "ip addr show | grep 10.10.0.43"

# Maintenance finished
systemctl start keepalived
```

> **WARNING:** `systemctl stop keepalived` (on the MASTER node) - the VIP moves to the other node; the move takes 1-3 seconds (see 10.3)
> and client connections coming through the VIP are dropped. Do not run on a live system without approval.

### 10.3 Critical Parameters

```bash
cat /etc/keepalived/keepalived.conf
```

- `virtual_router_id`: Unique on the network (1-255)
- `priority`: MASTER high (110), BACKUP low (100)
- `auth_pass`: Same on both nodes (from the vault)
- `vrrp_script`: `chk_haproxy` (health check with `curl` against the HAProxy stats endpoint) and `chk_pgbouncer` (`/usr/local/sbin/chk-pgbouncer.sh`)

**VIP move time:** 1-3 seconds (depends on the VRRP advertisement interval)

---

## 11. PgBouncer Management

### 11.1 Service Control

```bash
pb-status     # Status of both PgBouncer services
pb-pools      # Connection pool status
pb-reload     # Reload the configuration (without dropping connections)
```

### 11.2 Admin Console

```bash
# Write pool
psql -h /var/run/pgbouncer -p 6432 -U postgres pgbouncer

# Read pool
psql -h /var/run/pgbouncer -p 6433 -U postgres pgbouncer
```

```sql
SHOW POOLS;     -- if cl_waiting > 0, increase pool_size
SHOW STATS;     -- Throughput
SHOW CLIENTS;   -- Active clients
SHOW SERVERS;   -- PG backend connections
SHOW CONFIG;    -- Configuration
RELOAD;         -- Reload without dropping connections
```

### 11.3 User Management

```bash
# Existing users
cat /etc/pgbouncer/userlist.txt

# Add a new user
# 1. Get the SCRAM hash from PostgreSQL
PGPASSWORD=<super_pass> psql -U postgres -h 10.10.0.44 -t -A \
  -c "SELECT concat('\"', usename, '\" \"', passwd, '\"') FROM pg_shadow WHERE usename='appuser';"

# 2. Add it to userlist.txt
echo '"appuser" "SCRAM-SHA-256$..."' >> /etc/pgbouncer/userlist.txt

# 3. Reload (without dropping connections)
systemctl reload pgbouncer pgbouncer-ro
```

### 11.4 PgBouncer Configuration

```bash
# Write pool configuration
cat /etc/pgbouncer/pgbouncer.ini

# Read pool configuration
cat /etc/pgbouncer/pgbouncer-ro.ini
```

Critical parameters:

```ini
[pgbouncer]
listen_port = 6432
listen_addr = *

# Pool mode
pool_mode = transaction     # session / transaction / statement
# transaction: PG connection shared per transaction (recommended)
# session:     a separate PG connection per client (most compatible, least efficient)
# statement:   problematic with COPY and prepared statements - do not use in production

# Capacity
max_client_conn = 1000      # Total client connections
default_pool_size = 25      # PG connections per db/user pair
reserve_pool_size = 5       # Reserve connections for emergencies
reserve_pool_timeout = 5    # Time before switching to the reserve pool (seconds)
max_db_connections = 50     # Total PG connections per database

# Timeout
client_idle_timeout = 0     # Idle client timeout (seconds; 0 = disabled)
server_idle_timeout = 600   # Idle PG connection timeout
query_timeout = 0           # 0 = unlimited (set it in the application layer)
idle_transaction_timeout = 0

# Authentication
auth_type = scram-sha-256
auth_file = /etc/pgbouncer/userlist.txt

# Backend connection
server_tls_sslmode = verify-ca     # when TLS is enabled

[databases]
* = host=127.0.0.1 port=15432      # local HAProxy pgb_write frontend (read instance: 15433)
```

```bash
# Test after a configuration change
psql -h /var/run/pgbouncer -p 6432 -U postgres pgbouncer -c "SHOW CONFIG;" | \
  grep -E "pool_mode|max_client|default_pool"
```

### 11.5 Pool Sizing

**Formula:**

```
default_pool_size = postgresql_max_connections / (number_of_databases x number_of_users)

Example: 200 PG connections, 4 application users, 2 databases:
  default_pool_size = 200 / (4 x 2) = 25

max_client_conn = application_thread_count x safety_factor (1.5-2)
Example: for 500 application threads, max_client_conn = 750-1000
```

Increasing the pool size:

```bash
# Connect to the admin console
psql -h /var/run/pgbouncer -p 6432 -U postgres pgbouncer

-- if cl_waiting > 0 the pool is saturated
SHOW POOLS;

-- See the throughput from the statistics
SHOW STATS;

-- Watch in real time
\watch 2
SHOW POOLS;
\q
```

Pool saturation warning - if `cl_waiting` > 0:

```bash
# Increase in /etc/pgbouncer/pgbouncer.ini:
# change default_pool_size = 25 to 40
# change reserve_pool_size = 5 to 10
systemctl reload pgbouncer
```

---

## 12. PCP Monitoring

### 12.1 Basic Commands

```bash
# Service status
systemctl status pmcd pmlogger pmie

# Live metrics (5 samples, 2 seconds apart)
pmstat -s 5 -t 2sec

# Disk I/O
pmiostat -s 5 -t 2sec

# Memory usage
pmrep -s 5 -t 2sec mem.util.used mem.util.free

# CPU usage
pmrep -s 5 -t 2sec kernel.cpu.util.user kernel.cpu.util.sys
```

### 12.2 PostgreSQL 18 PCP Metrics

```bash
# PG metric list
pminfo postgresql

# Connection count (per DB; there is NO metric called postgresql.connections.total)
pminfo -f postgresql.stat.database.numbackends

# Database statistics
pminfo -f postgresql.stat.database.tup_fetched

# View the log archive
pcp | tail -20

# Historical analysis (last 24 hours - FROM THE ARCHIVE; without -a, real-time mode cannot go back in time and the command hangs)
pmrep -a /var/log/pcp/pmlogger/$(hostname) -S "24 hours ago" -s 720 -t 2min mem.util.used
```

### 12.3 pmlogger - Persistent Recording

```bash
# Log directory
ls /var/log/pcp/pmlogger/

# Archive analysis
pmdumplog /var/log/pcp/pmlogger/$(hostname)/<archive>

# PCP web interface (if installed)
# http://<node-ip>:44323/grafana
```

**Retention:** `pmlogger_daily` reads its parameters from the file
**`/etc/sysconfig/pmlogger_timers`** (`EnvironmentFile` in the output of `systemctl cat pmlogger_daily`).
`PMLOGGER_DAILY_PARAMS` in `/etc/sysconfig/pcp` has no effect. The number of retention days is fitted to the
available space by the `pcp_setup` role (at least 8, at most 28 days; steps 8/14/21/28).
The line has the form `PMLOGGER_DAILY_PARAMS="-E -D -k N"`: `-E` is the package default
(during the merge, drop metrics whose definition is inconsistent), `-D` turns off the nightly report, `-k` is the retention.
**Compression is the pmlogger_daily default** (the previous day's archive is compressed at night with `xz -0
--block-size=10MiB`; in a lab measurement 15 MiB went down to 746 KiB). The `-x 2 -X xz` options are not
passed: they override this default (heavy level -6, single block).

> **WARNING - do NOT write an end-of-line comment.** `/etc/sysconfig/pmlogger_timers` is read as a systemd
> `EnvironmentFile`; systemd does not recognise an END-of-line comment, and the text after the quote
> is appended to the value. In an observed case, because of the `# patroni-kurulum yönetir` ("managed by patroni-kurulum") suffix on the line,
> pmlogger_daily failed every night with `-k value (28#) must be number`: merging, compression and
> deletion of old archives never ran. The management marker is therefore a separate comment line. Verification:
>
> ```bash
> grep -E '^PMLOGGER_DAILY_PARAMS="[^"#]*"$' /etc/sysconfig/pmlogger_timers   # the line must be found
> systemctl show -p Result pmlogger_daily.service        # after the following night: success
> journalctl -u pmlogger_daily --since -1d --no-pager    # there must be no error line
> ```
>
> **WARNING - do NOT start it manually with `systemctl start pmlogger_daily`.** It is a heavy job (daily
> merge + compression; if the report is enabled, the whole day's archive is unpacked into `/var/tmp`). It moves the
> night job into the daytime, on top of the production load. Check its result only with the read-only commands
> above, on the following day.

**Timers at a server-specific time:** with the package defaults
`pmlogger_daily` at 00:10, `pmie_daily` at 00:08, `pmlogger_check`/`pmie_check` at :25/:55 and :28/:58
run at the same minute on every server. With 400-2000 VMs this means a bulk load on shared storage.
`pcp_setup` writes `/etc/systemd/system/<timer>.timer.d/50-yuk-dagitimi.conf` ("load spreading") for every timer.
The offset comes from the md5 digest of the server's short name and is fixed: daily jobs 00:10 +
0-120 min, half-hourly jobs 0-29 min. Average number of servers per minute (before: all in the same
minute):

| VMs | Daily jobs (121 min) | Half-hourly jobs (30 min) | Hourly size job (60 min) |
|---|---|---|---|
| 400 | 3.3 | 13.3 | 6.7 |
| 1000 | 8.3 | 33.3 | 16.7 |
| 1400 | 11.6 | 46.7 | 23.3 |
| 2000 | 16.5 | 66.7 | 33.3 |

Whether these windows are sufficient on shared storage for 2000 VMs was not measured (impact unknown).
 The hourly `pcp-size-manager` job also runs at a fixed minute derived from the same digest, 15 min away
from `pmlogger_check`.
- `RandomizedDelaySec` is **not used**: a delay that changes every night can exceed the `pmlogger -T24h10m` window
  and shut pmlogger down.
- Do **not restart** the timers (`systemctl restart pmlogger_daily.timer` etc.):
  `pmlogger.service` is bound to these timers with `BindsTo=`, so a timer restart stops
  pmlogger. After a drop-in change only `systemctl daemon-reload` is run.
- Transition night (once): when pmlogger_daily is shifted forward for the first time, pmlogger's `-T24h10m`
  period can expire before the new time. In that case the next `pmlogger_check` (within 30 min) restarts
  pmlogger and an archive gap of at most ~30 min **can occur**. The impact was not measured.

- **Moment of first application (lab measurement):** systemd computes the new time from the last trigger.
  When the drop-in is first written, unless prevented, the 6 PCP jobs run **once immediately** on that server (`pmlogger_daily`
  9 s / 8.2 s CPU; longer if there is a compression backlog). For this reason `04-pcp-setup.yml`
  runs in waves: `serial: pcp_dalga_boyutu` (wave size), default 50 (400 VMs 8 waves, 1000 VMs 20, 1400 VMs 28,
  2000 VMs 40 waves). The transition gate blocks this first trigger only for the two heavy night jobs
  (`pmlogger_daily`, `pmie_daily`) (lab measurement: 6/6 servers); the four check jobs are not gated and
  may run once on reload;
  the impact with 400-2000 VMs was not measured, start with a small test group.

```bash
systemctl list-timers 'pm*' 'pcp-size-manager*' --all     # next run times (read-only)
```

**Size safety net (`pcp-size-manager`):** the threshold is the same as the project's
disk usage threshold. If `/var/log/pcp` is a separate LV, 80% usage triggers it and usage is brought down to 70%. On a shared
`/var/log` the limit is the value of `pcp_fallback_max_size_gb` (2 GB). The floor of at least 8 days
is **never breached on a shared partition**: another tenant may have filled the partition. On a separate LV
the floor is breached only when 80% is exceeded and only until usage drops below the threshold; this is written to the
journal as the WARNING `BÖLÜM DOLULUĞU: ... taban DELİNİYOR` ("partition usage: ... floor is being BREACHED"). The primary deleter is the
`pmlogger_daily -k` option; this script is only a safety net. Measured load: 25-30 ms per run (`df`,
`du -sb`, a two-level `find`, ~50 files).
It is monitored with `journalctl -t pcp-size-manager --since -1d`.

**Metrics written to the archive:** `/etc/pcp/pmlogger/config.patroni-ha`
is generated per role - common operating system + `postgresql.*` on DB nodes + `haproxy.*` on LB nodes.
Two rules are verified by a gate in the 04-pcp installation (the run fails on deviation):
- Every name must **exist** in PCP and must be **supported** by the monitored application version (without the gate
  ~119 dead names had accumulated in the template; pmlogger warns once at startup and never writes those metrics).
- **Derived metrics are not written** (PMID 511.*): when `disk.dev.await/avg_qlen/util` are written, pmlogger
  6.3.7 prints `check_inst: cannot find PMID` + a full dump on every sample (lab measurement:
  pmlogger.log 61-112 MB/day). Raw counters are written to the archive; await, %util and queue depth are computed
  at read time:

```bash
pmiostat -a /var/log/pcp/pmlogger/$(hostname) -S '-1 hour' -t 1m -x dm   # LVM (lv_pgdata, lv_pgwal)
pmrep -a /var/log/pcp/pmlogger/$(hostname) -S '-1 hour' -t 1m disk.dev.await disk.dev.util
```

**PMDA set:** only PMDAs that are written to the archive or read by the project's code are registered - the core set
(linux, proc, xfs, jbd2, pmcd, mmv, root) + `postgresql` on DB nodes + `haproxy` on LB nodes. **kvm**
is not registered (it produces no values in a guest VM). For dm, dmcache, kvm, nfsclient, openmetrics
and prometheus a comment line `# patroni-kurulum: <ad>/pmda<ad> KAPALI` (`<ad>` = name, `KAPALI` = disabled) is written to `pmcd.conf`.
The `%post` script of the pcp-zeroconf package looks for this string on every update; if it does not find it, it
**reinstalls** the PMDA via `.NeedInstall`. Do not delete these lines. An installation that
has not been narrowed has 25 PMDAs registered (lab measurement: PCP processes 650-670 MB RSS; bcc alone
184 MB), and the compiler toolchain pulled in by bcc/bpftrace (gcc, clang, llvm, kernel-devel) and the
postfix MTA pulled in by pmda-postfix are installed; the role removes these.

**PMDA configuration path:** the configuration is written to the package's `%config` file under
`/etc/pcp/<pmda>/`; the path `/var/lib/pcp/pmdas/<pmda>/` is a **symbolic link** to it. Do not
overwrite the link by hand with a regular file: a security patch restores the link and the PMDA
falls back to the package default (observed in the lab: the postgresql PMDA connected as the `postgres` superuser instead of `pcp_monitor`).
The HAProxy PMDA uses a separate, read-only monitoring socket (`/run/haproxy/izleme.sock`,
`level user`, mode 600 - the command set is read-only).

**sysstat:** while pmlogger is active the sysstat **collector** is disabled (the measurement source is PCP; the per-minute
sadc timer accumulates dead cgroups). The package is installed - `iostat`/`sar` can be used interactively.

**Instruction for collecting sos:** by default the pcp plugin of sosreport collects only the newest 12 archive
files (~3-4 days). For the full PCP history:

```bash
sos report -k pcp.pmloggerfiles=90        # 28 days x ~3 files (see the warning)
```

> **WARNING - do NOT use `sos report --all-logs` (project rule).** While a report was being
> collected with `--all-logs`, systems have suffered **smaps-induced slowness and momentary freezes**
> (reading `/proc/<pid>/smaps` holds `mmap_lock` in a large-memory process; PostgreSQL and
> Patroni are such processes). On a running cluster node `--all-logs` and every plugin that reads smaps
> are forbidden. A log left out is recorded in the report as "not collected (reason)".
>
> **WARNING - load of `-k pcp.pmloggerfiles=90`:** 28 days of archives are copied (on a DB node
> ~2-20 MB/day compressed; on a large production node 50-160 MB/day; in total several GB of reads and
> writes). **The impact was not measured.** Take it first on a backup or replica node, at a
> low-traffic hour. If possible run it as `nice -n 19 ionice -c3 sos report ...`; also take into account
> that the sos output takes up space in `/var/tmp`.

### 12.4 hotproc - Low-Cost Detailed Process Monitoring

Per-process logging archives only the processes that **exceed the predicate**
instead of all processes (the hotproc mode of the proc PMDA). Default predicate
(`pcp_setup` role, `/var/lib/pcp/pmdas/proc/hotproc.conf`):

- `cpuburn > 1.0` - using more than 1 core of CPU
- `residentsize > 102400` - more than 100 MB RSS (unit Kbyte)
- `iowait > 0.5` - more than half of its time spent waiting for I/O
- `iodemand > 10240` - more than 10 MB/s of reads+writes
- `fname == postgres|patroni|haproxy|pgbouncer|etcd` - critical applications
  are ALWAYS tracked regardless of the thresholds

The thresholds can be changed through `inventory/group_vars`:
`pcp_hotproc_cpu_cores`, `pcp_hotproc_rss_mb`, `pcp_hotproc_iowait`,
`pcp_hotproc_iodemand_mbs`, `pcp_hotproc_always_track`. Logging mode
`pcp_proc_logging`: `hotproc` (default) | `full` (all
processes) | `both` (both together).

```bash
# Processes that are "hot" right now
pminfo -f hotproc.nprocs hotproc.psinfo.psargs

# Current resource usage of the hot processes
pmrep -s 5 hotproc.psinfo.utime hotproc.memory.rss

# Values seen by the predicate (for threshold calibration)
pminfo -f hotproc.predicate.cpuburn hotproc.predicate.iodemand

# Total CPU of the processes that are not tracked (visibility check)
pminfo -f hotproc.total.cpuother.percent

# Loosen the predicate temporarily (NO permanent config change needed)
pmstore hotproc.control.config 'cpuburn > 0.1'
# Return to the persistent configuration in the file
pmstore hotproc.control.reload_config 1
```

The re-evaluation interval is 60 s (`pcp_hotproc_refresh`);
its persistence across pmcd restarts is provided by the `pmcd.service.d/90-hotproc-refresh.conf`
drop-in. The health report (`06-health-report.yml`) detects the prefix in the archive
automatically: first `hotproc.*`, otherwise `proc.*` (old archives).

**Threshold calibration (verified in the lab with pgbench 150 clients/180 s):**

- `cpuburn > 1.0` - correct: under load haproxy rose to 1.05 and was caught; postgres
  backends max 0.34 (they are in the always-tracked list anyway).
- `residentsize > 100MB` - correct: even under load the largest process is 70 MB (etcd);
  the threshold stands as a memory leak/anomaly guard.
- `iowait > 0.5` - **requires `kernel.task_delayacct=1`** (the role
  sets it; the RHEL 9 default is 0 and in that case the counter always stays 0). Nuance:
  delayacct only counts for processes born AFTER it was enabled -
  long-lived daemons show 0 until their next restart;
  every new postgres backend, however, counts immediately.
- `iodemand > 10MB/s` - correct; known artefact: when hotproc sees a process for the FIRST
  time, the cumulative I/O counter produces a false peak lasting one refresh
  (e.g. 726 GB/s) - the process appears "hot" for one refresh period (60 s) and then
  drops out (a measurement artefact only).

For a recalibration: loosen the predicate temporarily with `pmstore`
(`hotproc.control.config`), sample the `hotproc.predicate.*` metrics under load
with `pmrep -t 10`; return to the persistent config with `reload_config`.

> **WARNING:** `pgbench` (e.g. 150 clients/180 s) - generates heavy CPU, IO and connection load; it slows down the running application.
> A predicate loosened with `pmstore hotproc.control.config` puts more processes under tracking; the additional load on the proc PMDA
> and pmlogger was not measured (impact unknown). Do the calibration in a test environment. Do not run on a live system without approval.

**Important - proc PMDA access mode (`-A`):** pmlogger runs as the `pcp`
user; because the proc PMDA filters by client identity, without the `-A`
flag only pcp's own processes are written to the archive (postgres
is invisible!). The role adds `-A` to the proc line in pmcd.conf
(`pcp_proc_all_access: true`). This is safe because pmcd listens only on
loopback (PMCD_LOCAL=1, 44321/44322 closed in the firewall); if you are going to open pmcd
to an external network, remove `-A` and set up SASL authentication
(see pmdaproc(1) ACCESS CONFIGURATION).

### 12.5 bcc netproc - Per-Application Network Metrics

The eBPF-based bcc PMDA (RHEL 9+) provides per-process TCP/UDP traffic.
**DISABLED by default:** because the BPF compilation is still running at
startup, pmlogger skips bcc with "Try again" and never retries - in the lab, on 6 nodes
`bcc.proc.net.*` was never written to the archive, while the PMDA held 184 MB RSS. If needed it is
enabled with `pcp_bcc_enabled: true`; the startup race is a known limitation (run
`systemctl restart pmlogger` after the PMDA is ready).

> **WARNING:** `pcp_bcc_enabled: true` (bcc PMDA, eBPF) - performs a BPF compilation at startup and the PMDA holds 184 MB RSS;
> the CPU impact and the impact of eBPF tracing on the PostgreSQL processes were not measured (impact unknown). `systemctl restart pmlogger`
> interrupts archive recording briefly. Measure on a test server first. Do not run on a live system without approval.

```bash
# Per-application TCP traffic (real time)
pmrep -s 5 bcc.proc.net.tcp.send.bytes bcc.proc.net.tcp.recv.bytes

# Retrospective from the archive (per-process network)
pmrep -a /var/log/pcp/pmlogger/$(hostname) -S '-1 hour' -t 1m \
  bcc.proc.net.tcp.send.bytes
```

Additional modules (`pcp_bcc_modules`): `bioperpid` (per-process block I/O),
`tcpperpid` (port-filtered TCP), `execsnoop`/`exectop` (short-lived processes
missed by 60 s sampling), `runqlat` (scheduler latency).

---

### 12.6 Grafana / Prometheus monitoring

The cluster is registered with an existing central Grafana/Prometheus server (`izleme_grafana_sunucu`).
No new agent is installed and no new port is opened: Prometheus scrapes two existing endpoints.

| Source | Endpoint | What it provides | Interval | Measured cost (lab) |
|---|---|---|---|---|
| Patroni REST | `https://<node>:8008/metrics` | leader, timeline, WAL position, replica state, etcd reachability | 30 s | ~50 ms, 5 KB |
| pmproxy (PCP) | `http://<server>:44322/metrics?names=...` | CPU, memory, PSI, file system, HAProxy, PostgreSQL, `mmv.ha.*` | 60 s | 15-35 ms, 37-84 series |

**WARNING - a pmproxy request is never made without the `names` filter:** an unfiltered `/metrics` dumps the whole PCP
namespace (including per-process metrics); the impact was not measured (impact unknown). Every name in the list must exist on the target:
a single missing name breaks the response and Prometheus rejects the scrape.

Archive and backup status are not available in PCP's postgresql PMDA; five small services turn them into `mmv.ha.*` metrics:

| Service | Where | What it does |
|---|---|---|
| `pg-arsiv-bekcisi` (archive watchdog) | DB nodes | watches the archiver, repairs the known stall (see 16), writes the status to the file `/run/pg-arsiv-bekcisi/durum` |
| `pg-yedek-durum@<stanza>` (backup status) | repository server | every 300 s writes a summary of `pgbackrest info` to the file `/run/pg-yedek-durum/<stanza>/durum` (one instance per cluster; metric instance name = stanza) |
| `pgb-durum-toplayici` (PgBouncer status collector) | load balancers | reads the internal pool statistics from the PgBouncer admin console (pgbouncer user, passwordless local socket, `SHOW` commands only), writes them to the file `/run/pgb-durum/durum` |
| `ha-sertifika-durum` (certificate status) | all servers | reads the certificate expiry dates (file read privilege only), writes them to the file `/run/ha-sertifika-durum/durum` |
| `ha-metrik-yayinci` (metric publisher) | DB nodes + repository + load balancers | publishes the status files as PCP memory-mapped metrics (`mmv.ha.arsiv.*`, `mmv.ha.yedek.*`); on a load balancer it reads the service and VIP state directly (`mmv.ha.lb.*`) and publishes the PgBouncer status file (`mmv.ha.pgb.*`) |

**Load balancer layer:** because clients reach the database through the VIP, then PgBouncer and then HAProxy,
this layer is monitored separately. No child process is spawned: the service state is read from the process count of the
service's cgroup (`pids.current`), VIP ownership from the file `/proc/net/fib_trie` (every 30 s; lab measurement: process
memory 7.7 MB, 82 ms CPU in the first 20 seconds).

| Metric | Meaning |
|---|---|
| `mmv.ha.lb.servis_<ad>` (`<ad>` = service name) | 1 = running, 0 = stopped (haproxy, keepalived, pgbouncer, pgbouncer_ro, pg_replica_lag_guard) |
| `mmv.ha.lb.vip_sahibi` (VIP owner) | 1 = the VIP is on this node; the cluster total must be exactly 1 |
| `haproxy.stat.act` (BACKEND) | number of healthy servers in the pool: `pg_primary` exactly 1, `pg_replicas` at least 1 |
| `haproxy.stat.scur` / `slim` (FRONTEND) | frontend session occupancy |
| `haproxy.info.idle_pct` | idle percentage of the HAProxy process |

| Alert | Severity | Condition |
|---|---|---|
| Load balancer service not running | critical | any `servis_<ad>` is 0 for 1 min |
| Number of VIP owners is not 1 | critical | total 0 (no VIP) or 2 (split), 1 min |
| No active server / more than one server in the write pool | critical | `pg_primary` healthy servers 0 or more than 1 |
| No active server in the read pool | warning | `pg_replicas` healthy servers 0, 2 min |
| Frontend session limit filling up | warning | sessions / limit exceeds 0.8, 5 min |
| HAProxy process busy | warning | idle percentage below 20, 10 min |
| VIP changed node | warning | ownership changed within the last 15 min |
| Status metric not being updated | warning | number of nodes delivering a fresh metric is lower than expected (when the publisher stops the metric disappears entirely; the same rule applies to archive and backup) |

Lab test: keepalived was stopped on the load balancer that was not the VIP owner; the alert fired after 2 min 29 s,
the service was restarted, the VIP did not move.

**PgBouncer internal pool statistics:** a running service does not show that the pool is healthy;
whether clients are waiting in the queue can only be read from PgBouncer's admin console. `pgb-durum-toplayici`
reads the write (6432) and read (6433) instances separately on every load balancer. Only the `pgbouncer` user can enter
the admin socket directory (`/var/run/pgbouncer`, 0750), and PgBouncer accepts a socket connection coming from the same
user without a password; this is why the collector runs as the `pgbouncer` user: no password is stored,
no privilege is given to the `pcp` user, no network port is opened. To turn it off: `izleme_pgb_durum_enabled: false`.

**Load warning:** every 30 s the collector sends five commands per instance (`SHOW POOLS`, `SHOW STATS`,
`SHOW LISTS`, `SHOW DATABASES`, `SHOW CONFIG`). The commands read counters in PgBouncer's memory, no query goes to
PostgreSQL; however PgBouncer is single-threaded and client traffic waits for as long as the command is being answered.
Lab measurement (1 pool): five commands per instance take 1.4-1.7 ms in total; process memory 4.2 MB. The time grows with the
number of pools (database x user); in an environment with hundreds of pools **the impact is unknown**, on a running system it must be measured on a single
node first. `SHOW CLIENTS`, `SHOW SERVERS` and `SHOW SOCKETS`, which grow with the number of connections, are not used.
Scale (400 / 1000 / 1400 / 2000 VMs): everything is local, it produces no shared load between nodes and no clock-locked job.

| Metric (`<instance>` = `yazma` (write) or `okuma` (read)) | Meaning |
|---|---|
| `mmv.ha.pgb.<instance>_erisim` | 1 = the admin console responds, 0 = it does not (process hung or stopped) |
| `mmv.ha.pgb.<instance>_istemci_aktif` / `_istemci_bekleyen` | clients linked to a backend / clients waiting in the queue for a backend connection |
| `mmv.ha.pgb.<instance>_azami_bekleme_ms` | wait time of the client that has been waiting longest in the queue (ms) |
| `mmv.ha.pgb.<instance>_sunucu_aktif` / `_sunucu_bosta` / `_sunucu_giris` | backend connections: in use / idle / in the login phase |
| `mmv.ha.pgb.<instance>_havuz_sayisi` | number of pools (database x user); the admin console's own pool is not counted |
| `mmv.ha.pgb.<instance>_istemci_kullanilan` / `_istemci_doluluk_binde` | number of connected clients (including the collector's own connection) / its ratio to the `max_client_conn` limit (per mille) |
| `mmv.ha.pgb.<instance>_db_doluluk_binde` | backend connections of the fullest database / `max_db_connections` (per mille) |
| `mmv.ha.pgb.<instance>_toplam_islem` / `_toplam_sorgu` | cumulative transaction and query counts (counter) |
| `mmv.ha.pgb.<instance>_toplam_bekleme_us` / `_toplam_islem_us` | cumulative pool wait time and transaction time (microseconds, counter) |

| Alert | Severity | Condition |
|---|---|---|
| PgBouncer admin console not responding | critical | `erisim` is 0 for 2 min |
| PgBouncer client wait time high | critical | longest wait exceeds 5000 ms, 1 min (`izleme_esik_pgb_bekleme_ms`) |
| Clients waiting in the PgBouncer pool | warning | waiting clients greater than 0 for 5 min |
| PgBouncer client limit filling up | warning | connected clients / `max_client_conn` exceeds 0.8, 5 min (`izleme_esik_pgb_istemci_doluluk`) |
| PgBouncer backend connection limit filling up | warning | backend connections / `max_db_connections` exceeds 0.9, 5 min (`izleme_esik_pgb_havuz_doluluk`) |
| PgBouncer status metric not being updated | warning | number of nodes delivering a fresh metric is lower than expected, 5 min |

Lab test: a single query lasting 40 s was opened through one load balancer; the readings were pool count 1, active clients
1, active backend connections 1, occupancy 16 per mille (1 / 62). On the same node the process of the read instance was frozen
(`kill -STOP`); 10 s later the collector wrote "konsoluna erişilemiyor" ("its console cannot be reached"), the alert fired after 3 min 21 s,
the process was resumed after 3 min 23 s; the VIP did not move. The wait and occupancy alerts were not tested under real load
(no load that would fill the pool was generated).

**Operating system layer: disk, swap, network card, file system, TCP:** the dashboard has the rows "Disk (per
device)", "Memory and swap", "Clock and certificates" and "Network (per card)". The metrics are PCP kernel counters that already
exist on the servers; no new agent is installed, names are added to the existing 60-second pmproxy request.

**Load warning:** the request grows. Lab measurement: on a load balancer (1 disk) an additional 77 series / 21 KB / 42-45 ms;
on a DB node (3 disks, 11 partitions) the whole request is 150 series / 39 KB / 76-85 ms (once a minute). The series count grows with the number of
disks and partitions (8 per device, 3 per partition, 9 per network card). With these names the cluster total rises from 702 series to 1451 series
(6 servers). For 2000 servers this amounts to roughly 300-500 thousand series; the sizing of the monitoring server at that
scale was **not measured**. On a server with many disks or many partitions the request duration is **unknown**: on a running system it must be
measured on a single server first.

| Alert | Severity | Condition |
|---|---|---|
| File system will fill up within 24 hours | critical | based on the trend of the last 6 hours, usage 24 hours ahead exceeds 100% (only on partitions above 60%), 30 min |
| File system went read-only | critical | any partition, 1 min |
| OOM killer active | critical | the kernel killed a process within the last 10 min |
| Network card down | critical | an interface is down for 1 min (lo is not counted) |
| TCP listen queue overflowing | critical | the overflow counter increases for 5 min |
| Running out of inodes | warning | inode usage exceeds 80%, 10 min |
| Disk saturated | warning | busy ratio exceeds 0.9, 15 min |
| Disk latency increased | warning | average per operation exceeds 100 ms, 10 min |
| Swap in use / continuous writes to swap | warning | used swap exceeds 25% or there are writes for 15 min |
| High error rate on a network interface | warning | (errors + dropped packets) / packets exceeds 1%, 10 min; only on cards carrying more than 100 packets per second |
| High TCP retransmission rate | warning | exceeds 2%, 15 min |
| Open file count approaching the limit | warning | 80% of the limit, 10 min |
| Server rebooted | warning | uptime less than 10 minutes |

Lab observations: disk busy below 0.1%, latency 0.8-1.4 ms, inodes at most 0.35%, TCP
retransmissions 0. On all six servers, the receive-error and receive-drop counters of the virtual network cards
rose constantly by 0.4-0.5 per second: frames coming from the virtual bridge that the kernel does not process (a constant baseline caused by the environment).
Because this baseline gave a 1.2% ratio on a low-traffic card and led to false alerts, the alert is evaluated only on cards
carrying more than 100 packets per second. On a server without swap space the panel shows 0. These alerts were not tested by
generating load; their expressions were verified with lab data in Prometheus.

**Clock synchronisation and certificate expiry (mmv.ha.sistem.*):** published by `ha-metrik-yayinci` on every
server.

- **Clock:** read from the kernel (`adjtimex`, read-only; `chronyc` is not called). `saat_esitli` (clock synchronised) is the kernel's
  sync flag; `saat_azami_hata_us` (clock maximum error, us) is the kernel's clock error bound. Because chrony disciplines the clock itself, the kernel's
  "offset" field always stays 0 and is not used (measured in the lab). The error bound shrinks at every synchronisation (lab: 5-6 ms)
  and grows by 0.5 ms per second once synchronisation stops: if chronyd stops or cannot reach the time server, it crosses the
  1-second threshold in about 30 minutes. The kernel clears the sync flag only after about 9 hours.
- **Certificates:** the certificate directories (`/etc/<service>/tls`, 0750) are open only to the service users; adding the `pcp`
  user to those groups would also expose the private keys. This is why the expiry dates are read by a separate small
  service: `ha-sertifika-durum` runs with file read privilege only (`CAP_DAC_READ_SEARCH`; no network, read-only system),
  reads the `/etc/*/tls/*.crt` files every 6 hours and writes a summary to the file `/run/ha-sertifika-durum/durum`.
  `openssl` is not called, there is no child process. Lab measurement: process memory 6.7 MB; 2-6 files per server.
  Patterns: `izleme_sertifika_desenleri`.

| Alert | Severity | Condition |
|---|---|---|
| Certificate about to expire | critical | less than 7 days to the nearest expiry |
| Certificate expiry approaching | warning | less than 30 days to the nearest expiry |
| Certificate file unreadable | warning | there is an unreadable file or no certificate was found at all, 30 min |
| Server clock not synchronised | warning | kernel sync flag absent for 15 min |
| Server clock cannot be synchronised (error bound growing) | warning | error bound exceeds 1 second, 5 min |
| Clock and certificate status metric not being updated | warning | number of servers delivering a fresh metric is lower than expected, 5 min |

Read in the lab: nearest certificate expiry 748-770 days (compared with `openssl x509 -enddate`),
clock error bound 4.6-6.0 ms. The clock alerts were not tested by stopping chronyd.

**Central PCP archive (optional):** the PCP archives of the cluster servers can also be collected on a central
pmlogger server. The method is pull:
the pmlogger on the central server connects to the server's pmcd (44321/tcp); no new service is installed on the server,
and the local pmlogger keeps running and keeps 28 days of retention (it covers the gap on the central server during a network outage).

- The firewall rule comes from this project (`izleme_pmlogger_kaynaklari`: the source addresses of the central pmlogger).
  Registering the pmlogger on the central server is outside the scope of this project; it is done with the central server's own management method.
- **The central server must use the narrowed list too.** These servers use the narrowed list locally
  (`/etc/pcp/pmlogger/config.patroni-ha`; 242-291 metrics). On the central server the same file is used instead of the package default
  `config.default` (about 1420 metrics; zoneinfo, buddyinfo, per-process memory).
- The owner of the local retention (`-k 28`) is this project; the central registration must not touch it.
- **Load:** the central server reads the local list from the server a second time; the impact was not measured. Pulling with the
  wide default set increases this load.
- Changing a source address: the role does not delete the rule of an address removed from the `izleme_pmlogger_kaynaklari` list
  by itself; the removal command is:
  `firewall-cmd --permanent --zone=public --remove-rich-rule='rule family="ipv4" source address="<ip>/32" port port="44321" protocol="tcp" accept'`
  and the same without `--permanent`.

**Not monitored within this scope (known limitations):** etcd's own metrics (leader, disk sync duration, database size),
PostgreSQL details (ratio to the connection limit, long transactions, locks, replication slots), keepalived VRRP
state, failed systemd units and the AIDE check result.

**Alert e-mail:** if `izleme_merkez_alarm_eposta` is set, the cluster uses its own notification target (`patroni-<cluster>`)
and the mail subject becomes `[FIRING:1] Patroni izleme [<cluster>] - <alert>`. The target and the binding of the rules to it
are in the cluster's own alert file; the monitoring server's shared routing policy is not touched.
If the variable is empty the server's default target applies. The sender name comes from the server's general SMTP setting.
Notification frequency: critical 10 s wait / repeat every 1 hour, warning 30 s / every 4 hours.

```bash
# Target side (firewall rules + publisher)
ansible-playbook playbooks/04-pcp-setup.yml --tags izleme
# Central registration (targets, dashboard, alert rules) - dry run first
ansible-playbook playbooks/22-grafana-izleme.yml --check --diff
ansible-playbook playbooks/22-grafana-izleme.yml

# Manual look on a node
pminfo -f mmv.ha
cat /run/pg-arsiv-bekcisi/durum
curl -s 'http://127.0.0.1:44322/metrics?names=mmv.ha' | grep -v '^#'
```

On the monitoring server only the files named `patroni-<cluster>` belong to this project (`/etc/prometheus/scrape.d/`,
`/etc/prometheus/tls/`, `/etc/grafana/provisioning/alerting/`, `/var/lib/grafana/dashboards-patroni/`).
When a provisioning file changes Grafana is NOT restarted, the provisioning is reloaded (if the
reload fails, a restart is used as the fallback path). Before writing any file, the registration sends a single
read-only request from the monitoring server to every target: if a target does not return HTTP 200 the run stops,
the target is fixed and the run is repeated. Dashboard: folder "Patroni Izleme",
"Patroni kume izleme"; the content is generated with `tools/grafana-pano-uret.py`.

Alert rules (53 per cluster; the main ones): monitoring target lost, leader count, PostgreSQL down, replica not streaming,
replica lag, leader changed, etcd not seen, pending restart, maintenance mode, archive stalled, repository WAL
lag, age of last backup, age of last full backup, repository status, archive and backup status metric stale (two rules), file system usage, memory
pressure, no healthy server in the HAProxy write pool. Thresholds: `roles/izleme_merkez_kaydi/defaults/main.yml`.

## 13. OS Performance Settings (pg_tune + auto_tune)

### 13.0 auto_tune - Hardware-Based Automatic Parameter Calculation

The `auto_tune` role **always** runs at the start of the installation (`tags: always`). It reads the server's actual RAM and vCPU count, calculates optimal values for PostgreSQL + HAProxy and passes them to the subsequent roles with `set_fact`.

**Cluster-wide values are calculated from the smallest node.** Most PostgreSQL parameters are written to the DCS and
apply with the same value on every member. If the database nodes are not identical, `auto_tune` uses the smallest
memory size and vCPU count in the cluster, so the result does not depend on which node bootstraps the cluster and
never exceeds the memory of any member. Laboratory case: with nodes of 15732 / 15732 / 16059 MB, when the larger node
bootstrapped the cluster the `10-dcs-guncelle.yml` dry run showed 4 differences (`shared_buffers` 4014MB against
3933MB). If the run is narrowed with `--limit`, the hardware of the other members is read as well (read-only).
Previous behaviour: `auto_tune_kume_en_kucuk: false`.

```bash
# SEE the calculated values (without making changes):
ansible-playbook playbooks/patroni-infra-kur.yml --tags auto_tune --check

# Sample output (256GB RAM / 32 vCPU):
# "shared_buffers         → 64GB"
# "effective_cache_size   → 192GB"
# "work_mem               → 81MB"
# "maintenance_work_mem   → 2GB"
# "max_worker_processes   → 32"
# "autovacuum_max_workers → 8"
# "haproxy_nbthread       → 8"
# "haproxy_maxconn        → 16000"
# "pgbouncer_max_client_conn   → 10000"
```

**Calculation formulas:**

| Parameter | Formula |
|-----------|--------|
| `shared_buffers` | RAM x 0.25 |
| `effective_cache_size` | RAM x 0.75 |
| `work_mem` | shared_buffers / (max_connections x 4), max 256MB |
| `maintenance_work_mem` | min(2GB, RAM x 0.05) |
| `wal_buffers` | min(128MB, shared_buffers x 2%) |
| `max_wal_size` | max(4GB, RAM x 6.25%) |
| `max_worker_processes` | vCPU |
| `max_parallel_workers` | max(2, vCPU / 2) |
| `autovacuum_max_workers` | max(3, min(8, vCPU / 4)) |
| `haproxy_nbthread` | max(2, min(8, vCPU / 4)) |
| `haproxy_maxconn` | nbthread x 2000 |
| `pgbouncer_max_client_conn` | max(1000, min(10000, nbthread x 1500)) |

**Seeing it in the installation report:** At the end of every installation report (`reports/patroni-kurulum-*.txt`, `reports/haproxy-kurulum-*.txt`) there is an `AUTO-TUNE RAPORU` (auto-tune report) section. For each parameter:
- Detected hardware (vCPU + RAM)
- Calculated value
- Explanation of the formula
- Why that value was chosen

**Turning it off (to use fixed values set by hand):**

```yaml
# inventory/group_vars/all/vars.yml
auto_tune_enabled: false

# Then edit the BÖLÜM E (section E) values by hand:
pg_shared_buffers: "32GB"
pg_work_mem: "64MB"
# ...
```

**Changing the formula ratios:**

```yaml
# inventory/group_vars/all/vars.yml (or host_vars/<host>.yml)
# overrides the values in roles/auto_tune/defaults/main.yml:
auto_tune_shared_buffers_ratio: 0.20    # 20% instead of 25% (leave RAM for other processes)
auto_tune_work_mem_max_mb: 512          # raise the 256MB upper limit
auto_tune_haproxy_thread_divisor: 6     # vCPU/6 threads (fewer)
auto_tune_maintenance_work_mem_max_mb: 4096  # max 4GB (large index rebuild)
```

**Recalculate and apply (after a hardware change):**

```bash
# Recalculate + apply all parameters
ansible-playbook playbooks/patroni-infra-kur.yml --tags pg_tune,patroni

# Only for HAProxy/PgBouncer
ansible-playbook playbooks/02-haproxy.yml --tags haproxy,pgbouncer
```

> **WARNING:** `patroni-infra-kur.yml --tags pg_tune,patroni` and `02-haproxy.yml --tags haproxy,pgbouncer` - change the
> sysctl/OS settings, `patroni.yml` and the HAProxy and PgBouncer configuration on running servers; whether they cause the services
> to be reloaded or restarted and connections to be interrupted was not measured
> (impact unknown). Do not run on a live system without approval.

> **CAUTION - PostgreSQL parameters on a running cluster:** `--tags patroni`
> only updates the `patroni.yml` file; because the `bootstrap.dcs` section is written to the DCS
> **only at the first bootstrap**, the new auto_tune values are NOT REFLECTED in the PostgreSQL
> parameters of the running cluster (silent drift). To apply them to the running cluster
> a DCS convergence is additionally required (see section 17.5):
>
> ```bash
> ansible-playbook playbooks/10-dcs-guncelle.yml                    # dry-run: see the difference
> ansible-playbook playbooks/10-dcs-guncelle.yml -e dcs_apply=true  # apply
> ```
>
> **WARNING:** `10-dcs-guncelle.yml -e dcs_apply=true` - for parameters that require a restart it performs a rolling restart
> with leader switchover (see 13.0b); PostgreSQL connections are dropped and the leader changes. The outage duration was not
> measured here. Do not run on a live system without approval.

---

OS optimisations installed by the `pg_tune` role.

### 13.0b Memory change - is an increase/decrease safe?

Installation and configuration are derived from memory **automatically** (auto_tune).

| Situation | What happens | What to do |
|---|---|---|
| New installation (any memory size) | shared_buffers, hugepages, work_mem and maintenance memory are proportional to memory; the **connection ceiling** is set automatically so that the heavy-load commitment does not exceed 90% of CommitLimit - CommitLimit = (RAM - HugeTLB) x 90% + swap (lab, with 4 GB swap: about 170 for 8 GB, 250 for 16 GB and above) | - |
| Memory **decreased** after installation | the settings stay based on the old memory, which creates a commitment risk | `01-patroni` + `10-dcs-guncelle -e dcs_apply=true` (rolling restart with leader switchover; leader first when max_connections is lowered), then `02-haproxy` (LB quotas from the running cluster's max_connections) |
| Memory **increased** after installation | capacity is not used | same steps |

The memory at tuning time is in the file `/etc/patroni-kurulum/auto-tune.json` on every node. The LB
quotas (HAProxy server ceiling, PgBouncer pool) are derived not from a fixed variable but from the **running**
PostgreSQL's `max_connections` value; the two sides do not diverge.

### 13.1 Verifying the Current Settings

```bash
# sysctl file
cat /etc/sysctl.d/90-postgresql.conf

# THP mode
cat /sys/kernel/mm/transparent_hugepage/enabled
# Expected: always madvise [never], meaning [never] must be selected

# I/O scheduler (all disks)
for dev in $(lsblk -d -o NAME -n); do
  echo -n "$dev: "
  cat /sys/block/$dev/queue/scheduler 2>/dev/null || echo "N/A"
done

# Huge pages
grep -E "HugePages_Total|HugePages_Free|Hugepagesize" /proc/meminfo

# PAM limits
cat /etc/security/limits.d/20-postgresql.conf
```

### 13.2 Huge Pages - Manual Setting

```bash
# Calculate the required number
# shared_buffers=1GB, huge_page_size=2MB
# 1024MB / 2MB x 1.15 = 590 huge pages

# Temporary
echo 600 > /proc/sys/vm/nr_hugepages

# Permanent (ansible)
# inventory/group_vars/all/vars.yml:
#   pg_os_nr_hugepages: 600
ansible-playbook playbooks/patroni-infra-kur.yml --tags pg_tune

# Verify that PostgreSQL uses huge pages
grep HugePages /proc/meminfo
# HugePages_Total: 600
# HugePages_Free:  540  (PostgreSQL is using 60 huge pages)
```

> **WARNING:** `echo N > /proc/sys/vm/nr_hugepages` and `--tags pg_tune` - allocate huge pages on a running system; the allocated
> memory is taken away from other processes and delays can occur while the kernel looks for contiguous memory. The impact
> was not measured (impact unknown). Do not run on a live system without approval.

### 13.3 Changing the I/O Scheduler

```bash
# Temporary (until reboot)
echo "none" > /sys/block/vdb/queue/scheduler  # for NVMe

# Permanent (udev + ansible)
# inventory/group_vars/all/vars.yml:
#   pg_os_io_scheduler: "none"
ansible-playbook playbooks/patroni-infra-kur.yml --tags pg_tune
```

> **WARNING:** `echo "none" > /sys/block/<device>/queue/scheduler` - changes the I/O scheduler of a running disk under load;
> the impact on I/O latency was not measured (impact unknown). Do not run on a live system without approval.

### 13.4 vm.swappiness

```bash
sysctl vm.swappiness     # must be 1 - on ALL servers (DB + LB + backup), strict rule

# Most critical for PostgreSQL: swap usage increases I/O latency
# 0: do not use swap (OOM risk), 1: use as a last resort (recommended)
```

---

## 14. Log Management

### 14.1 HA Services

```bash
# On Patroni nodes
journalctl -u patroni -u etcd --since "1 hour ago"

# On HAProxy nodes
journalctl -u haproxy -u keepalived -u pgbouncer --since "1 hour ago"

# Critical level (system-wide)
journalctl -p crit..emerg --since "24 hours ago"

# Searching for a specific event
journalctl --since "1 week ago" | grep -iE "promoted|failover|FATAL|panic"
```

### 14.2 PostgreSQL 18 Logs

```bash
# Through the journal (default)
journalctl -u patroni | grep -iE "LOG|ERROR|FATAL|PANIC|checkpoint|replication"

# Directly from the file (in this installation log_directory=/var/lib/pgsql/log-audit,
# log_filename=postgresql-%Y-%m-%d.log - directory shared with pgaudit)
ls /var/lib/pgsql/log-audit/
tail -f /var/lib/pgsql/log-audit/postgresql-$(date +%F).log
```

### 14.3 Important Log Messages

| Message | Meaning | Action |
|-------|--------|---------|
| `promoted to leader` | This node became Primary | Normal - TL increased |
| `demoted` | This node dropped to Replica | Normal switchover/failover |
| `DCS is not accessible` | etcd cannot be reached | Check the etcd service |
| `lost the leader lock` | The leader lock was lost | Check the etcd connection |
| `no healthy members` | No healthy replica | Check the replicas |
| `io_uring not available` | No io_uring kernel support | Set `pg_io_method: "worker"` |
| `FATAL: database system identifier differs` | Wrong PGDATA | A reinit may be required |
| `timeline does not match` | TL mismatch | A reinit may be required |

### 14.4 Log Rotation

```bash
ls /etc/logrotate.d/haproxy /etc/logrotate.d/pgbouncer

# Run manually
logrotate -f /etc/logrotate.d/haproxy

# Journal size management
journalctl --disk-usage
journalctl --vacuum-time=30d
journalctl --vacuum-size=500M
```

> **WARNING:** `journalctl --vacuum-time` / `--vacuum-size` - permanently delete old journal records (this can go below the
> 8-28 day retention policy described below). `logrotate -f` forces a rotation; the impact on the services was not
> measured. Do not run on a live system without approval.

**Journald size policy (`logging` role).** `SystemMaxUse`
**does not accept a percentage** (systemd 252); the value is calculated in MiB in Ansible
and written under `/etc/systemd/journald.conf.d/`. The decision is made by looking at
which file system the journal directory lands on:

| Placement | Ceiling | Note |
|---|---|---|
| `/var/log/journal` on a **separate LV** | **85%** of the space (`logging_journald_dedicated_pct`) | The space belongs to the journal alone - be generous |
| `/var/log` or `/var` on a separate LV, or everything under **root** | **10%** of the space, at most `logging_journald_shared_max_mb` (2 GB) | The space is shared - together with `SystemKeepFree` 15% the other consumers are protected |

**Retention period (project rule):** **at least 8 days**, **28 days**
if space allows - `MaxRetentionSec=28day` is written in both modes, and
with `MaxFileSec=1day` each day is a separate file (retention deletes whole files at the day
boundary). The lower bound is verified by measurement: if daily growth x 8 days does not fit under the ceiling
the run fails (because the ceiling is derived from the size, journald would otherwise silently delete old
records and shorten the window).

**Compression (project rule):** journald's **built-in** compression
is sufficient (`Compress=yes`, `COMPRESSED-ZSTD` in the file - records are compressed at object
level as they are written). Closed journal files are not additionally compressed with xz/zstd:
journalctl cannot read a compressed file, and during incident analysis the records must be readable
immediately. Lab measurement: one daily file is 16 MB (it would be 2 MB with xz);
28 days take about 450 MB, ~15% of the dedicated 2.9 GB LV. If the calculated ceiling falls below
`logging_journald_uyari_mb` (256 MB) it appears in the health report as a SORUN (problem);
`logging_journald_min_mb` (64 MB) is the absolute lower bound.

```bash
# Effective policy and actual usage
systemd-analyze cat-config systemd/journald.conf | grep -E "SystemMaxUse|SystemKeepFree|MaxRetentionSec|MaxFileSec"
journalctl --disk-usage
findmnt -no SOURCE,TARGET,SIZE,AVAIL --target /var/log/journal
```

> **`rc.local is not marked executable` noise (KB 7047932).** This warning is printed by
> `systemd-rc-local-generator` at every boot. During installation the file is handled with the procedure
> recommended by RHEL and the log stays clean. Verification:
> the output of `journalctl -t systemd-rc-local-generator -b` must be **empty**
> (use a source filter in log scans; a generic `grep rc.local` also catches your own
> command).

---

### 14.5 AIDE file integrity (enabled by default)

AIDE is installed on all servers; `aidecheck.timer` runs the check every day at a fixed, server-specific time
(01:00 + 0-299 min; with 2000 VMs an average of 6.7 servers start per minute; overlap between servers in this scheme
is deliberately accepted) at low priority
(`Nice=19`, I/O `idle`). If there is no difference it is **silent**; when it finds a difference the output
is written to `journalctl -t aide-check` and `aidecheck.service` shows as **failed** (it also goes to the central syslog).

- **Out of scope** (constantly changing data): PGDATA, WAL, the pgBackRest repository, etcd, `/backup`,
  the PCP archive, the journal, the audit log, `/etc/patroni-kurulum`; as operational noise, the root command
  history (`/root/.bash_history*`), `/root/.lesshst` and the dnf logs; `/etc/yum.repos.d` and `/etc/pki/entitlement`,
  which the subscription manager rewrites on every Satellite content change - `sec_aide_haric_tut`.
  WARNING (effect): a repository definition added or changed by hand under `/etc/yum.repos.d` is not detected by AIDE.
- **The baseline is updated automatically:** at the end of the installation (13-stack-manifest) and at the end of every patch run
  (19-kontrollu-yama). This way the project's own legitimate changes do not raise an alarm.
  **Pending difference rule:** if the server still has an unresolved difference from the previous nightly scan
  (`/var/lib/aide/son-fark.ozet`), this automatic update does NOT change the baseline; it prints a warning and the run
  continues, so an unreviewed difference never enters the baseline silently through an installation or patch run. The
  cost: on that server the alarm stays until the difference is reviewed and `23-aide-taban-guncelle.yml` is run, and the
  run's own changes are not taken into the baseline either.
- **Approved change marker:** the playbooks that change the system (00b, 01-04, 07-12, 20, 21) write the run
  interval (start and end) to the server as `/var/lib/aide/onayli-degisiklik` ("approved change"). When the nightly scan sees the marker,
  it updates the baseline without additional reads and writes a single line to the journal (`onayli degisiklik tabana alindi: N kayit` - "approved change taken into the baseline: N records").
  Conditions: no unresolved difference from the previous night; all changed paths are within `aide_taban_beklenen_yollar`
  (`/etc`, `/usr`, `/var/lib/rpm`, `/boot`, `/opt` and below); the change time (ctime) of every existing changed file
  falls within the interval of a playbook run (10 s clock tolerance). A manual change made on the same server during the run
  also falls into this interval; a change outside the interval or one that has already raised an alarm is not cleared. If the conditions are not met
  the baseline is not updated, the unit stays `failed` and the reason is written to the journal (`onay isareti var ... taban GUNCELLENMEDI` - "approval marker present ... baseline NOT UPDATED").
  Acceptance records: `/var/lib/aide/gece-kabul-<time>.log` (0600, newest 30).
- **After a manual change or a difference for which the marker was not accepted** (once you have reviewed and approved it):
  run `ansible-playbook playbooks/23-aide-taban-guncelle.yml --limit <group>`; it also deletes the marker.
  Manual operations (e.g. `sos report`: it leaves `/root/.gnupg` and `/var/log/ipa` behind) do not write a marker;
  they raise an alarm the following night, are reviewed and taken into the baseline with 23. The difference list is first written
  to the file `/var/lib/aide/taban-guncelleme-<time>.log`; if an unexpected-path warning appears, the record is reviewed.
  **Load warning:** `aide --update` reads and hashes all files in scope (CPU + disk reads, at low priority).
  Lab measurement 35-38 s/server; the impact under production load is unknown. **It runs on only one server at a time** (project
  rule; `serial`/`throttle` fixed at 1, cannot be raised). This limit applies to a SINGLE RUN: two runs that perform
  an AIDE scan (e.g. two AWX jobs, different `--limit`) are not started at the same time. Based on this measurement, the estimated
  duration for groups of 100-150 servers: 100 servers ~63 min, 150 servers ~95 min.
- **When a difference is found:** use `journalctl -t aide-check --since yesterday` to compare the changed files
  with the change record; if it cannot be explained, treat it as a **security incident**.
- Status: the "AIDE" section of the security report (03) and of the end-of-installation report (16).

```bash
systemctl list-timers aidecheck.timer
systemctl status aidecheck.service --no-pager
journalctl -t aide-check -n 50 --no-pager
```

## 15. Resource Monitoring and cgroup Limits

### 15.1 Current Resource Usage

```bash
infra-mem      # Memory summary
infra-cpu      # CPU load
infra-services # HA service states

# Resources per service
systemctl status patroni   # shows Memory: and CPU:

# Real time
top    # or htop (dnf install htop)
iotop  # Disk I/O (dnf install iotop)
```

### 15.2 Checking the cgroup Limits (layered)

```bash
infra-cgroup   # user.slice limits (alias)

# YOUR OWN personal limit and current usage (Memory high/max + Tasks are shown)
systemctl status user-$(id -u).slice

# Aggregate safety net (all users combined)
systemctl show user.slice -p CPUQuota,CPUWeight,MemoryMax,TasksMax
cat /etc/systemd/system/user.slice.d/10-limits.conf

# Per-user template (applied automatically to every UID)
cat /etc/systemd/system/user-.slice.d/50-user-limits.conf
# Root exemption
cat /etc/systemd/system/user-0.slice.d/90-root-exempt.conf

# Directly from the kernel (personal slice)
cat /sys/fs/cgroup/user.slice/user-$(id -u).slice/memory.max
cat /sys/fs/cgroup/user.slice/user-$(id -u).slice/memory.current
cat /sys/fs/cgroup/user.slice/user-$(id -u).slice/memory.events  # high=throttle, oom_kill

# Real-time slice consumption
systemd-cgtop
```

### 15.3 User Memory Limits (layered - per user)

The limits are per user (the `user-.slice.d` template covers every UID automatically,
including high LDAP/SSSD UIDs). Root (`user-0.slice`) is exempt. The `user.slice`
total is only a safety net and is larger than the per-user limit - even if one
user fills their limit, a share remains for root and the other users.

| RAM | Per-user soft (throttle) / hard (OOM) | user.slice TOTAL (hard) |
|-----|-----------------------------------------------|--------------------------|
| 4 GB or less | 512M / 768M | 1536M |
| > 4 GB | 768M / 1G | 3G |

```bash
# To change the limit
# inventory/group_vars/all/vars.yml:
#   user_slice_user_memory_max: "2G"      # per-user hard
#   user_slice_user_memory_high: "1600M"  # per-user soft
#   user_slice_memory_max: "6G"           # total (always larger than per-user)
ansible-playbook playbooks/patroni-infra-kur.yml --tags limits
systemctl status user-$(id -u).slice      # personal limit + current usage
```

### 15.4 OOM Protection Hierarchy

| Component | OOM Score | Result |
|---------|-----------|-------|
| etcd, patroni, haproxy, keepalived, pgbouncer | -1000 | The OOM Killer never selects them |
| sshd (listener) | -1000 | Management access is protected |
| Root session (shell + children) | 0 | Normal |
| Non-root session (shell + children) | +500 | First target under memory pressure |

> **How the session score is assigned.** **All SSH sessions inherit -1000 from
> sshd**; left alone they are completely immune to OOM (measured in the lab). The value is therefore **raised** in the session shell
> by `/etc/profile.d/zz-oom-skor.sh` (a process can raise its own value without
> privileges). Scope: login shells and `ssh host command` (bash). Ansible's `/bin/sh -c`
> commands are out of scope.
> **Limit:** the kernel allows a process to go back down to the lowest value it inherited (-1000).
> For this reason this is an accident priority, not a boundary against a malicious user; that boundary is
> the `user-*.slice` MemoryMax/TasksMax values.

```bash
# Session score (500 expected for a non-root user, 0 for root)
cat /proc/self/oom_score_adj
# OOM score check
for svc in etcd patroni; do
  pid=$(systemctl show $svc -p MainPID | cut -d= -f2)
  echo "$svc (PID $pid): $(cat /proc/$pid/oom_score_adj)"
done
```

### 15.5 After an OOM Kill

```bash
infra-oom-check
dmesg | grep "oom_kill" | tail -20

# If it was killed because of the personal slice limit: root is exempt - running it as root
# is usually enough. Temporary scope for a one-off non-root job:
systemd-run --scope --uid=0 -p MemoryMax=infinity -- <command>

# Permanent: raise the per-user limit (grow the total as well - total > per-user)
# in inventory/group_vars/all/vars.yml:
#   user_slice_user_memory_max: "2G"
#   user_slice_memory_max: "6G"
ansible-playbook playbooks/patroni-infra-kur.yml --tags limits
```

> **WARNING:** `systemd-run --scope --uid=0 -p MemoryMax=infinity` - runs the command without a memory limit; unlimited
> memory consumption can lead to memory pressure and OOM on the system. The impact was not measured (impact unknown).
> Do not run on a live system without approval.

### 15.6 Swap Management

> **WARNING:** `swapoff -a` - pulls all pages in swap back into memory; it generates heavy I/O and leads to OOM if memory
> is insufficient (duration and impact not measured). `sed -i '/\bswap\b/d' /etc/fstab` removes swap permanently.
> `sysctl -w vm.swappiness=...` changes kernel memory behaviour immediately (impact unknown).
> Do not run on a live system without approval.

```bash
# Swap status
swapon --show
free -h

# Swappiness value (kernel parameter)
sysctl vm.swappiness
# Must be 1 on ALL servers (strict rule; security + pg_tune + tuned profile)
# 0: do not use swap (high OOM risk)
# 1: use as a last resort (recommended for PostgreSQL environments)
# 10+: more aggressive swap (default 60 - not suitable for production)

# Temporary swappiness change (valid until reboot)
sysctl -w vm.swappiness=1

# Permanent fix - the files are managed by Ansible; do NOT WRITE them by hand
# (echo > 90-postgresql.conf deletes all the other settings in the file).
# If there is drift run the security role: it comments out the conflicting definition,
# rewrites 80-ha-security.conf and verifies the effective value:
#   ansible-playbook -i inventory/infra.yml playbooks/03-security.yml --tags sysctl

# Watch swap usage live
watch -n 2 free -h

# Which processes are using swap?
for pid in $(ls /proc | grep '^[0-9]'); do
  swap=$(grep VmSwap /proc/$pid/status 2>/dev/null | awk '{print $2}')
  if [ -n "$swap" ] && [ "$swap" -gt 0 ] 2>/dev/null; then
    comm=$(cat /proc/$pid/comm 2>/dev/null)
    echo "$pid ($comm): ${swap} kB"
  fi
done | sort -t: -k2 -rn | head -10

# Swap block in user.slice (preferred in production)
# /etc/systemd/system/user.slice.d/10-limits.conf:
# MemorySwapMax=0   (no swap for SSH user sessions)

# Turn swap off temporarily (use with care - OOM risk)
swapoff -a

# Re-enable swap
swapon -a

# Remove the swap line from /etc/fstab (permanent disable)
sed -i '/\bswap\b/d' /etc/fstab
```

---

## 16. Backup and Restore

### 16.1 etcd Snapshot

```bash
# Manual
etcd-snapshot

# Verification
etcdutl snapshot status /backup/etcd-<date>.db --write-out=table   # (etcdctl 3.6+: no "snapshot info" - use `etcdutl`)

# Automatic cron (04:00)
crontab -u etcd -l

# Latest snapshots
ls -lh /backup/etcd-*.db
find /backup -name "etcd-*.db" -mtime +14 -ls
```

### 16.2 etcd Restore

**Attention:** Apply only when the etcd data of all three members is unusable. If two or one member still has
intact data, no restore is done; apply sections 7.5 and 7.6 of
[etcd-aksaklik-giderme-proseduru.md](etcd-aksaklik-giderme-proseduru.md). The order below was applied end to end
in the lab (2026-12-08, etcd 3.7.4, Patroni in synchronous quorum mode) and completed without data loss; the
reasoning for each step is in section 7.7 of the same document.

> **WARNING:** `systemctl stop patroni` - PostgreSQL stops on all nodes; the database service is interrupted
> completely, reads included. `mv /var/lib/etcd/member ...` - the etcd data is taken out of service.
> `etcdutl snapshot restore` - the etcd content returns to the state in the snapshot. Do not run on a live system
> without approval.

```bash
# 1. Identify the last leader: the node that wrote this line with the newest timestamp (run on every node)
journalctl -u patroni --since "6 hours ago" --no-pager \
  | grep "demoting self because DCS is not accessible and I was a leader" | tail -n 1

# 2. On every node (replicas first, the last leader last): stop the services, move the etcd data aside
systemctl stop patroni
systemctl stop etcd
systemctl reset-failed etcd
[ -d /var/lib/etcd/member ] && mv /var/lib/etcd/member /var/lib/etcd-member.onceki-$(date +%Y%m%d-%H%M)

# 3. Copy the same snapshot file to all three nodes and check with sha256sum that it is identical
etcdutl snapshot status /backup/etcd-<date>.db --write-out=table

# 4. Restore on every node: the values are read from that node's own etcd.conf
AD=$(awk '/^name:/{print $2}' /etc/etcd/etcd.conf)
KUME=$(awk '/^initial-cluster:/{print $2}' /etc/etcd/etcd.conf)
BELIRTEC=$(awk '/^initial-cluster-token:/{print $2}' /etc/etcd/etcd.conf)
ES=$(awk '/^initial-advertise-peer-urls:/{print $2}' /etc/etcd/etcd.conf)
etcdutl snapshot restore /backup/etcd-<date>.db \
  --name "$AD" --initial-cluster "$KUME" --initial-cluster-token "$BELIRTEC" \
  --initial-advertise-peer-urls "$ES" --data-dir /var/lib/etcd
chown -R etcd:etcd /var/lib/etcd
restorecon -R /var/lib/etcd

# 5. Start etcd on the three nodes (shortly after one another), verify health
systemctl start etcd
etcd-health

# 6. Patroni: start on the last leader first, then on the other nodes one by one
systemctl start patroni
pt-list
```

Notes (lab observations):

- The restore is done with `etcdutl`; etcd 3.7 has no `etcdctl snapshot restore`.
- The token and member names are the values from the installation (`<patroni_scope>-etcd`, the node's full name);
  they are not typed by hand but read from `etcd.conf`.
- A stale leader lock in the snapshot expires by itself within `ttl` (20 seconds); no key is deleted.
- In synchronous quorum mode the last leader does not promote alone; a leader is elected within 2 seconds after
  Patroni is started on the second node.
- Without a snapshot, an empty etcd cluster is built with `ansible-playbook playbooks/01-patroni.yml --tags etcd`
  and Patroni is started on the last leader first (same document, section 7.7 step 3B).

### 16.3 PostgreSQL Backup - pg_basebackup

> **WARNING:** `pg_basebackup --checkpoint=fast` - an immediate checkpoint on the source node and a read of the whole data directory (heavy IO and network load); impact not measured. Do not run on a live system without approval.

```bash
pg_basebackup \
  -h 10.20.0.55 -p 5432 \
  -U replicator \
  -D /backup/pgbase/$(date +%F) \
  -Ft -Xs -P -z --checkpoint=fast
```

### 16.4 pgBackRest (AUTOMATIC - installed by 08-backup.yml)

> **DO NOT INSTALL BY HAND** - this infrastructure is managed by Ansible:
> if the `backup` group is defined in the inventory, `playbooks/08-backup.yml` installs the dedicated
> repo host (`patroni-backup.example.com`, mTLS 8432, aes-256-cbc, backup-standby,
> async archive-push + spool, cron full/diff/check) and the Patroni archive
> integration. The files on the backup server are templated - manual
> edits are overwritten on the next run. Mode without backup: remove the backup group
> from the inventory (see the main README, "Inventory and configuration").

**Shared backup server:** one backup server can serve more than
one cluster. Each cluster writes only to the files and units named after its own
`<stanza>` (= `patroni_scope`):

| What | Where |
|---|---|
| Shared main file (no cluster-specific values or secrets) | `/etc/pgbackrest/pgbackrest.conf` |
| Stanza settings (repository, encryption, retention, nodes) | `/etc/pgbackrest/conf.d/<stanza>.conf` |
| The cluster's TLS server (port, CA, authorization) | `/etc/pgbackrest/sunucu/<stanza>.conf` |
| The cluster's CA and certificate | `/etc/pgbackrest/tls-<stanza>/` |
| TLS server unit | `pgbackrest-tls-server@<stanza>.service` |
| Status writer | `pg-yedek-durum@<stanza>.service` writes to `/run/pg-yedek-durum/<stanza>/durum` |
| Cron and its log | `pgbackrest-full/diff/check-<stanza>`, `/var/log/pgbackrest/cron-<stanza>.log` |
| Restore drill record | `/etc/pgbackrest/restore-drill-<stanza>.json` |

Each cluster has its own TLS port on the backup server (`pgbackrest_repo_tls_port`:
8432, 8433, ...); the installation checks that the port does not belong to another stanza.
If the old layout (a single `pgbackrest.conf`, `pgbackrest-tls-server.service`) belongs to another
cluster it is left untouched; that cluster moves to the new layout when it runs its own 08
(a few seconds of archive-push errors, automatic retry). The shared server
is not rebooted by 03 and 19 (permission is given with `ortak_yedek_reboot_izni=true`,
a running backup is waited for); on the shared server 19 excludes the `pgbackrest*` package
from patching.

> **WARNING:** `08-backup.yml` (especially `-e backup_enabled=false`) - changes the archive mode; it can trigger a PostgreSQL rolling restart (see section 18.14). `pgbackrest --type=full backup` - produces heavy read IO and network load for the duration of the backup; impact not measured. Do not run on a live system without approval.

```bash
# Installation / mode change (converges in both directions):
ansible-playbook playbooks/08-backup.yml
ansible-playbook playbooks/08-backup.yml -e backup_enabled=false  # turn archiving off

# Daily operation (on the REPO HOST, as the pgbackrest user):
sudo -u pgbackrest pgbackrest --stanza=pg-cluster info    # backup list
sudo -u pgbackrest pgbackrest --stanza=pg-cluster check   # archive health
sudo -u pgbackrest pgbackrest --stanza=pg-cluster --type=full backup
cat /var/log/pgbackrest/cron-pg-cluster.log               # scheduled runs (old layout: cron.log)
ls /etc/pgbackrest/conf.d/                                # stanzas on this server
systemctl status 'pgbackrest-tls-server@*'                # per-cluster TLS servers
```

**Removing a cluster from the shared backup server** (when the cluster is decommissioned, or before it is
reinstalled from scratch with the same stanza name; the system identifier of the new database does not match the old backups).
CAUTION: all backups of this cluster are permanently deleted; the other stanzas are not touched.
Applied in the lab (md5 of the other stanza's files identical before/after, `check` passed).

> **WARNING:** `pgbackrest stanza-delete --force` and the `rm` commands that follow - permanently delete all backups of this cluster and its configuration on the backup server (cannot be undone); if run with the wrong stanza name, another cluster's backups are deleted. Do not run on a live system without approval.

```bash
# ON THE BACKUP SERVER, as root. S = stanza of the cluster to remove, K = its backup server port
S=pg-cluster2; K=8433
systemctl disable --now pgbackrest-tls-server@$S.service pg-yedek-durum@$S.service
sudo -u pgbackrest pgbackrest --stanza=$S stop
sudo -u pgbackrest pgbackrest --stanza=$S stanza-delete --force     # backups are DELETED
rm -f /etc/pgbackrest/conf.d/$S.conf /etc/pgbackrest/sunucu/$S.conf /etc/pgbackrest/restore-drill-$S.json
rm -rf /etc/pgbackrest/tls-$S
crontab -u pgbackrest -l | grep -v "^#Ansible: pgbackrest-.*-$S\$" | grep -v -- "--stanza=$S " | crontab -u pgbackrest -
firewall-cmd --permanent --list-rich-rules | grep "port=\"$K\""        # this cluster's nodes
#   for each one: firewall-cmd --permanent --remove-rich-rule='<rule>'; then firewall-cmd --reload
# Verification: for the other stanzas pgbackrest --stanza=<other> check; ha-metrik-yayinci sees
# the change in the stanza list and re-registers by itself.
```

**PITR recovery is NOT a single command** - it requires Patroni coordination
(stop the cluster, clean the DCS, restore, complete recovery with pg_ctl and then start Patroni).
Step-by-step runbook verified in a laboratory drill (measured RTO 4 min 03 s):
`yedekleme-pgbackrest-plani.md` section 7 T2.

---

### 16.5 WAL archive watchdog

**Observed case (laboratory):** after a full shutdown and startup, the node that became leader had a segment left over
from the old timeline in its `pg_wal` directory. The first checkpoint wrote `.ready` for it again; because the repository held
different content under the same name, pgBackRest rejected it with `[045] already exists in the repo1 archive with a different checksum`.
The archiver got stuck on the first segment in the queue: no archiving for 12 days, the nightly backups failed with `[082]`.

`pg-arsiv-bekcisi` (archive watchdog) runs continuously on every DB node (a single local SQL once a minute). It repairs only the
following class by itself; all conditions must hold together:

1. the node is the primary,
2. the archiver failed on the same segment three rounds in a row,
3. the segment is a full WAL segment (not `.partial`, `.history`, `.backup`),
4. the segment's timeline is lower than the current timeline,
5. the repository already serves a segment with the same name (`pgbackrest archive-get` succeeds; both repositories if repo2 is enabled).

Repair: rename `archive_status/<segment>.ready` to `.done`. The file is not deleted; PostgreSQL recycles it at the next checkpoint.
Every other kind of stall is only reported (`journalctl -t pg-arsiv-bekcisi`, priority err) and raises the
"WAL arsivleyicisi takili" (WAL archiver stuck) alarm in Grafana.

```bash
journalctl -t pg-arsiv-bekcisi --since -1d          # a line is written only on a state change
cat /run/pg-arsiv-bekcisi/durum
sudo -u postgres /usr/local/sbin/pg-arsiv-bekcisi.sh --bir-kez --kuru   # says what it would do, without writing
sudo -u postgres psql -XAtc "select last_archived_wal, last_failed_wal, failed_count from pg_stat_archiver"
```

To turn self-repair off: `pgbackrest_arsiv_bekcisi_onar: false` (reports only). At most five repairs are done
per hour; beyond that, only a warning. **Checklist after a full shutdown/startup:** archiver state,
age of the last backup, result of `aidecheck.service`.

## 17. Upgrade Procedures

### 17.0 Operating system update at installation time (automatic)

In the installation flow `00b-kurulum-guncelleme.yml` runs right after preflight: all packages
are updated, if `needs-restarting -r` says it is required the nodes are rebooted **in parallel**
(there is no cluster yet), the result is written to `/etc/patroni-kurulum/os-guncelleme.json` and shown
in the end-of-installation report (16) and the security report (03). **It does nothing on a
running/installed node** (an HA service is running, or `stack.json` / `pgbackrest.conf` exists) -
on a running cluster, updates are done only through the controlled path below (leader last, health
gated, including the post-patch PCP gate + AIDE baseline update).

### 17.1 System Package Update (Rolling)

> **Preferred path:** `ansible-playbook playbooks/19-kontrollu-yama.yml -e yama_onay=EVET`
> (order, health gates, leader last, stack exclusion are automatic).
>
> **Version pinning is applied only AT INSTALLATION.**
> `pkg_version_pins` is appended to the package name with `pkg_spec` at installation; no
> permanent lock (versionlock/excludepkgs) is written to dnf on the server. A plain `dnf update`
> picks the newest version in the repository and **can jump a series**: in the lab
> a candidate upgrade of `pgbouncer` from 1.25.2 to 1.26.0 was seen on a load balancer.
> For this reason the OS update is done **excluding the stack packages**
> (`yama_yigin_haric`). Stack components are updated group by group
> as in 17.2 and 17.4. Drift check after the update:
> `ansible-playbook playbooks/13-stack-manifest.yml` (or **PKG-01** in the health
> report). If a series change is wanted: lab validation first, then
> `pkg_version_pins` + `expected_pkg_major_versions` are updated and a new
> project release is cut; a manual `dnf install <new series>` on the server is **not done**.
>
> Why they are excluded (summary; details in `patroni-mimari-ve-guncelleme-rehberi.md`):
> the `patroni` RPM runs `systemctl try-restart patroni.service` on update
> (a restart without switchover on the leader); `patroni-etcd` depends on the exact
> `patroni` version and on Patroni's Python 3.12 modules; pgBackRest
> must be the same version on all nodes.

> **WARNING:** `19-kontrollu-yama.yml`, `dnf update ... && systemctl reboot`, `pt-pause` and `pt-switchover` - nodes are rebooted one after another, automatic failover is off while `pt-pause` is in effect, the switchover causes a write outage (lab measurement: section 18.17). Maintenance window only. Do not run on a live system without approval.

```bash
# Exclusion list: kept IDENTICAL to yama_yigin_haric in vars.yml.
# The single source is vars.yml; 18 = postgres_version. If the list changes, update
# here as well (current list: ansible localhost -m debug -a var=yama_yigin_haric)
HARIC="--exclude='patroni*' --exclude='python3.12*' --exclude=py-consul \
  --exclude=python3-ydiff --exclude=python3-psycopg2 --exclude='postgresql18*' \
  --exclude='pgaudit*' --exclude=etcd --exclude='pgbackrest*' \
  --exclude=haproxy --exclude=keepalived --exclude=pgbouncer"

# Read the transaction list first (nothing is installed)
ssh patroni03 "dnf update --assumeno $HARIC"

pt-pause                            # Pause failover

# Start with the replicas
ssh patroni03 "dnf update -y $HARIC && systemctl reboot"
# Wait for SSH to come back
ssh patroni03 "systemctl is-active patroni"
pt-list                             # verify it is streaming

ssh patroni02 "dnf update -y $HARIC && systemctl reboot"
ssh patroni02 "systemctl is-active patroni"
pt-list

pt-resume                           # Re-enable failover

# Primary (with a switchover)
pt-switchover
ssh patroni01 "dnf update -y $HARIC && systemctl reboot"
pt-list
```

If "could not resolve dependencies" appears because of the exclusion, `--skip-broken` is not used;
the situation is investigated. To find the services affected by updated libraries,
`needs-restarting -s` **is not run on a DB node**: it reads the
`/proc/<pid>/smaps` file of every process (`mmap_lock` and page table walks on
large-memory PostgreSQL processes; impact not measured). To learn whether a
reboot is needed, the lightweight `needs-restarting -r` is used.

### 17.2 PostgreSQL Minor Version Update

> **WARNING:** `systemctl restart patroni` and `pt-switchover` - PostgreSQL restarts on that node (connections drop), the switchover causes a write outage (lab measurement: section 18.17). Maintenance window only. Do not run on a live system without approval.

```bash
# Current version
sudo -u postgres psql -c "SELECT version();"

# Check for an available package
dnf check-update postgresql18-server

# Rolling update
# Group: postgresql18* + pgaudit* (the extension is updated together with the server;
# if pgaudit is not installed the pattern matches nothing, the command does not fail)
for node in patroni03 patroni02; do
  ssh $node "dnf update -y 'postgresql18*' 'pgaudit*' && systemctl restart patroni"
  sleep 30
  pt-list
done

# Primary
pt-switchover
ssh patroni01 "dnf update -y 'postgresql18*' 'pgaudit*' && systemctl restart patroni"
pt-list && sudo -u postgres psql -c "SELECT version();"
```

### 17.3 Configuration Update with Ansible

> **WARNING:** `patroni-infra-kur.yml --tags patroni|pg_tune|limits` - changes configuration files, sysctl and resource limit settings on running nodes; it can trigger a service reload/restart. Impact not measured; preview with `--check --diff` first. Do not run on a live system without approval.

```bash
# Patroni configuration changed
ansible-playbook playbooks/patroni-infra-kur.yml --tags patroni

# OS tuning updated
ansible-playbook playbooks/patroni-infra-kur.yml --tags pg_tune

# Resource limits changed
ansible-playbook playbooks/patroni-infra-kur.yml --tags limits

# Single node
ansible-playbook playbooks/patroni-infra-kur.yml --tags patroni --limit patroni01

# Dry-run (preview)
ansible-playbook playbooks/patroni-infra-kur.yml --check --diff
```

> **Note:** These commands update files/services; they do not update the
> **PostgreSQL parameters in the DCS** of the running cluster. For that, use the
> `10-dcs-guncelle.yml` flow in section 17.5. The master playbook
> (`patroni-infra-kur.yml`) already includes this verification: after the 08-backup step
> (before 03-security) `10-dcs-guncelle.yml` runs as a **DRY-RUN**
> (tag: `dcs`). On a fresh installation the expected output is **"Değişiklik yok - DCS
> istenen durumla zaten uyumlu."** ("No change - the DCS already matches the desired state.") - this is the PROOF of the installation's consistency.
> If there is a difference a table is printed; applying it is the operator's decision
> (`-e dcs_apply=true` is valid in the master run as well).

### 17.4 Patroni Update (Rolling)

The cluster keeps running during a Patroni update; the replicas are updated first, then the primary.

> **Updated as a group:** `patroni`, `patroni-etcd` (depends on the exact
> `patroni` version) and Patroni's Python 3.12 layer
> (`python3.12*`, `py-consul`, `python3-ydiff`, `python3-psycopg2`) in the same dnf
> transaction. After installation the `patroni` RPM itself runs
> `systemctl try-restart patroni.service`; an additional
> `systemctl restart patroni` is NOT done (otherwise PostgreSQL restarts
> twice). **The package transaction is not started on the leader without a switchover first.**

```bash
# 1. Check the current Patroni version
patronictl version   # or: patroni --version

# 2. Check for the new version
dnf check-update 'patroni*' 'python3.12*'

# 3. Verify cluster state (all nodes must be healthy)
pt-list

# 4. Start with the replicas (one at a time)
for node in patroni03 patroni02; do
  echo "=== updating $node ==="
  ssh $node "dnf update -y 'patroni*' 'python3.12*' py-consul python3-ydiff python3-psycopg2"
  # the package restarts Patroni by itself (try-restart)
  sleep 15                    # Wait for Patroni to restart
  pt-list                     # Status check
  # verify it is back in the "streaming" state
done

# 5. Update the primary (first move the primary with a switchover)
pt-switchover                 # switch to patroni03 or patroni02
ssh patroni01 "dnf update -y 'patroni*' 'python3.12*' py-consul python3-ydiff python3-psycopg2"
sleep 15
pt-list                       # did patroni01 come back as a replica?

# 6. Final status check
pt-list && pt-history
patronictl version            # Are all nodes updated?
```

**Rollback:**

> **WARNING:** `dnf history undo` and `systemctl restart patroni` - PostgreSQL restarts on that node (connections drop); if run on the leader without a switchover first, there is a write outage. Do not run on a live system without approval.

```bash
# Go back to the previous package (using the yum history)
dnf history list patroni
dnf history undo <transaction_id>
systemctl restart patroni
```

### 17.5 Applying a vars.yml / auto_tune Change to a Running Cluster (10-dcs-guncelle.yml)

**Why a separate playbook is needed:** the `bootstrap.dcs` section in `patroni.yml`
is written to the DCS **only at the first bootstrap**. Later `vars.yml` or
auto_tune changes are NOT reflected in the DCS configuration of the running cluster,
even if `01-patroni.yml` is run again - silent drift builds up (observed in the lab:
`vars.yml` had `checkpoint_timeout=20min` while the DCS held 15min, `effective_io_concurrency`
was 1000 while it stayed at 200; 11 differences in total). `10-dcs-guncelle.yml` compares the desired state
(the patroni.yml template produced from vars.yml and auto_tune) with the DCS config of the running cluster
and applies the differences with `patronictl edit-config --apply` (MERGE/patch -
only the desired keys change, keys the operator added to the DCS by hand are
NOT TOUCHED).

**Procedure:**

> **WARNING:** `10-dcs-guncelle.yml -e dcs_apply=true` and `patronictl restart ... --pending --force` - if there is a parameter marked `[RESTART]`, PostgreSQL is restarted on all members one after another (connections drop, write outage on the leader). A run without parameters (dry-run) changes nothing. Do not run on a live system without approval.

```bash
# 1. Make the change in vars.yml (the source of truth)
vim inventory/group_vars/all/vars.yml

# 2. DRY-RUN - nothing is changed, only the difference table is shown
ansible-playbook playbooks/10-dcs-guncelle.yml

# 3. Read the difference table. Each row:
#    <path>  <old>  ->  <new>  [how]
#    [aninda]:  DCS/Patroni setting, effective immediately (ttl, loop_wait, ...)
#    [reload]:  applied without interruption via SIGHUP
#    [RESTART]: requires a PostgreSQL restart
#                (detected with a pg_settings.context='postmaster' query on the running cluster)
#    If there is no difference: "Değişiklik yok - DCS istenen durumla zaten uyumlu."

# 4. Apply (health pre-check + DCS backup + patch + read-back verification)
ansible-playbook playbooks/10-dcs-guncelle.yml -e dcs_apply=true

# 5. If there is a parameter marked RESTART, a safe rolling restart runs automatically
#    (see the ordering rule in section 7.6). To leave the restart to a maintenance window:
ansible-playbook playbooks/10-dcs-guncelle.yml -e dcs_apply=true \
    -e dcs_rolling_restart=false
# By hand in the maintenance window:
#   patronictl -c /etc/patroni/patroni.yml restart pg-cluster --pending --force

# 6. Verify
patronictl -c /etc/patroni/patroni.yml show-config
pt-list        # no "Pending restart" flag must remain
```

**Automatic safety steps during apply:**
1. `patroni.yml` is rendered from the current template on every node + SIGHUP reload
   (so that the local file does not drift either).
2. Cluster health is verified: exactly 1 leader + all members running/streaming
   (if unhealthy the playbook stops; a replica with unknown lag produces a WARNING).
3. The current DCS config is backed up to the controller (see below).
4. The patch is applied and **every patch value is verified by reading it back from the DCS** -
   if any value was not reflected the playbook fails with an error.
5. If a parameter requires RESTART, the shared rolling-restart script runs (section 7.6).

**Variables (passed with `-e`):**

| Variable | Default | What it does |
|----------|------------|--------------|
| `dcs_apply` | `false` | `false` = dry-run (difference table only); `true` = actually apply the changes |
| `dcs_rolling_restart` | `true` | Automatic safe rolling restart after a parameter marked RESTART; `false` = leave the flags, start by hand in the maintenance window |
| `dcs_force` | `false` | `true` = continue even when the cluster is unhealthy (NOT RECOMMENDED - only for deliberate intervention) |
| `dcs_backup_dir` | `logs/dcs-yedek` | Directory on the controller for the DCS config backup taken before apply |
| `dcs_size_tolerance_pct` | `1` | Only for size-typed (kB/MB/GB/TB) values: if the difference percentage is below this threshold it counts as formula noise and is not reported. `0` = tolerance off (exact comparison). Why it is needed: section 18.12 |

**DCS backup and rollback:** Before apply, the current DCS config is backed up on the controller
to the file `logs/dcs-yedek/dcs-config-<date>-<hourminutesecond>.yml`.
To roll back, prepare a patch file containing the OLD values from the backup and
apply it back with the same merge mechanism:

> **WARNING:** `patronictl edit-config --force --apply` - changes the DCS configuration on the whole cluster without asking for confirmation; for a parameter that requires RESTART the members go into the pending-restart state. Do not run on a live system without approval.

```bash
# List the backups
ls -lt logs/dcs-yedek/

# Example: return checkpoint_timeout to its old value
cat > /tmp/geri-al.json <<'EOF'
{"postgresql": {"parameters": {"checkpoint_timeout": "15min"}}}
EOF
patronictl -c /etc/patroni/patroni.yml edit-config pg-cluster \
  --force --apply /tmp/geri-al.json
# If a parameter requiring RESTART was rolled back, do not forget the rolling restart (section 7.6)
```

**Place in the installation flow:** Order of the master playbook (`patroni-infra-kur.yml`):
00 Preflight, 01 etcd+Patroni, 02 HAProxy, 08 Backup (optional),
10 DCS consistency verification (DRY-RUN), 03 Security, 04 PCP, 05 DB test,
06 Health report and finally 07 Aliases. On a fresh installation step 10 is expected to say
"Değişiklik yok" (no change) - the proof of installation consistency (see the note in section 17.3). To run only this
step: `ansible-playbook playbooks/patroni-infra-kur.yml --tags dcs`

> **Out of scope:** turning WAL archiving ON/OFF (a mode change) is NOT this playbook's
> job - the repo gate + stanza flow is in `08-backup.yml` (section 16.4).
> `10-dcs-guncelle.yml` only converges the archive parameters consistently with the
> current mode.

---

## 18. Troubleshooting Guide

### 18.1 Cluster Has No Primary

**Symptoms:** `pt-list` shows `no leader`, the application cannot connect.

> **WARNING:** `systemctl restart patroni` and `pt-failover` - PostgreSQL restarts, connections drop; a forced failover can cause data loss if it promotes a node that is behind (impact not measured). Do not run on a live system without approval.

```bash
infra-diagnose # Automatic analysis (node-type aware)

# Manual:
pt-list
etcd-health
journalctl -u patroni -n 100 | tail -30

# If etcd is healthy but there is no leader
systemctl restart patroni   # On all nodes
pt-failover                 # Last resort

# Is etcd reachable?
etcd-leader-key
```

### 18.2 High Replica Lag

> **WARNING:** `iperf3` - saturates the replication network for the duration of the measurement (impact not measured). `rm -rf /var/lib/pgwal/*` + `pt-reinit` - the replica's data is deleted and copied again from the leader (heavy read IO and network load on the leader, impact not measured; the cluster runs one replica short for the duration). Do not run on a live system without approval.

```bash
pg-repl-status

# On the replica
ssh patroni02 "sudo -u postgres psql -c \"SELECT now() - pg_last_xact_replay_timestamp() AS delay;\""

# Network test
ping -c 4 10.20.0.55
# iperf3 is not installed by default: dnf install -y iperf3 (available in the repo)
iperf3 -s   # On the replica
iperf3 -c 10.20.0.55   # From the primary

# Last resort: reinit
ssh patroni02 "rm -rf /var/lib/pgwal/*"
pt-reinit patroni02.example.com
```

### 18.3 etcd Quorum Loss

Detailed detection and resolution: [etcd-aksaklik-giderme-proseduru.md](etcd-aksaklik-giderme-proseduru.md)
sections 6 and 7.6. A member's data directory is **not emptied** before the member is removed from the cluster
(section 8.5).

> **WARNING:** `systemctl start etcd` - if retried repeatedly before the cause is fixed, the service unit hits its
> start limit. `systemctl restart etcd` is not run on healthy members: with the majority at its limit, losing a
> second member stops writes. Do not run on a live system without approval.

```bash
# Which members are offline?
etcd-health 2>&1

# On the offline node: read the cause from the journal
systemctl is-active etcd
journalctl -u etcd -n 50 --no-pager
ls -ld /var/lib/etcd/member

# If the data directory is in place, start the member (the majority forms once two members are up)
systemctl reset-failed etcd
systemctl start etcd
etcd-health
```

In the lab, writes returned 1 second after two members were started; Patroni was not touched. If a member does not
start, the table of causes is in section 7.1 of the procedure; for lost data see section 7.5 (one member) and 7.6
(two members).

### 18.4 Suspected Split-Brain

> **WARNING:** `systemctl stop patroni` - PostgreSQL stops on that node; if run on the wrong node (the real leader) there is a failover and a write outage. Do not run on a live system without approval.

```bash
# Look at the role each node reports for itself
for ip in 10.10.0.44 10.10.0.45 10.10.0.46; do
  echo -n "$ip: "
  curl -s --cacert /etc/patroni/tls/ca.crt https://$ip:8008/health | python3 -c \
    "import sys,json; d=json.load(sys.stdin); print(d.get('role','?'))"
done

# The real leader according to etcd
etcd-leader-key

# Stop the false primary (the one other than what etcd shows)
systemctl stop patroni   # On the false primary

# Start again (it will come back as a replica)
systemctl start patroni
pt-list
```

### 18.5 VIP Not Responding

> **WARNING:** `systemctl restart keepalived` - the VIP can move to another node, client connections drop (lab measurement, VIP takeover: section 18.17). `firewall-cmd --reload` - reloads the firewall rules; impact not measured. Do not run on a live system without approval.

```bash
infra-diagnose   # Automatic analysis (node-type aware)
kl-vip         # Where is the VIP?

# Keepalived status
ssh haproxy01 "systemctl status keepalived"
ssh haproxy02 "systemctl status keepalived"

# VRRP event log
kl-log-vrrp

# VRRP firewall rule
firewall-cmd --list-rich-rules | grep vrrp
# If missing:
firewall-cmd --add-rich-rule='rule protocol value="vrrp" accept' --permanent
firewall-cmd --reload

# Restart Keepalived
ssh haproxy01 "systemctl restart keepalived"
ssh haproxy02 "systemctl restart keepalived"
```

### 18.6 PgBouncer Connection Error

```bash
infra-diagnose # Automatic analysis (node-type aware)
pb-pools       # if cl_waiting > 0, increase pool_size

# Are the backend connections healthy?
psql -h /var/run/pgbouncer -p 6432 -U postgres pgbouncer -c "SHOW SERVERS;"

# Is the user in the userlist?
grep "appuser" /etc/pgbouncer/userlist.txt

# Does a direct PG connection work?
psql -h 10.10.0.43 -p 5432 -U postgres
```

### 18.7 io_uring Error (PG 18 Specific)

> **WARNING:** changing `io_method` with `pt-config-edit`, and `patroni-infra-kur.yml --tags patroni` - `io_method` requires a PostgreSQL restart (connections drop); the playbook's impact on a running cluster was not measured. Do not run on a live system without approval.

```bash
journalctl -u patroni | grep -i io_uring

# Kernel support
grep -i io_uring /boot/config-$(uname -r)   # (CONFIG_IO_URING - upper case)

# Security policy
grep io_uring /etc/sysctl.d/90-security.conf

# Temporary: turn io_uring off
pt-config-edit
# parameters: io_method: worker

# Permanent:
# inventory/group_vars/all/vars.yml: pg_io_method: "worker"
ansible-playbook playbooks/patroni-infra-kur.yml --tags patroni
```

### 18.8 Insufficient Huge Pages (PG 18 Specific)

> **WARNING:** `echo 600 > /proc/sys/vm/nr_hugepages` - the kernel tries to allocate contiguous memory (memory compaction, possible momentary stalls; impact not measured). `systemctl restart patroni` - PostgreSQL restarts; on the leader there is a failover/write outage. `--tags pg_tune` changes sysctl settings (impact not measured). Do not run on a live system without approval.

```bash
grep HugePages /proc/meminfo
# HugePages_Total: 0  (this is a problem!)

# Recalculate automatically with pg_tune
ansible-playbook playbooks/patroni-infra-kur.yml --tags pg_tune

# Manual
# 1GB shared_buffers, 2MB huge page:
echo 600 > /proc/sys/vm/nr_hugepages

# Restart PostgreSQL
systemctl restart patroni

grep HugePages_Free /proc/meminfo
```

### 18.9 Disk Full

> **WARNING:** `VACUUM FULL` - takes an `ACCESS EXCLUSIVE` lock on every table (the table cannot be read/written for the duration), rewrites the table and temporarily needs extra disk space; it can fail on a full disk. `CHECKPOINT` - a burst of heavy write IO. `du -sh .../data/*` - heavy metadata IO on a large data directory (impact not measured). `find ... -delete` - permanently deletes old etcd snapshots. Do not run on a live system without approval.

```bash
# Which directory?
df -h /var/lib/pgsql /var/lib/pgwal /var/lib/etcd /backup
du -sh /var/lib/pgsql/18/data/* | sort -rh | head -10

# Number of WAL segments (the data/pg_wal symlink points DIRECTLY to /var/lib/pgwal)
ls /var/lib/pgwal/ | wc -l

# Force a checkpoint
sudo -u postgres psql -c "CHECKPOINT;"

# Clean up old backups
find /backup -name "etcd-*.db" -mtime +14 -delete

# Clean up bloated tables
sudo -u postgres psql -d mydb -c "VACUUM FULL VERBOSE;"
```

### 18.10 High CPU/Memory

```bash
# Top consuming process
ps aux --sort=-%cpu | head -10

# Long queries
pg-slow

# Locks
pg-locks

# Buffer cache hit ratio
pg-cache-hit
# if below 0.99, increase shared_buffers

# cgroup memory state
infra-cgroup
cat /sys/fs/cgroup/system.slice/patroni.service/memory.current
```

### 18.11 Scenario: Patroni Timeline Mismatch

**Symptoms:** The replica cannot connect to the primary, the log shows this message:
`timeline X of the base backup is not in the history of the current timeline Y`

> **WARNING:** `pt-reinit`, `rm -rf /var/lib/pgsql/18/data/* /var/lib/pgwal/*`, `systemctl stop patroni` and `pg_basebackup` - all of the replica's data is deleted and copied again from the leader (heavy read IO and network load on the leader; impact not measured). If run on the wrong node there is data loss. Do not run on a live system without approval.

```bash
# 1. See the TL mismatch
pt-list
# TL column: if the replicas show a different TL, a reinit is needed

# 2. Check the TL of each node
for node in patroni01 patroni02 patroni03; do
  echo -n "$node TL: "
  curl -s --cacert /etc/patroni/tls/ca.crt https://patroni0${node: -1}.example.com:8008/health | \
    python3 -c "import sys,json; print(json.load(sys.stdin).get('timeline','?'))"
done

# 3. Verify which node is the primary
for ip in 10.10.0.44 10.10.0.45 10.10.0.46; do
  role=$(curl -s --cacert /etc/patroni/tls/ca.crt https://$ip:8008/health | python3 -c "import sys,json; print(json.load(sys.stdin).get('role','?'))" 2>/dev/null)
  echo "$ip: $role"
done

# 4. Reinit the problematic replica (if separate_wal: true, clean the WAL directory first)
ssh patroni02 "rm -rf /var/lib/pgwal/*"
pt-reinit patroni02.example.com

# 5. Follow the reinit progress
ssh patroni02 "journalctl -u patroni -f" &
pt-list   # wait until it is streaming

# 6. If reinit does not work - manual pg_basebackup
# Stop Patroni first
ssh patroni02 "systemctl stop patroni"
# Clean PGDATA and WAL
ssh patroni02 "rm -rf /var/lib/pgsql/18/data/* /var/lib/pgwal/*"
# Clone from the primary
ssh patroni02 "pg_basebackup -h 10.20.0.54 -p 5432 -U replicator \
  -D /var/lib/pgsql/18/data -Fp -Xs -R -P"
# Start Patroni
ssh patroni02 "systemctl start patroni"
pt-list
```

**Root cause:** Timeline mismatches usually come from:
- More than one failover happened while the replica was down
- Missing WAL segments on the replica
- A restore was done to the wrong point in time

### 18.12 10-dcs-guncelle Dry-Run Shows a Spurious shared_buffers Difference

**Symptoms:** Although no tuning change was made, the dry-run
reports a 1-2 MB difference such as `shared_buffers 2420MB -> 2421MB [RESTART]`;
the value moves by a few MB on every run.

**Root cause:** auto_tune derives the values from the server's CURRENT RAM/disk facts.
`MemTotal` can move by a few MB between reboots
(change in the crashkernel/kernel reservation) - this is formula noise; it is not a real
tuning difference.

```bash
# See the MemTotal variation
ansible patroni -m shell -a "grep MemTotal /proc/meminfo"

# Default protection: 1% tolerance on size-typed values (dcs_size_tolerance_pct: 1)
# - differences such as 2420MB versus 2421MB are ignored, real changes (>1%) are reported.
ansible-playbook playbooks/10-dcs-guncelle.yml
# Expected: "Değişiklik yok - DCS istenen durumla zaten uyumlu."

# The tolerance applies only to kB/MB/GB/TB values; int/bool are compared exactly.
# If you want an exact comparison (for audit purposes):
ansible-playbook playbooks/10-dcs-guncelle.yml -e dcs_size_tolerance_pct=0
```

**CAUTION:** Do not try to "fix" this spurious difference with `-e dcs_apply=true` -
it triggers an unnecessary rolling restart; on the next reboot the direction of the difference
can reverse.

### 18.13 WAL Archiver failed Counter Does Not Reset but the System Is Healthy

**Symptoms:** In the health report the archiver row shows a value such as `failed=6`
but the badge is green: `ok-gecmis-hata` ("ok - error in the past").
Backups and the WAL archive work without problems.

**Root cause:** `pg_stat_archiver.failed_count` is CUMULATIVE - transient errors
during installation (typical example: errors accumulated in the ~10 second retry window
before pgBackRest `stanza-create` completes) stay in the counter
forever. This is NOT a failure.

```bash
# Verify the chain yourself: the last success must be NEWER than the last failure
sudo -u postgres psql -c "
SELECT archived_count, failed_count,
       last_archived_time, last_failed_time,
       last_archived_time > last_failed_time AS zincir_saglikli
FROM pg_stat_archiver;"

# A real failure exists only in this case: last_failed_time > last_archived_time
# (the badge then becomes 'fail'); in that case check pgBackRest repo access (section 16.4)
```

**Action:** If `zincir_saglikli = t` (chain healthy) no action is needed. The counter is cleared only
by a statistics reset (`pg_stat_reset_shared('archiver')`) -
NOT RECOMMENDED as a routine because it erases the historical trace; the health decision is
already made by comparing times (see section 4.8).

### 18.14 Rolling Restart Timeout / Replica Is Restarted Again and Again

**Symptoms:** After `10-dcs-guncelle.yml` (or `08-backup.yml`) the rolling
restart step drags on; in `pt-list` the `Pending restart` flag of the same replica
comes back although it was restarted; the operation ends with a timeout.

**Root cause:** a controldata-bound parameter (`max_connections`,
`max_prepared_transactions`, `max_locks_per_transaction`,
`max_worker_processes`, `max_wal_senders`) is being LOWERED and the leader still
runs with the old (higher) value. The replica's flag CANNOT BE CLEARED before the leader
restarts with the lower value and the `XLOG_PARAMETER_CHANGE` record in the WAL reaches the replica
(details: section 7.6). Leader-last order restarts the replica endlessly in this
scenario - this is why the shared script switches to leader-first order on a decrease and
applies a cap of 2 restarts per member.

> **WARNING:** `patronictl restart ... --force` - PostgreSQL restarts without asking for confirmation; on the leader writes stop and connections drop for the duration. Do not run on a live system without approval.

```bash
# 1. See the pending reason(s) - is there a decrease?
patronictl -c /etc/patroni/patroni.yml list
# "Pending restart reason" e.g.: max_connections: 230->200  (this is a DECREASE)

# 2. Resolve by hand in the right order: LEADER FIRST
patronictl -c /etc/patroni/patroni.yml restart pg-cluster patroni01.example.com --force
# once the leader is back to running, the replicas:
patronictl -c /etc/patroni/patroni.yml restart pg-cluster patroni02.example.com --force
patronictl -c /etc/patroni/patroni.yml restart pg-cluster patroni03.example.com --force

# 3. Verify the flags are cleared
pt-list        # the "Pending restart" column must be empty
```

**Note:** The script (`roles/patroni/files/patroni-rolling-restart.py`) detects a decrease
automatically; manual intervention in this scenario is needed only if the script hit the cap/timeout
and failed. On failure the script exits with a non-zero exit
code - the Ansible task visibly becomes FAILED (the error is not swallowed).

### 18.15 Write TPS Drops Permanently After 60-80 Seconds

**Symptom:** a pgbench/application write load is fast for the first 1-1.5 minutes, then
TPS drops by more than half and levels off; when a read-heavy period comes in between, the
pattern resets. `patronictl list` is healthy, no errors in the log.

**Probable cause:** exhaustion of the storage layer's write cache - in VM
environments the host disk cache (~hundreds of MB) absorbs the first burst;
once it is full, the fsync latency of the real device shows up. There is no defect on the
PostgreSQL side; the commit path (WAL fsync + quorum acknowledgement) waits for the slow disk.

**Verification (while PostgreSQL is idle, 2-3 min):** a unique-block dsync probe on the WAL
file system - for the command and its interpretation see `DBA-HANDBOOK.md`
section 21.5. If MB/s drops permanently between the windows, storage is confirmed;
if it is constant the suspect is on the PostgreSQL side (checkpoint/autovacuum - diagnosis order in
section 21.5).

> **WARNING:** dsync probe - produces heavy synchronous write IO on the WAL file system; while PostgreSQL is running it can increase commit latency (impact not measured). Do not run on a live system without approval.

**Solution:** this is a hardware/hypervisor matter, not configuration - real
NVMe with PLP (see `donanim-onerileri.md` section 4) or reviewing the host disk cache
mode. Capacity planning is based on steady-state TPS.

---

### 18.16 Leader Restarted by Itself - Clock Jump Class

**Symptom:** The leader node restarted for no apparent reason; `uptime` was reset,
there is **no** clean shutdown in the PostgreSQL logs, **no** hardware/OOM record.
The cluster recovered with a failover; the event was over within a few seconds.

**Signature of this class** (from an observed case):

| Evidence | Where to look |
|---|---|
| **Backward** clock step | `journalctl -t systemd-journald -b -1 \| grep -i "time jump\|monotonic"` |
| chronyd stepping record | `journalctl -t chronyd --since -7d \| grep -i "step\|slew"` |
| Patroni loop stalling | `journalctl -u patroni -b -1 \| tail -50` (gap from the last line to the reset) |
| Watchdog reset | `journalctl -u etcd -b -1` + `last -x reboot` |

> **Use a source filter.** A general scan such as `journalctl \| grep "time jump"`
> also catches **your own command** (journald records command lines as
> well), which gives a false positive. Always narrow it down with
> `-t <unit>` / `-u <service>`.

**Mechanism:** a backward clock step leaves Patroni's HA loop waiting in
a sleep (the sleep is computed with wall-clock time: `loop_wait + X`); if the watchdog
is not fed for `ttl - safety_margin` = **15 s** it applies a reset. On the leader the practical threshold
is a backward step of about **10 s** (15 - loop_wait - loop duration). This is the **correct** behaviour: data integrity
is preserved, no split-brain occurs. The fault is in the clock source.

**Permanent solution (applied automatically):**
- **Single clock regulator:** `systemd-timesyncd` is masked, the `guest-set-time`
  capability of qemu-guest-agent is removed, only `chronyd` remains (the **TIME-03**
  check verifies this in every health report).
- **Measure first on the leader side:** before applying a correction the `chrony` role
  MEASURES the offset with `chronyd -Q`; if the offset is above `chrony_safe_offset_sec` (1 s)
  and the node is the leader, the installation **stops** without applying the correction -
  a planned switchover is done first (`chrony_leader_force: true` is the deliberate
  override).
- **Incident signature checks:** **TIME-04** (clock witnesses) and **PAT-07**
  (Patroni loop gap + watchdog) appear in the health report.

**Evidence collection:** `tools/olay-kanit-topla.sh` - collects the four witnesses with a source
filter, cross-checks them with MD5, reports in a single file.

> **WARNING:** `tools/olay-kanit-topla.sh` - on every node it reads the whole journal of the selected window, copies the PostgreSQL log directory and compresses it with tar+gzip (disk reads, CPU, temporary space in `/tmp`); impact not measured. Do not run on a live system without approval.

#### 18.16b If the hardware clock (RTC) is kept in local time

If you see **`RTC in local TZ: yes`** in the `timedatectl` output, this is the
silent source of clock jump incidents:

- `rtcsync` turns on the kernel's 11-minute mode; the kernel writes **UTC** into the RTC
  field, while user space takes the RTC to be **local time**. The RTC drifts by the
  UTC offset (**3 hours** for Europe/Istanbul).
- At the next boot the system starts with this shifted clock, chronyd makes a large **step**.
  So the problem repeats on every reboot.
- In regions with daylight saving time the RTC shifts a second time at the transition.

The correct mode is **UTC** (`RTC in local TZ: no`). The `chrony`
role fixes this with `timedatectl set-local-rtc 0` - this command **does not change the
system clock**, it only rewrites the RTC as UTC, and is therefore
safe on the leader node as well. The `rtc=UTC` field on the **TIME-03** row of the
health report verifies this on every run.

> **What does `leapsectz right/UTC` do, and what does it not do?** It only tells chrony where to
> read the leap second information from; it **does not interfere** with the system time
> zone or with how the RTC is interpreted (it is the RHEL 9 default).
> Its only requirement is that the file `/usr/share/zoneinfo/right/UTC` exists (tzdata);
> if it does not, chronyd writes a single error line and runs without leap second
> information. TIME-03 reports this file in the `leap_verisi=` field.

#### 18.16c Pre-installation time gate (preflight)

`00-preflight.yml` measures time before the installation starts and **stops** it if necessary:

| Check | Rule |
|---|---|
| **ZAMAN-01** | Clock difference **between** nodes at most `preflight_saat_sapma_max_sn` (5 s) - if exceeded the installation does not start |
| **ZAMAN-02** | More than one clock regulator cannot be active at the same time |
| **ZAMAN-03** | Sync/offset/RTC/qemu-ga state (informational; if chronyd is not there yet the `chrony` role will install it) |
| **ZAMAN-04** | Time zone consistency (informational; the `timezone` role aligns it) |

The reference is **not** the controller's clock - what is required is that the cluster is
consistent within itself. In an air-gapped environment it can be skipped with `preflight_saat_check: false`.

### 18.16d Recurring pitfalls and the checker

Some Ansible pitfalls met while developing playbooks and roles are
silent (the run looks "successful", the result is wrong). The project searches for them
statically (`tools/ansible-tuzak-denetle.py`, rules T1-T13); four examples:

| # | Pitfall | Symptom |
|---|---|---|
| T1 | A single apostrophe in a **comment** inside a shell block (`RTC'ye`) | `ERROR! failed at splitting arguments` - gives no line number |
| T2 | `inventory_hostname` in a `delegate_to` task | **localhost** is written to the report instead of the delegated node |
| T3 | Play-level `connection: local` + `delegate_to` | A task that should go to the node runs **on the controller** (rc=127 / empty data) |
| T4 | A `pkill -f`/`pgrep -f`/`journalctl -g` pattern matching **its own command** | The shell kills itself; the scan finds its own text |

```bash
tools/ansible-tuzak-denetle.py      # repository scan (0 findings expected)
tools/kalite-kapisi.sh              # syntax + lint + pitfalls, one command
tools/kalite-kapisi.sh --hizli      # lint is skipped (before commit)
git config core.hooksPath .githooks # automatic check before commit
```

The gate stands in three places: **before commit** (git hook), **before release**
(`kalite-kapisi.sh`) and **before installation** (`preflight_tuzak_check` inside
`00-preflight.yml`) - when AWX pulls a branch, code with a pitfall is caught in the first
seconds, not 90 minutes later.

**Rule:** process and journal patterns are always written either with a source filter
(`-t unit`, `-u service`, `-k`) or with the square bracket trick
(`"[e]tcd --name ..."`).

### 18.16e Returning Node Waits in the `starting` State (idle cluster)

**Symptom:** the old leader, coming up after a power loss or crash, shows as `Replica` / `starting` in the `patronictl list` output;
PostgreSQL runs and receives the stream from the leader but does not accept connections (`pg_isready`: `rejecting connections`).
The Patroni log shows the line "establishing a new patroni heartbeat connection" several times per second.

**Cause:** the node's consistency point is the leader's write position at the moment it returned. If the leader is idle at that moment and
the WAL segment has switched since the last write, there is no record at that position yet; the node waits for a record that does not exist. On a cluster
that receives writes the first write resolves this by itself. In a laboratory power-cut drill the wait took 5 minutes while the cluster was completely idle.

**Verification (read-only, on the leader):** if the insert position is ahead of the position flushed to disk and does not change, this is the situation.

```
psql -XAtc "select pg_current_wal_insert_lsn(), pg_current_wal_flush_lsn()"
```

**Solution (a single small WAL record on the leader; NO table or data change):**

```
psql -XAtc "select pg_logical_emit_message(false, 'hb', 'geri donen dugum')"
```

The node becomes `streaming` within a few tens of seconds (lab: 24 s). IMPACT: a single 58-byte record; on an idle cluster
one WAL segment (16 MB) is closed and archived when `archive_timeout` expires. Do not run it repeatedly: every call costs
one segment on an idle cluster.

**Leader record service (optional, off by default):** with `patroni_lider_kaydi_enabled: true`
`lider-kaydi.service` (leader record) is installed on every patroni node (`postgres` user, 60 s inner loop). On a replica it does
nothing; on the leader, if the single row of the `ha_izleme.lider_kaydi` table in the `postgres` database does not show itself and the current
timeline, it updates the row. As long as the same leader continues it does not write to the table.

```
ansible-playbook -i inventory/infra.yml playbooks/01-patroni.yml --tags lider_kaydi
psql -XAtc "select * from ha_izleme.lider_kaydi"          # current leader, timeline, time of change
journalctl -u lider-kaydi                                 # writes a line only on a state change
```

This service alone does NOT PREVENT the wait (lab observation: it wrote at the leader change, the node returned 13 min later and
still stayed in `starting` for 5 min). There is a second switch for that: while `patroni_lider_kaydi_durtme_enabled: true` (durtme = nudge), if a member
shows as `starting` in 2 consecutive rounds the leader updates the `son_durtme` field of the same row (at most 3 times per incident,
then a single warning line). The nudge code path was tested in the lab with a fake Patroni response; it has NOT been
TRIGGERED in a real wait (no wait occurred in two of the three power-cut drills). The wait does not occur on every return; under which condition it occurs
is not known for certain. LOAD: one local HTTP request per node every 60 s (two on the leader while the nudge is on); writes to the
database only at a leader change and at a nudge. Lab measurement (single measurement): memory 1.3 MB, 75-90 ms CPU in the first minute.
Outside the lab the impact was not measured. When turned off, the service and the script are removed, the table is NOT DROPPED.

### 18.17 Drills - proving the HA design

**Claiming** that the design works is not enough; these drills are run in a maintenance
window and their evidence goes into the report.

| Drill | Command | What it proves |
|---|---|---|
| Outage measurement | `ansible-playbook playbooks/14-kesinti-olcumu.yml -e kesinti_onay=EVET -e kesinti_senaryo=hepsi` | How many seconds the write outage lasts in the planned switchover, process crash and **node loss** classes |
| Memory exhaustion | `ansible-playbook playbooks/17-bellek-tatbikati.yml -e bellek_onay=EVET` | That the leaking agent dies in its own cgroup, the node does not panic, the database is not affected |
| etcd restore | `ansible-playbook playbooks/18-etcd-geri-yukleme-tatbikati.yml` | That the snapshot can **really** be restored and contains the cluster keys (does not touch the running cluster) |
| Manual event / power cut | `ansible-playbook playbooks/14-kesinti-olcumu.yml -e kesinti_onay=EVET -e kesinti_senaryo=elle -e kesinti_sure=900 -e kesinti_sonda_host=<non-leader node>` | The playbook applies no event, it only runs the probe; within that time the operator cuts the power of the leader VM from the hypervisor. Write outage on a real node loss (lab measurement: 20.57 s). The probe node and the first DB node (report copy) are not touched |
| Clock drill | `ansible-playbook playbooks/14-kesinti-olcumu.yml -e kesinti_onay=EVET -e kesinti_senaryo=saat_geri` | That a backward clock step of N s (default 11) on the leader triggers the watchdog (boot_id), the outage duration, etcd raft leader + leader lock lease TTL before/after. **Takes the leader to a hardware reset** - test environment/maintenance window only |

> **WARNING:** `14-kesinti-olcumu.yml` - applies a real switchover, process kill and node reboot; it causes a write outage (measurements below). `17-bellek-tatbikati.yml` - deliberately produces memory pressure and a cgroup OOM kill on the node; impact not measured outside the lab. `18-etcd-geri-yukleme-tatbikati.yml` - does not touch the running cluster, but the impact of the snapshot/restore IO was not measured. Maintenance window only. Do not run on a live system without approval.

**Do not mix up the outage classes** (laboratory measurements, 3 nodes):

| Class | Measured | Floor |
|---|---|---|
| Planned switchover | **3.99 s** | - (target at most 5 s) |
| Leader process crash (`kill -9`) | **0.50 s** | Patroni starts postgres in place |
| VIP takeover (keepalived) | **0.52 s** | - |
| **Leader node loss (reboot/power)** | **23.20 s** | **ttl (20 s)** - in this class 3-5 s is NOT possible with any setting |

> **Confirmed with three laboratory measurements:** if the reset leader is also the **etcd raft leader**, the raft
> election renews the lease TTLs, so the leader lock stays with the old leader, there is NO failover, the old leader comes back and is promoted
> again (**23.41 s**). If the raft leader is on another node the lock expires on time, failover **9.26 s**. This
> behaviour is accepted (within the target of at most 75 s, no split-brain). Known limitation: an outage of "at most 7 s" in this class
> cannot be achieved with the current settings; `etcdctl move-leader` automation + ttl 15 would require separate work.
> ttl/loop_wait/retry_timeout **are not changed**.

> **On a hardened system `/tmp` is `noexec`.** If you need to run a script by hand,
> put it under `/usr/local/sbin`; running it from `/tmp` gives
> "Permission denied" (rc=126) - this is about the mount option, not about
> permissions.

---

## 19. Disaster Recovery

### 19.1 Scenario A: A Single Node Crashed (Quorum Intact)

```bash
# Automatic failover must have taken place
pt-list

# Bring the node back
ssh patroni01 "systemctl start etcd && systemctl start patroni"

# It will be cloned as a replica
pt-list   # wait until it is streaming
```

### 19.2 Scenario B: Two Nodes Crashed (Quorum Loss)

Without a majority etcd does not answer membership commands (`member list` and `member remove` return
`context deadline exceeded`); therefore do not proceed by removing members. The leader demotes itself to read-only
after about 12 seconds; reads continue. The order below is the one applied in the lab (2026-12-08).

> **WARNING:** `systemctl start etcd` - if retried repeatedly before the cause is fixed, the service unit hits its
> start limit. Recovery from a single member (`force-new-cluster: true`) deletes the membership of the other
> members; apply it only if the data of the other two members is really lost. Do not run on a live system without
> approval.

```bash
# Which members are running?
etcd-health

# 1. First bring the crashed nodes back as they are: if the etcd data is in place, starting the service is enough
ssh patroni02 "systemctl reset-failed etcd; systemctl start etcd"
ssh patroni03 "systemctl reset-failed etcd; systemctl start etcd"
etcd-health
pt-list
```

Once two members are up the majority forms and writes return within 1 second; Patroni is not restarted and
`pt-failover` is not needed. If Patroni is stopped on the crashed nodes, start it after etcd is healthy
(`systemctl start patroni`).

If the etcd data of the two crashed nodes is lost: [etcd-aksaklik-giderme-proseduru.md](etcd-aksaklik-giderme-proseduru.md)
section 7.6 step 3 (recovery from a single member, then adding the members one by one).

### 19.3 Scenario C: All Patroni Nodes Crashed

```bash
# 1. Restore from the etcd snapshot (see section 16.2)
# 2. Restore the PG data with pg_basebackup / pgBackRest
# 3. If WAL archives exist, apply PITR
# 4. Start the cluster
for node in patroni01 patroni02 patroni03; do
  ssh $node "systemctl start etcd"
done
sleep 15
etcd-health

for node in patroni01 patroni02 patroni03; do
  ssh $node "systemctl start patroni"
done
pt-list
```

### 19.4 Scenario D: The HAProxy Layer Crashed Completely

```bash
# Connect directly to the Patroni nodes (temporary)
psql -h 10.10.0.44 -p 5432 -U postgres   # if patroni01 is the primary

# Find the new leader
pt-list | grep Leader

# Reinstall HAProxy
ansible-playbook playbooks/patroni-infra-kur.yml --tags haproxy
```

---

## 20. Security Management

### 20.1 Applying Hardening

> **WARNING:** `patroni-infra-kur.yml --tags security` - changes hardening settings (including sysctl) on running nodes; impact not measured. Do not run on a live system without approval.

```bash
ansible-playbook playbooks/patroni-infra-kur.yml --tags security

# Review the report
ls -lt reports/security-report-*.html | head -1
# Target: 0 AVC, all sysctl checks pass
```

### 20.2 SELinux

```bash
getenforce       # Must be Enforcing
setenforce 1     # Return from temporary permissive mode

# Custom modules
semodule -l | grep -E "haproxy-local|keepalived-local|my-rsyslogd|pcp"

# AVC log
ausearch -m avc -ts recent | tail -20
audit2why -a   # AVC explanation (consumes stdin inside a script/pipe - give it </dev/null)

# NEVER
# setenforce 0     (forbidden in production)
# selinux=0 kernel parameter (forbidden)
```

### 20.3 Ansible Vault - Moving to Production

> **WARNING:** `patroni-infra-kur.yml --tags patroni` - applies the password change to the running cluster; it can trigger a service reload/restart, and clients using the old password cannot connect. Impact not measured. Do not run on a live system without approval.

```bash
# 1. Vault password
echo 'GuvenliVaultSifresi' > .vault_pass
chmod 0400 .vault_pass

# 2. Encrypt and update the passwords
ansible-vault encrypt_string 'YeniSuperParola' --name 'super_password'
# Copy the output into vault.yml

ansible-vault edit inventory/group_vars/all/vault.yml

# 3. Apply the changes
ansible-playbook playbooks/patroni-infra-kur.yml --tags patroni
```

### 20.4 SSH Security

> **WARNING:** `systemctl reload sshd` and `firewall-cmd --remove-service=ssh` - a wrong setting or a wrong subnet cuts SSH access to the node completely (including Ansible). Verify with a second session before closing the open one. Do not run on a live system without approval.

```bash
# Turn off SSH password login (after the installation is complete)
# /etc/ssh/sshd_config:
PasswordAuthentication no
PermitRootLogin prohibit-password
MaxAuthTries 3
ClientAliveInterval 300

systemctl reload sshd

# Restrict SSH access to a specific subnet
firewall-cmd --add-rich-rule='rule family=ipv4 source address=10.10.0.0/23 service name=ssh accept' --permanent
firewall-cmd --remove-service=ssh --permanent
firewall-cmd --reload
```

### 20.5 Firewall Status

```bash
# Open ports
firewall-cmd --list-all

# What must be open on the Patroni nodes
firewall-cmd --list-ports
# 5432/tcp 8008/tcp 2379/tcp 2380/tcp 44321/tcp

# On the HAProxy nodes
# 5432/tcp 5433/tcp 7000/tcp 6432/tcp 6433/tcp
```

### 20.6 Audit Log

```bash
# Auditd status
systemctl status auditd

# Search for privilege changes
ausearch -m avc,USER_AUTH,USER_ROLE_CHANGE -ts recent

# PostgreSQL configuration change (PG 18 files are watched)
ausearch -k pg_config -ts today

# List all rules
auditctl -l
```

### 20.7 TLS/SSL - Single Switch (automatic, default: enabled)

TLS is **not configured by hand**. Four layers are managed with a single variable and
are ENABLED by default:

```yaml
# inventory/group_vars/all/vars.yml
infra_ssl_tls: enable      # enable | disable
```

> **WARNING:** `infra_ssl_tls` is chosen at installation only; it cannot be changed on a running cluster. In the lab
> (2026-12-08), a run with `disable` on a running cluster was stopped by the etcd role without changing any file
> (`DURDU: calisan etcd uyesinin semasi hedeften (http) farkli` - the scheme of the running etcd member differs
> from the target). When this check was bypassed, the etcd members that came up with the new scheme could not reach
> their peers, the majority was lost and writes stopped for about 6 minutes; the cluster was brought back by running
> again with the old value. Do not change this value on a live system.

| Layer | Protection (enable) |
|--------|-----------------|
| etcd (2379/2380) | mTLS - only CA-signed peers/clients connect |
| PostgreSQL (5432 + replication) | Server TLS + SCRAM; replication mTLS (`clientcert=verify-ca`) |
| Patroni REST (8008) | HTTPS; mutations such as switchover/restart require a client certificate |
| HAProxy (5432/5433, 7000) | Data plane TCP pass-through (PG's own TLS); health-check `check-ssl`; stats HTTPS |

In addition: PgBouncer `client_tls_sslmode=require` + `server_tls_sslmode=verify-ca`;
Keepalived stats check `https` + `--cacert`.

**Certificate management (`tls` role):** The internal CA (ECDSA) is generated on the controller;
a single certificate (server+client EKU) is distributed to each node. **The CA private key
never leaves the controller** (`<repo>/tls/`, in gitignore). Node paths:
`/etc/etcd/tls` for etcd, `/etc/patroni/tls` for PG/Patroni, `/etc/haproxy/tls` for HAProxy,
`/etc/pgbouncer/tls` for PgBouncer.

**To use a corporate CA:**

```yaml
tls_cert_source: provided
# under <repo>/tls/: ca.crt, <inventory_hostname>.crt, <inventory_hostname>.key
```

**Certificate renewal** (without a config change):

A node certificate is renewed in two cases: automatically in an ordinary run when its remaining lifetime falls
below `tls_yenileme_esigi_gun` (default 30 days), or deliberately with `-e tls_yenile=true`. A `--tags tls` run
without the flag does not touch a valid certificate (changed=0). Services are **not restarted**; the role has
the new certificate loaded online and verifies that the Patroni REST port serves the new certificate.

> **WARNING:** `ansible-playbook ... --tags tls -e tls_yenile=true` - replaces the certificate files on every node
> and makes PostgreSQL, Patroni, HAProxy and PgBouncer reload. In the lab (2026-12-08, 3 database and 2 HAProxy
> nodes) the database nodes took 33 seconds and the HAProxy nodes 62 seconds; writes on the leader were not
> interrupted, open sessions and new connections through the VIP did not drop, the leader and the VIP did not
> move. It was also tested under load: with a load average of 4.6 on the 4-core leader (58 pgbench clients through
> the VIP) there were no failed transactions in the three streams; the average latency over 5-second intervals
> peaked at 132 ms. The impact under heavier load is unknown. Do not run on a live system without approval.

```bash
# Deliberate renewal (-e tls_yenile=true is not needed if the lifetime is below the threshold)
ansible-playbook playbooks/01-patroni.yml --tags tls -e tls_yenile=true
ansible-playbook playbooks/02-haproxy.yml --tags tls -e tls_yenile=true

# Verification (on a database node): the certificate on disk and the one served by the REST port must match
openssl x509 -noout -fingerprint -sha256 -enddate < /etc/patroni/tls/server.crt
openssl s_client -connect <node address>:8008 </dev/null 2>/dev/null | openssl x509 -noout -fingerprint -sha256
```

Measured behaviour per service:

| Service | How the new certificate takes effect |
|---|---|
| etcd (2379, 2380) | By itself; it reads the file per connection, no action needed |
| PostgreSQL (5432) | The role calls `pg_reload_conf()` |
| Patroni REST (8008) | The role runs `systemctl reload patroni`; the new certificate is served after 4 to 5 seconds, the process and PostgreSQL do not restart |
| HAProxy (7000), PgBouncer (6432, 6433) | The role runs `systemctl reload`; process IDs do not change |

`patronictl restart` does **not** load the Patroni REST certificate (it only restarts PostgreSQL). The pgBackRest
certificates live in a separate directory (`/etc/pgbackrest/tls`) and are not renewed by this step; their renewal
was not tested.

**Verification (four layers):**

```bash
# etcd mTLS (in a login shell the ETCDCTL_CACERT/CERT/KEY envs are ready)
etcd-health          # or: etcdctl --endpoints="$ETCD_ENDPOINTS" endpoint health

# PostgreSQL SSL (is the connection encrypted?)
psql "host=10.10.0.43 port=5432 user=postgres sslmode=verify-ca sslrootcert=/etc/patroni/tls/ca.crt" \
  -c "SELECT ssl, version, cipher FROM pg_stat_ssl WHERE pid=pg_backend_pid();"

# Patroni REST HTTPS
curl --cacert /etc/patroni/tls/ca.crt https://10.10.0.44:8008/health

# HAProxy stats HTTPS
curl --cacert /etc/haproxy/tls/ca.crt -u admin:<vault_haproxy_stats_pass> https://10.10.0.43:7000/ -o /dev/null -w '%{http_code}\n'
```

**WARNING - do not switch from off to on, or from on to off, in a running cluster:** if the scheme of the
running member (http or https) differs from the target, the etcd role stops in both directions without changing
any file. In the laboratory the on-to-off switch was tried with this check disabled: when the members were
restarted one by one they could not reach each other and the majority was lost (see the WARNING at the start of
this section). The off-to-on switch was not tested. The value is chosen only at installation.

---

### 20.8 IPA-Managed User Lifecycle

Post-installation DBA/application account operations are done with a SINGLE command, with IPA and
PostgreSQL consistent (`12-kullanici-yonetimi.yml`):

```bash
# New DBA (IPA account + password + group + PG role + privileges):
ansible-playbook playbooks/12-kullanici-yonetimi.yml \
  -e kullanici_islem=ekle -e kullanici_ad=dba2 \
  -e kullanici_grup=ipa_dba -e kullanici_secenekler=CREATEDB,CREATEROLE

# Disable (IPA disable + PG NOLOGIN + terminate sessions) / re-enable:
ansible-playbook ... -e kullanici_islem=kapat -e kullanici_ad=dba2
ansible-playbook ... -e kullanici_islem=ac    -e kullanici_ad=dba2

# Delete from the WHOLE architecture (confirmation required; objects are REASSIGNED to postgres):
ansible-playbook ... -e kullanici_islem=sil -e kullanici_ad=dba2 -e kullanici_onay=EVET
```

Safety nets: `postgres`/`replicator`/`pg_*` cannot be targeted; delete is refused for a
user in the vars.yml list. Passwords are
under `~/.patroni-erisim/` (outside the repository, persistent - reports/
is cleaned periodically). A password change does not touch the repo: `kpasswd`
or the IPA web interface. Details: ipa-auth-el-kitabi.md.

## Appendix A: Production Go-Live Checklist

Every item must be verified after the installation is complete and before going to production.

```
[ ] 1.  All passwords in the vault updated with production values
        ansible-vault edit inventory/group_vars/all/vault.yml
        # no default value shipped with the template must remain - check:
        #   ansible-playbook playbooks/00-preflight.yml -e preflight_default_password_action=fail

[ ] 2.  Permission of the .vault_pass file set to 0400
        ls -la .vault_pass   # must be -r--------

[ ] 3.  The "0.0.0.0/0" rule removed from pg_hba.conf
        check the pg_hba list with pt-config-edit

[ ] 4.  Authentication added to the HAProxy stats page
        # in /etc/haproxy/haproxy.cfg: stats auth admin:GuvenliParola

[ ] 5.  TLS certificates installed (section 20.7)
        - etcd TLS active
        - Patroni REST API TLS active
        - PostgreSQL SSL active
        - PgBouncer TLS active

[ ] 6.  SSH password authentication turned off
        grep "PasswordAuthentication no" /etc/ssh/sshd_config

[ ] 7.  Backup strategy set up and tested
        - etcd snapshot cron active: crontab -u etcd -l
        - pg_basebackup test restore successful
        - pgBackRest stanza created: pgbackrest --stanza=pg-cluster info

[ ] 8.  Failover test completed successfully
        pt-switchover, then pt-list and pt-history

[ ] 9.  DR drill done (Appendix C)

[ ] 10. Monitoring and alerting system set up
        - Prometheus scrape configuration
        - Alertmanager alert rules
        - Grafana dashboards

[ ] 11. SELinux in Enforcing mode
        getenforce   # Enforcing

[ ] 12. Firewall rules allow only the required IPs and ports
        firewall-cmd --list-all   # On every node

[ ] 13. OOM protection verified
        for svc in etcd patroni; do
          pid=$(systemctl show $svc -p MainPID | cut -d= -f2)
          echo "$svc: $(cat /proc/$pid/oom_score_adj)"
        done
        # All must be -1000

[ ] 14. pt-list: 1 Leader and 2 Replica streaming
[ ] 15. etcd-health: 3/3 healthy
[ ] 16. ha-backends: pg_primary UP and pg_replicas UP
[ ] 17. kl-vip: VIP active
[ ] 18. pb-pools: cl_waiting = 0
[ ] 19. Security report (reports/security-report-*.html): 0 AVC
[ ] 20. Health report (reports/infra-health-*.html): all services green
        # Replication slots: wal_status=reserved, archiver: ok (section 4.8)
[ ] 21. DCS consistency: ansible-playbook playbooks/10-dcs-guncelle.yml
        # (dry-run) must print "Değişiklik yok - DCS istenen durumla zaten uyumlu." (section 17.5)
```

---

## Appendix B: Daily Routine Checklist

Commands to run every morning (start of the morning shift):

```bash
#!/bin/bash
# Daily HA health check - run on patroni01

echo "===== $(date '+%Y-%m-%d %H:%M') HA DAILY CHECK ====="

echo "--- CLUSTER STATE ---"
pt-list

echo "--- etcd HEALTH ---"
etcd-health

echo "--- HAProxy BACKEND ---"
ha-backends

echo "--- VIP ---"
kl-vip

echo "--- DISK USAGE ---"
infra-disk

echo "--- SERVICE STATES ---"
infra-services

echo "--- OOM CHECK (last 24 hours) ---"
infra-oom-check

echo "--- REPLICATION STATE ---"
pg-repl-status

echo "--- CRITICAL SYSTEM MESSAGES (last 24 hours) ---"
journalctl --since "24 hours ago" -p crit..emerg --no-pager | tail -20
```

Expected healthy output:
```
[ ] 1. pt-list: 1 Leader (running) and 2 Replica (streaming), same TL, Lag=0
[ ] 2. etcd-health: 3/3 healthy
[ ] 3. ha-backends: pg_primary UP and pg_replicas UP (at least 2 UP)
[ ] 4. kl-vip: 10.10.0.43 on haproxy01 or haproxy02
[ ] 5. infra-disk: /var/lib/pgsql and /var/lib/pgwal less than 80% full
[ ] 6. infra-services: etcd, patroni, haproxy, keepalived, pgbouncer all active
[ ] 7. infra-oom-check: "OOM kill yok" (no OOM kill)
[ ] 8. pg-repl-status: Replicas streaming, lag < 10MB
[ ] 9. Critical messages: output empty (healthy if there is no message)
```

If an anomaly is found, run the relevant `*-diagnose` alias:
- for a Patroni/etcd/HAProxy/VIP/PgBouncer problem, `infra-diagnose` on the relevant node
  (detects the node type, analyses all components); PG focused: `pg-diagnose`

---

## Appendix C: DR Drill Checklist (Every 6 Months)

A DR drill verifies that the procedures will work at the moment of a real disaster.
It is recommended to do it in the test environment every 6 months.

> **WARNING:** The steps in this list - `pt-switchover`, `systemctl stop patroni`, `systemctl stop keepalived`, `rm -rf /var/lib/pgwal/*` + `pt-reinit` and `etcdctl member remove` - cause service interruption and delete data. Do not run on a live system without approval.

```
[ ] 1.  etcd snapshot taken and verified (etcd-snapshot prints the file name)
        etcd-snapshot && etcdutl snapshot status /backup/etcd-manual-<date-time>.db

[ ] 2.  PostgreSQL basebackup test restore done
        pg_basebackup into a new directory, start patroni, pt-list must be OK

[ ] 3.  Planned switchover tested
        pt-switchover done, new leader verified with pt-list, pt-history reviewed

[ ] 4.  Failover simulation done (Patroni stopped on the primary)
        ssh patroni01 "systemctl stop patroni"
        pt-list: a new leader must be elected
        after ssh patroni01 "systemctl start patroni" it must come back as a replica

[ ] 5.  VIP move tested
        ssh haproxy01 "systemctl stop keepalived"
        kl-vip: haproxy02 must become MASTER
        ssh haproxy01 "systemctl start keepalived"

[ ] 6.  Replica reinit tested
        ssh patroni02 "rm -rf /var/lib/pgwal/*"
        after pt-reinit patroni02.example.com, pt-list must show streaming

[ ] 7.  etcd quorum recovery test done
        Recovery from a single member (etcd-aksaklik-giderme-proseduru.md section 7.6) applied on a test cluster

[ ] 8.  HAProxy/VIP reinstallation tested
        ansible-playbook playbooks/02-haproxy.yml --check

[ ] 9.  RTO/RPO targets measured and documented
        - Time until the service is reachable after failover (RTO target: < 30 s)
        - Data loss since the last successful checkpoint (RPO target: < 60 s)

[ ] 10. All procedures are in the document, up to date and working
```

---

## Appendix D: Performance Tuning

### D.0 Disk Calibration - Parameters by Measurement, Not by Guess

Hardware-class tables ("1.0 for NVMe") can mislead (e.g. the write
cache effect - section 18.15). On new storage (especially on a move to physical FC-NVMe):

> **WARNING:** `11-disk-kalibrasyon.yml -e disk_kalib_full=true` - produces heavy IO on the data/WAL disks with `fio` and a dsync probe; on a running database it can increase query and commit latency (impact not measured). Do not run on a live system without approval.

```bash
ansible-playbook playbooks/11-disk-kalibrasyon.yml -e disk_kalib_full=true
# Report: reports/disk-kalibrasyon-<host>-<date>.txt
#   random_page_cost (8k random/sequential ratio), effective_io_concurrency
#   (IOPS plateau), fsync median/p95 + two-regime (cache exhaustion) detection
# Apply: update vars.yml, then run 10-dcs-guncelle.yml (a reload is enough)
```

### D.1 PostgreSQL Parameter Optimization

Through the Patroni DCS, parameter changes for the whole cluster are applied with one command:

```bash
pt-config-edit
```

```yaml
bootstrap:
  dcs:
    postgresql:
      parameters:
        # --- Memory ---
        shared_buffers:             '1GB'     # ~25% of RAM
        effective_cache_size:       '3GB'     # ~75% of RAM (estimated OS cache)
        work_mem:                   '16MB'    # max_connections x work_mem < RAM x 0.25
        maintenance_work_mem:       '256MB'   # For VACUUM, CREATE INDEX, REINDEX
        huge_pages:                 'try'     # Huge pages (HugeTLB - performance)

        # --- WAL ---
        wal_buffers:                '64MB'
        wal_compression:            'lz4'     # PG 15+: lz4 / zstd / pglz / off
        max_wal_size:               '2GB'
        min_wal_size:               '512MB'
        checkpoint_completion_target: 0.9

        # --- I/O ---
        random_page_cost:           1.1       # For SSD (HDD: 4.0)
        effective_io_concurrency:   200       # For SSD (HDD: 2)
        io_method:                  'io_uring' # PG 18: io_uring / worker / sync

        # --- Connections ---
        max_connections:            250
        idle_in_transaction_session_timeout: '10min'  # Kill zombie sessions
        lock_timeout:               '5s'

        # --- Parallelism ---
        max_parallel_workers:             4
        max_parallel_workers_per_gather:  2
        max_worker_processes:             8

        # --- Planner ---
        default_statistics_target:  100
        from_collapse_limit:        8
        join_collapse_limit:        8

        # --- Logging ---
        log_min_duration_statement:   500     # log queries above 500ms
        log_checkpoints:              'on'
        log_lock_waits:               'on'
        log_temp_files:               0       # Log all temp files
        log_autovacuum_min_duration:  250     # log autovacuum above 250ms
        deadlock_timeout:             '1s'
```

> **WARNING:** `patronictl restart pg-cluster --scheduled now` - PostgreSQL restarts on all members; connections drop, writes stop. The impact of the parameter changes (`pt-config-edit`, `patronictl reload`) on a running workload was not measured. Do not run on a live system without approval.

```bash
# After the change - which parameters are waiting for a restart?
pt-list   # "Pending restart" column

# Those for which a reload is enough (most parameters)
patronictl -c /etc/patroni/patroni.yml reload pg-cluster

# Those that require a restart (shared_buffers, huge_pages, max_connections etc.)
patronictl -c /etc/patroni/patroni.yml restart pg-cluster --scheduled now
```

### D.2 HAProxy Performance Tuning

```haproxy
# Values generated by the project (abridged; full sample: section 9.6). They are changed
# through vars.yml and auto_tune, not by hand.
global
    maxconn 4000                    # auto_tune: nbthread x 2000
    nbthread 2                      # auto_tune: max(2, min(8, vCPU/4))

defaults
    timeout connect 5s
    timeout client  8h              # long silent DB operations must not be cut
    timeout server  8h
    timeout check   2s
    timeout queue   5s              # Connection queue timeout

backend pg_primary
    balance first                   # write traffic goes to the single primary
    default-server inter 500ms downinter 250ms fastinter 250ms rise 1 fall 2 on-marked-down shutdown-sessions
```

```bash
# Show the current number of connections
echo "show info" | socat stdio /var/run/haproxy/admin.sock | \
  grep -E "CurrConns|MaxConn|Uptime"

# Load per thread
echo "show info" | socat stdio /var/run/haproxy/admin.sock | grep Thread
```

### D.3 PgBouncer Sizing

```
Basic formula:
  default_pool_size = pg_max_connections / (databases x users)

Example: 200 PG connections, 5 users, 2 databases:
  default_pool_size = 200 / (5 x 2) = 20

max_client_conn = application_thread_count x 1.5-2
  for 500 threads, max_client_conn = 750-1000
```

```ini
pool_mode = transaction       # transaction mode is recommended
max_client_conn = 1000
default_pool_size = 20
reserve_pool_size = 5
reserve_pool_timeout = 5
```

```bash
# Watch pool saturation (cl_waiting > 0 = the pool is congested)
psql -h /var/run/pgbouncer -p 6432 -U postgres pgbouncer -c "SHOW POOLS;"
```

### D.4 Slow Query Analysis

> **WARNING:** a `shared_preload_libraries` change requires a PostgreSQL restart (connections drop). `pg_stat_statements_reset()` permanently deletes the accumulated query statistics. Do not run on a live system without approval.

```sql
-- install the pg_stat_statements extension (once, on the primary)
CREATE EXTENSION IF NOT EXISTS pg_stat_statements;

-- enable pg_stat_statements (patronictl edit-config)
-- shared_preload_libraries: 'pg_stat_statements'
-- pg_stat_statements.max = 10000
-- pg_stat_statements.track = all

-- The 10 queries with the highest total time
SELECT
  round(total_exec_time::numeric, 2)  AS total_ms,
  calls,
  round(mean_exec_time::numeric, 2)   AS mean_ms,
  round((100 * total_exec_time / sum(total_exec_time) OVER ())::numeric, 2) AS pct,
  left(query, 120)                    AS query
FROM pg_stat_statements
ORDER BY total_exec_time DESC
LIMIT 10;

-- Queries with the slowest mean time
SELECT calls, round(mean_exec_time::numeric, 2) AS mean_ms,
       stddev_exec_time::int AS stddev_ms, left(query, 120)
FROM pg_stat_statements
WHERE calls > 10
ORDER BY mean_exec_time DESC
LIMIT 10;

-- Most frequently called queries
SELECT calls, round(mean_exec_time::numeric, 2) AS mean_ms, left(query, 120)
FROM pg_stat_statements
ORDER BY calls DESC
LIMIT 10;

-- Queries with I/O pressure (high shared_blks_read)
SELECT shared_blks_read, shared_blks_hit,
       round(shared_blks_hit::numeric/(shared_blks_hit+shared_blks_read+1)*100,1) AS hit_pct,
       left(query, 120)
FROM pg_stat_statements
WHERE shared_blks_read > 1000
ORDER BY shared_blks_read DESC
LIMIT 10;

-- Reset the statistics (after the analysis is complete)
SELECT pg_stat_statements_reset();
```

### D.5 Index Analysis

> **WARNING:** `pg_prewarm` - reads the whole table from disk (heavy read IO) and can push other pages out of the cache; impact not measured. Do not run on a live system without approval.

```sql
-- Unused indexes (idx_scan = 0)
SELECT schemaname, relname, indexrelname,
       pg_size_pretty(pg_relation_size(indexrelid)) AS size
FROM pg_stat_user_indexes
WHERE idx_scan = 0
  AND indexrelname NOT LIKE '%pkey%'
  AND indexrelname NOT LIKE '%uniq%'
ORDER BY pg_relation_size(indexrelid) DESC;

-- Large indexes
SELECT schemaname, relname, indexrelname,
       pg_size_pretty(pg_relation_size(indexrelid)) AS index_size,
       idx_scan
FROM pg_stat_user_indexes
ORDER BY pg_relation_size(indexrelid) DESC
LIMIT 20;

-- Missing index candidates (sequential scans > index scans)
SELECT schemaname, relname,
       seq_scan, seq_tup_read,
       idx_scan,
       CASE WHEN seq_scan > 0
            THEN round(seq_tup_read::numeric / seq_scan, 0)
            ELSE 0
       END AS avg_seq_reads
FROM pg_stat_user_tables
WHERE seq_scan > 100
  AND seq_tup_read / GREATEST(seq_scan, 1) > 1000
ORDER BY seq_tup_read DESC
LIMIT 20;

-- Cache hit ratio (should be >0.99)
SELECT
  sum(heap_blks_hit)::float / NULLIF(sum(heap_blks_hit) + sum(heap_blks_read), 0) AS cache_hit_ratio
FROM pg_statio_user_tables;

-- If low, increase shared_buffers or load the table into the cache with pg_prewarm
CREATE EXTENSION IF NOT EXISTS pg_prewarm;
SELECT pg_prewarm('public.my_large_table');
```

### D.6 Checkpoint and WAL Analysis

```sql
-- Checkpoint statistics (PG 17+: pg_stat_checkpointer;
-- the old pg_stat_bgwriter columns do not exist in PG 18)
SELECT num_timed, num_requested,
       write_time / 1000 AS write_sec,
       sync_time / 1000  AS sync_sec,
       buffers_written, stats_reset
FROM pg_stat_checkpointer;

-- bgwriter side:
SELECT buffers_clean, maxwritten_clean, buffers_alloc FROM pg_stat_bgwriter;

-- Buffers written by the backend itself (old buffers_backend) are now in pg_stat_io:
SELECT sum(writes) FROM pg_stat_io
WHERE backend_type='client backend' AND object='relation';

-- if num_requested is high, increase max_wal_size
-- or increase checkpoint_completion_target

-- WAL generation rate
SELECT pg_size_pretty(pg_wal_lsn_diff(pg_current_wal_lsn(), '0/0'::pg_lsn)) AS total_wal;

-- WAL statistics (PG 18)
SELECT wal_records, wal_fpi,
       pg_size_pretty(wal_bytes::bigint)  AS wal_bytes,
       wal_buffers_full, stats_reset
FROM pg_stat_wal;

-- WAL write/fsync times (PG 17+: pg_stat_io):
SELECT writes, fsyncs,
       round(write_time::numeric,2) AS write_ms,
       round(fsync_time::numeric,2) AS fsync_ms
FROM pg_stat_io WHERE object = 'wal' AND writes > 0;
```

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
| `etcd-leader-key` | etcd | `etcdctl --endpoints="$ETCD_ENDPOINTS" get /service/<patroni_scope>/leader` |
| `etcd-members` | etcd | `etcdctl --endpoints="$ETCD_ENDPOINTS" member list --write-out=table` |
| `etcd-snapshot` | etcd | `(f=/backup/etcd-manual-$(date +%F-%H%M%S).db; etcdctl --endpoints=<etcd_scheme>://<node_cluster_ip>:2379 snapshot save "$f" && echo "Snapshot: $f")` |
| `ha-backends` | HAProxy | shell function (runs several commands; defined in the alias file under `/etc/profile.d`) |
| `ha-disable-server` | HAProxy | `ha-drain` |
| `ha-enable-server` | HAProxy | `ha-ready` |
| `ha-info` | HAProxy | `$_HA_CLI show info 2>/dev/null \|\| _pa_err "HAProxy socket bulunamadı"` |
| `ha-reload` | HAProxy | `systemctl reload haproxy` |
| `ha-status` | HAProxy | `systemctl status haproxy` |
| `infra-cgroup` | System resources | `systemctl status user-$(id -u).slice --no-pager 2>/dev/null \| head -12` |
| `infra-cpu` | System resources | `top -bn1 \| head -5` |
| `infra-diagnose` | Full diagnosis | shell function (runs several commands; defined in the alias file under `/etc/profile.d`) |
| `infra-disk` | System resources | `df -hT \| grep -E "Filesystem\|xfs\|ext4\|/dev/"` |
| `infra-mem` | System resources | `free -h` |
| `infra-oom-check` | Security | `journalctl -k --no-pager \| grep -i "oom\\|out of memory" \| tail -10` |
| `infra-services` | Local services | `infra-status` |
| `kl-log-vrrp` | Keepalived | `journalctl -u keepalived -n 50 --no-pager \| grep -iE "VRRP\|master\|backup\|priority"` |
| `kl-status` | Keepalived | `systemctl status keepalived` |
| `kl-vip` | Keepalived | `ip addr \| grep -q "<haproxy_vip>" && _pa_ok "VIP <haproxy_vip> bu düğümde AKTİF (MASTER)" \|\| _pa_warn "VIP bu düğümde YOK (BACKUP)"` |
| `pb-pools` | PgBouncer | `$_PB_ADMIN -c "SHOW POOLS;" 2>/dev/null` |
| `pb-reload` | PgBouncer | `$_PB_ADMIN -c "RELOAD;" 2>/dev/null && $_PB_RO_ADMIN -c "RELOAD;" 2>/dev/null && _pa_ok "Her iki havuz yeniden yüklendi"` |
| `pb-status` | PgBouncer | `systemctl status pgbouncer pgbouncer-ro` |
| `pg-cache-hit` | Cache / performance | `$_PSQL -c "SELECT datname, round(100*blks_hit/NULLIF(blks_hit+blks_read,0),2) AS cache_hit_pct, blks_hit, blks_read FROM pg_stat_database WHERE datname NOT LIKE 'template%' ORDER BY cache_hit_pct;" postgres` |
| `pg-diagnose` | Troubleshooting | shell function (runs several commands; defined in the alias file under `/etc/profile.d`) |
| `pg-locks` | Locks | `$_PSQL -c "SELECT l.pid, mode, granted, relation::regclass AS table, left(a.query,80) AS query FROM pg_locks l JOIN pg_stat_activity a USING(pid) WHERE relation IS NOT NULL ORDER BY granted, pid;" postgres` |
| `pg-primary` | Connection | `$PSQL_BIN -h <haproxy_vip> -p <haproxy_write_port> -U postgres postgres` |
| `pg-repl-status` | Replication | `$_PSQL -c "SELECT application_name, client_addr, state, write_lag, flush_lag, replay_lag, sync_state FROM pg_stat_replication ORDER BY application_name;" postgres` |
| `pg-replica` | Connection | `pg-connect-ro` |
| `pg-slow` | Slow queries / pg_stat_statements | `$_PSQL -c "SELECT pid, usename, now()-query_start AS duration, left(query,100) AS query, state, wait_event FROM pg_stat_activity WHERE state != 'idle' AND now()-query_start > interval '5 seconds' ORDER BY duration DESC;" postgres` |
| `pt-config-edit` | Configuration | `patronictl -c $PATRONI_CONFIG edit-config` |
| `pt-config-show` | Configuration | `patronictl -c $PATRONI_CONFIG show-config` |
| `pt-failover` | Leader / switchover / maintenance | `patronictl -c $PATRONI_CONFIG failover` |
| `pt-history` | Cluster status | `patronictl -c $PATRONI_CONFIG history` |
| `pt-list` | Cluster status | `patronictl -c $PATRONI_CONFIG list` |
| `pt-pause` | Leader / switchover / maintenance | `patronictl -c $PATRONI_CONFIG pause` |
| `pt-reinit` | Leader / switchover / maintenance | `patronictl -c $PATRONI_CONFIG reinit <patroni_scope>` |
| `pt-resume` | Leader / switchover / maintenance | `patronictl -c $PATRONI_CONFIG resume` |
| `pt-switchover` | Leader / switchover / maintenance | `patronictl -c $PATRONI_CONFIG switchover` |

<!-- takma-ad-eki: son -->
