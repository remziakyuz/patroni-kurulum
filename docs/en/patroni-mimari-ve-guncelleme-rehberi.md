# Patroni architecture and update guide

**English** | [Türkçe](../tr/patroni-mimari-ve-guncelleme-rehberi.md)

**Version:** v2.6.0 (2026-12-08) | **Support:** destek@akyuz.tech

Prepared by: Linux Support Team

## 1. Purpose

This document briefly explains two things:

1. What the parts of a Patroni cluster are and how they talk to each other (with diagrams).
2. During updates, which packages are updated with the operating system (OS) update, which ones
   with a separate "component (stack) update", and why.

Detailed operating steps are in `ADMIN-HANDBOOK.md` section 17; the automation is in
`playbooks/19-kontrollu-yama.yml` (controlled patching). Package and version information was
verified on laboratory nodes with read-only `rpm -q` queries.

> **WARNING:** `playbooks/19-kontrollu-yama.yml` - updates and reboots the nodes one after another; it
> causes a VIP move on the LB node (6-9 s) and a switchover on the leader (about 1.5 s write
> interruption). Do not run it on a live system without approval.

## 2. Architecture at a glance

A cluster consists of 6 servers: 2 load balancers, 3 database nodes, 1 backup server.

```
                         Applications
                              │
                              ▼
               ┌──────── VIP 10.10.0.43 ────────┐
               │ (keepalived: VIP on one node)     │
     ┌─────────┴──────────┐            ┌───────────┴────────┐
     │ haproxy01          │            │ haproxy02          │
     │  keepalived        │            │  keepalived        │
     │  HAProxy           │            │  HAProxy           │
     │  PgBouncer         │            │  PgBouncer         │
     └─────────┬──────────┘            └───────────┬────────┘
               │  5432 write -> LEADER only        │
               │  5433 read  -> replicas           │
               │  6432/6433 through PgBouncer      │
               └──────────┬────────────────────────┘
                          │  health check: Patroni REST 8008 (/patroni)
        ┌─────────────────┼─────────────────────┐
        ▼                 ▼                     ▼
 ┌─────────────┐   ┌─────────────┐       ┌─────────────┐
 │ patroni01   │   │ patroni02   │       │ patroni03   │
 │  Patroni    │   │  Patroni    │       │  Patroni    │
 │  PostgreSQL │◄──│  PostgreSQL │       │  PostgreSQL │
 │  (LEADER)   │──►│  (replica)  │       │  (replica)  │
 │  etcd member│◄─►│  etcd member│◄─────►│  etcd member│
 └──────┬──────┘   └─────────────┘       └─────────────┘
        │  WAL archive + backup (pgBackRest, TLS)
        ▼
 ┌──────────────────┐
 │ patroni-backup   │
 │  pgBackRest repo │
 └──────────────────┘
```

| Part | Where | Role |
|---|---|---|
| keepalived | LB nodes | Keeps the VIP address on a healthy LB node |
| HAProxy | LB nodes | Routes the connection to the leader (write) or to the replicas (read) |
| PgBouncer | LB nodes | Connection pool |
| Patroni | DB nodes | Starts and stops PostgreSQL, manages leader election |
| PostgreSQL 18 | DB nodes | Database; the leader writes, the replicas copy by streaming |
| etcd 3.7 | DB nodes (3 members) | The cluster's shared memory (DCS): the "who is the leader" information lives here |
| pgBackRest | DB nodes + backup | WAL archive and backup |

## 3. Inside a database node

```
 systemd
   ├── etcd.service ─────────────── 3-member DCS (majority: 2/3)
   │
   └── patroni.service  (runs with Python 3.12)
          │   ├─ writes / renews the "leader key" in etcd (ttl 20 s)
          │   ├─ REST API 8008  ◄── HAProxy health check comes from here
          │   └─ watchdog: resets the node if Patroni freezes
          ▼
       postgres  (child process of Patroni; postgresql-18.service is NOT USED)
          └─ archive_command -> pgBackRest -> backup server
```

Two conclusions for updates follow from this diagram:

- Patroni manages PostgreSQL. If Patroni stops or restarts, PostgreSQL on that node
  also stops or restarts.
- Patroni is a Python program and it does not use the OS's Python 3.9 but the separately installed
  **Python 3.12**. This Python and its modules are considered part of Patroni.

## 4. Flows

### 4.1 Normal connection flow

```
 Application ──► VIP:5432 ──► HAProxy ──(GET /patroni, role=primary?)──► LEADER:5432
 Application ──► VIP:5433 ──► HAProxy ──(role=replica?)───────────────► replicas
```

### 4.2 Leader loss (failover) flow

```
 ┌───────────────────────────┐
 │ Leader node crashes/freezes│
 └─────────────┬─────────────┘
               ▼
 ┌───────────────────────────────────────────┐
 │ Leader key in etcd is not renewed         │
 │ ttl (20 s) expires, the key is deleted    │
 └─────────────┬─────────────────────────────┘
               ▼
 ┌───────────────────────────────────────────┐
 │ The Patroni instances on replicas race;   │
 │ the most up-to-date healthy replica takes │
 │ the key and "promotes" PostgreSQL         │
 └─────────────┬─────────────────────────────┘
               ▼
 ┌───────────────────────────────────────────┐
 │ HAProxy health check sees the new leader  │
 │ 5432 traffic flows to the new leader      │
 └─────────────┬─────────────────────────────┘
               ▼
 ┌───────────────────────────────────────────┐
 │ When the old leader returns it joins as a │
 │ replica (pg_rewind if needed)             │
 └───────────────────────────────────────────┘
```

In a planned transition (switchover) this wait does not happen. Laboratory measurement: switchover 1.5 s, failover
29-31 s, VIP move 6-9 s ([RELEASE.md](../../RELEASE.md)). This is the reason why a
**switchover is always done** before touching the leader during an update.

## 5. Packages form two layers

```
 ┌─────────────────────────────────────────────────────────────────┐
 │ B. COMPONENT (STACK) LAYER - PGDG repositories + Python 3.12    │
 │    Patroni + Python 3.12 modules, PostgreSQL 18, etcd,          │
 │    pgBackRest, HAProxy, keepalived, PgBouncer                   │
 │    -> updated cluster-aware, in order, as a separate job        │
 ├─────────────────────────────────────────────────────────────────┤
 │ A. OPERATING SYSTEM LAYER - BaseOS / AppStream                  │
 │    kernel, glibc, openssl-libs, systemd, chrony, Python 3.9     │
 │    (dnf/ansible), pcp, selinux, network libraries ...           │
 │    -> with the OS update, with the components EXCLUDED          │
 └─────────────────────────────────────────────────────────────────┘
```

The criterion for the split is not the package's **repository** but **whether it directly affects the cluster**.
Python 3.12 comes from the AppStream repository, but because it only runs Patroni it is in layer B.

## 6. What is excluded from the OS update, and why

### 6.1 Packages to exclude

| Group | Package pattern | Node |
|---|---|---|
| Patroni | `patroni*` (`patroni`, `patroni-etcd`) | DB |
| Patroni Python dependencies | `python3.12*`, `py-consul`, `python3-ydiff`, `python3-psycopg2` | DB (psycopg2 is also on the LB) |
| PostgreSQL | `postgresql18*`, `pgaudit*` | DB |
| etcd | `etcd` | DB |
| pgBackRest | `pgbackrest*` | DB + backup |
| Load balancer | `haproxy`, `keepalived`, `pgbouncer` | LB |

This list is the `yama_yigin_haric` variable (stack packages excluded from patching) in
`inventory/group_vars/all/vars.yml` (single source); `19-kontrollu-yama.yml` uses it. Manual update
example (on one node, when its turn comes):

```bash
dnf update --exclude='patroni*' --exclude='python3.12*' --exclude='py-consul' \
           --exclude='python3-ydiff' --exclude='python3-psycopg2' \
           --exclude='postgresql18*' --exclude='pgaudit*' --exclude='etcd' \
           --exclude='pgbackrest*' --exclude='haproxy' --exclude='keepalived' \
           --exclude='pgbouncer'
```

> **WARNING:** `dnf update` - downloads repository metadata (network) and produces CPU and disk IO during
> the RPM transaction; the node must be rebooted for the updated libraries to take effect. Impact not
> measured (section 11). Do not run it on a live system without approval; one node at a time in a
> cluster, and switchover first on the leader.

First the same command is run with `--assumeno` and the transaction list is read; if the exclusion
causes a "dependency could not be resolved" error, `--skip-broken` is **not used**; the situation is investigated.

### 6.2 Why they are excluded

| No | Reason | Explanation |
|---|---|---|
| 1 | **The package restarts itself** | When the `patroni` RPM is updated it runs `systemctl try-restart patroni.service` (verified in the laboratory). A plain `dnf update` on the leader = Patroni and PostgreSQL restart without a switchover = **write outage and unplanned leader change**. The `pgbackrest` package carries a similar scriptlet. |
| 2 | **Versions are locked to each other** | `patroni-etcd` requires exactly the same `patroni` version. `python3.12-psycopg2` and `python3.12-psutil` are compiled modules and must be compatible with Python 3.12. If one is updated and the other stays, Patroni may fail to start at the next startup and the node drops out of the cluster. |
| 3 | **The version set is verified together** | The stack versions are verified as a set in [RELEASE.md](../../RELEASE.md) (`pkg_version_pins`, at series level). The OS repository does not know this relationship. |
| 4 | **Cluster ordering is required** | etcd members one by one (majority 2/3 preserved), PostgreSQL replicas first and leader last, pgBackRest the same version on all nodes and on the backup server, HAProxy/keepalived VIP owner last. The OS update does not know this order. |
| 5 | **Rollback stays narrow** | When the stack is a separate dnf transaction, `dnf history undo` rolls back only the stack; it does not get mixed with the kernel and glibc. |
| 6 | **Problem isolation** | If a problem appears after an update, it is clearly known which layer brought it. |
| 7 | **The series pin exists only at installation** | `pkg_version_pins` is applied at installation; there is no permanent lock on the server. A plain `dnf update` can jump a series: in a laboratory observation a candidate upgrade of `pgbouncer` from 1.25.2 to 1.26.0 was seen. The exclusion prevents this. |

### 6.3 What is not excluded (attention)

- **Python 3.9 (`python3`, `python3-libs`)**: the language of dnf, ansible and the OS tools; it is updated
  with the OS. Only `python3.12*` is excluded.
- **openssl-libs, glibc, kernel, systemd**: updated with the OS. However PostgreSQL, HAProxy and
  PgBouncer use them. A new library does not take effect until the process restarts.
  For this reason the OS update is also done **in cluster order and with a restart** (section 8).
- **chrony**: updated with the OS. The clock is critical for Patroni (a backward clock step of more than
  about 10 s on the leader makes the leader reset). After the update `chronyc tracking` is checked.

## 7. Component (stack) update - group by group

> **WARNING:** The operations in this section (`patroni`/`postgresql18` package update, `patronictl restart`,
> `patronictl switchover`, restarting an etcd member, `haproxy`/`keepalived`/`pgbouncer`
> update) restart services; their effects are in the "Effect" column of the table (dropped connections,
> about 1.5 s write interruption, 6-9 s VIP move; writes stopping if done in the wrong order). Do not
> run them on a live system without approval.

| Group | Packages updated together | Order | Effect |
|---|---|---|---|
| Patroni | `patroni`, `patroni-etcd`, `python3.12*`, `py-consul`, `python3-ydiff`, `python3-psycopg2` | Replicas one by one, then switchover, then the old leader | PostgreSQL restarts on every node; switchover is about 1.5 s of write interruption |
| PostgreSQL minor version | `postgresql18*`, `pgaudit_18` (the extension at the same time as the server) | Replicas first (`patronictl restart`), switchover, old leader | Same |
| etcd | `etcd` | First `etcdctl snapshot save`; members one by one: update the package, then `systemctl restart etcd` (the package does not restart the service; the member keeps running the old binary), `etcd-health` 3/3 at every step | No outage in the correct order; if two members are down at the same time writes stop. On trouble: [etcd-aksaklik-giderme-proseduru.md](etcd-aksaklik-giderme-proseduru.md) |
| pgBackRest | `pgbackrest` | Backup server and all DB nodes within a short interval | With a version mismatch archive push fails and WAL accumulates. On a shared backup server the other clusters are affected too |
| Load balancer | `haproxy`, `keepalived`, `pgbouncer` | First the LB that is NOT the VIP owner, then the VIP owner | Connections on that LB drop; VIP move 6-9 s |

**The PgBouncer update is done with a playbook:** after changing the `pgbouncer` value in `pkg_version_pins`, run
`ansible-playbook playbooks/24-pgbouncer-guncelle.yml -e pgbouncer_guncelle_onay=EVET`. One load balancer at a time, the
one without the VIP first; before the VIP owner the peer is checked to be ready, and after each server the four services
and both pools are checked to run the new binary. An ordinary `02-haproxy.yml` run does not change the installed version;
if the pin differs it stops without changing anything. Reason: when the package is updated the RPM scriptlet restarts the
write pool immediately, while the read pool (`pgbouncer-ro`) keeps running the old binary; seen in the laboratory when
upgrading from 1.25.2 to 1.26.1. The pin is written limited to the PGDG build (`"1.26.*PGDG"`): if EPEL offers the same
version, a plain `"1.26"` selects the EPEL build.

> **WARNING:** `24-pgbouncer-guncelle.yml` restarts the write and read pools once on each load balancer; open client
> connections on that server are dropped. Laboratory measurement: the port refused new connections for less than 0.4 s
> per pool; the effect of dropped connections on applications was not measured. Do not run it on a live system without approval.

A series change (for example etcd 3.7 to 3.8, PostgreSQL 18 to 19) is outside the scope of this table:
first it is verified in the laboratory, then `pkg_version_pins` and `expected_pkg_major_versions` are updated together and a new
project release is cut. `dnf install <new series>` is not done by hand on a server.

## 8. Update order (the same for OS and stack)

```
 ┌──────────────────────────────┐
 │ 0. Pre-check                 │  patronictl list: all members streaming, lag low
 │                              │  etcd-health 3/3, last backup successful
 └──────────────┬───────────────┘
                ▼
 ┌──────────────────────────────┐
 │ 1. Backup server             │  archive push waits in the queue for a short time
 └──────────────┬───────────────┘
                ▼
 ┌──────────────────────────────┐
 │ 2. LB: NOT the VIP owner     │
 └──────────────┬───────────────┘
                ▼
 ┌──────────────────────────────┐
 │ 3. LB: VIP owner             │  VIP moves to the peer (6-9 s)
 └──────────────┬───────────────┘
                ▼
 ┌──────────────────────────────┐
 │ 4. Replica 1                 │──┐
 └──────────────┬───────────────┘  │ GATE after every node:
                ▼                  │  - node came back over SSH
 ┌──────────────────────────────┐  │  - patroni, etcd running
 │ 5. Replica 2                 │──┤  - member streaming, lag below threshold
 └──────────────┬───────────────┘  │  - etcd 3/3
                ▼                  │  do NOT move on before the gate passes
 ┌──────────────────────────────┐  │
 │ 6. switchover -> old leader  │──┘  the leader is read AGAIN at every step
 └──────────────┬───────────────┘
                ▼
 ┌──────────────────────────────┐
 │ 7. Final state               │  13-stack-manifest / PKG-01: no series drift
 └──────────────────────────────┘
```

Rule: **one node** at a time in a cluster. If two DB nodes are down at the same time the etcd
majority (2/3) is lost and the cluster stops writing.

## 9. Points to watch (short list)

1. No package operation is started on the leader without a switchover (section 6.2, reason 1).
2. The OS update and the stack update can be done **in the same maintenance window, on the same node,
   one after the other**, but as **separate dnf transactions**.
3. Stack packages are updated as a group (section 7); `dnf update patroni` is not run on its
   own, `patroni-etcd` and the Python 3.12 modules come together.
4. The pgBackRest version is kept the same on the backup server and on all clients.
5. Series confirmation after the update: `13-stack-manifest.yml` or PKG-01 in the health report.
6. The kernel command line (`/proc/cmdline`) must be preserved after the reboot.
7. `dnf-automatic` is not installed on the cluster servers (verified in the laboratory) and is not to be installed.
8. For services that still use the old version of an updated library, see the warning in section 11.

## 10. Load and scale (400 - 2000 VMs)

A cluster is 6 VMs. Within a cluster the work is serial (one node at a time). Concurrency across clusters
is kept to what **the repository server (Satellite/mirror) can carry**.

| VM count | Cluster count (6 VMs) | Number of waves with 20 clusters per wave | Maximum VMs downloading from the repository at once |
|---|---|---|---|
| 400 | 67 | 4 | 20 |
| 1000 | 167 | 9 | 20 |
| 1400 | 234 | 12 | 20 |
| 2000 | 334 | 17 | 20 |

- 20 clusters per wave is a **starting recommendation**. The load on the repository server and the
  duration per node were **not measured**; they should be measured first in the laboratory, then on a small test
  group, and the wave size set from the measurement.
- The total download is about "VM count x (repository metadata + package size)"; they are not started
  in the same hour, and the repository server load is watched between waves.
- Order: first the laboratory, then a small test group, then the waves. Mixed versions are assumed: while a wave is in progress some
  clusters are on the old version and some on the new one; this is not a problem as long as each cluster
  is consistent within itself.

## 11. Commands that can generate load (warning)

| Command | Effect | Note |
|---|---|---|
| `dnf update` | Repository metadata download (network), CPU and disk IO during the RPM transaction | Impact not measured; one node within a cluster, waves across clusters |
| `needs-restarting -s` and `needs-restarting` without options | Reads the `/proc/<pid>/smaps` file of every process. On large-memory processes (PostgreSQL backends, shared memory) it takes `mmap_lock` in the kernel and walks the page tables; it can produce spikes and latency | **Impact unknown.** Verified in the `dnf-plugins-core` 4.3.0 code. Must not be run on DB nodes |
| `needs-restarting -r` | Reads only the RPM database | Light; does not read smaps |
| `etcdctl snapshot save` | One-off disk write the size of the etcd database | 0.06 seconds in the lab on a database under 1 MB; impact on a large database unknown |
| `pgbackrest backup` (extra backup before the update) | Heavy disk and network IO | Not run unless needed; success of the last scheduled backup is sufficient |
| `sos report --all-logs` | Slowness and momentary freezes caused by smaps reading were experienced | Not used as update evidence |

## 12. Known limitations

- **Only PgBouncer has a playbook for the stack update** (`24-pgbouncer-guncelle.yml`). For the other components
  the table in section 7 and ADMIN-HANDBOOK 17.2 / 17.4
  are applied by hand. Security patches of the excluded packages (e.g. python3.12 Important advisories)
  wait until this update is done.
- **The stack exclusion is applied only inside `19-kontrollu-yama.yml`** (`yama_yigin_haric`);
  the playbook summary prints the number of packages "left for the stack". There is no permanent lock on
  the server: a `dnf update` run by hand without the exclusions does not benefit from this protection
  (sections 6.1 and 6.2, reason 7).
- **The scan for services still using an old library is off by default**
  (`yama_servis_taramasi: false`) and, even when enabled, never runs on DB nodes, because
  `needs-restarting -s` reads the smaps file of every process (section 11). On DB nodes only the
  result of `needs-restarting -r` (is a reboot required) is reported.
- **The permanent safeguard in the project code covers project files only.** The pitfall checker
  (`tools/ansible-tuzak-denetle.py`) checks playbooks and roles with rules T15 (`needs-restarting` without
  -r) and T16 (whole-system dnf without exclusion); it does not check commands typed by hand on a server.
- **The repository server load and the duration per node have not been measured** (section 10); the wave
  size is a starting recommendation.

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

<!-- takma-ad-eki: son -->
