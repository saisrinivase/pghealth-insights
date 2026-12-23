"""Original PostgreSQL 17/18 diagnostic catalog. All queries return candidate findings."""
from dataclasses import dataclass, asdict

@dataclass(frozen=True)
class Rule:
    id: str
    category: str
    title: str
    severity: str
    sql: str
    rationale: str
    action: str
    caveat: str
    requires: str = ""
    source: str = "https://www.postgresql.org/docs/18/monitoring-stats.html"

RULES = []
def add(id, category, title, severity, sql, rationale, action, caveat, requires="", source="https://www.postgresql.org/docs/18/monitoring-stats.html"):
    RULES.append(Rule(id, category, title, severity, sql.strip(), rationale, action, caveat, requires, source))

add("CON-01","Connections","Client connection headroom","HIGH", """
SELECT count(*) AS client_sessions, current_setting('max_connections')::int AS max_connections,
 round(100.0*count(*)/current_setting('max_connections')::int,1) AS pct
FROM pg_stat_activity WHERE backend_type='client backend'
HAVING count(*) >= .8*current_setting('max_connections')::int
""","High connection occupancy reduces headroom for new requests.","Review application pool sizing and reserved slots; measure peak occupancy before changing limits.","80% is a starting threshold; reserved slots reduce effective capacity.")
add("CON-02","Connections","Idle transactions older than 5 minutes","HIGH","""
SELECT pid, datname, usename, round(extract(epoch from now()-xact_start)) AS transaction_seconds
FROM pg_stat_activity WHERE pid<>pg_backend_pid() AND state LIKE 'idle in transaction%' AND xact_start<now()-interval '5 minutes'
ORDER BY xact_start
""","Idle transactions may retain locks and old snapshots.","Identify owning application; close transactions promptly; evaluate idle_in_transaction_session_timeout.","A maintenance session may be intentionally open.")
add("CON-03","Connections","Active statements older than 5 minutes","REVIEW","""
SELECT pid, datname, query_id, wait_event_type, wait_event, round(extract(epoch from now()-query_start)) AS seconds
FROM pg_stat_activity WHERE pid<>pg_backend_pid() AND state='active' AND query_start<now()-interval '5 minutes'
ORDER BY query_start
""","Long execution can indicate resource contention.","Review the query plan and workload schedule; confirm business SLA.","Batch jobs and maintenance can legitimately be long.")
add("CON-04","Connections","Idle connections older than 1 hour","REVIEW","""
SELECT datname, usename, application_name, count(*) AS idle_sessions FROM pg_stat_activity
WHERE backend_type='client backend' AND state='idle' AND state_change<now()-interval '1 hour'
GROUP BY 1,2,3 ORDER BY 4 DESC
""","Oversized idle pools consume connection slots.","Review pool idle timeout and connection lifecycle.","Persistent pooled connections are not necessarily leaks.")
add("LCK-01","Locks & waits","Blocked sessions older than 30 seconds","HIGH","""
SELECT pid, datname, query_id, pg_blocking_pids(pid) AS blockers,
 round(extract(epoch from now()-query_start)) AS statement_seconds
FROM pg_stat_activity WHERE wait_event_type='Lock' AND query_start<now()-interval '30 seconds' AND pid<>pg_backend_pid()
ORDER BY query_start
""","Long-running statements currently waiting on locks can affect application latency.","Inspect blockers and transaction ownership before considering cancellation.","Statement age is not lock-wait duration; this is a current snapshot.")
add("LCK-02","Locks & waits","Lock wait concentration","REVIEW","""
SELECT locktype, mode, count(*) AS waiting FROM pg_locks WHERE NOT granted GROUP BY 1,2 HAVING count(*)>=3 ORDER BY 3 DESC
""","Multiple sessions waiting for similar locks may signal contention.","Correlate with blockers and workload changes.","Grouping does not establish a shared blocker.")
add("WAIT-01","Locks & waits","Active non-client wait concentration","REVIEW","""
SELECT wait_event_type,wait_event,count(*) AS active_waiters FROM pg_stat_activity
WHERE state='active' AND wait_event_type IS NOT NULL AND wait_event_type<>'Client' AND pid<>pg_backend_pid()
GROUP BY 1,2 HAVING count(*)>=3 ORDER BY 3 DESC
""","Concentrated waits may indicate bottlenecks.","Sample repeatedly and compare with Database Insights or OS metrics.","Instantaneous counts are not time spent waiting.")
add("TX-01","Transactions","Database wraparound proximity","CRITICAL","""
SELECT datname, age(datfrozenxid) AS xid_age, current_setting('autovacuum_freeze_max_age')::bigint AS freeze_max_age
FROM pg_database WHERE datallowconn AND age(datfrozenxid)::bigint>=1900000000 ORDER BY 2 DESC
""","Transaction ID age approaching the wraparound limit requires urgent investigation.","Check vacuum blockers, freeze progress and operating guidance; coordinate emergency maintenance.","The threshold is a conservative urgent review trigger, not an exact shutdown boundary.",source="https://www.postgresql.org/docs/18/routine-vacuuming.html")
add("TX-02","Transactions","Database freeze backlog","HIGH","""
SELECT datname, age(datfrozenxid) AS xid_age FROM pg_database
WHERE datallowconn AND age(datfrozenxid)::bigint >= current_setting('autovacuum_freeze_max_age')::bigint ORDER BY 2 DESC
""","Database age has reached the automatic freeze trigger setting.","Check oldest relations and anti-wraparound vacuum progress.","A freeze vacuum may already be running.",source="https://www.postgresql.org/docs/18/routine-vacuuming.html")
add("TX-03","Transactions","Old prepared transactions","HIGH","""
SELECT gid, prepared, owner, database FROM pg_prepared_xacts WHERE prepared<now()-interval '1 hour' ORDER BY prepared
""","Abandoned two-phase transactions may hold resources.","Confirm transaction coordinator ownership before resolving prepared transactions.","Prepared transactions may be part of legitimate distributed workflows.")
add("TX-04","Transactions","Deadlocks recorded since statistics reset","REVIEW","""
SELECT datname,deadlocks,stats_reset FROM pg_stat_database WHERE datname=current_database() AND deadlocks>0
""","Deadlocks indicate competing transaction lock order.","Review database logs and transaction ordering; measure interval deltas.","Cumulative counter; old resolved events may remain.")
add("VAC-01","Vacuum & statistics","Autovacuum disabled globally","HIGH","""
SELECT name,setting FROM pg_settings WHERE name='autovacuum' AND setting='off'
""","Normal automatic cleanup can be suppressed.","Review parameter governance and enable automatic maintenance if appropriate.","Anti-wraparound vacuum can still run; maintenance may be externally managed.")
add("VAC-02","Vacuum & statistics","Large dead-tuple backlog","REVIEW","""
SELECT schemaname,relname,n_live_tup,n_dead_tup,round(100.0*n_dead_tup/nullif(n_live_tup+n_dead_tup,0),1) AS dead_tuple_pct
FROM pg_stat_user_tables WHERE n_dead_tup>=10000 AND n_dead_tup>0.2*(n_live_tup+n_dead_tup) ORDER BY n_dead_tup DESC
""","Dead tuples can increase maintenance and storage pressure.","Check vacuum history, transaction horizon and per-table thresholds.","Tuple estimates are not measured physical bloat.")
add("VAC-03","Vacuum & statistics","High modification count since analyze","REVIEW","""
SELECT schemaname,relname,n_live_tup,n_mod_since_analyze,last_analyze,last_autoanalyze
FROM pg_stat_user_tables WHERE n_mod_since_analyze>=10000 AND n_mod_since_analyze>0.2*n_live_tup ORDER BY n_mod_since_analyze DESC
""","Statistics may be stale on frequently modified relations.","Validate row estimates and schedule ANALYZE; review per-table settings.","Bulk ETL and reset timing may explain the result.")
add("VAC-04","Vacuum & statistics","Relation freeze age exceeds global trigger","HIGH","""
SELECT n.nspname AS schema,c.relname,age(c.relfrozenxid) AS xid_age
FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
WHERE c.relkind IN ('r','m','t') AND age(c.relfrozenxid)::bigint>=current_setting('autovacuum_freeze_max_age')::bigint ORDER BY 3 DESC
""","Aging relations may require freeze maintenance.","Inspect current vacuum progress and transaction horizons.","Global threshold may differ from per-relation settings.")
add("VAC-05","Vacuum & statistics","Table-level autovacuum disabled","HIGH","""
SELECT n.nspname AS schema,c.relname,c.reloptions FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
WHERE c.relkind IN ('r','m') AND 'autovacuum_enabled=false'=ANY(c.reloptions)
""","Relation-specific settings can prevent ordinary autovacuum.","Review the maintenance exception and re-enable if unnecessary.","Application may deliberately manage maintenance externally.")
add("VAC-06","Vacuum & statistics","Large relations with no observed ANALYZE","REVIEW","""
SELECT schemaname,relname,n_live_tup,last_analyze,last_autoanalyze
FROM pg_stat_user_tables WHERE n_live_tup>=10000 AND last_analyze IS NULL AND last_autoanalyze IS NULL ORDER BY n_live_tup DESC
""","Planner statistics may be missing or history reset.","Verify pg_stats and analyze history; schedule ANALYZE if genuinely missing.","Stats reset can erase history; this is not proof of missing planner statistics.")
add("IDX-01","Indexes","Invalid or not-ready indexes","HIGH","""
SELECT n.nspname AS schema,t.relname AS table_name,i.relname AS index_name,x.indisvalid,x.indisready
FROM pg_index x JOIN pg_class t ON t.oid=x.indrelid JOIN pg_class i ON i.oid=x.indexrelid JOIN pg_namespace n ON n.oid=t.relnamespace
WHERE NOT x.indisvalid OR NOT x.indisready
""","Incomplete indexes can impose costs or be unavailable to the optimizer.","Check concurrent index build progress; plan repair after identifying cause.","Concurrent builds may intentionally be in this state.")
add("IDX-02","Indexes","Large unused non-constraint indexes","REVIEW","""
SELECT s.schemaname,s.relname,s.indexrelname,s.idx_scan,pg_relation_size(s.indexrelid) AS bytes
FROM pg_stat_user_indexes s JOIN pg_index x ON x.indexrelid=s.indexrelid
WHERE s.idx_scan=0 AND NOT x.indisunique AND NOT x.indisprimary AND NOT x.indisexclusion
AND pg_relation_size(s.indexrelid)>=100*1024*1024
ORDER BY bytes DESC
""","Large rarely used indexes may increase write overhead.","Compare all writer/reader statistics over a representative interval; inspect dependencies and workload before any change.","Never drop based on zero scans alone; statistics may be recent, and replicas may use the index.")
add("IDX-03","Indexes","Potential redundant simple indexes","REVIEW","""
SELECT n.nspname AS schema,t.relname AS table_name,a.relname AS index_a,b.relname AS index_b
FROM pg_index x JOIN pg_index y ON x.indrelid=y.indrelid AND x.indexrelid<y.indexrelid
JOIN pg_class a ON a.oid=x.indexrelid JOIN pg_class b ON b.oid=y.indexrelid
JOIN pg_class t ON t.oid=x.indrelid JOIN pg_namespace n ON n.oid=t.relnamespace
WHERE a.relam=b.relam AND x.indkey=y.indkey AND x.indclass=y.indclass AND x.indcollation=y.indcollation
AND x.indoption=y.indoption AND x.indnkeyatts=y.indnkeyatts AND x.indnatts=y.indnatts
AND x.indexprs IS NULL AND y.indexprs IS NULL AND x.indpred IS NULL AND y.indpred IS NULL
AND NOT x.indisunique AND NOT y.indisunique AND NOT x.indisexclusion AND NOT y.indisexclusion
AND x.indisvalid AND y.indisvalid
""","Matching simple index definitions may be redundant.","Compare full definitions, dependencies, tablespaces and operational role before proposing removal.","Candidates only; storage options and workload can differ.")
add("IDX-04","Indexes","Foreign keys without a matching leading index","REVIEW","""
SELECT n.nspname AS schema,t.relname AS table_name,c.conname
FROM pg_constraint c JOIN pg_class t ON t.oid=c.conrelid JOIN pg_namespace n ON n.oid=t.relnamespace
WHERE c.contype='f' AND t.relkind='r' AND NOT EXISTS (
 SELECT 1 FROM pg_index i JOIN pg_class ic ON ic.oid=i.indexrelid JOIN pg_am am ON am.oid=ic.relam
 WHERE i.indrelid=c.conrelid AND i.indisvalid AND i.indisready AND i.indpred IS NULL AND am.amname='btree'
 AND i.indnkeyatts>=cardinality(c.conkey)
 AND ARRAY(SELECT k FROM unnest(i.indkey) WITH ORDINALITY AS z(k,o) WHERE o<=cardinality(c.conkey) ORDER BY k)
 = ARRAY(SELECT k FROM unnest(c.conkey) AS z(k) ORDER BY k)
)
""","Referential checks and parent-row changes may scan referencing tables.","Assess parent deletes/updates, table size and existing index coverage before creating an index.","Small tables, immutable parents, non-B-tree access paths and rare operations may not need another index.")
add("IDX-05","Indexes","Large tables with frequent sequential scans","REVIEW","""
SELECT schemaname,relname,seq_scan,idx_scan,n_live_tup,seq_tup_read FROM pg_stat_user_tables
WHERE n_live_tup>=100000 AND seq_scan>=100 AND seq_tup_read>=1000000 ORDER BY seq_tup_read DESC
""","Frequent large scans deserve workload review.","Inspect costly statements and their plans; verify selectivity before suggesting indexes.","Sequential scans can be optimal for analytics and bulk processing.")
add("IO-01","I/O & storage","Large cumulative temporary writes","REVIEW","""
SELECT datname,temp_files,temp_bytes,stats_reset FROM pg_stat_database WHERE datname=current_database() AND temp_bytes>=1073741824
""","Temporary spill volume may indicate costly sorts or hashes.","Identify spilling statements; test memory changes per workload rather than globally.","Cumulative bytes are not current disk occupancy.")
add("IO-02","I/O & storage","Low shared buffer hit ratio","REVIEW","""
SELECT datname,blks_hit,blks_read,round(100.0*blks_hit/nullif(blks_hit+blks_read,0),1) AS hit_pct,stats_reset
FROM pg_stat_database WHERE datname=current_database() AND blks_hit+blks_read>=10000 AND blks_hit<0.9*(blks_hit+blks_read)
""","Frequent buffer misses may warrant query or cache analysis.","Compare read latency, workload, and interval deltas.","OS and Aurora storage caches are not reflected; analytics may naturally have lower ratios.")
add("IO-03","I/O & storage","High TOAST footprint candidates","REVIEW","""
SELECT n.nspname AS schema,c.relname,pg_total_relation_size(c.reltoastrelid) AS toast_bytes,
 pg_total_relation_size(c.oid) AS total_bytes
FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
WHERE c.relkind='r' AND c.reltoastrelid<>0 AND n.nspname NOT IN ('pg_catalog','information_schema')
AND pg_total_relation_size(c.reltoastrelid)>=1073741824 ORDER BY toast_bytes DESC
""","Large out-of-line values may contribute to I/O and retention costs.","Review payload access patterns and retention policies.","Large TOAST is often entirely legitimate; no bloat estimate.")
add("CFG-01","Configuration","Pending restart settings","REVIEW","""
SELECT name,setting,unit,source FROM pg_settings WHERE pending_restart
""","Configured values may not yet be active.","Compare parameter configuration and planned restart schedule.","Pending changes may be intentional.")
add("CFG-02","Configuration","Query identifier unavailable","REVIEW","""
SELECT name,setting FROM pg_settings WHERE name='compute_query_id' AND setting='off'
""","Query identifiers support statement correlation.","Review compute_query_id and extension configuration.","Third-party modules may provide query identifiers.")
add("CFG-03","Configuration","Elevated work_mem baseline","REVIEW","""
SELECT name,setting,unit FROM pg_settings WHERE name='work_mem' AND setting::bigint>=65536
""","Multiple parallel sort/hash operations can multiply memory use.","Review concurrency, hash_mem_multiplier and actual spills; benchmark session-level adjustments.","64 MiB is a review threshold, not a universal safe limit.",source="https://www.postgresql.org/docs/18/runtime-config-resource.html")
add("CFG-04","Configuration","Idle transaction timeout disabled","REVIEW","""
SELECT name,setting,unit FROM pg_settings WHERE name='idle_in_transaction_session_timeout' AND setting='0'
""","Idle transactions may retain old snapshots or locks indefinitely.","Consider role-specific idle transaction timeouts after evaluating batch workflows.","The monitoring session setting may differ from application roles.")
add("SEC-01","Security","Login superuser inventory","REVIEW","""
SELECT rolname FROM pg_roles WHERE rolcanlogin AND rolsuper ORDER BY rolname
""","Superuser logins warrant privileged access review.","Confirm owner, rotation and administrative access controls.","Expected administrators are not automatically vulnerabilities.")
add("SEC-02","Security","Login roles with expired validity","REVIEW","""
SELECT rolname,rolvaliduntil FROM pg_roles WHERE rolcanlogin AND rolvaliduntil<now()
""","Expired password validity may be intentional or indicate stale accounts.","Verify account lifecycle; never automatically alter roles.","Password expiry does not disable non-password authentication.")
add("REP-01","Replication","Inactive replication slots","REVIEW","""
SELECT slot_name,slot_type,database,active,restart_lsn,wal_status FROM pg_replication_slots WHERE NOT active
""","Inactive slots may retain WAL or impede cleanup.","Verify subscriber status and lag/retention before altering slots.","Inactive does not mean abandoned; Aurora storage differs.")
add("REP-02","Replication","Lost or unreserved replication slot WAL","HIGH","""
SELECT slot_name,slot_type,active,wal_status FROM pg_replication_slots WHERE wal_status IN ('lost','unreserved')
""","A consumer may lose access to required WAL.","Review slot retention and subscriber recovery procedures.","Unreserved is not equivalent to already lost.")
add("QRY-01","Query performance","High mean execution time","REVIEW","""
SELECT queryid,calls,round(mean_exec_time::numeric,1) AS mean_ms,round(total_exec_time::numeric,1) AS total_ms
FROM {statements} WHERE dbid=(SELECT oid FROM pg_database WHERE datname=current_database()) AND calls>=20 AND mean_exec_time>=1000 ORDER BY total_exec_time DESC
""","Repeated slow statements may be tuning candidates.","Retrieve query text securely from your monitoring system and review execution plans.","Threshold is a starting point; counters are cumulative.","pg_stat_statements","https://www.postgresql.org/docs/18/pgstatstatements.html")
add("QRY-02","Query performance","Statements with substantial temp writes","REVIEW","""
SELECT queryid,calls,temp_blks_written,round(temp_blks_written::numeric/nullif(calls,0),1) AS blocks_per_call
FROM {statements} WHERE dbid=(SELECT oid FROM pg_database WHERE datname=current_database()) AND temp_blks_written>=10000 ORDER BY temp_blks_written DESC
""","Statements spilling to temp files may benefit from plan or memory tuning.","Inspect temporary I/O, sorts and hashes; benchmark adjustments.","Cumulative blocks are not per-execution memory or peak usage.","pg_stat_statements","https://www.postgresql.org/docs/18/pgstatstatements.html")
add("QRY-03","Query performance","High execution latency variability","REVIEW","""
SELECT queryid,calls,round(mean_exec_time::numeric,1) AS mean_ms,round(stddev_exec_time::numeric,1) AS stddev_ms
FROM {statements} WHERE dbid=(SELECT oid FROM pg_database WHERE datname=current_database()) AND calls>=30 AND mean_exec_time>=50 AND stddev_exec_time>=mean_exec_time ORDER BY stddev_exec_time DESC
""","Variation may indicate skew, blocking or plan instability.","Compare sampled plans, parameters and waits over time.","Variability alone does not prove plan regression.","pg_stat_statements","https://www.postgresql.org/docs/18/pgstatstatements.html")
add("QRY-04","Query performance","High observed planning time ratio","REVIEW","""
SELECT queryid,calls,plans,round(total_plan_time::numeric,1) AS plan_ms,round(total_exec_time::numeric,1) AS exec_ms
FROM {statements} WHERE dbid=(SELECT oid FROM pg_database WHERE datname=current_database()) AND plans>=30 AND total_plan_time>=1000 AND total_plan_time>total_exec_time*0.5 ORDER BY total_plan_time DESC
""","Planning overhead may be significant for repeated statements.","Review query complexity and prepare/cache behavior; benchmark separately.","Only meaningful when pg_stat_statements.track_planning is enabled; no generic/custom plan attribution.","planning","https://www.postgresql.org/docs/18/pgstatstatements.html")
add("AUR-01","Aurora memory","Backends with large allocated memory contexts","REVIEW","""
SELECT m.pid,a.datname,a.query_id,a.state,sum(m.allocated)::numeric AS allocated_bytes,sum(m.used)::numeric AS used_bytes
FROM {memctx}() m LEFT JOIN pg_stat_activity a ON a.pid=m.pid
WHERE m.pid IS NOT NULL GROUP BY m.pid,a.datname,a.query_id,a.state HAVING sum(m.allocated)>=536870912 ORDER BY allocated_bytes DESC
""","Large backend memory contexts are candidates for memory investigation.","Correlate repeated samples with CloudWatch FreeableMemory and OOM logs.","Context values are not total process RSS or proof of the OOM culprit.","aurora_memctx","https://docs.aws.amazon.com/AmazonRDS/latest/AuroraUserGuide/aurora_stat_memctx_usage.html")
add("AUR-02","Aurora plans","Multiple simultaneous plans for one query identifier","REVIEW","""
SELECT query_id,count(DISTINCT plan_id) AS plans,count(*) AS active_sessions FROM {aurora_activity}()
WHERE state='active' AND query_id IS NOT NULL AND plan_id IS NOT NULL
GROUP BY query_id HAVING count(DISTINCT plan_id)>1 ORDER BY active_sessions DESC
""","Concurrent plan variants may warrant investigation.","Compare sampled plans and execution latency against a baseline.","Different parameters can legitimately use different plans.","aurora_activity","https://docs.aws.amazon.com/AmazonRDS/latest/AuroraUserGuide/aurora_stat_activity.html")
add("TX-05","Transactions","Database multixact freeze backlog","HIGH","""
SELECT datname,mxid_age(datminmxid) AS multixact_age FROM pg_database
WHERE datallowconn AND mxid_age(datminmxid)::bigint>=current_setting('autovacuum_multixact_freeze_max_age')::bigint ORDER BY 2 DESC
""","Old multixacts can create additional freeze pressure.","Investigate vacuum progress and table multixact ages.","Global threshold is a trigger, not an imminent failure guarantee.")
add("PART-01","Partitioning","Default partitions containing estimated rows","REVIEW","""
SELECT n.nspname AS schema,p.relname AS parent,c.relname AS default_partition,s.n_live_tup
FROM pg_partitioned_table pt JOIN pg_class p ON p.oid=pt.partrelid JOIN pg_namespace n ON n.oid=p.relnamespace
JOIN pg_class c ON c.oid=pt.partdefid JOIN pg_stat_all_tables s ON s.relid=c.oid
WHERE s.n_live_tup>0 ORDER BY s.n_live_tup DESC
""","Unexpected data in default partitions can indicate missing routing boundaries.","Review partition creation schedule and intended default routing.","Default partitions may deliberately hold valid overflow; estimates may be stale.")
add("CKPT-01","Checkpoints","Requested checkpoint ratio","REVIEW","""
SELECT num_timed,num_requested,stats_reset,round(100.0*num_requested/nullif(num_timed+num_requested,0),1) AS requested_pct
FROM pg_stat_checkpointer WHERE num_timed+num_requested>=10 AND num_requested>=0.3*(num_timed+num_requested)
""","Requested checkpoints may indicate WAL pressure or explicit checkpoint requests.","Compare intervals, WAL growth and checkpoint logs; use provider-specific interpretation.","Aurora storage semantics differ; cumulative ratio does not identify cause.")
add("CON-05","Connections","Sessions with retained old transaction snapshots","HIGH","""
SELECT pid,datname,backend_type,state,age(backend_xmin) AS xmin_age
FROM pg_stat_activity WHERE backend_xmin IS NOT NULL AND age(backend_xmin)>100000000 AND pid<>pg_backend_pid() ORDER BY xmin_age DESC
""","Old snapshots may impede cleanup.","Review transaction ownership and vacuum horizons.","XID consumption varies; age is not elapsed wall-clock time.")
add("WAIT-02","Locks & waits","Sessions waiting on lightweight locks","REVIEW","""
SELECT wait_event,count(*) AS sessions FROM pg_stat_activity WHERE state='active' AND wait_event_type='LWLock' GROUP BY wait_event HAVING count(*)>=2
""","Internal contention may slow concurrent work.","Sample over time and correlate with wait documentation.","Single snapshot cannot measure lost time.")
add("WAIT-03","Locks & waits","Active I/O wait groups","REVIEW","""
SELECT wait_event,count(*) AS sessions FROM pg_stat_activity WHERE state='active' AND wait_event_type='IO' GROUP BY wait_event HAVING count(*)>=3
""","Concentrated I/O waits may indicate resource pressure.","Correlate with storage and query-level read/write metrics.","A busy system can legitimately have I/O waits.")
add("VAC-07","Vacuum & statistics","Long-running vacuum activity","REVIEW","""
SELECT a.pid,p.relid,p.phase,round(extract(epoch FROM now()-a.query_start)) AS seconds
FROM pg_stat_progress_vacuum p JOIN pg_stat_activity a USING(pid) WHERE a.query_start<now()-interval '15 minutes' ORDER BY seconds DESC
""","Long vacuum may consume resources or indicate insufficient throughput.","Observe phase progression and blocking; review vacuum cost settings.","Large relations may legitimately take hours.")
add("IDX-06","Indexes","Low-use large indexes","REVIEW","""
SELECT s.schemaname,s.relname,s.indexrelname,s.idx_scan,pg_relation_size(s.indexrelid) AS bytes
FROM pg_stat_user_indexes s JOIN pg_index i ON i.indexrelid=s.indexrelid
WHERE s.idx_scan BETWEEN 1 AND 10 AND NOT i.indisunique AND NOT i.indisexclusion AND pg_relation_size(s.indexrelid)>104857600 ORDER BY bytes DESC
""","Low-use large indexes deserve write-cost review.","Compare all instances and a representative business cycle.","Rarely used indexes may support critical workloads.")
add("PART-02","Partitioning","Potentially skewed leaf partition sizes","REVIEW","""
SELECT p.inhparent::regclass::text AS parent,count(*) AS children,max(pg_total_relation_size(c.oid)) AS largest_bytes,
 sum(pg_total_relation_size(c.oid)) AS total_bytes
FROM pg_inherits p JOIN pg_class c ON c.oid=p.inhrelid JOIN pg_class par ON par.oid=p.inhparent
WHERE par.relkind='p' AND c.relkind='r' GROUP BY p.inhparent HAVING count(*)>=3 AND sum(pg_total_relation_size(c.oid))>=1073741824
AND max(pg_total_relation_size(c.oid))>0.7*sum(pg_total_relation_size(c.oid))
""","One leaf dominating storage may indicate skew or uneven retention.","Review partition boundaries and workload.","Time partitions may intentionally have uneven sizes.")
add("PART-03","Partitioning","Invalid partitioned indexes","HIGH","""
SELECT n.nspname AS schema,c.relname AS index_name,i.indrelid::regclass::text AS parent_table
FROM pg_class c JOIN pg_index i ON i.indexrelid=c.oid JOIN pg_namespace n ON n.oid=c.relnamespace
WHERE c.relkind='I' AND NOT i.indisvalid
""","An incomplete partitioned index may lack usable child coverage.","Inspect child attachments and ongoing builds.","An in-progress attachment is not a permanent defect.")
add("PART-04","Partitioning","Unvalidated constraints on partitions","REVIEW","""
SELECT c.conrelid::regclass::text AS relation,c.conname,c.contype
FROM pg_constraint c JOIN pg_class t ON t.oid=c.conrelid WHERE t.relispartition AND NOT c.convalidated
""","Unvalidated constraints warrant integrity review.","Identify intentionally deferred validation before scheduling validation.","A staged migration may intentionally leave constraints unvalidated.")
add("IO-04","I/O & storage","Largest relations above 10 GiB","REVIEW","""
SELECT schemaname,relname,pg_relation_size(relid) AS heap_bytes,pg_indexes_size(relid) AS index_bytes,
 pg_total_relation_size(relid) AS total_bytes
FROM pg_stat_user_tables WHERE pg_total_relation_size(relid)>10737418240 ORDER BY total_bytes DESC
""","Large relations dominate storage and maintenance planning.","Review retention, growth and vacuum/index maintenance duration.","Size is not a defect.")
add("IO-05","I/O & storage","JSONB columns lacking a simple GIN index","REVIEW","""
SELECT n.nspname AS schema,t.relname,a.attname FROM pg_attribute a JOIN pg_class t ON t.oid=a.attrelid JOIN pg_namespace n ON n.oid=t.relnamespace
WHERE a.atttypid='jsonb'::regtype AND a.attnum>0 AND NOT a.attisdropped AND t.relkind='r' AND n.nspname NOT IN ('pg_catalog','information_schema')
AND NOT EXISTS(SELECT 1 FROM pg_index i JOIN pg_class c ON c.oid=i.indexrelid JOIN pg_am am ON am.oid=c.relam
 WHERE i.indrelid=t.oid AND i.indisvalid AND am.amname='gin' AND a.attnum=ANY(i.indkey))
""","JSONB predicates may benefit from indexing depending on operators.","Review actual predicates, expression indexes and workload before adding an index.","Not every JSONB column requires GIN; expression and other indexes can be appropriate.")
add("REP-03","Replication","Physical sender replay lag signal","REVIEW","""
SELECT pid,state,replay_lag,write_lag,flush_lag FROM pg_stat_replication WHERE replay_lag>interval '30 seconds'
""","Physical standby replay may be slow.","Check replication sender and receiver state and workload.","Not an Aurora shared-storage replica lag measurement; idle lag may be null.")
add("REP-04","Replication","Archiver failures since reset","REVIEW","""
SELECT archived_count,failed_count,last_failed_time,stats_reset FROM pg_stat_archiver WHERE failed_count>0
""","Failed archive attempts may threaten recovery objectives if persistent.","Review archiver logs and provider-managed backup status.","Aurora handles backups differently; historical failures may be resolved.")
add("REP-05","Replication","WAL generation since reset","REVIEW","""
SELECT wal_bytes,wal_records,wal_fpi,stats_reset FROM pg_stat_wal WHERE wal_bytes>=1073741824
""","Large cumulative WAL volume warrants interval comparison.","Capture successive values and divide by elapsed time when reset identity is unchanged.","A cumulative byte counter alone is not a WAL generation rate.")
add("TX-06","Transactions","Elevated rollback ratio","REVIEW","""
SELECT datname,xact_commit,xact_rollback,stats_reset,round(100.0*xact_rollback/nullif(xact_rollback+xact_commit,0),1) AS rollback_pct
FROM pg_stat_database WHERE datname=current_database() AND xact_commit+xact_rollback>=1000 AND xact_rollback>0.1*(xact_rollback+xact_commit)
""","Frequent rollback may signal application errors or retry storms.","Compare interval deltas with logs and application behavior.","Intentional rollbacks are common; collector read-only transactions also roll back.")
add("TX-07","Transactions","Recovery conflicts on this instance","REVIEW","""
SELECT datname,confl_tablespace,confl_lock,confl_snapshot,confl_bufferpin,confl_deadlock
FROM pg_stat_database_conflicts WHERE confl_tablespace+confl_lock+confl_snapshot+confl_bufferpin+confl_deadlock>0
""","Reader recovery conflicts can interrupt queries.","Compare recent deltas and reader workload; inspect provider-specific behavior.","Cumulative history; not all Aurora reader waits are physical recovery conflicts.")
add("SEC-03","Security","Login roles with elevated attributes","REVIEW","""
SELECT rolname,rolcreaterole,rolcreatedb,rolreplication,rolbypassrls FROM pg_roles WHERE rolcanlogin AND (rolcreaterole OR rolcreatedb OR rolreplication OR rolbypassrls)
""","Powerful roles deserve access review.","Compare grants to approved role inventory.","Service or administrator roles may intentionally have these attributes.")
add("SEC-04","Security","PUBLIC create permission in public schema","REVIEW","""
SELECT nspname FROM pg_namespace n CROSS JOIN LATERAL aclexplode(coalesce(n.nspacl,acldefault('n',n.nspowner))) a WHERE nspname='public' AND grantee=0 AND privilege_type='CREATE'
""","Broad schema creation privileges can increase search-path and object risks.","Review compatibility and schema access requirements.","Some legacy applications intentionally rely on this grant.")
add("SEC-05","Security","Explicit PUBLIC grants on application tables","REVIEW","""
SELECT n.nspname,c.relname,a.privilege_type FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
CROSS JOIN LATERAL aclexplode(c.relacl) a WHERE c.relkind IN ('r','p','v','m') AND a.grantee=0 AND n.nspname NOT IN ('pg_catalog','information_schema')
""","All roles may receive explicit privileges on these objects.","Validate intended application access before revoking anything.","Public reference data may intentionally be readable.")
add("SEC-06","Security","Password validity not explicitly bounded","REVIEW","""
SELECT rolname,rolvaliduntil FROM pg_roles WHERE rolcanlogin AND (rolvaliduntil IS NULL OR rolvaliduntil='infinity'::timestamptz)
""","Unbounded password validity may conflict with organizational policy.","Check authentication method and rotation controls.","IAM, certificates and external authentication may not use password expiry.")
add("SEC-07","Security","Observed unencrypted client connections","REVIEW","""
SELECT a.datname,count(*) AS non_ssl_sessions FROM pg_stat_activity a JOIN pg_stat_ssl s USING(pid)
WHERE a.backend_type='client backend' AND a.pid<>pg_backend_pid() AND NOT s.ssl GROUP BY a.datname
""","Non-TLS client connections may expose traffic.","Verify network path and TLS policy; use certificate validation where appropriate.","Local socket or other transport protection may be acceptable.")
add("QRY-05","Query performance","High cumulative shared-block reads","REVIEW","""
SELECT queryid,calls,shared_blks_read,round(shared_blks_read::numeric/nullif(calls,0),1) AS reads_per_call
FROM {statements} WHERE dbid=(SELECT oid FROM pg_database WHERE datname=current_database()) AND shared_blks_read>=100000 ORDER BY shared_blks_read DESC
""","Read-intensive statements warrant query and I/O investigation.","Compare deltas; review selectivity and plan shape.","Block reads do not necessarily equal physical disk reads.","pg_stat_statements","https://www.postgresql.org/docs/18/pgstatstatements.html")
add("CFG-05","Configuration","Memory-sensitive parallelism settings","REVIEW","""
SELECT name,setting,unit FROM pg_settings WHERE name IN ('max_parallel_workers_per_gather','hash_mem_multiplier') AND ((name='max_parallel_workers_per_gather' AND setting::numeric>=4) OR (name='hash_mem_multiplier' AND setting::numeric>2))
""","Parallel workers and hash budgets may amplify memory demand.","Model simultaneous operators and workers; measure actual context usage.","This setting alone does not establish unsafe memory policy.")
add("IO-06","I/O & storage","Read-intensive relations with low heap hit percentage","REVIEW","""
SELECT schemaname,relname,heap_blks_read,heap_blks_hit,round(100.0*heap_blks_hit/nullif(heap_blks_read+heap_blks_hit,0),1) AS heap_hit_pct
FROM pg_statio_user_tables WHERE heap_blks_read>=10000 AND heap_blks_hit<0.9*(heap_blks_hit+heap_blks_read) ORDER BY heap_blks_read DESC
""","Relation-level buffer misses may contribute to read load.","Compare interval reads and query plans; inspect storage latency.","Cumulative PostgreSQL buffer statistics do not measure external cache or actual physical reads.")
add("IO-07","I/O & storage","Low free-space visibility check: large database","REVIEW","""
SELECT current_database() AS database,pg_database_size(current_database()) AS bytes WHERE pg_database_size(current_database())>107374182400
""","Large database size is useful for capacity and retention planning.","Compare provider storage metrics and historical growth.","Database size is not a free-space measure or fault.")
add("VAC-08","Vacuum & statistics","Large update-heavy tables with low HOT ratio","REVIEW","""
SELECT schemaname,relname,n_tup_upd,n_tup_hot_upd,round(100.0*n_tup_hot_upd/nullif(n_tup_upd,0),1) AS hot_pct
FROM pg_stat_user_tables WHERE n_tup_upd>=10000 AND n_tup_hot_upd<0.2*n_tup_upd ORDER BY n_tup_upd DESC
""","Low HOT activity may increase index maintenance and WAL.","Review indexed column changes, fillfactor and workload.","HOT eligibility depends on changed indexed columns and available page space.")
add("VAC-09","Vacuum & statistics","High table insert backlog since vacuum","REVIEW","""
SELECT schemaname,relname,n_ins_since_vacuum,n_live_tup,last_autovacuum
FROM pg_stat_user_tables WHERE n_ins_since_vacuum>=100000 AND n_ins_since_vacuum>=0.2*n_live_tup ORDER BY n_ins_since_vacuum DESC
""","Insert-intensive tables may need freeze and visibility-map maintenance.","Check insert-triggered vacuum configuration and workload.","Visibility-map state and per-table thresholds differ; inserts alone do not prove backlog.")
add("VAC-10","Vacuum & statistics","Vacuum freeze horizon retained by replication slots","REVIEW","""
SELECT slot_name,slot_type,active,age(xmin) AS xmin_age,age(catalog_xmin) AS catalog_age
FROM pg_replication_slots WHERE (xmin IS NOT NULL AND age(xmin)>100000000) OR (catalog_xmin IS NOT NULL AND age(catalog_xmin)>100000000)
""","A replication slot can retain tuples required by a consumer.","Review consumer state and retention with ownership.","Never drop a slot without confirming downstream requirements.")
add("PART-05","Partitioning","Partitioned index missing direct child attachment","REVIEW","""
SELECT pi.indexrelid::regclass::text AS parent_index,ti.inhrelid::regclass::text AS child_table
FROM pg_index pi JOIN pg_class ix ON ix.oid=pi.indexrelid JOIN pg_inherits ti ON ti.inhparent=pi.indrelid
WHERE ix.relkind='I' AND NOT EXISTS(SELECT 1 FROM pg_inherits ii JOIN pg_index ci ON ci.indexrelid=ii.inhrelid WHERE ii.inhparent=pi.indexrelid AND ci.indrelid=ti.inhrelid)
""","Child partitions may not have a matching attached index.","Inspect index build/attachment progress and child definitions.","Partition onboarding or staged index builds can temporarily produce this result.")
add("PART-06","Partitioning","Partition parents with many direct children","REVIEW","""
SELECT p.inhparent::regclass::text AS parent,count(*) AS direct_children FROM pg_inherits p JOIN pg_class c ON c.oid=p.inhparent WHERE c.relkind='p' GROUP BY p.inhparent HAVING count(*)>=500
""","Large partition counts may increase planning and catalog overhead.","Benchmark representative queries and confirm pruning.","High partition count alone does not imply poor performance.")
add("SEC-08","Security","Row security disabled on tables with policies","REVIEW","""
SELECT n.nspname,c.relname,count(p.oid) AS policies FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace JOIN pg_policy p ON p.polrelid=c.oid WHERE NOT c.relrowsecurity GROUP BY 1,2
""","Policies exist but row security is disabled.","Confirm access design with security owner before enabling RLS.","Policies may be staged or intentionally disabled.")
add("SEC-09","Security","Security-definer functions without fixed search path","REVIEW","""
SELECT n.nspname,p.proname,p.oid FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace
WHERE p.prosecdef AND n.nspname NOT IN ('pg_catalog','information_schema') AND NOT EXISTS(SELECT 1 FROM unnest(p.proconfig) AS conf WHERE conf LIKE 'search_path=%')
""","Unexpected object resolution can create privilege risks.","Review ownership, qualification, privileges and trusted search path.","Fully qualified functions may be safe; absence of a setting is a review signal.")
add("CFG-06","Configuration","I/O timing collection disabled","REVIEW","""
SELECT name,setting FROM pg_settings WHERE name='track_io_timing' AND setting='off'
""","Block timing cannot be attributed when I/O timing is disabled.","Benchmark overhead and approve enabling diagnostic timing if needed.","Provider telemetry may supply alternate evidence.")
add("CFG-07","Configuration","Autovacuum memory inherits maintenance memory","REVIEW","""
SELECT v.setting AS autovacuum_work_mem,m.setting AS maintenance_work_mem,m.unit FROM pg_settings v CROSS JOIN pg_settings m WHERE v.name='autovacuum_work_mem' AND v.setting='-1' AND m.name='maintenance_work_mem' AND m.setting::bigint>=262144
""","Inherited maintenance memory may multiply across autovacuum workers.","Review worker concurrency and memory requirement against observed memory.","Settings are not actual allocations; worker memory use depends on work.")
add("CFG-08","Configuration","Large temp buffer setting","REVIEW","""
SELECT name,setting,unit FROM pg_settings WHERE name='temp_buffers' AND setting::bigint*current_setting('block_size')::bigint>=67108864
""","Concurrent sessions using temporary tables may consume additional local memory.","Check actual local temporary table use and session overrides.","Temp buffers allocate as used; setting is not actual usage.")
add("CFG-09","Configuration","Statement statistics eviction risk","REVIEW","""
SELECT name,setting FROM pg_settings WHERE name='pg_stat_statements.max' AND setting::int<5000
""","A small statement catalog may lose infrequently executed entries.","Measure pg_stat_statements_info.dealloc over time; size based on workload.","A small workload can be adequately tracked with fewer entries.")
add("TX-08","Transactions","Unvalidated foreign keys or check constraints","REVIEW","""
SELECT conrelid::regclass::text AS relation,conname,contype FROM pg_constraint WHERE contype IN ('f','c') AND NOT convalidated
""","Existing rows may not have been validated against staged constraints.","Review migration history and schedule validation where necessary.","NOT VALID can be intentionally used for safe staged changes.")
add("IDX-07","Indexes","Non-unique large partial indexes with zero observed scans","REVIEW","""
SELECT s.schemaname,s.relname,s.indexrelname,pg_relation_size(s.indexrelid) AS bytes
FROM pg_stat_user_indexes s JOIN pg_index i ON i.indexrelid=s.indexrelid WHERE i.indpred IS NOT NULL AND NOT i.indisunique AND NOT i.indisexclusion AND s.idx_scan=0 AND pg_relation_size(s.indexrelid)>10485760 ORDER BY bytes DESC
""","Partial indexes with limited observed usage warrant predicate review.","Review predicate selectivity and every instance over a representative period.","Rarely used partial indexes can be crucial for targeted workloads.")
add("QRY-06","Query performance","Repeated statements with high planning counts","REVIEW","""
SELECT queryid,calls,plans,round(100.0*plans/nullif(calls,0),1) AS plans_per_100_calls
FROM {statements} WHERE dbid=(SELECT oid FROM pg_database WHERE datname=current_database()) AND calls>=100 AND plans>=0.8*calls ORDER BY plans DESC
""","Repeated planning may contribute to overhead.","Assess plan cache mode and prepared statement lifecycle from application session evidence.","Planning tracking required; plans/calls does not identify generic-versus-custom plans.","planning")
