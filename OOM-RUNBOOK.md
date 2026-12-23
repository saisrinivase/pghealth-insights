# OOM investigation — Aurora PostgreSQL 17.9 pilot

## Before the next incident

1. On a monitoring host with Python 3.10+, psql, secure network access and an approved read-only monitoring role, configure PGHOST to the **specific DB instance endpoint**, not the load-balanced reader or cluster endpoint. Assign a distinct DBInstanceIdentifier label per recording. Set PGSSLMODE=verify-full and PGSSLROOTCERT to the approved AWS CA bundle; authenticate using approved mechanisms. Never capture a production password in scripts or command lines.
2. Begin with 15–30 second sampling on a staging instance. Monitor overhead, query latency and timeout frequency; increase the interval or stop if load increases. Every sample opens one short-lived psql connection; an error may trigger a second activity-only query. The Aurora memory function enumerates contexts and can be expensive on large systems. This tool does not call pg_log_backend_memory_contexts, cancel sessions, or change parameters.
3. Record during the expected incident window (e.g. 120 minutes). Files are locally stored with owner-only permissions and a size cap. A 256 MiB file may fill before the duration if many sessions are active. Use a fresh output path for each run. The tool stops if observable server identity or writer/reader role changes.

       python3 oom.py record --instance YOUR_DB_INSTANCE_ID --interval 15 --minutes 120 --limit 2500 --max-mb 256 --output writer.jsonl

Run independent collectors for readers that experience OOM. The row cap is a count, not a server query limit; the collector aggregates all exposed memory contexts then retains the largest PID rows. A truncated sample is explicitly counted in the report. Query execution IDs are keyed by database/user/query ID and leader PID/backend start/query start to reduce false joins. No raw SQL text is exported.

## During and after the event

1. Identify exact event UTC timestamp, affected instance, PostgreSQL process ID when actually present, and error type from RDS/Aurora events and the instance PostgreSQL logs. Examples of distinctions: SQLSTATE 53200 process allocation error, engine restart, OS memory pressure, or an application-side error. Do not equate them automatically. CloudWatch Logs Insights (if PostgreSQL logs are exported) candidate search:

       fields @timestamp, @logStream, @message
       | filter @message like /(?i)(out of memory|cannot allocate memory|53200|signal 9|oom)/
       | sort @timestamp desc
       | limit 100

   Verify stream maps to the same DB instance. Logs may contain SQL or customer data; inspect privately. The event timestamp and PID are supplied manually to the analyzer. No automatic log ingestion or inferred PID.
2. If authorized AWS CLI is configured, fetch four instance-scoped CloudWatch metrics. It only performs read operations, max 24h per export (minute datapoint limit); require cloudwatch:GetMetricStatistics. Examples:

       python3 oom.py cloudwatch --instance YOUR_DB_INSTANCE_ID --region us-east-1 --start 2026-12-23T18:00:00Z --end 2026-12-23T19:00:00Z --output cw.json
       python3 oom.py analyze --input writer.jsonl --incident 2026-12-23T18:42:11Z --pid 12345 --metrics cw.json --window 300 --output incident

   Omit --pid if not independently established from logs. Omit --metrics if unavailable. Incident time must have timezone offset. Use AWS metrics for the same instance and actual incident window. The analyzer matches the instance label; it cannot independently confirm the label matches the endpoint you used. CloudWatch minute aggregates can miss short spikes.
3. Open incident.html. Inspect candidates by peak context memory, growth, repeated samples, parallel workers, timestamp of last observation and PID overlap. PID overlap near an event is stronger evidence but not attribution proof. Inspect background/idle memory; sudden loss of samples may be a restart or connection failure, not proof of OOM.
4. Use the query ID (and database/user identity) to find the SQL in an authorized internal monitoring system. A query could have finished without updating cumulative statistics if abruptly terminated. Not all memory contexts belong to the currently active query. Query ID may be null, collisions possible; verify with logs and exact execution identity.
5. Separate alternate causes: concurrent memory-heavy queries, idle/retained contexts, maintenance operations, parallel workloads, connection pool bursts, provider/background memory, instance capacity. The tool does not provide host RSS or shared cache memory ownership.

## Memory budget scenario (not measured usage)

The website screenshot describes the per-operation memory multiplier. Use independent PostgreSQL documentation and a scenario model:

Model GiB = concurrent queries × participants per query × work_mem MiB × (simultaneous sort-like nodes + simultaneous hash nodes × hash_mem_multiplier) / 1024.

Illustrative hypothetical workload with 128 MiB and 300 concurrent active statements (illustrative only; not all active sessions are memory-intensive): two sort-like operators, one hash operator, hash multiplier 2, one participant = 150 GiB. At 512 MiB the same model = 600 GiB. Three independent participants at 128 MiB = 450 GiB. Parallel hash may share allocations and operations can execute in different phases; this is neither an exact bound nor prediction.

       python3 oom.py budget --work-mem-mib 128 --hash-multiplier 2 --concurrent 300 --sort-nodes 2 --hash-nodes 1 --participants 1

Optional --headroom-gib compares to an independently estimated memory budget AFTER shared buffers, OS/service reservations, background and maintenance memory. Do not use freeable memory as a fixed maximum, or blindly divide RAM by connection count.

## Remediate only after evidence

- Validate plan shape using existing plan captures or approved EXPLAIN without ANALYZE on staging. Count simultaneously active operators, not every plan node. EXPLAIN ANALYZE executes the query and must not be used casually on production.
- Review role/session work_mem overrides, hash_mem_multiplier, parallel worker counts, temp_buffers, autovacuum_work_mem, maintenance_work_mem, pool sizes and query concurrency.
- Prefer selective workload-level controls and representative benchmark testing before global parameter changes. For Aurora use approved RDS parameter group procedures and change control, not generic ALTER SYSTEM commands.
- Verify improvements using same workload, comparable time window and instance: freeable memory trends, swap, engine restarts/OOM log events, query latency, spills, CPU and throughput. Regressions from over-restricting memory must be monitored. No auto-fix.

## Validation status

The current environment lacks a live PostgreSQL server/client and AWS credentials; no live SQL or API calls have been tested. Demo and unit tests cover data transformations, grouping, missing evidence and scenario arithmetic. Aurora's memory function must be validated on an authorized staging instance. Public docs: https://docs.aws.amazon.com/AmazonRDS/latest/AuroraUserGuide/aurora_stat_memctx_usage.html ; https://www.postgresql.org/docs/17/runtime-config-resource.html ; https://docs.aws.amazon.com/AmazonRDS/latest/AuroraUserGuide/Aurora.AuroraMonitoring.Metrics.html ; https://docs.aws.amazon.com/AmazonRDS/latest/AuroraUserGuide/AuroraPostgreSQL.CloudWatch.Analyzing.html
