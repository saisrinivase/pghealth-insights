"""Generate standalone psql script and machine-readable rule catalog from rules.py."""
import json
from pathlib import Path
from rules import RULES, asdict

root=Path(__file__).resolve().parent
lines=[r"""\set ON_ERROR_STOP on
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
"""]
for r in RULES:
    conditions=[]
    if r.id.startswith(("CON-","LCK-","WAIT-","QRY-","AUR-","SEC-07","REP-03","VAC-07")): conditions.append("stats_ok")
    if r.requires in ("pg_stat_statements","planning"): conditions.append("statements_ok")
    if r.requires=="planning": conditions.append("planning_ok")
    if r.requires.startswith("aurora_"): conditions.append(r.requires+"_ok")
    lines.append(f"\n\\echo ==== {r.id} | {r.severity} | {r.title} ====\n")
    for c in conditions: lines.append(f"\\if :{c}\n")
    sql=r.sql.replace("{statements}",':"stat_schema".pg_stat_statements').replace("{memctx}","pg_catalog.aurora_stat_memctx_usage").replace("{aurora_activity}","pg_catalog.aurora_stat_activity")
    lines.append(f"BEGIN READ ONLY;\nWITH candidates AS MATERIALIZED ({sql}) SELECT * FROM candidates LIMIT 20;\n\\if :ERROR\n\\echo ERROR SQLSTATE :SQLSTATE\n\\else\n\\echo Completed - zero rows means no candidate matched.\n\\endif\nROLLBACK;\n")
    for c in reversed(conditions): lines.append(f"\\else\n\\echo SKIPPED capability {c} unavailable\n\\endif\n")
lines.append("\\echo Assessment complete. Check skipped/error sections and validate evidence before remediation.\n")
(root/"pghealth.sql").write_text("".join(lines))
(root/"rule-catalog.json").write_text(json.dumps([asdict(r) for r in RULES],indent=2))
