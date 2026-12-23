#!/usr/bin/env python3
"""Collect PostgreSQL interval counters and Aurora query/plan peak memory. Read-only."""
import argparse,datetime as dt,html,json,math, pathlib,sys, subprocess
from oom import query_json,private_write,ts,GIB
from pghealth import ident
META="""SELECT json_build_object('server_version',current_setting('server_version'),'version_num',current_setting('server_version_num')::int,
 'server_address',inet_server_addr()::text,'server_port',inet_server_port(),'postmaster_start',pg_postmaster_start_time(),
 'database',current_database(),'database_oid',(SELECT oid FROM pg_database WHERE datname=current_database()),
 'reader',pg_is_in_recovery(),'stats_visible',pg_has_role(current_user,'pg_read_all_stats','USAGE'),
 'stat_schema',(SELECT n.nspname FROM pg_extension e JOIN pg_namespace n ON n.oid=e.extnamespace WHERE e.extname='pg_stat_statements'),
 'aurora_statements',to_regprocedure('pg_catalog.aurora_stat_statements(boolean)') IS NOT NULL,
 'aurora_plans',to_regprocedure('pg_catalog.aurora_stat_plans(boolean)') IS NOT NULL,
 'plan_tracking',current_setting('aurora_compute_plan_id',true),
 'time',clock_timestamp())"""
IDENTITY=("server_address","server_port","postmaster_start","database_oid","database","version_num","reader")
BASE_FIELDS="userid,dbid,toplevel,queryid,calls,total_exec_time,total_plan_time,plans,shared_blks_read,temp_blks_written,rows"
# No query or explain text; optional entry timestamp accessed using JSON to permit an older extension.
def section_sql(name,meta,limit):
    if name=="database":
        sql="SELECT datid,datname,xact_commit,xact_rollback,deadlocks,temp_bytes,blks_read,blks_hit,stats_reset FROM pg_stat_database WHERE datname=current_database()"
    elif name=="wal":
        sql="SELECT wal_bytes,wal_records,wal_fpi,stats_reset FROM pg_stat_wal"
    elif name=="checkpoint":
        sql="SELECT num_timed,num_requested,write_time,sync_time,buffers_written,stats_reset FROM pg_stat_checkpointer"
    elif name=="statements":
        schema=ident(meta["stat_schema"])
        sql=f"SELECT {BASE_FIELDS},to_jsonb(s)->>'stats_since' AS stats_since FROM {schema}.pg_stat_statements(false) s WHERE dbid=(SELECT oid FROM pg_database WHERE datname=current_database()) AND queryid IS NOT NULL ORDER BY total_exec_time DESC"
    elif name=="statement_reset":
        sql=f"SELECT stats_reset,dealloc FROM {ident(meta['stat_schema'])}.pg_stat_statements_info"
    elif name=="aurora_statements":
        sql=f"""SELECT {BASE_FIELDS},to_jsonb(s)->>'stats_since' AS stats_since,
 max_exec_peakmem,total_exec_peakmem,max_plan_peakmem,total_plan_peakmem
 FROM pg_catalog.aurora_stat_statements(false) s WHERE dbid=(SELECT oid FROM pg_database WHERE datname=current_database()) AND queryid IS NOT NULL ORDER BY max_exec_peakmem DESC NULLS LAST"""
    elif name=="aurora_plans":
        sql=f"""SELECT {BASE_FIELDS},planid,plan_captured_time,to_jsonb(s)->>'stats_since' AS stats_since,
 max_exec_peakmem,total_exec_peakmem,max_plan_peakmem,total_plan_peakmem
 FROM pg_catalog.aurora_stat_plans(false) s WHERE dbid=(SELECT oid FROM pg_database WHERE datname=current_database()) AND queryid IS NOT NULL ORDER BY max_exec_peakmem DESC NULLS LAST"""
    elif name=="table":
        sql="""SELECT s.relid,s.schemaname,s.relname,s.n_live_tup,s.n_dead_tup,s.n_tup_ins,s.n_tup_upd,s.n_tup_del,s.n_tup_hot_upd,
 s.vacuum_count,s.autovacuum_count,s.analyze_count,s.autoanalyze_count,s.seq_scan,s.idx_scan,
 io.heap_blks_read,io.heap_blks_hit,io.idx_blks_read,io.idx_blks_hit
 FROM pg_stat_user_tables s JOIN pg_statio_user_tables io USING(relid) ORDER BY s.n_live_tup+s.n_dead_tup DESC"""
    else: raise ValueError("unknown section")
    return f"""WITH candidates AS MATERIALIZED ({sql}) SELECT json_build_object('time',clock_timestamp(),
 'server_address',inet_server_addr()::text,'server_port',inet_server_port(),'postmaster_start',pg_postmaster_start_time(),
 'database',current_database(),'database_oid',(SELECT oid FROM pg_database WHERE datname=current_database()),
 'version_num',current_setting('server_version_num')::int,'reader',pg_is_in_recovery(),
 'count',(SELECT count(*) FROM candidates),'rows',coalesce((SELECT json_agg(q) FROM (SELECT * FROM candidates LIMIT {limit}) q),'[]'::json))"""
def collect(instance,limit,timeout):
    meta=query_json(META,timeout)
    if meta["version_num"]//10000 not in (17,18):raise ValueError("only PG17/18 supported")
    sections={}
    for name in ("database","wal","checkpoint","table","statement_reset","statements","aurora_statements","aurora_plans"):
        if name in ("statement_reset","statements","aurora_statements","aurora_plans") and (not meta["stats_visible"] or not meta["stat_schema"]):
            sections[name]={"status":"SKIPPED","reason":"pg_stat_statements or statistics visibility unavailable"};continue
        if name.startswith("aurora_") and not meta.get(name):
            sections[name]={"status":"SKIPPED","reason":"Function signature not exposed in pg_catalog"};continue
        if name=="aurora_plans" and meta.get("plan_tracking") not in ("on","1"):
            sections[name]={"status":"SKIPPED","reason":"Plan ID tracking not enabled"};continue
        try:
            d=query_json(section_sql(name,meta,limit),timeout)
            if any(d[k]!=meta[k] for k in IDENTITY):raise ValueError("server identity changed")
            d["status"]="OK";d["truncated"]=d["count"]>len(d["rows"]);sections[name]=d
        except (RuntimeError,subprocess.TimeoutExpired):
            sections[name]={"status":"ERROR","reason":"Collection or permissions failed"}
    return {"mode":"LIVE","instance":instance,"metadata":meta,"sections":sections}
def same(a,b):
    return a["instance"]==b["instance"] and a["mode"]==b["mode"] and all(a["metadata"].get(k)==b["metadata"].get(k) for k in IDENTITY)
def key(r,plan=False):
    return tuple(str(r.get(n)) for n in ("dbid","userid","queryid","toplevel"))+((str(r.get("planid")),) if plan else ())
def finite(x):
    return isinstance(x,(int,float)) and not isinstance(x,bool) and math.isfinite(x)
def delta(a,b,fields,reset="stats_reset"):
    if not a.get(reset) or a.get(reset)!=b.get(reset):return None
    if any(not finite(a.get(f)) or not finite(b.get(f)) or b[f]<a[f] for f in fields):return None
    return {f:b[f]-a[f] for f in fields}
def sec(snapshot,n):
    s=snapshot["sections"].get(n,{})
    return s if s.get("status")=="OK" else None
def interval(a,b):
    if not same(a,b):raise ValueError("snapshot instance/role/version/server start/database mismatch")
    if ts(b["metadata"]["time"])<=ts(a["metadata"]["time"]):raise ValueError("snapshots must be chronological")
    out={"mode":a["mode"],"instance":a["instance"],"start":a["metadata"]["time"],"end":b["metadata"]["time"],"rates":{},"queries":[],"plan_peaks":[],"statement_peaks":[],"table_candidates":[],"notes":[]}
    for name,fields in {"database":["xact_commit","xact_rollback","deadlocks","temp_bytes","blks_read","blks_hit"],"wal":["wal_bytes","wal_records","wal_fpi"],"checkpoint":["num_timed","num_requested","write_time","sync_time","buffers_written"]}.items():
        x,y=sec(a,name),sec(b,name)
        if not x or not y or not x["rows"] or not y["rows"]:
            out["notes"].append(name+" unavailable");continue
        duration=(ts(y["time"])-ts(x["time"])).total_seconds()
        d=delta(x["rows"][0],y["rows"][0],fields)
        if d is None or duration<=0:out["notes"].append(name+" counter reset, unknown reset time, or invalid interval");continue
        out["rates"][name]={"seconds":duration,**{f+"_per_second":round(v/duration,6) for f,v in d.items()}}
        if name=="database":out["rates"][name]["transactions_per_second"]=round((d["xact_commit"]+d["xact_rollback"])/duration,4)
    ra,rb=sec(a,"statement_reset"),sec(b,"statement_reset")
    reset_same=bool(ra and rb and ra["rows"] and rb["rows"] and ra["rows"][0].get("stats_reset") and ra["rows"][0].get("stats_reset")==rb["rows"][0].get("stats_reset"))
    xa,xb=sec(a,"statements"),sec(b,"statements")
    if xa and xb and reset_same:
        left={key(r):r for r in xa["rows"]};fields=["calls","total_exec_time","total_plan_time","plans","temp_blks_written","shared_blks_read","rows"]
        skipped=0
        for r in xb["rows"]:
            prev=left.get(key(r));d=delta(prev,r,fields,"stats_since") if prev else None
            if d is None or d["calls"]<=0:skipped+=1;continue
            out["queries"].append({"key":list(key(r)),"query_id":str(r["queryid"]),"calls":d["calls"],"mean_exec_ms":round(d["total_exec_time"]/d["calls"],4),
                 "mean_plan_ms":round(d["total_plan_time"]/d["plans"],4) if d["plans"] else None,
                 "temp_blocks_per_call":round(d["temp_blks_written"]/d["calls"],4),"reads_per_call":round(d["shared_blks_read"]/d["calls"],4),
                 "total_exec_ms":round(d["total_exec_time"],4)})
        out["notes"].append(f"{skipped} statement entries skipped (missing baseline, reset, no calls or invalid deltas); top-N truncation: {xa.get('truncated') or xb.get('truncated')}")
    else:out["notes"].append("Statement deltas unavailable; global reset identity missing/changed or stats inaccessible")
    for n,field in [("aurora_statements","statement_peaks"),("aurora_plans","plan_peaks")]:
        s=sec(b,n)
        if s:
            out[field]=[{k:r.get(k) for k in ("queryid","userid","dbid","toplevel","planid","calls","max_exec_peakmem","max_plan_peakmem","plan_captured_time")} for r in s["rows"]]
        else:out["notes"].append(n+" unavailable")
    ta,tb=sec(a,"table"),sec(b,"table")
    da,db=sec(a,"database"),sec(b,"database")
    if ta and tb and da and db and da["rows"] and db["rows"] and da["rows"][0].get("stats_reset") and da["rows"][0]["stats_reset"]==db["rows"][0].get("stats_reset"):
        left={(r["relid"],r["schemaname"],r["relname"]):r for r in ta["rows"]}
        seconds=(ts(tb["time"])-ts(ta["time"])).total_seconds()
        for r in tb["rows"]:
            old=left.get((r["relid"],r["schemaname"],r["relname"]))
            fs=("n_tup_ins","n_tup_upd","n_tup_del","n_tup_hot_upd","autovacuum_count","heap_blks_read","heap_blks_hit")
            if not old or seconds<=0 or any(not finite(old.get(f)) or not finite(r.get(f)) or r[f]<old[f] for f in fs):continue
            d={f:r[f]-old[f] for f in fs};changed=d["n_tup_ins"]+d["n_tup_upd"]+d["n_tup_del"]
            total=d["heap_blks_read"]+d["heap_blks_hit"]
            out["table_candidates"].append({"relation":r["schemaname"]+"."+r["relname"],"changes_per_second":round(changed/seconds,3),"dead_tuple_delta_estimate":r["n_dead_tup"]-old["n_dead_tup"],"autovacuums":d["autovacuum_count"],"heap_read_blocks":d["heap_blks_read"],"heap_hit_pct":round(100*d["heap_blks_hit"]/total,2) if total else None})
        out["table_candidates"].sort(key=lambda x:-x["heap_read_blocks"])
        out["notes"].append("Table deltas are provisional: per-relation resets or OID reuse may not be detectable; dead tuples are estimates.")
    else:out["notes"].append("Table interval unavailable or database reset identity changed")
    # Peaks are cumulative high-water marks, never subtract maxima or assert they occurred in this interval.
    out["notes"].append("Aurora peak memory fields are cumulative for the tracked entry, not interval peaks or proof of OOM. No SQL text captured.")
    out["queries"].sort(key=lambda x:-x["total_exec_ms"])
    return out
def regression(base,cur,min_calls=20,factor=2,absolute=20):
    if (base["instance"],base["mode"])!=(cur["instance"],cur["mode"]):raise ValueError("incompatible intervals")
    if ts(cur["start"])<ts(base["end"]):raise ValueError("intervals must not overlap")
    left={tuple(x["key"]):x for x in base["queries"]};out=[]
    for q in cur["queries"]:
        old=left.get(tuple(q["key"]))
        if old and min(old["calls"],q["calls"])>=min_calls and old["mean_exec_ms"]>0 and q["mean_exec_ms"]>=old["mean_exec_ms"]*factor and q["mean_exec_ms"]-old["mean_exec_ms"]>=absolute:
            out.append({"query_id":q["query_id"],"baseline_ms":old["mean_exec_ms"],"current_ms":q["mean_exec_ms"],"ratio":round(q["mean_exec_ms"]/old["mean_exec_ms"],2),"baseline_calls":old["calls"],"current_calls":q["calls"],"extra_exec_ms":round((q["mean_exec_ms"]-old["mean_exec_ms"])*q["calls"],2)})
    return sorted(out,key=lambda x:-x["extra_exec_ms"])
def load(p):return json.loads(pathlib.Path(p).read_text())
def render(result):
    e=lambda x:html.escape(str(x),quote=True)
    cur=result["current"]
    def table(rows,cols):
        return "<table><thead><tr>"+"".join("<th>"+e(x)+"</th>" for x in cols)+"</tr></thead><tbody>"+"".join("<tr>"+"".join("<td>"+e(r.get(x,""))+"</td>" for x in cols)+"</tr>" for r in rows[:100])+"</tbody></table>"
    return f"""<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>pgHealth interval comparison</title><style>body{{background:#0c1422;color:#e1e9f5;font:15px system-ui;margin:0}}main{{max-width:1150px;margin:auto;padding:24px}}section{{background:#162439;border:1px solid #31445b;border-radius:12px;padding:16px;margin:18px 0;overflow:auto}}h1 span{{color:#6ad9d3}}table{{border-collapse:collapse;width:100%}}td,th{{padding:10px;text-align:left;border-bottom:1px solid #31445b;white-space:nowrap}}p,small{{color:#aabbd0}}</style></head><body><main><h1>pgHealth <span>Performance Insights</span></h1><p>{e(cur['mode'])} · {e(cur['instance'])} · {e(cur['start'])} to {e(cur['end'])}</p>
<section><h2>Query regression candidates</h2><p>Compared using per-call interval deltas, not cumulative means. Candidates are not proof of plan changes.</p>{table(result['regressions'],['query_id','baseline_ms','current_ms','ratio','baseline_calls','current_calls','extra_exec_ms'])}</section>
<section><h2>Interval rates</h2>{table([{'category':n,'metric':k,'value':v} for n,d in cur['rates'].items() for k,v in d.items()],['category','metric','value'])}</section>
<section><h2>Table interval candidates</h2><p>Ranked by heap reads. Tuple estimates and per-relation resets constrain interpretation.</p>{table(cur["table_candidates"],["relation","changes_per_second","dead_tuple_delta_estimate","autovacuums","heap_read_blocks","heap_hit_pct"])}</section>
<section><h2>Aurora statement peak memory</h2><p>Reported maximum bytes across tracked calls; timing of the maximum is unknown.</p>{table(cur['statement_peaks'],['queryid','calls','max_exec_peakmem','max_plan_peakmem'])}</section>
<section><h2>Aurora plan peak memory</h2><p>Requires plan tracking; reported peak bytes are cumulative.</p>{table(cur['plan_peaks'],['queryid','planid','calls','max_exec_peakmem','max_plan_peakmem'])}</section>
<section><h2>Coverage and limitations</h2><ul>{''.join('<li>'+e(x)+'</li>' for x in cur['notes'])}</ul></section></main></body></html>"""
def demo():
    def snap(i):
        t=f"2026-12-23T19:{i*5:02d}:00+00:00";reset="2026-12-20T00:00:00+00:00"
        m={"time":t,"server_address":"demo","server_port":5432,"postmaster_start":reset,"database_oid":1,"database":"demo","version_num":170009,"reader":False}
        def s(rows):return {"status":"OK","time":t,"rows":rows,"count":len(rows),"truncated":False}
        # baseline 10ms/call; current 115ms/call
        calls=100+i*100;execs=[1000,2000,13500][i]
        q={"userid":1,"dbid":1,"queryid":991992,"toplevel":True,"calls":calls,"total_exec_time":execs,"total_plan_time":i*20,"plans":i*10,"shared_blks_read":i*100,"temp_blks_written":i*10,"rows":i*100,"stats_since":reset}
        sections={"database":s([dict(stats_reset=reset,xact_commit=i*30000,xact_rollback=i*10,deadlocks=0,temp_bytes=i*1000000,blks_read=i*100000,blks_hit=i*500000)]),
        "wal":s([dict(stats_reset=reset,wal_bytes=i*GIB,wal_records=i*10000,wal_fpi=i*1000)]),
        "checkpoint":s([dict(stats_reset=reset,num_timed=i,num_requested=i*2,write_time=i*1000,sync_time=i*25,buffers_written=i*5000)]),
        "statement_reset":s([dict(stats_reset=reset,dealloc=0)]),"statements":s([q]),
        "aurora_statements":s([{**q,"max_exec_peakmem":int((i+1)*GIB),"max_plan_peakmem":100*MIB}]),
        "aurora_plans":s([{**q,"planid":1234+i,"max_exec_peakmem":int((i+1)*GIB),"max_plan_peakmem":100*MIB}])}
        return {"mode":"DEMO","instance":"demo-writer","metadata":m,"sections":sections}
    return [snap(i) for i in range(3)]
MIB=1024**2
def main():
    p=argparse.ArgumentParser(description=__doc__);s=p.add_subparsers(dest="cmd",required=True)
    c=s.add_parser("snapshot");c.add_argument("--instance",required=True);c.add_argument("--output",required=True);c.add_argument("--limit",type=int,default=15000,choices=range(10,30001),metavar="10..30000");c.add_argument("--timeout",type=int,default=8,choices=range(1,31),metavar="1..30")
    a=s.add_parser("compare");a.add_argument("--baseline-start",required=True);a.add_argument("--baseline-end",required=True);a.add_argument("--current-start",required=True);a.add_argument("--current-end",required=True);a.add_argument("--output",required=True)
    d=s.add_parser("demo");d.add_argument("--output",required=True)
    args=p.parse_args()
    try:
        if args.cmd=="snapshot":private_write(args.output,json.dumps(collect(args.instance,args.limit,args.timeout),indent=2));return 0
        if args.cmd=="demo":
            v=demo();a,b,c,d=v[0],v[1],v[1],v[2]
        else:a,b,c,d=map(load,(args.baseline_start,args.baseline_end,args.current_start,args.current_end))
        if not all(same(a,x) for x in (b,c,d)):raise ValueError("all four snapshots must be same server identity and epoch")
        base,cur=interval(a,b),interval(c,d)
        result={"baseline":base,"current":cur,"regressions":regression(base,cur)}
        private_write(args.output+".json",json.dumps(result,indent=2));private_write(args.output+".html",render(result));return 0
    except (ValueError,RuntimeError,OSError,KeyError,subprocess.TimeoutExpired) as exc:print("History:",exc,file=sys.stderr);return 1
if __name__=="__main__":raise SystemExit(main())
