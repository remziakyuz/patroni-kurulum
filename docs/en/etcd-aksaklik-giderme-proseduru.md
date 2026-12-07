# etcd troubleshooting procedure (during an update)

**English** | [Türkçe](../tr/etcd-aksaklik-giderme-proseduru.md)

**Version:** v2.6.0 (2026-12-08) | **Support:** destek@akyuz.tech

Prepared by: Linux Support Team

## 1. Purpose and scope

This document explains what to do if a problem occurs in the etcd service while the Patroni cluster
is being updated (operating system patching, a component update, or a configuration change made with
Ansible): how the problem is noticed, how to tell which scenario it is, and how each scenario is
resolved.

Scope: the 3-member etcd cluster installed by this project (etcd 3.7 series, one member on each
database node, over the cluster network, TLS enabled, Patroni in synchronous quorum mode). The
update itself is described in
[patroni-mimari-ve-guncelleme-rehberi.md](patroni-mimari-ve-guncelleme-rehberi.md) and in
`ADMIN-HANDBOOK.md` section 17; this document covers only the "a problem occurred in etcd" case.

In the examples the node names are written as `patroni01`, `patroni02`, `patroni03`, the cluster
network addresses as `10.20.0.54`, `10.20.0.55`, `10.20.0.56`, and the cluster name
(`patroni_scope`) as `pg-cluster`. The etcd member name is the full name of the node as set at
installation (example: `patroni01.example.com`); in commands the `name` value in
`/etc/etcd/etcd.conf` and the name in the `etcd-members` output are used exactly as they are.

> **WARNING:** Some of the resolution steps in this document stop a service, change etcd membership
> or move the data directory aside. The effect of each step is written by name in the table in
> section 3 and at the beginning of the related scenario. The detection steps (section 6) are
> read-only and light. Do not run the resolution steps on a live system without approval.

**Verification status:** Every command and every scenario in this document was actually applied on
the laboratory cluster on 2026-12-08; the failures were produced deliberately and the resolution
steps were run from start to finish. Environment: 3 database nodes, etcd 3.7.4, Patroni 4.1.5,
PostgreSQL 18, `ttl` 20, `loop_wait` 5, `retry_timeout` 5, synchronous mode `quorum`. The durations
in this document were measured in this environment with a small etcd database (under 1 MB); they
may differ in another environment. No untested method has been included in this document;
situations that could not be tested are listed in section 12 as "outside this document".

## 2. Basic rules

An etcd cluster serves as long as the majority of its members are running. In a 3-member cluster
the majority is 2.

| Running members | etcd state | Patroni and database (laboratory measurement) |
|---|---|---|
| 3 / 3 | Healthy | Normal |
| 2 / 3 | Works, no spare is left | Normal, no interruption. If one more member goes, writes stop |
| 1 / 3 or 0 / 3 | No majority, etcd does not respond | The leader demotes itself to read-only after about 12 seconds. Writes stop, reads continue. PostgreSQL data is not harmed |

Therefore the rules are:

1. **Stop the update.** The moment a problem is seen in etcd, do not move on to the next node. If
   the playbook stopped by itself it is not restarted; if you are proceeding by hand the next
   command is not given.
2. **Do not touch the healthy members.** While one member is faulty, no `systemctl restart etcd`,
   package update or reboot is done on a second member.
3. **Detection first, intervention after.** Until the read-only commands in section 6 have
   determined which scenario it is, no service is restarted, no member is removed, no directory is
   moved.
4. **The data directory is not deleted, it is moved aside outside `/var/lib/etcd`.** If the
   directory is left inside `/var/lib/etcd` under another name, etcd writes the warning "found
   invalid file under data directory" at every start; therefore it is moved to a name such as
   `/var/lib/etcd-member.onceki-<date>`. The decision to delete is made separately after the
   problem is closed.
5. **The data directory is not emptied before the member is removed.** If a member that has not
   been removed from the cluster is started with an empty directory, etcd crashes
   (`tocommit(...) is out of range [lastIndex(0)]`) and enters a restart loop. The correct order is
   in section 7.5.
6. **Cleanup is done after every failed start attempt.** An attempt can leave a partial `member`
   directory behind and the service unit can hit the start limit. Before trying again,
   `systemctl reset-failed etcd` is run and the partial directory is moved aside.
7. **Patroni is not restarted on the leader.** An etcd problem is not solved by restarting Patroni.
   When etcd comes back Patroni recovers by itself (measurement: within 1 second).
8. **Evidence is taken without delay.** Before intervening, the `journalctl -u etcd` output is
   saved to a file (section 10).

## 3. Commands that can produce load or an interruption

Every command that appears in this document and can affect the system is listed below. The
measurements belong to the laboratory environment in section 1; with a large etcd database or a
slow disk the durations get longer.

| Command | Effect | Laboratory measurement |
|---|---|---|
| `systemctl restart etcd` (single member) | That member drops out of the cluster and returns. If it is the raft leader a new leader is elected | Member healthy in 1.2 to 3.9 seconds. The Patroni leader kept the lock, writes were not interrupted |
| `systemctl stop etcd` (second member) | The majority is lost, writes stop | The leader dropped to read-only after 12 seconds |
| `etcdctl member remove`, `member add` | Changes etcd membership permanently. A wrong ID removes a healthy member | In a 3-member cluster, removing and adding one member took under 1 second, no interruption |
| `etcdctl member add` (to a single-member cluster, without `--learner`) | The cluster counts as 2 members, there is no majority until the new member starts, writes stop | Observed. This is why `--learner` is used in section 7.6 |
| `mv /var/lib/etcd/member ...` | The etcd data of that member is taken out of service. It is a rename on the same file system | Produces no IO |
| `etcdctl defrag` | That member holds requests for the duration of the defrag | 0.06 seconds per member on a small database; no write interruption was seen on the raft leader either. Effect on a large database is unknown |
| `etcdctl compact` | Deletes old revisions irreversibly | 0.04 seconds |
| `etcdctl snapshot save` | One-time disk read and write of the size of the etcd database | 0.06 seconds (database under 1 MB). Effect on a large database is unknown |
| `etcdutl snapshot restore` | Writes the snapshot into an empty data directory | Under 1 second |
| `force-new-cluster: true` (etcd.conf) | Builds a new cluster from a single member, deletes the membership of the other members | Single-member cluster ready in 6 seconds |
| `systemctl stop patroni` | PostgreSQL stops on that node (including reads) | Only in sections 7.7 and 7.8, while writes are already interrupted |
| `dnf downgrade etcd`, `dnf history undo` | The package changes; repository metadata download, CPU and disk IO | 10 seconds. The package does not restart the service |
| `ansible-playbook playbooks/01-patroni.yml --tags etcd` | If the configuration changes it restarts the members one after another | Members 5 seconds apart; no interruption. If a member is unhealthy it stops without changing anything |
| `nmcli device connect <interface>` | Brings the cluster network interface up | Member healthy in 1 second |
| `tools/olay-kanit-topla.sh` | Log reading, copying and compression on every node (disk read, CPU) | 22 seconds in total on 3 nodes for the last 1 hour. Effect over a wide range is unknown |
| `playbooks/18-etcd-geri-yukleme-tatbikati.yml` | Takes a snapshot on one node, restores it into a temporary directory | 7 seconds. Does not touch the running cluster |
| `journalctl -u etcd --since ...` | Reads the journal files | Give a narrow range (example: the last 2 hours). Effect over a wide range is unknown |
| `sos report --all-logs` | Reads the `/proc/<pid>/smaps` file of every process; on large-memory PostgreSQL processes it takes `mmap_lock` in the kernel. Slowness and momentary freezes were experienced | Not used |

In this document `du`, wide directory scans with `find`, tools that read `/proc/<pid>/smaps` and
`needs-restarting -s` are not used.

## 4. Moments when an update touches etcd

| Update job | Effect on etcd | Sign of a problem |
|---|---|---|
| `19-kontrollu-yama.yml` (operating system patching) | While the database node reboots, the etcd member on that node shuts down and starts. Because the `etcd` package is excluded the version does not change | The "Son kapı" (final gate) task fails after 40 attempts (about 7 minutes) |
| etcd package update (within the same series) | The package changes but **the service does not restart**: the member keeps running with the deleted old binary. The new binary comes into effect only with `systemctl restart etcd` | `rpm -q etcd` shows the new version, the VERSION column of `etcd-status` shows the old version |
| Patroni group update | Does not touch the etcd service | etcd 3 / 3, `waiting on etcd` in the Patroni log (section 7.8) |
| Ansible run (`01-patroni.yml`, `patroni-infra-kur.yml`) | If `/etc/etcd/etcd.conf` or the service unit changes, the `restart etcd` handler restarts the members one after another | The health gate task fails or the handler writes `RESTARTED_UNHEALTHY` / `DURDU` |

**Package behavior (tested):** With 3.7.4 installed, the package was downgraded to 3.7.3; the
service did not restart, the process kept running with `/usr/bin/etcd (deleted)`. When restarted,
the member joined the cluster with 3.7.3; 3.7.3 and 3.7.4 members ran healthy together. Therefore
an etcd update is two steps on every member: update the package, then `systemctl restart etcd`,
then `etcd-health` 3 / 3.

**Protections in the Ansible run (tested):** Before changing a file on a running member, the etcd
role checks that all endpoints are healthy; if not, it stops without changing anything. The handler
also makes the same check before restarting each member: if a member comes back unhealthy, the
following members are not restarted
(`DURDU: kumede sagliksiz uc nokta var; bu uye yeniden baslatilmadi` - STOPPED: there is an
unhealthy endpoint in the cluster; this member was not restarted). A restart that was left
unfinished is marked with the file `/run/etcd-yeniden-baslatma-bekliyor`; the run after the problem
is resolved completes the remaining members. The gate is turned off only deliberately:
`-e etcd_saglik_kapisi=false`.

A series change (example: from 3.7 to 3.8) is outside the scope of this document
(`ADMIN-HANDBOOK.md` section 8.7).

## 5. How an etcd problem is reflected in Patroni (measurements)

Patroni connects to all three etcd endpoints. The local etcd member stopping does not stop Patroni
on that node; Patroni continues through the other two members.

| etcd state | Patroni log and `pt-list` | Database service |
|---|---|---|
| A single member stopped or restarted | `Request to server ... failed`, followed by `Selected new etcd server`. `pt-list` does not change | No interruption |
| The member that is the raft leader restarted | The same messages | No interruption, the leader did not change |
| The cluster network of one member was cut (service running) | `EtcdConnectionFailed('No more machines in the cluster')` on that node | The cluster is not affected. Reads continue on the replica on that node |
| No majority | On the leader `demoting self because DCS is not accessible and I was a leader`. `pt-list`: `Etcd3Error: Etcd is not responding properly` | Writes stopped 12 seconds after the majority was gone. On the leader reads were also interrupted for 1.6 seconds (PostgreSQL was reopened as a replica), then reads continued. On the replicas reads were never interrupted |
| The majority came back | `promoted self to leader because I had the session lock` | Writes came back within 1 second. The same node remained leader, the timeline increased by one |
| NOSPACE alarm (etcd closed to writes) | In every loop `ERROR: <ResourceExhausted error: 'etcdserver: mvcc: database space exceeded', code: 8>` | **The current leader keeps writing** (observed for 2 minutes). However a switchover is rejected (`failed to write failover key into DCS`) and if the leader goes down **a new leader cannot be elected** (it could not be elected for 45 seconds) |

`failsafe_mode` is off in this project: the leader demoting itself to read-only on loss of majority
is deliberate behavior (`ADMIN-HANDBOOK.md` section 7).

## 6. Detection

All of the commands in this section are read-only and light. They are run on a database node, in
an interactive session (aliases loaded).

### 6.1 The playbook's own signs

| Sign | Meaning |
|---|---|
| The task `Ön kapı: küme sağlıklı (...)` (pre gate: cluster healthy) fails | The cluster is unhealthy before the node is touched. Nothing has changed on that node yet |
| The task `Son kapı: üye streaming + ... + etcd tam` (final gate: member streaming + ... + etcd complete) fails | The node was processed but the cluster did not recover. The problem is most probably on the node that was just processed |
| The task `etcd - sağlık kapısı (çalışan üyede tüm uç noktalar sağlıklı olmalı)` (etcd - health gate: on a running member all endpoints must be healthy) fails | A member is unhealthy; the role did not change any file |
| `RESTARTED_UNHEALTHY: 60s içinde sağlıklı olmadı` (did not become healthy within 60s) in the `restart etcd` handler | That member restarted but did not become healthy |
| `DURDU: kumede sagliksiz uc nokta var; bu uye yeniden baslatilmadi` (STOPPED: there is an unhealthy endpoint in the cluster; this member was not restarted) in the `restart etcd` handler | This member was not touched because the previous member came back unhealthy |

### 6.2 First look (5 minutes)

```bash
# 1. Health of the members: one line per endpoint (HEALTH column)
etcd-health

# 2. Member status: VERSION, DB SIZE, QUOTA, IS LEADER, RAFT INDEX and ERRORS columns
etcd-status

# 3. Member list: ID, STATUS, NAME, PEER ADDRS, IS LEARNER columns
etcd-members

# 4. Is there an alarm (empty output: no alarm)
etcdctl --endpoints="$ETCD_ENDPOINTS" alarm list

# 5. How Patroni sees the cluster
pt-list

# 6. Service and last log lines on the problem node
systemctl status etcd --no-pager
journalctl -u etcd -n 100 --no-pager
journalctl -u patroni -n 50 --no-pager
```

The etcd log is in JSON format and, because the default level is `warn`, it normally writes very
few lines. The cause of an error is read from the `"level"`, `"msg"` and `"error"` fields of the
line:

```bash
journalctl -u etcd --since "30 minutes ago" --no-pager | grep -E '"level":"(error|fatal|panic)"'
```

At every shutdown the service writes `http: Server closed` and
`use of closed network connection` lines at the `"level":"error"` level; these are ordinary, not a
failure.

If the commands wait without responding, query the endpoints one by one:

```bash
for ep in https://10.20.0.54:2379 https://10.20.0.55:2379 https://10.20.0.56:2379; do
  etcdctl --endpoints="$ep" --dial-timeout=3s --command-timeout=5s endpoint status --write-out=table
done
```

The aliases are loaded only in an interactive session. In a script or in the `ssh node command`
form the certificate flags are given explicitly:

```bash
etcdctl --endpoints=https://10.20.0.54:2379,https://10.20.0.55:2379,https://10.20.0.56:2379 \
  --cacert /etc/etcd/tls/ca.crt --cert /etc/etcd/tls/server.crt --key /etc/etcd/tls/server.key \
  endpoint health --write-out=table
```

In an interactive session the variables `ETCDCTL_CACERT`, `ETCDCTL_CERT`, `ETCDCTL_KEY` are already
defined. If the flags are also given in the same session, etcdctl stops with the error "conflicting
environment variable is shadowed by corresponding command-line flag". This error is not an etcd
failure: remove the flags.

### 6.3 How to read the output (real outputs that were seen)

| What is seen | Meaning | Section |
|---|---|---|
| `etcd-health`: one endpoint `connection refused` or `unhealthy`, the other two `healthy` | Single member problem | 7.1 through 7.5 |
| `etcd-health`: all three endpoints `unhealthy: failed to commit proposal: context deadline exceeded`; a single endpoint shows `etcdserver: no leader` in the ERRORS column of `endpoint status`; `member list` and `alarm list` give `context deadline exceeded` | Loss of majority | 7.6 |
| `etcd-health`: all three endpoints `unhealthy: failed to commit proposal: Active Alarm(s): NOSPACE`; `alarm list`: `memberID:... alarm:NOSPACE` | etcd closed to writes | 7.4 |
| The VERSION column of `etcd-status` differs from `rpm -q etcd` | The package was updated, the service was not restarted | 7.2 |
| On one node the service is `active`, but the endpoint of that node gives `connection refused`; `ss -ltnp` shows only `127.0.0.1:2379` | The service unit drop-in file (`override.conf`) is not in effect | 7.1 |
| On one node the service is `active`, the local `endpoint status` ERRORS shows `etcdserver: no leader`, the other two members are healthy | The cluster network of that node is cut | 7.3 |
| etcd 3 / 3 healthy, on one node Patroni writes `waiting on etcd`, `pt-list` shows that member as `stopped` | The problem is on the Patroni side | 7.8 |

### 6.4 Decision flow

```
                 ┌──────────────────────────────┐
                 │ Stop the update              │
                 │ etcd-health, etcd-status,    │
                 │ alarm list, pt-list          │
                 └──────────────┬───────────────┘
                                ▼
                 ┌──────────────────────────────┐   yes    ┌───────────────────────┐
                 │ NOSPACE alarm present?       ├─────────►│ 7.4 closed to writes  │
                 └──────────────┬───────────────┘          └───────────────────────┘
                                │ no
                                ▼
                 ┌──────────────────────────────┐
                 │ How many members healthy?    │
                 └───┬───────────┬──────────┬───┘
                 3/3 │       2/3 │          │ 1/3 or 0/3
                     ▼           ▼          ▼
     ┌───────────────────┐ ┌──────────────────────┐ ┌──────────────────────────┐
     │ Does Patroni see  │ │ Service running on   │ │ 7.6 loss of majority     │
     │ etcd?             │ │ the problem member?  │ │ first bring members back │
     └───┬───────────┬───┘ └───┬──────────────┬───┘ └────────────┬─────────────┘
     yes │        no │      no │          yes │                  │ they do not come
         ▼           ▼         ▼              ▼                  ▼
   ┌──────────┐ ┌─────────┐ ┌──────────────┐ ┌────────────┐ ┌──────────────────┐
   │ 8 exit   │ │ 7.8     │ │ 7.1 does not │ │ 7.1 drop-in│ │ 7.6 from a single│
   │ gate     │ │ Patroni │ │ start (cause │ │ file or    │ │ member, 7.7 from │
   │          │ │ side    │ │ table),      │ │ 7.3 network│ │ a snapshot or an │
   │          │ │         │ │ 7.2, 7.5     │ │ cut        │ │ empty cluster    │
   └──────────┘ └─────────┘ └──────────────┘ └────────────┘ └──────────────────┘
```

## 7. Scenarios and their resolutions

After every scenario the exit gate in section 8 is applied. The update is not resumed before the
gate is passed.

### 7.1 The etcd service does not start, or starts wrongly, on a single member

**Symptom:** The endpoint of one node is unhealthy, the other two members are healthy. The database
service is working.

**First:** The cluster is working, there is no need to hurry. The other two nodes are not touched.
The cause is read from the log of the problem node:

```bash
systemctl is-active etcd
journalctl -u etcd -b --no-pager | grep -E '"level":"(error|fatal|panic)"' | tail -n 10
systemctl cat etcd --no-pager | grep ExecStart
ss -ltnp | grep etcd
```

Each of the causes below was produced deliberately in the laboratory, the log message was taken
from there and the resolution was applied:

| Seen in the log or on the system | Cause | Resolution |
|---|---|---|
| `"msg":"failed to verify flags","error":"error converting YAML to JSON: yaml: line N: ..."` | `/etc/etcd/etcd.conf` is broken | The file is corrected or rewritten with the role (the command below) |
| The service is `active`, but it listens only on `127.0.0.1:2379` and `127.0.0.1:2380`; the directory `/var/lib/etcd/default.etcd` has been created; there is no `--config-file` in the `systemctl cat etcd` output | The service unit drop-in file `/etc/systemd/system/etcd.service.d/override.conf` is missing or not in effect. etcd has started as a separate, empty, single-member cluster without reading the configuration file | `systemctl stop etcd` on that node; then the role is run for that node only (the command below): it writes the drop-in file back and starts the service. Afterwards the directory `/var/lib/etcd/default.etcd` is moved aside outside `/var/lib/etcd`. If it is run without stopping the service, the role stops at the health gate |
| `"msg":"creating peer listener failed","error":"open /etc/etcd/tls/server.key: permission denied"` | The key file permission is broken | Correct permissions: `server.key` `0640 root:etcd`, `server.crt` and `ca.crt` `0644 root:etcd`. `chmod 640 /etc/etcd/tls/server.key; chown root:etcd /etc/etcd/tls/server.key` |
| `"msg":"bootstrap failed","error":"cannot access member directory: open /var/lib/etcd/member/.touch: permission denied"` | The data directory ownership is broken | `chown -R etcd:etcd /var/lib/etcd/member` (etcd data is small) |
| `"msg":"creating peer listener failed","error":"listen tcp <address>:2380: bind: address already in use"` | The port is held by another process | The process is found with `ss -ltnp` and stopped |
| `panic: tocommit(N) is out of range [lastIndex(0)]. Was the raft log corrupted, truncated, or lost?` and a restart loop | The data directory was emptied without the member being removed from the cluster, or the data was lost | Section 7.5 |
| `"msg":"listener failed","error":"server is stopping"`, `initial-cluster-state: new` in `/etc/etcd/etcd.conf` and the data directory is empty | A member with an empty directory is trying to build a new cluster | The value is set to `existing`, then section 7.5 |

The value `initial-cluster-state: new` causes no problem while the data directory is in place (etcd
ignores it, the member starts in the ordinary way); it is harmful only when the data directory is
empty.

Writing the configuration file or the drop-in file back with the role (on that node only):

```bash
# First look at what will change (changes nothing)
ansible-playbook playbooks/01-patroni.yml --tags etcd --limit '<node>,localhost' --check --diff

# Apply: only the member on this node restarts
ansible-playbook playbooks/01-patroni.yml --tags etcd --limit '<node>,localhost'
```

After the cause is resolved:

```bash
systemctl reset-failed etcd
systemctl start etcd
etcd-health
```

> **WARNING:** `systemctl start etcd` - if it is tried repeatedly before the cause is resolved, the
> service unit hits the start limit (subsequent attempts fail immediately) and a partial `member`
> directory can remain in an empty data directory. `systemctl restart etcd` is not run on healthy
> members. `ansible-playbook ... --tags etcd` - if a file changes it restarts that member. Do not
> run on a live system without approval.

### 7.2 Version problem after an etcd package update

**Symptom:** The members show different versions, or the updated member is not running with the
expected version.

**Check:**

```bash
# Installed package (on every node)
rpm -q etcd

# Running version: the VERSION column shows the binary each member is running at that moment
etcd-status

# Is the process running with the old (deleted) binary
ls -l /proc/$(systemctl show etcd -p MainPID --value)/exe
```

| Situation | Meaning | Resolution |
|---|---|---|
| `rpm -q` shows the new version, `etcd-status` shows the old version; the `exe` line ends with `(deleted)` | The package was updated, the service was not restarted. This is the expected situation with this package | `systemctl restart etcd` on that member, followed by `etcd-health` 3 / 3. One member at a time |
| The members are at different versions within the same series and all are healthy | The update is half done. A mixed version (3.7.3 with 3.7.4) runs healthy | The update is continued from the member where it stopped, or the updated member is rolled back |

Rollback (within the same series; tested in the laboratory in both directions between 3.7.4 and
3.7.3):

```bash
# List the dnf transactions that changed the etcd package
dnf history list etcd

# If the last transaction is the etcd update, undo it
dnf history undo last

# The package does not restart the service: restart by hand and verify
systemctl restart etcd
rpm -q etcd
etcd-status
```

> **WARNING:** `dnf history undo` - changes the package, downloads repository metadata (network),
> produces CPU and disk IO during the RPM transaction (10 seconds in the laboratory).
> `systemctl restart etcd` - that member drops out of the cluster for 1 to 4 seconds. It is run only
> on the problem member, on one member at a time. If the old version is not in the repository the
> operation fails. Do not run on a live system without approval.

### 7.3 The member is running but cannot reach the cluster (cluster network cut)

**Symptom:** The service is `active`. On that node the local query shows `etcdserver: no leader` in
the ERRORS column; the other two members are healthy. In the etcd log of that node
`prober detected unhealthy status` and `waiting for ReadIndex response took too long`; in the
Patroni log `EtcdConnectionFailed('No more machines in the cluster')`.

**Check:**

```bash
# Is there an address on the cluster network interface
ip -4 -br addr

# What does the local member see
etcdctl --endpoints=https://127.0.0.1:2379 --command-timeout=3s endpoint status --write-out=table

# Are the peer members reachable
ping -c 3 10.20.0.54
```

**Resolution (tested):** If the cluster network interface is down it is brought up:

```bash
nmcli device status
nmcli device connect <cluster network interface>
etcd-health
```

1 second after the interface was brought up the member returned to the healthy state; neither etcd
nor Patroni was restarted. If the peers cannot be reached even though the interface is up, the
problem is in the network layer and is outside this document (section 12); as long as the other
two members stay healthy the cluster works, and no other intervention is made on that node.

### 7.4 etcd is closed to writes (NOSPACE alarm)

**Symptom:** `alarm:NOSPACE` in the `alarm list` output. `etcd-health` shows
`Active Alarm(s): NOSPACE` on three endpoints. In the etcd log
`message exceeded backend quota; raising alarm`. In the Patroni log, in every loop,
`etcdserver: mvcc: database space exceeded`.

**Effect (measured):** The current leader keeps running and writing. However, because nothing can
be written to etcd, a switchover cannot be done and if the leader goes down for any reason a new
leader cannot be elected. While the alarm continues the update is not continued and no node is
rebooted.

**Cause:** The etcd database has reached the quota limit (default 2 GB). Normally the hourly
automatic compaction and the weekly defrag prevent this.

**Resolution (tested; on a full 32 MB database it took 0.5 seconds in total, 32 MB went down to
1 MB):**

```bash
# 1. Get the current revision
REV=$(etcdctl --endpoints=https://10.20.0.54:2379 endpoint status --write-out=json \
  | python3 -c "import sys,json; print(json.load(sys.stdin)[0]['Status']['header']['revision'])")
echo "$REV"

# 2. Compact the old revisions
etcdctl --endpoints="$ETCD_ENDPOINTS" compact "$REV"

# 3. Find out the raft leader (the member whose IS LEADER column is true is left for last)
etcd-status

# 4. Defrag the members one by one: first the two members that are not leader, the leader last
etcdctl --endpoints=https://10.20.0.55:2379 defrag --command-timeout=60s
etcdctl --endpoints=https://10.20.0.56:2379 defrag --command-timeout=60s
etcdctl --endpoints=https://10.20.0.54:2379 defrag --command-timeout=60s

# 5. Disarm the alarm and verify (alarm list must give empty output)
etcdctl --endpoints="$ETCD_ENDPOINTS" alarm disarm
etcdctl --endpoints="$ETCD_ENDPOINTS" alarm list

# 6. Did the size go down, are the members healthy
etcd-status
etcd-health
```

> **WARNING:** `etcdctl defrag` - that member holds requests for the duration of the defrag. In the
> laboratory it took 0.05 seconds per member on a 32 MB database; on a database that has reached
> 2 GB its duration and effect are unknown. `etcdctl compact` deletes old revisions irreversibly.
> Defrag is not done on all members at the same time with the `--cluster` flag. Do not run on a
> live system without approval.

After the alarm is cleared Patroni recovers by itself; if there is no leader a new leader is
elected within about 12 seconds. With `systemctl is-active etcd-defrag.timer` it is checked that
the weekly timer is active.

### 7.5 The data of a single member is lost or corrupt (rebuilding the member)

**When:** The member could not be brought back in section 7.1, or there is a
`tocommit(...) is out of range` crash in the log; the other two members are healthy.

**Principle:** The broken member is removed from the cluster, the data directory is moved aside,
the member is added again and started with an empty directory. It gets the data from the other two
members by itself. In the laboratory the whole operation took under 1 second; there was no
interruption in the database service.

> **WARNING:** `etcdctl member remove` - changes the membership permanently; if a wrong ID is given
> a healthy member is removed and the cluster loses its majority (writes stop).
> `systemctl stop etcd` - the member stops. `mv /var/lib/etcd/member ...` - the etcd data on that
> node is taken out of service. The steps are applied only on the node of the broken member and
> only while the other two members are healthy. Do not run on a live system without approval.

```bash
# --- On a healthy node (example: patroni01) ---

# 1. Are the other two members healthy (both lines must say "is healthy")
etcdctl --endpoints=https://10.20.0.54:2379,https://10.20.0.55:2379 endpoint health

# 2. Read the ID and name of the broken member (ID and NAME columns)
etcd-members

# --- On the node of the broken member (patroni03) ---

# 3. Save the log as evidence, stop the service
journalctl -u etcd --since "2 hours ago" --no-pager > /root/etcd-$(hostname -s)-$(date +%Y%m%d-%H%M).log
systemctl stop etcd
systemctl reset-failed etcd

# --- On the healthy node ---

# 4. Read the ID once more, then remove the member
etcd-members
etcdctl --endpoints=https://10.20.0.54:2379,https://10.20.0.55:2379 member remove <ID>

# --- On the node of the broken member ---

# 5. Move the data directory aside outside /var/lib/etcd (no deletion; a rename)
mv /var/lib/etcd/member /var/lib/etcd-member.onceki-$(date +%Y%m%d-%H%M)
ls -A /var/lib/etcd

# 6. Is the configuration set to join the existing cluster (must be existing)
grep '^initial-cluster-state' /etc/etcd/etcd.conf

# --- On the healthy node ---

# 7. Add the member again with the same name and peer address (name: the name value in the etcd.conf file of that node)
etcdctl --endpoints=https://10.20.0.54:2379,https://10.20.0.55:2379 \
  member add patroni03.example.com --peer-urls=https://10.20.0.56:2380

# --- On the node of the broken member ---

# 8. Start the service
systemctl start etcd

# --- On any node ---

# 9. All three members must appear healthy and started (STATUS started); the member has received a new ID
etcd-health
etcd-members
```

In step 5 the `ls -A` output must be empty. In step 6, if the value is `new` it is set to `existing`
by hand.

### 7.6 Loss of majority (two or three members are not running)

**Symptom:** `etcd-health` shows `context deadline exceeded` on three endpoints. On a running
member a single endpoint query shows `etcdserver: no leader`. `pt-list` gives the error
`Etcd is not responding properly`. Writes have stopped, reads continue.

**Step 1 - Bring the members back as they are.** During an update the most likely cause of a loss
of majority is two members being down at the same time. If the data directories are in place,
starting the services is enough:

```bash
# On every node: service and data directory state
systemctl is-active etcd
ls -ld /var/lib/etcd/member

# On the stopped members
systemctl reset-failed etcd
systemctl start etcd

# When two members are up the majority is formed
etcd-health
pt-list
```

In the laboratory writes came back 1 second after two members were started; Patroni was not
touched.

**Step 2 - Resolve the cause for the members that do not start.** The table in section 7.1 is
applied for each of them. At this stage no data directory is moved aside.

**Step 3 - If the data of only one member remained intact: recovery from a single member.**

It is applied if the data of the other two members is really lost. A single-member cluster is built
with the data of the intact member (at this moment Patroni returns to writing), then the other two
members are added from scratch. Laboratory measurement: the single-member cluster was ready in 6
seconds, writes came back 1 second later, there was no new interruption during the member
additions.

> **WARNING:** `force-new-cluster: true` - builds a new single-member cluster with the data of the
> intact member and deletes the membership of the other members; if it is applied on the wrong
> member (one whose data is old) the last state of Patroni is lost. This option is written **into
> the configuration file**: if it is given on the command line in the form
> `etcd --config-file ... --force-new-cluster`, etcd ignores it and keeps waiting for its peers
> (seen in the laboratory). If `etcdctl member add` is given on a single-member cluster without
> `--learner`, there is no majority until the new member starts and writes stop again. Do not run
> on a live system without approval.

```bash
# --- On the node whose data is intact (example: patroni01) ---

# 1. Stop the service, take a copy of the data directory (etcd data is small)
systemctl stop etcd
systemctl reset-failed etcd
cp -a /var/lib/etcd/member /var/lib/etcd-member.kopya-$(date +%Y%m%d-%H%M)

# 2. Add the option to the configuration file and start the service
echo 'force-new-cluster: true' >> /etc/etcd/etcd.conf
systemctl start etcd

# 3. The member list must show a single member
etcdctl --endpoints=https://10.20.0.54:2379 member list --write-out=table

# 4. Remove the option from the file and restart the service (the option must not remain in the file)
sed -i '/^force-new-cluster: true$/d' /etc/etcd/etcd.conf
systemctl restart etcd
etcdctl --endpoints=https://10.20.0.54:2379 endpoint health
pt-list

# --- Add the second member as a learner: it does not affect the majority ---

# 5. On the intact node: add the member. Note the ETCD_INITIAL_CLUSTER line in the output
etcdctl --endpoints=https://10.20.0.54:2379 member add patroni02.example.com \
  --peer-urls=https://10.20.0.55:2380 --learner

# 6. On the second node (patroni02): move the old data aside, temporarily narrow the member list, start.
#    The initial-cluster list of the joining member must be the same as the current members of the cluster;
#    with the three-member list etcd does not start, giving the error "member count is unequal".
systemctl stop etcd; systemctl reset-failed etcd
[ -d /var/lib/etcd/member ] && mv /var/lib/etcd/member /var/lib/etcd-member.onceki-$(date +%Y%m%d-%H%M)
cp -a /etc/etcd/etcd.conf /root/etcd.conf.asil
sed -i 's|^initial-cluster: .*|initial-cluster: patroni01.example.com=https://10.20.0.54:2380,patroni02.example.com=https://10.20.0.55:2380|' /etc/etcd/etcd.conf
systemctl start etcd

# 7. On the second node: put the configuration file back to its original state (no restart needed)
cp -a /root/etcd.conf.asil /etc/etcd/etcd.conf
rm -f /root/etcd.conf.asil

# 8. On the intact node: promote the learner member to full membership (ID: from the member list output)
etcdctl --endpoints=https://10.20.0.54:2379 member list --write-out=table
etcdctl --endpoints=https://10.20.0.54:2379 member promote <ID>

# --- Add the third member (because the cluster has two members an ordinary add is enough) ---

# 9. On the intact node
etcdctl --endpoints=https://10.20.0.54:2379 member add patroni03.example.com \
  --peer-urls=https://10.20.0.56:2380

# 10. On the third node (patroni03): move the old data aside and start (the configuration does not change)
systemctl stop etcd; systemctl reset-failed etcd
[ -d /var/lib/etcd/member ] && mv /var/lib/etcd/member /var/lib/etcd-member.onceki-$(date +%Y%m%d-%H%M)
systemctl start etcd

# 11. Verify: three members started, IS LEARNER false, three endpoints healthy
etcd-members
etcd-health
pt-list
```

In step 6 the start of the second member took 10 seconds in the laboratory. If the error
`re-configuration failed due to not enough started members` appears in step 9, the previous member
has not started yet; that one is completed first.

**Step 4 - If the data of no member is intact:** section 7.7.

### 7.7 No member has data: recovery from a snapshot or from an empty cluster

**When:** The etcd data directory of all three members is unusable.

**What it brings back:** etcd holds only the cluster state of Patroni (configuration, leader lock,
member records, timeline history). PostgreSQL data is not in etcd and is not affected by this
operation; in the laboratory both paths were completed without data loss.

This section was tested with Patroni in synchronous quorum mode (`synchronous_mode: quorum`).

> **WARNING:** `systemctl stop patroni` - PostgreSQL stops on all nodes, the database service is
> interrupted entirely, including reads. `mv /var/lib/etcd/member ...` - the etcd data is taken out
> of service. `etcdutl snapshot restore` - the etcd content returns to its state in the snapshot.
> If the start order of Patroni is applied wrongly, a node that has fallen behind can become
> leader. Do not run on a live system without approval.

**Step 1 - Determine the last leader and note it down.** Without etcd `pt-list` does not work. The
reliable source is the Patroni log: the last leader is the node that wrote the following line when
the majority was lost:

```bash
# Run on every node; the node that wrote the line and has the newest timestamp is the last leader
journalctl -u patroni --since "6 hours ago" --no-pager \
  | grep "demoting self because DCS is not accessible and I was a leader" | tail -n 1
```

The timeline in the `pg_controldata` output is not used for this purpose: in the laboratory the
replicas showed an old timeline number and it was misleading. If this line is not present on any
node, do not continue; consult the support team.

**Step 2 - Stop the Patroni and etcd services on all nodes, move the etcd data aside.**

```bash
# First on the replicas, last of all on the last leader
systemctl stop patroni
systemctl stop etcd
systemctl reset-failed etcd
[ -d /var/lib/etcd/member ] && mv /var/lib/etcd/member /var/lib/etcd-member.onceki-$(date +%Y%m%d-%H%M)
ls -A /var/lib/etcd
```

The `ls -A` output must be empty; the restore requires an empty data directory.

**Step 3A - If there is a snapshot: restore.**

```bash
# Choose the snapshot and check it
ls -lh /backup/etcd-*.db
etcdutl snapshot status /backup/etcd-<date>.db --write-out=table
```

The **same** file is used on all three nodes: the chosen file is copied to the other two nodes and
it is checked with `sha256sum` that it is the same. Then on every node, with that node's own
`etcd.conf` values:

```bash
# The values are read from the configuration file of this node (name and peer address are node specific)
AD=$(awk '/^name:/{print $2}' /etc/etcd/etcd.conf)
KUME=$(awk '/^initial-cluster:/{print $2}' /etc/etcd/etcd.conf)
BELIRTEC=$(awk '/^initial-cluster-token:/{print $2}' /etc/etcd/etcd.conf)
ES=$(awk '/^initial-advertise-peer-urls:/{print $2}' /etc/etcd/etcd.conf)
echo "$AD | $KUME | $BELIRTEC | $ES"

etcdutl snapshot restore /backup/etcd-<date>.db \
  --name "$AD" \
  --initial-cluster "$KUME" \
  --initial-cluster-token "$BELIRTEC" \
  --initial-advertise-peer-urls "$ES" \
  --data-dir /var/lib/etcd

chown -R etcd:etcd /var/lib/etcd
restorecon -R /var/lib/etcd
```

The restore is done with `etcdutl`; in etcd 3.7 there is only `save` under `etcdctl snapshot`.
After that etcd is started on the three nodes one after another:

```bash
systemctl start etcd        # on the three nodes, a short interval apart
etcd-health                 # three endpoints healthy
etcd-members
```

**Step 3B - If there is no snapshot: empty cluster.** The etcd role is run from the controller.
Because no endpoint responds and the data directory is empty, the role builds a new cluster:

```bash
ansible-playbook playbooks/01-patroni.yml --tags etcd
```

When the run finishes `etcd-health` shows the three endpoints healthy and the key list empty. When
Patroni is started it writes the cluster state again; the cluster configuration is taken from the
`bootstrap.dcs` section of the `/etc/patroni/patroni.yml` file on each node.

**Step 4 - Start Patroni on the last leader first.**

```bash
# On the last leader
systemctl start patroni
pt-list
```

- In the empty cluster (3B) the last leader became leader on its own within 2 seconds.
- In the snapshot (3A) the leader lock can be stale (if the leader changed after the snapshot was
  taken it shows the old leader). Because nobody renews it, this lock drops by itself within the
  `ttl` period (20 seconds). In synchronous quorum mode the last leader **does not promote on its
  own** (in the log `following a different leader because i am not the healthiest node`); this is
  the expected situation, the key is not deleted.

**Step 5 - Start Patroni on the other nodes one by one.**

```bash
# On the second node
systemctl start patroni
pt-list                     # a leader (running) must appear

# On the third node, after the leader has appeared
systemctl start patroni
pt-list                     # two replicas streaming
```

On the snapshot path a leader was elected 2 seconds after the second node was started. The leader
is chosen from among the synchronous members whose WAL position is furthest ahead; it does not have
to be the last leader (in the laboratory the positions were equal and the node started second
became leader, there was no data loss).

**Step 6 - Check the configuration difference.**

```bash
ansible-playbook playbooks/10-dcs-guncelle.yml      # dry run: only shows the difference
```

In the laboratory, after the empty cluster path, the result was "Değişiklik yok" (no change). If a
difference appears, the decision to apply it is made separately (`ADMIN-HANDBOOK.md` section 17.5).

### 7.8 etcd is healthy but Patroni cannot reach it

**Symptom:** `etcd-health` 3 / 3, no alarm. On one node
`Failed to get list of machines from https://...:2379/v3beta` and `INFO: waiting on etcd` repeat in
the Patroni log. The Patroni service is `active`, but PostgreSQL has not started on that node;
`pt-list` shows the member as `stopped`.

**Check:**

```bash
journalctl -u patroni -n 40 --no-pager
stat -c "%a %U:%G %n" /etc/patroni/tls/*
```

**Tested cause and resolution:** The key file of Patroni cannot be read by the `postgres` user.
Correct permissions: `/etc/patroni/tls/server.key` `0640 root:postgres`, `server.crt` and `ca.crt`
`0644 root:postgres`.

```bash
chmod 640 /etc/patroni/tls/server.key
chown root:postgres /etc/patroni/tls/server.key
systemctl restart patroni
pt-list
```

> **WARNING:** `systemctl restart patroni` - PostgreSQL restarts on that node. In this scenario
> PostgreSQL is already not running on that node. If the node is the leader and is still writing,
> Patroni is not restarted; first the leader is moved to a healthy node with `pt-switchover`. Do
> not run on a live system without approval.

15 seconds after the permission was corrected and Patroni was restarted the node returned to the
`streaming` state. If Patroni cannot reach etcd even though the permissions are correct, the cause
is outside this document (section 12).

## 8. Exit gate (before returning to the update)

The update is not continued until all of the following are satisfied:

| No | Check | Command | Expected |
|---|---|---|---|
| 1 | Three members healthy | `etcd-health` | HEALTH `true` on three lines |
| 2 | A single raft leader, RAFT INDEX values equal or close, ERRORS column empty | `etcd-status` | IS LEADER `true` on a single member |
| 3 | Three members, all started, no learner member | `etcd-members` | STATUS `started`, IS LEARNER `false` on three lines |
| 4 | No alarm | `etcdctl --endpoints="$ETCD_ENDPOINTS" alarm list` | Empty output |
| 5 | Installed and running version the same on the members | `rpm -q etcd`, `etcd-status` | Same version |
| 6 | Patroni cluster healthy | `pt-list` | 1 leader `running`, replicas `streaming`, lag 0 or low |
| 7 | The leader lock exists | `etcd-leader-key` | Name of the leader node |
| 8 | Configuration in existing cluster mode, no temporary line left | `grep -E '^(initial-cluster-state|initial-cluster:|force-new-cluster)' /etc/etcd/etcd.conf` (on every node) | `existing`; three-member list; no `force-new-cluster` line |
| 9 | Services enabled at boot | `systemctl is-enabled etcd patroni` | `enabled` |
| 10 | No pending restart marker | `ls /run/etcd-yeniden-baslatma-bekliyor` | No file |
| 11 | File permissions in place | `stat -c "%a %U:%G %n" /etc/etcd/tls/* /etc/patroni/tls/*` | Keys `640`, certificates `644`; group `etcd` and `postgres` |
| 12 | No new etcd error in the last 10 minutes | `"level":"fatal"` and `panic` are searched for in the output of `journalctl -u etcd --since "10 minutes ago" --no-pager` | None |

After the gate is passed a fresh snapshot is taken (`etcd-snapshot`; 0.06 seconds in the
laboratory).

> **WARNING:** `etcd-snapshot` (`etcdctl snapshot save`) - produces one-time disk IO of the size of
> the etcd database; its effect on a large database is unknown. Do not run on a live system without
> approval.

Changes made by hand in files (permission, configuration) appear as differences in the file
integrity check (AIDE); after the incident is closed the baseline is updated with
`23-aide-taban-guncelle.yml`.

## 9. Returning to the update

1. The cause of the problem is put on record in writing (which node, which step, the first error in
   the log). If the cause is unknown the update is not continued in the same maintenance window.
2. If the cause is the update itself (example: the new package version is faulty) the remaining
   nodes are not updated; the updated node is rolled back (section 7.2) and the matter is taken to
   the laboratory.
3. If the cause is independent of the update and the exit gate has been passed, the update is
   continued from the node where it stopped. If the Ansible run was left unfinished the same
   command is run again: the pending restarts are completed, and no change remains in the next run.
4. When the update is finished the series confirmation is done:
   `ansible-playbook playbooks/13-stack-manifest.yml`.

## 10. Evidence collection

Before intervening, on the problem node:

```bash
journalctl -u etcd -u patroni --since "2 hours ago" --no-pager -o short-iso \
  > /root/etcd-olay-$(hostname -s)-$(date +%Y%m%d-%H%M).log
```

After the incident is closed, for collective evidence from all database nodes, from the controller:

```bash
tools/olay-kanit-topla.sh 2     # the last 2 hours
```

> **WARNING:** `tools/olay-kanit-topla.sh` - on every node it reads the whole journal in the given
> hour range, copies the PostgreSQL log directory and compresses it (disk read, CPU, temporary
> space). In the laboratory it took 22 seconds in total on three nodes for the last 1 hour; its
> effect over a wide range and with large logs is unknown. The nodes are processed one after
> another and at low priority. Run it not while the failure continues but after the cluster has
> recovered. `sos report --all-logs` is not used: it reads the smaps file of every process, and
> slowness and momentary freezes caused by `mmap_lock` have been experienced.

## 11. Preparation that prevents problems (before the update)

1. The update is started only if all three hold: `etcd-health` 3 / 3, `alarm list` empty,
   `pt-list` healthy.
2. Is the last snapshot fresh: `etcd-snapshot-list` (a daily file is expected on every node). If
   the etcd package is going to be updated, a snapshot is taken by hand immediately before.
3. It must have been proven recently that the snapshot can be restored:
   `ansible-playbook playbooks/18-etcd-geri-yukleme-tatbikati.yml` (does not touch the running
   cluster; 7 seconds in the laboratory).
4. Before starting the update, note which node is the leader (`pt-list`); if etcd is lost entirely
   this information can only be read from the Patroni log.
5. The one node at a time rule: while one database node is being processed, no maintenance job
   must run on the other two. The weekly defrag runs on Sunday morning between 05:00 and 08:00; the
   update is not scheduled to coincide with this interval.
6. `pt-pause` **does not** provide protection against an etcd failure: the maintenance mode is also
   kept in etcd.

## 12. What remains outside this document

Because the situations below could not be produced in the laboratory or were not tested, this
document gives no method for them. In such a situation the healthy members are not touched,
evidence is collected (section 10) and the support team is contacted.

- etcd and Patroni certificates that have expired or come from the wrong certificate authority.
- Problems caused by the etcd disk filling up and by disk latency (`slow fdatasync`, frequent
  leader changes).
- Problems caused by clock drift.
- Access problems on the cluster network that occur while the interface is up (firewall,
  switching).
- etcd series upgrade (example: from 3.7 to 3.8) and series rollback.
- Python module incompatibilities arising from a half-finished update of the Patroni package group.
- Applying section 7.7 while Patroni is in asynchronous mode (`synchronous_mode: false`): leader
  election was tested only in synchronous quorum mode.
- etcd clusters with a member count other than 3.
- Defrag, snapshot and restore durations on a large etcd database (hundreds of MB and above): the
  measurements were made with databases under 1 MB and of 32 MB.

In addition: etcd's own metrics (disk sync duration, raft leader change count) are not within the
monitoring scope; monitoring sees only the DCS access of Patroni.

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
| `etcd-snapshot-list` | etcd | `ls -lh /backup/etcd-*.db 2>/dev/null \|\| echo "Snapshot bulunamadı"` |
| `etcd-status` | etcd | `etcdctl --endpoints="$ETCD_ENDPOINTS" endpoint status --write-out=table` |
| `pt-list` | Cluster status | `patronictl -c $PATRONI_CONFIG list` |
| `pt-pause` | Leader / switchover / maintenance | `patronictl -c $PATRONI_CONFIG pause` |
| `pt-switchover` | Leader / switchover / maintenance | `patronictl -c $PATRONI_CONFIG switchover` |

<!-- takma-ad-eki: son -->
