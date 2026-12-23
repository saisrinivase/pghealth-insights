\set ON_ERROR_STOP on
\pset pager off
BEGIN READ ONLY;
SET LOCAL search_path=pg_catalog;
SET LOCAL statement_timeout='8s';
SET LOCAL lock_timeout='1s';
SELECT to_regprocedure('pg_catalog.aurora_stat_statements(boolean)') IS NOT NULL AS has_stmt,
 to_regprocedure('pg_catalog.aurora_stat_plans(boolean)') IS NOT NULL AS has_plan,
 coalesce(current_setting('aurora_compute_plan_id',true),'off') IN ('on','1') AS plan_enabled,
 pg_has_role(current_user,'pg_read_all_stats','USAGE') AS stats_visible
\gset
\if :stats_visible
\if :has_stmt
\echo Query-level cumulative peak memory (bytes), not current memory or OOM proof
SELECT dbid,userid,queryid,toplevel,calls,max_exec_peakmem,max_plan_peakmem,
 round(total_exec_peakmem::numeric/nullif(calls,0),0) AS avg_exec_peak_bytes
FROM pg_catalog.aurora_stat_statements(false)
WHERE dbid=(SELECT oid FROM pg_database WHERE datname=current_database())
ORDER BY max_exec_peakmem DESC NULLS LAST LIMIT 30;
\else
\echo Aurora statement function not exposed in pg_catalog.
\endif
\if :has_plan
\if :plan_enabled
\echo Plan-level cumulative peak memory (bytes)
SELECT dbid,userid,queryid,planid,calls,max_exec_peakmem,max_plan_peakmem,plan_captured_time
FROM pg_catalog.aurora_stat_plans(false)
WHERE dbid=(SELECT oid FROM pg_database WHERE datname=current_database())
ORDER BY max_exec_peakmem DESC NULLS LAST LIMIT 30;
\else
\echo Plan tracking is disabled; no configuration changed.
\endif
\endif
\else
\echo Insufficient statistics visibility; skipping.
\endif
ROLLBACK;
