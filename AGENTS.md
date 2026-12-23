# pgHealth Insights — development instructions

## Project and current state
An independently developed, local-first PostgreSQL health assessment and incident investigation toolkit. Target PostgreSQL 17/18 and Aurora PostgreSQL, initially 17.9. The v0.3.0 technical preview includes 80 snapshot diagnostic rules, an OOM investigator, and performance history. The existing 24 Python unit tests passed before handoff; SQL and Aurora APIs have not yet been validated against a live database.

Read README.md, COVERAGE.md, OOM-RUNBOOK.md and PERFORMANCE-RUNBOOK.md before changing behavior. GitHub is the source of truth.

## Priority: OOM investigation
1. Establish a repeatable test environment for PostgreSQL 17 and 18 and an explicitly authorized Aurora 17.9 staging instance.
2. Validate aurora_peak_memory.sql and oom.py collectors against the documented Aurora function signatures, returned columns, units and permissions. Check capability detection and explicit skips on standard PostgreSQL.
3. Validate incident attribution using timestamps, independently obtained process IDs, query IDs, session identity, parallel workers, memory trend samples, and optional CloudWatch evidence. Historical peak counters and sampled allocations alone do not establish causation or RSS. Classify confidence and explain missing evidence.
4. Measure sampling overhead, bound collection duration and storage, and add realistic synthetic and integration tests before recommending production rollout.
5. Then extend remaining coverage (performance regression/plan history, waits, replicas, vacuum/bloat, configuration, and other DBA checks). Keep coverage and limitations current.

## Safety and privacy
- Read-only catalog and monitoring queries by default; no auto-remediation, destructive SQL, privilege grants, statistics resets, or production configuration changes.
- Use only explicitly authorized test databases and dedicated least-privilege monitoring accounts. Do not connect to a production database without separate authorization. Do not deliberately induce OOM on shared or production infrastructure.
- Maintain bounded queries, statement/lock timeouts, safe capability detection and explicit errors/skips. Test workload impact before real deployment.
- Never commit credentials, database identifiers from real systems, query/plan text, logs, raw reports, CloudWatch exports, or customer/employer information. Use synthetic fixtures, protected local outputs and verified TLS for remote connections.
- Develop original implementations based on public PostgreSQL/AWS documentation; do not copy proprietary code, paid runbooks, text, or assets. No license has been selected; do not add one without owner approval.

## Code and verification
- Python 3.10+, psql and standard library; avoid new dependencies unless justified.
- Rules live in rules.py; regenerate pghealth.sql and rule-catalog.json using python3 build_sql.py after rule changes.
- Run python3 -m unittest -v and relevant demo commands. Add tests for changes and document exactly which checks were actually run. Distinguish Python tests from live SQL compatibility and production readiness.
- Make small reviewable changes on a task branch and prepare a pull request rather than automatically deploying or merging. Preserve the original safety and attribution caveats.
