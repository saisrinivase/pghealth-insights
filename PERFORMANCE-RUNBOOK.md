# pgHealth Insights v0.3.0: interval comparisons and Aurora memory

## Immediate OOM triage on Aurora 17.9 (staging first)

Run with the same secure instance-specific connection and approved role described in OOM-RUNBOOK.md:

    psql -X -w -f aurora_peak_memory.sql

This uses aurora_stat_statements(false) and, if plan tracking is enabled, aurora_stat_plans(false). Inspect the highest max_exec_peakmem, max_plan_peakmem and average execution peak for each query identifier. These AWS counters identify historical memory-heavy statements/plans even if a currently active process is not visible. They do not include all process allocations and may not have been updated for a killed execution. A historical maximum has no guaranteed encounter timestamp. Correlate with oom.py record, exact instance, log event, CloudWatch, and approved query text lookup. Do not reset statistics to investigate. Plan tracking may be disabled; changing parameter groups requires separate approval and overhead evaluation.

## Snapshot and compare

Run each snapshot on one specific DB endpoint with approved PG environment variables (see README for authentication/TLS). Capture four time-aligned snapshots on a representative baseline and incident window. An adjacent baseline-end/current-start file can be reused.

    python3 history.py snapshot --instance YOUR_INSTANCE --output base-start.json
    # Wait a representative baseline interval.
    python3 history.py snapshot --instance YOUR_INSTANCE --output base-end.json
    # Start a comparable current/incident interval.
    python3 history.py snapshot --instance YOUR_INSTANCE --output current-start.json
    # Wait a representative duration.
    python3 history.py snapshot --instance YOUR_INSTANCE --output current-end.json
    python3 history.py compare --baseline-start base-start.json --baseline-end base-end.json --current-start current-start.json --current-end current-end.json --output perf-review

Compare the same database, instance label, server identity, role, major/minor version and postmaster start. A restart/upgrade deliberately invalidates comparative counter history. The collector uses separate bounded read-only transactions per section; captures are not atomic across sections. Top-N truncated entries are not extrapolated; only matched entries with compatible global and per-entry reset times and nonnegative deltas are scored. An older pg_stat_statements extension may lack stats_since; those deltas are skipped rather than inferred from cumulative means. Statement identities include database, role, query ID and top-level flag. Query ID collision and differing bind distributions remain possible. No instance credential or SQL text is written intentionally. Treat database/role IDs and table names as sensitive.

Latency candidates default to at least 20 executions in both intervals, at least 2x degradation, and at least 20 ms absolute change. The report uses the difference in total execution time divided by difference in calls; it is not a percentile. Planning time is divided by plans when positive. Separate counters report interval TPS, WAL bytes/sec, checkpoint timings/sec, deadlocks, temp bytes/sec, block activity, relation update rates and heap hit percentage. On Aurora, checkpoints and WAL are not equivalent to upstream physical storage semantics; use platform metrics. Table counter resets may be undetectable, so table deltas are provisional. Cumulative Aurora peaks are deliberately not differenced.

Aurora plan tracking is optional. Plan IDs and metrics can suggest comparisons but do not alone establish regression causality. Generic/custom plan counts and prepared statements are session-local (not cluster-wide), so inspect application instrumentation or individual sessions. Obtain approved plan text from native monitoring; never run production EXPLAIN ANALYZE casually.

## Acceptance gates for production

1. Run unit tests locally: python3 -m unittest -v.
2. Test PG17 and PG18 staging; run all 80 checks with known fixtures including missing extensions, denied privileges, read-only constraints and induced query timeout. Validate each SQL against both major releases.
3. Test Aurora staging with native memory functions and plan tracking enabled/disabled; verify function signature and schema against real catalog, compare peak bytes and sampled context totals against AWS console.
4. Test under representative workload concurrency with conservative sampling, compare CPU, latency, and log overhead; adjust frequency and caps; no automatic changes.
5. Establish rollout approval, instance-specific sample collection policy, evidence retention and redaction.
6. Review actual OOM incidents and verify interpretation with logs. Never treat a candidate as confirmed causation based on ranking.

Local build environment has no psql/PostgreSQL or AWS credentials; unit tests and demo output are validated, not live SQL/API. Exact physical bloat scans, automatic log-to-PID extraction, cross-session prepared-statement/last-login visibility, plan cache attribution, Aurora replica-lag integration, and production certification remain outstanding. General checks are independent diagnostic heuristics.

References: https://docs.aws.amazon.com/AmazonRDS/latest/AuroraUserGuide/AuroraPostgreSQL.Monitoring.Query.Plans.html ; https://docs.aws.amazon.com/AmazonRDS/latest/AuroraUserGuide/aurora_stat_statements.html ; https://docs.aws.amazon.com/AmazonRDS/latest/AuroraUserGuide/aurora_stat_plans.html ; https://www.postgresql.org/docs/17/pgstatstatements.html ; https://www.postgresql.org/docs/18/monitoring-stats.html
