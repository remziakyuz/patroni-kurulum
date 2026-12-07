# HARDWARE RECOMMENDATIONS - ENTERPRISE TARGET WORKLOAD

**English** | [Türkçe](../tr/donanim-onerileri.md)

**Version:** v2.6.0 (2026-12-08) | **Support:** destek@akyuz.tech

**Target:** 5,000 concurrent client connections | 1,000 writes/s | 4,000 reads/s
(about 100 times the laboratory test environment)

**Cluster:** pg-cluster (PostgreSQL 18 + Patroni 4 + etcd 3.7)

> **NOTE:** All recommendations are based on official/documented sources (References at the end).
> Final sizing must ALWAYS be tested with your own workload - `05-db-test.yml` (pgbench) and
> `tests/auto-tune-simulasyon.yml` in this repo are the tools for this verification.

> **WARNING:** `05-db-test.yml` (`pgbench`) - puts heavy CPU, disk IO and connection load on the
> database; it can slow down running applications. Impact not measured. Do not run it on a live
> system without approval.

## 1. WORKLOAD ANALYSIS - what do 5000 connections NOT require?

The most critical architectural fact: 5,000 client connections do not mean 5,000 PostgreSQL connections.
PostgreSQL starts a separate process for every connection; thousands of backends are a heavy
load on the CPU scheduler and on memory (PostgreSQL wiki - "Number Of Database Connections":
the best throughput is generally obtained at small multiples of the core count [K1]). That is
why the architecture is:

```
5,000 clients → HAProxy (L4) → PgBouncer (transaction pooling)
              → ~100-200 real PG connections → PostgreSQL
```

With 1,000 writes/s + 4,000 reads/s and an average query of 2-10ms, ACTIVE concurrency is 5000 TPS x
0.005s, about 25-50 queries; 200 PG connections are more than enough. Pooling is guaranteed against
slot overflow by the auto_tune budget model (the pool+reserve total is at most max_connections -
superuser_reserved - headroom; `tests/auto-tune-simulasyon.yml` I5).

## 2. CPU - PostgreSQL nodes: at least 20-32 cores

- 25-50 active queries + autovacuum (at most 8) + walsender(2) + checkpoint/bgwriter + parallel worker
  pool: with these, 32 physical cores is the balanced target; 20 cores is the lower limit (about 60-70%
  peak utilisation at the target load).
- SMT/Hyper-Threading can stay enabled; measurement must be done with REAL cores, not vCPUs. NUMA:
  on a dual-socket system prefer a shared_buffers that fits in a single NUMA node rather than
  interleaving PostgreSQL memory [K1][K2].
- auto_tune behaviour (verified by simulation): with 32 cores, `max_worker_processes=32`,
  `max_parallel_workers=16`, per_gather=4 (ceiling 8), `autovacuum_max_workers=8`.
- HAProxy/PgBouncer nodes: HAProxy does a lot of work with few cores (nbthread=8 @16k conn);
  PgBouncer is SINGLE-THREADED [K5] - when the pooler saturates the CPU the solution is not a
  bigger core but additional pgbouncer instances with so_reuseport (`pgbouncer_so_reuseport: true` +
  a second service; the PgBouncer documentation officially supports this pattern [K5]). An LB node
  with 8-16 cores is sufficient for the target load.

## 3. RAM - PostgreSQL nodes: the 1TB target is right, the distribution matters

- **shared_buffers:** the official PostgreSQL documentation considers 25% a "reasonable starting
  value" and stresses that the benefit of larger values depends on the workload, and the DOUBLE
  buffering with the OS cache [K2]. At 1TB an uncontrolled 25% = 256GB is a checkpoint write-storm
  risk; this is why auto_tune applies a 64GB CEILING (`auto_tune_shared_buffers_max_mb` - it can be
  raised deliberately after a workload test). The remaining RAM is not wasted: the OS page cache is
  the real accelerator of the 4,000 reads/s, and effective_cache_size (RAMx0.75) tells the planner
  about it [K2].
- **huge_pages:** with at least 64GB RAM auto_tune selects 'on' - the PostgreSQL documentation recommends
  huge pages for a large shared_buffers (it lowers TLB pressure) [K2]. For 64GB of shared_buffers,
  ~37.7k x 2MB pages (+15% margin) are reserved automatically.
- **work_mem:** the budget model (RAMx0.05/profile/concurrency) produces 209MB at 1TB (clamp
  256MB) - it reduces sorts/hashes spilling to disk; the theoretical worst case is shown
  transparently in the report and a warning is produced if it exceeds RAM.
- **Note for 1TB+:** so that the `vm.nr_hugepages` setting is not affected by fragmentation of
  large memory after boot, it is verified after the installation reboot (03-security); the target
  count is persistent in sysctl.

## 4. DISK - Enterprise NVMe: NOT without PLP

- **MANDATORY FEATURE:** Power-Loss Protection (PLP; enterprise/datacenter class NVMe).
  PostgreSQL durability relies on fsync being REALLY persistent; the documentation clearly says
  that disks whose write cache is not flushed reliably CAN CORRUPT the database on power loss [K3].
  Consumer NVMe drives either lie on fsync or slow down ~50-100x with cache-flush; an enterprise
  NVMe with PLP safely treats fsync as "done" in the cache, so it is both correct and fast.
- **IOPS/latency target:** 1,000 writes/s means about 1,000+ WAL fsync/s (fewer with group commit) +
  checkpoint/heap writes + autovacuum. The typical 4K random write performance of datacenter NVMe
  drives (hundreds of thousands of IOPS, <100us latency) meets this target with a margin of tens of
  times - the critical metric is not IOPS but synchronous write LATENCY (the commit latency floor).
- **Layout:** WAL on a SEPARATE NVMe (sequential write isolation - this repo already does this with
  `separate_wal`), PGDATA on a separate NVMe. WAL disk size: because of the auto_tune file system
  caps (max_wal at most 40%, wal_keep at most 15%, slot ceiling + 3GB reserve) the RECOMMENDATION is at least 500GB -
  with 1TB RAM a max_wal of 64GB has room to breathe and space remains for slot accumulation during
  replica maintenance windows.
- **File system:** XFS (RHEL default; the repo uses LVM+XFS). If RAID is needed, RAID10 for NVMe
  (no write penalty); parity RAID (5/6) is not suitable for WAL.
- **VERIFICATION MANDATORY - fsync probe (a lesson from the laboratory test environment):** the
  "NVMe" label is not enough; BEFORE installation run a unique-block dsync probe on the WAL file
  system (command: `DBA-HANDBOOK.md` section 21.5).
  AUTOMATION: `playbooks/11-disk-kalibrasyon.yml` (disk calibration) automates this
  probe and the planner parameter measurements (random_page_cost ratio, effective_io_concurrency from
  the iodepth IOPS plateau); on physical hardware run it with `-e disk_kalib_full=true`
  (300 s steady state); the report is written to `reports/disk-kalibrasyon-<host>-<tarih>.txt`.
  In the laboratory test environment the virtio disks absorbed the first ~300-350MB through the host write
  cache at ~4.5MB/s and then dropped to a persistent ~1.2MB/s (fsync from ~1.7 ms to 6.7 ms), so sustained write
  TPS halved after 60-80 s. If MB/s does not stay constant between windows, that storage
  DETERMINES the steady-state floor of the 1,000 writes/s target; a capacity plan cannot be built
  on the "cache-flattered" numbers of the first minute.

> **WARNING:** the fsync probe and `playbooks/11-disk-kalibrasyon.yml` - produce heavy synchronous
> writes and an IO measurement load on the WAL/data disk (300 s with `-e disk_kalib_full=true`);
> they can increase commit latency on a running database that uses the same disk. Impact not
> measured. Run them before installation or on a test server; do not run them on a live system
> without approval.

## 5. NETWORK - 10/25GbE: design for LATENCY, not bandwidth

- Capacity maths: 1,000 writes/s x ~1-5KB WAL record comes to about 1-5MB/s; with 2 replicas
  replication stays <100Mbit/s. With 25GbE there is NO bandwidth problem; the real gain is LOW LATENCY:
  quorum sync adds the cluster-network RTT to the commit (local 25G ~0.05-0.2ms - negligible per
  commit; laboratory measurement: 200k-row CREATE TABLE AS in 218ms with quorum on).
- The TWO SEPARATE NETWORKS architecture must be kept (this repo: public + cluster) - a pgbench
  wave or backup traffic must NEVER squeeze the etcd heartbeats.
- The official etcd hardware guide is sensitive to network latency: it recommends low RTT between
  members + a lossless L2 [K4]. A 10/25G LAN is ideal; etcd stretched over a WAN is not supported
  in this architecture.
- Jumbo frames (MTU 9000) are an optional improvement for replication/etcd on the cluster network -
  if enabled they must be consistent end to end.

## 6. etcd NODES - official guide values

etcd.io hardware guide [K4]:

- Small/medium cluster: 2-4 cores and 8GB RAM are sufficient; what is critical for the disk is
  SEQUENTIAL WRITE LATENCY (WAL fsync) - "50+ sequential IOPS" is the minimum, more than met with
  NVMe. The etcd documentation stresses that disk latency directly affects the stability of leader
  election.
- This repo co-locates etcd with Patroni on the PG nodes - this is valid at the target scale too
  (the etcd load with Patroni is ~10 writes/10s) BUT under two conditions: (a) the etcd data must
  stay on a disk/LV separate from PG I/O, (b) auto-compaction on (this repo: periodic/1h) +
  monitoring (dbSize, the "database space exceeded" alarm).
- OOM protection: etcd `OOMScoreAdjust=-1000` (the repo applies it) - even with 1TB RAM, OOM must
  not be left out of the design.

## 7. HAProxy / PgBouncer NODES

- **HAProxy:** nbthread=8 @ 5000+ connections is comfortable (a capacity of hundreds of thousands
  of L4 CPS on a single core; the official documentation shows the maxconn/backlog settings as the
  basic limit [K6]). This repo: maxconn=threadx2000 (=16000), the bind backlog is clipped to the
  kernel somaxconn (`sysctl_somaxconn`: 16384).
- **PgBouncer** (single thread [K5]): the target of 5,000 clients + 5,000 TPS can push the pooler
  to ~50-80% of a core in a SINGLE process. Scaling path:
  1. `pgbouncer_so_reuseport: true`
  2. 2-4 instances with the `pgbouncer@.service` template (same port, the kernel distributes the
     load) - the official multi-process pattern in the PgBouncer documentation.

  Monitoring threshold: if the pgbouncer process exceeds 70% of a single core, add an instance
  (SHOW STATS/journal CPU).
- **RAM:** ~10KB per connection for pgbouncer + HAProxy session memory; 5,000 connections need
  a few hundred MB in total; a 16-32GB LB node is more than enough.

## 8. SAMPLE BOM (reference configuration for the target load)

**3 x PostgreSQL/Patroni node:**

| Component | Value |
|---|---|
| CPU | 2x16c (32 cores) or 1x32c, 2.5GHz+ |
| RAM | 1TB DDR5 ECC |
| Disk | 2xNVMe PLP (RAID1) OS; 2xNVMe PLP at least 3.2TB (RAID1/10) PGDATA; 2xNVMe PLP at least 500GB (RAID1) WAL; etcd on a separate LV (can be on the OS disk) |
| Network | 2x25GbE (public) + 2x25GbE (cluster, isolated VLAN) - LACP/bond |

**2 x HAProxy/PgBouncer node:**

| Component | Value |
|---|---|
| CPU | 8-16c |
| RAM | 32GB |
| Network | 2x10/25GbE |
| Disk | NVMe OS (sufficient for logs) |

**Verification tools:** `tests/auto-tune-simulasyon.yml` (formulas), `05-db-test.yml`
pgbench scale of at least 1000 + `-C` connection-storm test, `06-health-report.yml` (post-installation
baseline).

## 8b. OS TUNING LAYER - tuned / KSM / log management

Hardware alone is not enough; the RHEL OS layer is also tuned for the target load. In this
repo the os_tune + logging roles automate this.

> **WARNING:** the os_tune role changes the tuned profile and sysctl values (dirty_bytes,
> readahead, force_latency) on a running system, stops the ksm/ksmtuned services and unmerges
> merged pages with `/sys/kernel/mm/ksm/run=2`. Its impact on a running database was not measured.
> Do not run it on a live system without approval.

### a) tuned

It is ACTIVE BY DEFAULT on RHEL 9 and applies the 'virtual-guest' profile on VMs
(swappiness=30, dirty 30% - not suitable for a DB). A real conflict that was found:
the throughput-performance chain applies 'readahead=>4096' and silently overrides at
boot the readahead=0 udev value that pg_tune writes for NVMe. Solution: the os_tune role installs
the 'patroni-postgresql' profile, which is based on RHEL's official 'tuned-profiles-postgresql'
package [K8]:

- `force_latency=1`: deep C-states off; the p99 of commit latency drops (the package profile's
  own measure)
- `dirty_bytes=512MB` / `dirty_background_bytes=64MB`: the package profile uses ABSOLUTE BYTES;
  with 1TB RAM a 15% ratio would be 157GB of dirty page accumulation (checkpoint I/O storm).
  The pg_tune sysctl template uses the same policy (`pg_os_dirty_policy: auto` - bytes with
  at least 32GB RAM, ratio below; the TWO sources write the SAME value).
- THP: 'never' in both the package and the project (aligned; explicit huge_pages +
  MADV_HUGEPAGE) - a deliberate override in the profile.
- readahead: aligned with the project value (NVMe: 0), so the silent override above is closed.

LB nodes: the 'patroni-haproxy' profile (network-throughput + force_latency=1; the [bootloader]
cmdline change of network-latency was deliberately NOT taken - grub is not touched).

Invariant: `/etc/tuned/tuned-main.conf` `reapply_sysctl=1` means that whatever the profile is,
`/etc/sysctl.d` (`90-postgresql.conf`, `80-ha-security.conf`) has the last word; os_tune guarantees
this on every run.

### b) KSM / ksmtuned

Must be OFF on a DB server. KSM only saves RAM on hypervisors hosting many similar VMs; on a DB
node ksmd consumes CPU and the first write to a merged page produces a copy-on-write latency spike;
huge pages are not merged anyway, so the gain is zero and the cost is real. The os_tune role stops and masks the
ksm/ksmtuned services and unmerges the merged pages (`/sys/kernel/mm/ksm/run=2`).

### c) Log management

In 2+ years of uninterrupted operation a disk filling up because of logs must be IMPOSSIBLE (the
logging role):

- journald: `Storage=persistent` (root cause analysis after a reboot/failover) +
  `SystemMaxUse`/`SystemKeepFree` derived from the size of the area (70% of the area and 25% free if
  `/var/log/journal` is on its own LV; 10% and at most 2 GiB - LB: 4 GiB -, 15% free on a shared
  area) + `MaxRetentionSec=28day`, so the ceiling is guaranteed.
- The rate limit is set BY CALCULATION: HAProxy tcplog produces a line PER connection; 5000
  conn/s x 30s window = 150k messages - both the systemd default (10k) and the project's general
  value (50k) would SILENTLY drop logs. On the
  LB nodes burst=200000 (`group_vars/haproxy.yml`).
- HAProxy local0/local1 are written to `/var/log/haproxy/*.log` with a 'stop' rule: without it the whole traffic
  log flows into `/var/log/messages` and the default weekly rotation cannot keep up at the target
  load.
- logrotate: daily + maxsize (500M haproxy / 200M pgbouncer), rotate 14, compress; the
  logrotate.timer state and the syntax of ALL logrotate configs are verified at deploy time
  (a single broken file can stop the whole rotation).

## 9. RECOMMENDED ACCEPTANCE TEST LIST (before go-live)

> **WARNING:** The tests in this list produce load and outages: `pgbench` (heavy CPU/IO/connection
> load), the fsync probe (at least 1GB of synchronous writes), `patronictl switchover` and `kill -9` of the
> leader (write interruption, dropped connections, failover), deliberately filling the WAL disk
> (risk of writes stopping), etcd member loss (risk to the majority), the 24-hour soak test. Their
> impact on the target hardware was not measured. Run them only BEFORE go-live; do not run them on
> a live system without approval.

The target hardware is accepted with the tests below before any application starts running on it:

- fsync probe: unique-block dsync write (at least 1GB) on the WAL fs - MB/s must stay CONSTANT
  between windows (`DBA-HANDBOOK.md` section 21.5)
- pgbench scale of at least 1000, clients=500+ (through pgbouncer) - TPS/latency; write
  scenarios of at least 5 min, STEADY STATE is reported (first 60-80s is warm-up)
- pgbench -C (a new connection in every transaction) - connection storm;
  listen_backlog/somaxconn verification
- Failover drill UNDER load (`patronictl switchover` + `kill -9` of the leader)
- Replica lag-guard drill
- Disk-full drill: deliberately fill the WAL disk, then verify the max_wal fs cap, slot ceiling and
  alert chain
- etcd member loss + return; dbSize observation after compaction
- `tuned-adm active` = patroni-postgresql/patroni-haproxy; KSM off
  (`cat /sys/kernel/mm/ksm/run` prints 0 or 2); readahead at the expected value
  (`cat /sys/block/*/queue/read_ahead_kb`)
- Log resilience: under pgbench load `journalctl --disk-usage` must stay within the ceiling;
  `/var/log/haproxy` rotation must rotate at maxsize; the HAProxy traffic log must NOT flow into
  `/var/log/messages`
- 24-hour soak test, followed by 06-health-report and PCP analysis at 1-minute resolution


## References

Official/documented sources. The key concepts cited were verified in the source text.
Series installed by the project: PostgreSQL 18, etcd 3.7, PgBouncer 1.26, HAProxy 3.4.

- **[K1]** PostgreSQL Wiki - "Number Of Database Connections"
  <https://wiki.postgresql.org/wiki/Number_Of_Database_Connections>
- **[K2]** PostgreSQL Docs - "Server Configuration: Resource Consumption" (shared_buffers
  25% starting recommendation, huge_pages, work_mem)
  <https://www.postgresql.org/docs/current/runtime-config-resource.html>
- **[K3]** PostgreSQL Docs - "Reliability and the Write-Ahead Log" (fsync/write cache
  reliability, warning about corruption on power loss)
  <https://www.postgresql.org/docs/current/wal-reliability.html>
- **[K4]** etcd Docs - "Hardware recommendations" (CPU/RAM/disk latency, network recommendations;
  v3.6 documentation page)
  <https://etcd.io/docs/v3.6/op-guide/hardware/>
- **[K5]** PgBouncer Docs - single-threaded architecture, multi-process pattern with so_reuseport,
  max_prepared_statements, listen_backlog <https://www.pgbouncer.org/config.html>
- **[K6]** HAProxy 3.4 Configuration Manual - maxconn, backlog, timeout semantics, option
  tcpka <https://docs.haproxy.org/3.4/configuration.html>
- **[K7]** Patroni Docs - "Replication Modes" (synchronous/quorum mode)
  <https://patroni.readthedocs.io/en/latest/replication_modes.html>
- **[K8]** RHEL 9 `tuned-profiles-postgresql` 2.27.0-1.el9 - the official PostgreSQL tuned profile
  ("postgresql"). Not a web citation but a PACKAGE ARTEFACT: the RPM was downloaded from the
  repository (`dnf download` + `rpm2cpio`) and the profile content (force_latency=1,
  dirty_bytes in absolute bytes, swappiness=3, THP=never) was verified from the file itself.

**VERIFICATION PRINCIPLE:** a documentation citation alone is not considered sufficient - the
behaviour is tested on the target version ITSELF. The reason for this principle is concrete: a
recommendation based only on a documentation citation (pg_wal_replay_wait) was refuted with a
pg_proc query on PG 18.4 in the running laboratory cluster and corrected to the LSN-poll pattern.
