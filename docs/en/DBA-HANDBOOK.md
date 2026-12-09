# PATRONI HA CLUSTER - DATABASE ADMINISTRATOR HANDBOOK

**English** | [Türkçe](../tr/DBA-HANDBOOK.md)

**Version:** v2.6.1 (2026-12-09) | **Support:** destek@akyuz.tech

**Scope:** PostgreSQL 18 | Patroni | HA Cluster | Performance | Security | PG18 New Features | Internal Architecture | Capacity Planning

---

## Table of Contents

- [1. Environment and Connection](#1-environment-and-connection)
- [2. PostgreSQL 18 New Features](#2-postgresql-18-new-features)
- [3. Cluster Management (From Patroni's Point of View)](#3-cluster-management-from-patronis-point-of-view)
- [4. Replication Management](#4-replication-management)
- [5. Database Objects](#5-database-objects)
- [6. Performance and Tuning](#6-performance-and-tuning)
- [7. Query Optimisation](#7-query-optimisation)
- [8. Vacuum and Autovacuum](#8-vacuum-and-autovacuum)
- [9. WAL and Checkpoint](#9-wal-and-checkpoint)
- [10. Backup and Recovery](#10-backup-and-recovery)
- [11. User and Role Management](#11-user-and-role-management)
- [12. pg_stat Views](#12-pg_stat-views)
- [13. Extension Management](#13-extension-management)
- [14. Large Table and Schema Operations](#14-large-table-and-schema-operations)
- [15. pgBouncer and Connection Pooling](#15-pgbouncer-and-connection-pooling)
- [16. Troubleshooting](#16-troubleshooting)
- [17. Performance Testing with pgbench](#17-performance-testing-with-pgbench)
- [18. Maintenance Calendar](#18-maintenance-calendar)
- [19. SQL Templates Quick Reference](#19-sql-templates-quick-reference)
- [20. PostgreSQL Internal Architecture](#20-postgresql-internal-architecture)
- [21. Connection Management - Advanced](#21-connection-management---advanced)
- [22. Row Level Security (RLS)](#22-row-level-security-rls)
- [23. Major Version Upgrade](#23-major-version-upgrade)
- [24. Capacity Planning](#24-capacity-planning)
- [25. I/O Tuning](#25-io-tuning)
- [26. High-Performance Cluster Design](#26-high-performance-cluster-design)
- [27. Monitoring with Prometheus](#27-monitoring-with-prometheus)
- [28. Security (DBA Perspective)](#28-security-dba-perspective)
- [29. WAL Analysis with pg_waldump](#29-wal-analysis-with-pg_waldump)
- [30. Parallel Query and JIT - In Detail](#30-parallel-query-and-jit---in-detail)
- [Appendix A: Performance Tuning Quick Reference (YAML)](#appendix-a-performance-tuning-quick-reference-yaml)
- [Appendix B: Diagnostic Queries Quick Reference](#appendix-b-diagnostic-queries-quick-reference)

---

## 1. Environment and Connection

### 1.1 Connection Endpoints

| Connection | Host | Port | Description |
|----------|------|------|----------|
| **Application write** | 10.10.0.43 (VIP) | 6432 | Primary through PgBouncer |
| **Application read** | 10.10.0.43 (VIP) | 6433 | Replicas through PgBouncer |
| **DBA direct** | 10.10.0.44 | 5432 | Patroni Primary (patroni01) |
| **DBA direct** | 10.10.0.45 | 5432 | Patroni (patroni02) |
| **DBA direct** | 10.10.0.46 | 5432 | Patroni (patroni03) |

```bash
# Connection examples
psql -h 10.10.0.43 -p 6432 -U postgres -d mydb          # PgBouncer write
psql -h 10.10.0.43 -p 6433 -U readonly_user -d mydb     # PgBouncer read
psql -h 10.10.0.44 -p 5432 -U postgres -d mydb          # Direct to primary

# Admin aliases (on patroni nodes)
pg-primary    # psql to the primary
pg-replica    # psql to a replica
```

### 1.2 Connection Parameters (psql)

```bash
# .pgpass - passwordless access
echo "10.10.0.43:6432:*:postgres:SuParola" >> ~/.pgpass
chmod 0600 ~/.pgpass

# Connection string
psql "host=10.10.0.43 port=6432 dbname=mydb user=appuser sslmode=prefer"

# pgBouncer transaction mode limitations:
# - SET, LISTEN, NOTIFY, PREPARE, COPY - require session mode
# - prepared statements: use with care, with server_reset_query_always=1
```

### 1.3 Basic Status Queries

```sql
-- PG version
SELECT version();

-- Which server? (Primary or replica?)
SELECT pg_is_in_recovery(),
       inet_server_addr(),
       current_timestamp;

-- Active connections
SELECT count(*), state, datname
FROM pg_stat_activity
GROUP BY state, datname
ORDER BY count DESC;

-- Cluster start time
SELECT pg_postmaster_start_time();
```

---

## 2. PostgreSQL 18 New Features

### 2.1 io_uring - Linux Async I/O

```sql
SHOW io_method;   -- io_uring | worker | sync
```

**io_uring** (project default - `pg_io_method: "io_uring"`; the PostgreSQL default is `worker`; kernel 5.1+, RHEL 9 compatible):
- Eliminates the overhead of the traditional `pread/pwrite` syscalls
- Throughput gain (20-40%), especially on I/O-heavy workloads
- Measured with `pg_stat_io`

```sql
-- Watch the effect of io_uring
SELECT backend_type, object, context,
       reads, writes, extends,
       read_time::bigint AS read_ms,
       write_time::bigint AS write_ms
FROM pg_stat_io
WHERE reads + writes > 0
ORDER BY reads + writes DESC
LIMIT 20;
```

If you run into problems:
```sql
-- io_method cannot be changed temporarily in a session; it needs a restart
-- Permanent: pg_io_method: "worker" in vars.yml
SHOW io_method;
```

### 2.2 WAL Compression - lz4

```sql
SHOW wal_compression;   -- lz4 (default)
```

Advantages of **lz4**:
- 3-5x faster compression and 2x faster decompression than `pglz`
- Reduces WAL traffic by 20-60% (workload dependent)
- Low CPU cost

```sql
-- Monitoring WAL size (PG 18: pg_stat_wal has NO wal_fpi_bytes column;
-- FPI pressure is tracked through the record-count ratio)
SELECT wal_records, wal_fpi, wal_bytes,
       round(wal_fpi::numeric / NULLIF(wal_records, 0) * 100, 2) AS fpi_kayit_pct,
       stats_reset
FROM pg_stat_wal;

-- If the FPI (Full Page Image) ratio is > 30%:
--   - increase checkpoint_completion_target
--   - with wal_log_hints: on the FPI ratio is higher; this is expected
```

Comparison of compression algorithms:
| Algorithm | Speed | Ratio | Recommended Use |
|-----------|-----|------|-------------------|
| `lz4` | Very fast | Good | Default, OLTP |
| `pglz` | Slow | Medium | Legacy systems |
| `zstd` | Fast | Best | Large FPIs, slow network |
| `off` | Fastest | None | NVMe + high bandwidth |

### 2.3 summarize_wal - Incremental Backup

```sql
SHOW summarize_wal;  -- off (default)
```

When `summarize_wal = on`, PG 18 produces a summary for every WAL file.
These summaries are required for incremental `pg_basebackup`.

> **WARNING:** `pg_basebackup --checkpoint=fast` - triggers an immediate checkpoint on the source node and reads the data directory (heavy IO); impact not measured. `patroni-infra-kur.yml --tags patroni` - redeploys the configuration to all patroni nodes; impact not measured. Do not run on a live system without approval.

```bash
# Enable for incremental backup
# inventory/group_vars/all/vars.yml:
#   pg_summarize_wal: "on"
ansible-playbook playbooks/patroni-infra-kur.yml --tags patroni

# Incremental backup (requires a manifest)
pg_basebackup -h 10.10.0.45 -p 5432 -U replicator \
  --incremental=<manifest-file> \
  -D /backup/pg-incr-$(date +%F) -Ft --checkpoint=fast
```

### 2.4 allow_alter_system

```sql
SHOW allow_alter_system;  -- off (project value; the PostgreSQL default is on)
```

When it is `off`, the `ALTER SYSTEM SET ...` and `ALTER SYSTEM RESET ...` commands are blocked; this project installs with `pg_allow_alter_system: "off"`.
In a Patroni cluster, prefer `patronictl edit-config` over `ALTER SYSTEM`.

> **WARNING:** `10-dcs-guncelle.yml -e dcs_apply=true` - if there is a parameter difference that requires a RESTART, it restarts the cluster members one by one (rolling restart; connections on the member being restarted are dropped). `pt-config-edit` - propagates the change to the whole cluster through the DCS. Read the dry-run output first. Do not run on a live system without approval.

```bash
# RECOMMENDED WAY (in this project): change the parameter in vars.yml/auto_tune
# and apply it to the running cluster in a controlled way - the diff table, the
# DCS backup, reload/RESTART marking and a safe rolling restart are automatic:
ansible-playbook playbooks/10-dcs-guncelle.yml                    # dry-run
ansible-playbook playbooks/10-dcs-guncelle.yml -e dcs_apply=true  # apply

# Manual DCS editing for a one-off/urgent change:
pt-config-edit

# ALTER SYSTEM, on the other hand, affects only that node - it can break the cluster!
```

> **Why a playbook?** `bootstrap.dcs` inside `patroni.yml` is written to the DCS
> only at the FIRST bootstrap; a later vars.yml change is NOT reflected on the
> running cluster even if `01-patroni.yml` is re-run (silent drift). In addition,
> when controldata-bound parameters such as `max_connections` are being LOWERED,
> the replica flag cannot be cleared without a leader restart - in that case the
> playbook's rolling-restart script (`roles/patroni/files/patroni-rolling-restart.py`)
> restarts the leader FIRST
> (source: patroni/postgresql/config.py `effective_configuration`).

**The 10-dcs-guncelle.yml flow (DBA perspective):**

1. The desired state is produced by the `auto_tune` role with **exactly the same**
   calculation as `01-patroni.yml` (otherwise the template is rendered with the
   vars.yml fallback values and the diff table comes out wrong).
2. `patroni.yml` is rendered on every node with the current template; the change
   is applied without interruption via **SIGHUP reload** (no restart/failover).
3. Desired (`bootstrap.dcs`) and current (`patronictl show-config`) are
   compared and the diff table is printed. **DRY-RUN by default** -
   nothing is changed.
4. With `-e dcs_apply=true`: cluster health pre-check (exactly 1 leader + all
   members running/streaming), then the current DCS config is backed up on the
   controller (`logs/dcs-yedek/`), the patch is applied with `patronictl edit-config --apply`,
   every value is verified by reading it back from the DCS and, if there is a
   RESTART parameter, a safe rolling restart is done.

**Reading the diff table:**

```
postgresql.parameters.checkpoint_timeout      15min  ->  20min   [reload]
postgresql.parameters.max_connections           230  ->  200     [RESTART]
```

- The `[reload]` / `[RESTART]` mark does NOT come from a hand-maintained list
  but from a `pg_settings.context` query on the running cluster (`context = 'postmaster'` means
  RESTART). The marking stays correct even if the PG version changes.
- bool values are normalised to on/off and numeric normalisation is performed: `wal_compression: true`
  in the DCS and `"on"` in bootstrap are the SAME value - no spurious
  difference is produced; `45` and `45.0` are considered equal.
- **Size tolerance (`dcs_size_tolerance_pct`, default 1%):** only for
  size-typed (kB/MB/GB/TB) values, if the percentage difference is below the
  tolerance it is treated as formula noise and not reported. Why it is needed:
  `auto_tune` derives values from the RAM/df facts; `MemTotal` moves by a few
  MB between reboots (crashkernel/kernel reservation) - without the tolerance a
  meaningless `shared_buffers` RESTART suggestion such as 2420MB versus 2421MB appears.
  int/bool values are always compared **exactly**; `0` = tolerance off.
  Real tuning changes (>1%) are always reported.
- Keys that exist in the DCS but not in the template (added by hand by the
  operator) are NOT TOUCHED; only the desired keys are patched.

**Playbook variables** (`playbooks/10-dcs-guncelle.yml`):

| Variable | Default | Meaning |
|----------|-----------|--------|
| `dcs_apply` | `false` | `true` actually applies the differences (otherwise dry-run) |
| `dcs_rolling_restart` | `true` | Automatic rolling restart after a RESTART parameter |
| `dcs_force` | `false` | Continue even on an unhealthy cluster (NOT RECOMMENDED) |
| `dcs_backup_dir` | `logs/dcs-yedek` | DCS config backup before applying (for rollback) |
| `dcs_size_tolerance_pct` | `1` | Formula-noise filter for size-typed values (%) |

**`edit-config --apply` = MERGE:** only the keys given in the patch
change (source: patroni `ctl.py`, `apply_yaml_file` calling `patch_config`).
`--replace`, on the other hand, replaces the config ENTIRELY - everything
added to the DCS by hand is deleted. The playbook deliberately uses `--apply`;
avoid `--replace` in manual interventions as well.

**Convergence proof:** after applying, every patch value is verified by
**reading it back** from the DCS with `patronictl show-config`; a value that
is not reflected fails the task. In addition, `patroni-infra-kur.yml` includes
this playbook as a DRY-RUN after 08-backup (tag: `dcs`) - in a from-scratch
installation the "Değişiklik yok" ("No change") output is the PROOF of
installation consistency.

> **NOTE:** Switching the archiving ON/OFF mode is not this playbook's job -
> use `08-backup.yml` (the repo gate + stanza flow live there).

**Rolling restart order - the leader-first rule:**

Changes that require a RESTART are applied with the shared script
(`roles/patroni/files/patroni-rolling-restart.py`; shared with
`08-backup.yml`). The ordering rule:

- When the following **5 controldata-bound parameters** are being LOWERED,
  the **leader is restarted FIRST**: `max_connections`, `max_prepared_transactions`,
  `max_locks_per_transaction`, `max_worker_processes`, `max_wal_senders`.
  Why: on a replica, if the controldata value is greater than the DCS value,
  Patroni (postgresql/config.py `effective_configuration`) keeps running with
  the old higher value and sets the "Pending restart" flag; this flag CANNOT
  be cleared by a replica restart until the leader has restarted with the new
  (lower) value and the `XLOG_PARAMETER_CHANGE` record in the WAL has reached
  the replica. (Behaviour observed on a laboratory cluster: the leader-last loop
  keeps restarting the replica over and over during a `max_connections` decrease from 230
  to 200 and runs into the timeout.)
- **On an increase and for all other parameters:** replicas first, leader
  LAST (minimises the failover risk).
- Safety nets: at most 2 restarts per member (infinite-loop breaker); after
  each restart it waits until the members are running/streaming and the flag
  is cleared; a failure is visible through a non-zero exit code.

**Follow the same order when doing a manual `patronictl restart`:**

> **WARNING:** `patronictl restart ... --force` - restarts the member's PostgreSQL without asking for confirmation; all connections on that member are dropped, and on the leader there is a write outage. Do not run on a live system without approval.

```bash
# See the pending restart and its reason (the "Pending restart reason" column):
patronictl -c /etc/patroni/patroni.yml list

# DECREASE (e.g. max_connections from 230 to 200): leader FIRST, then the replicas
patronictl -c /etc/patroni/patroni.yml restart pg-cluster <leader-member> --pending --force
patronictl -c /etc/patroni/patroni.yml restart pg-cluster <replica-member> --pending --force

# INCREASE / other parameters: replicas first, leader LAST
```

### 2.5 Enhanced pg_stat_io (PG 18)

```sql
-- All I/O metrics
SELECT backend_type, object, context, reads, writes, extends,
       hits, evictions, reuses,
       read_time::bigint || 'ms' AS read_time,
       write_time::bigint || 'ms' AS write_time
FROM pg_stat_io
ORDER BY reads + writes DESC;

-- Buffer cache miss ratio
SELECT sum(reads)::float / nullif(sum(reads + hits), 0) AS cache_miss_ratio
FROM pg_stat_io WHERE context = 'normal';

-- Table-level I/O
SELECT schemaname, relname,
       heap_blks_read, heap_blks_hit,
       round(heap_blks_hit::numeric * 100 /
             nullif(heap_blks_hit + heap_blks_read, 0), 2) AS hit_pct
FROM pg_statio_user_tables
ORDER BY heap_blks_read DESC
LIMIT 20;
```

### 2.6 Recovery Prefetch (PG 15+; `on` in this project)

```sql
SHOW recovery_prefetch;  -- on (on replicas)

-- Prefetch statistics (on a replica)
SELECT * FROM pg_stat_recovery_prefetch;
```

If `prefetch_skipped` is high, increase `wal_receiver_buffer_size`.

---

## 3. Cluster Management (From Patroni's Point of View)

### 3.1 Cluster Status

```bash
# Alias (on patroni nodes)
pt-list

# Detailed JSON output
patronictl -c /etc/patroni/patroni.yml list --output=json

# Via the REST API (TLS enabled by default; alias: pt-api-health)
curl -s --cacert /etc/patroni/tls/ca.crt https://10.10.0.44:8008/patroni | python3 -m json.tool
# If infra_ssl_tls: disable: curl -s http://10.10.0.44:8008/patroni
```

### 3.2 Patroni DCS Configuration

```bash
pt-config-show        # Current DCS configuration
pt-config-edit   # Edit the DCS configuration
```

Change PostgreSQL parameters with `pt-config-edit`:

```yaml
bootstrap:
  dcs:
    postgresql:
      parameters:
        shared_buffers: "2GB"         # Requires a restart
        work_mem: "16MB"              # Reload is enough
        wal_compression: "zstd"       # Reload is enough
        io_method: "worker"           # If io_uring causes problems
        checkpoint_timeout: "20min"   # Reload is enough
        log_min_duration_statement: 500  # Reload is enough
```

> **WARNING:** `patronictl restart pg-cluster --scheduled now` - when no member is given, it restarts ALL members of the cluster; connections are dropped and there is a service interruption. Do not run on a live system without approval.

```bash
# Reload (parameters that do not require a restart)
pt-reload

# Restart (shared_buffers, max_connections, etc.)
# First use pt-list to see the nodes that show "Pending restart"
patronictl -c /etc/patroni/patroni.yml restart pg-cluster --scheduled now
```

> **The recommended way for a permanent parameter change is `10-dcs-guncelle.yml`**
> (see section 2.4): the diff table, the DCS backup and a safe rolling restart are
> automatic. When restarting by hand, follow the ordering rule: if a
> controldata-bound parameter (e.g. `max_connections`) is being LOWERED, leader
> FIRST; otherwise replicas first / leader last (details: section 2.4).

### 3.3 Patroni History

```bash
pt-history   # Full switchover/failover/restart history

# Manual:
patronictl -c /etc/patroni/patroni.yml history pg-cluster
```

### 3.4 Synchronous Mode

```bash
pt-config-edit
```

```yaml
bootstrap:
  dcs:
    synchronous_mode: false      # true gives a failover guaranteed against data loss
    synchronous_mode_strict: false  # true means writes are not accepted if there is no sync replica
```

**Caution:** `synchronous_mode: true` affects write performance.
For OLTP, `false` is usually sufficient; use `true` for critical financial applications.

---

## 4. Replication Management

### 4.1 Replication Status

```sql
-- On the primary - replication lag
SELECT client_addr,
       state,
       pg_size_pretty(sent_lsn - replay_lsn) AS lag_bytes,
       pg_size_pretty(sent_lsn - flush_lsn) AS flush_lag,
       sync_state,
       write_lag, flush_lag, replay_lag
FROM pg_stat_replication
ORDER BY replay_lsn DESC;

-- On a replica - lag time
SELECT now() - pg_last_xact_replay_timestamp() AS replication_delay,
       pg_is_in_recovery(),
       pg_last_wal_receive_lsn(),
       pg_last_wal_replay_lsn();
```

```bash
# Alias
pg-repl-status    # On the primary
```

### 4.2 Replication Slots

```sql
-- Existing slots
SELECT slot_name, plugin, slot_type,
       pg_size_pretty(pg_wal_lsn_diff(pg_current_wal_lsn(), restart_lsn)) AS retained_wal,
       active, catalog_xmin
FROM pg_replication_slots;

-- An inactive slot means a risk of WAL accumulation!
-- Safe cleanup:
SELECT pg_drop_replication_slot('eski_slot_adi');
```

**Warning:** Inactive slots lead to WAL accumulation, which fills the disk and finally crashes the cluster.
In this cluster the slot WAL ceiling is limited by `pg_max_slot_wal_keep_size`.
`maximum_lag_on_failover` (Patroni), on the other hand, is the failover CANDIDATE
selection limit: if the candidate replica is further behind than this value
(bytes), it is not elected leader - the data-loss bound. This value is a vars.yml
variable:
`patroni_maximum_lag_on_failover: 1048576` (1MB); roll the change out with
`10-dcs-guncelle.yml` (see section 2.4).

### 4.3 Replication User

```sql
-- The replicator user is created by Patroni
SELECT usename, userepl, usebypassrls
FROM pg_user
WHERE usename = 'replicator';

-- Connection test (the replication protocol is opened with CONNINFO; dbname is required.
-- In a TLS-enabled cluster the cluster-network replication entry requires mTLS - the
-- certificates belong to the postgres user, so run it with sudo -u postgres)
sudo -u postgres PGPASSWORD=<repl_password> /usr/pgsql-18/bin/psql \
  "host=10.20.0.55 port=5432 user=replicator dbname=postgres \
   replication=database sslmode=verify-ca \
   sslrootcert=/etc/patroni/tls/ca.crt \
   sslcert=/etc/patroni/tls/server.crt sslkey=/etc/patroni/tls/server.key" \
  -c "IDENTIFY_SYSTEM;"
```

### 4.4 Timeline Tracking

```sql
-- Current timeline (on the primary and the replicas)
SELECT timeline_id FROM pg_control_checkpoint();

-- Timeline history (physical replication connection - conninfo + mTLS)
sudo -u postgres PGPASSWORD=<repl_pass> /usr/pgsql-18/bin/psql \
  "host=10.20.0.54 port=5432 user=replicator \
   replication=true sslmode=verify-ca \
   sslrootcert=/etc/patroni/tls/ca.crt \
   sslcert=/etc/patroni/tls/server.crt sslkey=/etc/patroni/tls/server.key" \
  -c "TIMELINE_HISTORY 2;"
```

---

## 5. Database Objects

### 5.1 Basic DDL

```sql
-- Create a database
CREATE DATABASE mydb
  ENCODING = 'UTF8'
  LC_COLLATE = 'tr_TR.UTF-8'
  LC_CTYPE = 'tr_TR.UTF-8'
  TEMPLATE = template0;

-- Schema
CREATE SCHEMA myschema AUTHORIZATION myuser;

-- Table
CREATE TABLE orders (
    id            bigserial PRIMARY KEY,
    customer_id   bigint NOT NULL,
    order_date    timestamptz NOT NULL DEFAULT now(),
    total_amount  numeric(12,2) NOT NULL,
    status        text NOT NULL DEFAULT 'pending'
) PARTITION BY RANGE (order_date);

-- Monthly partition (PG 18: pgcrypto is not needed for gen_random_uuid())
CREATE TABLE orders_2026_06
  PARTITION OF orders
  FOR VALUES FROM ('2026-06-01') TO ('2026-07-01');
```

### 5.2 Index Management

> **WARNING:** `CREATE INDEX` (without CONCURRENTLY - the BRIN in the example) - blocks writes to the table while the index is being built. `CREATE INDEX CONCURRENTLY` does not block writes but scans the table from start to end (IO/CPU load; impact not measured). Do not run on a live system without approval.

```sql
-- B-Tree (default)
CREATE INDEX CONCURRENTLY idx_orders_customer
  ON orders(customer_id, order_date DESC)
  WHERE status != 'cancelled';

-- GIN (full text, jsonb)
CREATE INDEX CONCURRENTLY idx_products_search
  ON products USING gin(to_tsvector('turkish', description));

-- BRIN (large, ordered tables)
CREATE INDEX idx_events_ts ON events USING brin(created_at)
  WITH (pages_per_range = 128);

-- Index usage statistics
SELECT schemaname, relname, indexrelname,
       idx_scan, idx_tup_read, idx_tup_fetch,
       pg_size_pretty(pg_relation_size(indexrelid)) AS index_size
FROM pg_stat_user_indexes
ORDER BY idx_scan DESC
LIMIT 20;

-- Unused indexes (since the last statistics reset)
SELECT schemaname, relname, indexrelname,
       pg_size_pretty(pg_relation_size(indexrelid)) AS wasted_size
FROM pg_stat_user_indexes
WHERE idx_scan = 0
  AND indexrelid NOT IN (
    SELECT conindid FROM pg_constraint WHERE contype IN ('p', 'u')
  )
ORDER BY pg_relation_size(indexrelid) DESC;
```

### 5.3 Table Size and Bloat

```sql
-- Table sizes
SELECT schemaname, tablename,
       pg_size_pretty(pg_total_relation_size(schemaname||'.'||tablename)) AS total,
       pg_size_pretty(pg_relation_size(schemaname||'.'||tablename)) AS table,
       pg_size_pretty(pg_total_relation_size(schemaname||'.'||tablename)
                      - pg_relation_size(schemaname||'.'||tablename)) AS indexes
FROM pg_tables
WHERE schemaname NOT IN ('pg_catalog','information_schema')
ORDER BY pg_total_relation_size(schemaname||'.'||tablename) DESC
LIMIT 20;

-- Dead tuple (bloat) report
SELECT schemaname, relname,
       n_live_tup, n_dead_tup,
       round(n_dead_tup::numeric * 100 / nullif(n_live_tup + n_dead_tup, 0), 2) AS dead_pct,
       last_autovacuum, last_autoanalyze
FROM pg_stat_user_tables
WHERE n_dead_tup > 1000
ORDER BY n_dead_tup DESC
LIMIT 20;
```

```bash
# Alias
pg-bloat
```

---

## 6. Performance and Tuning

> **auto_tune - Parameters Are Calculated Automatically**
>
> During installation the `auto_tune` role runs, reads the server's actual RAM and vCPU count,
> and sets the great majority of the parameters below **automatically**.
> The values in `group_vars/all/vars.yml` are only in effect when `auto_tune_enabled: false` (FALLBACK).
>
> To see the calculated values:
> ```bash
> ansible-playbook playbooks/patroni-infra-kur.yml --tags auto_tune --check
> ```
> The **AUTO-TUNE RAPORU** (auto-tune report) section at the end of the installation reports
> (`reports/patroni-kurulum-*.txt`) contains the formula and the rationale for every parameter.

### 6.1 Basic Configuration (calculated by auto_tune)

| Parameter | Formula | Example 256GB/32vCPU | Description |
|-----------|--------|-------------------|----------|
| `shared_buffers` | min(RAM x 0.25, 64GB) | 64GB | PostgreSQL buffer pool |
| `effective_cache_size` | RAM x 0.75 | 192GB | Estimate of total OS + PG cache |
| `work_mem` | (RAM x 0.05 x profile) / concurrency, between 8MB and 256MB | ~105MB | Memory per sort/hash |
| `maintenance_work_mem` | min(2GB, RAMx0.05), at least 256MB | 2GB | VACUUM, CREATE INDEX, CLUSTER |
| `max_worker_processes` | vCPU | 32 | Background worker pool |
| `max_parallel_workers` | max(2, vCPU/2) | 16 | Parallel query workers |
| `autovacuum_max_workers` | max(3, min(8, vCPU/4)) | 8 | Parallel autovacuum |
| `io_method` | fixed | io_uring | Linux async I/O (PG 18) |
| `wal_compression` | fixed | lz4 | WAL compression (PG 18) |
| `random_page_cost` | fixed (vars.yml) | 1.1 | SSD/virtual storage assumption (NVMe: 1.0, HDD: 4.0) |
| `effective_io_concurrency` | fixed (vars.yml) | 100 | PG 18 + io_uring: AIO concurrency per backend |
| `huge_pages` | on if RAM is at least 64GB, otherwise try | on | Hugepages |
| `jit` | fixed | on | JIT compilation |

The `work_mem` concurrency = max(10, `max_connections` x 0.25) x 2; the profile multiplier is
selected with `auto_tune_work_mem_profile` (oltp 0.5 | mixed 1.0 [default] | analytics 2.0).
The example column is calculated with `pg_max_connections: 250` (the vars.yml default).

### 6.2 Updating Parameters

> **WARNING:** `10-dcs-guncelle.yml -e dcs_apply=true` and `patronictl restart pg-cluster --scheduled now` - restart PostgreSQL (the former as a rolling restart if there is a RESTART parameter, the latter on all members); connections are dropped. Do not run on a live system without approval.

```bash
# 1. PERMANENT change (RECOMMENDED): change it in vars.yml/auto_tune,
#    apply it to the running cluster in a controlled way - diff table, DCS backup,
#    verification and a safe rolling restart are automatic (see section 2.4):
ansible-playbook playbooks/10-dcs-guncelle.yml                    # dry-run
ansible-playbook playbooks/10-dcs-guncelle.yml -e dcs_apply=true  # apply

# 2. One-off/urgent change: by hand through the DCS
pt-config-edit

# 3. Check the effect of the change
pt-list    # Is there a pending restart?

# 4a. If a reload is enough
pt-reload

# 4b. If a restart is needed - mind the ordering rule (see section 2.4):
#     leader FIRST when a controldata-bound parameter is LOWERED,
#     otherwise replicas first / leader last
patronictl -c /etc/patroni/patroni.yml restart pg-cluster --scheduled now

# WRONG: ALTER SYSTEM (affects only that node!)
# ALTER SYSTEM SET shared_buffers = '2GB';
```

> **NOTE:** If a change made by hand with `pt-config-edit` is not written to
> vars.yml, it shows up in the diff table on the next `10-dcs-guncelle` run
> and is converged back to the desired state. Every change that is meant to be
> permanent must be recorded in vars.yml/auto_tune.

### 6.3 work_mem Optimisation

```sql
-- Increase per session for large sorts
SET work_mem = '64MB';

-- Which queries spill to disk?
SELECT query, temp_blks_read, temp_blks_written
FROM pg_stat_statements
WHERE temp_blks_read + temp_blks_written > 1000
ORDER BY temp_blks_read + temp_blks_written DESC
LIMIT 10;
```

**work_mem x max_connections x 2-4 = Maximum RAM usage.**
4 GB RAM, 250 connections (the project default): work_mem = 4-8MB (be careful).

### 6.4 Temporary Settings for Large Operations

> **WARNING:** `VACUUM FULL` - rewrites the table from scratch and holds an ACCESS EXCLUSIVE lock for the whole duration (all access, including reads, waits) and needs additional disk space. A large sort with a high `work_mem` can create memory pressure (impact not measured). Do not run on a live system without approval.

```sql
-- Maintenance operation (INDEX, VACUUM, CLUSTER)
BEGIN;
SET LOCAL maintenance_work_mem = '1GB';
VACUUM FULL my_big_table;
COMMIT;

-- Large sort
SET work_mem = '256MB';
SELECT * FROM big_table ORDER BY big_column;
RESET work_mem;
```

### 6.5 JIT Control

```sql
SHOW jit;                    -- on (default)
SHOW jit_above_cost;         -- 100000
SHOW jit_inline_above_cost;  -- 500000

-- See that JIT kicks in
EXPLAIN ANALYZE SELECT sum(amount) FROM orders WHERE status = 'completed';
-- "JIT: ... Functions: ... Options: Inlining true, Optimization true"

-- Keep JIT off for OLTP queries (overhead for short queries)
SET jit = off;
-- or from the DCS: jit_above_cost: 100000000
```

---

## 7. Query Optimisation

### 7.1 EXPLAIN ANALYZE

```sql
-- Detailed analysis
EXPLAIN (ANALYZE, BUFFERS, FORMAT TEXT, TIMING)
SELECT c.name, count(*) AS order_count, sum(o.total_amount)
FROM customers c
JOIN orders o ON c.id = o.customer_id
WHERE o.order_date >= NOW() - INTERVAL '30 days'
GROUP BY c.name;

-- JSON format (for online tools)
EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) SELECT ...;

-- PG 18: I/O detail with pg_stat_io
-- run the query after pg_stat_reset_shared('io')
SELECT pg_stat_reset_shared('io');
-- ... run the query ...
SELECT backend_type, object, reads, writes, read_time
FROM pg_stat_io WHERE reads > 0;
```

**Tips for Reading EXPLAIN ANALYZE:**

| Indicator | Problem | Solution |
|----------|-------|-------|
| Seq Scan (large table) | No index / index not used | Add an index, update stats |
| `rows=1000 actual rows=500000` | Stale statistics | Run ANALYZE |
| `Buffers: read=5000000` | High cache miss | Increase shared_buffers |
| `Sort Method: external merge Disk:` | work_mem insufficient | Increase work_mem |
| Hash: `batches=8` | Hash spilled out | Increase work_mem |
| `Nested Loop (outer=100K)` | Wrong join order | Try enable_nestloop=off |

### 7.2 pg_stat_statements

```sql
-- Extension status
SELECT * FROM pg_extension WHERE extname = 'pg_stat_statements';

-- Slowest queries (total time)
SELECT calls, round(total_exec_time::numeric, 2) AS total_ms,
       round(mean_exec_time::numeric, 2) AS avg_ms,
       round(stddev_exec_time::numeric, 2) AS std_ms,
       rows,
       regexp_replace(query, '\s+', ' ', 'g') AS short_query
FROM pg_stat_statements
ORDER BY total_exec_time DESC
LIMIT 20;

-- Queries doing the most I/O
SELECT calls,
       shared_blks_read + local_blks_read AS total_reads,
       temp_blks_read + temp_blks_written AS temp_io,
       regexp_replace(query, '\s+', ' ', 'g') AS short_query
FROM pg_stat_statements
ORDER BY shared_blks_read DESC
LIMIT 10;

-- Reset the statistics (for a new measurement)
SELECT pg_stat_statements_reset();
```

### 7.3 Heavy Queries in Real Time

```sql
-- Currently running long queries (>5 seconds)
SELECT pid, datname, usename, client_addr,
       now() - query_start AS duration,
       wait_event_type, wait_event,
       state,
       left(query, 100) AS short_query
FROM pg_stat_activity
WHERE now() - query_start > interval '5 seconds'
  AND state != 'idle'
  AND query NOT ILIKE '%pg_stat_activity%'
ORDER BY duration DESC;
```

```bash
# Alias
pg-slow
```

### 7.4 Partition Pruning (PG 18)

```sql
-- Is partition pruning enabled?
SHOW enable_partition_pruning;  -- on

-- Verify that the partition is used
EXPLAIN SELECT * FROM orders
WHERE order_date BETWEEN '2026-06-01' AND '2026-06-30';
-- "Partitions selected: orders_2026_06" should appear

-- Parallel partition scan
SHOW enable_partitionwise_join;       -- on
SHOW enable_partitionwise_aggregate;  -- on

-- Automatic creation of a new partition (with cron or a trigger)
CREATE TABLE orders_2026_07
  PARTITION OF orders
  FOR VALUES FROM ('2026-07-01') TO ('2026-08-01');
```

---

## 8. Vacuum and Autovacuum

### 8.1 Autovacuum Configuration (from vars.yml)

| Parameter | Value | Description |
|-----------|-------|----------|
| `autovacuum_max_workers` | 3 | Number of concurrent workers - 3 is both the PostgreSQL default and the vars.yml fallback value; with `auto_tune` enabled (the default) max(3, min(8, vCPU/4)) is applied (see section 6.1) |
| `autovacuum_vacuum_cost_delay` | 2ms | The worker's I/O throttle delay |
| `autovacuum_vacuum_cost_limit` | 800 | Throttle threshold (PostgreSQL default 200) |
| `autovacuum_vacuum_scale_factor` | 0.05 | Trigger at 5% dead tuples |
| `autovacuum_analyze_scale_factor` | 0.02 | ANALYZE at 2% change |
| `autovacuum_vacuum_insert_scale_factor` | 0.05 | For insert-heavy tables |
| `log_autovacuum_min_duration` | 1000ms | Log vacuums that take 1+ second |

### 8.2 Autovacuum Monitoring

```sql
-- Which tables are waiting for autovacuum?
SELECT schemaname, relname,
       n_dead_tup,
       n_live_tup,
       round(n_dead_tup::numeric * 100 / nullif(n_live_tup + n_dead_tup, 0), 2) AS dead_pct,
       last_autovacuum,
       last_autoanalyze,
       autovacuum_count,
       pg_size_pretty(pg_total_relation_size(schemaname||'.'||relname)) AS size
FROM pg_stat_user_tables
ORDER BY n_dead_tup DESC
LIMIT 20;

-- Active autovacuum workers
SELECT pid, datname, relid::regclass AS table,
       phase, heap_blks_total, heap_blks_scanned,
       dead_tuple_percent
FROM pg_stat_progress_vacuum
WHERE datname IS NOT NULL;
```

### 8.3 Manual Vacuum

> **WARNING:** `VACUUM FULL` - holds an ACCESS EXCLUSIVE lock on the table for the whole duration (all access waits). `VACUUM FREEZE` and `vacuumdb -a` - scan the whole table / all databases and generate heavy IO and WAL (impact not measured). Do not run on a live system without approval.

```sql
-- Normal vacuum (clean up dead tuples)
VACUUM VERBOSE my_table;

-- Analyze (update statistics)
ANALYZE VERBOSE my_table;

-- Both at once
VACUUM ANALYZE my_table;

-- Full vacuum (returns disk space to the OS - takes a table LOCK!)
-- Caution: use carefully in production
VACUUM FULL VERBOSE my_table;

-- Freeze (transaction ID wraparound prevention)
VACUUM FREEZE my_table;

-- Whole database (NOT an SQL command - from the shell, as the postgres user)
-- sudo -u postgres vacuumdb -z -a      # All DBs, including analyze
-- sudo -u postgres vacuumdb -z mydb
```

### 8.4 Per-Table Autovacuum Override

> **WARNING:** `autovacuum_vacuum_cost_delay = 0` - completely removes the autovacuum IO throttling for that table; it can generate heavy IO (impact not measured). Do not apply on a live system without approval.

```sql
-- Aggressive setting for large, frequently changing tables
ALTER TABLE orders SET (
    autovacuum_vacuum_scale_factor = 0.01,
    autovacuum_analyze_scale_factor = 0.005,
    autovacuum_vacuum_cost_delay = 0,
    autovacuum_vacuum_cost_limit = 1000
);

-- Reduce for static reference tables
ALTER TABLE countries SET (
    autovacuum_enabled = false   -- If it almost never changes
);
```

### 8.5 Transaction ID Wraparound

```sql
-- Monitoring the critical condition
SELECT datname,
       age(datfrozenxid) AS xid_age,
       pg_size_pretty(pg_database_size(datname)) AS size
FROM pg_database
ORDER BY age(datfrozenxid) DESC;

-- Table-level XID age
SELECT schemaname, relname,
       age(relfrozenxid) AS xid_age
FROM pg_class c
JOIN pg_namespace n ON c.relnamespace = n.oid
WHERE c.relkind = 'r'
  AND n.nspname NOT IN ('pg_toast','information_schema')
ORDER BY age(relfrozenxid) DESC
LIMIT 10;

-- Warning thresholds:
-- age > 100,000,000: autovacuum switches to aggressive mode
-- age > 1,600,000,000: PostgreSQL emergency shutdown!
-- age > 200,000,000: urgent intervention required
```

```bash
# Alias
pg-txid-age
```

---

## 9. WAL and Checkpoint

### 9.1 WAL Statistics

```sql
-- WAL generation rate (PG 18: only the generation counters remain in pg_stat_wal;
-- wal_write/wal_sync and their timings moved to pg_stat_io in PG 17)
SELECT wal_records, wal_fpi,
       pg_size_pretty(wal_bytes) AS wal_size,
       wal_buffers_full,
       stats_reset
FROM pg_stat_wal;

-- WAL write/fsync counts and timings (PG 17+):
SELECT writes, fsyncs,
       round(write_time::numeric  / nullif(writes, 0), 2) AS avg_write_ms,
       round(fsync_time::numeric / nullif(fsyncs, 0), 2) AS avg_fsync_ms
FROM pg_stat_io
WHERE backend_type = 'walwriter' AND object = 'wal';

-- Current WAL position
SELECT pg_current_wal_lsn(),
       pg_current_wal_insert_lsn(),
       pg_walfile_name(pg_current_wal_lsn());
```

```bash
# Alias
pg-wal-size
```

### 9.2 Checkpoint Statistics

```sql
-- PG 17+: the checkpoint counters moved to pg_stat_checkpointer
-- (the old pg_stat_bgwriter columns raise an ERROR in PG 18)
SELECT num_timed, num_requested,
       round(write_time / 1000) AS write_sec,
       round(sync_time / 1000)  AS sync_sec,
       buffers_written,
       pg_size_pretty(buffers_written * 8192::bigint) AS checkpoint_data,
       stats_reset
FROM pg_stat_checkpointer;

-- The bgwriter side stayed in a separate view:
SELECT buffers_clean, maxwritten_clean, buffers_alloc FROM pg_stat_bgwriter;
```

```bash
# Alias
pg-checkpoint
```

**Ideal values:**
- `num_requested / (num_timed + num_requested) < 0.1` means few forced checkpoints
- if `client backend` writes in pg_stat_io is close to 0, background cleaning is sufficient
  (the equivalent of the old `buffers_backend`)
- `maxwritten_clean = 0` means the bgwriter is keeping up

**If there is a problem:**
```bash
pt-config-edit
# checkpoint_timeout: "20min"      (project value; PostgreSQL default 5min)
# checkpoint_completion_target: "0.9"
# max_wal_size: "8GB"             (for a large workload)
# bgwriter_lru_maxpages: 200      (default 100)
```

### 9.3 WAL Size Management

> **WARNING:** `du -sh /var/lib/pgwal/` - walks every file in the directory (disk reads); impact on a large WAL directory not measured. Do not run on a live system without approval; `df -h /var/lib/pgwal` is enough for the size.

```bash
# WAL directory size
du -sh /var/lib/pgwal/
ls /var/lib/pgwal/ | wc -l   # Number of files

# Maximum WAL size (from the DCS):
# max_wal_size: "4GB"  (if checkpoints fall behind, WAL can exceed this size)

# Archive mode check
# (if this cluster does not use archiving, wal_keep_size matters)
```

---

## 10. Backup and Recovery

### 10.1 pg_basebackup

> **WARNING:** `pg_basebackup --checkpoint=fast` - triggers an immediate checkpoint on the source node, reads and compresses the whole data directory (heavy IO/CPU/network); impact not measured. Do not run on a live system without approval.

```bash
# Physical full backup (taking it from a replica puts no load on the primary)
pg_basebackup \
  -h 10.20.0.55 -p 5432 -U replicator \
  -D /backup/pgbase/$(date +%F) \
  -Ft -Xs -P -z --checkpoint=fast \
  --label="manual-$(date +%Y%m%d)"

# Including the WAL files
ls /backup/pgbase/$(date +%F)/

# Verification
pg_restore --list /backup/pgbase/$(date +%F)/base.tar.gz | head
```

### 10.2 Logical Backup (pg_dump)

> **WARNING:** `pg_dump` / `pg_dumpall` - read all tables (heavy IO), and the snapshot that stays open for the whole duration delays vacuum cleanup; impact not measured. `pg_restore` - writes to the target database; risk of data conflicts/overwriting on the wrong target. Do not run on a live system without approval.

`pg_dump` / `pg_dumpall` are not run through the PgBouncer ports (6432/6433): the pool is in `transaction` mode (`pgbouncer_pool_mode: transaction`), whereas a dump needs a single connection and a single snapshot from start to end - so the examples connect to PostgreSQL through the HAProxy write port (5432; use the read port 5433 to dump from a replica).

```bash
# Single database - custom format (recommended)
pg_dump -h 10.10.0.43 -p 5432 -U postgres -d mydb \
  -Fc -Z 6 -f /backup/logical/mydb-$(date +%F-%H%M).dump

# All databases
pg_dumpall -h 10.10.0.43 -p 5432 -U postgres \
  -f /backup/logical/all-$(date +%F).sql.gz --compress=6

# Schema only
pg_dump -h 10.10.0.43 -p 5432 -U postgres -d mydb \
  -Fp --schema-only -f /backup/logical/mydb-schema-$(date +%F).sql

# Restore
pg_restore -h 10.10.0.43 -p 5432 -U postgres -d mydb \
  -Fc -j 4 --no-owner --no-privileges \
  /backup/logical/mydb-2026-06-28.dump
```

### 10.3 pgBackRest (PITR)

> **AUTOMATED INFRASTRUCTURE**: pgBackRest is installed by
> `08-backup.yml` - a dedicated repo host (`patroni-backup`, mTLS 8432,
> aes-256-cbc encrypted repo), the backup is taken FROM A REPLICA (backup-standby),
> archiving is async + spooled. Cron: full on Sunday 01:00, diff Mon-Sat
> 01:00, check 06:00. The commands run on the REPO HOST as the `pgbackrest`
> user. Architecture and details: `yedekleme-pgbackrest-plani.md`

> **WARNING:** `patronictl reinit pg-cluster <member> --force` - DELETES the member's data directory and rebuilds it from scratch; that replica is out of service for the duration. `pgbackrest ... backup` - generates heavy IO on the replica being backed up and on the repo host (impact not measured). Do not run on a live system without approval.

```bash
# Daily operation (repo host: patroni-backup)
sudo -u pgbackrest pgbackrest --stanza=pg-cluster info    # backup list
sudo -u pgbackrest pgbackrest --stanza=pg-cluster check   # archive chain health

# Manual backup (when needed outside cron):
sudo -u pgbackrest pgbackrest --stanza=pg-cluster --type=full backup
sudo -u pgbackrest pgbackrest --stanza=pg-cluster --type=diff backup

# Replica rebuild - from the repo, without putting load on the primary
# (create_replica_methods: pgbackrest; laboratory measurement: 1.5GB / ~10 s):
patronictl -c /etc/patroni/patroni.yml reinit pg-cluster <member> --force
```

**PITR (point-in-time recovery) - IS NOT A SINGLE COMMAND.** Coordination
with Patroni is mandatory: stop the cluster, run `patronictl remove` (confirmation:
exactly `Yes I am aware`), restore, complete recovery **OUTSIDE Patroni**
with `pg_ctl` and verify the data, start Patroni (the replicas come back
automatically with pg_rewind) and finally take a NEW backup. The step-by-step procedure
(RTO measured in a laboratory drill: 4min03s):
`yedekleme-pgbackrest-plani.md` **section 7** (full-cluster PITR).

> **WARNING:** `pgbackrest ... --delta --type=time restore` - the cluster must be stopped (full service outage); all data after the target time is LOST. Do not run on a live system without approval.

```bash
# The core command of PITR (runbook step 4 - NOT SUFFICIENT on its own):
pgbackrest --stanza=pg-cluster --delta --type=time \
  --target="2026-06-28 14:30:00" --target-action=promote restore
```

### 10.4 Copying via Database Replication

> **WARNING:** `CREATE SUBSCRIPTION` - copies all tables from the source during the initial sync (IO load on the source) and opens a replication slot on the source; if the subscriber stops, WAL accumulates (see section 4.2). Impact not measured. Do not run on a live system without approval.

```sql
-- Subscription based (logical replication) - for a large migration
-- Source:
CREATE PUBLICATION my_pub FOR ALL TABLES;

-- Target (a different cluster):
CREATE SUBSCRIPTION my_sub
  CONNECTION 'host=10.10.0.44 port=5432 user=replicator dbname=mydb'
  PUBLICATION my_pub;

-- Status
SELECT subname, pid, received_lsn, latest_end_lsn
FROM pg_stat_subscription;
```

---

## 11. User and Role Management

### 11.1 Basic Roles

| User | Role | Purpose |
|-----------|-----|------|
| `postgres` | Superuser | DBA administration, Patroni |
| `replicator` | REPLICATION | Streaming replication |
| `appuser` | LOGIN | Application read/write |
| `readonly_user` | LOGIN | Read-only queries |
| `monitoring` | LOGIN | PCP, reading pg_stat_* |

### 11.1b IPA-Managed Users (when `ipa_auth_enabled: true`)

When FreeIPA/IdM authentication is enabled (`ipa_auth_enabled: true`; it is off
in the example inventory), application/DBA users are authenticated against FreeIPA
(hybrid LDAP+PAM; the password lives only in IdM). In that case, instead of a manual `CREATE ROLE`:

```bash
ansible-playbook playbooks/12-kullanici-yonetimi.yml \
  -e kullanici_islem=ekle -e kullanici_ad=dba2 -e kullanici_grup=ipa_dba
# kapat / ac / sil (disable / enable / delete) use the same playbook
# (sil: -e kullanici_onay=EVET; the objects are REASSIGNed to postgres - no data loss)
```

The new user's password is written under `~/.patroni-erisim/`
(outside the repository, persistent); the password of a user that already
exists in IPA is not touched. Privilege groups: `ipa_dba` (`pg_read_all_data` + `pg_write_all_data` +
`pg_monitor` + **`pg_maintain`** - PG17+ ANALYZE/VACUUM), `ipa_appteam`
(`pg_read_all_data`). `postgres`/`replicator` are ALWAYS local scram (cluster
recovery must not depend on IdM). PG15+ note: for DDL,
`GRANT CREATE ON SCHEMA public TO ipa_dba` is needed in the target database (see
ipa-auth-el-kitabi.md). With IPA enabled, section 11.2 below is only for LOCAL exception roles.

### 11.2 Creating Users

```sql
-- Application user
CREATE ROLE appuser WITH
    LOGIN
    PASSWORD 'GuvenliParola!'
    NOSUPERUSER NOCREATEDB NOCREATEROLE
    CONNECTION LIMIT 50
    VALID UNTIL '2027-01-01';

-- Read-only user
CREATE ROLE readonly_user WITH LOGIN PASSWORD 'GuvenliParola!';
GRANT CONNECT ON DATABASE mydb TO readonly_user;
GRANT USAGE ON SCHEMA public TO readonly_user;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO readonly_user;
ALTER DEFAULT PRIVILEGES IN SCHEMA public
    GRANT SELECT ON TABLES TO readonly_user;

-- Monitoring user (for PCP)
CREATE ROLE monitoring WITH LOGIN PASSWORD 'MonParola';
GRANT pg_monitor TO monitoring;

-- Password change (scram-sha-256)
ALTER ROLE appuser PASSWORD 'YeniGuvenliParola!';
```

### 11.3 Privilege Management

```sql
-- Schema privileges
GRANT USAGE, CREATE ON SCHEMA myschema TO appuser;

-- Table privileges
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA myschema TO appuser;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA myschema TO appuser;

-- Objects to be created in the future
ALTER DEFAULT PRIVILEGES FOR ROLE appuser IN SCHEMA myschema
    GRANT SELECT ON TABLES TO readonly_user;

-- Privilege audit
SELECT grantee, privilege_type, table_name
FROM information_schema.table_privileges
WHERE grantee = 'appuser'
ORDER BY table_name;

-- Role list
\du+                    -- psql
SELECT usename, usesuper, userepl, usebypassrls
FROM pg_user ORDER BY usename;
```

### 11.4 pg_hba.conf (with Patroni)

In a Patroni cluster `pg_hba.conf` is not edited directly - Patroni manages it from the DCS:

```bash
pt-config-edit
```

```yaml
bootstrap:
  pg_hba:
    - local   all         postgres                  peer
    - local   all         all                       scram-sha-256
    - host    all         all         10.10.0.0/23  scram-sha-256
    - host    replication replicator  10.20.0.0/24 scram-sha-256
    - host    all         monitoring  127.0.0.1/32    scram-sha-256
```

```bash
pt-reload   # a reload is enough for pg_hba changes
```

---

## 12. pg_stat Views

### 12.1 pg_stat_activity

> **WARNING:** `pg_cancel_backend` / `pg_terminate_backend` - cancels the target session's query / terminates its connection; the open transaction is rolled back. Do not run on a live system without approval.

```sql
-- Active connections, grouped
SELECT state, count(*), datname,
       max(now() - query_start) AS longest_wait
FROM pg_stat_activity
WHERE pid != pg_backend_pid()
GROUP BY state, datname
ORDER BY count DESC;

-- Waiting (lock) queries
SELECT pid, wait_event_type, wait_event,
       datname, usename, client_addr,
       now() - query_start AS duration,
       left(query, 100) AS short_query
FROM pg_stat_activity
WHERE wait_event IS NOT NULL
  AND state != 'idle'
ORDER BY duration DESC;

-- Idle sessions (connected but idle)
SELECT pid, usename, datname, client_addr,
       now() - state_change AS idle_time,
       application_name
FROM pg_stat_activity
WHERE state = 'idle'
  AND now() - state_change > interval '10 minutes'
ORDER BY idle_time DESC;

-- Terminate the problematic query
SELECT pg_cancel_backend(pid);    -- Cancel the query (SIGINT)
SELECT pg_terminate_backend(pid); -- Terminate the connection (SIGTERM)
```

### 12.2 pg_stat_user_tables

```sql
-- Table activity
SELECT schemaname, relname,
       seq_scan, seq_tup_read,
       idx_scan, idx_tup_fetch,
       n_tup_ins, n_tup_upd, n_tup_del,
       n_live_tup, n_dead_tup,
       last_vacuum, last_autovacuum,
       last_analyze, last_autoanalyze
FROM pg_stat_user_tables
ORDER BY seq_scan DESC
LIMIT 20;
```

### 12.3 pg_stat_bgwriter + pg_stat_checkpointer

```sql
-- bgwriter activity (only the bgwriter columns in PG 17+; see section 9.2)
SELECT * FROM pg_stat_bgwriter;
-- Checkpoint activity (PG 17+)
SELECT * FROM pg_stat_checkpointer;
```

### 12.4 pg_stat_database

```sql
-- General database statistics
SELECT datname,
       numbackends AS connections,
       xact_commit, xact_rollback,
       round(xact_rollback::numeric * 100 /
             nullif(xact_commit + xact_rollback, 0), 2) AS rollback_pct,
       blks_read, blks_hit,
       round(blks_hit::numeric * 100 / nullif(blks_hit + blks_read, 0), 2) AS cache_hit_pct,
       temp_files, pg_size_pretty(temp_bytes) AS temp_bytes,
       deadlocks,
       stats_reset
FROM pg_stat_database
WHERE datname NOT IN ('template0','template1')
ORDER BY numbackends DESC;
```

### 12.5 pg_stat_io (PG 16+, Extended in PG 18)

```sql
-- All I/O metrics
SELECT backend_type, object, context,
       reads, writes, extends, hits,
       evictions, reuses,
       read_time::bigint || ' ms' AS read_ms,
       write_time::bigint || ' ms' AS write_ms
FROM pg_stat_io
WHERE reads + writes + hits > 0
ORDER BY reads + writes DESC
LIMIT 20;
```

---

## 13. Extension Management

### 13.1 pg_stat_statements

```sql
-- Is it installed?
SELECT * FROM pg_extension WHERE extname = 'pg_stat_statements';

-- Install (as the postgres superuser)
CREATE EXTENSION IF NOT EXISTS pg_stat_statements;

-- Must be in shared_preload_libraries (in the DCS)
-- inventory/group_vars/all/vars.yml:
-- pg_shared_preload_libraries: "pg_stat_statements"

-- Configuration
SHOW pg_stat_statements.max;           -- 10000
SHOW pg_stat_statements.track;         -- all
SHOW track_io_timing;                  -- I/O timing measurement (it is a GLOBAL GUC;
-- there is NO parameter called pg_stat_statements.track_io_timing)
```

### 13.2 Recommended Extensions

```sql
-- Full text search (Turkish)
CREATE EXTENSION IF NOT EXISTS pg_trgm;     -- Trigram similarity
CREATE EXTENSION IF NOT EXISTS unaccent;    -- Turkish character normalisation

-- Encryption
CREATE EXTENSION IF NOT EXISTS pgcrypto;    -- UUID gen, hash

-- JSON schema validation: pg_jsonschema is NOT in the PGDG/RHEL repositories
-- (it requires building from source; not used in this cluster)

-- Partman (automatic partition management)
CREATE EXTENSION IF NOT EXISTS pg_partman SCHEMA partman;

-- PostGIS (geographic data)
-- dnf install -y postgis35_18   # (the repository has postgis35_18 for PG18)
CREATE EXTENSION IF NOT EXISTS postgis;
```

### 13.3 Updating Extensions

```sql
-- Current extension versions
SELECT extname, extversion
FROM pg_extension
ORDER BY extname;

-- Update
ALTER EXTENSION pg_stat_statements UPDATE;
ALTER EXTENSION postgis UPDATE TO '3.5';

-- Available versions
SELECT name, default_version, installed_version
FROM pg_available_extension_versions
WHERE name = 'postgis';
```

---

## 14. Large Table and Schema Operations

### 14.1 Online DDL (CONCURRENT)

```sql
-- Create the index without locking
CREATE INDEX CONCURRENTLY idx_orders_status ON orders(status);

-- Add a constraint (first populate, then validate)
ALTER TABLE orders ADD CONSTRAINT chk_amount
    CHECK (total_amount >= 0) NOT VALID;   -- Do not check existing rows
-- During the maintenance window:
ALTER TABLE orders VALIDATE CONSTRAINT chk_amount;  -- Slow, without locking

-- Add a column (nullable - instant)
ALTER TABLE orders ADD COLUMN notes text;

-- Add a column (NOT NULL with a default - fast in PG 11+)
ALTER TABLE orders ADD COLUMN created_by text NOT NULL DEFAULT 'system';
```

### 14.2 Table Rewrite (VACUUM FULL / CLUSTER)

> **WARNING:** `VACUUM FULL` and `CLUSTER` - hold an ACCESS EXCLUSIVE lock for the whole duration (all access to the table waits). `pgstattuple()` - reads the table from start to end (heavy IO on a large table; impact not measured). `pg_repack` - copies the table: heavy IO/WAL, additional disk space and a short lock at the start/end; impact not measured. Do not run on a live system without approval.

```sql
-- VACUUM FULL: reclaim all space, takes a table LOCK
-- In production, measure first with pgstattuple
CREATE EXTENSION IF NOT EXISTS pgstattuple;
SELECT * FROM pgstattuple('orders');  -- needed if dead_tuple_percent > 20

-- At low traffic (night 02:00-04:00)
VACUUM FULL VERBOSE orders;

-- CLUSTER: rewrite in index order (takes a table LOCK)
CLUSTER orders USING idx_orders_customer;

-- pg_repack (the table stays online; takes only a short ACCESS EXCLUSIVE lock at the start and at the end - the production recommendation)
-- dnf install -y pg_repack_18
pg_repack -h 10.10.0.43 -p 5432 -U postgres -d mydb -t orders
```

### 14.3 Partition Maintenance

> **WARNING:** `DROP TABLE` - irreversibly deletes the partition's data; do not run it before verifying that the archive has been taken. Do not run on a live system without approval.

```sql
-- Add the new month's partition (before the month changes)
CREATE TABLE orders_2026_08
    PARTITION OF orders
    FOR VALUES FROM ('2026-08-01') TO ('2026-09-01');

-- Detach and archive the old partition
ALTER TABLE orders DETACH PARTITION orders_2024_01 CONCURRENTLY;
-- orders_2024_01 is now a standalone table
-- archive it with pg_dump, then drop:
DROP TABLE orders_2024_01;

-- Partition list
SELECT parent.relname, child.relname,
       pg_size_pretty(pg_relation_size(child.oid)) AS size
FROM pg_inherits
JOIN pg_class parent ON pg_inherits.inhparent = parent.oid
JOIN pg_class child ON pg_inherits.inhrelid = child.oid
WHERE parent.relname = 'orders'
ORDER BY child.relname;
```

---

## 15. pgBouncer and Connection Pooling

### 15.1 Choosing the Connection Mode

| Mode | Description | PgBouncer Setting | Use |
|-----|----------|-----------------|----------|
| Session | Connection lifetime = session | `pool_mode=session` | LISTEN/NOTIFY, prepared stmt |
| Transaction | Connection = transaction lifetime | `pool_mode=transaction` | OLTP applications (default) |
| Statement | Connection = query lifetime | `pool_mode=statement` | Simple read queries |

### 15.2 Transaction Mode Restrictions

Features that **DO NOT WORK** in transaction mode:
```sql
SET search_path = myschema;     -- Does not work (session state)
LISTEN my_channel;              -- Does not work
PREPARE stmt AS SELECT ...;     -- Does not work (SQL-level PREPARE is bound to the session)
BEGIN; ... COMMIT;              -- Works
SAVEPOINT sp1;                  -- Works (inside a transaction)
```

**Solution:** For features that require session mode, use a direct PostgreSQL connection (port 5432).

### 15.3 Pool Size Optimisation

```sql
-- PgBouncer admin (alias: pb-admin)
psql -h /var/run/pgbouncer -p 6432 -U postgres pgbouncer

SHOW POOLS;
-- cl_active: Active clients
-- cl_waiting: Waiting (pool_size insufficient!)
-- sv_active: Active PG connections
-- sv_idle: Ready PG connections

SHOW STATS;
-- avg_query_time: Average query time
-- avg_wait_time: Pool wait time
```

If `cl_waiting > 0`, increase `pool_size`:
```ini
# /etc/pgbouncer/pgbouncer.ini
[databases]
mydb = host=10.10.0.43 port=5432 pool_size=30
```

### 15.4 PgBouncer Logs

```bash
journalctl -u pgbouncer -f

# Connection pool exhaustion
# "ERROR pooler error: no more connections allowed (max_client_conn)"
# Solution: increase max_client_conn

# User auth error
# "ERROR auth failed: user appuser"
# Solution: update the user's hash in userlist.txt
```

---

## 16. Troubleshooting

### 16.1 Common Errors

| Error | Cause | Solution |
|------|-------|-------|
| `FATAL: role "appuser" does not exist` | User does not exist | CREATE ROLE |
| `FATAL: password authentication failed` | Wrong password | ALTER ROLE ... PASSWORD |
| `ERROR: deadlock detected` | Cross lock | Fix the order of operations |
| `ERROR: canceling statement due to conflict with recovery` | Standby query vs WAL | `hot_standby_feedback=on` |
| `ERROR: out of shared memory` | max_locks_per_transaction | Increase max_locks |
| `FATAL: all connection slots are in use` | max_connections is full | Lower the PgBouncer pool_size |
| `ERROR: could not write to file "pg_wal/...": No space left` | WAL disk is full | Clean up the disk, reduce max_wal_size |
| `ERROR: io_uring not supported` | Kernel/SELinux | Set `io_method=worker` |
| Spurious size difference such as 2420MB versus 2421MB in the 10-dcs dry-run | MemTotal moving between reboots (formula noise) | `dcs_size_tolerance_pct` (default 1%) filters it - see section 16.6 |
| The replica is restarted over and over during a rolling restart | Wrong order when a controldata-bound parameter is LOWERED | Restart the leader FIRST - see section 16.6 |
| pgbench: `remaining connection slots are reserved` | The test may be bypassing the pooler and going directly to PG | Point the test at 6432/6433; if it really is a direct-to-PG load, `auto_tune_target_conn` - see section 16.6, section 21.4 |

### 16.2 Lock Analysis

> **WARNING:** `pg_terminate_backend` - terminates the blocking session's connection; its open transaction is rolled back. Do not run on a live system without approval.

```sql
-- Locks (tree view)
SELECT blocked.pid AS blocked_pid,
       blocked.query AS blocked_query,
       blocking.pid AS blocking_pid,
       blocking.query AS blocking_query,
       now() - blocked.query_start AS wait_time
FROM pg_catalog.pg_locks bl
JOIN pg_catalog.pg_stat_activity blocked ON bl.pid = blocked.pid
JOIN pg_catalog.pg_locks l2
    ON bl.transactionid = l2.transactionid AND bl.pid != l2.pid
JOIN pg_catalog.pg_stat_activity blocking ON l2.pid = blocking.pid
WHERE NOT bl.granted
ORDER BY wait_time DESC;

-- Lock types
SELECT pid, mode, locktype, relation::regclass AS table_name,
       granted, waitstart
FROM pg_locks
WHERE NOT granted
  AND locktype = 'relation';

-- Terminate the blocking transaction
SELECT pg_terminate_backend(blocking_pid);
```

```bash
# Alias
pg-locks
```

### 16.3 Query Conflict on a Replica

```sql
-- Long queries on the replica delay WAL replay
-- Symptom: "canceling statement due to conflict with recovery"

-- Solution 1: hot_standby_feedback (report back to the primary)
-- inventory/group_vars/all/vars.yml:
-- pg_hot_standby_feedback: "on"   # Already on

-- Solution 2: increase max_standby_streaming_delay
-- pg_max_standby_streaming_delay: "60s"   # Default 30s

-- Solution 3: if WAL is replayed from the archive, increase max_standby_archive_delay
-- (its streaming counterpart is max_standby_streaming_delay in Solution 2)
-- Through the DCS (pt-config-edit):
-- max_standby_archive_delay: '60s'  -- replay waits at most this long for a conflicting query to finish
```

### 16.4 io_uring Troubleshooting

```bash
# Check the PG 18 io_uring log
journalctl -u patroni | grep -i "io_uring"

# Kernel audit log
ausearch -m AVC -ts recent | grep io_uring

# The SELinux io_uring boolean does NOT exist in this policy (RHEL 9.8):
#   getsebool domain_can_use_io_uring prints "Error getting active value"
# If you suspect io_uring is being blocked, look at the ausearch AVC record above

# io_method CANNOT BE CHANGED IN A SESSION (context=postmaster - requires a restart):
#   ERROR: parameter "io_method" cannot be changed without restarting the server
# The change is made through the DCS (a rolling restart is required):
pt-config-edit    # parameters: io_method: "worker"
```

### 16.5 High Latency Analysis

```sql
-- Latency analysis with pg_stat_statements
SELECT query,
       calls,
       round(mean_exec_time::numeric, 2) AS avg_ms,
       round(stddev_exec_time::numeric, 2) AS std_ms,
       round(max_exec_time::numeric, 2) AS max_ms,
       rows / calls AS rows_per_call
FROM pg_stat_statements
WHERE calls > 100
  AND mean_exec_time > 100
ORDER BY mean_exec_time DESC
LIMIT 20;

-- wait events analysis
SELECT wait_event_type, wait_event, count(*)
FROM pg_stat_activity
WHERE state = 'active'
GROUP BY wait_event_type, wait_event
ORDER BY count DESC;
```

### 16.6 Parameter Convergence and Capacity Test Problems

**Symptom 1 - spurious size difference in the 10-dcs dry-run:** even on a clean
installation the diff table shows a 1-2 MB suggestion such as
`shared_buffers 2420MB -> 2421MB [RESTART]`.

- **Cause:** `auto_tune` derives values from the RAM fact; `MemTotal`
  moves by a few MB between reboots (crashkernel/kernel reservation) -
  it is not a real tuning change, it is formula noise.
- **Solution:** `dcs_size_tolerance_pct` (default `1`) filters these
  differences automatically; on a clean installation the dry-run says
  "Değişiklik yok" ("No change"). If an exact comparison is wanted,
  `-e dcs_size_tolerance_pct=0`. The tolerance is applied only to size-typed
  (kB/MB/GB/TB) values; int/bool values are always compared exactly (see section 2.4).

**Symptom 2 - the rolling restart gets stuck on a decrease:** after a parameter
such as `max_connections` has been LOWERED, the replica is restarted but the
"Pending restart" flag is not cleared; the restart loop repeats and runs into
the timeout.

- **Cause:** for the 5 controldata-bound parameters (`max_connections`,
  `max_prepared_transactions`, `max_locks_per_transaction`,
  `max_worker_processes`, `max_wal_senders`) the replica flag cannot be cleared
  until the leader has restarted with the new (lower) value and the
  `XLOG_PARAMETER_CHANGE` WAL record has reached the replica (Patroni
  `effective_configuration` behaviour).
- **Solution:** restart the leader FIRST, then the replicas.
  `10-dcs-guncelle.yml` and the shared script
  (`roles/patroni/files/patroni-rolling-restart.py`) apply this order
  automatically; in manual interventions follow the order in section 2.4.

**Symptom 3 - pgbench `remaining connection slots are reserved` /
`too many clients`:** a connection error is received in a capacity test with a
high client count. First work out WHERE the test is connecting to:

> **WARNING:** `pgbench` - a capacity test generates heavy CPU/IO/connection load and slows down the running application. Do not run on a live system without approval.

- **If the test is run against the PgBouncer port (6432/6433)** this error is
  normally not seen: the pool absorbs the clients and only `pool_size`
  connections reach the backend (200+ clients on 6432 without problems -
  laboratory test). If the error is seen, look at the
  `max_client_conn` limit (`SHOW POOLS;` / section 15.4). The number of free slots on
  the backend does NOT MEAN client capacity.
- **If the test is run directly against PG (5432)** it has hit the
  `pg_max_connections: 250` limit - this is deliberate design (see section 21.4). If a
  workload that really bypasses the pooler is to be validated, define the
  target with `auto_tune_target_conn` and apply it with `10-dcs-guncelle.yml`;
  otherwise point the test at the pooler port.

---

## 17. Performance Testing with pgbench

> **WARNING:** `pgbench` (and `--tags test`, which runs it) - generates heavy CPU, I/O and WAL load on the cluster; `-i` drops and recreates the pgbench test tables; it can slow down the running application (the size of the impact was not measured). Do not run on a live system without approval.

### 17.1 Automated Test (Ansible)

```bash
ansible-playbook playbooks/patroni-infra-kur.yml --tags test
ls -lt reports/pgbench-*.txt | head -1
```

### 17.2 Manual pgbench

```bash
# pgbench installation
dnf install -y postgresql18   # includes pgbench

# Prepare the test database (scale=10 gives ~1.5M rows)
pgbench -h 10.10.0.43 -p 6432 -U postgres -i -s 10 pgbenchdb

# Basic test (read-write)
pgbench -h 10.10.0.43 -p 6432 -U postgres \
  -c 20 -j 4 -T 60 -P 5 pgbenchdb

# Read-only test (through the replicas)
pgbench -h 10.10.0.43 -p 6433 -U postgres \
  -c 50 -j 8 -T 60 -S pgbenchdb   # -S = SELECT only

# Large-scale test
pgbench -h 10.10.0.43 -p 6432 -U postgres \
  -c 100 -j 16 -T 300 -P 10 pgbenchdb 2>&1 | tee /tmp/pgbench-$(date +%F).txt
```

> **Interpreting a test behind the pool:** 6432/6433 are the PgBouncer ports -
> pgbench clients are absorbed by the pool, and only `pool_size`
> connections reach PostgreSQL. The `-c` value may exceed PG `max_connections`; this
> is normal, and the number of free slots on the backend does not represent client
> capacity (200+ clients run fine on 6432 - laboratory test).
> Details and the connection chain: section 21.4; if you get errors: section 16.6 Symptom 3.

### 17.3 Analysing pgbench Output

```
latency average = 15.3 ms     # Average latency (< 10ms is good for OLTP)
initial connection time = 3.5 ms
tps = 1307.2                  # TPS (transactions/second)
```

**Comparison criteria:**
| Metric | Good | Medium | Poor |
|--------|------|--------|------|
| TPS (20 clients, scale=10) | > 2000 | 500-2000 | < 500 |
| Average latency | < 10ms | 10-50ms | > 50ms |
| Maximum latency | < 200ms | 200ms-1s | > 1s |

### 17.4 io_uring vs worker Comparison

> **WARNING:** `patronictl restart` (changing `io_method` requires a restart) - PostgreSQL restarts, connections are dropped, and there is a short outage. Do not run on a live system without approval.

```bash
# With io_uring
pgbench -h 10.10.0.43 -p 6432 -U postgres -c 50 -j 8 -T 120 pgbenchdb
# with io_method=io_uring, record the TPS

# Turn io_uring off (via DCS: pt-config-edit, set io_method: worker)
# patronictl restart
pgbench -h 10.10.0.43 -p 6432 -U postgres -c 50 -j 8 -T 120 pgbenchdb
# with io_method=worker, record the TPS
# Difference: io_uring usually gives 10-40% higher TPS
```

---

## 18. Maintenance Calendar

### Daily (Automatic)

- autovacuum, autovacuum analyze (managed by PostgreSQL)
- etcd snapshot (cron, 04:00)
- Log rotation (logrotate)

### Weekly (DBA)

> **WARNING:** `vacuumdb -a -z --analyze-only` - runs ANALYZE on every table in every database; generates read I/O and CPU load (impact not measured). Do not run on a live system without approval.

```bash
# Overall cluster health
infra-services && pt-list && etcd-health

# Slow query report
sudo -u postgres psql -c "
SELECT calls, round(mean_exec_time::numeric,2) avg_ms,
       left(query,80) FROM pg_stat_statements
ORDER BY total_exec_time DESC LIMIT 20;" | tee reports/weekly-slow-$(date +%F).txt

# Update statistics
sudo -u postgres vacuumdb -a -z --analyze-only

# Check transaction ID age
pg-txid-age

# Disk usage
infra-disk
```

### Monthly (DBA)

> **WARNING:** `etcdctl defrag --cluster` - during defragmentation the etcd member being defragmented blocks requests; Patroni's access to the DCS may be delayed (impact not measured). `--tags test` generates pgbench load (see the warning in section 17). Do not run on a live system without approval.

```bash
# Full health report
ansible-playbook playbooks/patroni-infra-kur.yml --tags health

# etcd defrag (certificate env vars are ready in a login shell: ETCDCTL_CACERT/CERT/KEY)
etcdctl --endpoints="$ETCD_ENDPOINTS" defrag --cluster

# pgbench performance test
ansible-playbook playbooks/patroni-infra-kur.yml --tags test

# Bloated table check (those with dead_pct > 10)
sudo -u postgres psql -d mydb -c "
SELECT relname, n_dead_tup,
       round(n_dead_tup::numeric*100/nullif(n_live_tup+n_dead_tup,0),2) AS dead_pct
FROM pg_stat_user_tables WHERE n_dead_tup > 1000
ORDER BY dead_pct DESC;"

# Unused indexes
sudo -u postgres psql -d mydb -c "
SELECT indexrelname, pg_size_pretty(pg_relation_size(indexrelid))
FROM pg_stat_user_indexes WHERE idx_scan=0
ORDER BY pg_relation_size(indexrelid) DESC;"
```

### Yearly (DBA)

```bash
# pg_upgrade (major version upgrade - separate procedure)
# SSL certificate renewal (if enabled)
# Check user password expiry
sudo -u postgres psql -c "SELECT usename, valuntil FROM pg_user WHERE valuntil < NOW() + interval '30 days';"
```

---

## 19. SQL Templates Quick Reference

### Buffer Cache Hit Ratio

```sql
SELECT round(sum(heap_blks_hit)::numeric * 100 /
             sum(heap_blks_hit + heap_blks_read), 4) AS cache_hit_pct
FROM pg_statio_user_tables;
-- Target: > 99%
```

```bash
# Alias
pg-cache-hit
```

### Table Sizes

```sql
SELECT schemaname||'.'||tablename AS table,
       pg_size_pretty(pg_total_relation_size(schemaname||'.'||tablename)) AS total,
       pg_size_pretty(pg_relation_size(schemaname||'.'||tablename)) AS table_only
FROM pg_tables
WHERE schemaname = 'public'
ORDER BY pg_total_relation_size(schemaname||'.'||tablename) DESC;
```

### Connection Distribution

```sql
SELECT datname, usename, client_addr, state, count(*)
FROM pg_stat_activity
GROUP BY datname, usename, client_addr, state
ORDER BY count DESC;
```

```bash
# Alias
pg-connections
```

### Replication Lag

```sql
-- On the primary
SELECT client_addr,
       pg_size_pretty(sent_lsn - replay_lsn) AS lag_bytes,
       now() - reply_time AS last_reply_age,
       sync_state
FROM pg_stat_replication;
```

### WAL Generation Rate

```sql
SELECT round(wal_bytes / extract(epoch FROM (now() - stats_reset)) / 1024 / 1024, 2) AS wal_mb_per_sec
FROM pg_stat_wal;
```

```bash
# Alias
pg-wal-size
```

### pg_stat_io Summary (PG 18)

```sql
SELECT backend_type,
       sum(reads) AS total_reads,
       sum(writes) AS total_writes,
       sum(hits) AS buffer_hits,
       round(sum(read_time)::numeric, 2) AS read_ms
FROM pg_stat_io
GROUP BY backend_type
ORDER BY total_reads + total_writes DESC;
```

### Bloat Analysis

```sql
SELECT schemaname, relname,
       pg_size_pretty(pg_total_relation_size(schemaname||'.'||relname)) AS size,
       round(n_dead_tup::numeric * 100 / nullif(n_live_tup + n_dead_tup, 0), 2) AS dead_pct,
       n_live_tup, n_dead_tup
FROM pg_stat_user_tables
WHERE n_dead_tup > 5000
  OR round(n_dead_tup::numeric * 100 / nullif(n_live_tup + n_dead_tup, 0), 2) > 5
ORDER BY dead_pct DESC;
```

```bash
# Alias
pg-bloat
```

### Active Locks

```sql
SELECT blocked.pid AS blocked,
       blocking.pid AS blocking,
       blocked.usename,
       left(blocked.query, 80) AS blocked_query,
       left(blocking.query, 80) AS blocking_query,
       now() - blocked.query_start AS wait_time
FROM pg_stat_activity blocked
JOIN pg_stat_activity blocking
    ON blocking.pid = ANY(pg_blocking_pids(blocked.pid))
ORDER BY wait_time DESC;
```

```bash
# Alias
pg-locks
```

### PG 18 io_uring Impact Analysis

```sql
-- I/O profile with io_uring
SELECT backend_type, object, context,
       reads, writes, hits,
       round(read_time::numeric / nullif(reads, 0), 3) AS avg_read_ms,
       round(write_time::numeric / nullif(writes, 0), 3) AS avg_write_ms
FROM pg_stat_io
WHERE reads + writes > 100
ORDER BY reads + writes DESC
LIMIT 15;
```

---

## 20. PostgreSQL Internal Architecture

As a DBA, understanding how PostgreSQL works is critical for identifying problems and
making performance decisions.

### 20.1 Process Model

PostgreSQL uses a multi-process architecture (not threads). A separate backend process
is created for each connection.

```
postmaster (PID 1 — main process)
├── background writer (bgwriter)    → writes dirty buffers to disk
├── checkpointer                    → manages the checkpoint operation
├── walwriter                       → writes the WAL buffer to disk
├── autovacuum launcher             → starts the autovacuum workers
│   ├── autovacuum worker
│   └── autovacuum worker
├── walsummarizer (PG 17+/18)       → WAL summary generation (incremental backup)
├── wal sender (on the primary)     → sends the WAL stream to the replicas
├── wal receiver (on a replica)     → receives WAL from the primary, applies it
├── logical replication launcher    → logical replication workers
└── backend (separate process per connection)
```

```bash
# See the running processes
ps aux | grep postgres | grep -v grep

# Patroni process tree
systemctl status patroni
```

### 20.2 Memory Structure

```
┌─────────────────── SHARED MEMORY (accessed by all processes) ──────────────┐
│  ┌───────────────────────────────────────────────────────────────────────┐  │
│  │  Shared Buffer Pool          ← shared_buffers (caches disk blocks)          │
│  └───────────────────────────────────────────────────────────────────────┘  │
│  ┌───────────────────────────────────────────────────────────────────────┐  │
│  │  WAL Buffers                 ← wal_buffers (buffer before WAL is written)  │
│  └───────────────────────────────────────────────────────────────────────┘  │
│  ┌───────────────────────────────────────────────────────────────────────┐  │
│  │  Lock Table + Clog + ...     ← transaction states, lock information        │
│  └───────────────────────────────────────────────────────────────────────┘  │
└────────────────────────────────────────────────────────────────────────────┘

PER-BACKEND (each connection uses its own separate memory):
┌────────────────────────────────────────────────────────────────────────────┐
│  work_mem              → ORDER BY, GROUP BY, hash join, merge join           │
│  maintenance_work_mem  → VACUUM, REINDEX, CREATE INDEX, ALTER TABLE          │
│  temp_buffers          → Temporary tables (SET temp_buffers = '64MB')        │
└────────────────────────────────────────────────────────────────────────────┘

OS KERNEL (not exposed by PG, but used by it):
┌────────────────────────────────────────────────────────────────────────────┐
│  effective_cache_size  → Hint given to the planner (shared_buffers + OS page cache) │
│  (This is not what PG actually uses; it is the estimate it tells the planner)       │
└────────────────────────────────────────────────────────────────────────────┘
```

**Rule:** `shared_buffers + (max_connections x work_mem x 4) < Total RAM x 0.80`

### 20.3 MVCC (Multi-Version Concurrency Control)

Writers do not block readers, and readers do not block writers.

```sql
-- Hidden MVCC fields of every row
SELECT ctid,       -- Physical location (block, offset)
       xmin,       -- Transaction ID that created this row
       xmax,       -- Transaction ID that deleted/updated it (0=live)
       cmin, cmax, -- Command IDs
       * FROM my_table LIMIT 5;

-- Dead tuple (MVCC leftovers) status
SELECT relname,
       n_live_tup,
       n_dead_tup,
       round(n_dead_tup * 100.0 / nullif(n_live_tup + n_dead_tup, 0), 2) AS dead_pct,
       last_autovacuum,
       last_autoanalyze
FROM pg_stat_user_tables
ORDER BY n_dead_tup DESC
LIMIT 20;
-- if dead_pct > 10, VACUUM may be needed
-- VACUUM cleans up dead tuples; VACUUM FULL reclaims disk space but takes a table lock
```

### 20.4 WAL Architecture

```
Write flow:
Backend → WAL Buffer ──(walwriter)──→ WAL Files ──(bgwriter/checkpoint)──→ Data Files
                                      /var/lib/pgwal/
                                      000000010000000000000001 (each segment 16MB)
                                                 │
                                                 ▼
                                         WAL Sender ──→ Replica WAL Receiver
```

```sql
-- WAL generation rate (total)
SELECT pg_size_pretty(wal_bytes) AS total_wal,
       round(wal_bytes / extract(epoch FROM (now() - stats_reset)) / 1024 / 1024, 2) AS mb_per_sec
FROM pg_stat_wal;

-- Number of segments
SELECT count(*) AS wal_segments,
       pg_size_pretty(count(*) * 16 * 1024 * 1024) AS total_size
FROM pg_ls_waldir();

-- Current WAL position
SELECT pg_current_wal_lsn(),
       pg_walfile_name(pg_current_wal_lsn()) AS current_segment;
```

### 20.5 Shared Buffer Pool and Cache Monitoring

> **WARNING:** `pg_buffercache` queries - scan all of shared_buffers; with a large `shared_buffers` they can take a long time and generate load (impact not measured). Do not run on a live system without approval.

```sql
-- Install pg_buffercache (once)
CREATE EXTENSION IF NOT EXISTS pg_buffercache;

-- Which tables are in the buffer pool?
SELECT c.relname,
       count(*) AS buffers,
       pg_size_pretty(count(*) * 8192::bigint) AS size_in_cache,
       round(count(*) * 8192.0 / nullif(pg_relation_size(c.oid), 0) * 100, 1) AS pct_cached
FROM pg_buffercache b
JOIN pg_class c ON b.relfilenode = pg_relation_filenode(c.oid)
WHERE c.relkind IN ('r', 'i')   -- table or index
GROUP BY c.oid, c.relname
ORDER BY buffers DESC
LIMIT 20;

-- Total buffer usage
SELECT pg_size_pretty(count(*) * 8192::bigint) AS used_buffer,
       round(count(*) * 100.0 / (
         SELECT setting::bigint FROM pg_settings WHERE name = 'shared_buffers'
       ), 2) AS pct_used
FROM pg_buffercache
WHERE relfilenode IS NOT NULL;

-- Buffer cache usage summary (dirty vs clean)
SELECT CASE usagecount
         WHEN 0 THEN 'unused'
         WHEN 1 THEN 'low'
         WHEN 2 THEN 'medium'
         WHEN 3 THEN 'hot'
         ELSE 'very hot'
       END AS usage_class,
       isdirty,
       count(*) AS buffers
FROM pg_buffercache
GROUP BY usagecount, isdirty
ORDER BY usagecount;
```

**Tip:** Tables with `pct_cached = 100` are entirely in memory - good. For tables close to `0`, you may need to increase shared_buffers or shrink the hot data.

### 20.6 TOAST (Large Object Storage)

TOAST (The Oversized-Attribute Storage Technique) moves values that exceed the 8KB block limit into a separate table.

```sql
-- TOAST storage strategies:
-- PLAIN:    no compression/out-of-line storage (small fixed-length types: int, float)
-- EXTENDED: compress and move out of line if needed (default, for text/jsonb)
-- EXTERNAL: no compression, move out of line directly (fast for access such as regex)
-- MAIN:     compress first, move out of line only if unavoidable

-- Change a column's TOAST strategy
ALTER TABLE documents ALTER COLUMN content SET STORAGE EXTENDED;
ALTER TABLE events ALTER COLUMN raw_payload SET STORAGE EXTERNAL;  -- If regex will be used

-- Which table has a large TOAST table?
SELECT c.relname AS table_name,
       pg_size_pretty(pg_relation_size(c.reltoastrelid)) AS toast_size,
       pg_size_pretty(pg_relation_size(c.oid)) AS table_size
FROM pg_class c
WHERE c.relkind = 'r'
  AND c.reltoastrelid > 0
  AND pg_relation_size(c.reltoastrelid) > 0
ORDER BY pg_relation_size(c.reltoastrelid) DESC
LIMIT 10;

-- See the current TOAST strategies
SELECT attname, attstorage
FROM pg_attribute
WHERE attrelid = 'documents'::regclass
  AND attnum > 0;
-- p=PLAIN, e=EXTENDED, x=EXTERNAL, m=MAIN
```

### 20.7 Tablespace Management

> **WARNING:** `ALTER TABLE/INDEX ... SET TABLESPACE` and `ALTER DATABASE ... SET TABLESPACE` - physically copy the object to the new location and hold an ACCESS EXCLUSIVE lock for the duration of the copy (the table/index is inaccessible; for `ALTER DATABASE` there must be no other connections to the database); they generate heavy I/O. Do not run on a live system without approval.

```sql
-- Create a tablespace (for a different disk or directory)
CREATE TABLESPACE fast_nvme LOCATION '/mnt/nvme/postgresql';
CREATE TABLESPACE archive LOCATION '/mnt/hdd/postgresql';

-- Tablespace list
SELECT spcname,
       pg_size_pretty(pg_tablespace_size(spcname)) AS size,
       pg_tablespace_location(oid) AS location
FROM pg_tablespace
WHERE spcname NOT IN ('pg_default', 'pg_global');

-- Move a table to a different tablespace (takes a table lock)
ALTER TABLE large_table SET TABLESPACE fast_nvme;

-- Put an index in a different tablespace (CONCURRENT - takes no lock)
CREATE INDEX CONCURRENTLY idx_orders_date
    ON orders(created_at)
    TABLESPACE fast_nvme;

-- Move an existing index
ALTER INDEX idx_orders_date SET TABLESPACE fast_nvme;

-- Change the database's default tablespace
ALTER DATABASE mydb SET TABLESPACE fast_nvme;

-- Objects in a tablespace
SELECT relname, relkind, pg_size_pretty(pg_relation_size(oid))
FROM pg_class
WHERE reltablespace = (SELECT oid FROM pg_tablespace WHERE spcname = 'fast_nvme');
```

---

## 21. Connection Management - Advanced

### 21.1 max_connections Formula

```
Formula (without PgBouncer):
  max_connections = (RAM_GB x 1000 / work_mem_MB) x 0.25

Examples:
  4 GB  RAM, work_mem=16MB:  (4x1000/16) x 0.25 = 62,   use 100-150
  8 GB  RAM, work_mem=16MB:  (8x1000/16) x 0.25 = 125,  use 150-200
  16 GB RAM, work_mem=16MB:  (16x1000/16) x 0.25 = 250, use 200-300
  32 GB RAM, work_mem=16MB:  (32x1000/16) x 0.25 = 500, use 300-500

With PgBouncer (recommended):
  PostgreSQL max_connections: 100-250 (keep it low; 250 in this cluster)
  PgBouncer max_client_conn: 1000-5000 (depending on application needs)
  PgBouncer default_pool_size: max_pg_conn / (number_of_dbs x number_of_users)
```

```sql
-- Is it approaching the connection limit?
SELECT
  count(*) AS current,
  (SELECT setting::int FROM pg_settings WHERE name='max_connections') AS max_conn,
  (SELECT setting::int FROM pg_settings WHERE name='superuser_reserved_connections') AS reserved,
  round(count(*) * 100.0 /
        (SELECT setting::int FROM pg_settings WHERE name='max_connections'), 2) AS pct
FROM pg_stat_activity;

-- Connections per user
SELECT usename, count(*), max(now()-query_start) AS longest
FROM pg_stat_activity
WHERE pid != pg_backend_pid()
GROUP BY usename
ORDER BY count DESC;
```

### 21.2 Idle In Transaction - The Most Dangerous State

`idle in transaction` connections:
- Hold table locks, so VACUUM, DDL and autovacuum are blocked
- Prevent old row versions from being cleaned up (the oldest transaction does not advance, so VACUUM cannot remove dead rows); tables bloat

> **WARNING:** `pg_terminate_backend()` - terminates the target sessions; open transactions are rolled back and the application gets a connection error. Do not run on a live system without approval.

```sql
-- Dangerous idle in transaction connections
SELECT pid, usename, datname,
       now() - xact_start AS txn_age,
       wait_event_type, wait_event,
       left(query, 100) AS last_query
FROM pg_stat_activity
WHERE state = 'idle in transaction'
ORDER BY txn_age DESC;

-- Kill idle in transaction sessions older than 5 minutes
SELECT pg_terminate_backend(pid)
FROM pg_stat_activity
WHERE state = 'idle in transaction'
  AND now() - xact_start > interval '5 minutes';
```

```bash
# Automatic cleanup (via DCS)
pt-config-edit
# parameters: idle_in_transaction_session_timeout: '5min'
pt-reload
```

### 21.3 PgBouncer Sizing Formula

```ini
# Formula:
# max_client_conn = Maximum number of connections the application can open
# default_pool_size = PostgreSQL max_connections / (number_of_databases x number_of_users)

# Example: 200 PG connections, 5 application users, 2 databases:
default_pool_size = 20    # 200 / (5 x 2) = 20
max_client_conn = 1000    # Total connections the application can open
reserve_pool_size = 5     # Reserve for spikes (in addition to pool_size)
reserve_pool_timeout = 3  # Time before switching to the reserve pool (seconds)

# Pool mode selection:
# transaction: for OLTP applications (default)
# session:     applications using LISTEN/NOTIFY, prepared statements, SET
# statement:   very simple read queries (rarely suitable in production)
pool_mode = transaction
```

```sql
-- If cl_waiting > 0 the pool is too small; increase default_pool_size
-- If sv_idle is very high the pool is oversized; decrease it
psql -h /var/run/pgbouncer -p 6432 -U postgres pgbouncer -c "SHOW POOLS;"
```

### 21.4 The Connection Chain and Interpreting a Capacity Test

In this cluster, application traffic reaches PostgreSQL through a three-layer chain:

```
Application ──► PgBouncer (6432 write / 6433 read — transaction pooling)
            ──► HAProxy  (5432 write / 5433 read — leader/replica routing)
            ──► PostgreSQL (5432)
```

(Source: port definitions in `inventory/group_vars/all/vars.yml`;
`roles/pgbouncer/templates/pgbouncer.ini.j2`, in `[databases]
* = host=127.0.0.1 port=<haproxy_write_port>`.)

**`pg_max_connections: 250` IS A DELIBERATE DESIGN CHOICE.** The target of 5000
concurrent clients is met not with PostgreSQL connections but with PgBouncer
**transaction pooling**: a connection is taken from the pool and released for each
SQL transaction; `max_client_conn` sets the client ceiling (calculated by auto_tune;
fallback 1000) and `default_pool_size` sets the connections that reach the backend
(fallback 25). Few, warm connections on the PG side = fewer backend processes, less
memory, and a more predictable `work_mem` budget.

**How to interpret a capacity/pgbench test behind the pool:**

- While the test runs against the PgBouncer port, the number of free connection slots
  in PostgreSQL **does not represent client capacity** - the pool absorbs the
  clients. In `pg_stat_activity` you only see `pool_size` backends; the number of
  clients is shown by `SHOW POOLS;` (`cl_active`/`cl_waiting`).
- More than 200 pgbench clients run fine on 6432
  (laboratory test) - there is NO NEED to raise PG `max_connections`.
- If a queue forms in the pool (`cl_waiting > 0`, `avg_wait_time` rising), the
  remedy is again not PG connections but, first, the `default_pool_size`/`max_client_conn`
  balance (see section 21.3).

**Raising `max_connections` is only needed for direct-to-PG workloads that BYPASS
the pooler** (e.g. an application that requires session mode, a separate
reporting cluster). Instead of picking a value by hand for this, use
`auto_tune_target_conn` (`roles/auto_tune/defaults/main.yml`):

| Setting | Behaviour |
|---------|-----------|
| `auto_tune_target_conn: 0` | Off (default) - `pg_max_connections` from vars.yml applies |
| `auto_tune_target_conn: N` (>0) | `pg_max_connections` = (N + `auto_tune_target_conn_headroom` [30]) **rounded UP to the nearest 10** - requires a [RESTART]; the work_mem/pgbouncer calculations use this value |

- The headroom (30) is the allowance for patroni + monitoring + superuser + administrative connections.
- **On a replica `max_connections` CANNOT BE SMALLER than on the primary** - because a
  change made through the DCS applies the same value to all members, this rule is
  preserved automatically (correct behaviour).
- Roll the change out to a running cluster with `10-dcs-guncelle.yml` (see section 2.4);
  when `max_connections` is DECREASED, the rolling restart is subject to the leader-first rule.

> **WARNING:** changing `max_connections` with `10-dcs-guncelle.yml` - requires a [RESTART]; during the rolling restart connections are dropped, the leader changes and there is a short outage. Do not run on a live system without approval.

### 21.5 Two Regimes in a Sustained Write Test - Storage Write Cache

**Symptom:** a pgbench write test gives high TPS for the first 60-80 seconds
(e.g. 11.5k @ 17ms), then TPS drops **permanently** by more than half
(e.g. 4.85k @ 41ms) and stays there until the end of the test. When a read-heavy
period falls between tests, the pattern resets (the next write test
starts "fast" again).

**Root cause (laboratory analysis, quorum `ANY 1` cluster):** the write cache
of the VM/host storage (~300-350MB) absorbs the initial burst; once it is full,
the synchronous write latency of the real device shows through (measured: from ~1.7ms to
~6.7ms per fsync). `IPC:SyncRep` + `LWLock:WALWrite` waits dominate in both
phases (no NEW wait type appears in the slow phase - the same commit-path
waits get longer); `pg_stat_replication.flush_lag` is 0-1ms in the fast phase and
rises to 7-10ms on all replicas in the slow phase.

**Diagnosis order** (do not blame storage before eliminating the other suspects):

1. Is it a checkpoint? Check whether the `checkpoint starting` time in the primary log match
   the moment of the break (`log_checkpoints` is on by default in PG15+).
2. Is it a replica restartpoint? Look for `restartpoint starting` in the replica logs.
3. Is it autovacuum? Run again with `ALTER TABLE <t> SET (autovacuum_enabled=off)`
   (do not forget to `RESET` it after the test); if the break persists, it is not.
4. Is it a pool queue? If latency x TPS is close to the number of clients there is no queue;
   the transaction latency itself has increased (Little's law).
5. Storage probe (while PostgreSQL is idle, target: the WAL file system):

> **WARNING:** the `dd ... oflag=dsync` probe - performs about 1.4 GB of synchronous writes to the WAL file system; it takes up space on the WAL disk and increases commit latency on a running database. Run it only while PostgreSQL is idle; do not run on a live system without approval. For write-heavy `pgbench` tests see the warning in section 17.

```bash
# Windowed dsync writes with UNIQUE blocks - watch MB/s per window.
# CAUTION: overwriting the same file does NOT FILL the cache (you would
# measure falsely fast); write while GROWING the file using seek. Check the
# free space on the WAL fs beforehand (df -h), and delete the probe file.
for w in $(seq 0 13); do
  dd if=/dev/zero of=/var/lib/pgwal/fsync_probe bs=8k count=12500 \
     seek=$((w*12500)) oflag=dsync conv=notrunc 2>&1 | tail -1
done; rm -f /var/lib/pgwal/fsync_probe
# Healthy NVMe with PLP: the windows stay constant. Slow write-cached
# backend: the first windows are fast, then a permanent drop (from ~4.5 to ~1.2 MB/s).
```

**Interpreting the results:**

- Capacity planning is based on **steady-state** TPS; the first 60-80 s are
  "cache flattery". Run write tests for **at least 5 min**.
- The storage assumptions in vars.yml (`effective/maintenance_io_concurrency: 100`,
  `random_page_cost: 1.1` - SSD/virtual) must be verified with the probe - on a platform where
  `lsblk` shows ROTA=1 and ~150 synchronous IOPS these values do not reflect reality
  (the test platform may not be representative of production; if the two are the same,
  lower the values).
- `synchronous_commit=remote_write` lowers the latency somewhat but is a
  durability trade-off - the solution lies in the storage layer (real
  NVMe with PLP; see `donanim-onerileri.md` section 4).
- Putting WAL on a separate disk (`separate_wal: true` - the default in this repo)
  is the right layout; but if both disks sit on the same host backend it does NOT
  solve the break BY ITSELF.

---

## 22. Row Level Security (RLS)

### 22.1 Basic RLS Configuration

```sql
-- Enable row security on a table
ALTER TABLE orders ENABLE ROW LEVEL SECURITY;
ALTER TABLE orders FORCE ROW LEVEL SECURITY;  -- Make the owner subject to the policy too

-- Each user sees only their own orders
CREATE POLICY orders_user_isolation ON orders
    FOR ALL
    TO app_role
    USING (user_id = current_setting('app.current_user_id')::int);

-- Administrators see everything
CREATE POLICY orders_admin_all ON orders
    FOR ALL
    TO admin_role
    USING (true);

-- Read-only policy
CREATE POLICY orders_readonly ON orders
    FOR SELECT
    TO readonly_role
    USING (status != 'deleted');

-- List the policies
SELECT policyname, roles, cmd, qual, with_check
FROM pg_policies
WHERE tablename = 'orders';

-- Test (as another user)
SET ROLE app_user;
SET app.current_user_id = '42';
SELECT * FROM orders;  -- Only rows with user_id=42 are returned
RESET ROLE;
RESET app.current_user_id;
```

### 22.2 Performance Impact

RLS adds a WHERE condition to every query. On large tables, make sure the indexes cover the RLS conditions:

```sql
-- Add an index for the RLS policy condition
CREATE INDEX idx_orders_user_id ON orders(user_id)
    WHERE status != 'deleted';

-- See the effect of the policy with EXPLAIN
EXPLAIN SELECT * FROM orders;
-- "Filter: (user_id = (current_setting('app.current_user_id'))::integer)"
```

---

## 23. Major Version Upgrade

### 23.1 Upgrading with pg_upgrade

Example: upgrading from PostgreSQL 16 to 18. The data is converted in place without copying all of it.

> **WARNING:** This procedure is a full outage: `systemctl stop patroni` (on all nodes) stops the cluster; after `pg_upgrade --link` there is no way back to the old version; `rm -rf /var/lib/pgsql/16/data/* /var/lib/pgwal/*` permanently deletes the replica data. Do not run on a live system without a backup and without approval.

```bash
# 1. Preparation - install the NEW version (do not remove the current version)
dnf install -y postgresql18-server postgresql18

# 2. Initialise the new PostgreSQL (outside Patroni - for the upgrade only)
/usr/pgsql-18/bin/postgresql-18-setup initdb
# Temporary initdb - will be deleted later

# 3. Stop the Patroni cluster (ON ALL NODES)
for node in patroni01 patroni02 patroni03; do
  ssh $node "systemctl stop patroni"
done

# 4. pg_upgrade check (BEFORE the real run)
# (pg_upgrade refuses to run as root; run it as the postgres user)
sudo -u postgres /usr/pgsql-18/bin/pg_upgrade \
  -b /usr/pgsql-16/bin -B /usr/pgsql-18/bin \
  -d /var/lib/pgsql/16/data -D /var/lib/pgsql/18/data \
  --check   # Compatibility check only - makes no changes

# 5. The upgrade is performed only on the primary node
# On the primary node (patroni01 in this example).
# --link: fast with hard links (--clone is preferred for rollback)
su -s /bin/bash postgres -c "
  /usr/pgsql-18/bin/pg_upgrade \
    -b /usr/pgsql-16/bin \
    -B /usr/pgsql-18/bin \
    -d /var/lib/pgsql/16/data \
    -D /var/lib/pgsql/18/data \
    --link \
    -o '-c config_file=/etc/patroni/pg16.conf' \
    -O '-c config_file=/etc/patroni/pg18.conf'
"

# 6. Update the Patroni configuration
# in /etc/patroni/patroni.yml update data_dir, bin_dir, pg version

# 7. Start Patroni on the primary node
systemctl start patroni
pt-list   # Wait for it to become Leader

# 8. Re-clone the replicas
# After pg_upgrade the replicas are incompatible - reinit is mandatory
for node in patroni02 patroni03; do
  ssh $node "rm -rf /var/lib/pgsql/16/data/* /var/lib/pgwal/*"
  ssh $node "systemctl start patroni"   # Patroni will clone automatically
done
pt-list   # Wait for them to be streaming

# 9. Update statistics after the upgrade (recommended)
/usr/pgsql-18/bin/vacuumdb -U postgres -a --analyze-in-stages

# 10. Remove the old version (after verification)
# dnf remove -y postgresql16-server postgresql16
```

**Caution:** `--link` mode is fast, but if the upgrade fails you cannot go back to 16.
For a safe rollback use `--clone` (CoW filesystem) or a snapshot.

### 23.2 pg_upgrade Compatibility Check

```bash
# Check in advance
# (pg_upgrade refuses to run as root; run it as the postgres user)
sudo -u postgres /usr/pgsql-18/bin/pg_upgrade \
  -b /usr/pgsql-16/bin -B /usr/pgsql-18/bin \
  -d /var/lib/pgsql/16/data -D /var/lib/pgsql/18/data \
  --check 2>&1 | tee /tmp/pg_upgrade_check.log

# Things that can cause problems:
# - User-defined data types
# - reg* types (regproc, regclass etc.) if used in table columns
# - Contrib packages must also be installed in the new version
```

---

## 24. Capacity Planning

### 24.1 Growth Estimation

> **WARNING:** `pgstattuple_approx()` - scans the tables; on large tables it generates heavy read I/O (impact not measured). Do not run on a live system without approval.

```sql
-- Database size growth rate (pg_stat_database - since stats_reset)
SELECT datname,
       pg_size_pretty(pg_database_size(datname)) AS current_size,
       pg_size_pretty(
         pg_database_size(datname) /
         extract(epoch FROM (now() - stats_reset)) * 86400 * 30
       ) AS est_monthly_growth,
       stats_reset
FROM pg_stat_database
WHERE datname NOT IN ('template0','template1','postgres')
ORDER BY pg_database_size(datname) DESC;

-- Per-table growth trend (requires monitoring over the last N days)
-- Table bloat status with pgstattuple
CREATE EXTENSION IF NOT EXISTS pgstattuple;
-- (the approx_* fields are returned by pgstattuple_approx(), not pgstattuple())
SELECT tablename,
       (pgstattuple_approx(tablename::regclass)).approx_free_percent AS free_pct,
       (pgstattuple_approx(tablename::regclass)).dead_tuple_len     AS dead_bytes
FROM pg_tables
WHERE schemaname = 'public'
ORDER BY dead_bytes DESC
LIMIT 10;
```

### 24.2 Disk Capacity

> **WARNING:** `du -sh /var/lib/pgsql/18/data/base/` - walks every file in a large data directory; generates metadata I/O (impact not measured). Do not run on a live system without approval; for sizes, the SQL report below or `df` is sufficient.

```bash
# PostgreSQL data size
du -sh /var/lib/pgsql/18/data/base/

# WAL disk usage
du -sh /var/lib/pgwal/
ls /var/lib/pgwal/ | wc -l   # Number of files x 16MB = usage

# /var/lib/pgsql fill ratio
df -h /var/lib/pgsql /var/lib/pgwal

# Projection: WAL MB/hour x 24 = daily WAL
# max_wal_size is usually the instantaneous peak; average WAL ~ wal_bytes / number_of_hours
```

```sql
-- Disk usage report (DB, table, index)
SELECT 'DATABASE' AS type, datname AS name,
       pg_size_pretty(pg_database_size(datname)) AS size
FROM pg_database
WHERE datname NOT IN ('template0','template1')
UNION ALL
SELECT 'TABLE', schemaname||'.'||tablename,
       pg_size_pretty(pg_total_relation_size(schemaname||'.'||tablename))
FROM pg_tables
WHERE schemaname = 'public'
ORDER BY type, name;
```

### 24.3 Connection Capacity

```sql
-- Daily peak connection trend (estimate from pg_stat_database if there is no monitoring)
SELECT datname,
       numbackends AS now,
       (SELECT setting::int FROM pg_settings WHERE name='max_connections') AS max,
       round(numbackends * 100.0 /
             (SELECT setting::int FROM pg_settings WHERE name='max_connections'), 2) AS pct
FROM pg_stat_database
WHERE datname NOT IN ('template0','template1','postgres')
ORDER BY numbackends DESC;
```

### 24.4 Transaction ID Wraparound Planning

```sql
-- Current XID age and estimated time to critical
SELECT datname,
       age(datfrozenxid) AS xid_age,
       2147483647 - age(datfrozenxid) AS xids_remaining,
       round((2147483647 - age(datfrozenxid)) /
             NULLIF((SELECT xact_commit + xact_rollback FROM pg_stat_database
                     WHERE datname = d.datname), 0) / 86400) AS est_days_to_critical
FROM pg_database d
ORDER BY age(datfrozenxid) DESC;

-- Safe thresholds:
-- if xid_age > 200,000,000, an urgent VACUUM FREEZE is required
-- if xid_age > 1,500,000,000, there is a risk of PostgreSQL shutdown!
-- Daily XID consumption ~ TPS x 86400; use it to calculate the wraparound date
```

> **WARNING:** `VACUUM FREEZE` - scans the table from start to end and rewrites pages; generates heavy I/O and WAL (impact not measured). Do not run on a live system without approval.

### 24.5 Capacity Expansion Decisions

| Resource | Threshold | Action |
|----------|-----------|--------|
| CPU | Sustained > 80% | Add vCPUs or optimise queries |
| RAM | Free < 10% | Add RAM; do not increase shared_buffers, because too little memory may be left for the OS cache |
| Disk (PGDATA) | > 75% full | Add a new disk or archive old partitions |
| Disk (WAL) | > 60% full | Decrease max_wal_size or grow the WAL disk |
| Connections | pct > 80% | Increase the PgBouncer pool_size; raising PG max_conn is only for direct workloads that bypass the pooler (`auto_tune_target_conn` - see section 21.4) |
| XID Age | > 100M | Tune autovacuum aggressively, run VACUUM FREEZE |
| Replication Lag | > 100MB | Check the cluster network; replica I/O capacity may be insufficient |

---

## 25. I/O Tuning

### 25.1 Disk Type Detection and Scheduler

> **WARNING:** `echo "none" > /sys/block/<disk>/queue/scheduler` and the udev rule - change the I/O scheduler of a disk that is in use; the impact on a running system is not measured/unknown. `iotop` reads per-process I/O accounting; impact not measured. Do not run on a live system without approval.

```bash
# Disk type: 0=SSD/NVMe, 1=HDD
cat /sys/block/vdb/queue/rotational
cat /sys/block/vdc/queue/rotational

# Show the I/O scheduler
cat /sys/block/vdb/queue/scheduler
# [none] mq-deadline kyber bfq
# For SSD/NVMe 'none' or 'mq-deadline' is preferred

# Change the I/O scheduler (temporary)
echo "none" > /sys/block/vdb/queue/scheduler

# Permanent (udev rule)
cat > /etc/udev/rules.d/60-scheduler.rules << 'EOF'
ACTION=="add|change", KERNEL=="vdb", ATTR{queue/scheduler}="none"
ACTION=="add|change", KERNEL=="vdc", ATTR{queue/scheduler}="none"
EOF
udevadm control --reload-rules

# PGDATA and WAL disk I/O statistics (real time)
iostat -x vdb vdc 1 10

# I/O per PostgreSQL process
iotop -oP -p $(pgrep -d, -f postgres)
```

### 25.2 PostgreSQL I/O Parameters

```yaml
# Change in the DCS with pt-config-edit
postgresql:
  parameters:
    # Project defaults (same as vars.yml - SSD/virtual storage assumption)
    random_page_cost: 1.1           # NVMe: 1.0 | SSD/virtual: 1.1 | HDD: 4.0
    effective_io_concurrency: 100   # PG 18 + io_uring: AIO concurrency per backend (PG default 16)
    maintenance_io_concurrency: 100   # VACUUM/ANALYZE concurrency (same meaning)

    # bgwriter (how aggressively dirty buffers are written)
    bgwriter_lru_maxpages: 200     # Default: 100; max pages written per round
    bgwriter_delay: '50ms'         # Default: 200ms; lowering it keeps bgwriter active
    bgwriter_lru_multiplier: 4.0   # Write-ahead multiplier

    # Checkpoint I/O spreading
    checkpoint_completion_target: 0.9  # Spread out to avoid an I/O spike

    # Parallel I/O (maintenance operations)
    max_parallel_maintenance_workers: 4   # For CREATE INDEX CONCURRENTLY
```

### 25.3 Monitoring I/O Performance

```sql
-- I/O distribution across tables
SELECT relname,
       heap_blks_read,
       heap_blks_hit,
       round(heap_blks_hit * 100.0 / nullif(heap_blks_hit + heap_blks_read, 0), 2) AS hit_pct,
       idx_blks_read,
       idx_blks_hit,
       toast_blks_read
FROM pg_statio_user_tables
ORDER BY heap_blks_read + idx_blks_read DESC
LIMIT 20;

-- Tables with the most disk reads (cache misses)
SELECT relname,
       pg_size_pretty(heap_blks_read * 8192) AS disk_read_total
FROM pg_statio_user_tables
ORDER BY heap_blks_read DESC
LIMIT 10;

-- pg_stat_io (PG 16+) - detailed I/O
SELECT backend_type, object, context,
       reads, read_time::bigint AS read_ms,
       writes, write_time::bigint AS write_ms,
       evictions, hits
FROM pg_stat_io
WHERE reads + writes > 100
ORDER BY read_time + write_time DESC
LIMIT 20;
```

> **WARNING:** `11-disk-kalibrasyon.yml` - runs a measurement that generates heavy I/O load on the storage; it can slow down a running database (impact not measured). Do not run on a live system without approval.

```bash
# OS side: per-process I/O - from the hotproc archive (PCP)
# Only "hot" processes are recorded: >1 core of CPU, >100MB RSS,
# I/O wait, >10MB/s I/O, or postgres/patroni/pgbouncer (always).
# Details: ADMIN-HANDBOOK section 12.4
pmrep -a /var/log/pcp/pmlogger/$(hostname) -S '-1 hour' -t 1m \
  hotproc.io.read_bytes hotproc.io.write_bytes

# Per-process network traffic (bcc netproc - ADMIN-HANDBOOK section 12.5)
pmrep -s 5 bcc.proc.net.tcp.send.bytes bcc.proc.net.tcp.recv.bytes

# MEASURE the storage capacity (random_page_cost / effective_io_concurrency /
# fsync ceiling - on new storage, especially when moving to physical hardware):
# ansible-playbook playbooks/11-disk-kalibrasyon.yml -e disk_kalib_full=true

# Disk latency analysis (iostat)
# await > 10ms means a bottleneck; %util constantly at 100 means I/O is saturated
iostat -x vdb 1 30 | awk '/^vdb/{print $0; if ($10+0 > 5) print "!!! HIGH LATENCY: " $10 "ms"}'
```

### 25.4 Distributing I/O with Tablespaces

```sql
-- Tablespaces for different disks
CREATE TABLESPACE fast_nvme LOCATION '/mnt/nvme/postgresql';
CREATE TABLESPACE slow_archive LOCATION '/mnt/hdd/postgresql';

-- Move frequently accessed (hot) tables to the fast disk (takes a table lock)
ALTER TABLE orders SET TABLESPACE fast_nvme;

-- Indexes on a separate disk (CONCURRENT - takes no lock)
CREATE INDEX CONCURRENTLY idx_orders_user ON orders(user_id)
    TABLESPACE fast_nvme;

-- This project uses a separate disk for WAL by default (separate_wal: true, /var/lib/pgwal)
```

---

## 26. High-Performance Cluster Design

### 26.1 Read Scaling

```
Traffic distribution in this cluster:
  Write: through VIP:6432 to PgBouncer, then to the Primary (patroni01 or the current leader)
  Read:  through VIP:6433 to PgBouncer (round-robin), then to the Replicas (patroni02, patroni03)

Capacity:
  1 Primary + 2 Replicas = 2x read capacity
  Write capacity stays constant (only the Primary writes)
```

```sql
-- Check whether the connection is to the Primary or a Replica
SELECT pg_is_in_recovery();   -- true = Replica (read-only)

-- Connect to a replica (libpq connection string)
-- psql "host=10.10.0.43 port=6433 target_session_attrs=standby"
-- JDBC: targetServerType=preferSlave
```

### 26.2 Hot Standby Parameters

```yaml
postgresql:
  parameters:
    hot_standby: 'on'
    max_standby_streaming_delay: '30s'
    max_standby_archive_delay: '30s'
    hot_standby_feedback: 'on'          # The replica reports its active queries to the Primary
    wal_receiver_timeout: '60s'
    wal_receiver_status_interval: '10s'
```

### 26.3 Time-Delayed Replica (Disaster Recovery Window)

```yaml
# For a specific replica (recovery_min_apply_delay)
postgresql:
  parameters:
    recovery_min_apply_delay: '1h'   # WAL apply delayed by 1 hour
# This replica shows the data as it was 1 hour ago
# A 1-hour window to recover accidentally deleted data
```

### 26.4 Separate Cluster for Analytics (Logical Replication)

> **WARNING:** changing `wal_level: 'logical'` - requires a PostgreSQL restart (connections are dropped, short outage); the impact on WAL volume was not measured. Do not apply on a live system without approval.

```sql
-- Source (Primary) - requires wal_level = logical
-- with pt-config-edit set parameters: wal_level: 'logical'  (requires a restart)

CREATE PUBLICATION olap_pub
    FOR TABLE orders, customers, products;

-- Target (OLAP cluster - a separate PostgreSQL instance):
CREATE SUBSCRIPTION olap_sub
    CONNECTION 'host=10.10.0.44 port=5432 user=replicator password=xxx dbname=mydb'
    PUBLICATION olap_pub;

-- Status
SELECT subname, pid, received_lsn, latest_end_lsn
FROM pg_stat_subscription;
```

### 26.5 NUMA Awareness (Large Servers)

> **WARNING:** `numactl ... patroni` - requires Patroni/PostgreSQL to be stopped and restarted with the NUMA binding (outage); the performance impact of the binding was not measured. `numastat -p` reads `/proc/<pid>/numa_maps`; on a large-memory process (smaps-like, `mmap_lock`) the impact is not measured/unknown. Do not run on a live system without approval.

```bash
# The NUMA tools are not installed by default: dnf install -y numactl
# NUMA topology
numactl --hardware

# Bind PostgreSQL to a NUMA node
numactl --cpunodebind=0 --membind=0 -- \
    su -c "patroni /etc/patroni/patroni.yml" postgres

# NUMA statistics
numastat -p $(pgrep -f 'patroni')
```

### 26.6 Performance SLA Metrics

```sql
-- P95/P99 query latency estimate
SELECT
    percentile_disc(0.95) WITHIN GROUP (ORDER BY mean_exec_time) AS p95_ms,
    percentile_disc(0.99) WITHIN GROUP (ORDER BY mean_exec_time) AS p99_ms
FROM pg_stat_statements
WHERE calls > 10;

-- Average query time
SELECT round(avg(total_exec_time / calls)::numeric, 2) AS avg_query_ms
FROM pg_stat_statements
WHERE calls > 100;
```

**SLA Target Thresholds:**

| Metric | Good | Medium | Poor |
|--------|------|--------|------|
| TPS (OLTP) | > 5000 | 1000-5000 | < 1000 |
| Average latency | < 5ms | 5-50ms | > 50ms |
| P99 latency | < 100ms | 100ms-1s | > 1s |
| Replication lag | < 10MB | 10-100MB | > 100MB |
| Buffer hit ratio | > 99% | 95-99% | < 95% |

---

## 27. Monitoring with Prometheus

### 27.1 Critical Metrics Reference

| Metric | Where to Query | Alarm Threshold |
|--------|----------------|-----------------|
| Replication lag | pg_stat_replication | > 100MB or > 60s |
| Buffer hit ratio | pg_statio_user_tables | < 0.95 |
| Active connections / max | pg_stat_activity | > 80% |
| Deadlock count | pg_stat_database.deadlocks | > 0/minute |
| Temp file size | pg_stat_database.temp_bytes | > 1GB/hour |
| Transaction ID age | age(datfrozenxid) | > 1.5 billion |
| Disk usage | OS df | > 80% |

### 27.2 Monitoring Queries - Dashboard Panel

```sql
-- Instant health summary
SELECT
    (SELECT count(*) FROM pg_stat_activity WHERE state = 'active') AS active_queries,
    (SELECT count(*) FROM pg_stat_activity WHERE state = 'idle in transaction') AS idle_in_txn,
    (SELECT count(*) FROM pg_stat_activity WHERE wait_event IS NOT NULL) AS waiting,
    (SELECT round(sum(heap_blks_hit)::numeric / nullif(sum(heap_blks_hit + heap_blks_read), 0) * 100, 2) FROM pg_statio_user_tables) AS cache_hit_pct,
    (SELECT max(pg_size_pretty(sent_lsn - replay_lsn)) FROM pg_stat_replication) AS max_repl_lag,
    (SELECT pg_size_pretty(pg_database_size(current_database()))) AS db_size,
    (SELECT max(age(datfrozenxid)) FROM pg_database) AS max_txn_age;

-- Lock wait tree
SELECT
    blocked.pid,
    blocked.usename,
    blocked.query AS blocked_query,
    blocking.pid AS blocking_pid,
    blocking.query AS blocking_query,
    now() - blocked.query_start AS blocked_duration
FROM pg_stat_activity blocked
JOIN pg_stat_activity blocking
    ON blocking.pid = ANY(pg_blocking_pids(blocked.pid))
ORDER BY blocked_duration DESC;
```

### 27.3 Prometheus with postgres_exporter

```bash
# postgres_exporter env file
cat > /etc/postgres_exporter.env << 'EOF'
DATA_SOURCE_NAME="postgresql://monitoring:MonParola@localhost:5432/postgres?sslmode=disable"
EOF

# Systemd service
cat > /etc/systemd/system/postgres_exporter.service << 'EOF'
[Unit]
Description=PostgreSQL Prometheus Exporter
After=network.target

[Service]
EnvironmentFile=/etc/postgres_exporter.env
ExecStart=/usr/local/bin/postgres_exporter \
  --web.listen-address=:9187 \
  --log.level=info
Restart=on-failure
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF

systemctl daemon-reload
systemctl enable --now postgres_exporter
```

```yaml
# /etc/prometheus/rules/postgresql.yml
groups:
  - name: postgresql
    rules:
      - alert: PostgreSQLReplicationLag
        expr: pg_replication_lag > 100000000
        for: 5m
        annotations:
          summary: "Replica lag > 100MB"

      - alert: PostgreSQLHighConnections
        expr: sum(pg_stat_activity_count) / pg_settings_max_connections > 0.8
        for: 2m
        annotations:
          summary: "Connection count exceeded the 80% threshold"

      - alert: PostgreSQLLowCacheHit
        expr: pg_stat_database_blks_hit_ratio < 0.95
        for: 5m
        annotations:
          summary: "Buffer cache hit ratio dropped below 95%"

      - alert: PostgreSQLXIDNearExhaustion
        expr: pg_database_wraparound_age > 1500000000
        for: 0m
        labels:
          severity: critical
        annotations:
          summary: "Transaction IDs about to run out - URGENT VACUUM required"

      - alert: PostgreSQLDeadlockDetected
        expr: increase(pg_stat_database_deadlocks_total[5m]) > 0
        for: 0m
        annotations:
          summary: "Deadlock detected: {{ $labels.datname }}"

      - alert: PostgreSQLTempFilesHigh
        expr: pg_stat_database_temp_bytes > 1073741824
        for: 5m
        annotations:
          summary: "Temp file usage exceeded 1GB - increase work_mem"

      - alert: PostgreSQLDiskFull
        expr: node_filesystem_avail_bytes{mountpoint="/var/lib/pgsql"} /
              node_filesystem_size_bytes{mountpoint="/var/lib/pgsql"} < 0.20
        for: 5m
        labels:
          severity: critical
        annotations:
          summary: "PGDATA disk is 80% full"
```

---

## 28. Security (DBA Perspective)

### 28.1 Principle of Least Privilege

```sql
-- Remove the default privileges from PUBLIC
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
REVOKE ALL ON DATABASE mydb FROM PUBLIC;

-- Application user: only its own schema
CREATE USER app WITH PASSWORD 'GuvenliP@r0la!' NOSUPERUSER;
GRANT CONNECT ON DATABASE mydb TO app;
GRANT USAGE, CREATE ON SCHEMA app_schema TO app;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA app_schema TO app;
GRANT USAGE, UPDATE ON ALL SEQUENCES IN SCHEMA app_schema TO app;
ALTER DEFAULT PRIVILEGES IN SCHEMA app_schema
    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO app;

-- DBA role: privileged but not SUPERUSER
CREATE ROLE dba_role NOLOGIN;
GRANT CONNECT ON DATABASE mydb TO dba_role;
GRANT ALL PRIVILEGES ON SCHEMA public TO dba_role;
GRANT ALL PRIVILEGES ON ALL TABLES IN SCHEMA public TO dba_role;
CREATE USER dba_user WITH PASSWORD 'GuvenliP@r0la!' NOSUPERUSER;
GRANT dba_role TO dba_user;

-- Monitoring: pg_monitor
CREATE USER monitoring WITH PASSWORD 'MonParola!';
GRANT pg_monitor TO monitoring;
GRANT CONNECT ON DATABASE mydb TO monitoring;
```

### 28.2 Audit Logging with pgAudit

> **This project ENABLES pgaudit BY DEFAULT**: `vars.yml`
> `pg_pgaudit_enabled: true`, scope `pg_pgaudit_log: "ddl, role"` - low
> volume, high security/compliance (KVKK, the Turkish data protection law) value. On a
> fresh installation the bootstrap applies it automatically; on an existing cluster use
> `10-dcs-guncelle.yml -e dcs_apply=true` (shared_preload_libraries changes, so a rolling restart is needed).
> Audit logs are written to a directory SEPARATE from PGDATA (`pg_log_dir`, default
> `/var/lib/pgsql/log-audit`; a separate LV is recommended in production) - so that a log flood does
> not take down PGDATA/WAL. The block below is for **WIDENING the scope** (e.g.
> `WRITE` - CAUTION: high volume + performance cost on OLTP; only if the log FS is on
> a separate LV).

```yaml
# Widening the scope - patronictl edit-config or pg_pgaudit_log in vars.yml
postgresql:
  parameters:
    shared_preload_libraries: 'pg_stat_statements, pgaudit'
    pgaudit.log: 'ddl, role'          # project default; write/read/all produce a high volume

    pgaudit.log_catalog: 'off'
    pgaudit.log_parameter: 'on'
    pgaudit.log_relation: 'on'
    log_connections: 'on'
    log_disconnections: 'on'
```

```sql
-- The extension is created automatically on the leader by the patroni role; manually:
CREATE EXTENSION IF NOT EXISTS pgaudit;

-- Audit all activity for a specific role (targeted - low volume)
ALTER USER sensitive_user SET pgaudit.log = 'ALL';

-- View the audit logs (the logs are in the separate log-audit directory):
-- grep 'AUDIT:' /var/lib/pgsql/log-audit/*.log | tail -50
```

### 28.3 Data Encryption (pgcrypto)

```sql
CREATE EXTENSION IF NOT EXISTS pgcrypto;

-- Symmetric encryption (AES)
INSERT INTO sensitive_data(national_id, name)
VALUES (pgp_sym_encrypt('12345678901', 'gizli-anahtar-256bit'), 'Ad Soyad');

-- Decryption
SELECT pgp_sym_decrypt(national_id::bytea, 'gizli-anahtar-256bit') AS national_id
FROM sensitive_data WHERE id = 1;

-- Secure password storage (bcrypt)
INSERT INTO users(email, password_hash)
VALUES ('user@example.com', crypt('kullanici_parolasi', gen_salt('bf', 12)));

-- Password verification
SELECT EXISTS(
    SELECT 1 FROM users
    WHERE email = 'user@example.com'
      AND password_hash = crypt('kullanici_parolasi', password_hash)
) AS valid_login;
```

### 28.4 Password Policy and Expiry

```sql
-- Password expiry
ALTER USER app VALID UNTIL '2027-12-31';

-- Check passwords that are about to expire
SELECT usename, valuntil,
       valuntil - now() AS time_remaining
FROM pg_user
WHERE valuntil IS NOT NULL
  AND valuntil < now() + interval '30 days'
ORDER BY valuntil;
```

---

## 29. WAL Analysis with pg_waldump

### 29.1 Reading a WAL Segment

```bash
# Read a WAL segment - statistics by record type
/usr/pgsql-18/bin/pg_waldump \
    /var/lib/pgwal/000000010000000000000001 \
    --stats=record

# A specific LSN range
/usr/pgsql-18/bin/pg_waldump \
    --start=0/1000000 \
    --end=0/2000000 \
    /var/lib/pgwal/

# WAL records of a specific relation
# Find the OID:
sudo -u postgres psql -c "SELECT oid FROM pg_class WHERE relname='orders';"
/usr/pgsql-18/bin/pg_waldump \
    --relation=16384/16385 \
    /var/lib/pgwal/000000010000000000000001
```

### 29.2 WAL Size Analysis

```sql
-- Number of segments in the WAL directory
SELECT count(*) AS segments,
       pg_size_pretty(count(*) * 16 * 1024 * 1024) AS total_size,
       min(name) AS oldest,
       max(name) AS newest
FROM pg_ls_waldir();

-- WAL generation rate (MB/hour)
SELECT round(wal_bytes / extract(epoch FROM (now() - stats_reset)) / 1024 / 1024 * 3600, 2) AS wal_mb_per_hour
FROM pg_stat_wal;

-- Tables generating the most WAL
SELECT relname,
       n_tup_ins + n_tup_upd + n_tup_del AS total_changes,
       n_tup_upd AS updates,
       n_tup_del AS deletes
FROM pg_stat_user_tables
ORDER BY total_changes DESC
LIMIT 10;
```

### 29.3 WAL-Related Problems

> **WARNING:** `pg_drop_replication_slot()` - cannot be undone; the WAL held by the slot becomes removable, and if the replica/subscriber using that slot has fallen behind it must be rebuilt (reinit). Do not run on a live system without approval.

```bash
# WAL disk is full (CRITICAL)
df -h /var/lib/pgwal

# Which slots are holding WAL?
sudo -u postgres psql -c "
SELECT slot_name,
       pg_size_pretty(pg_wal_lsn_diff(pg_current_wal_lsn(), restart_lsn)) AS retained_wal,
       active
FROM pg_replication_slots
ORDER BY pg_wal_lsn_diff(pg_current_wal_lsn(), restart_lsn) DESC;"

# Drop an inactive slot (if no replica is connected)
sudo -u postgres psql -c "SELECT pg_drop_replication_slot('slot_name');"
```

---

## 30. Parallel Query and JIT - In Detail

### 30.1 Parallel Query Configuration

```yaml
postgresql:
  parameters:
    max_parallel_workers: 8
    max_parallel_workers_per_gather: 4
    max_parallel_maintenance_workers: 4
    min_parallel_table_scan_size: '8MB'
    min_parallel_index_scan_size: '512kB'
    parallel_tuple_cost: 0.1
    parallel_setup_cost: 1000
```

```sql
-- Parallel query test
SET max_parallel_workers_per_gather = 4;
EXPLAIN (ANALYZE, BUFFERS)
SELECT count(*) FROM large_table WHERE amount > 100;
-- A "Gather" node should appear

-- Force parallelism (for testing)
SET parallel_tuple_cost = 0;
SET parallel_setup_cost = 0;
SET min_parallel_table_scan_size = 0;
EXPLAIN SELECT count(*) FROM large_table;

-- Turn parallelism off (troubleshooting)
SET max_parallel_workers_per_gather = 0;
```

### 30.2 JIT Compilation - In Detail

```sql
-- JIT status
SHOW jit;                       -- on
SHOW jit_above_cost;            -- 100000
SHOW jit_inline_above_cost;     -- 500000

-- See JIT usage
EXPLAIN (ANALYZE, VERBOSE)
SELECT sum(amount) FROM orders WHERE user_id > 0;
-- "JIT: Functions: 3, Inlining: true, Optimization: true" should appear

-- Turn off for OLTP queries (overhead)
SET jit = off;
-- Keep on for analytics (aggregation, sorting and hash joins get faster)
```

### 30.3 Parallel Query Problems

```sql
-- Check a function's parallel safety
SELECT proname, proparallel
FROM pg_proc
WHERE proname = 'my_function';
-- 's'=safe, 'r'=restricted, 'u'=unsafe

-- Mark as PARALLEL SAFE (make sure it really is safe!)
ALTER FUNCTION my_function() PARALLEL SAFE;
```

---

## Appendix A: Performance Tuning Quick Reference (YAML)

> **WARNING:** Some of these parameters (`shared_buffers`, `max_connections`, `wal_level`, `wal_buffers`, `huge_pages`, `shared_preload_libraries`) require a PostgreSQL restart - a restart drops connections and causes a short outage. The values are an example profile; do not apply on a live system without approval.

```yaml
# Apply through the DCS with patronictl edit-config

# --- 16GB RAM, 8 vCPU (example profile) ---
shared_buffers: '4GB'
effective_cache_size: '12GB'
work_mem: '16MB'
maintenance_work_mem: '512MB'
max_connections: 200
max_parallel_workers: 8
max_parallel_workers_per_gather: 4
autovacuum_max_workers: 5

# --- 32GB RAM, 16 vCPU ---
# shared_buffers: '8GB'
# effective_cache_size: '24GB'
# work_mem: '32MB'
# maintenance_work_mem: '1GB'
# max_connections: 300

# --- 64GB RAM, 32 vCPU ---
# shared_buffers: '16GB'
# effective_cache_size: '48GB'
# work_mem: '64MB'
# maintenance_work_mem: '2GB'
# max_connections: 200   # Keep it lower with PgBouncer
# huge_pages: 'on'

# --- WAL and Checkpoint ---
min_wal_size: '512MB'
max_wal_size: '4GB'
checkpoint_timeout: '15min'
checkpoint_completion_target: 0.9
wal_compression: 'lz4'
wal_level: 'replica'
wal_buffers: '64MB'

# --- I/O (project default - see section 25.2; random_page_cost 1.0 on NVMe) ---
random_page_cost: 1.1
effective_io_concurrency: 100
maintenance_io_concurrency: 100    # VACUUM/ANALYZE concurrency
bgwriter_lru_maxpages: 200
bgwriter_delay: '50ms'

# --- Connections ---
superuser_reserved_connections: 3
idle_in_transaction_session_timeout: '5min'
statement_timeout: '0'
lock_timeout: '0'

# --- Autovacuum ---
autovacuum_naptime: '30s'
autovacuum_vacuum_scale_factor: 0.02
autovacuum_analyze_scale_factor: 0.01
autovacuum_vacuum_cost_delay: '2ms'
autovacuum_vacuum_cost_limit: 400
autovacuum_freeze_max_age: 200000000

# --- Planner ---
default_statistics_target: 100
jit: 'on'
jit_above_cost: 100000

# --- Logging ---
log_min_duration_statement: 500
log_checkpoints: 'on'
log_lock_waits: 'on'
log_temp_files: 0
log_autovacuum_min_duration: 250
log_deadlocks: 'on'
shared_preload_libraries: 'pg_stat_statements, pgaudit'
pg_stat_statements.max: 10000
pg_stat_statements.track: 'all'
```

---

## Appendix B: Diagnostic Queries Quick Reference

```sql
-- ================================================================
-- PostgreSQL Diagnostics - Quick Reference
-- Usage: sudo -u postgres psql -d mydb -f ~postgres/tanilama.sql
-- ================================================================

\echo '=== CONNECTION STATUS ==='
SELECT state, count(*), datname, usename
FROM pg_stat_activity
WHERE pid != pg_backend_pid()
GROUP BY state, datname, usename
ORDER BY count DESC;

\echo ''
\echo '=== WAITING LOCKS ==='
SELECT blocked.pid AS blocked_pid,
       blocked.usename,
       left(blocked.query, 60) AS blocked_query,
       blocking.pid AS blocking_pid,
       left(blocking.query, 60) AS blocking_query,
       now() - blocked.query_start AS wait_time
FROM pg_stat_activity blocked
JOIN pg_stat_activity blocking
    ON blocking.pid = ANY(pg_blocking_pids(blocked.pid))
ORDER BY wait_time DESC;

\echo ''
\echo '=== CACHE HIT RATIO ==='
SELECT round(sum(heap_blks_hit)::numeric /
             nullif(sum(heap_blks_hit + heap_blks_read), 0) * 100, 2) AS cache_hit_pct
FROM pg_statio_user_tables;

\echo ''
\echo '=== LARGEST TABLES (TOP 10) ==='
SELECT relname,
       pg_size_pretty(pg_total_relation_size(relid)) AS total,
       n_live_tup AS live_rows, n_dead_tup AS dead_rows
FROM pg_stat_user_tables
ORDER BY pg_total_relation_size(relid) DESC LIMIT 10;

\echo ''
\echo '=== TRANSACTION ID AGE (WRAPAROUND RISK) ==='
SELECT datname,
       age(datfrozenxid) AS xid_age,
       2147483647 - age(datfrozenxid) AS xids_remaining,
       CASE WHEN age(datfrozenxid) > 1500000000 THEN 'CRITICAL!'
            WHEN age(datfrozenxid) > 200000000  THEN 'WARNING'
            ELSE 'OK' END AS durum
FROM pg_database ORDER BY age(datfrozenxid) DESC;

\echo ''
\echo '=== TABLES WAITING FOR AUTOVACUUM ==='
SELECT schemaname || '.' || relname AS tablo,
       n_dead_tup AS dead_rows,
       round(n_dead_tup * 100.0 / nullif(n_live_tup + n_dead_tup, 0), 2) AS dead_pct,
       last_autovacuum, last_autoanalyze
FROM pg_stat_user_tables
WHERE n_dead_tup > 1000
ORDER BY n_dead_tup DESC LIMIT 15;

\echo ''
\echo '=== REPLICATION STATUS ==='
SELECT client_addr, state,
       pg_size_pretty(sent_lsn - replay_lsn) AS lag_bytes,
       write_lag, flush_lag, replay_lag, sync_state
FROM pg_stat_replication;

\echo ''
\echo '=== SLOWEST QUERIES ==='
SELECT calls,
       round(mean_exec_time::numeric, 2) AS avg_ms,
       round(max_exec_time::numeric, 2) AS max_ms,
       left(query, 80) AS sorgu
FROM pg_stat_statements
WHERE calls > 10
ORDER BY mean_exec_time DESC LIMIT 15;

\echo ''
\echo '=== UNUSED INDEXES ==='
SELECT schemaname || '.' || relname AS tablo,
       indexrelname AS index_adi,
       pg_size_pretty(pg_relation_size(indexrelid)) AS boyut
FROM pg_stat_user_indexes
WHERE idx_scan = 0
  AND indexrelid NOT IN (
      SELECT conindid FROM pg_constraint WHERE contype IN ('p', 'u')
  )
ORDER BY pg_relation_size(indexrelid) DESC LIMIT 10;

\echo ''
\echo '=== WAL STATUS ==='
SELECT pg_size_pretty(wal_bytes) AS total_wal,
       round(wal_bytes / extract(epoch FROM (now() - stats_reset)) / 1024 / 1024, 2) AS mb_per_sec,
       stats_reset
FROM pg_stat_wal;
```

---

*This handbook is specific to the PostgreSQL environment in the Patroni HA cluster.*
*When changing parameters, use `patronictl edit-config`; do not edit `postgresql.conf` directly.*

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
| `infra-disk` | System resources | `df -hT \| grep -E "Filesystem\|xfs\|ext4\|/dev/"` |
| `infra-services` | Local services | `infra-status` |
| `pg-bloat` | Maintenance: bloat / vacuum / wraparound | `$_PSQL -c "SELECT schemaname, relname, n_dead_tup, n_live_tup, round(n_dead_tup*100.0/NULLIF(n_live_tup+n_dead_tup,0),1) AS dead_pct, last_autovacuum FROM pg_stat_user_tables WHERE n_dead_tup > 1000 ORDER BY n_dead_tup DESC LIMIT 20;" postgres` |
| `pg-cache-hit` | Cache / performance | `$_PSQL -c "SELECT datname, round(100*blks_hit/NULLIF(blks_hit+blks_read,0),2) AS cache_hit_pct, blks_hit, blks_read FROM pg_stat_database WHERE datname NOT LIKE 'template%' ORDER BY cache_hit_pct;" postgres` |
| `pg-checkpoint` | Checkpoint / settings | `$_PSQL -c "SELECT * FROM pg_stat_checkpointer;" postgres 2>/dev/null \|\| $_PSQL -c "SELECT checkpoints_timed, checkpoints_req, buffers_checkpoint FROM pg_stat_bgwriter;" postgres` |
| `pg-connections` | Connections | `$_PSQL -c "SELECT count(*) AS total, state, wait_event_type, wait_event FROM pg_stat_activity GROUP BY state,wait_event_type,wait_event ORDER BY total DESC;" postgres` |
| `pg-locks` | Locks | `$_PSQL -c "SELECT l.pid, mode, granted, relation::regclass AS table, left(a.query,80) AS query FROM pg_locks l JOIN pg_stat_activity a USING(pid) WHERE relation IS NOT NULL ORDER BY granted, pid;" postgres` |
| `pg-primary` | Connection | `$PSQL_BIN -h <haproxy_vip> -p <haproxy_write_port> -U postgres postgres` |
| `pg-repl-status` | Replication | `$_PSQL -c "SELECT application_name, client_addr, state, write_lag, flush_lag, replay_lag, sync_state FROM pg_stat_replication ORDER BY application_name;" postgres` |
| `pg-replica` | Connection | `pg-connect-ro` |
| `pg-slow` | Slow queries / pg_stat_statements | `$_PSQL -c "SELECT pid, usename, now()-query_start AS duration, left(query,100) AS query, state, wait_event FROM pg_stat_activity WHERE state != 'idle' AND now()-query_start > interval '5 seconds' ORDER BY duration DESC;" postgres` |
| `pg-txid-age` | Maintenance: bloat / vacuum / wraparound | `$_PSQL -c "SELECT datname, age(datfrozenxid) AS xid_age, round(age(datfrozenxid)*100.0/2000000000,1) AS wraparound_pct FROM pg_database ORDER BY age(datfrozenxid) DESC;" postgres` |
| `pg-wal-size` | Replication | `$_PSQL -tAc "SELECT pg_size_pretty(sum(size)) AS wal_size FROM pg_ls_waldir();" postgres` |
| `pt-api-health` | REST API | `$_PA_REST_CURL $_PA_REST/health \| python3 -m json.tool 2>/dev/null \|\| $_PA_REST_CURL $_PA_REST/health` |
| `pt-config-edit` | Configuration | `patronictl -c $PATRONI_CONFIG edit-config` |
| `pt-config-show` | Configuration | `patronictl -c $PATRONI_CONFIG show-config` |
| `pt-history` | Cluster status | `patronictl -c $PATRONI_CONFIG history` |
| `pt-list` | Cluster status | `patronictl -c $PATRONI_CONFIG list` |
| `pt-reload` | Leader / switchover / maintenance | `patronictl -c $PATRONI_CONFIG reload <patroni_scope>` |

<!-- takma-ad-eki: son -->
