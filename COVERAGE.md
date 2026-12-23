# Diagnostic coverage and limitations

The 80 independently implemented checks are specified in rule-catalog.json. This matrix describes the project's diagnostic coverage and outstanding limitations.

| Category | Implementation | Limits / next work |
|---|---|---|
| Critical alerts | Freeze, multixact, invalid index, FK support, dead tuples and analyze candidates | Physical bloat requires optional measured scan; thresholds need validation |
| Connection health | Headroom, idle sessions, long transactions, old snapshots, long active statements | Pool-specific utilization needs pooler metrics |
| Locks | Blockers, grouped lock waits | Snapshot; not cumulative lock wait time |
| Query performance | Mean, spill, variability, planning ratio, reads | Cross-session prepared-statement inventory not exposed by core pg_prepared_statements; no claim of leak detection; native Aurora plan peak snapshots added; plan-text history pending |
| Wait analysis | Active wait, lightweight lock and IO concentrations | No sampled wait-duration rollups yet |
| Cache and IO | Shared buffer hit ratio, temp files, query reads | Cache misses not equivalent to physical disk reads; per-table cache ranking added |
| Vacuum and bloat | Estimate backlog, vacuum disabled, freeze age, active vacuum, stale stats | No exact physical bloat or rate; interval modification rates added; physical bloat pending |
| Index health | Invalid, unused, low-use, redundant, FK, sequential scans | No automatic CREATE/DROP; full workload review needed |
| Partitioning | Default data, skew, invalid parent indexes, unvalidated constraints | Nested partition trees and missing child index edge cases need fuller analysis |
| Disk/storage | Large relations, TOAST and JSONB index candidates | Cloud volume capacity/trends not yet linked to health report |
| Replication | Slots, retained WAL state, sender lag, archiver failures, WAL volume | WAL interval rates added; Aurora replica lag CloudWatch import pending |
| Transactions/checkpoints | Wraparound, prepared transactions, deadlocks, rollback, conflicts, checkpoint ratio | TPS and interval checkpoint write/sync rates added |
| Security | Login superusers, elevated flags, validity, PUBLIC grants, SSL | No reliable last-login inventory from core PostgreSQL alone |
| Remediation | Each check gives priority, rationale, recommended next step, false-positive consideration and documentation | No generated destructive commands; explicit validation SQL and safe command templates planned |
| Report metadata | Timestamp, engine version, DB identity, capability checks, counts | No installed helper views/functions by design; optional future persistent repository |
| OOM (our priority) | Repeated memory recording, execution/PID grouping, growth, instance metrics, manually supplied incident/PID, scenario calculator | SQL/AWS live validation pending; no definitive causality or automated log parsing |

The toolkit covers these diagnostic categories at an initial level. Completeness and accuracy depend on live database validation.

v0.3.0 adds native Aurora peak-memory reporting and reset-aware interval comparison, per-table read rankings and modification rates, and 16 more read-only snapshot rules. Live database execution remains pending.
