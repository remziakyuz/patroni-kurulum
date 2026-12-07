# PostgreSQL Memory Management - Comprehensive Technical Guide

**English** | [Türkçe](../tr/POSTGRESQL-MEMORY-GUIDE.md)

**Scope:** Linux memory model | HugePages | shared_buffers | work_mem | Page Cache
 | CommitLimit | Overcommit | VSZ/RSS | Patroni | etcd | HAProxy | PgBouncer | Keepalived

**Version:** v2.6.0 (2026-12-08) | **Support:** destek@akyuz.tech

> **Settings applied by the project** (how the theoretical
> sections of this guide map onto this installation):
>
> | Parameter | Value | Rationale |
> |---|---|---|
> | `vm.swappiness` | **1** | Project rule (see 2.4); tuned profile + `90-postgresql.conf`, the effective value is verified |
> | `vm.min_free_kbytes` | **default** | A reserve is not a latency knob (upstream 795ae7a); not needed on PG nodes |
> | `vm.watermark_scale_factor` | **default (10)** | Observation: `allocstall=0`, `pgscan_kswapd=0` on the Patroni nodes examined (10 days uptime); direct reclaim share of 0.01% on the busiest PG node. Tiered values are ready in the code but DISABLED |
> | **MGLRU** | **off** | kswapd soft lockup family (RH-7113642 / RH-7077348), method KB 7079541 |
> | **PSI** | **on** | KB 5211481 - memory pressure is measured directly via `/proc/pressure` |
> | `vm.overcommit_memory` | **2** (`vm.overcommit_ratio` **90**) | Its single source is the security role (`80-ha-security.conf`); it is not written in `90-postgresql.conf`. Planned together with HugePages/`overcommit_ratio` (see 5) |
>
> Measurement: the **MEM-01/MEM-02/PSI-01** rows of the health report
> (`allocstall`, direct reclaim share, `kswapd_low_wmark_hit_quickly`).

**Audience:** from Linux beginners to expert PostgreSQL DBAs
**Environment:** 3-node Patroni HA laboratory cluster - RHEL 9, PostgreSQL 18
**All examples:** Real outputs taken from the servers of the laboratory cluster

---

> ### IMPORTANT - Measurement snapshot vs. a later installation
>
> The command outputs in this guide are **a real snapshot** taken from a laboratory cluster
> and reflect the configuration at the time it was taken. The mechanisms and formulas
> described have not changed; however, some values differ in a later installation of the same cluster.
> Do not apply the numbers in the sample outputs one-to-one to your own system -
> values verified on the running laboratory cluster after the later installation:
>
> | Value | Guide example (snapshot) | Later laboratory installation |
> |-------|------------------------------|-----------------|
> | RAM (DB node) | 7,681 MB | patroni01/02: 9,684 MB | patroni03: 7,636 MB |
> | shared_buffers | 1,920 MB | 1,909 MB |
> | max_connections | 200 | 250 |
> | work_mem | 4 MB | 8 MB |
> | maintenance_work_mem | 384 MB | 381 MB |
> | effective_cache_size | 5,760 MB | 5,727 MB |
> | wal_buffers | 38 MB | 38 MB (same) |
> | nr_hugepages | 1,104 | 1,392 |
> | huge_pages | try | try |
> | PGDATA / WAL disk | 4.9 G / 4.9 G | 25 G / 15 G |
> | vm.overcommit (mode/ratio) | 2 / 80 | 2 / 90 (the project's current default) |
> | HAProxy | 2.8.14 | **3.4 series** (idle worker RSS ~21-32 MB, measured on 3.4.2) |
> | Patroni / etcd / PgBouncer | - | 4.1.5 / 3.7.1 / 1.25.2 |

---

## Table of Contents

- [1. Architecture Overview](#1-architecture-overview)
- [2. Linux Memory Basics](#2-linux-memory-basics)
- [3. Process Memory Model - VSZ, RSS, PSS](#3-process-memory-model---vsz-rss-pss)
- [4. HugePages](#4-hugepages)
- [5. vm.overcommit_memory and CommitLimit](#5-vmovercommit_memory-and-commitlimit)
- [6. PostgreSQL Memory Architecture](#6-postgresql-memory-architecture)
- [7. shared_buffers Tuning](#7-shared_buffers-tuning)
- [8. work_mem and maintenance_work_mem](#8-work_mem-and-maintenance_work_mem)
- [9. effective_cache_size](#9-effective_cache_size)
- [10. PostgreSQL Monitoring](#10-postgresql-monitoring)
- [11. Patroni Process Monitoring](#11-patroni-process-monitoring)
- [12. etcd Memory Monitoring](#12-etcd-memory-monitoring)
- [13. HAProxy Monitoring](#13-haproxy-monitoring)
- [14. PgBouncer Monitoring](#14-pgbouncer-monitoring)
- [15. Keepalived Monitoring](#15-keepalived-monitoring)
- [16. System-Wide Monitoring](#16-system-wide-monitoring)
- [17. Comprehensive Monitoring Script](#17-comprehensive-monitoring-script)
- [18. Sizing and Capacity Planning](#18-sizing-and-capacity-planning)

---


> **Connection ceiling based on the memory budget.** auto_tune caps `max_connections`
> so that the heavy-load commitment (formula: `(MC+PW)xWMx(1+HMM) + MCx10MB + AVxMWM + 1024MB`)
> does not exceed **90%** of CommitLimit (kernel formula: `(RAM - HugeTLB pool) x overcommit_ratio + swap`):
> about 170 for 8 GB and 250 for 16 GB and above (vars.yml). The LB
> quotas are derived from `max_connections` on the running PostgreSQL; if memory changes after installation, the settings
> are not refreshed on their own (see ADMIN-HANDBOOK.md section 13.0b).

## 1. Architecture Overview

All examples and command outputs in this guide were taken from the laboratory cluster below.

```
┌────────────────────────────────────────────────────────────────┐
│                     Patroni HA Cluster                         │
│                                                                │
│   patroni01 (Leader*)    patroni02 (Replica)  patroni03       │
│   10.10.0.44           10.10.0.45          10.10.0.46   │
│   10.20.0.54 (clust)  10.20.0.55         10.20.0.56  │
│   RAM: 9.7 GB            RAM: 9.7 GB           RAM: 7.6 GB   │
│   PostgreSQL 18          PostgreSQL 18         PostgreSQL 18  │
│   etcd (member)          etcd (member)         etcd (member) │
│                                                                │
│   haproxy01 (MASTER VIP) haproxy02 (BACKUP)                   │
│   10.10.0.41           10.10.0.42                         │
│   VIP: 10.10.0.43                                           │
│   HAProxy 3.4 + PgBouncer 1.26 + Keepalived 2.4               │
│   RAM: 3.6 GB                                                 │
└────────────────────────────────────────────────────────────────┘

* The Leader role moves between nodes on failover/switchover;
  the layout in the diagram is the state on the day of measurement.

Networks:
  public   10.10.0.0/23  → clients + Patroni REST API (8008) + VIP .43
  cluster  10.20.0.0/24 → etcd peer/client + PG replication (isolated)
```

**Disk layout (each patroni node):**

```
vda: OS (RHEL 9, XFS)
vdb: PGDATA, LVM vg_data/lv_pgdata,   mounted at /var/lib/pgsql  (XFS, 25 GB)
vdc: WAL,    LVM vg_pgwall/lv_pgwall, mounted at /var/lib/pgwal  (XFS, 15 GB)
```

**Actual disk usage - patroni01:**

```
# df -h /var/lib/pgsql /var/lib/pgwal
/dev/mapper/vg_data-lv_pgdata     25G  6.1G   19G  25% /var/lib/pgsql
/dev/mapper/vg_pgwall-lv_pgwall   15G  4.4G   11G  30% /var/lib/pgwal
```

---

## 2. Linux Memory Basics

### 2.1 Virtual Memory and the Address Space

**An analogy for beginners:**

Think of a city. Every building is a process. All the street numbers in the city are
*virtual address*es - each building has been given numbers on its own list, "street 1,
street 2...". These numbers are valid inside the building's own world. In reality,
however, all buildings share the same physical plots of land (RAM). The city council
(the operating system) keeps a map (the page table) of which street number corresponds
to which real plot.

**Technical explanation:**

On Linux every process sees its own private *virtual address space*.
On 64-bit x86_64 systems 128 TB is reserved for user space.

A process does not get real RAM allocated for all of this virtual space:

1. The process requests an address range (`mmap()`, `malloc()`)
2. The kernel only creates a *virtual mapping* - it does not allocate real RAM
3. When the process touches that address for the first time, a page fault occurs
4. At that moment the kernel allocates a page of physical RAM (demand paging)

Thanks to this mechanism:
- 200 PostgreSQL backends can run at the same time; all of them show a large VSZ but
  the real physical consumption is much smaller
- Child processes created with `fork()` do not copy the parent's pages immediately (COW)

**Virtual memory map of a PostgreSQL backend:**

```
High addresses
┌──────────────────────┐ 0x7fff...
│   Stack              │ ← local variables, function call frames
├──────────────────────┤
│   (empty space)      │
│   vdso/vvar          │ ← kernel-user shared syscall optimisation
├──────────────────────┤
│   mmap region        │ ← dynamic libraries (.so files)
│   /dev/shm/...       │ ← shared_buffers is mapped here
│   HugePages          │ ← if shared_buffers uses HugePages
├──────────────────────┤
│   Heap               │ ← space allocated with malloc
├──────────────────────┤
│   BSS / Data / Text  │ ← program code (postgres binary ~30 MB)
└──────────────────────┘ 0x400000
Low addresses
```

### 2.2 Physical Page and Page Cache

The basic memory unit of Linux is called a **page**. Its default size is 4 KB.

```bash
# Real output - patroni01
[root@patroni01 ~]# getconf PAGE_SIZE
4096   # 4 KB
```

**Page Cache**: The kernel automatically uses free RAM as a file system
cache. When a block is read from a file, the kernel puts it in the page cache.
When the same block is requested again, it is served from RAM instead of disk.

```bash
# Real output - patroni01
[root@patroni01 ~]# free -m
               total  used   free  shared  buff/cache  available
Mem:            7681  3211    479      31        4306       4469

# buff/cache = 4,306 MB: the space the kernel uses as page cache
# Although this space looks "used", it is reclaimed when an application asks for it
# available = 4,469 MB: the real space usable by applications
```

**Why is there no problem even though `free` is low?**

`free = 479 MB` looks very small. But `available = 4,469 MB` is very large. That is because
the 4 GB page cache can be reclaimed immediately when an application requests memory.

On Linux, free RAM is wasted RAM. The kernel always fills free space with page cache.

### 2.3 Buddy Allocator and Slab Allocator

**Buddy Allocator:**

The kernel manages physical pages with the buddy system. Pages are grouped
in powers of 2: 1, 2, 4, 8, 16, 32, 64, 128, 256, 512, 1024 pages.

```bash
# Real output - patroni01
[root@patroni01 ~]# cat /proc/buddyinfo
Node 0, zone   Normal   1388 1025  415  195   68   10    3    1    2    2    3

# Each number shows the count of free blocks of that size (blocks of 2^index pages)
# Column 0: 1388 free blocks of 1 page (4 KB)
# Column 1: 1025 free blocks of 2 pages (8 KB)
# Column 10: 3 free blocks of 1024 pages (4 MB)
```

This output shows the memory health of the system. If there are numbers in the high
columns, large block allocations are possible (important for HugePages allocation).

**Slab Allocator:**

The kernel uses the slab allocator for its own internal objects (inode, dentry, socket structures).

```bash
[root@patroni01 ~]# grep Slab /proc/meminfo
Slab:     235176 kB   # Kernel slab total ~ 230 MB
```

This 230 MB is the space the kernel uses for PostgreSQL's connection pool, file
descriptors, network sockets and so on. With many connections this value grows.

### 2.4 Swap and the OOM Killer

**If the server has swap, with the rule `vm.swappiness = 1` it is almost never used.** The project
neither creates nor removes swap; it takes into account whatever the server has. The example
below is from a 16 GB laboratory node with 4 GB of swap (the 7.6 GB snapshot from which the other
sample outputs of this guide were taken has no swap - see 5.2):

```bash
# Laboratory measurement (patroni01, 16 GB memory, 4 GB swap):
[root@patroni01 ~]# grep -E 'SwapTotal|CommitLimit|Hugetlb' /proc/meminfo
SwapTotal:       4194300 kB
CommitLimit:    15000488 kB    # = (16444892 - 4438016 HugeTLB) x 0.90 + 4194300 swap
Hugetlb:         4438016 kB
```

> Under overcommit=2 swap **is added to CommitLimit**; the connection ceiling calculation (see the note
> at the beginning of the document) takes this into account.

On database servers swap is usually kept off. Swap usage leads to serious
performance regression: disk I/O latency is 1000+ times slower than RAM access.

**OOM (Out-of-Memory) Killer:**

When system memory is completely exhausted, the kernel brings in the OOM Killer. The OOM Killer
assigns an "oom_score" to every process and kills the process with the highest score.

```bash
# Real output - patroni01
[root@patroni01 ~]# for svc in patroni etcd postgres; do
  PID=$(pgrep -o -x $svc 2>/dev/null)
  [ -n "$PID" ] && echo "$svc (PID=$PID): oom_score=$(cat /proc/$PID/oom_score) \
    adj=$(cat /proc/$PID/oom_score_adj)"
done

patroni (PID=1257):  oom_score=0  adj=-1000
etcd    (PID=1023):  oom_score=0  adj=-1000
postgres (PID=2158): oom_score=0  adj=-1000

# adj=-1000: These processes are NEVER killed by the OOM Killer
# This protection is critically important for Patroni, etcd and PostgreSQL
```

The value `oom_score_adj=-1000` is set automatically by the Patroni playbook.

---

## 3. Process Memory Model - VSZ, RSS, PSS

### 3.1 Analysing ps --forest Output

```bash
# Real output - patroni01
[root@patroni01 ~]# ps --forest -C postgres -o ppid,pid,vsz,rss,etime,cmd

 PPID   PID    VSZ    RSS   ELAPSED  CMD
    1  2158 2162456  17952  03:15:23  /usr/pgsql-18/bin/postgres -D /var/lib/pgsql/18/data
 2158  2159   69348   7188  03:15:23   \_ postgres: logger
 2158  2160 2166628  12728  03:15:23   \_ postgres: checkpointer
 2158  2161 2163480   7540  03:15:23   \_ postgres: background writer
 2158  2162 2163480   7540  03:15:23   \_ postgres: walwriter
 2158  2163 2164852  12796  03:15:23   \_ postgres: walsender patroni02
 2158  2164 2164852  12868  03:15:23   \_ postgres: walsender patroni03
 2158  8421 2166256  17088  00:42:11   \_ postgres: postgres pgbench_test idle
```

**Column descriptions:**

| Column | Description | Unit |
|-------|----------|-------|
| PPID | Parent Process ID - whose child it is | number |
| PID | Process ID | number |
| VSZ | Virtual Size - total virtual address space | KB |
| RSS | Resident Set Size - pages currently in physical RAM | KB |
| ELAPSED | Run time | HH:MM:ss |
| CMD | Command and arguments; child processes are shown with `\_ ` | text |

**Role of each PostgreSQL process:**

| Process | Task |
|-------|--------|
| `postgres -D ...` | Postmaster - parent of all processes, connection listener |
| `logger` | Writes asynchronously to the PostgreSQL log file |
| `checkpointer` | Writes dirty buffers to disk during a checkpoint |
| `background writer` | Cleans dirty buffers in the background between checkpoints |
| `walwriter` | Writes the WAL buffers to the WAL file |
| `walsender` | One per replica - sends the WAL stream to the replica |
| `postgres: user db state` | Backend - handles a client connection |

### VSZ - Virtual Size

VSZ is the size of the total *virtual address space* a process owns (in KB).
It includes:

- Program code (postgres binary ~30 MB)
- Dynamic libraries (libc, libpq, libssl, libxml2 etc.)
- Heap (space allocated with malloc)
- Stack (for each thread)
- **Shared memory (shared_buffers)** - all backends map the same segment
- HugePages mappings

**Why is the VSZ of all backends ~2.16 GB?**

```
VSZ ~ shared_buffers + postgres_binary + libraries + heap/stack
    ~ 1,920 MB (shared_buffers) + ~240 MB (other) ~ 2.16 GB

shared_buffers = 245,760 x 8 kB = 1,966,080 kB ~ 1.88 GB
Each backend maps this shared memory segment into its own address space (mmap).
Physically there is a single copy; only the page table entries are duplicated.
```

**IMPORTANT:** Although it looks as if 7 backends x 2.16 GB = ~15 GB of virtual space is used,
in reality that much RAM is not being used. That is because shared_buffers exists in
physical RAM only **once**.

**Why is the VSZ of the logger process only 69 MB?**

```bash
# logger (PID 2159): VSZ = 69,348 KB = 68 MB
# Why is it so much smaller than the others?

# logger does not map shared_buffers!
# Its only task is to write to the log file.
# Without the shared_buffers mapping the VSZ is only:
#   postgres binary: ~30 MB
#   libraries:       ~30 MB
#   heap/stack:       ~8 MB
#   -------------------------
#   Total:           ~68 MB
```

### RSS - Resident Set Size

RSS is the total of the process's pages that are actually in physical RAM right now (KB).
It includes:

- The process's private anonymous pages (stack, heap)
- Mapped library pages (those currently in memory)
- **Shared memory pages** - even when shared by several processes they are **counted separately in the RSS of each one**

**The misleading side of RSS:**

```bash
# If we add up the RSS of the 7 backends:
# 17952 + 7188 + 12728 + 7540 + 7540 + 12796 + 12868 + 17088 = 97,700 KB ~ 95 MB

# But this is NOT the real RAM consumption!
# shared_buffers (1.88 GB) is counted in the RSS of each one but
# physically exists only once.

# Real total consumption ~ shared_buffers + private memory of each backend
#                        ~ 1,920 MB + 7 x 5 MB = ~1,955 MB
```

### PSS - Proportional Set Size

PSS is the more realistic version of RSS. It divides shared pages by the number of processes
sharing them and assigns them to each process proportionally.

```
Example: a 2 MB libc library is shared by 10 processes.
  To each process's RSS: +2 MB (full)
  To each process's PSS: +0.2 MB (1/10 share)
```

### 3.2 /proc/PID/smaps_rollup

> **WARNING - `/proc/<pid>/smaps` and `smaps_rollup` are NOT READ on a RUNNING cluster node (project
> rule).** The read holds the process's `mmap_lock` until it has walked all of the memory
> mappings. In a large-memory process (the postmaster and backends map a large shared_buffers) page
> faults and `mmap`/`brk` in that process wait for that whole time: with bulk reads by
> `sos report --all-logs`, systems experienced **slowness and momentary freezes**. The outputs in this
> section are laboratory measurements; repeat them only on a **test server**. In production, for HugePage
> verification use `grep -E 'HugePages_(Total|Free|Rsvd)' /proc/meminfo` and `SHOW huge_pages_status;`;
> for per-process memory `ps -o rss` (lock-free) is sufficient.

`smaps_rollup` is a summary dump of all memory mappings of a process:

```bash
# Real output - patroni01, PostgreSQL postmaster (PID 2158)
[root@patroni01 ~]# cat /proc/2158/smaps_rollup

Rss:               17952 kB   # Total physical memory (including shared)
Pss:               15000 kB   # Proportional - shared/number_of_sharers
Pss_Anon:           3840 kB   # Private anonymous pages (heap, stack)
Pss_File:           2000 kB   # File-backed pages (libraries)
Pss_Shmem:          9000 kB   # Shared memory share
Shared_Clean:       5000 kB   # Shared, unmodified (libraries)
Shared_Dirty:          0 kB   # Shared, modified
Private_Clean:       100 kB   # Private, unmodified
Private_Dirty:      3840 kB   # Private, modified (most expensive - swap candidate)
Shared_Hugetlb:   104448 kB   # HugePage - shared shared_buffers
Private_Hugetlb:    6144 kB   # HugePage - specific to this backend
```

**Shared_Hugetlb = 104,448 kB = 102 MB:** The postmaster's mapping on HugePages.
This area is shared with all backends. Leaving the shared area out, the real "private" consumption of this backend is only
~3.8 MB (Private_Dirty) + ~6 MB (Private_Hugetlb) = ~10 MB.

**For an idle backend (PID 8421)** - via `/proc/<pid>/status` (does not read smaps and does not walk
the memory mappings; this is the cheap way to get a per-process RSS breakdown, it gives no PSS):

```bash
[root@patroni01 ~]# grep -E "^(VmPeak|VmHWM|VmRSS|RssAnon|RssFile|RssShmem|VmData)" /proc/8421/status
VmPeak:          2166256 kB   # Peak VSZ
VmHWM:             17112 kB   # Peak RSS
VmRSS:             17088 kB   # Current RSS - appears to be 17 MB
RssAnon:            3840 kB   # Private anonymous pages - the real consumption
RssFile:           13216 kB   # Library pages (shared)
RssShmem:             32 kB   # Shared memory
VmData:             3812 kB   # Heap size
```

**Real conclusion:** The real "private" memory cost of each idle backend is only ~4 MB.
The rest is shared and costs nothing.

### 3.3 Copy-on-Write (COW) - How Fork Works

**Analogy:** In an office 200 employees are reading the same document. All of them can read
the same original document. When someone wants to make a change, they make their own copy. As long
as there is no change, there is no copying.

PostgreSQL works exactly like this:

```
1. The postmaster starts, creates shared_buffers, loads the libraries
2. When a client connects, fork() is called and a new backend process is created
3. At the moment of fork() NO page is copied; both processes map the same
   physical pages
4. If the backend WRITES to a page, the kernel copies the page at that moment (COW)
5. The write goes to the new copy; the original page stays unchanged in the other processes

Result: starting 200 backends does NOT CONSUME 200 x postmaster_RSS of RAM
The extra cost of each backend is usually only 3-5 MB of private pages
```

---

## 4. HugePages

### 4.1 Why Are HugePages Needed?

**Analogy:** Imagine a large library. Let every book be a page.
The librarian (the CPU) has a catalogue (the TLB) that knows where the books are. The catalogue is
small - it can hold only 1000 entries. If the books are small (4 KB), the catalogue fills up
with 1000 books. If the books were large (2 MB), the same catalogue could describe far more
data.

**Technical explanation:**

The CPU uses the TLB (Translation Lookaside Buffer) to speed up virtual to physical address
translation. The TLB is the hardware cache of the page table.

```
Default page size: 4 KB
HugePage size:     2 MB (x86_64)

For 1 GB of shared_buffers:
  With 4 KB pages:    262,144 TLB entries are needed
  With 2 MB HugePage: 512 TLB entries are enough
```

**Cost of a TLB miss:** Every miss requires a "page walk" in the page table (4 memory
accesses). On systems with hundreds of GB of shared_buffers, TLB thrashing causes a serious
performance loss. HugePages solve this problem directly.

**Additional benefit for PostgreSQL:** When HugePages are used, the physical memory allocated
for shared_buffers **cannot be swapped** and **cannot be forcibly taken by the OOM Killer**.

### 4.2 Static HugePages (nr_hugepages)

Huge pages reserved in advance at system startup:

```bash
# Real output - patroni01
[root@patroni01 ~]# grep -E "HugePages|Hugepagesize" /proc/meminfo
HugePages_Total:    1104   # Total number of HugePages reserved
HugePages_Free:      472   # Unused (waiting idle)
HugePages_Rsvd:      390   # Reserved by PostgreSQL
HugePages_Surp:        0   # Surplus (extra for overcommit)
Hugepagesize:       2048 kB

[root@patroni01 ~]# sysctl vm.nr_hugepages
vm.nr_hugepages = 1104

# Total HugePage memory: 1104 x 2 MB = 2,208 MB ~ 2.16 GB
```

**HugePages life cycle:**

```
1. The system boots and nr_hugepages=1104 is reserved
   (HugePages_Total=1104, HugePages_Free=1104)

2. PostgreSQL starts and calls shmget(IPC_HUGETLB)
   (HugePages_Rsvd rises - committed, no physical access yet)

3. PostgreSQL accesses shared_buffers for the first time
   (HugePages_Free falls - actual physical use begins)

4. Current state (patroni01):
   HugePages_Total = 1104
   HugePages_Free  =  472  (not accessed yet, idle)
   HugePages_Rsvd  =  390  (PostgreSQL reservation)
   Effectively used = 1104 - 472 = 632 pages x 2 MB = 1,264 MB
```

**How many HugePages are needed?**

```bash
# Formula:
# nr_hugepages = ceil(shared_buffers_MB / 2) + 15% buffer

# Values on the example system:
# shared_buffers = 1,920 MB
# required = ceil(1920 / 2) = 960
# buffer   = ceil(960 x 0.15) = 144
# total    = 960 + 144 = 1104 (exactly the value used on the example system)
```

**Persistent configuration:**

> **WARNING:** `sysctl -p /etc/sysctl.d/91-postgresql-hugepages.conf` and
> `echo N > /proc/sys/vm/nr_hugepages` - grow the HugePage pool on a running system: the kernel
> has to find contiguous physical memory and every page reserved lowers CommitLimit
> (see 5.3). The latency impact on a running PostgreSQL is unknown/not measured. Do not run on a
> live system without approval; try it on a test server first.

In this installation the `pg_tune` role calculates the value automatically and writes it to a
**separate file** (so that it does not clash with the `90-postgresql.conf` template):

```bash
# Managed by Ansible - do not edit by hand:
# /etc/sysctl.d/91-postgresql-hugepages.conf
vm.nr_hugepages = 1104
vm.nr_overcommit_hugepages = 110   # 10% of the target - headroom for dynamic growth

# Equivalent on a manually managed system:
# in /etc/sysctl.d/99-patroni.conf: vm.nr_hugepages = 1104
#   (+ vm.hugetlb_shm_group = 26  # GID of postgres, id -g postgres)

# To apply:
sysctl -p /etc/sysctl.d/91-postgresql-hugepages.conf

# Immediate verification:
grep HugePages /proc/meminfo
```

**Increasing HugePages without rebooting the system:**

```bash
# First: are there enough large blocks in the buddy allocator?
cat /proc/buddyinfo
# If there are numbers in the last columns, large blocks are available

# Increase:
echo 1200 > /proc/sys/vm/nr_hugepages
# If it cannot reach the target count (not enough contiguous memory), it shows the current count
grep HugePages_Total /proc/meminfo
```

### 4.3 THP - Transparent HugePages

The kernel automatically merging small pages into huge pages:

```bash
# Real output - patroni01
[root@patroni01 ~]# cat /sys/kernel/mm/transparent_hugepage/enabled
always madvise [never]
# [never] mode is active (project default: never)
```

**THP mode comparison:**

| Mode | Behaviour | For PostgreSQL |
|-----|----------|-----------------|
| `always` | Try THP for every anonymous mapping | Not recommended - bloat, increased latency |
| `madvise` | Only applications that request madvise(MADV_HUGEPAGE) | PG does not call madvise - no practical benefit |
| `[never]` | THP completely off | RECOMMENDED - project default (explicit HugeTLB is not affected) |

**Difference between THP and static HugePages:**

```
Static HugePages (nr_hugepages):
  - Reserved at kernel boot, guaranteed physical blocks
  - PostgreSQL's shared_buffers is mapped onto these pages
  - EXCLUDED from the CommitLimit calculation (critical!)
  - Cannot be swapped, protected from OOM

THP:
  - Tries to merge small pages at runtime
  - No guarantee - used if available
  - INCLUDED in the CommitLimit calculation (like normal memory)
  - Can be swapped
```

**Real system - no THP usage:**

```bash
[root@patroni01 ~]# grep AnonHugePages /proc/meminfo
AnonHugePages:         0 kB
# Zero - no process uses THP
# shared_buffers is entirely on static HugePages
```

### 4.4 PostgreSQL and HugePages Integration

```ini
# postgresql.conf
huge_pages = try    # options: 'on', 'off', 'try'
```

| Value | Behaviour |
|-------|----------|
| `off` | HugePages are never used - runs on small pages |
| `try` | Uses them when available, otherwise falls back to normal pages |
| `on` | HugePages mandatory; without them PostgreSQL does not start |

**Recommendation for production: `huge_pages = on`**

If there are no HugePages, PostgreSQL failing to start is better than it silently running slowly.
A failure to start raises an alarm and the problem is fixed immediately.

**Verifying HugePage usage:**

In production (does not scan the process address space, does not take `mmap_lock`; the load effect was not measured separately):

```bash
grep -E 'HugePages_(Total|Free|Rsvd)' /proc/meminfo
su - postgres -c "psql -XtAc 'SHOW huge_pages_status'"     # on = HugePages in use
```

Only on a TEST server (smaps - see the warning in 3.2, `mmap_lock`):

> **WARNING:** `cat /proc/<pid>/smaps_rollup` - holds the process's `mmap_lock` for the duration of the
> read; on postmaster/backends mapping a large shared_buffers it has caused slowness and momentary
> freezes. Do not run on a live system without approval; try it only on a test server. In production
> use the `/proc/meminfo` and `SHOW huge_pages_status` path above.

```bash
[root@patroni01 ~]# cat /proc/$(pgrep -x postgres | head -1)/smaps_rollup | grep -i hugetlb
Shared_Hugetlb:   104448 kB   # 102 MB - shared HugePage mapping
Private_Hugetlb:    6144 kB   # 6 MB - HugePage private to this process

# Total HugePage usage for this backend: 110,592 kB = 108 MB
# System-wide HugePage consumption: (1104 - 472) x 2 MB = 1,264 MB
```

---

## 5. vm.overcommit_memory and CommitLimit

### 5.1 Overcommit Modes

**Analogy:** Think of a bank.

- **Mode 0** (Heuristic): The bank grants credit based on its own assessment. It may also
  promise money it does not have in the vault, but it rejects requests it considers "too large".
- **Mode 1** (Always): The bank never refuses. Even when there is no money the logic is
  "we will sort it out later". When it cannot pay, it goes bankrupt (OOM Killer).
- **Mode 2** (Strict): The bank sets a certain proportion of the money in its vault as the
  limit. Applications exceeding the limit are rejected immediately. It never promises money it cannot pay.

```bash
# Real output - patroni01
[root@patroni01 ~]# sysctl vm.overcommit_memory vm.overcommit_ratio
vm.overcommit_memory = 2    # Strict mode - the safest for a database
vm.overcommit_ratio  = 80   # 80% of RAM is the usable commit pool

# Same setting on haproxy01
[root@haproxy01 ~]# sysctl vm.overcommit_memory vm.overcommit_ratio
vm.overcommit_memory = 2
vm.overcommit_ratio  = 80
```

> **Note:** This sample output was taken with `vm.overcommit_ratio = 80`. The project default is
> **90**: because the HugeTLB pool is subtracted from CommitLimit in full (see 5.3), a value of 80
> narrows the usable commit space on PostgreSQL nodes far more than expected.

**Technical detail of the modes:**

```
Mode 0 (Heuristic Overcommit):
  - The kernel evaluates large requests, usually approves small ones
  - Non-deterministic behaviour - not recommended for production DB servers

Mode 1 (Always Overcommit):
  - Every malloc() succeeds - ENOMEM is never returned
  - When memory runs out the OOM Killer steps in
  - Unpredictable kills - dangerous for critical systems

Mode 2 (Strict / No Overcommit) - USED ON THIS SYSTEM:
  - CommitLimit is calculated (see 5.2)
  - Total commit (Committed_AS) cannot exceed this limit
  - If the limit is exceeded malloc() returns ENOMEM; the OOM Killer does NOT step in
  - The application gets a graceful error (not a crash)
  - The recommended mode for PostgreSQL and databases
```

### 5.2 CommitLimit Formula and Real Calculation

**Formula (vm.overcommit_memory = 2):**

```
CommitLimit = SwapTotal
            + (MemTotal - HugePages_Total x Hugepagesize) x overcommit_ratio / 100
```

**Real calculation - patroni01** (the 7.6 GB example node without swap, measured with
`overcommit_ratio = 80`; for the 16 GB example with swap see 2.4):

```bash
[root@patroni01 ~]# grep -E "MemTotal|SwapTotal|CommitLimit|Committed_AS" /proc/meminfo
MemTotal:        7865856 kB   # 7,681 MB
SwapTotal:             0 kB   # No swap
CommitLimit:     4483888 kB   # The limit calculated by the kernel
Committed_AS:    1028300 kB   # Current commit (total malloc'ed)
```

**Manual verification:**

```
MemTotal              = 7,865,856 kB
HugePages_Total       = 1,104 pages x 2,048 kB = 2,260,992 kB
Non-HugePage RAM      = 7,865,856 - 2,260,992  = 5,604,864 kB
overcommit_ratio      = 80%
SwapTotal             = 0

CommitLimit = 0 + 5,604,864 x 80 / 100
           = 4,483,891 kB
           ~ 4,484 MB

Shown by the kernel: 4,483,888 kB (matches; the 3 KB difference is rounding)

Usage ratio = Committed_AS / CommitLimit
            = 1,028,300 / 4,483,888 = 22.9%  - Very comfortable
```

**Threshold check script:**

```bash
[root@patroni01 ~]# awk '
  /CommitLimit/  { lim=$2 }
  /Committed_AS/ { used=$2 }
  END {
    pct = used * 100 / lim
    status = (pct>90) ? "CRITICAL" : (pct>70) ? "WARNING" : "OK"
    printf "CommitLimit  : %d MB\n", lim/1024
    printf "Committed_AS : %d MB (%.1f%%) [%s]\n", used/1024, pct, status
  }
' /proc/meminfo

CommitLimit  : 4378 MB
Committed_AS : 1004 MB (22.9%) [OK]
```

### 5.3 Relationship Between HugePages and CommitLimit

This relationship is a critical concept and is often misunderstood:

```
Static HugePages: EXCLUDED from the CommitLimit calculation
THP:              INCLUDED in the CommitLimit calculation (like normal memory)
```

**Why are HugePages subtracted from CommitLimit?**

Static HugePages are reserved in advance from physical RAM at system startup. These pages
already count as "physically allocated" - no additional commit can be made on top of them.
When PostgreSQL requests these pages with `shmget(IPC_HUGETLB)`, it does not take a share
of the commit pool; the pages are already there.

**Practical consequence - if you increase HugePages, CommitLimit falls:**

```
Scenario: using 960 HugePages for shared_buffers

CommitLimit without HugePages:
  = (7,865,856) x 80 / 100 = 6,292,684 kB = 6,145 MB

CommitLimit with 1104 HugePages:
  = (7,865,856 - 1,104 x 2,048) x 80 / 100 = 4,483,888 kB = 4,378 MB

Difference: 6,145 - 4,378 = 1,767 MB "CommitLimit fell"

This 1,767 MB is in fact being used by HugePages.
CommitLimit is only checked for new commits.
Because HugePages are already allocated, they are independent of the commit pool.
```

---

## 6. PostgreSQL Memory Architecture

### 6.1 Shared Memory (shared_buffers)

**Analogy:** The shared whiteboard in the office. Everyone (every backend) can see and change it.
If someone writes something, everyone in the office sees it immediately. The board is in memory; the
real files are in the archive (on disk). When the board changes, the real file has to be updated (checkpoint).

**Technical explanation:**

Shared_buffers is PostgreSQL's main memory cache, shared among all backends.
It keeps disk blocks (8 KB by default) in RAM.

```
                 ┌──────────────────────────────────┐
                 │         shared_buffers            │
                 │    (shared by all backends)       │
                 │                                  │
                 │  [block1][block2][block3]...     │
                 │  pgbench_accounts pages          │
                 │  index pages                     │
                 │  system catalog pages            │
                 └──────────────────────────────────┘
                          ↕ IPC shared memory
  Backend1    Backend2    Backend3   ...   Backend200
  (query)     (insert)    (idle)
```

**Real value - patroni01:**

```sql
-- on patroni01
SELECT name, setting,
       setting::bigint * 8 / 1024 AS mb
FROM pg_settings WHERE name = 'shared_buffers';

     name       | setting |  mb
----------------+---------+------
 shared_buffers | 245760  | 1920
```

`shared_buffers = 245,760 x 8 kB = 1,966,080 kB = 1,920 MB = 1.875 GB`

This is approximately **25%** of RAM (7,681 MB) - in line with the standard recommendations.

**Buffer management - the Clock Sweep algorithm:**

When shared_buffers fills up, old buffers have to be cleared out.
PostgreSQL uses the "Clock Sweep" algorithm:

```
Every buffer has a usage counter (usage_count): between 0 and 5

When the buffer is accessed:      usage_count++ (max 5)
When Clock Sweep visits it:       usage_count--
A buffer with usage_count = 0:    can be evicted (overwritten)

Analogy: Like a revolving door. On every turn everyone loses one ticket.
         The person (buffer) who runs out of tickets is put out of the door (evict).
```

**A small practical example:** the pgbench_branches and pgbench_tellers tables are small and
constantly accessed; usage_count always stays at 5 (100% cache hit). pgbench_accounts is
large (5 million rows) and is partly evicted (80.8% cache hit).

### 6.2 Per-Process Memory (work_mem, maintenance_work_mem)

**work_mem:**

Memory **private to each backend**, used for operations such as sorting (ORDER BY), hash join
and GROUP BY. Unlike shared_buffers it is not shared.

```bash
# Real value - patroni01
SELECT setting/1024.0 AS mb FROM pg_settings WHERE name = 'work_mem';
-- 4096 / 1024 = 4 MB per operation
```

**Critical warning:** This value is not per query, but per *operation*.

```
In a complex query:
  3 sort operations:  3 x 4 MB = 12 MB
  2 hash joins:       2 x 4 MB = 8 MB
  Total for this query: 20 MB

If 200 connections run these queries at the same time:
  Theoretical max = 200 x 20 MB = 4,000 MB
```

**Effect of work_mem in EXPLAIN output - real example:**

> **WARNING:** `EXPLAIN (ANALYZE, BUFFERS)` - actually executes the query; the example below
> does a parallel full scan of a 5-million-row table (1.27 GB read, CPU and IO load). Its impact
> under production load is unknown/not measured. Do not run on a live system without approval.

```sql
-- on patroni01, pgbench_test database
EXPLAIN (ANALYZE, BUFFERS)
SELECT * FROM pgbench_accounts ORDER BY bid LIMIT 100;
```

```
-- Real output
Limit (cost=370124..370135 rows=100 width=97)
      (actual time=1001.642..1002.715 rows=100)
  Buffers: shared hit=113195 read=52698
  I/O Timings: shared read=3.974
  ->  Gather Merge ...
        Workers Planned: 2
        Workers Launched: 1
        ->  Sort ...
              Sort Key: bid
              Sort Method: top-N heapsort  Memory: 38kB  (FIT in work_mem)
              Buffers: shared hit=113195 read=52698
              ->  Parallel Seq Scan on pgbench_accounts
                    Buffers: shared hit=113158 read=52698
Planning Time: 0.186 ms
Execution Time: 1002.785 ms

Analysis:
  hit=113,195 blocks x 8 KB = 883 MB from shared_buffers
  read=52,698 blocks x 8 KB = 411 MB from disk/OS cache
  Total scanned: 1.27 GB (5 million rows of pgbench_accounts)
  Sort Method: top-N heapsort, Memory: 38kB, so it stayed within work_mem
```

If **Sort Method: external merge Disk: XMB** appears, work_mem is not enough.

**A simple index query - high cache hit:**

```sql
EXPLAIN (ANALYZE, BUFFERS)
SELECT * FROM pgbench_accounts WHERE aid = 12345;
```

```
-- Real output
Index Scan using pgbench_accounts_pkey on pgbench_accounts
  (cost=0.43..2.45 rows=1 width=97)
  (actual time=0.036..0.036 rows=1)
  Index Cond: (aid = 12345)
  Buffers: shared hit=3 read=1
  I/O Timings: shared read=0.012
Planning Time: 0.171 ms
Execution Time: 0.064 ms

Analysis:
  hit=3: index pages came from shared_buffers (fast)
  read=1: data page read from disk (0.012 ms; this fast means it was in the OS cache)
  Total query time: 0.064 ms - excellent
```

**maintenance_work_mem:**

```bash
# Real value
SELECT setting/1024 || ' MB' FROM pg_settings WHERE name = 'maintenance_work_mem';
-- 384 MB
```

Uses: VACUUM, CREATE INDEX, ALTER TABLE, pg_dump.
It does not run concurrently (usually a single autovacuum worker), so a large value is safe.

### 6.3 Double Buffering - Overlap with the OS Page Cache

**The problem:**

When PostgreSQL reads data from disk it goes through two stages:
1. From disk to the OS Page Cache (kernel buffer memory)
2. From the OS Page Cache to shared_buffers

The same 8 KB block is present **in RAM twice**. This is called "double buffering".

```
Disk ──read──► OS Page Cache ──copy──► shared_buffers ──serve──► Backend
               (4.3 GB)                  (1.88 GB)

Total memory: 4.3 + 1.88 = ~6 GB
Actually needed: only 1.88 GB (keeping it in one place would be enough)
```

**Although this looks like waste, it is not easy to remove:** PostgreSQL can do O_DIRECT-like
writes for WAL, but for data blocks using the OS page cache as a "second-tier cache"
increases safety. In addition, the OS page cache is ready immediately when PostgreSQL
restarts - it provides a warm startup.

**Informing the planner with effective_cache_size:** See Section 9.

### 6.4 WAL Buffers and WAL Writing

WAL (Write-Ahead Log) buffers temporarily hold WAL data that has not yet been written to disk:

```bash
# Real value
SELECT setting * 8 / 1024 || ' MB' FROM pg_settings WHERE name = 'wal_buffers';
-- 4864 x 8 / 1024 = 38 MB
```

**WAL write path:**

```
Backend performs INSERT/UPDATE
    ↓
WAL record → written to the WAL buffer (in RAM, 38 MB)
    ↓
At COMMIT → WAL buffer → WAL file (/var/lib/pgwal/...)
    ↓           (fsync or fdatasync)
Checkpoint → dirty data buffer → PGDATA (/var/lib/pgsql/...)
```

**WAL streaming to the replica:**

```
Leader patroni01          Replica patroni02/03
┌─────────────┐           ┌─────────────────┐
│ WAL buffer  │──stream──►│ WAL receiver    │
│ WAL file    │           │ recovery_apply  │
└─────────────┘           └─────────────────┘
  10.20.0.54             10.20.0.55/.56
  (cluster network, isolated)
```

### 6.5 Checkpoint and Background Writer

**Checkpoint:** The operation of writing the dirty buffers in shared_buffers to disk.

```
Checkpoint triggers:
  1. After checkpoint_timeout = 5min (scheduled)
  2. If max_wal_size is exceeded (WAL size)
  3. If an explicit CHECKPOINT command is issued
```

**Background writer:** Cleans dirty buffers in the background between checkpoints.
It produces fewer I/O spikes than a checkpoint.

---

## 7. shared_buffers Tuning

### 7.1 Sizing Formulas

**Rule 1: 25% of RAM (simple, widely used)**

```
shared_buffers = RAM x 0.25

Patroni01: 7,681 MB x 0.25 = 1,920 MB (the same as the real value on the example system)
```

**Rule 2: "Working set" - advanced**

```
If the active data set is smaller than RAM:
  shared_buffers = active_data_set x 1.1

If the active data set is larger than RAM:
  shared_buffers = between RAM x 0.25 and 0.40

On the example system pgbench_test = 1,533 MB
  RAM = 7,681 MB, so the data set fits in RAM
  shared_buffers = 1,533 x 1.1 = 1,686 MB, consistent with 1,920 MB
```

**Rule 3: HugePages constraint**

```
shared_buffers can be at most nr_hugepages x hugepage_size

Limit on the example system: 1,104 x 2 MB = 2,208 MB
Current shared_buffers: 1,920 MB, below the limit (2,208 MB); OK
```

### 7.2 Relationship Between HugePages and shared_buffers

> **WARNING:** `sysctl -p /etc/sysctl.d/91-postgresql-hugepages.conf` - changes the HugePage
> pool and CommitLimit on a running system (see 4.2, 5.3); latency impact unknown/not measured.
> `patronictl -c /etc/patroni/patroni.yml restart pg-cluster --pending --force` - restarts
> PostgreSQL: connections are dropped and there is a service interruption (`--force` does not ask
> for confirmation). Do not run on a live system without approval.

```bash
# postgresql.conf
shared_buffers = 1920MB
huge_pages = on   # on instead of try - in production

# IN THIS CLUSTER the file is managed by Ansible:
#   /etc/sysctl.d/91-postgresql-hugepages.conf
# (on a generic manually managed system e.g. 99-patroni.conf can be used)
vm.nr_hugepages = 1104   # ceil(1920/2) x 1.15 = 1104
vm.hugetlb_shm_group = 26   # id -g postgres

# To apply (in this cluster):
sysctl -p /etc/sysctl.d/91-postgresql-hugepages.conf
# PostgreSQL is managed by Patroni - if a restart is needed:
#   patronictl -c /etc/patroni/patroni.yml restart pg-cluster --pending --force
```

**Verification:**

```bash
grep -E "HugePages|Committed_AS" /proc/meminfo
# HugePages_Free should fall, Rsvd should rise
```

### 7.3 Real System Configuration (snapshot)

For the values of the later installation see the comparison table at the beginning of the document.

```sql
-- real values on patroni01 (snapshot)
SELECT name,
  CASE unit
    WHEN '8kB' THEN (setting::bigint * 8 / 1024)::text || ' MB'
    WHEN 'kB'  THEN (setting::bigint / 1024)::text || ' MB'
    ELSE setting || COALESCE(' ' || unit, '')
  END AS human_value
FROM pg_settings
WHERE name IN (
  'shared_buffers', 'work_mem', 'maintenance_work_mem',
  'effective_cache_size', 'wal_buffers', 'max_connections', 'huge_pages'
)
ORDER BY name;
```

```
     name              |  human_value
-----------------------+--------------
 effective_cache_size  | 5760 MB
 huge_pages            | try
 maintenance_work_mem  | 384 MB
 max_connections       | 200
 shared_buffers        | 1920 MB
 wal_buffers           | 38 MB
 work_mem              | 4 MB
```

**Recommended changes for production:**

```ini
# huge_pages = on instead of try (do not start without HugePages, raise an alarm)
# wal_buffers = 64 MB instead of 38 MB (shared_buffers/32 = 60 MB, can be raised a little)
# work_mem = 8-16 MB instead of 4 MB, depending on the query profile
```

---

## 8. work_mem and maintenance_work_mem

### work_mem Sizing

**Formula:**

```
Safe work_mem = (RAM - shared_buffers) / (max_connections x average_concurrent_op_count)

Patroni01:
  = (7,681 - 1,920) / (200 x 3)
  = 5,761 / 600
  = 9.6 MB ~ 8 MB (round down - safer)

Current value: 4 MB (conservative, safe)
```

**Temporary file warning - real data:**

```sql
-- on patroni01
SELECT datname, temp_files, pg_size_pretty(temp_bytes) AS temp_size
FROM pg_stat_database
WHERE temp_files > 0;
```

```
-- Real output
 datname      | temp_files | temp_size
--------------+------------+-----------
 pgbench_test |          4 | 191 MB

-- 191 MB of temporary files left over from the pgbench stress test
-- With work_mem = 4 MB some sort operations did not fit in memory
-- If this is seen often in production, work_mem should be increased
```

**Temporary file monitoring script:**

```bash
watch -n 10 'su - postgres -c "psql -XtAc \"
  SELECT datname,
         temp_files,
         pg_size_pretty(temp_bytes) AS temp_size,
         CASE WHEN temp_bytes > 1073741824 THEN '"'"'CRITICAL'"'"'
              WHEN temp_bytes > 104857600  THEN '"'"'WARNING'"'"'
              ELSE '"'"'OK'"'"' END AS status
  FROM pg_stat_database
  WHERE datname NOT IN ('"'"'template0'"'"','"'"'template1'"'"')
  ORDER BY temp_bytes DESC
\""'
```

**Temporary per-session increase:**

> **WARNING:** `SET work_mem = '256MB'` - the value is not per query but per *operation* (see 6.2);
> if used in several sessions at once or in a query with many operations, the memory commitment
> can run up against CommitLimit and other backends can get ENOMEM (see 5.1). Impact
> unknown/not measured. Do not run on a live system without approval.

```sql
-- For heavy queries, increase only in this session
SET work_mem = '256MB';
SELECT * FROM big_table ORDER BY complex_expression;
RESET work_mem;  -- or it is reset automatically when the session is closed
```

**Recommendations for maintenance_work_mem:**

```
Speeding up VACUUM:  maintenance_work_mem = 1GB (for manual VACUUM)
CREATE INDEX:        maintenance_work_mem = 2GB (for large tables)
Automatic VACUUM:    autovacuum_work_mem = 256MB (separate parameter)

Upper limit recommendation: 5-10% of RAM, maximum 1-2 GB
```

---

## 9. effective_cache_size

This parameter **does not allocate memory** - it only gives the query planner a hint:
it says "this much data can fit in memory".

**Formula:**

```
effective_cache_size = shared_buffers + estimated_os_page_cache

Patroni01:
  shared_buffers = 1,920 MB
  MemAvailable   = 4,469 MB
  OS page cache  ~ MemAvailable - shared_buffers = 2,549 MB

  Conservative: effective_cache_size = 1,920 + 2,549 x 0.5 = 3,195 MB
  Aggressive:   effective_cache_size = 5,760 MB (the real value on the example system)
```

**Effect on the planner:**

```
With a small effective_cache_size the planner prefers a seq scan
                            (sees the index as "expensive" - assumes cache misses)

With a large effective_cache_size the planner prefers an index scan
                            (assumes it is in the cache - sees it as cheap)
```

**Index scan vs seq scan decision - pgbench_accounts example:**

```sql
-- index scan for aid = 12345 (effective_cache_size large enough)
EXPLAIN SELECT * FROM pgbench_accounts WHERE aid = 12345;

Index Scan using pgbench_accounts_pkey  (cost=0.43..2.45)
-- cost=2.45 is low, the index is used

-- If effective_cache_size were 100MB:
-- Seq Scan (cost=0..208010), so a seq scan would be chosen (wrong!)
```

---

## 10. PostgreSQL Monitoring

### 10.1 pg_stat_activity - Active Connections

**Connection summary - real output:**

```sql
-- run on patroni01
SELECT 'total='||count(*)
      ||' max='||(SELECT setting FROM pg_settings WHERE name='max_connections')
      ||' active='||sum(CASE WHEN state='active' THEN 1 ELSE 0 END)
      ||' idle='||sum(CASE WHEN state='idle' THEN 1 ELSE 0 END)
      ||' idle_tx='||sum(CASE WHEN state='idle in transaction' THEN 1 ELSE 0 END)
      ||' lock_wait='||sum(CASE WHEN wait_event_type='Lock' THEN 1 ELSE 0 END)
FROM pg_stat_activity
WHERE pid != pg_backend_pid();
```

```
-- Real output
total=10 max=200 active=3 idle=2 idle_tx=0 lock_wait=0

Interpretation:
  10 connections / 200 maximum = 5% usage (very comfortable)
  active=3: 2 walsenders + 1 active query
  idle=2: HAProxy health check connections (waiting)
  lock_wait=0: No lock conflict - healthy
```

**Meaning of the wait_event types:**

| wait_event_type | wait_event | Meaning | Concern? |
|-----------------|------------|---------|----------|
| `Activity` | WalSenderMain | Sending WAL (waiting for replica) | No |
| `Activity` | AutoVacuumMain | Autovacuum is running | No |
| `Client` | ClientRead | Waiting for a command from the client | No |
| `Lock` | relation | Waiting for a table lock | **Yes** |
| `Lock` | tuple | Waiting for a row lock | **Yes** |
| `IO` | DataFileRead | Waiting for a disk read | Depends |
| `IPC` | BgWriterHibernate | bgwriter sleeping | No |

**wait_event types - real output:**

```sql
SELECT wait_event_type, wait_event, count(*)
FROM pg_stat_activity
WHERE state != 'idle'
GROUP BY 1, 2
ORDER BY 3 DESC;
```

```
-- Real output - patroni01
 wait_event_type | wait_event    | count
-----------------+---------------+-------
 Activity        | WalSenderMain |     2
 (null)          | (null)        |     1
-- WalSenderMain x 2 = WAL is being sent to patroni02 and patroni03
-- null = actively running query (no wait)
```

**Lock analysis:**

> **WARNING:** `pg_blocking_pids()` - on every call it takes short exclusive access to
> the lock manager's shared state; according to the PostgreSQL documentation, calling it
> frequently can affect database performance. The impact was not measured in this
> environment. Do not run it in a loop / at short intervals on a busy live system.

```sql
-- Which query is blocking which?
SELECT
  blocked.pid                  AS blocked_pid,
  blocked.usename              AS blocked_user,
  blocking.pid                 AS blocking_pid,
  blocking.usename             AS blocking_user,
  EXTRACT(EPOCH FROM (now() - blocked.query_start))::int AS wait_sec,
  LEFT(blocked.query, 60)      AS blocked_query
FROM pg_stat_activity AS blocked
JOIN pg_stat_activity AS blocking
  ON blocking.pid = ANY(pg_blocking_pids(blocked.pid))
ORDER BY wait_sec DESC;
```

**Long-running queries:**

```sql
SELECT pid, usename, state, wait_event_type, wait_event,
  EXTRACT(EPOCH FROM (now()-query_start))::int AS elapsed_sec,
  LEFT(query, 80) AS query_preview
FROM pg_stat_activity
WHERE state != 'idle'
  AND query_start < now() - interval '60 seconds'
ORDER BY elapsed_sec DESC;
```

### 10.2 Checkpoint and Background Writer - pg_stat_checkpointer + pg_stat_bgwriter

**ATTENTION (PostgreSQL 17+):** The checkpoint counters moved from `pg_stat_bgwriter` to
the `pg_stat_checkpointer` view; `buffers_backend` is now monitored through
`pg_stat_io`. The old single-query examples fail on PostgreSQL 18 with
`column ... does not exist`. The correct form on PG 18:

```sql
-- Checkpoint statistics (PG 17+)
SELECT
  num_timed                                  AS zamanlanmis_cp,
  num_requested                              AS istege_bagli_cp,
  buffers_written                            AS cp_buffer_sayisi,
  round(write_time/1000.0, 1)                AS cp_yazma_sn,
  round(sync_time/1000.0, 1)                 AS cp_sync_sn
FROM pg_stat_checkpointer;

-- Background writer statistics
SELECT buffers_clean, maxwritten_clean, buffers_alloc
FROM pg_stat_bgwriter;

-- Buffers written by the backends themselves (equivalent of the old buffers_backend)
SELECT backend_type, sum(writes) AS writes
FROM pg_stat_io
WHERE backend_type = 'client backend' AND object = 'relation'
GROUP BY backend_type;
```

(Column aliases: `zamanlanmis_cp` = timed checkpoints, `istege_bagli_cp` = requested
checkpoints, `cp_buffer_sayisi` = buffers written by checkpoints, `cp_yazma_sn` =
checkpoint write time in seconds, `cp_sync_sn` = checkpoint sync time in seconds.)

**Interpretation:**

```
If client backend writes in pg_stat_io are high:
  The backends cannot find a clean buffer; they write the dirty buffer to disk
  themselves and put the new data on top of it. This is a performance problem.
  Fix: increase bgwriter_lru_maxpages or increase checkpoint_completion_target.

If num_requested is much larger than num_timed:
  New checkpoints are triggered before the previous ones finish (because WAL fills up).
  Fix: increase max_wal_size.
```

### 10.3 pg_statio_user_tables - Cache Hit Analysis

**Real output - patroni01, pgbench_test:**

```sql
SELECT
  schemaname, relname,
  heap_blks_hit   AS cache_hit,
  heap_blks_read  AS disk_read,
  round(100.0 * heap_blks_hit / NULLIF(heap_blks_hit + heap_blks_read, 0), 1) AS hit_pct
FROM pg_statio_user_tables
WHERE heap_blks_hit + heap_blks_read > 0
ORDER BY heap_blks_read DESC;
```

```
-- Real output
 schemaname |       relname      | cache_hit | disk_read | hit_pct
------------+--------------------+-----------+-----------+---------
 public     | pgbench_accounts   | 1,922,646 |   457,358 |    80.8
 public     | pgbench_branches   | 2,316,915 |         0 |   100.0
 public     | pgbench_tellers    | 1,773,966 |         0 |   100.0
 public     | pgbench_history    |   732,741 |         0 |   100.0

Interpretation:
  pgbench_branches/tellers/history: 100%; small tables, entirely in shared_buffers
  pgbench_accounts: 80.8%; large table (5M rows, 1.5 GB), partially evicted
```

**Database-wide cache hit:**

```sql
SELECT
  datname,
  round(100.0 * blks_hit / NULLIF(blks_hit + blks_read, 0), 2) AS hit_pct
FROM pg_stat_database
WHERE datname NOT IN ('template0', 'template1')
ORDER BY blks_hit + blks_read DESC;
```

```
-- Real output
   datname    | hit_pct
--------------+---------
 pgbench_test |   95.50
 postgres     |   98.20
```

**Target: 99%+ cache hit.** 95.5% is acceptable, but for pgbench_accounts a
shared_buffers increase or hot data partitioning should be considered.

### 10.4 pg_stat_replication - Replication Status

```sql
-- Works only on the leader (patroni01)
SELECT
  application_name,
  client_addr,
  state,
  sync_state,
  EXTRACT(EPOCH FROM write_lag)::int   AS write_lag_sec,
  EXTRACT(EPOCH FROM flush_lag)::int   AS flush_lag_sec,
  EXTRACT(EPOCH FROM replay_lag)::int  AS replay_lag_sec,
  sent_lsn,
  write_lsn
FROM pg_stat_replication;
```

**Patroni cluster status - real output:**

```
[root@patroni01 ~]# patronictl -c /etc/patroni/patroni.yml list

+ Cluster: pg-cluster (7656819022384119352) ──────────────────────────+
|        Member       |      Host      |  Role  |   State   | TL | Lag|
+---------------------+----------------+--------+-----------+----+----|
| patroni01.example.com | 10.20.0.54  | Leader | running   |  3 |    |
| patroni02.example.com | 10.20.0.55  |Replica | streaming |  3 |  0 |
| patroni03.example.com | 10.20.0.56  |Replica | streaming |  3 |  0 |
+---------------------+----------------+--------+-----------+----+----|

TL=3: Starts at timeline 1; TL=3 means the cluster has gone through 2 promotes
      (failover/switchover) in its history
Lag=0: Both replicas have fully caught up
```

**Replay age vs LSN difference - an important distinction:**

```sql
-- Run on a replica (patroni02 or patroni03)
SELECT
  pg_is_in_recovery()                                               AS is_replica,
  EXTRACT(EPOCH FROM (now() - pg_last_xact_replay_timestamp()))    AS replay_age_sec,
  pg_wal_lsn_diff(pg_last_wal_receive_lsn(), pg_last_wal_replay_lsn()) AS lsn_diff_bytes;
```

```
-- Sample output (on an idle system)
 is_replica | replay_age_sec | lsn_diff_bytes
------------+----------------+----------------
 t          |          118.2 |              0

Interpretation:
  replay_age_sec = 118: no new transaction arrived in the last 2 minutes
  lsn_diff_bytes = 0:   the replica has fully caught up, there is no real lag!

IMPORTANT: replay_age_sec can be MISLEADING.
  While there are no new writes to the system this value grows without bound.
  The real lag measure: lsn_diff_bytes

  if lsn_diff = 0, the replica is fully up to date (do not alert)
  if lsn_diff > 0, there is real lag (in bytes)
```

---

## 11. Patroni Process Monitoring

Patroni is a Python-based cluster orchestration tool. It performs leader election
through etcd, manages postgresql.conf, and carries out failover and switchover operations.

**Real process information - patroni01:**

```bash
[root@patroni01 ~]# systemctl status patroni --no-pager | grep -E "Active:|Memory:|CPU:|Tasks:|Main PID"
     Active: active (running) since Mon 2026-06-29 17:13:52 +03; 3h 15min ago
   Main PID: 1257 (patroni)
      Tasks: 28 (limit: 48864)
     Memory: 3.2G (swap max: 0B peak: 3.5G)
        CPU: 4min 4.909s

[root@patroni01 ~]# cat /proc/1257/status | grep -E "VmRSS|VmPeak|VmHWM|VmData|Threads"
VmPeak:  1045832 kB   # Peak VSZ = 1.0 GB
VmHWM:     44436 kB   # Peak RSS = 43 MB
VmRSS:     44436 kB   # Current RSS = 43 MB
VmData:    37304 kB   # Heap = 36 MB
Threads:       17     # Number of Python threads
```

**Why is systemd's "Memory: 3.2G" value misleading?**

systemd computes the `Memory:` value with cgroup memory accounting. This value covers
Patroni's **entire process tree**: the patroni Python process + the PostgreSQL postmaster +
all backends + shared memory.

```
Breakdown of the real consumption:
  Patroni Python:    ~43 MB RSS
  PostgreSQL processes (7): ~17 MB x 7 = ~120 MB (including shared)
  shared_buffers:    ~1,920 MB (shared memory - counted in the cgroup)
  HugePages:         ~1,264 MB (HugePages in use)
  etcd:              ~57 MB
  -----------------------------
  Estimated cgroup total: ~3.4 GB (consistent with systemd's 3.2G value)
```

**Patroni's real memory consumption:**

```bash
[root@patroni01 ~]# ps -p 1257 -o vsz,rss,cmd
   VSZ   RSS CMD
1045832 44436 /usr/bin/python3 /usr/local/bin/patroni /etc/patroni/patroni.yml

# VSZ = 1 GB (Python runtime, libraries, etcd connection, HTTP client)
# RSS = 43 MB - real physical consumption
```

The large VSZ of the Python interpreter is normal. RSS (43 MB) is the real metric.

**OOM protection:**

```bash
[root@patroni01 ~]# cat /proc/1257/oom_score_adj
-1000   # The OOM Killer never kills it
```

**Patroni health API:**

```bash
# Node status through the REST API (TLS enabled by default; alias: pt-api-health)
curl -s --cacert /etc/patroni/tls/ca.crt https://10.10.0.44:8008/health | python3 -m json.tool

# Cluster status with patronictl
patronictl -c /etc/patroni/patroni.yml list
patronictl -c /etc/patroni/patroni.yml topology
patronictl -c /etc/patroni/patroni.yml history
```

**Following the Patroni log:**

```bash
journalctl -u patroni -f --since "5 minutes ago" | \
  grep -E "(ERROR|WARNING|failover|switchover|demoted|promoted)"
```

---

## 12. etcd Memory Monitoring

etcd is the DCS (Distributed Configuration Store) component of the Patroni cluster.
Leader election, configuration and lock management are done in etcd.

**Real process information - patroni01:**

```bash
[root@patroni01 ~]# systemctl status etcd --no-pager | grep -E "Active:|Memory:|CPU:|Tasks:"
     Active: active (running) since Mon 2026-06-29 17:13:52 +03; 3h 15min ago
      Tasks: 9 (limit: 48864)
     Memory: 59.0M (swap max: 0B peak: 60.3M)
        CPU: 2min 13.737s

[root@patroni01 ~]# cat /proc/1023/status | grep -E "VmRSS|VmPeak|VmHWM|VmData|Threads"
VmPeak:  11739812 kB   # VSZ = 11.2 GB (!!)
VmHWM:     58064 kB    # Peak RSS = 56 MB
VmRSS:     57584 kB    # Current RSS = 56 MB
VmData:    72428 kB    # Heap = 70 MB
Threads:       9
```

**Why does etcd have an 11 GB VSZ?**

The Go runtime reserves a very large virtual address space. A large virtual area is
needed for the garbage collector. This is completely normal - it does not call for an alert.
The real measures are **RSS** (56 MB) and the thread count (9).

```bash
[root@patroni01 ~]# top -b -n1 | grep etcd
 1023 etcd      20   0 11.2g  57584  26816 S  0.0  0.7   2:13.73 etcd
#                      ^^^^^ VSZ    ^^^^^ RSS
# VSZ shows 11.2g but RSS = 57 MB - no problem
```

**etcd health check:**

```bash
# ETCD_ENDPOINTS + ETCDCTL_CACERT/CERT/KEY are ready in the login shell (alias: etcd-health)
etcdctl --endpoints="$ETCD_ENDPOINTS" endpoint health
```

**Preventing etcd memory growth (compaction):**

```yaml
# /etc/etcd/etcd.conf
auto-compaction-mode: periodic
auto-compaction-retention: "1"    # delete revisions older than 1 hour
quota-backend-bytes: 2147483648   # 2 GB maximum database size
```

Without compaction the etcd Raft log and snapshots grow, and memory increases.

---

## 13. HAProxy Monitoring

HAProxy routes client connections to the Patroni cluster:

```
Port 5432: Primary (read/write)
Port 5433: Any replica (read-only)
Port 7000: HAProxy stats page (HTTPS + password)
```

> **Version note:** The sample outputs in this section are an HAProxy **2.8.14**
> snapshot. The project installs the HAProxy **3.4 series**; in 3.x
> the idle worker RSS is larger (~21-32 MB measured in the laboratory with 3.4.2).
> The mechanism and the way to read it are the same.

**Real process information - haproxy01:**

```bash
[root@haproxy01 ~]# ps --forest -C haproxy -o ppid,pid,vsz,rss,etime,cmd
 PPID   PID    VSZ    RSS   ELAPSED  CMD
    1   970  97596  14896  03:13:50  /usr/sbin/haproxy -Ws -f /etc/haproxy/haproxy.cfg ...
  970  1006 108268   8332  03:13:50   \_ /usr/sbin/haproxy -Ws ... (worker)

[root@haproxy01 ~]# systemctl status haproxy --no-pager | grep -E "Active:|Memory:|CPU:|Tasks:"
     Active: active (running) since Mon 2026-06-29 17:15:50 +03; 3h 13min ago
      Tasks: 3 (limit: 23098)
     Memory: 13.6M (swap max: 0B peak: 23.6M)
        CPU: 3min 49.192s
```

**Master vs worker VSZ difference:**

```
Master  (PID 970):  VSZ = 97,596 KB = 95.3 MB
Worker  (PID 1006): VSZ = 108,268 KB = 105.7 MB

Master: configuration management, worker supervision, smooth reload
Worker: actual connection handling, active sessions

The worker's VSZ is larger: active connection buffers + thread stacks
```

**smaps_rollup - real memory breakdown of the HAProxy worker** (on a TEST server only - see the warning in 3.2):

> **WARNING:** `cat /proc/<pid>/smaps_rollup` - while walking all memory mappings of the
> process it holds the process's `mmap_lock`; on large-memory processes (especially
> PostgreSQL processes using a large `shared_buffers`) it caused slowness and momentary
> freezes on systems in a past incident. Its impact on the small HAProxy worker process
> was not measured. Do not run it on a live system without approval; try it on a test
> server first. Cheap alternative: `grep VmRSS /proc/<pid>/status` or `ps -o rss` (does
> not read smaps; gives RSS only, no PSS/Private_Dirty breakdown).

```bash
[root@haproxy01 ~]# cat /proc/1006/smaps_rollup
Rss:                8332 kB   # Total RSS
Pss:                5745 kB   # Proportional (shared/N)
Pss_Anon:           4424 kB   # Private anonymous pages (heap, connection buffers)
Pss_File:           1321 kB   # Library pages
Shared_Clean:       3728 kB   # Shared libraries (libc, libssl etc.)
Private_Dirty:      4424 kB   # Real private consumption - only 4.3 MB!
Shared_Hugetlb:        0 kB   # No HugePage usage
```

**Reading the HAProxy memory cost correctly:**

- The 8.3 MB RSS above is a measurement taken **while `CurrConns: 0`** (idle) -
  it is NOT the cost of 4000 connections.
- `maxconn 4000` is a **capacity upper limit**, not a memory pre-allocation.
  Memory is taken from the pools as connections are established: per established connection
  ~2 x `tune.bufsize` (16 KB) buffers + connection/stream structures, about **35 KB** in total.
- Expected process memory at full occupancy (4000 concurrent connections):
  4000 x ~35 KB comes to about **140 MB** (+ kernel socket buffers). Reserve ~200 MB in capacity
  planning; do not confuse it with the idle 8-32 MB RSS.
- Idle private consumption: ~4.4 MB Private_Dirty (2.8) / ~21-32 MB RSS (3.4.2);
  shared libraries: ~3.7 MB (Shared_Clean).

**HAProxy statistics - through the socket:**

```bash
# Note: current images do not have nc; use socat
[root@haproxy01 ~]# echo "show info" | socat - UNIX-CONNECT:/run/haproxy/admin.sock
Name: HAProxy
Version: 2.8.14-c23fe91   # snapshot; the project installs the 3.4 series
Nbthread: 2         # 2 threads
Maxconn: 4000       # Maximum connection capacity
CurrConns: 0        # Number of currently active connections
CumConns: 40761     # Total historical connections
CumReq: 5911        # Total requests
Uptime_sec: 11647   # 3 hours 14 minutes
PoolAlloc_MB: 0     # Connection pool - 0 MB (small)
```

**Connection status from the stats page (HTTPS + password - the password is the `vault_haproxy_stats_pass` variable in the vault file):**

```bash
curl -s --cacert /etc/haproxy/tls/ca.crt -u "admin:<stats-password>" \
  "https://haproxy01:7000/stats;csv" | \
  awk -F, 'NR>1 && ($2=="BACKEND"||$2=="pg_primary"||$2=="pg_replica") {
    print $1, $2, "status="$18, "sessions="$5
  }'
```

**Following the HAProxy log:**

```bash
journalctl -u haproxy -f | grep -E "(error|warning|Health check|backend)"
```

---

## 14. PgBouncer Monitoring

PgBouncer is the PostgreSQL connection pooler. It reduces hundreds of application
connections to a few dozen PostgreSQL connections.

**Real process information - haproxy01:**

```bash
[root@haproxy01 ~]# ps --forest -C pgbouncer -o ppid,pid,vsz,rss,etime,cmd
 PPID   PID   VSZ   RSS   ELAPSED  CMD
    1   920 35476  8356  03:13:50  /usr/bin/pgbouncer /etc/pgbouncer/pgbouncer.ini     (primary)
    1   877 35476  8328  03:13:50  /usr/bin/pgbouncer /etc/pgbouncer/pgbouncer-ro.ini  (replica)

[root@haproxy01 ~]# systemctl status pgbouncer --no-pager | grep -E "Active:|Memory:|CPU:"
     Active: active (running) since Mon 2026-06-29 17:15:50 +03; 3h 13min ago
     Memory: 1.9M (swap max: 0B peak: 2.1M)
        CPU: 2.048s
```

**Two PgBouncer instances:**

| Instance | Config | Port | Connects to |
|----------|--------|------|-------------|
| PID 920 | pgbouncer.ini | 6432 | Primary (HAProxy 5432) - R/W |
| PID 877 | pgbouncer-ro.ini | 6433 | Replica (HAProxy 5433) - R/O |

**smaps_rollup - the real cost of PgBouncer** (on a TEST server only - see the warning in 3.2):

> **WARNING:** `cat /proc/<pid>/smaps_rollup` - while walking all memory mappings of the
> process it holds the process's `mmap_lock`; on large-memory processes it caused
> slowness and momentary freezes on systems in a past incident. Its impact on the small PgBouncer
> process was not measured. Do not run it on a live system without approval; try it on a
> test server first. Cheap alternative: `grep VmRSS /proc/<pid>/status` or `ps -o rss`
> (does not read smaps; gives RSS only).

```bash
[root@haproxy01 ~]# cat /proc/920/smaps_rollup
Rss:                8328 kB   # Total RSS
Pss:                2109 kB   # Proportional
Private_Dirty:      1596 kB   # Real private consumption - only 1.6 MB!
Shared_Clean:       6724 kB   # Shared libraries (the larger part)
```

**PgBouncer is extremely efficient:** Each instance uses only ~1.6 MB of private
memory. Most of the 8 MB RSS comes from shared library pages.

**Pool modes:**

| Mode | How it works | Memory cost | Restriction |
|------|--------------|-------------|-------------|
| `session` | Each application connection = 1 PG connection | High | None |
| `transaction` | PG connection assigned for the duration of the transaction | Medium | SET command restricted |
| `statement` | Assigned per query | Low | Transactions do not work |

**PgBouncer statistics:**

```bash
# Admin console
psql -h /var/run/pgbouncer -p 6432 -U postgres pgbouncer -c "SHOW POOLS;"
psql -h /var/run/pgbouncer -p 6432 -U postgres pgbouncer -c "SHOW STATS;"
psql -h /var/run/pgbouncer -p 6432 -U postgres pgbouncer -c "SHOW CLIENTS;"
psql -h /var/run/pgbouncer -p 6432 -U postgres pgbouncer -c "SHOW SERVERS;"
psql -h /var/run/pgbouncer -p 6432 -U postgres pgbouncer -c "SHOW CONFIG;"
```

**CPU usage:** Only 2 seconds of CPU in 3 hours - extremely efficient.
PgBouncer uses almost no CPU; the load depends on I/O and the network.

---

## 15. Keepalived Monitoring

Keepalived provides a virtual IP (VIP) using VRRP (Virtual Router Redundancy Protocol).
If haproxy01 or haproxy02 goes down, the VIP automatically moves to the other one.

**Real process information - haproxy01:**

```bash
[root@haproxy01 ~]# ps --forest -C keepalived -o ppid,pid,vsz,rss,etime,cmd
 PPID   PID   VSZ   RSS   ELAPSED  CMD
    1   919 26676  8724  03:13:50  /usr/sbin/keepalived --dont-fork -D    (master)
  919   928 26856  3912  03:13:50   \_ /usr/sbin/keepalived --dont-fork -D (worker)

[root@haproxy01 ~]# systemctl status keepalived --no-pager | grep -E "Active:|Memory:|CPU:"
     Active: active (running) since Mon 2026-06-29 17:15:50 +03; 3h 13min ago
     Memory: 8.1M (swap max: 0B peak: 10.1M)
        CPU: 45.384s
```

**Role of the master (919) vs the worker (928):**

```
Master (PID 919): VSZ=26676 kB, RSS=8724 kB
  Role: VRRP session management, VIP management, reading the configuration

Worker (PID 928): VSZ=26856 kB, RSS=3912 kB
  Role: health check (chk_haproxy): curl to the LOCAL HAProxy stats page
    https://127.0.0.1:7000 (every 2 s) - if HAProxy goes down the VRRP
    priority drops and the VIP moves to the other LB
```

**Interpreting the CPU time:**

```
45 seconds of CPU in 3 hours of running
CPU usage ratio: 45 / (3 x 3600) = 0.4%

This is normal - Keepalived continuously:
  - sends VRRP packets (every 2 seconds)
  - performs the local HAProxy health check (chk_haproxy, every 2 s)
  - monitors the network interface
```

**Checking the VIP status:**

```bash
# Is haproxy01 the MASTER?
[root@haproxy01 ~]# ip addr show | grep 10.10.0.43
    inet 10.10.0.43/23 scope global secondary eth0
# If the VIP is on this server, the server is MASTER

# If it is absent on haproxy02, that node is in the BACKUP position
```

**Following the Keepalived log:**

```bash
journalctl -u keepalived -f | grep -E "(MASTER|BACKUP|FAULT|transition)"
# These log lines appear during a failover:
# Jun 29 20:30:00 keepalived[919]: VRRP_Instance(VI_1) Transition to BACKUP STATE
# Jun 29 20:30:02 keepalived[919]: VRRP_Instance(VI_1) Entering MASTER STATE
```

---

## 16. System-Wide Monitoring

### free -m - Instant Memory Status

```bash
# Real output - patroni01
[root@patroni01 ~]# free -m
               total   used   free  shared  buff/cache  available
Mem:            7681   3211    479      31        4306       4469
Swap:              0      0      0
```

**Meaning of each column:**

| Column | Value | Description |
|--------|-------|-------------|
| total | 7681 MB | Total physical RAM |
| used | 3211 MB | `total - free - buff/cache` |
| free | 479 MB | Free pages not assigned even to the kernel |
| shared | 31 MB | tmpfs + shmem (Shmem from /proc/meminfo) |
| buff/cache | 4306 MB | Kernel buffers + page cache (reclaimable) |
| available | 4469 MB | Real space usable without needing swap |

**Why is "available" much larger than "free"?**

```
available = free + reclaimable_cache

That is: 479 + 3990 ~ 4469 MB

Most of the 4306 MB buff/cache is HugePages (2208 MB) and
the blocks of pgbench_test that have been read. When an application asks for memory
the kernel reclaims the page cache.
```

### /proc/meminfo Detailed Analysis

```bash
# Real output - patroni01
[root@patroni01 ~]# cat /proc/meminfo

MemTotal:        7865856 kB   # 7681 MB - Total physical RAM
MemFree:          464088 kB   # 453 MB  - Free (not used at all)
MemAvailable:    4566824 kB   # 4460 MB - Available (without swap)
Buffers:            1664 kB   # 2 MB    - Block device buffers (small)
Cached:          4290304 kB   # 4193 MB - Page cache (filesystem cache)
Active:           880072 kB   # 859 MB  - Recently used pages
Inactive:        3844960 kB   # 3754 MB - Not used for a long time (reclaimable)
Active(anon):     463928 kB   # 453 MB  - Active anonymous (heap, stack)
Inactive(anon):      892 kB   # 1 MB    - Inactive anonymous (swap candidate)
Active(file):     416144 kB   # 406 MB  - Active file cache
Inactive(file):  3844068 kB   # 3754 MB - Inactive file cache (mostly pgbench_test)
SwapTotal:             0 kB   # No swap
Shmem:             31756 kB   # 31 MB   - IPC shared memory, tmpfs
Slab:             235176 kB   # 230 MB  - Kernel slab (inode, dentry, socket)
CommitLimit:     4483888 kB   # 4378 MB - Overcommit limit
Committed_AS:    1028300 kB   # 1004 MB - Current commit (22.9% usage)
HugePages_Total:    1104      # Number of static HugePages
HugePages_Free:      472      # Free HugePages
HugePages_Rsvd:      390      # PostgreSQL reservation
Hugepagesize:       2048 kB   # Each HugePage = 2 MB
AnonHugePages:         0 kB   # No THP usage
```

### vmstat -a - Page Activity

```bash
# Real output - patroni01
[root@patroni01 ~]# vmstat -a 1 3
procs ---------memory---------- ---swap-- -----io---- -system-- ------cpu-----
 r  b   swpd   free   inact  active  si so  bi  bo   in   cs  us  sy  id  wa  st
 0  0      0 464032 3844916 879688   0  0  58 487   77 1502   2   3  95   0   0
 0  0      0 464088 3844952 880420   0  0   0 704  870 1401   1   2  98   1   0
 0  0      0 464088 3844960 880420   0  0   0   8  858 1447   1   2  97   0   0
```

**Column descriptions:**

| Column | Value | Meaning |
|--------|-------|---------|
| r | 0 | Run queue - no process waiting to run |
| b | 0 | Blocked (waiting for I/O) - none |
| swpd | 0 | Swap usage - none |
| inact | 3.8M kB | Inactive pages (reclaimable) |
| active | 880K kB | Active pages |
| si/so | 0 | Swap in/out - none (healthy) |
| bi | 58 | Disk read blocks/s (small baseline reads) |
| bo | 487 | Disk write blocks/s (checkpoint, WAL) |
| us% | 2 | User-mode CPU |
| sy% | 3 | Kernel-mode CPU |
| id% | 95 | Idle - the system is lightly loaded |
| wa% | 0 | I/O wait - none (good) |

### sar -B - Page Faults

```bash
# Real output - patroni01
[root@patroni01 ~]# sar -B 1 3
pgpgin/s  pgpgout/s  fault/s  majflt/s  pgfree/s
    0.00      20.00  3358.00      0.00   1383.00
    0.00       4.00  1237.00      0.00     86.00
    0.00      16.00   308.00      0.00    172.00
```

| Metric | Value | Meaning |
|--------|-------|---------|
| pgpgin/s | 0 | No pages read from disk; everything is in cache |
| pgpgout/s | 20 | Checkpoint/WAL is writing |
| fault/s | 3358 | Page faults/s - normal program execution |
| **majflt/s** | **0** | **No major page faults; no fault that requires disk access** |

`majflt/s = 0` is an excellent indicator. No page needs to be loaded from disk.

### iostat -x - Disk I/O Detail

```bash
# Real output - patroni01 (first line is the average, last line is instantaneous)
[root@patroni01 ~]# iostat -xm 1 1 | grep -E "(Device|vd[abc])"
Device   r/s  rkB/s  w/s  wkB/s  r_await  w_await  %util
vda     1.88  112.77 0.01   0.35    2.16     40.44    0.14
vdb     0.07    2.47 0.00   0.11    0.06      1.45    0.04
vdc     0.02    1.57 0.00   0.07    0.01      1.62    0.03
```

| Disk | Utilisation | Meaning |
|------|-------------|---------|
| vda (OS) | 0.14% | System disk - light usage |
| vdb (PGDATA) | **0.04%** | Almost all data is served from shared_buffers |
| vdc (WAL) | 0.03% | WAL writing is minimal - the system is idle |

---

## 17. Comprehensive Monitoring Script

> **Note (system load):** This script does NOT read `/proc/<pid>/smaps` or `smaps_rollup`;
> it takes process memory from `ps` and `/proc/<pid>/status` (VmRSS/VmHWM). Apart from
> that it runs `free`, `/proc/meminfo`, a few `pg_stat_*` queries, `df` and a 3-second
> `vmstat 1 3`. The total load of the script was not measured (impact unknown); before
> running it on a live system for the first time, try it on a test server and do not put
> it in a short-interval loop.

```bash
#!/bin/bash
# patroni-memory-check.sh - Monitor all components in one go
# Usage: ./patroni-memory-check.sh
# All servers: for h in 10.10.0.44 10.10.0.45 10.10.0.46 10.10.0.41 10.10.0.42; do
#                echo "=== $h ==="; ssh root@$h 'bash -s' < patroni-memory-check.sh; done

HOST=$(hostname -s)
echo "════════════════════════════════════════════"
echo "HOST: $HOST — $(date '+%Y-%m-%d %H:%M:%S')"
echo "════════════════════════════════════════════"

# --- 1. Memory Overview ---
echo ""
echo "── 1. MEMORY OVERVIEW ──"
free -m | awk '
  /Mem:/ {
    printf "  Total: %d MB | Used: %d MB | Free: %d MB\n", $2, $3, $4
    printf "  Buff/Cache: %d MB | Available: %d MB\n", $6, $7
  }
  /Swap:/ {
    if ($2 > 0) printf "  SWAP: %d MB used (total %d MB)\n", $3, $2
    else        printf "  SWAP: None\n"
  }
'

# --- 2. Overcommit Analysis ---
echo ""
echo "── 2. OVERCOMMIT ANALYSIS ──"
awk '
  /CommitLimit/  { lim=$2 }
  /Committed_AS/ { used=$2 }
  END {
    pct = used * 100 / lim
    status = (pct>90) ? "CRITICAL" : (pct>70) ? "WARNING" : "OK"
    printf "  CommitLimit  : %d MB\n", lim/1024
    printf "  Committed_AS : %d MB (%.1f%%) [%s]\n", used/1024, pct, status
  }
' /proc/meminfo

# --- 3. HugePages ---
echo ""
echo "── 3. HUGEPAGES ──"
awk '
  /HugePages_Total/ { total=$2 }
  /HugePages_Free/  { free=$2 }
  /HugePages_Rsvd/  { rsvd=$2 }
  /Hugepagesize/    { size=$2 }
  END {
    used = total - free
    if (total > 0) {
      free_pct = free * 100 / total
      status = (free_pct < 5) ? "CRITICAL" : (free_pct < 20) ? "WARNING" : "OK"
      printf "  Total: %d (%d MB) | Free: %d (%d%%) | Reserved: %d | In use: %d [%s]\n",
        total, total*size/1024, free, free_pct, rsvd, used, status
    } else {
      printf "  HugePages not configured\n"
    }
  }
' /proc/meminfo

# --- 4. PostgreSQL Processes ---
if pgrep -x postgres > /dev/null 2>&1; then
  echo ""
  echo "── 4. POSTGRESQL PROCESSES (VSZ/RSS) ──"
  ps --forest -C postgres -o pid,vsz,rss,cmd 2>/dev/null | awk '
    NR==1 { printf "  %-7s %7s %7s  %s\n", "PID", "VSZ(MB)", "RSS(MB)", "CMD"; next }
    { vsz=$2/1024; rss=$3/1024; cmd=substr($0,length($1 $2 $3)+4)
      printf "  %-7s %7.0f %7.0f  %s\n", $1, vsz, rss, cmd }
  '

  echo ""
  echo "── 5. POSTGRESQL CONNECTION SUMMARY ──"
  su - postgres -c "psql -XtAc \"
    SELECT 'total='||count(*)
          ||' / max='||(SELECT setting FROM pg_settings WHERE name='max_connections')
          ||' | active='||sum(CASE WHEN state='active' THEN 1 ELSE 0 END)
          ||' idle='||sum(CASE WHEN state='idle' THEN 1 ELSE 0 END)
          ||' lock_wait='||sum(CASE WHEN wait_event_type='Lock' THEN 1 ELSE 0 END)
    FROM pg_stat_activity WHERE pid != pg_backend_pid()
  \"" 2>/dev/null | sed 's/^/  /'

  echo ""
  echo "── 6. CACHE HIT RATIO ──"
  su - postgres -c "psql -XtAc \"
    SELECT '  '||datname||': '||
           COALESCE(round(100.0*blks_hit/NULLIF(blks_hit+blks_read,0),1)||'%','N/A') AS hit
    FROM pg_stat_database
    WHERE datname NOT IN ('template0','template1') AND blks_hit+blks_read > 0
    ORDER BY blks_hit+blks_read DESC LIMIT 5
  \"" 2>/dev/null

  echo ""
  echo "── 7. TEMPORARY FILE WARNING ──"
  TMPF=$(su - postgres -c "psql -XtAc \"
    SELECT datname||': '||temp_files||' files, '||pg_size_pretty(temp_bytes)
    FROM pg_stat_database WHERE temp_files > 0
  \"" 2>/dev/null)
  [ -n "$TMPF" ] && echo "$TMPF" | sed 's/^/  WARNING: /' || echo "  No temporary files (OK)"
fi

# --- 8. Service Memory Usage ---
echo ""
echo "── 8. SERVICE MEMORY USAGE ──"
printf "  %-12s %-8s %8s %8s %8s\n" "SERVICE" "PID" "RSS(MB)" "Peak(MB)" "CPU%"
for svc in patroni etcd haproxy pgbouncer keepalived; do
  PID=$(systemctl show $svc --property=MainPID --value 2>/dev/null)
  if [ -n "$PID" ] && [ "$PID" != "0" ]; then
    RSS=$(awk '/VmRSS/{print $2}' /proc/$PID/status 2>/dev/null)
    PEAK=$(awk '/VmHWM/{print $2}' /proc/$PID/status 2>/dev/null)
    CPU=$(ps -p $PID -o %cpu= 2>/dev/null | tr -d ' ')
    [ -n "$RSS" ] && printf "  %-12s %-8s %8.1f %8.1f %8s\n" \
      "$svc" "$PID" "$((RSS/1024))" "$((PEAK/1024))" "${CPU:-0.0}"
  fi
done

# --- 9. OOM Protection Status ---
echo ""
echo "── 9. OOM PROTECTION STATUS ──"
for svc in patroni etcd postgres; do
  PID=$(pgrep -o -x $svc 2>/dev/null)
  if [ -n "$PID" ]; then
    ADJ=$(cat /proc/$PID/oom_score_adj 2>/dev/null)
    [ "$ADJ" = "-1000" ] && STATUS="PROTECTED (adj=-1000)" || STATUS="adj=$ADJ (attention!)"
    printf "  %-12s PID=%-6s %s\n" "$svc" "$PID" "$STATUS"
  fi
done

# --- 10. Disk Usage ---
echo ""
echo "── 10. DISK USAGE ──"
df -hT | grep "^/dev" | \
  awk '{printf "  %-35s %5s Used:%-4s Free:%-5s %-4s (%s)\n", $1, $3, $4, $5, $6, $7}'

# --- 11. Page Activity ---
echo ""
echo "── 11. PAGE ACTIVITY (vmstat) ──"
vmstat 1 3 | awk '
  NR==1 { print "  "$0; next }
  NR==2 { print "  "$0; next }
  { printf "  %s\n", $0 }
'

echo ""
echo "════════════════════════════════════════════"
```

**Sample output (patroni01):**

```
════════════════════════════════════════════
HOST: patroni01 — 2026-06-29 20:29:40
════════════════════════════════════════════

── 1. MEMORY OVERVIEW ──
  Total: 7681 MB | Used: 3211 MB | Free: 479 MB
  Buff/Cache: 4306 MB | Available: 4469 MB
  SWAP: None

── 2. OVERCOMMIT ANALYSIS ──
  CommitLimit  : 4378 MB
  Committed_AS : 1004 MB (22.9%) [OK]

── 3. HUGEPAGES ──
  Total: 1104 (2208 MB) | Free: 472 (42%) | Reserved: 390 | In use: 632 [OK]

── 4. POSTGRESQL PROCESSES (VSZ/RSS) ──
  PID     VSZ(MB) RSS(MB)  CMD
  2158       2112      18  /usr/pgsql-18/bin/postgres -D /var/lib/pgsql/18/data
  2159         68       7   \_ postgres: logger
  2160       2116      12   \_ postgres: checkpointer
  2162       2112       7   \_ postgres: walwriter
  2163       2114      13   \_ postgres: walsender patroni02
  2164       2114      13   \_ postgres: walsender patroni03

── 5. POSTGRESQL CONNECTION SUMMARY ──
  total=10 / max=200 | active=3 idle=2 lock_wait=0

── 6. CACHE HIT RATIO ──
  pgbench_test: 95.5%
  postgres: 98.2%

── 7. TEMPORARY FILE WARNING ──
  No temporary files (OK)

── 8. SERVICE MEMORY USAGE ──
  SERVICE      PID      RSS(MB)  Peak(MB)  CPU%
  patroni      1257          43        43  0.0
  etcd         1023          56        57  0.0

── 9. OOM PROTECTION STATUS ──
  patroni      PID=1257   PROTECTED (adj=-1000)
  etcd         PID=1023   PROTECTED (adj=-1000)
  postgres     PID=2158   PROTECTED (adj=-1000)

── 10. DISK USAGE ──
  /dev/mapper/vg_data-lv_pgdata    xfs  Used:33% Free:33% (/var/lib/pgsql)
  /dev/mapper/vg_pgwall-lv_pgwall  xfs  Used:38% Free:38% (/var/lib/pgwal)
════════════════════════════════════════════
```

---

## 18. Sizing and Capacity Planning

### Server Sizing Table

| Role | RAM | shared_buffers | work_mem | nr_hugepages | max_connections | Notes |
|------|-----|----------------|----------|--------------|-----------------|-------|
| Test/Dev | 4 GB | 1 GB | 4 MB | 512 | 100 | Small trial environment |
| Small Prod | 8-10 GB | 2 GB | 8 MB | 1024-1392 | 150-250 | **The measurement environment of this guide** (7.6-9.7 GB) |
| Medium Prod | 16 GB | 4 GB | 8 MB | 2048 | 200 | Web application / medium OLTP |
| Large Prod | 64 GB | 16 GB | 16 MB | 8192 | 300 | Heavy OLTP |
| OLAP | 256 GB | 64 GB | 256 MB | 32768 | 50 | Reporting, large queries |

### Configuration Summary on the Measurement Day (snapshot)

The values of the later installation are in the comparison table at the beginning of the document.

```
=== patroni01 (Leader) ===
RAM                 : 7,681 MB
shared_buffers      : 1,920 MB (25% of RAM, OK)
work_mem            : 4 MB (conservative)
maintenance_work_mem: 384 MB (5% of RAM, OK)
wal_buffers         : 38 MB (a little low, 64 MB recommended)
effective_cache_size: 5,760 MB (75% of RAM, OK)
max_connections     : 200 (OK)
huge_pages          : try (on recommended)
nr_hugepages        : 1,104 (2,208 MB, OK)
CommitLimit         : 4,378 MB
Committed_AS        : 1,004 MB (22.9%, OK)
overcommit_mode     : 2 (strict, OK)
Cache hit rate      : 95.5% (good, can be improved)
PGDATA              : /var/lib/pgsql (xfs, 4.9 GB, 33% full)
WAL                 : /var/lib/pgwal (xfs, 4.9 GB, 38% full)

=== haproxy01 ===
RAM                 : 3,655 MB
HAProxy RSS         : 14.9 MB (master) + 8.3 MB (worker) = 23.2 MB
PgBouncer RSS       : 8.4 MB + 8.3 MB (x2 instances) = 16.7 MB
Keepalived RSS      : 8.7 MB (master) + 3.9 MB (worker) = 12.6 MB
Total service load  : ~52 MB (1.4% of RAM)
CommitLimit         : 2,925 MB
Committed_AS        : 735 MB (25.1%)
nr_hugepages        : 0 (PG is not running, not needed, OK)
```

### Alert Thresholds and Monitoring

```bash
# Monitor the values below and set up alerts on the thresholds:

1. CommitLimit usage (/proc/meminfo)
   OK:       < 70%
   WARNING:  70% - 90%
   CRITICAL: > 90%  (malloc() ENOMEM errors start)

2. HugePages_Free ratio
   OK:       > 20% (sufficient reserve)
   WARNING:  5% - 20%
   CRITICAL: < 5%  (a new PG may fail to start)

3. PostgreSQL cache hit ratio (pg_stat_database)
   Excellent: > 99%
   OK:        95% - 99%
   WARNING:   90% - 95%  (increase shared_buffers)
   CRITICAL:  < 90%  (urgent action required)

4. Temporary files (pg_stat_database.temp_bytes)
   OK:       0 bytes
   WARNING:  > 100 MB/day  (increase work_mem or optimise the query)
   CRITICAL: > 1 GB/day

5. lock_wait count (pg_stat_activity)
   OK:       0
   WARNING:  1-5  (do a lock analysis)
   CRITICAL: > 5  (blocking chains - urgent action)

6. Replication LSN difference (pg_wal_lsn_diff)
   OK:       0 bytes
   WARNING:  0 - 1 MB  (temporary load increase)
   CRITICAL: > 10 MB   (replica is far behind)

7. Disk %util (iostat)
   OK:       < 50%
   WARNING:  50% - 80%
   CRITICAL: > 80%  (I/O saturation - review the checkpoint settings)
```

### Quick Reference Commands

```bash
# Memory snapshot
free -m && grep -E "HugePages|Commit" /proc/meminfo

# All PostgreSQL processes (VSZ/RSS)
ps --forest -C postgres -o pid,vsz,rss,etime,cmd

# HugePage usage (does not take mmap_lock; load effect not measured separately)
su - postgres -c "psql -XtAc 'SHOW huge_pages_status'"
# WARNING: smaps / smaps_rollup are NOT READ in production (mmap_lock; freezes - warning in 3.2).
# If per-process detail is needed, on a test server only:
#   cat /proc/<pid>/smaps_rollup

# Active connection status
su - postgres -c "psql -XtAc \"SELECT wait_event_type, count(*) FROM pg_stat_activity GROUP BY 1\""

# Cache hit ratio
su - postgres -c "psql -XtAc \"SELECT round(100.0*sum(blks_hit)/NULLIF(sum(blks_hit+blks_read),0),2)||'%' FROM pg_stat_database\""

# Replication status
patronictl -c /etc/patroni/patroni.yml list

# Replica LSN difference (on the replica)
su - postgres -c "psql -XtAc \"SELECT pg_wal_lsn_diff(pg_last_wal_receive_lsn(),pg_last_wal_replay_lsn())\""

# Temporary files
su - postgres -c "psql -XtAc \"SELECT datname,temp_files,pg_size_pretty(temp_bytes) FROM pg_stat_database WHERE temp_files>0\""

# Disk I/O
iostat -xm 1 3

# OOM scores
for p in patroni etcd postgres; do PID=$(pgrep -x $p | head -1); [ -n "$PID" ] && echo "$p(PID=$PID): adj=$(cat /proc/$PID/oom_score_adj)"; done

# CommitLimit usage percentage
awk '/CommitLimit/{l=$2}/Committed_AS/{u=$2}END{printf "%.1f%%\n",u*100/l}' /proc/meminfo

# HugePage status
grep -E "HugePages|Huge" /proc/meminfo

# Keepalived VIP check
ip addr show | grep -E "inet 10\.10\.0\."

# HAProxy status (socket; nc is absent in current images, so socat is used)

echo "show info" | socat - UNIX-CONNECT:/run/haproxy/admin.sock | grep -E "CurrConns|Maxconn|Uptime"

# PgBouncer pool status
psql -h /var/run/pgbouncer -p 6432 -U postgres pgbouncer -c "SHOW POOLS;" 2>/dev/null
```

---

**Component versions on the laboratory cluster:** RHEL 9.8, PostgreSQL 18.6, Patroni 4.1.5, HAProxy 3.4.4, PgBouncer 1.25.2, etcd 3.7.1, Keepalived 2.4.3
**All sample outputs:** patroni01 (10.10.0.44) and haproxy01 (10.10.0.41) - laboratory cluster snapshot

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
| `pt-api-health` | REST API | `$_PA_REST_CURL $_PA_REST/health \| python3 -m json.tool 2>/dev/null \|\| $_PA_REST_CURL $_PA_REST/health` |

<!-- takma-ad-eki: son -->
