\set ON_ERROR_STOP on
\pset pager off
\echo pgHealth Insights v0.3.0 | PostgreSQL 17/18
SET default_transaction_read_only=on;
SET search_path=pg_catalog;
SET statement_timeout='5s';
SET lock_timeout='1s';
SELECT current_setting('server_version_num')::int BETWEEN 170000 AND 189999 AS version_ok,
 pg_has_role(current_user,'pg_read_all_stats','USAGE') AS stats_ok,
 EXISTS(SELECT 1 FROM pg_extension WHERE extname='pg_stat_statements') AS statements_ok,
 coalesce(current_setting('pg_stat_statements.track_planning',true),'off')='on' AS planning_ok,
 to_regprocedure('pg_catalog.aurora_stat_memctx_usage()') IS NOT NULL AS aurora_memctx_ok,
 to_regprocedure('pg_catalog.aurora_stat_activity()') IS NOT NULL AS aurora_activity_ok
\gset
\if :version_ok
\else
\echo Unsupported server version; this preview supports 17 and 18.
\quit
\endif
\if :statements_ok
SELECT n.nspname AS stat_schema FROM pg_extension e JOIN pg_namespace n ON n.oid=e.extnamespace WHERE e.extname='pg_stat_statements'
\gset
\endif
\set ON_ERROR_STOP off
\echo Results are candidate evidence, not confirmed incidents. No changes are executed.

\echo ==== CON-01 | HIGH | Client connection headroom ====
\if :stats_ok
BEGIN READ ONLY;
WITH candidates AS MATERIALIZED (SELECT count(*) AS client_sessions, current_setting('max_connections')::int AS max_connections,
 round(100.0*count(*)/current_setting('max_connections')::int,1) AS pct
FROM pg_stat_activity WHERE backend_type='client backend'
HAVING count(*) >= .8*current_setting('max_connections')::int) SELECT * FROM candidates LIMIT 20;
\if :ERROR
\echo ERROR SQLSTATE :SQLSTATE
\else
\echo Completed - zero rows means no candidate matched.
\endif
ROLLBACK;
\else
\echo SKIPPED capability stats_ok unavailable
\endif

\echo ==== CON-02 | HIGH | Idle transactions older than 5 minutes ====
\if :stats_ok
BEGIN READ ONLY;
WITH candidates AS MATERIALIZED (SELECT pid, datname, usename, round(extract(epoch from now()-xact_start)) AS transaction_seconds
FROM pg_stat_activity WHERE pid<>pg_backend_pid() AND state LIKE 'idle in transaction%' AND xact_start<now()-interval '5 minutes'
ORDER BY xact_start) SELECT * FROM candidates LIMIT 20;
\if :ERROR
\echo ERROR SQLSTATE :SQLSTATE
\else
\echo Completed - zero rows means no candidate matched.
\endif
ROLLBACK;
\else
\echo SKIPPED capability stats_ok unavailable
\endif

\echo ==== CON-03 | REVIEW | Active statements older than 5 minutes ====
\if :stats_ok
BEGIN READ ONLY;
WITH candidates AS MATERIALIZED (SELECT pid, datname, query_id, wait_event_type, wait_event, round(extract(epoch from now()-query_start)) AS seconds
FROM pg_stat_activity WHERE pid<>pg_backend_pid() AND state='active' AND query_start<now()-interval '5 minutes'
ORDER BY query_start) SELECT * FROM candidates LIMIT 20;
\if :ERROR
\echo ERROR SQLSTATE :SQLSTATE
\else
\echo Completed - zero rows means no candidate matched.
\endif
ROLLBACK;
\else
\echo SKIPPED capability stats_ok unavailable
\endif

\echo ==== CON-04 | REVIEW | Idle connections older than 1 hour ====
\if :stats_ok
BEGIN READ ONLY;
WITH candidates AS MATERIALIZED (SELECT datname, usename, application_name, count(*) AS idle_sessions FROM pg_stat_activity
WHERE backend_type='client backend' AND state='idle' AND state_change<now()-interval '1 hour'
GROUP BY 1,2,3 ORDER BY 4 DESC) SELECT * FROM candidates LIMIT 20;
\if :ERROR
\echo ERROR SQLSTATE :SQLSTATE
\else
\echo Completed - zero rows means no candidate matched.
\endif
ROLLBACK;
\else
\echo SKIPPED capability stats_ok unavailable
\endif

\echo ==== LCK-01 | HIGH | Blocked sessions older than 30 seconds ====
\if :stats_ok
BEGIN READ ONLY;
WITH candidates AS MATERIALIZED (SELECT pid, datname, query_id, pg_blocking_pids(pid) AS blockers,
 round(extract(epoch from now()-query_start)) AS statement_seconds
FROM pg_stat_activity WHERE wait_event_type='Lock' AND query_start<now()-interval '30 seconds' AND pid<>pg_backend_pid()
ORDER BY query_start) SELECT * FROM candidates LIMIT 20;
\if :ERROR
\echo ERROR SQLSTATE :SQLSTATE
\else
\echo Completed - zero rows means no candidate matched.
\endif
ROLLBACK;
\else
\echo SKIPPED capability stats_ok unavailable
\endif

\echo ==== LCK-02 | REVIEW | Lock wait concentration ====
\if :stats_ok
BEGIN READ ONLY;
WITH candidates AS MATERIALIZED (SELECT locktype, mode, count(*) AS waiting FROM pg_locks WHERE NOT granted GROUP BY 1,2 HAVING count(*)>=3 ORDER BY 3 DESC) SELECT * FROM candidates LIMIT 20;
\if :ERROR
\echo ERROR SQLSTATE :SQLSTATE
\else
\echo Completed - zero rows means no candidate matched.
\endif
ROLLBACK;
\else
\echo SKIPPED capability stats_ok unavailable
\endif

\echo ==== WAIT-01 | REVIEW | Active non-client wait concentration ====
\if :stats_ok
BEGIN READ ONLY;
WITH candidates AS MATERIALIZED (SELECT wait_event_type,wait_event,count(*) AS active_waiters FROM pg_stat_activity
WHERE state='active' AND wait_event_type IS NOT NULL AND wait_event_type<>'Client' AND pid<>pg_backend_pid()
GROUP BY 1,2 HAVING count(*)>=3 ORDER BY 3 DESC) SELECT * FROM candidates LIMIT 20;
\if :ERROR
\echo ERROR SQLSTATE :SQLSTATE
\else
\echo Completed - zero rows means no candidate matched.
\endif
ROLLBACK;
\else
\echo SKIPPED capability stats_ok unavailable
\endif

\echo ==== TX-01 | CRITICAL | Database wraparound proximity ====
BEGIN READ ONLY;
WITH candidates AS MATERIALIZED (SELECT datname, age(datfrozenxid) AS xid_age, current_setting('autovacuum_freeze_max_age')::bigint AS freeze_max_age
FROM pg_database WHERE datallowconn AND age(datfrozenxid)::bigint>=1900000000 ORDER BY 2 DESC) SELECT * FROM candidates LIMIT 20;
\if :ERROR
\echo ERROR SQLSTATE :SQLSTATE
\else
\echo Completed - zero rows means no candidate matched.
\endif
ROLLBACK;

\echo ==== TX-02 | HIGH | Database freeze backlog ====
BEGIN READ ONLY;
WITH candidates AS MATERIALIZED (SELECT datname, age(datfrozenxid) AS xid_age FROM pg_database
WHERE datallowconn AND age(datfrozenxid)::bigint >= current_setting('autovacuum_freeze_max_age')::bigint ORDER BY 2 DESC) SELECT * FROM candidates LIMIT 20;
\if :ERROR
\echo ERROR SQLSTATE :SQLSTATE
\else
\echo Completed - zero rows means no candidate matched.
\endif
ROLLBACK;

\echo ==== TX-03 | HIGH | Old prepared transactions ====
BEGIN READ ONLY;
WITH candidates AS MATERIALIZED (SELECT gid, prepared, owner, database FROM pg_prepared_xacts WHERE prepared<now()-interval '1 hour' ORDER BY prepared) SELECT * FROM candidates LIMIT 20;
\if :ERROR
\echo ERROR SQLSTATE :SQLSTATE
\else
\echo Completed - zero rows means no candidate matched.
\endif
ROLLBACK;

\echo ==== TX-04 | REVIEW | Deadlocks recorded since statistics reset ====
BEGIN READ ONLY;
WITH candidates AS MATERIALIZED (SELECT datname,deadlocks,stats_reset FROM pg_stat_database WHERE datname=current_database() AND deadlocks>0) SELECT * FROM candidates LIMIT 20;
\if :ERROR
\echo ERROR SQLSTATE :SQLSTATE
\else
\echo Completed - zero rows means no candidate matched.
\endif
ROLLBACK;

\echo ==== VAC-01 | HIGH | Autovacuum disabled globally ====
BEGIN READ ONLY;
WITH candidates AS MATERIALIZED (SELECT name,setting FROM pg_settings WHERE name='autovacuum' AND setting='off') SELECT * FROM candidates LIMIT 20;
\if :ERROR
\echo ERROR SQLSTATE :SQLSTATE
\else
\echo Completed - zero rows means no candidate matched.
\endif
ROLLBACK;

\echo ==== VAC-02 | REVIEW | Large dead-tuple backlog ====
BEGIN READ ONLY;
WITH candidates AS MATERIALIZED (SELECT schemaname,relname,n_live_tup,n_dead_tup,round(100.0*n_dead_tup/nullif(n_live_tup+n_dead_tup,0),1) AS dead_tuple_pct
FROM pg_stat_user_tables WHERE n_dead_tup>=10000 AND n_dead_tup>0.2*(n_live_tup+n_dead_tup) ORDER BY n_dead_tup DESC) SELECT * FROM candidates LIMIT 20;
\if :ERROR
\echo ERROR SQLSTATE :SQLSTATE
\else
\echo Completed - zero rows means no candidate matched.
\endif
ROLLBACK;

\echo ==== VAC-03 | REVIEW | High modification count since analyze ====
BEGIN READ ONLY;
WITH candidates AS MATERIALIZED (SELECT schemaname,relname,n_live_tup,n_mod_since_analyze,last_analyze,last_autoanalyze
FROM pg_stat_user_tables WHERE n_mod_since_analyze>=10000 AND n_mod_since_analyze>0.2*n_live_tup ORDER BY n_mod_since_analyze DESC) SELECT * FROM candidates LIMIT 20;
\if :ERROR
\echo ERROR SQLSTATE :SQLSTATE
\else
\echo Completed - zero rows means no candidate matched.
\endif
ROLLBACK;

\echo ==== VAC-04 | HIGH | Relation freeze age exceeds global trigger ====
BEGIN READ ONLY;
WITH candidates AS MATERIALIZED (SELECT n.nspname AS schema,c.relname,age(c.relfrozenxid) AS xid_age
FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
WHERE c.relkind IN ('r','m','t') AND age(c.relfrozenxid)::bigint>=current_setting('autovacuum_freeze_max_age')::bigint ORDER BY 3 DESC) SELECT * FROM candidates LIMIT 20;
\if :ERROR
\echo ERROR SQLSTATE :SQLSTATE
\else
\echo Completed - zero rows means no candidate matched.
\endif
ROLLBACK;

\echo ==== VAC-05 | HIGH | Table-level autovacuum disabled ====
BEGIN READ ONLY;
WITH candidates AS MATERIALIZED (SELECT n.nspname AS schema,c.relname,c.reloptions FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
WHERE c.relkind IN ('r','m') AND 'autovacuum_enabled=false'=ANY(c.reloptions)) SELECT * FROM candidates LIMIT 20;
\if :ERROR
\echo ERROR SQLSTATE :SQLSTATE
\else
\echo Completed - zero rows means no candidate matched.
\endif
ROLLBACK;

\echo ==== VAC-06 | REVIEW | Large relations with no observed ANALYZE ====
BEGIN READ ONLY;
WITH candidates AS MATERIALIZED (SELECT schemaname,relname,n_live_tup,last_analyze,last_autoanalyze
FROM pg_stat_user_tables WHERE n_live_tup>=10000 AND last_analyze IS NULL AND last_autoanalyze IS NULL ORDER BY n_live_tup DESC) SELECT * FROM candidates LIMIT 20;
\if :ERROR
\echo ERROR SQLSTATE :SQLSTATE
\else
\echo Completed - zero rows means no candidate matched.
\endif
ROLLBACK;

\echo ==== IDX-01 | HIGH | Invalid or not-ready indexes ====
BEGIN READ ONLY;
WITH candidates AS MATERIALIZED (SELECT n.nspname AS schema,t.relname AS table_name,i.relname AS index_name,x.indisvalid,x.indisready
FROM pg_index x JOIN pg_class t ON t.oid=x.indrelid JOIN pg_class i ON i.oid=x.indexrelid JOIN pg_namespace n ON n.oid=t.relnamespace
WHERE NOT x.indisvalid OR NOT x.indisready) SELECT * FROM candidates LIMIT 20;
\if :ERROR
\echo ERROR SQLSTATE :SQLSTATE
\else
\echo Completed - zero rows means no candidate matched.
\endif
ROLLBACK;

\echo ==== IDX-02 | REVIEW | Large unused non-constraint indexes ====
BEGIN READ ONLY;
WITH candidates AS MATERIALIZED (SELECT s.schemaname,s.relname,s.indexrelname,s.idx_scan,pg_relation_size(s.indexrelid) AS bytes
FROM pg_stat_user_indexes s JOIN pg_index x ON x.indexrelid=s.indexrelid
WHERE s.idx_scan=0 AND NOT x.indisunique AND NOT x.indisprimary AND NOT x.indisexclusion
AND pg_relation_size(s.indexrelid)>=100*1024*1024
ORDER BY bytes DESC) SELECT * FROM candidates LIMIT 20;
\if :ERROR
\echo ERROR SQLSTATE :SQLSTATE
\else
\echo Completed - zero rows means no candidate matched.
\endif
ROLLBACK;

\echo ==== IDX-03 | REVIEW | Potential redundant simple indexes ====
BEGIN READ ONLY;
WITH candidates AS MATERIALIZED (SELECT n.nspname AS schema,t.relname AS table_name,a.relname AS index_a,b.relname AS index_b
FROM pg_index x JOIN pg_index y ON x.indrelid=y.indrelid AND x.indexrelid<y.indexrelid
JOIN pg_class a ON a.oid=x.indexrelid JOIN pg_class b ON b.oid=y.indexrelid
JOIN pg_class t ON t.oid=x.indrelid JOIN pg_namespace n ON n.oid=t.relnamespace
WHERE a.relam=b.relam AND x.indkey=y.indkey AND x.indclass=y.indclass AND x.indcollation=y.indcollation
AND x.indoption=y.indoption AND x.indnkeyatts=y.indnkeyatts AND x.indnatts=y.indnatts
AND x.indexprs IS NULL AND y.indexprs IS NULL AND x.indpred IS NULL AND y.indpred IS NULL
AND NOT x.indisunique AND NOT y.indisunique AND NOT x.indisexclusion AND NOT y.indisexclusion
AND x.indisvalid AND y.indisvalid) SELECT * FROM candidates LIMIT 20;
\if :ERROR
\echo ERROR SQLSTATE :SQLSTATE
\else
\echo Completed - zero rows means no candidate matched.
\endif
ROLLBACK;

\echo ==== IDX-04 | REVIEW | Foreign keys without a matching leading index ====
BEGIN READ ONLY;
WITH candidates AS MATERIALIZED (SELECT n.nspname AS schema,t.relname AS table_name,c.conname
FROM pg_constraint c JOIN pg_class t ON t.oid=c.conrelid JOIN pg_namespace n ON n.oid=t.relnamespace
WHERE c.contype='f' AND t.relkind='r' AND NOT EXISTS (
 SELECT 1 FROM pg_index i JOIN pg_class ic ON ic.oid=i.indexrelid JOIN pg_am am ON am.oid=ic.relam
 WHERE i.indrelid=c.conrelid AND i.indisvalid AND i.indisready AND i.indpred IS NULL AND am.amname='btree'
 AND i.indnkeyatts>=cardinality(c.conkey)
 AND ARRAY(SELECT k FROM unnest(i.indkey) WITH ORDINALITY AS z(k,o) WHERE o<=cardinality(c.conkey) ORDER BY k)
 = ARRAY(SELECT k FROM unnest(c.conkey) AS z(k) ORDER BY k)
)) SELECT * FROM candidates LIMIT 20;
\if :ERROR
\echo ERROR SQLSTATE :SQLSTATE
\else
\echo Completed - zero rows means no candidate matched.
\endif
ROLLBACK;

\echo ==== IDX-05 | REVIEW | Large tables with frequent sequential scans ====
BEGIN READ ONLY;
WITH candidates AS MATERIALIZED (SELECT schemaname,relname,seq_scan,idx_scan,n_live_tup,seq_tup_read FROM pg_stat_user_tables
WHERE n_live_tup>=100000 AND seq_scan>=100 AND seq_tup_read>=1000000 ORDER BY seq_tup_read DESC) SELECT * FROM candidates LIMIT 20;
\if :ERROR
\echo ERROR SQLSTATE :SQLSTATE
\else
\echo Completed - zero rows means no candidate matched.
\endif
ROLLBACK;

\echo ==== IO-01 | REVIEW | Large cumulative temporary writes ====
BEGIN READ ONLY;
WITH candidates AS MATERIALIZED (SELECT datname,temp_files,temp_bytes,stats_reset FROM pg_stat_database WHERE datname=current_database() AND temp_bytes>=1073741824) SELECT * FROM candidates LIMIT 20;
\if :ERROR
\echo ERROR SQLSTATE :SQLSTATE
\else
\echo Completed - zero rows means no candidate matched.
\endif
ROLLBACK;

\echo ==== IO-02 | REVIEW | Low shared buffer hit ratio ====
BEGIN READ ONLY;
WITH candidates AS MATERIALIZED (SELECT datname,blks_hit,blks_read,round(100.0*blks_hit/nullif(blks_hit+blks_read,0),1) AS hit_pct,stats_reset
FROM pg_stat_database WHERE datname=current_database() AND blks_hit+blks_read>=10000 AND blks_hit<0.9*(blks_hit+blks_read)) SELECT * FROM candidates LIMIT 20;
\if :ERROR
\echo ERROR SQLSTATE :SQLSTATE
\else
\echo Completed - zero rows means no candidate matched.
\endif
ROLLBACK;

\echo ==== IO-03 | REVIEW | High TOAST footprint candidates ====
BEGIN READ ONLY;
WITH candidates AS MATERIALIZED (SELECT n.nspname AS schema,c.relname,pg_total_relation_size(c.reltoastrelid) AS toast_bytes,
 pg_total_relation_size(c.oid) AS total_bytes
FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
WHERE c.relkind='r' AND c.reltoastrelid<>0 AND n.nspname NOT IN ('pg_catalog','information_schema')
AND pg_total_relation_size(c.reltoastrelid)>=1073741824 ORDER BY toast_bytes DESC) SELECT * FROM candidates LIMIT 20;
\if :ERROR
\echo ERROR SQLSTATE :SQLSTATE
\else
\echo Completed - zero rows means no candidate matched.
\endif
ROLLBACK;

\echo ==== CFG-01 | REVIEW | Pending restart settings ====
BEGIN READ ONLY;
WITH candidates AS MATERIALIZED (SELECT name,setting,unit,source FROM pg_settings WHERE pending_restart) SELECT * FROM candidates LIMIT 20;
\if :ERROR
\echo ERROR SQLSTATE :SQLSTATE
\else
\echo Completed - zero rows means no candidate matched.
\endif
ROLLBACK;

\echo ==== CFG-02 | REVIEW | Query identifier unavailable ====
BEGIN READ ONLY;
WITH candidates AS MATERIALIZED (SELECT name,setting FROM pg_settings WHERE name='compute_query_id' AND setting='off') SELECT * FROM candidates LIMIT 20;
\if :ERROR
\echo ERROR SQLSTATE :SQLSTATE
\else
\echo Completed - zero rows means no candidate matched.
\endif
ROLLBACK;

\echo ==== CFG-03 | REVIEW | Elevated work_mem baseline ====
BEGIN READ ONLY;
WITH candidates AS MATERIALIZED (SELECT name,setting,unit FROM pg_settings WHERE name='work_mem' AND setting::bigint>=65536) SELECT * FROM candidates LIMIT 20;
\if :ERROR
\echo ERROR SQLSTATE :SQLSTATE
\else
\echo Completed - zero rows means no candidate matched.
\endif
ROLLBACK;

\echo ==== CFG-04 | REVIEW | Idle transaction timeout disabled ====
BEGIN READ ONLY;
WITH candidates AS MATERIALIZED (SELECT name,setting,unit FROM pg_settings WHERE name='idle_in_transaction_session_timeout' AND setting='0') SELECT * FROM candidates LIMIT 20;
\if :ERROR
\echo ERROR SQLSTATE :SQLSTATE
\else
\echo Completed - zero rows means no candidate matched.
\endif
ROLLBACK;

\echo ==== SEC-01 | REVIEW | Login superuser inventory ====
BEGIN READ ONLY;
WITH candidates AS MATERIALIZED (SELECT rolname FROM pg_roles WHERE rolcanlogin AND rolsuper ORDER BY rolname) SELECT * FROM candidates LIMIT 20;
\if :ERROR
\echo ERROR SQLSTATE :SQLSTATE
\else
\echo Completed - zero rows means no candidate matched.
\endif
ROLLBACK;

\echo ==== SEC-02 | REVIEW | Login roles with expired validity ====
BEGIN READ ONLY;
WITH candidates AS MATERIALIZED (SELECT rolname,rolvaliduntil FROM pg_roles WHERE rolcanlogin AND rolvaliduntil<now()) SELECT * FROM candidates LIMIT 20;
\if :ERROR
\echo ERROR SQLSTATE :SQLSTATE
\else
\echo Completed - zero rows means no candidate matched.
\endif
ROLLBACK;

\echo ==== REP-01 | REVIEW | Inactive replication slots ====
BEGIN READ ONLY;
WITH candidates AS MATERIALIZED (SELECT slot_name,slot_type,database,active,restart_lsn,wal_status FROM pg_replication_slots WHERE NOT active) SELECT * FROM candidates LIMIT 20;
\if :ERROR
\echo ERROR SQLSTATE :SQLSTATE
\else
\echo Completed - zero rows means no candidate matched.
\endif
ROLLBACK;

\echo ==== REP-02 | HIGH | Lost or unreserved replication slot WAL ====
BEGIN READ ONLY;
WITH candidates AS MATERIALIZED (SELECT slot_name,slot_type,active,wal_status FROM pg_replication_slots WHERE wal_status IN ('lost','unreserved')) SELECT * FROM candidates LIMIT 20;
\if :ERROR
\echo ERROR SQLSTATE :SQLSTATE
\else
\echo Completed - zero rows means no candidate matched.
\endif
ROLLBACK;

\echo ==== QRY-01 | REVIEW | High mean execution time ====
\if :stats_ok
\if :statements_ok
BEGIN READ ONLY;
WITH candidates AS MATERIALIZED (SELECT queryid,calls,round(mean_exec_time::numeric,1) AS mean_ms,round(total_exec_time::numeric,1) AS total_ms
FROM :"stat_schema".pg_stat_statements WHERE dbid=(SELECT oid FROM pg_database WHERE datname=current_database()) AND calls>=20 AND mean_exec_time>=1000 ORDER BY total_exec_time DESC) SELECT * FROM candidates LIMIT 20;
\if :ERROR
\echo ERROR SQLSTATE :SQLSTATE
\else
\echo Completed - zero rows means no candidate matched.
\endif
ROLLBACK;
\else
\echo SKIPPED capability statements_ok unavailable
\endif
\else
\echo SKIPPED capability stats_ok unavailable
\endif

\echo ==== QRY-02 | REVIEW | Statements with substantial temp writes ====
\if :stats_ok
\if :statements_ok
BEGIN READ ONLY;
WITH candidates AS MATERIALIZED (SELECT queryid,calls,temp_blks_written,round(temp_blks_written::numeric/nullif(calls,0),1) AS blocks_per_call
FROM :"stat_schema".pg_stat_statements WHERE dbid=(SELECT oid FROM pg_database WHERE datname=current_database()) AND temp_blks_written>=10000 ORDER BY temp_blks_written DESC) SELECT * FROM candidates LIMIT 20;
\if :ERROR
\echo ERROR SQLSTATE :SQLSTATE
\else
\echo Completed - zero rows means no candidate matched.
\endif
ROLLBACK;
\else
\echo SKIPPED capability statements_ok unavailable
\endif
\else
\echo SKIPPED capability stats_ok unavailable
\endif

\echo ==== QRY-03 | REVIEW | High execution latency variability ====
\if :stats_ok
\if :statements_ok
BEGIN READ ONLY;
WITH candidates AS MATERIALIZED (SELECT queryid,calls,round(mean_exec_time::numeric,1) AS mean_ms,round(stddev_exec_time::numeric,1) AS stddev_ms
FROM :"stat_schema".pg_stat_statements WHERE dbid=(SELECT oid FROM pg_database WHERE datname=current_database()) AND calls>=30 AND mean_exec_time>=50 AND stddev_exec_time>=mean_exec_time ORDER BY stddev_exec_time DESC) SELECT * FROM candidates LIMIT 20;
\if :ERROR
\echo ERROR SQLSTATE :SQLSTATE
\else
\echo Completed - zero rows means no candidate matched.
\endif
ROLLBACK;
\else
\echo SKIPPED capability statements_ok unavailable
\endif
\else
\echo SKIPPED capability stats_ok unavailable
\endif

\echo ==== QRY-04 | REVIEW | High observed planning time ratio ====
\if :stats_ok
\if :statements_ok
\if :planning_ok
BEGIN READ ONLY;
WITH candidates AS MATERIALIZED (SELECT queryid,calls,plans,round(total_plan_time::numeric,1) AS plan_ms,round(total_exec_time::numeric,1) AS exec_ms
FROM :"stat_schema".pg_stat_statements WHERE dbid=(SELECT oid FROM pg_database WHERE datname=current_database()) AND plans>=30 AND total_plan_time>=1000 AND total_plan_time>total_exec_time*0.5 ORDER BY total_plan_time DESC) SELECT * FROM candidates LIMIT 20;
\if :ERROR
\echo ERROR SQLSTATE :SQLSTATE
\else
\echo Completed - zero rows means no candidate matched.
\endif
ROLLBACK;
\else
\echo SKIPPED capability planning_ok unavailable
\endif
\else
\echo SKIPPED capability statements_ok unavailable
\endif
\else
\echo SKIPPED capability stats_ok unavailable
\endif

\echo ==== AUR-01 | REVIEW | Backends with large allocated memory contexts ====
\if :stats_ok
\if :aurora_memctx_ok
BEGIN READ ONLY;
WITH candidates AS MATERIALIZED (SELECT m.pid,a.datname,a.query_id,a.state,sum(m.allocated)::numeric AS allocated_bytes,sum(m.used)::numeric AS used_bytes
FROM pg_catalog.aurora_stat_memctx_usage() m LEFT JOIN pg_stat_activity a ON a.pid=m.pid
WHERE m.pid IS NOT NULL GROUP BY m.pid,a.datname,a.query_id,a.state HAVING sum(m.allocated)>=536870912 ORDER BY allocated_bytes DESC) SELECT * FROM candidates LIMIT 20;
\if :ERROR
\echo ERROR SQLSTATE :SQLSTATE
\else
\echo Completed - zero rows means no candidate matched.
\endif
ROLLBACK;
\else
\echo SKIPPED capability aurora_memctx_ok unavailable
\endif
\else
\echo SKIPPED capability stats_ok unavailable
\endif

\echo ==== AUR-02 | REVIEW | Multiple simultaneous plans for one query identifier ====
\if :stats_ok
\if :aurora_activity_ok
BEGIN READ ONLY;
WITH candidates AS MATERIALIZED (SELECT query_id,count(DISTINCT plan_id) AS plans,count(*) AS active_sessions FROM pg_catalog.aurora_stat_activity()
WHERE state='active' AND query_id IS NOT NULL AND plan_id IS NOT NULL
GROUP BY query_id HAVING count(DISTINCT plan_id)>1 ORDER BY active_sessions DESC) SELECT * FROM candidates LIMIT 20;
\if :ERROR
\echo ERROR SQLSTATE :SQLSTATE
\else
\echo Completed - zero rows means no candidate matched.
\endif
ROLLBACK;
\else
\echo SKIPPED capability aurora_activity_ok unavailable
\endif
\else
\echo SKIPPED capability stats_ok unavailable
\endif

\echo ==== TX-05 | HIGH | Database multixact freeze backlog ====
BEGIN READ ONLY;
WITH candidates AS MATERIALIZED (SELECT datname,mxid_age(datminmxid) AS multixact_age FROM pg_database
WHERE datallowconn AND mxid_age(datminmxid)::bigint>=current_setting('autovacuum_multixact_freeze_max_age')::bigint ORDER BY 2 DESC) SELECT * FROM candidates LIMIT 20;
\if :ERROR
\echo ERROR SQLSTATE :SQLSTATE
\else
\echo Completed - zero rows means no candidate matched.
\endif
ROLLBACK;

\echo ==== PART-01 | REVIEW | Default partitions containing estimated rows ====
BEGIN READ ONLY;
WITH candidates AS MATERIALIZED (SELECT n.nspname AS schema,p.relname AS parent,c.relname AS default_partition,s.n_live_tup
FROM pg_partitioned_table pt JOIN pg_class p ON p.oid=pt.partrelid JOIN pg_namespace n ON n.oid=p.relnamespace
JOIN pg_class c ON c.oid=pt.partdefid JOIN pg_stat_all_tables s ON s.relid=c.oid
WHERE s.n_live_tup>0 ORDER BY s.n_live_tup DESC) SELECT * FROM candidates LIMIT 20;
\if :ERROR
\echo ERROR SQLSTATE :SQLSTATE
\else
\echo Completed - zero rows means no candidate matched.
\endif
ROLLBACK;

\echo ==== CKPT-01 | REVIEW | Requested checkpoint ratio ====
BEGIN READ ONLY;
WITH candidates AS MATERIALIZED (SELECT num_timed,num_requested,stats_reset,round(100.0*num_requested/nullif(num_timed+num_requested,0),1) AS requested_pct
FROM pg_stat_checkpointer WHERE num_timed+num_requested>=10 AND num_requested>=0.3*(num_timed+num_requested)) SELECT * FROM candidates LIMIT 20;
\if :ERROR
\echo ERROR SQLSTATE :SQLSTATE
\else
\echo Completed - zero rows means no candidate matched.
\endif
ROLLBACK;

\echo ==== CON-05 | HIGH | Sessions with retained old transaction snapshots ====
\if :stats_ok
BEGIN READ ONLY;
WITH candidates AS MATERIALIZED (SELECT pid,datname,backend_type,state,age(backend_xmin) AS xmin_age
FROM pg_stat_activity WHERE backend_xmin IS NOT NULL AND age(backend_xmin)>100000000 AND pid<>pg_backend_pid() ORDER BY xmin_age DESC) SELECT * FROM candidates LIMIT 20;
\if :ERROR
\echo ERROR SQLSTATE :SQLSTATE
\else
\echo Completed - zero rows means no candidate matched.
\endif
ROLLBACK;
\else
\echo SKIPPED capability stats_ok unavailable
\endif

\echo ==== WAIT-02 | REVIEW | Sessions waiting on lightweight locks ====
\if :stats_ok
BEGIN READ ONLY;
WITH candidates AS MATERIALIZED (SELECT wait_event,count(*) AS sessions FROM pg_stat_activity WHERE state='active' AND wait_event_type='LWLock' GROUP BY wait_event HAVING count(*)>=2) SELECT * FROM candidates LIMIT 20;
\if :ERROR
\echo ERROR SQLSTATE :SQLSTATE
\else
\echo Completed - zero rows means no candidate matched.
\endif
ROLLBACK;
\else
\echo SKIPPED capability stats_ok unavailable
\endif

\echo ==== WAIT-03 | REVIEW | Active I/O wait groups ====
\if :stats_ok
BEGIN READ ONLY;
WITH candidates AS MATERIALIZED (SELECT wait_event,count(*) AS sessions FROM pg_stat_activity WHERE state='active' AND wait_event_type='IO' GROUP BY wait_event HAVING count(*)>=3) SELECT * FROM candidates LIMIT 20;
\if :ERROR
\echo ERROR SQLSTATE :SQLSTATE
\else
\echo Completed - zero rows means no candidate matched.
\endif
ROLLBACK;
\else
\echo SKIPPED capability stats_ok unavailable
\endif

\echo ==== VAC-07 | REVIEW | Long-running vacuum activity ====
\if :stats_ok
BEGIN READ ONLY;
WITH candidates AS MATERIALIZED (SELECT a.pid,p.relid,p.phase,round(extract(epoch FROM now()-a.query_start)) AS seconds
FROM pg_stat_progress_vacuum p JOIN pg_stat_activity a USING(pid) WHERE a.query_start<now()-interval '15 minutes' ORDER BY seconds DESC) SELECT * FROM candidates LIMIT 20;
\if :ERROR
\echo ERROR SQLSTATE :SQLSTATE
\else
\echo Completed - zero rows means no candidate matched.
\endif
ROLLBACK;
\else
\echo SKIPPED capability stats_ok unavailable
\endif

\echo ==== IDX-06 | REVIEW | Low-use large indexes ====
BEGIN READ ONLY;
WITH candidates AS MATERIALIZED (SELECT s.schemaname,s.relname,s.indexrelname,s.idx_scan,pg_relation_size(s.indexrelid) AS bytes
FROM pg_stat_user_indexes s JOIN pg_index i ON i.indexrelid=s.indexrelid
WHERE s.idx_scan BETWEEN 1 AND 10 AND NOT i.indisunique AND NOT i.indisexclusion AND pg_relation_size(s.indexrelid)>104857600 ORDER BY bytes DESC) SELECT * FROM candidates LIMIT 20;
\if :ERROR
\echo ERROR SQLSTATE :SQLSTATE
\else
\echo Completed - zero rows means no candidate matched.
\endif
ROLLBACK;

\echo ==== PART-02 | REVIEW | Potentially skewed leaf partition sizes ====
BEGIN READ ONLY;
WITH candidates AS MATERIALIZED (SELECT p.inhparent::regclass::text AS parent,count(*) AS children,max(pg_total_relation_size(c.oid)) AS largest_bytes,
 sum(pg_total_relation_size(c.oid)) AS total_bytes
FROM pg_inherits p JOIN pg_class c ON c.oid=p.inhrelid JOIN pg_class par ON par.oid=p.inhparent
WHERE par.relkind='p' AND c.relkind='r' GROUP BY p.inhparent HAVING count(*)>=3 AND sum(pg_total_relation_size(c.oid))>=1073741824
AND max(pg_total_relation_size(c.oid))>0.7*sum(pg_total_relation_size(c.oid))) SELECT * FROM candidates LIMIT 20;
\if :ERROR
\echo ERROR SQLSTATE :SQLSTATE
\else
\echo Completed - zero rows means no candidate matched.
\endif
ROLLBACK;

\echo ==== PART-03 | HIGH | Invalid partitioned indexes ====
BEGIN READ ONLY;
WITH candidates AS MATERIALIZED (SELECT n.nspname AS schema,c.relname AS index_name,i.indrelid::regclass::text AS parent_table
FROM pg_class c JOIN pg_index i ON i.indexrelid=c.oid JOIN pg_namespace n ON n.oid=c.relnamespace
WHERE c.relkind='I' AND NOT i.indisvalid) SELECT * FROM candidates LIMIT 20;
\if :ERROR
\echo ERROR SQLSTATE :SQLSTATE
\else
\echo Completed - zero rows means no candidate matched.
\endif
ROLLBACK;

\echo ==== PART-04 | REVIEW | Unvalidated constraints on partitions ====
BEGIN READ ONLY;
WITH candidates AS MATERIALIZED (SELECT c.conrelid::regclass::text AS relation,c.conname,c.contype
FROM pg_constraint c JOIN pg_class t ON t.oid=c.conrelid WHERE t.relispartition AND NOT c.convalidated) SELECT * FROM candidates LIMIT 20;
\if :ERROR
\echo ERROR SQLSTATE :SQLSTATE
\else
\echo Completed - zero rows means no candidate matched.
\endif
ROLLBACK;

\echo ==== IO-04 | REVIEW | Largest relations above 10 GiB ====
BEGIN READ ONLY;
WITH candidates AS MATERIALIZED (SELECT schemaname,relname,pg_relation_size(relid) AS heap_bytes,pg_indexes_size(relid) AS index_bytes,
 pg_total_relation_size(relid) AS total_bytes
FROM pg_stat_user_tables WHERE pg_total_relation_size(relid)>10737418240 ORDER BY total_bytes DESC) SELECT * FROM candidates LIMIT 20;
\if :ERROR
\echo ERROR SQLSTATE :SQLSTATE
\else
\echo Completed - zero rows means no candidate matched.
\endif
ROLLBACK;

\echo ==== IO-05 | REVIEW | JSONB columns lacking a simple GIN index ====
BEGIN READ ONLY;
WITH candidates AS MATERIALIZED (SELECT n.nspname AS schema,t.relname,a.attname FROM pg_attribute a JOIN pg_class t ON t.oid=a.attrelid JOIN pg_namespace n ON n.oid=t.relnamespace
WHERE a.atttypid='jsonb'::regtype AND a.attnum>0 AND NOT a.attisdropped AND t.relkind='r' AND n.nspname NOT IN ('pg_catalog','information_schema')
AND NOT EXISTS(SELECT 1 FROM pg_index i JOIN pg_class c ON c.oid=i.indexrelid JOIN pg_am am ON am.oid=c.relam
 WHERE i.indrelid=t.oid AND i.indisvalid AND am.amname='gin' AND a.attnum=ANY(i.indkey))) SELECT * FROM candidates LIMIT 20;
\if :ERROR
\echo ERROR SQLSTATE :SQLSTATE
\else
\echo Completed - zero rows means no candidate matched.
\endif
ROLLBACK;

\echo ==== REP-03 | REVIEW | Physical sender replay lag signal ====
\if :stats_ok
BEGIN READ ONLY;
WITH candidates AS MATERIALIZED (SELECT pid,state,replay_lag,write_lag,flush_lag FROM pg_stat_replication WHERE replay_lag>interval '30 seconds') SELECT * FROM candidates LIMIT 20;
\if :ERROR
\echo ERROR SQLSTATE :SQLSTATE
\else
\echo Completed - zero rows means no candidate matched.
\endif
ROLLBACK;
\else
\echo SKIPPED capability stats_ok unavailable
\endif

\echo ==== REP-04 | REVIEW | Archiver failures since reset ====
BEGIN READ ONLY;
WITH candidates AS MATERIALIZED (SELECT archived_count,failed_count,last_failed_time,stats_reset FROM pg_stat_archiver WHERE failed_count>0) SELECT * FROM candidates LIMIT 20;
\if :ERROR
\echo ERROR SQLSTATE :SQLSTATE
\else
\echo Completed - zero rows means no candidate matched.
\endif
ROLLBACK;

\echo ==== REP-05 | REVIEW | WAL generation since reset ====
BEGIN READ ONLY;
WITH candidates AS MATERIALIZED (SELECT wal_bytes,wal_records,wal_fpi,stats_reset FROM pg_stat_wal WHERE wal_bytes>=1073741824) SELECT * FROM candidates LIMIT 20;
\if :ERROR
\echo ERROR SQLSTATE :SQLSTATE
\else
\echo Completed - zero rows means no candidate matched.
\endif
ROLLBACK;

\echo ==== TX-06 | REVIEW | Elevated rollback ratio ====
BEGIN READ ONLY;
WITH candidates AS MATERIALIZED (SELECT datname,xact_commit,xact_rollback,stats_reset,round(100.0*xact_rollback/nullif(xact_rollback+xact_commit,0),1) AS rollback_pct
FROM pg_stat_database WHERE datname=current_database() AND xact_commit+xact_rollback>=1000 AND xact_rollback>0.1*(xact_rollback+xact_commit)) SELECT * FROM candidates LIMIT 20;
\if :ERROR
\echo ERROR SQLSTATE :SQLSTATE
\else
\echo Completed - zero rows means no candidate matched.
\endif
ROLLBACK;

\echo ==== TX-07 | REVIEW | Recovery conflicts on this instance ====
BEGIN READ ONLY;
WITH candidates AS MATERIALIZED (SELECT datname,confl_tablespace,confl_lock,confl_snapshot,confl_bufferpin,confl_deadlock
FROM pg_stat_database_conflicts WHERE confl_tablespace+confl_lock+confl_snapshot+confl_bufferpin+confl_deadlock>0) SELECT * FROM candidates LIMIT 20;
\if :ERROR
\echo ERROR SQLSTATE :SQLSTATE
\else
\echo Completed - zero rows means no candidate matched.
\endif
ROLLBACK;

\echo ==== SEC-03 | REVIEW | Login roles with elevated attributes ====
BEGIN READ ONLY;
WITH candidates AS MATERIALIZED (SELECT rolname,rolcreaterole,rolcreatedb,rolreplication,rolbypassrls FROM pg_roles WHERE rolcanlogin AND (rolcreaterole OR rolcreatedb OR rolreplication OR rolbypassrls)) SELECT * FROM candidates LIMIT 20;
\if :ERROR
\echo ERROR SQLSTATE :SQLSTATE
\else
\echo Completed - zero rows means no candidate matched.
\endif
ROLLBACK;

\echo ==== SEC-04 | REVIEW | PUBLIC create permission in public schema ====
BEGIN READ ONLY;
WITH candidates AS MATERIALIZED (SELECT nspname FROM pg_namespace n CROSS JOIN LATERAL aclexplode(coalesce(n.nspacl,acldefault('n',n.nspowner))) a WHERE nspname='public' AND grantee=0 AND privilege_type='CREATE') SELECT * FROM candidates LIMIT 20;
\if :ERROR
\echo ERROR SQLSTATE :SQLSTATE
\else
\echo Completed - zero rows means no candidate matched.
\endif
ROLLBACK;

\echo ==== SEC-05 | REVIEW | Explicit PUBLIC grants on application tables ====
BEGIN READ ONLY;
WITH candidates AS MATERIALIZED (SELECT n.nspname,c.relname,a.privilege_type FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
CROSS JOIN LATERAL aclexplode(c.relacl) a WHERE c.relkind IN ('r','p','v','m') AND a.grantee=0 AND n.nspname NOT IN ('pg_catalog','information_schema')) SELECT * FROM candidates LIMIT 20;
\if :ERROR
\echo ERROR SQLSTATE :SQLSTATE
\else
\echo Completed - zero rows means no candidate matched.
\endif
ROLLBACK;

\echo ==== SEC-06 | REVIEW | Password validity not explicitly bounded ====
BEGIN READ ONLY;
WITH candidates AS MATERIALIZED (SELECT rolname,rolvaliduntil FROM pg_roles WHERE rolcanlogin AND (rolvaliduntil IS NULL OR rolvaliduntil='infinity'::timestamptz)) SELECT * FROM candidates LIMIT 20;
\if :ERROR
\echo ERROR SQLSTATE :SQLSTATE
\else
\echo Completed - zero rows means no candidate matched.
\endif
ROLLBACK;

\echo ==== SEC-07 | REVIEW | Observed unencrypted client connections ====
\if :stats_ok
BEGIN READ ONLY;
WITH candidates AS MATERIALIZED (SELECT a.datname,count(*) AS non_ssl_sessions FROM pg_stat_activity a JOIN pg_stat_ssl s USING(pid)
WHERE a.backend_type='client backend' AND a.pid<>pg_backend_pid() AND NOT s.ssl GROUP BY a.datname) SELECT * FROM candidates LIMIT 20;
\if :ERROR
\echo ERROR SQLSTATE :SQLSTATE
\else
\echo Completed - zero rows means no candidate matched.
\endif
ROLLBACK;
\else
\echo SKIPPED capability stats_ok unavailable
\endif

\echo ==== QRY-05 | REVIEW | High cumulative shared-block reads ====
\if :stats_ok
\if :statements_ok
BEGIN READ ONLY;
WITH candidates AS MATERIALIZED (SELECT queryid,calls,shared_blks_read,round(shared_blks_read::numeric/nullif(calls,0),1) AS reads_per_call
FROM :"stat_schema".pg_stat_statements WHERE dbid=(SELECT oid FROM pg_database WHERE datname=current_database()) AND shared_blks_read>=100000 ORDER BY shared_blks_read DESC) SELECT * FROM candidates LIMIT 20;
\if :ERROR
\echo ERROR SQLSTATE :SQLSTATE
\else
\echo Completed - zero rows means no candidate matched.
\endif
ROLLBACK;
\else
\echo SKIPPED capability statements_ok unavailable
\endif
\else
\echo SKIPPED capability stats_ok unavailable
\endif

\echo ==== CFG-05 | REVIEW | Memory-sensitive parallelism settings ====
BEGIN READ ONLY;
WITH candidates AS MATERIALIZED (SELECT name,setting,unit FROM pg_settings WHERE name IN ('max_parallel_workers_per_gather','hash_mem_multiplier') AND ((name='max_parallel_workers_per_gather' AND setting::numeric>=4) OR (name='hash_mem_multiplier' AND setting::numeric>2))) SELECT * FROM candidates LIMIT 20;
\if :ERROR
\echo ERROR SQLSTATE :SQLSTATE
\else
\echo Completed - zero rows means no candidate matched.
\endif
ROLLBACK;

\echo ==== IO-06 | REVIEW | Read-intensive relations with low heap hit percentage ====
BEGIN READ ONLY;
WITH candidates AS MATERIALIZED (SELECT schemaname,relname,heap_blks_read,heap_blks_hit,round(100.0*heap_blks_hit/nullif(heap_blks_read+heap_blks_hit,0),1) AS heap_hit_pct
FROM pg_statio_user_tables WHERE heap_blks_read>=10000 AND heap_blks_hit<0.9*(heap_blks_hit+heap_blks_read) ORDER BY heap_blks_read DESC) SELECT * FROM candidates LIMIT 20;
\if :ERROR
\echo ERROR SQLSTATE :SQLSTATE
\else
\echo Completed - zero rows means no candidate matched.
\endif
ROLLBACK;

\echo ==== IO-07 | REVIEW | Low free-space visibility check: large database ====
BEGIN READ ONLY;
WITH candidates AS MATERIALIZED (SELECT current_database() AS database,pg_database_size(current_database()) AS bytes WHERE pg_database_size(current_database())>107374182400) SELECT * FROM candidates LIMIT 20;
\if :ERROR
\echo ERROR SQLSTATE :SQLSTATE
\else
\echo Completed - zero rows means no candidate matched.
\endif
ROLLBACK;

\echo ==== VAC-08 | REVIEW | Large update-heavy tables with low HOT ratio ====
BEGIN READ ONLY;
WITH candidates AS MATERIALIZED (SELECT schemaname,relname,n_tup_upd,n_tup_hot_upd,round(100.0*n_tup_hot_upd/nullif(n_tup_upd,0),1) AS hot_pct
FROM pg_stat_user_tables WHERE n_tup_upd>=10000 AND n_tup_hot_upd<0.2*n_tup_upd ORDER BY n_tup_upd DESC) SELECT * FROM candidates LIMIT 20;
\if :ERROR
\echo ERROR SQLSTATE :SQLSTATE
\else
\echo Completed - zero rows means no candidate matched.
\endif
ROLLBACK;

\echo ==== VAC-09 | REVIEW | High table insert backlog since vacuum ====
BEGIN READ ONLY;
WITH candidates AS MATERIALIZED (SELECT schemaname,relname,n_ins_since_vacuum,n_live_tup,last_autovacuum
FROM pg_stat_user_tables WHERE n_ins_since_vacuum>=100000 AND n_ins_since_vacuum>=0.2*n_live_tup ORDER BY n_ins_since_vacuum DESC) SELECT * FROM candidates LIMIT 20;
\if :ERROR
\echo ERROR SQLSTATE :SQLSTATE
\else
\echo Completed - zero rows means no candidate matched.
\endif
ROLLBACK;

\echo ==== VAC-10 | REVIEW | Vacuum freeze horizon retained by replication slots ====
BEGIN READ ONLY;
WITH candidates AS MATERIALIZED (SELECT slot_name,slot_type,active,age(xmin) AS xmin_age,age(catalog_xmin) AS catalog_age
FROM pg_replication_slots WHERE (xmin IS NOT NULL AND age(xmin)>100000000) OR (catalog_xmin IS NOT NULL AND age(catalog_xmin)>100000000)) SELECT * FROM candidates LIMIT 20;
\if :ERROR
\echo ERROR SQLSTATE :SQLSTATE
\else
\echo Completed - zero rows means no candidate matched.
\endif
ROLLBACK;

\echo ==== PART-05 | REVIEW | Partitioned index missing direct child attachment ====
BEGIN READ ONLY;
WITH candidates AS MATERIALIZED (SELECT pi.indexrelid::regclass::text AS parent_index,ti.inhrelid::regclass::text AS child_table
FROM pg_index pi JOIN pg_class ix ON ix.oid=pi.indexrelid JOIN pg_inherits ti ON ti.inhparent=pi.indrelid
WHERE ix.relkind='I' AND NOT EXISTS(SELECT 1 FROM pg_inherits ii JOIN pg_index ci ON ci.indexrelid=ii.inhrelid WHERE ii.inhparent=pi.indexrelid AND ci.indrelid=ti.inhrelid)) SELECT * FROM candidates LIMIT 20;
\if :ERROR
\echo ERROR SQLSTATE :SQLSTATE
\else
\echo Completed - zero rows means no candidate matched.
\endif
ROLLBACK;

\echo ==== PART-06 | REVIEW | Partition parents with many direct children ====
BEGIN READ ONLY;
WITH candidates AS MATERIALIZED (SELECT p.inhparent::regclass::text AS parent,count(*) AS direct_children FROM pg_inherits p JOIN pg_class c ON c.oid=p.inhparent WHERE c.relkind='p' GROUP BY p.inhparent HAVING count(*)>=500) SELECT * FROM candidates LIMIT 20;
\if :ERROR
\echo ERROR SQLSTATE :SQLSTATE
\else
\echo Completed - zero rows means no candidate matched.
\endif
ROLLBACK;

\echo ==== SEC-08 | REVIEW | Row security disabled on tables with policies ====
BEGIN READ ONLY;
WITH candidates AS MATERIALIZED (SELECT n.nspname,c.relname,count(p.oid) AS policies FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace JOIN pg_policy p ON p.polrelid=c.oid WHERE NOT c.relrowsecurity GROUP BY 1,2) SELECT * FROM candidates LIMIT 20;
\if :ERROR
\echo ERROR SQLSTATE :SQLSTATE
\else
\echo Completed - zero rows means no candidate matched.
\endif
ROLLBACK;

\echo ==== SEC-09 | REVIEW | Security-definer functions without fixed search path ====
BEGIN READ ONLY;
WITH candidates AS MATERIALIZED (SELECT n.nspname,p.proname,p.oid FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace
WHERE p.prosecdef AND n.nspname NOT IN ('pg_catalog','information_schema') AND NOT EXISTS(SELECT 1 FROM unnest(p.proconfig) AS conf WHERE conf LIKE 'search_path=%')) SELECT * FROM candidates LIMIT 20;
\if :ERROR
\echo ERROR SQLSTATE :SQLSTATE
\else
\echo Completed - zero rows means no candidate matched.
\endif
ROLLBACK;

\echo ==== CFG-06 | REVIEW | I/O timing collection disabled ====
BEGIN READ ONLY;
WITH candidates AS MATERIALIZED (SELECT name,setting FROM pg_settings WHERE name='track_io_timing' AND setting='off') SELECT * FROM candidates LIMIT 20;
\if :ERROR
\echo ERROR SQLSTATE :SQLSTATE
\else
\echo Completed - zero rows means no candidate matched.
\endif
ROLLBACK;

\echo ==== CFG-07 | REVIEW | Autovacuum memory inherits maintenance memory ====
BEGIN READ ONLY;
WITH candidates AS MATERIALIZED (SELECT v.setting AS autovacuum_work_mem,m.setting AS maintenance_work_mem,m.unit FROM pg_settings v CROSS JOIN pg_settings m WHERE v.name='autovacuum_work_mem' AND v.setting='-1' AND m.name='maintenance_work_mem' AND m.setting::bigint>=262144) SELECT * FROM candidates LIMIT 20;
\if :ERROR
\echo ERROR SQLSTATE :SQLSTATE
\else
\echo Completed - zero rows means no candidate matched.
\endif
ROLLBACK;

\echo ==== CFG-08 | REVIEW | Large temp buffer setting ====
BEGIN READ ONLY;
WITH candidates AS MATERIALIZED (SELECT name,setting,unit FROM pg_settings WHERE name='temp_buffers' AND setting::bigint*current_setting('block_size')::bigint>=67108864) SELECT * FROM candidates LIMIT 20;
\if :ERROR
\echo ERROR SQLSTATE :SQLSTATE
\else
\echo Completed - zero rows means no candidate matched.
\endif
ROLLBACK;

\echo ==== CFG-09 | REVIEW | Statement statistics eviction risk ====
BEGIN READ ONLY;
WITH candidates AS MATERIALIZED (SELECT name,setting FROM pg_settings WHERE name='pg_stat_statements.max' AND setting::int<5000) SELECT * FROM candidates LIMIT 20;
\if :ERROR
\echo ERROR SQLSTATE :SQLSTATE
\else
\echo Completed - zero rows means no candidate matched.
\endif
ROLLBACK;

\echo ==== TX-08 | REVIEW | Unvalidated foreign keys or check constraints ====
BEGIN READ ONLY;
WITH candidates AS MATERIALIZED (SELECT conrelid::regclass::text AS relation,conname,contype FROM pg_constraint WHERE contype IN ('f','c') AND NOT convalidated) SELECT * FROM candidates LIMIT 20;
\if :ERROR
\echo ERROR SQLSTATE :SQLSTATE
\else
\echo Completed - zero rows means no candidate matched.
\endif
ROLLBACK;

\echo ==== IDX-07 | REVIEW | Non-unique large partial indexes with zero observed scans ====
BEGIN READ ONLY;
WITH candidates AS MATERIALIZED (SELECT s.schemaname,s.relname,s.indexrelname,pg_relation_size(s.indexrelid) AS bytes
FROM pg_stat_user_indexes s JOIN pg_index i ON i.indexrelid=s.indexrelid WHERE i.indpred IS NOT NULL AND NOT i.indisunique AND NOT i.indisexclusion AND s.idx_scan=0 AND pg_relation_size(s.indexrelid)>10485760 ORDER BY bytes DESC) SELECT * FROM candidates LIMIT 20;
\if :ERROR
\echo ERROR SQLSTATE :SQLSTATE
\else
\echo Completed - zero rows means no candidate matched.
\endif
ROLLBACK;

\echo ==== QRY-06 | REVIEW | Repeated statements with high planning counts ====
\if :stats_ok
\if :statements_ok
\if :planning_ok
BEGIN READ ONLY;
WITH candidates AS MATERIALIZED (SELECT queryid,calls,plans,round(100.0*plans/nullif(calls,0),1) AS plans_per_100_calls
FROM :"stat_schema".pg_stat_statements WHERE dbid=(SELECT oid FROM pg_database WHERE datname=current_database()) AND calls>=100 AND plans>=0.8*calls ORDER BY plans DESC) SELECT * FROM candidates LIMIT 20;
\if :ERROR
\echo ERROR SQLSTATE :SQLSTATE
\else
\echo Completed - zero rows means no candidate matched.
\endif
ROLLBACK;
\else
\echo SKIPPED capability planning_ok unavailable
\endif
\else
\echo SKIPPED capability statements_ok unavailable
\endif
\else
\echo SKIPPED capability stats_ok unavailable
\endif
\echo Assessment complete. Check skipped/error sections and validate evidence before remediation.
