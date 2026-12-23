#!/usr/bin/env python3
"""Local-first Aurora OOM evidence recorder and incident correlator. Python 3.10+, psql."""
import argparse, collections, csv, datetime as dt, json, math, os, pathlib, subprocess, sys, time, html, shutil
from pghealth import call_psql, prelude

UTC=dt.timezone.utc
MIB=1024**2
GIB=1024**3
def now(): return dt.datetime.now(UTC)
def iso(t): return t.astimezone(UTC).isoformat(timespec="seconds")
def ts(s):
    t=dt.datetime.fromisoformat(s.replace("Z","+00:00"))
    if t.tzinfo is None: raise ValueError("timestamps require an explicit timezone")
    return t.astimezone(UTC)
def private_write(path,data):
    with os.fdopen(os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600),"w",encoding="utf-8") as f: f.write(data)
def query_json(sql, seconds=5):
    # No output from SQL except JSON, no credentials or query text in errors.
    p=call_psql(prelude(seconds)+sql+";\nROLLBACK;\n",seconds+15)
    try:
        v=json.loads(p.stdout.strip())
        if p.returncode: raise ValueError()
        return v
    except (ValueError,TypeError):
        raise RuntimeError("SQL collection failed (check privileges, connection and statement timeout)") from None

META="""SELECT json_build_object('server_version',current_setting('server_version'),
 'version_num',current_setting('server_version_num')::int,'database',current_database(),
 'recovery',pg_is_in_recovery(),'postmaster_start',pg_postmaster_start_time(),
 'server_address',inet_server_addr()::text,
 'stats_visible',pg_has_role(current_user,'pg_read_all_stats','USAGE'),
 'mem_available',to_regprocedure('pg_catalog.aurora_stat_memctx_usage()') IS NOT NULL,
 'settings',(SELECT json_object_agg(name,json_build_object('setting',setting,'unit',unit))
 FROM pg_settings WHERE name IN ('work_mem','hash_mem_multiplier','shared_buffers','max_connections',
 'maintenance_work_mem','autovacuum_work_mem','autovacuum_max_workers','max_parallel_workers',
 'max_parallel_workers_per_gather','temp_buffers','compute_query_id','max_worker_processes')))"""

def sample_sql(mem,limit):
    mem_cte = """SELECT pid,sum(allocated)::bigint AS allocated_bytes,sum(used)::bigint AS used_bytes
    FROM pg_catalog.aurora_stat_memctx_usage() GROUP BY pid""" if mem else """SELECT NULL::int AS pid,NULL::bigint AS allocated_bytes,NULL::bigint AS used_bytes WHERE false"""
    return f"""WITH a AS MATERIALIZED (
 SELECT pid,leader_pid,datid AS database_oid,usesysid AS user_oid,backend_start,query_start,
 CASE WHEN state='active' THEN query_id ELSE NULL END AS query_id,
 state,backend_type,wait_event_type,wait_event
 FROM pg_stat_activity WHERE pid<>pg_backend_pid()),
 m AS MATERIALIZED ({mem_cte}),
 combined AS MATERIALIZED (
 SELECT coalesce(a.pid,m.pid) AS pid,a.leader_pid,a.database_oid,a.user_oid,a.backend_start,a.query_start,
 a.query_id,a.state,a.backend_type,a.wait_event_type,a.wait_event,m.allocated_bytes,m.used_bytes
 FROM a FULL JOIN m ON a.pid=m.pid WHERE coalesce(a.pid,m.pid) IS DISTINCT FROM pg_backend_pid())
 SELECT json_build_object('time',clock_timestamp(),'postmaster_start',pg_postmaster_start_time(),
 'server_address',inet_server_addr()::text,'recovery',pg_is_in_recovery(),
 'memory_available',{'true' if mem else 'false'},'visible_rows',(SELECT count(*) FROM combined),
 'active_sessions',(SELECT count(*) FROM a WHERE state='active'),
 'client_sessions',(SELECT count(*) FROM a WHERE backend_type='client backend'),
 'total_context_bytes',(SELECT sum(allocated_bytes) FROM combined),
 'rows',coalesce((SELECT json_agg(q) FROM (SELECT * FROM combined
 ORDER BY allocated_bytes DESC NULLS LAST,pid LIMIT {limit}) q),'[]'::json))"""

def record(args):
    meta=query_json(META,args.timeout)
    if meta["version_num"]//10000 not in (17,18): raise RuntimeError("Only PostgreSQL 17/18 supported in this preview")
    if not meta["stats_visible"]: raise RuntimeError("Full stats visibility is required: pg_read_all_stats or equivalent")
    if not meta["mem_available"]:
        print("Warning: Aurora context function unavailable; activity-only mode, no direct memory attribution.",file=sys.stderr)
    # Each file contains only one labeled DB instance and collection run.
    path=pathlib.Path(args.output)
    start=now()
    with os.fdopen(os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600),"w",encoding="utf-8") as f:
        def write(obj):
            f.write(json.dumps(obj,default=str)+"\n");f.flush()
        write({"kind":"metadata","mode":"LIVE","instance":args.instance,"time":iso(start),"metadata":meta,
               "interval_seconds":args.interval,"row_limit":args.limit})
        deadline=time.monotonic()+args.minutes*60
        try:
            while time.monotonic()<deadline:
                tick=time.monotonic()
                try:
                    try: sample=query_json(sample_sql(meta["mem_available"],args.limit),args.timeout)
                    except RuntimeError:
                        if not meta["mem_available"]: raise
                        sample=query_json(sample_sql(False,args.limit),args.timeout)
                        sample["warning"]="Memory collection failed; activity-only fallback"
                    sample["kind"]="sample"
                    if (sample["server_address"],sample["postmaster_start"],sample["recovery"]) != (meta["server_address"],meta["postmaster_start"],meta["recovery"]):
                        write({"kind":"gap","time":iso(now()),"reason":"Instance/server identity or role changed; stop and start a new recording."})
                        break
                    write(sample)
                except (RuntimeError,subprocess.TimeoutExpired):
                    write({"kind":"gap","time":iso(now()),"reason":"Collection failed or timed out"})
                if path.stat().st_size>=args.max_mb*1024**2:
                    write({"kind":"gap","time":iso(now()),"reason":"File size cap reached; recording stopped"})
                    break
                time.sleep(max(0,min(deadline-time.monotonic(),args.interval-(time.monotonic()-tick))))
        except KeyboardInterrupt: pass
    print(f"Recording saved: {path}")

def sample_rows():
    # Explicitly fabricated, demonstrating memory growth and parallel workers.
    base=ts("2026-12-23T19:00:00Z")
    meta={"kind":"metadata","mode":"DEMO","instance":"demo-writer","time":iso(base),"interval_seconds":15,
          "metadata":{"server_version":"Aurora PostgreSQL 17.9 (simulated)","settings":{"work_mem":{"setting":"131072","unit":"kB"},"hash_mem_multiplier":{"setting":"2","unit":None}}}}
    result=[meta]
    for i in range(12):
        t=base+dt.timedelta(seconds=i*15)
        rows=[]
        for pid,leader,qid,kind,allocated,state in [
            (4101,None,991992,"client backend",int((1+i*.7)*GIB),"active"),
            (4102,4101,991992,"parallel worker",int((.4+i*.25)*GIB),"active"),
            (4103,4101,991992,"parallel worker",int((.3+i*.2)*GIB),"active"),
            (5201,None,771100,"client backend",int(2.1*GIB),"active"),
            (6201,None,None,"autovacuum worker",int((.2+i*.02)*GIB),None),
            (7301,None,None,"client backend",int(.8*GIB),"idle")]:
            if i>=10 and pid in (4101,4102,4103): continue
            rows.append(dict(pid=pid,leader_pid=leader,database_oid=16388,user_oid=2001,query_id=qid,backend_type=kind,
                        allocated_bytes=allocated,used_bytes=int(allocated*.8),state=state,
                        backend_start=iso(base-dt.timedelta(minutes=5)),query_start=iso(base-dt.timedelta(seconds=15)) if state=="active" else None,
                        wait_event_type=None,wait_event=None))
        result.append(dict(kind="sample",time=iso(t),memory_available=True,visible_rows=len(rows),rows=rows,
           active_sessions=sum(r["state"]=="active" for r in rows),client_sessions=3,total_context_bytes=sum(r["allocated_bytes"] for r in rows)))
    return result

def load(path):
    with open(path,encoding="utf-8") as f: values=[json.loads(line) for line in f if line.strip()]
    if not values or values[0].get("kind")!="metadata": raise ValueError("Missing recording metadata")
    return values[0],values[1:]

def group_sample(s):
    rows=s.get("rows",[])
    lookup={r["pid"]:r for r in rows if r.get("pid") is not None}
    groups={}
    for r in rows:
        # Only attribute memory for active queries. Idle context retention is separate.
        leader=lookup.get(r.get("leader_pid"))
        if r.get("backend_type")=="parallel worker":
            active=leader if leader and leader.get("state")=="active" else None
        else: active=r if r.get("state")=="active" else None
        if active and active.get("query_id") is not None and active.get("backend_start") and active.get("query_start"):
            key=(active.get("database_oid"),active.get("user_oid"),str(active["query_id"]),active["pid"],
                 active["backend_start"],active["query_start"])
            item=groups.setdefault(key,{"query_id":key[2],"database_oid":key[0],"user_oid":key[1],"leader_pid":key[3],
                 "backend_start":key[4],"query_start":key[5],"allocated_bytes":0,"known_pids":0,"pids":[]})
            if r.get("allocated_bytes") is not None:
                item["allocated_bytes"]+=r["allocated_bytes"];item["known_pids"]+=1
            item["pids"].append(r["pid"])
    return groups

def analyze(meta,events,incident=None,pid=None,window=300,metrics=None):
    at=ts(incident) if incident else None
    samples=sorted((s for s in events if s.get("kind")=="sample" and (not at or at-dt.timedelta(seconds=window)<=ts(s["time"])<=at)),key=lambda s:ts(s["time"]))
    records={};timeline=[]; background=collections.defaultdict(int)
    covered=0;truncated=0
    for s in samples:
        known=s.get("memory_available",False)
        covered+=int(known); truncated+=int(s.get("visible_rows",0)>len(s.get("rows",[])))
        gs=group_sample(s)
        for key,g in gs.items():
            if not known or not g["known_pids"]: continue
            entry=records.setdefault(key,{**g,"first_bytes":g["allocated_bytes"],"peak_bytes":0,"last_bytes":0,"samples":0,"first_seen":s["time"],"last_seen":s["time"],"incident_pid_match":False,"pid_match_last_seen":None})
            entry["peak_bytes"]=max(entry["peak_bytes"],g["allocated_bytes"]);entry["last_bytes"]=g["allocated_bytes"];entry["samples"]+=1;entry["last_seen"]=s["time"]
            if pid is not None and pid in g["pids"]:
                entry["incident_pid_match"]=True;entry["pid_match_last_seen"]=s["time"]
            entry["pids"]=sorted(set(entry["pids"]+g["pids"]))
        per=collections.defaultdict(int)
        for row in s.get("rows",[]):
            if row.get("allocated_bytes") is not None:
                k=row.get("backend_type") or "unattributed"
                per[k]+=row["allocated_bytes"]
        for k,v in per.items(): background[k]=max(background[k],v)
        timeline.append({"time":s["time"],"total_context_bytes":s.get("total_context_bytes"),"active":s.get("active_sessions"),"memory_available":known})
    candidates=[]
    for e in records.values():
        e["growth_bytes"]=e["last_bytes"]-e["first_bytes"]
        e["seconds_before_incident"]=(at-ts(e["last_seen"])).total_seconds() if at else None
        # Strongest available evidence is a near-event PID match, still not proof:
        # PID reuse and context allocation outside the current query remain possible.
        e["evidence"]="PID overlap near incident" if e["incident_pid_match"] and at and (at-ts(e["pid_match_last_seen"])).total_seconds()<=max(30,2*meta.get("interval_seconds",15)) else "Repeated growth" if e["samples"]>=2 and e["growth_bytes"]>256*MIB else "Memory context association"
        candidates.append(e)
    candidates.sort(key=lambda e:(e["evidence"]!="PID overlap near incident",-e["peak_bytes"]))
    selected_metrics=[]
    for m in metrics or []:
        t=ts(m["time"])
        if m["instance"]!=meta["instance"]: continue
        if at and not at-dt.timedelta(seconds=window)<=t<=at: continue
        selected_metrics.append(m)
    return {"mode":meta.get("mode","LIVE"),"instance":meta["instance"],"incident":incident,"incident_pid":pid,
         "samples":len(samples),"memory_samples":covered,"truncated_samples":truncated,"gaps":sum(e.get("kind")=="gap" for e in events),
         "candidates":candidates,"timeline":timeline,"background_peaks":dict(background),"metrics":selected_metrics,
         "settings":meta.get("metadata",{}).get("settings",{}),
         "limitations":["Memory contexts are not process RSS or query-exclusive allocations.","OOM may be collective, non-query memory, or a short spike between samples.","PID overlap is not proof; verify same instance, exact log time, backend lifetime and query identifier.","Only active queries are associated; idle and background allocations remain separate.","Missing and truncated samples reduce attribution confidence."]}

def cw(args):
    if not shutil.which("aws"): raise RuntimeError("AWS CLI is required")
    start,end=ts(args.start),ts(args.end)
    if not 0<(end-start).total_seconds()<=86400: raise ValueError("CloudWatch export window must be >0 and <=24 hours")
    records=[]
    for metric,stat in [("FreeableMemory","Minimum"),("SwapUsage","Maximum"),("DatabaseConnections","Maximum"),("CPUUtilization","Maximum")]:
        p=subprocess.run(["aws","cloudwatch","get-metric-statistics","--namespace","AWS/RDS","--metric-name",metric,
            "--dimensions","Name=DBInstanceIdentifier,Value="+args.instance,"--start-time",iso(start),"--end-time",iso(end),
            "--period","60","--statistics",stat,"--region",args.region,"--output","json","--no-cli-pager"],
            capture_output=True,text=True,timeout=60)
        if p.returncode: raise RuntimeError("CloudWatch metric retrieval failed: "+metric)
        for d in json.loads(p.stdout).get("Datapoints",[]): records.append(dict(instance=args.instance,time=d["Timestamp"],metric=metric,statistic=stat,value=d[stat],unit=d["Unit"]))
    private_write(args.output,json.dumps(records,indent=2))
    print(f"Saved {len(records)} metric points")

def render(report):
    e=lambda v:html.escape(str(v),quote=True)
    gb=lambda v:f"{v/GIB:.2f} GiB" if v is not None else "Unavailable"
    candidates=report["candidates"]
    def tr(x): return "<tr>"+"".join(f"<td>{e(v)}</td>" for v in x)+"</tr>"
    table="".join(tr([r["query_id"],r["leader_pid"],", ".join(map(str,r["pids"])),gb(r["peak_bytes"]),gb(r["growth_bytes"]),r["samples"],r["last_seen"],r["evidence"]]) for r in candidates[:50])
    metrics="".join(tr([m["time"],m["metric"],m["statistic"],gb(m["value"]) if m["unit"]=="Bytes" else m["value"],m["unit"]]) for m in report["metrics"])
    bg="".join(tr([k,gb(v)]) for k,v in sorted(report["background_peaks"].items(),key=lambda x:-x[1]))
    settings="".join(tr([k,v["setting"],v.get("unit") or ""]) for k,v in sorted(report["settings"].items()))
    # Static timeline bars, no external JS. Scale against max sampled total.
    maxv=max([t["total_context_bytes"] or 0 for t in report["timeline"]]+[1])
    bars="".join(f'<div class="line"><span>{e(t["time"][11:19])}</span><div class="track"><div style="width:{100*(t["total_context_bytes"] or 0)/maxv:.1f}%"></div></div><b>{e(gb(t["total_context_bytes"]))}</b></div>' for t in report["timeline"][-120:])
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>OOM Investigator</title><style>
*{{box-sizing:border-box}}body{{margin:0;background:#0b1220;color:#e7edf7;font:15px/1.5 system-ui}}main{{max-width:1200px;margin:auto;padding:24px}}h1{{font-size:32px;margin-bottom:0}}h1 span{{color:#6ad9d3}}p,small{{color:#afbed2}}.banner,section{{background:#142135;border:1px solid #2e4056;border-radius:12px;padding:18px;margin:16px 0}}.banner{{border-left:5px solid #ffb774}}.stats{{display:grid;grid-template-columns:repeat(auto-fit,minmax(140px,1fr));gap:12px}}.stats div{{padding:14px;background:#17283f;border-radius:10px}}.stats b{{display:block;font-size:26px}}.scroll{{overflow:auto}}table{{width:100%;border-collapse:collapse}}td,th{{padding:10px;text-align:left;border-bottom:1px solid #2e4056;white-space:nowrap}}th{{color:#a8c2da}}.line{{display:flex;align-items:center;gap:12px;margin:6px 0}}.line span{{font-size:12px;width:60px;color:#a8c2da}}.line b{{width:95px;font-size:12px;text-align:right}}.track{{height:12px;flex:1;background:#26384e;border-radius:4px;overflow:hidden}}.track div{{height:100%;background:#65cdc6}}a{{color:#65cdc6}}
</style></head><body><main><h1>pgHealth <span>OOM Investigator</span></h1><p>Memory evidence and incident correlation · v0.3.0</p>
<div class="banner"><b>{e(report['mode'])} • {e(report['instance'])}</b><p>{'Simulated data only; no database was accessed.' if report['mode']=='DEMO' else 'Live collection; evidence is not definitive attribution.'}</p><p>Incident: {e(report['incident'] or 'No incident time supplied')} · PID: {e(report['incident_pid'] or 'Not supplied')}</p></div>
<div class="stats"><div><small>Snapshots</small><b>{report['samples']}</b></div><div><small>Memory snapshots</small><b>{report['memory_samples']}</b></div><div><small>Query executions</small><b>{len(candidates)}</b></div><div><small>Collection gaps</small><b>{report['gaps']}</b></div><div><small>Truncated samples</small><b>{report['truncated_samples']}</b></div></div>
<section><h2>Memory-context timeline</h2><p>Sum of reported contexts, not host RAM or RSS. Last 120 selected samples.</p>{bars or '<p>No samples available.</p>'}</section>
<section><h2>Ranked query execution candidates</h2><p>Parallel workers grouped by observed leader. Peak context allocation is not query-exclusive. Verify log evidence.</p><div class="scroll"><table><thead><tr><th>Query ID</th><th>Leader PID</th><th>Observed PIDs</th><th>Peak allocated</th><th>Observed change</th><th>Samples</th><th>Last seen</th><th>Evidence</th></tr></thead><tbody>{table}</tbody></table></div></section>
<section><h2>Backend type peaks</h2><p>Peak summed context allocation within one sample; categories may peak at different times.</p><table><tr><th>Backend type</th><th>Peak</th></tr>{bg}</table></section>
<section><h2>CloudWatch evidence</h2><p>Only same-instance points within the supplied incident window. One-minute values cannot locate short spikes precisely.</p><div class="scroll"><table><tr><th>Timestamp</th><th>Metric</th><th>Statistic</th><th>Value</th><th>Unit</th></tr>{metrics}</table></div>{'<p>No metric data supplied or matched.</p>' if not metrics else ''}</section>
<section><h2>Observed session settings</h2><p>These are monitoring-session settings; application overrides may differ.</p><table><tr><th>Setting</th><th>Value</th><th>Unit</th></tr>{settings}</table></section>
<section><h2>Interpretation limits</h2><ul>{''.join('<li>'+e(x)+'</li>' for x in report['limitations'])}</ul><p><a href="https://docs.aws.amazon.com/AmazonRDS/latest/AuroraUserGuide/aurora_stat_memctx_usage.html">AWS memory context documentation</a></p></section></main></body></html>"""

def output(rep,base):
    private_write(base+".json",json.dumps(rep,indent=2))
    private_write(base+".html",render(rep))
    print(f"Saved {base}.html and {base}.json")

def budget(work_mem_mib,hash_multiplier,concurrent,sort_nodes,hash_nodes,participants,headroom_gib=None):
    values=(work_mem_mib,hash_multiplier,concurrent,sort_nodes,hash_nodes,participants)
    if any(not math.isfinite(v) or v<0 for v in values) or min(work_mem_mib,hash_multiplier,concurrent,participants)<=0:
        raise ValueError("positive memory, concurrency, multiplier and participants required; node counts must be nonnegative")
    per_group=work_mem_mib*(sort_nodes+hash_nodes*hash_multiplier)*participants
    modeled=per_group*concurrent/1024
    return {"work_mem_mib":work_mem_mib,"hash_mem_multiplier":hash_multiplier,"concurrent_queries":concurrent,
            "simultaneous_sort_like_nodes":sort_nodes,"simultaneous_hash_nodes":hash_nodes,"participants_per_query":participants,
            "modeled_operation_memory_gib":round(modeled,3),"per_query_group_mib":round(per_group,3),
            "assumed_available_headroom_gib":headroom_gib,
            "modeled_exceeds_headroom":modeled>headroom_gib if headroom_gib is not None else None,
            "interpretation":"Scenario estimate, not observed usage or an upper bound. Plan phases, shared parallel hash, non-work_mem allocations, caches, maintenance and role overrides change actual behavior."}

def main():
    p=argparse.ArgumentParser(description=__doc__);sub=p.add_subparsers(dest="command",required=True)
    r=sub.add_parser("record");r.add_argument("--instance",required=True);r.add_argument("--output",required=True);r.add_argument("--interval",type=int,default=15,choices=range(10,301));r.add_argument("--minutes",type=int,default=60,choices=range(1,1441));r.add_argument("--timeout",type=int,default=5,choices=range(1,11));r.add_argument("--limit",type=int,default=2500,choices=range(100,10001));r.add_argument("--max-mb",type=int,default=256,choices=range(1,2049))
    a=sub.add_parser("analyze");a.add_argument("--input",required=True);a.add_argument("--incident");a.add_argument("--pid",type=int);a.add_argument("--window",type=int,default=300,choices=range(30,3601));a.add_argument("--metrics");a.add_argument("--output",required=True)
    d=sub.add_parser("demo");d.add_argument("--output",required=True)
    c=sub.add_parser("cloudwatch");c.add_argument("--instance",required=True);c.add_argument("--region",required=True);c.add_argument("--start",required=True);c.add_argument("--end",required=True);c.add_argument("--output",required=True)
    b=sub.add_parser("budget");b.add_argument("--work-mem-mib",type=float,required=True);b.add_argument("--hash-multiplier",type=float,default=2);b.add_argument("--concurrent",type=int,required=True);b.add_argument("--sort-nodes",type=int,required=True);b.add_argument("--hash-nodes",type=int,required=True);b.add_argument("--participants",type=int,default=1);b.add_argument("--headroom-gib",type=float)
    args=p.parse_args()
    try:
        if args.command=="budget":
            if args.headroom_gib is not None and (not math.isfinite(args.headroom_gib) or args.headroom_gib<=0): raise ValueError("headroom must be positive")
            print(json.dumps(budget(args.work_mem_mib,args.hash_multiplier,args.concurrent,args.sort_nodes,args.hash_nodes,args.participants,args.headroom_gib),indent=2))
        elif args.command=="record": record(args)
        elif args.command=="cloudwatch": cw(args)
        elif args.command=="demo":
            v=sample_rows(); incident="2026-12-23T19:02:30Z"
            m=[dict(instance="demo-writer",time=f"2026-12-23T19:0{i}:00Z",metric="FreeableMemory",statistic="Minimum",value=int((14-i*6.5)*GIB),unit="Bytes") for i in range(3)]
            output(analyze(v[0],v[1:],incident,4101,300,m),args.output)
            private_write(args.output+".jsonl","".join(json.dumps(x)+"\n" for x in v))
        else:
            meta,events=load(args.input)
            if args.pid and not args.incident: raise ValueError("--pid requires --incident")
            metrics=json.loads(pathlib.Path(args.metrics).read_text()) if args.metrics else None
            output(analyze(meta,events,args.incident,args.pid,args.window,metrics),args.output)
        return 0
    except (RuntimeError,ValueError,OSError,subprocess.TimeoutExpired,KeyError) as ex:
        print(f"OOM: {ex}",file=sys.stderr);return 1
if __name__=="__main__":
    import shutil
    raise SystemExit(main())
