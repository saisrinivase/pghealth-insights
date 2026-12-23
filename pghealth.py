#!/usr/bin/env python3
"""Read-only PostgreSQL 17/18 assessment. Requires Python 3.10+ and psql for live mode."""
import argparse
import collections
import datetime as dt
import html
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from rules import RULES, asdict

VERSION = "0.3.0"
META = """
SELECT json_build_object(
 'database',current_database(),'server_version',current_setting('server_version'),
 'server_version_num',current_setting('server_version_num')::int,
 'reader',pg_is_in_recovery(),'stats_visibility',pg_has_role(current_user,'pg_read_all_stats','USAGE'),
 'stat_schema',(SELECT n.nspname FROM pg_extension e JOIN pg_namespace n ON n.oid=e.extnamespace WHERE e.extname='pg_stat_statements'),
 'planning',coalesce(current_setting('pg_stat_statements.track_planning',true),'off')='on',
 'aurora_memctx',to_regprocedure('pg_catalog.aurora_stat_memctx_usage()') IS NOT NULL,
 'aurora_activity',to_regprocedure('pg_catalog.aurora_stat_activity()') IS NOT NULL
)
"""
RANK={"CRITICAL":0,"HIGH":1,"REVIEW":2,"PASS":3,"SKIPPED":4,"ERROR":5}
def stamp():
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
def ident(s):
    return '"' + s.replace('"','""') + '"'
def call_psql(sql, timeout):
    if not shutil.which("psql"):
        raise RuntimeError("psql not found. Install PostgreSQL client tools or run --demo.")
    env=os.environ.copy()
    env["PGOPTIONS"]="-c default_transaction_read_only=on -c search_path=pg_catalog -c statement_timeout=5000 -c lock_timeout=1000"
    env["PGCONNECT_TIMEOUT"]="10"
    env["PGAPPNAME"]="pghealth-insights"
    env.setdefault("PGSSLMODE","require")
    return subprocess.run(["psql","-X","-q","-A","-t","-w","-v","ON_ERROR_STOP=0"], input=sql,
                          stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,env=env,timeout=timeout)
def prelude(seconds):
    return f"BEGIN READ ONLY;\nSET LOCAL search_path=pg_catalog;\nSET LOCAL statement_timeout='{seconds}s';\nSET LOCAL lock_timeout='1s';\n"
def capability(rule,meta):
    r=rule.requires
    if not meta["stats_visibility"] and (rule.id.startswith(("CON-","LCK-","WAIT-","QRY-","AUR-","SEC-07","REP-03","VAC-07"))):
        return "Full session/query visibility requires pg_read_all_stats or equivalent."
    if r in ("pg_stat_statements","planning") and not meta.get("stat_schema"):
        return "pg_stat_statements extension not installed in this database."
    if r=="planning" and not meta.get("planning"):
        return "Planning statistics are not enabled."
    if r in ("aurora_memctx","aurora_activity") and not meta.get(r):
        return "Aurora function not found in pg_catalog; feature unavailable or not exposed."
    return ""
def query(rule,meta,limit):
    s=rule.sql
    if "{statements}" in s:
        s=s.replace("{statements}",ident(meta["stat_schema"])+".pg_stat_statements")
    s=s.replace("{memctx}","pg_catalog.aurora_stat_memctx_usage").replace("{aurora_activity}","pg_catalog.aurora_stat_activity")
    return f"""WITH candidates AS MATERIALIZED ({s})
SELECT json_build_object('count',(SELECT count(*) FROM candidates),'rows',
 coalesce((SELECT json_agg(q) FROM (SELECT * FROM candidates LIMIT {limit}) q),'[]'::json));"""
def result(rule,status,count=0,rows=None,note=""):
    return dict(id=rule.id,category=rule.category,title=rule.title,status=status,configured_severity=rule.severity,
        count=count,rows=rows or [],note=note,rationale=rule.rationale,action=rule.action,caveat=rule.caveat,source=rule.source)

def parse_output(stdout,rules):
    out={}; active=None; lines=[]
    for line in stdout.splitlines():
        if line.startswith("PGH_BEGIN "):
            active=line.split()[1]; lines=[]
        elif line.startswith("PGH_END ") and active:
            parts=line.split()
            if len(parts)!=4 or parts[1]!=active:
                out[active]=result(rules[active],"ERROR",note="Unexpected result marker.")
            else:
                rule=rules[active]
                try:
                    if parts[2]!="false": raise ValueError("SQLSTATE "+parts[3])
                    data=json.loads("\n".join(lines))
                    count=data["count"]; rows=data["rows"]
                    if not isinstance(count,int) or not isinstance(rows,list) or count<len(rows): raise ValueError("Invalid result shape")
                    out[active]=result(rule,rule.severity if count else "PASS",count,rows)
                except (ValueError, KeyError, TypeError) as e:
                    # Avoid raw SQL/client messages, which can contain sensitive data.
                    out[active]=result(rule,"ERROR",note="Check failed or returned invalid output ("+parts[3]+").")
            active=None
        elif active: lines.append(line)
    return out

def live(seconds,limit):
    p=call_psql(prelude(seconds)+META+";\nROLLBACK;\n",seconds+15)
    try:
        meta=json.loads(p.stdout.strip())
        ver=meta["server_version_num"]//10000
    except (ValueError,KeyError,TypeError):
        raise RuntimeError("Metadata collection failed. Verify connection, SSL, credentials and privileges. No report generated.")
    if ver not in (17,18):
        raise RuntimeError("This preview supports only PostgreSQL major releases 17 and 18.")
    pending={}; results={}; script=""
    for rule in RULES:
        reason=capability(rule,meta)
        if reason:
            results[rule.id]=result(rule,"SKIPPED",note=reason)
            continue
        pending[rule.id]=rule
        script+=f"\\echo PGH_BEGIN {rule.id}\n"+prelude(seconds)+query(rule,meta,limit)+f"\n\\echo PGH_END {rule.id} :ERROR :SQLSTATE\nROLLBACK;\n"
    p=call_psql(script,len(pending)*(seconds+2)+20)
    results.update(parse_output(p.stdout,pending))
    for rid,rule in pending.items():
        if rid not in results: results[rid]=result(rule,"ERROR",note="No complete result received; connection may have interrupted.")
    return {"version":VERSION,"mode":"LIVE","created":stamp(),"metadata":meta,"results":[results[r.id] for r in RULES]}

DEMO={
 "CON-01":[{"client_sessions":830,"max_connections":1000,"pct":83.0}],
 "CON-02":[{"pid":24051,"datname":"demo_app","usename":"app_role","transaction_seconds":847}],
 "LCK-01":[{"pid":4452,"datname":"demo_app","query_id":818381,"blockers":[4451],"statement_seconds":146}],
 "VAC-02":[{"schemaname":"app","relname":"application_events","n_live_tup":1200000,"n_dead_tup":405000,"dead_tuple_pct":25.2}],
 "VAC-03":[{"schemaname":"app","relname":"demo_orders","n_live_tup":420000,"n_mod_since_analyze":125000}],
 "IDX-02":[{"schemaname":"app","relname":"event_history","indexrelname":"ix_event_history_legacy","idx_scan":0,"bytes":536870912}],
 "CFG-03":[{"name":"work_mem","setting":"131072","unit":"kB"}],
 "IO-01":[{"datname":"demo_app","temp_files":94,"temp_bytes":2147483648}],
 "QRY-01":[{"queryid":818381,"calls":228,"mean_ms":2450,"total_ms":558600}],
 "QRY-03":[{"queryid":818381,"calls":228,"mean_ms":2450,"stddev_ms":3100}],
 "AUR-01":[{"pid":4452,"datname":"demo_app","query_id":818381,"state":"active","allocated_bytes":805306368,"used_bytes":671088640}],
}
def demo():
    res=[]
    for r in RULES:
        rows=DEMO.get(r.id,[])
        if r.id=="QRY-04": res.append(result(r,"SKIPPED",note="Demo: planning collection disabled."))
        else: res.append(result(r,r.severity if rows else "PASS",len(rows),rows))
    return {"version":VERSION,"mode":"DEMO","created":stamp(),"metadata":{"database":"demo_app","server_version":"Aurora PostgreSQL 17.9 (illustrative)","reader":False,"stats_visibility":True},"results":res}
def render(report):
    esc=lambda v:html.escape(str(v),quote=True)
    counts=collections.Counter(r["status"] for r in report["results"])
    meta=report["metadata"]
    statuses=["CRITICAL","HIGH","REVIEW","PASS","SKIPPED","ERROR"]
    cards="".join(f'<button class="metric {s.lower()}" data-filter="{s}"><span>{s.title()}</span><strong>{counts[s]}</strong></button>' for s in statuses)
    categories=list(dict.fromkeys(r["category"] for r in report["results"]))
    cats="".join(f'<option>{esc(x)}</option>' for x in categories)
    details=[]
    for r in sorted(report["results"],key=lambda x:(RANK[x["status"]],x["id"])):
        rows=r["rows"]
        table=""
        if rows:
            fields=list(dict.fromkeys(k for row in rows for k in row))
            table='<div class="scroll"><table><thead><tr>'+''.join(f'<th>{esc(k)}</th>' for k in fields)+'</tr></thead><tbody>'+''.join('<tr>'+''.join(f'<td>{esc(row.get(k,"—"))}</td>' for k in fields)+'</tr>' for row in rows)+'</tbody></table></div>'
        details.append(f"""<details class="finding" data-status="{r['status']}" data-category="{esc(r['category'])}">
<summary><span class="status {r['status'].lower()}">{r['status']}</span><span class="rule"><small>{esc(r['id'])} · {esc(r['category'])}</small><b>{esc(r['title'])}</b></span><span class="count">{r['count']} candidates</span></summary>
<div class="detail"><p>{esc(r['note'] or r['rationale'])}</p>{table}
<p><b>Recommended next step:</b> {esc(r['action'])}</p><p><b>Interpretation:</b> {esc(r['caveat'])}</p>
<a href="{esc(r['source'])}" target="_blank" rel="noopener noreferrer">Official documentation ↗</a></div></details>""")
    banner="Illustrative data only — no live database was accessed." if report["mode"]=="DEMO" else "Live point-in-time assessment — candidate findings require verification."
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>pgHealth Insights | Assessment</title>
<style>
:root{{color-scheme:dark;--bg:#0b1220;--panel:#131e30;--border:#26364d;--text:#e6edf7;--muted:#a9b9cd;--cyan:#66d9d2}}*{{box-sizing:border-box}}body{{margin:0;background:var(--bg);color:var(--text);font:15px/1.5 system-ui,sans-serif}}main{{max-width:1120px;margin:auto;padding:32px 24px 60px}}header{{display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap}}h1{{font-size:30px;margin:0;letter-spacing:-1px}}h1 span{{color:var(--cyan)}}p{{margin:8px 0}}small,.muted{{color:var(--muted)}}.banner{{margin:18px 0;padding:14px 16px;background:#1a2940;border-left:4px solid var(--cyan);border-radius:8px}}.metrics{{display:grid;grid-template-columns:repeat(6,1fr);gap:10px;margin:22px 0}}button,select,input{{font:inherit;color:inherit;background:var(--panel);border:1px solid var(--border);border-radius:8px;padding:10px}}button{{cursor:pointer}}.metric{{text-align:left;padding:16px;min-width:0}}.metric strong{{display:block;font-size:32px;line-height:1.2;margin-top:7px}}.metric:hover,.metric.active{{border-color:currentColor}}.critical{{color:#ff8792}}.high{{color:#ffb77d}}.review{{color:#f2d07a}}.pass{{color:#79dfaf}}.skipped{{color:#a9b9cd}}.error{{color:#d1a6ff}}.toolbar{{display:flex;gap:10px;flex-wrap:wrap;margin-bottom:12px}}input{{flex:1;min-width:180px}}details{{border:1px solid var(--border);border-radius:10px;background:var(--panel);margin:8px 0}}summary{{display:flex;gap:13px;align-items:center;padding:14px;cursor:pointer;list-style:none}}summary::after{{content:'+';font-size:22px;margin-left:auto;color:var(--muted)}}details[open] summary::after{{content:'−'}}.status{{font-size:11px;font-weight:800;min-width:70px;letter-spacing:.5px}}.rule{{display:flex;flex-direction:column;flex:1}}.count{{white-space:nowrap;color:var(--muted);font-size:12px}}.detail{{padding:0 16px 16px;border-top:1px solid var(--border)}}.scroll{{overflow:auto}}table{{border-collapse:collapse;width:100%;margin:12px 0;font-size:13px}}th,td{{text-align:left;white-space:nowrap;padding:9px;border-bottom:1px solid var(--border)}}th{{color:var(--muted)}}a{{color:var(--cyan)}}footer{{margin-top:25px;color:var(--muted)}}@media(max-width:720px){{main{{padding:20px 12px}}.metrics{{grid-template-columns:repeat(3,1fr)}}.metric{{padding:12px}}.count{{display:none}}.status{{min-width:63px}}}}
</style></head><body><main><header><div><h1>pgHealth <span>Insights</span></h1><small>PostgreSQL production assessment · v{esc(report['version'])}</small></div><button onclick="window.print()">Print report</button></header>
<div class="banner"><b>{esc(report['mode'])} • {esc(meta['database'])}</b><p>{esc(meta['server_version'])} · {'Reader' if meta.get('reader') else 'Writer / standalone'} · {esc(report['created'])}</p><small>{esc(banner)}</small></div>
<h2>Check outcomes</h2><div class="metrics">{cards}</div>
<p class="muted">Counts represent checks, not incidents. PASS means no candidates met this rule; it does not guarantee health.</p>
<h2>Diagnostic findings</h2><div class="toolbar"><input id="search" placeholder="Search checks, evidence or actions" aria-label="Search checks"><select id="category" aria-label="Category"><option value="">All categories</option>{cats}</select><button id="reset">Clear filters</button></div><p id="visible" class="muted" aria-live="polite"></p>
{''.join(details)}
<footer>Local report · No external telemetry · Review thresholds and evidence before making production changes. Evidence is capped to the selected row limit; counts may exceed displayed rows.</footer></main>
<script>let status='';const filters=[...document.querySelectorAll('[data-filter]')],items=[...document.querySelectorAll('.finding')],search=document.querySelector('#search'),category=document.querySelector('#category');function update(){{let n=0;for(const item of items){{const show=(!status||item.dataset.status===status)&&(!category.value||item.dataset.category===category.value)&&item.textContent.toLowerCase().includes(search.value.toLowerCase());item.hidden=!show;if(show)n++}}document.querySelector('#visible').textContent=n+' of '+items.length+' checks';filters.forEach(b=>b.classList.toggle('active',b.dataset.filter===status))}}filters.forEach(b=>b.onclick=()=>{{status=status===b.dataset.filter?'':b.dataset.filter;update()}});search.oninput=update;category.onchange=update;document.querySelector('#reset').onclick=()=>{{status='';search.value='';category.value='';update()}};update();</script></body></html>"""
def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--demo",action="store_true",help="Generate sample report without connecting")
    ap.add_argument("--output",default="pghealth-report",help="Output base path")
    ap.add_argument("--statement-timeout",type=int,default=5,choices=range(1,61),metavar="1..60")
    ap.add_argument("--evidence-limit",type=int,default=20,choices=range(1,101),metavar="1..100")
    args=ap.parse_args()
    try:
        report=demo() if args.demo else live(args.statement_timeout,args.evidence_limit)
        base=Path(args.output)
        for suffix, data in [(".json",json.dumps(report,indent=2,default=str)),(".html",render(report))]:
            path=Path(str(base)+suffix)
            # New report files are owner-readable only; overwrite requires a new path.
            with os.fdopen(os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600),"w",encoding="utf-8") as f: f.write(data)
        print(f"{report['mode']}: {len(report['results'])} checks; {dict(collections.Counter(r['status'] for r in report['results']))}")
        print(f"Reports written to {base}.html and {base}.json")
        return 2 if any(r["status"]=="ERROR" for r in report["results"]) else 0
    except (RuntimeError,OSError,subprocess.TimeoutExpired) as exc:
        print(f"pgHealth: {exc}",file=sys.stderr); return 1
if __name__=="__main__":
    raise SystemExit(main())
