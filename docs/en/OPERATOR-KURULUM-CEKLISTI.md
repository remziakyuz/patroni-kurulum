# OPERATOR INSTALLATION CHECKLIST - Patroni PostgreSQL HA Cluster

**English** | [Türkçe](../tr/OPERATOR-KURULUM-CEKLISTI.md)

**Version:** v2.6.1 (2026-12-09) | **Support:** destek@akyuz.tech

This checklist is for an operator **with no Ansible or system knowledge** to
install the Patroni HA cluster step by step, safely. You do not need to
interpret any output: the **CHECK command** you run after each step evaluates
the result for you and prints only **`BASARILI`** (successful) or **`HATALI`**
(failed) on the screen.

---

## GOLDEN RULES - read before starting the installation

1. **Run the commands by exact copy-paste.** Do not type them by hand, do not
   change a single letter. Each grey box can be copied and pasted in one go.
2. **ONE terminal window, ONE command at a time.** Do not open a second
   window, do not start a command while another one is finishing. (For
   security the servers block connections that arrive in quick succession,
   and a false error results.)
3. You know a command has finished when **the `$` sign appears on a new line
   on the screen**. Do not press anything until you see `$`.
4. At the end of each step run the CHECK command.
   **Do NOT move on to the next step before you see `SONUC: BASARILI`** (result: successful).
5. **If you see `SONUC: HATALI` (result: failed): STOP.** Do not repeat any
   command, do not try anything on your own. Send the file named on the
   "Yapılacak" (to do) line on the screen by e-mail to **destek@akyuz.tech**
   and wait for instructions.
6. In long steps, text scrolling on the screen for minutes, coloured lines and
   waits are **normal**. Do not close the window, do not press `Ctrl+C`.
7. **Do not run any command that is not in this checklist.**

---

## TIME PLAN

| Section | Content | Estimated time |
|-------|--------|--------------|
| A | Preparation, PKI (one-time), pre-checks and operating system update (Steps 1-2b) | ~8-18 min |
| B | Installation (Steps 3-10c; including the manifest and the end-of-installation documents) | ~55-85 min |
| C | Closing and evidence collection (Step 11) | ~2 min |
| **Total** | | **~65-105 min** |

The times are the sum of the estimates in the step headings; they vary with
the hardware and with the number of packages to be updated.

Before starting the installation you must have received this information from
the person responsible for the installation: **"The servers are ready for
installation; the inventory and the password vault have been prepared."** If
you do not have this information, do not start. (Preparation steps: `QUICKSTART.md` section 1-section 3.)

---

## SECTION A - PREPARATION

> **Every step is ONE command:** `tools/operator-kontrol.sh <step> calistir`
> (`calistir` = run). The tool starts the playbook itself, writes the log of
> this run itself under the name `logs/operator-adim-<step>-<date-time>.log`,
> and gives its verdict by looking only at the log of **this run** and the
> report produced in this run. This prevents a log left over from an earlier
> run from being evaluated by mistake and a failed step from being reported as
> "BASARILI".

### [ ] STEP 1 - Open the terminal, change to the installation folder (~1 min)

Open a terminal window on the installation computer and paste this:

```bash
cd patroni-kurulum
tools/operator-kontrol.sh 0
```

**Expected:** `[ADIM 0] SONUC: BASARILI`
(For the example inventory the evidence line says `6/6 sunucuya erişildi` -
6/6 servers reached; the number is the number of servers in your inventory.)

> Note: this pre-check looks for the `ansible-playbook` command, the
> `.vault_pass` file and the `inventory/infra.yml` inventory on the installation
> computer; if one of them is missing it prints `HATALI`. `sshpass` is looked for
> only when the inventory connects with a password.

- [ ] I saw BASARILI, so go to Step 1B.
- If HATALI, see **Golden Rule 5**.

### [ ] STEP 1B - Internal certificate root (PKI) - **ONE-TIME** (~1 min)

This step is not done at every installation but **only once** per project: the
internal CA is generated and written to the password vault (`vault.yml`). This
way the **same** certificate root is used both from the command line and
through AWX; generating a new CA on every run, with certificates that do not
match each other, is prevented.

```bash
cd patroni-kurulum
grep -q vault_tls_ca_key inventory/group_vars/all/vault.yml && echo "ZATEN VAR - bu adımı ATLA"
# if not present:
tools/operator-kontrol.sh 15 calistir
```

**Expected:** `[ADIM 15] SONUC: BASARILI` (or "ZATEN VAR", meaning already present; in that case skip the step)
> Note: the number at the end of the command is the **playbook number**, not
> the step number in the checklist - copy it as it is.


- [ ] The CA is in the vault, so go to Step 2.
  (If it was newly generated, `vault.yml` - with encrypted values only - must
  be committed to **your own private repository**, never to a public one.)

---

### [ ] STEP 2 - Pre-flight check / preflight (~1 min)

Before the installation starts, the package repositories and versions on the
servers are checked. If the versions differ from what is expected, the
installation stops here **without starting at all** - this is a safeguard.

```bash
cd patroni-kurulum
tools/operator-kontrol.sh 00 calistir
```

**Expected:** `[ADIM 00] SONUC: BASARILI`

- [ ] I saw BASARILI, so go to Step 2b.

### [ ] STEP 2b - Operating system update (~5-15 min, the servers may reboot)

All packages of the servers are updated; if the kernel was updated the servers
are **rebooted automatically** and the tool waits for them to come back. At
this stage the cluster is not installed yet, so there is no outage impact. If
the cluster is already running the tool does nothing (on a running cluster the
update is done separately and in a controlled way - `19-kontrollu-yama.yml`).

> **WARNING:** `tools/operator-kontrol.sh 00b calistir` (`00b-kurulum-guncelleme.yml`)
> - updates all packages and reboots the servers if necessary. Do not run on a
> live system without approval.

```bash
cd patroni-kurulum
tools/operator-kontrol.sh 00b calistir
```

**Expected:** `[ADIM 00b] SONUC: BASARILI` - "işletim sistemi güncel" (operating system up to date).

- [ ] I saw BASARILI, so go to Step 3.

---

## SECTION B - INSTALLATION

### [ ] STEP 3 - Database cluster: etcd + PostgreSQL + Patroni (~5 min)

This step installs the 3 database servers. Text scrolls on the screen for a long time.

```bash
cd patroni-kurulum
tools/operator-kontrol.sh 01 calistir
```

**Expected:** `[ADIM 01] SONUC: BASARILI`
(The evidence line says `rapor: patroni-kurulum-...txt`.)

- [ ] I saw BASARILI, so go to Step 4.

### [ ] STEP 4 - Load balancer: HAProxy + Keepalived + PgBouncer (~5 min)

```bash
cd patroni-kurulum
tools/operator-kontrol.sh 02 calistir
```

**Expected:** `[ADIM 02] SONUC: BASARILI`

- [ ] I saw BASARILI, so go to Step 5.

### [ ] STEP 5 - Backup: pgBackRest + first full backup (~5 min)

> **WARNING:** `tools/operator-kontrol.sh 08 calistir` (`08-backup.yml`) -
> restarts the database servers one after another while enabling archiving,
> and takes the first full backup (disk load for the duration of the backup;
> impact not measured). Do not run on a live system without approval.

```bash
cd patroni-kurulum
tools/operator-kontrol.sh 08 calistir
```

**Expected:** `[ADIM 08] SONUC: BASARILI`

- [ ] I saw BASARILI, so go to Step 6.

### [ ] STEP 6 - Security hardening (~10-25 min) WARNING: LONG STEP

**ATTENTION:** In this step the servers are **rebooted** one after another.
Lines such as `Rebooting...` on the screen and **minutes of silent waiting are
normal.** Wait patiently; do not close the window, do not press `Ctrl+C`.

> **WARNING:** `tools/operator-kontrol.sh 03 calistir` (`03-security.yml`) - on
> the first hardening it reboots the servers one after another; its impact on
> a running cluster was not measured. Do not run on a live system without approval.

```bash
cd patroni-kurulum
tools/operator-kontrol.sh 03 calistir
```

**Expected:** `[ADIM 03] SONUC: BASARILI`

- [ ] I saw BASARILI, so go to Step 7.

### [ ] STEP 7 - Monitoring: PCP / Performance Co-Pilot (~15-20 min) WARNING: LONGEST STEP

```bash
cd patroni-kurulum
tools/operator-kontrol.sh 04 calistir
```

**Expected:** `[ADIM 04] SONUC: BASARILI`

- [ ] I saw BASARILI, so go to Step 8.

### [ ] STEP 8 - Performance test: pgbench (~5-15 min)

Real load is put on the cluster and measurements are taken. It is normal for
the screen to wait on the same line for a long time.

> **WARNING:** `tools/operator-kontrol.sh 05 calistir` (`05-db-test.yml`, `pgbench`)
> - puts real CPU/IO load on the cluster; if an application is running on the
> cluster it can slow it down, impact not measured. Do not run on a live
> system without approval.

```bash
cd patroni-kurulum
tools/operator-kontrol.sh 05 calistir
```

**Expected:** `[ADIM 05] SONUC: BASARILI`

- [ ] I saw BASARILI, so go to Step 9.

### [ ] STEP 9 - Infrastructure health report (~5 min)

```bash
cd patroni-kurulum
tools/operator-kontrol.sh 06 calistir
```

**Expected:** `[ADIM 06] SONUC: BASARILI`

- [ ] I saw BASARILI, so go to Step 10.

---

### [ ] STEP 10 - Administration shortcuts (~2 min)

```bash
cd patroni-kurulum
tools/operator-kontrol.sh 07 calistir
```

**Expected:** `[ADIM 07] SONUC: BASARILI`

- [ ] I saw BASARILI, so go to Step 10b.

### [ ] STEP 10b - Installed package set (as-built manifest) (~1 min)

**Exactly which version** of which component was installed is recorded, and
whether there is any deviation from the declared series is checked. This step
also takes all `/etc` changes made by the installation into the AIDE baseline;
that is why it is run at the **end** of the installation steps (after Step 10).

> **WARNING:** `tools/operator-kontrol.sh 13 calistir` (`13-stack-manifest.yml`) -
> runs `aide --update` on every server (at the lowest CPU/IO priority: `nice -n 19
> ionice -c3`); it reads and hashes the whole file tree watched by AIDE and
> produces disk read load. Impact not measured. Do not run on a live system without approval.

```bash
cd patroni-kurulum
tools/operator-kontrol.sh 13 calistir
```

**Expected:** `[ADIM 13] SONUC: BASARILI` - "seri sapması yok" (no series deviation).
> Note: the number at the end of the command is the **playbook number**, not
> the step number in the checklist - copy it as it is.

If there is a deviation the script prints, line by line, which package
deviated on which node. The manifest also remains on every node as
`/etc/patroni-kurulum/stack.json`.

- [ ] I saw BASARILI, so go to Step 10c.

### [ ] STEP 10c - End-of-installation documents (md + ODT/A4) (~1 min)

The summary of the installation (including cluster status, versions, cluster
protection, **AIDE file integrity** and the **installation-time operating
system update**) is generated under `reports/odt/` as printable ODT/A4 and
markdown: the summary report `kurulum-sonu-raporu-<date-time>` and the signable
acceptance form `teslim-raporu-<date-time>` (each as `.odt` and `.md`).

```bash
cd patroni-kurulum
tools/operator-kontrol.sh 16 calistir
```

**Expected:** `[ADIM 16] SONUC: BASARILI`

- [ ] I saw BASARILI, so **the installation is finished.** Go to Section C.

---

## SECTION C - CLOSING AND EVIDENCE COLLECTION

No new installation action is performed in this section; the reports and run
logs produced during the installation are gathered as the evidence of the installation.

> **Where are the reports?** All reports generated during the installation
> (`patroni-kurulum-*`, `haproxy-kurulum-*`, `security-report-*`,
> `db-test-*`, `infra-health-*`, `stack-*`) are written to the `reports/`
> directory on the installation computer **and** under
> `/var/log/patroni-kurulum/` on the **first patroni node** of the cluster.
> When run with AWX the installation container is ephemeral, so **the
> persistent copy is the one on the node**.
>
> **Document format:** the end-of-installation documents are in the **ODT/A4**
> base format (the same content is also written as markdown). The
> end-of-installation report and the acceptance form were generated in Step 10c
> (the HTML reports stay in place); the playbook that step runs, and its outputs:
>
> ```bash
> ansible-playbook playbooks/16-teslim-belgeleri.yml
> # reports/odt/kurulum-sonu-raporu-<date-time>.odt + .md
> # reports/odt/teslim-raporu-<date-time>.odt       + .md
> # (the ODTs are also copied to /var/log/patroni-kurulum/ on the first patroni node)
> ```

### [ ] STEP 11 - Closing: collect the installation evidence (~2 min)

The following files are the evidence of the installation; collect them in one
folder and forward them to the person responsible for the installation (e-mail
or shared folder):

1. The **newest** `kurulum-sonu-raporu-...odt` and `teslim-raporu-...odt`
   files in `reports/odt/` (the output of Step 10c)
2. All `operator-adim-*.log` files in `logs/` (the run log of each step)

To collect the files into one folder with a single command:

```bash
cd patroni-kurulum
mkdir -p /tmp/kurulum-kanitlari
cp logs/operator-adim-*.log /tmp/kurulum-kanitlari/
cp "$(ls -t reports/odt/kurulum-sonu-raporu-*.odt | head -1)" /tmp/kurulum-kanitlari/
cp "$(ls -t reports/odt/teslim-raporu-*.odt | head -1)" /tmp/kurulum-kanitlari/
ls /tmp/kurulum-kanitlari/
```

**Expected:** the names of the copied files are listed on the screen.
Evidence folder: `/tmp/kurulum-kanitlari`

- [ ] The files have been forwarded. **INSTALLATION COMPLETE.** 

---

## IN CASE OF ERROR - short summary

1. Stop the moment you see `SONUC: HATALI`.
2. Read the **"Neden"** (reason) and **"Yapılacak"** (to do) lines on the screen.
3. Send the relevant `logs/operator-adim-XX.log` file to
   **destek@akyuz.tech**. In the e-mail write which step you are at
   (example: "Step 6 / security hardening gave HATALI").
4. Do not run any command until instructions arrive; do not shut down the
   computer or the servers.
