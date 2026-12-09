# Release - patroni-kurulum

**English** | [Türkçe](SURUM.md)

**Version:** v2.6.1 | **Date:** 2026-12-09 | **Support:** destek@akyuz.tech

This is the first public release of the project. See
[CHANGELOG.md](CHANGELOG.md) for its contents.

## Verified stack

This release was installed from scratch and verified in the lab with the
following package set (RHEL 9.8, x86_64, PGDG repositories).

| Component | Pinned series | Installed version |
|---|---|---|
| PostgreSQL | 18 | 18.6 |
| Patroni | 4 | 4.1.5 |
| etcd | 3.7 | 3.7.2 |
| pgBackRest | 2 | 2.59.1 |
| HAProxy | 3.4 | 3.4.6 |
| Keepalived | 2.4 | 2.4.3 |
| PgBouncer | 1.26 | 1.26.1 |
| Operating system | - | kernel 5.14.0-687.60.1.el9_8, systemd 252, chrony 4.8, PCP 6.3.7 |

Critical components are pinned at **series level** with `pkg_version_pins`: a
series means "the newest of that series", so security fixes keep arriving.
Changing a series is a deliberate decision; `pkg_version_pins` and
`expected_pkg_major_versions` are updated together. Any drift is reported on
every run by the `PKG-01` health check; `13-stack-manifest.yml` writes the
exact installed versions to `/etc/patroni-kurulum/stack.json` on every node.

Control node: `ansible-core` 2.16; vendored collections `community.general`
11.4.10, `ansible.posix` 1.6.2, `community.crypto` 2.26.9.

## Lab measurements (v2.6.0)

Measured on small virtual machines with an idle cluster. They are **not valid**
for your hardware and load; measure in your own environment
(`14-kesinti-olcumu.yml` - it deliberately interrupts the cluster and needs a
maintenance window).

| Scenario | Write outage seen by a client |
|---|---|
| Planned switchover | 3.58 s |
| Process crash (postmaster `kill -9`) | 4.04 s |
| Leader reboot | 18.81 s |
| Clock stepped back on the leader | 22.60 s |
| Power cut at the hypervisor | 20.57 s |

The full installation chain (`patroni-infra-kur.yml`) completed unattended on
six servers in 61 minutes with `failed=0`. The out-of-memory, etcd restore and
backup restore drills passed.

## Highlights of this release

- pgBackRest stanza identity gates: if the stanza in the repository belongs to
  another cluster, the installation stops before the cluster is created
  (read-only check).
- SELinux policy store exclusion against audit record floods.
- Approved-change marker for AIDE and one-server-at-a-time scanning.
- Local logging no longer stalls while the central syslog server is down
  (`queue.timeoutEnqueue="0"`).
- Target pre-check before any file is written when registering in Grafana.
- pmproxy watchdog (default **off**).
- Leader record service (default **off**).

## Known limitations

- **A node returning to an idle cluster** may stay in `starting` for a while.
  Guidance: system administrator handbook 18.16e. The nudge feature
  of the leader record service has not been tested in a real wait.
- **The first run may shrink the hugepages pool**; it converges on the
  second run.
- **pmproxy** may crash after long uptime because of a context leak (upstream
  bug); the watchdog service is optional.
- **pgBackRest first-bootstrap warning (cosmetic):** the first replica is
  created before backups are configured, so a `pg1-path` warning may appear; it
  has no functional effect.
- The project has only been tested in lab environments. Its behaviour on
  large-memory, heavily loaded systems, in particular the load of the
  collection and measurement steps, has **not been measured**. See README,
  "Operations that load or interrupt a running system".
- Only the RHEL 9 family is supported.

## Release policy

Version numbers follow [SemVer](https://semver.org/). Development continues on
`main`; published releases are tagged (`v2.6.0`).
