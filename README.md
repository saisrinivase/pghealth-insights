# pgHealth Insights — v0.3.0 technical preview

An original, local-first PostgreSQL assessment toolkit, targeting PostgreSQL 17 and 18 and Aurora-specific functions when available. This is an independent technical preview, not a production-certified scanner.

## Contents

- `pghealth.py`: Python 3.10+ CLI using the PostgreSQL `psql` client; generates local HTML/JSON.
- `rules.py`: original 80 diagnostic rules with severity, evidence SQL, interpretation, next steps and references.
- `pghealth.sql`: standalone psql script for terminal-only assessment.
- `rule-catalog.json`: machine-readable catalog.
- `build_sql.py`: regenerate the standalone script/catalog after changing rules.
- `test_pghealth.py`: local unit tests.
- `demo-report.html`, `demo-report.json`: generated simulated assessment outputs (not tracked).

## Quick demo (no database, no dependencies)

```sh
cd pghealth-insights
python3 pghealth.py --demo --output demo-local
# macOS:
open demo-local.html
```

Each report is written to a new path; use a fresh output base for later runs. Click a status card to filter, then choose a category or search, and expand a finding to see evidence and interpretation.

## Live validation (test environment first)

Install a compatible PostgreSQL 17/18 psql client and Python 3.10+. No pip packages needed. Verify with `psql --version`.

For a local PostgreSQL instance, use a pre-existing dedicated read-only monitoring account with appropriate CONNECT permissions. Use TLS with certificate verification for remote Aurora. Do not paste production passwords in the command, URL, or report; configure an appropriately protected ~/.pgpass or another approved authentication mechanism. For example:

```sh
export PGHOST=localhost
export PGPORT=5432
export PGDATABASE=your_test_database
export PGUSER=your_monitoring_role
# Local-only if TLS is intentionally unavailable:
export PGSSLMODE=disable
python3 pghealth.py --output test-$(date +%Y%m%d-%H%M%S)
```

For remote Aurora set PGHOST to the specific instance endpoint; PGSSLMODE=verify-full and PGSSLROOTCERT to the approved AWS CA bundle. Use an existing account authorized by your organization. The runner defaults to require if no SSL mode is set (encryption without identity verification); explicitly set verify-full for remote execution.

A login with access to PostgreSQL's `pg_read_all_stats` role (or equivalent visibility) is needed for full query/session visibility. The toolkit does not grant privileges. Some cloud functions may require additional privileges and will be reported as skipped/error if unavailable. Support for Aurora function location is initially restricted to pg_catalog; this conservative choice can skip available functions exposed elsewhere.

Run against each application database and each writer/reader instance separately; this preview is not an automatic cluster-wide scanner. Report data may include database, schema, role, object, prepared transaction and application identifiers; treat it as sensitive. Raw SQL query text, client addresses and passwords are not collected intentionally. Protect output files and share only redacted evidence.

## Standalone SQL

```sh
psql -X -w -f pghealth.sql > pghealth-terminal.txt 2>&1
```

Run using the same connection variables and secure authentication. Shell redirection permissions depend on your umask; use `umask 077` before creating reports. The standalone script prints up to 20 candidate rows per rule with capability skips and SQLSTATE errors. It does not generate HTML or aggregate status counts. Its thresholds are the same as the CLI.

## Safety and limits

- Individual checks run in read-only transactions with a 1-second lock timeout, default 5-second statement timeout, and pg_catalog search path.
- Metadata and diagnostic checks use separate connections. Each diagnostic transaction has its own statistics snapshot, not a coherent cluster snapshot. Session and cumulative statistics change continuously.
- Rules query catalogs/statistics, not application data. Size lookups and system catalog scans still consume resources; start on a nonproduction system, check load and tune timeouts before authorizing production usage. Results are capped but candidate counting can still require scanning the relevant catalog.
- PASS means only that no candidate matched that rule at collection time. REVIEW means evidence should be investigated, not a confirmed fault. HIGH/CRITICAL indicate a priority candidate, not automatic remediation. SKIPPED and ERROR never count as PASS. No DDL, maintenance, statistics resets or automatic fixes.
- Many checks use cumulative statistics; compare snapshots across a representative interval and all nodes. Unused indexes, dead tuples, memory context totals, and active waits are signals, not conclusive proof of an underlying problem.
- Where system settings are session-specific, the observed value is this monitoring session's value and may not represent application role overrides.
- Thresholds are initial review heuristics. Adjust in rules.py after measuring your workload; regenerate SQL with build_sql.py.
- OOM investigation is an instantaneous backend memory candidate check only. The separate oom.py module now provides historical snapshots and optional CloudWatch/incident PID correlation; query plan history and generic/custom plan ratios are not implemented.
- The preview uses PostgreSQL 17/18 catalog definitions, but SQL execution against real PostgreSQL and Aurora has NOT been validated in the build environment (psql/server unavailable). The unit tests validate Python code paths and report generation, not SQL syntax against a database. Test each check on local PG18 and an Aurora staging instance before production rollout.

## Test and extend

```sh
python3 -m unittest -v
python3 build_sql.py
```

Next milestones: database-backed testing with PG17 and 18, Aurora 17.9 staging, evidence baseline snapshots, configuration checks accounting for effective application settings, check-level thresholds, multi-instance discovery, interval counter deltas, and CloudWatch/log correlation.

Official references: https://www.postgresql.org/docs/17/monitoring-stats.html ; https://www.postgresql.org/docs/18/monitoring-stats.html ; https://www.postgresql.org/docs/18/pgstatstatements.html ; https://docs.aws.amazon.com/AmazonRDS/latest/AuroraUserGuide/aurora_stat_activity.html ; https://docs.aws.amazon.com/AmazonRDS/latest/AuroraUserGuide/aurora_stat_memctx_usage.html

## OOM Investigator (retained from 0.2.0)

Run the simulated incident with `python3 oom.py demo --output oom-local`. See OOM-RUNBOOK.md for staging rollout, sampling, CloudWatch metrics export, incident-time/PID analysis and a work_mem scenario model. COVERAGE.md outlines diagnostic coverage and outstanding gaps.

## New in v0.3.0 — performance history and native Aurora peak memory

- aurora_peak_memory.sql: focused read-only query and plan peak memory report with capability guards, no raw query or explain text. AWS documents counters for Aurora PostgreSQL 16.3 and newer, including 17.9. They are tracked-entry high-water marks, not necessarily from the OOM incident or total process memory.
- history.py: database/WAL/checkpoint/table/query counter snapshots and optional Aurora native statistics. Records reset identities, server/role/version/database identity, per-section capture time; skipped or failed sections are explicit.
- performance-demo.html: simulated regression and interval-rate report. Run python3 history.py demo --output perf-local.
- PERFORMANCE-RUNBOOK.md: rollout, snapshot comparison, limitations and release gates.

No auto remediation, query text or explain plan text is captured by history.py. Production validation still required. The 80 snapshot rules do not include historical comparison calculations as extra rule counts.

## Repository safety

The Git repository includes source, SQL, runbooks, rule catalog and tests. Generated demo HTML/JSON/JSONL is not committed; generate it locally using the documented demo commands. Do not commit real database reports, CloudWatch exports, connection strings, PG credentials, or PostgreSQL logs. Store them outside the repository or under an ignored reports/ directory. Do not use git add -f on sensitive outputs.

Start live testing in a non-production PostgreSQL 17/18 or Aurora PostgreSQL 17.9 database with an approved read-only monitoring account. SQL and Aurora API behavior still require live validation.

## Implementation provenance and licensing

This project is independently written using publicly documented PostgreSQL and Amazon Aurora interfaces. Function names, statistics view names, SQLSTATE values and metric names identify their respective public interfaces; the cited manuals remain the property of their respective rights holders. No paid commercial source code or proprietary product assets are included. This project is not affiliated with the PostgreSQL Global Development Group or Amazon Web Services. No open-source license has been selected; public visibility alone does not grant an open-source license.
