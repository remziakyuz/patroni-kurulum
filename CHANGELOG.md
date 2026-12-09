# Changelog

**English** | [Türkçe](CHANGELOG.tr.md)

Notable changes to this project. The format follows
[Keep a Changelog](https://keepachangelog.com/) and versions follow
[SemVer](https://semver.org/).

## [Unreleased]

## [2.6.1] - 2026-12-09

### Changed

- The installation duration was added to the documents: about 65-75 minutes in total and the
  durations measured per stage (quick start, "How long the installation takes"); the README
  carries a short note.
- The default of `setup_repos` changed from `auto` to `false`: the playbooks do not touch the
  repositories, setting them up is the responsibility of the person doing the installation. If
  the packages do not resolve, the run stops without changing anything and lists the missing
  packages. Environments that want the playbooks to install the repositories must set
  `setup_repos: auto` in their inventory.
- README: the tested environment is stated explicitly (RHEL 9 with Satellite end to end;
  AlmaLinux 9 only at package resolution level; Rocky Linux 9 and Oracle Linux 9 not
  tested). Added the list of required repositories, the commands to enable them on
  AlmaLinux and Rocky, and what the playbooks do to the repositories; setting up the
  repositories is the responsibility of the person doing the installation.
- Health report: when the WAL archiver badge is `ok-gecmis-hata`, a note under the badge says
  that this is the expected state and no action is required. The explanation in the admin
  handbook was corrected to match the measurement: in a fresh installation the cluster starts
  with archiving on in stage `01` and the stanza is created in stage `08`; the attempts in
  between fail (36 and 39 attempts in the lab).
- Security report: the table "Uygulama Sürecinde Tespit Edilen ve Giderilen Sorunlar" (issues
  found and fixed during implementation) was removed. It was not read from the servers; the
  same fixed 12 rows appeared in the report of every installation.
- Health report and summary: the heading "Doğrulama Kontrolleri (v2 katalog)" became
  "Doğrulama Kontrolleri".

### Fixed

- On a server that does not use Satellite the load balancer installation stopped
  with `No match for argument: haproxy-3.4*`: the pinned haproxy and keepalived
  series live in the PGDG `pgdg-rhel9-extras` repository, which was not enabled on
  the load balancer nodes. It is enabled now, and the repository probe uses the
  pinned package names (verified in an AlmaLinux 9 container).
- When a server failed in one stage, the full installation chain (`patroni-infra-kur.yml`)
  moved on to the next stages with the remaining servers; even with all nodes down it kept
  running for minutes with only the control node and the backup server, and the real error
  scrolled out of view. There is now a check between the core stages (`asama-kapisi.yml`): if
  a server has dropped out, the chain stops before the next stage and names the servers. No
  check was placed between the monitoring, test and report stages (`04` and later); the
  behaviour there is unchanged.
- `setup_repos: false` and `setup_repos: true` had no effect, both behaved like `auto` (the
  value was converted to a boolean, so the comparison never matched). All three modes now work
  as documented.
- On a server registered directly with Red Hat (no Satellite) every second run
  removed the PGDG and EPEL repository packages. They are now removed only if the
  packages also resolve without these repositories.
- The audit log might not fit its partition: the role configured auditd to keep 10 x 100 MB
  of logs without looking at the partition size. When the log partition is smaller than that
  (example: 960 MB), free space falls below `admin_space_left` once the logs fill up and
  auditd stops the server with the default `halt` action. With the new `sec_audit_boyuta_sigdir`
  switch turned on, the role reads the space on the partition and reduces the number of logs
  (if needed also the file size and the `space_left` threshold) so that they fit, and prints a
  warning. The switch is off by default: 10 x 100 MB and `halt` are a deliberate design, and the
  default behaviour is unchanged. When the switch is on and a value changes, auditd is restarted
  once.
- The README introduction said "PostgreSQL 18 + Patroni", which suggested the version is fixed.
  It now states that the version is selected with `postgres_version` and that the project has
  been tested only with 18.

## [2.6.0] - 2026-12-08

First public release, under GPL-3.0-or-later.

### Added
- Installation and operation playbooks for a PostgreSQL 18 + Patroni 4
  high-availability cluster on RHEL 9: etcd, HAProxy, Keepalived, PgBouncer.
- pgBackRest backup and point-in-time recovery; one backup server can serve
  several clusters.
- TLS/mTLS between all components with an internal CA.
- Security hardening: SSH key-only access, firewalld zone separation, SELinux,
  AIDE, audit rules.
- PCP monitoring, optional central syslog forwarding and optional
  Grafana/Prometheus registration.
- Optional FreeIPA authentication.
- Pre-flight checks, health and installation reports, outage measurement
  playbook.
- Example inventory with `example.com` names and example addresses; secrets
  template `vault.yml.example`. Optional integrations are off by default.
- Required Ansible collections shipped in `collections/`.
- Health gate in the etcd role (`etcd_saglik_kapisi`, on by default): while a
  member is unhealthy the configuration is not changed and the other members
  are not restarted.
- etcd troubleshooting procedure: detecting and resolving an etcd problem
  during an update; every step was applied on a test cluster.
- In-use disk check for the data disk: if `pgdata_disk` is not empty (file system,
  swap, partition table, foreign LVM) the storage role stops without touching the
  disk (the counterpart of the `pgwal_disk` check).
- The `etcd-snapshot` alias was fixed: it takes the snapshot from the node's own
  endpoint (`snapshot save` failed with all endpoints) and builds the file name once.
- Document format rules: font sizes between 10 and 18 pt (document title 18);
  a code block, diagram or table that fits on one page is not split across pages;
  a diagram too wide for a portrait page is placed on a landscape page
  (`tools/odt-sayfa-duzeni.py`, checked by the quality gate).
- A table of the aliases used in each document at the end of that document
  (`tools/belge-takma-ad-eki.py`; generated from the alias template, checked by
  the quality gate).
- The language of the Turkish documents was reviewed end to end: foreign and
  in-house jargon was replaced with plain wording.
- Documentation in Turkish and English, as Markdown and ODT, with explicit
  warnings for operations that load or interrupt a running system.
