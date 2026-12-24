#!/usr/bin/env python3
"""Offline reader OOM incident evidence from instance-scoped AWS exports."""
import argparse
import collections
import datetime as dt
import html
import json
import pathlib
import re
import sys
from oom import ts, iso, private_write

UTC = dt.timezone.utc
MIB = 1024 ** 2
SEVERITY = re.compile(r"(?:^|:\s*)(LOG|ERROR|FATAL|PANIC|WARNING|DETAIL|HINT|STATEMENT|CONTEXT|NOTICE):\s*", re.I)
PID_PREFIX = re.compile(r"\[(\d+)\]")
OOM = re.compile(r"^(?:out of memory\b|could not allocate memory\b|cannot allocate memory\b|memory allocation failed\b)", re.I)
KILL = re.compile(r"^server process \(PID (\d+)\) was terminated by signal 9\b", re.I)
RECOVERY = re.compile(r"^(?:all server processes terminated; reinitializing|terminating any other active server processes|database system was interrupted\b|database system was not properly shut down\b|database system is ready to accept (?:read-only )?connections\b)", re.I)

def event_time(event):
    return dt.datetime.fromtimestamp(event["timestamp"] / 1000, UTC)

def identify(message):
    # Only classify a recognized first severity field and a message prefix.
    # Do not classify SQL text, DETAIL, CONTEXT, or arbitrary keyword matches.
    line = message.splitlines()[0] if message else ""
    match = SEVERITY.search(line)
    if not match:
        return None
    severity = match.group(1).upper()
    body = line[match.end():]
    pids = PID_PREFIX.findall(line[:match.start()])
    log_pid = int(pids[-1]) if pids else None
    kill = KILL.match(body)
    if severity in ("ERROR", "FATAL", "PANIC") and OOM.match(body):
        return "OOM_ALLOCATION_ERROR", log_pid
    if severity == "LOG" and kill:
        return "SIGKILL", int(kill.group(1))
    if severity == "LOG" and RECOVERY.match(body):
        return "RESTART_OR_RECOVERY", None
    return None

def matched_events(doc, stream, start, end):
    if not isinstance(doc.get("events"), list):
        raise ValueError("Expected AWS filter-log-events JSON with events array")
    if doc.get("nextToken"):
        raise ValueError("Input is paginated/truncated; export all pages first")
    return [e for e in doc["events"] if e.get("logStreamName") == stream
            and start <= event_time(e) <= end]

def numeric(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and value >= 0

def analyze(pg_doc, em_doc, pg_stream, resource_id, reader_id, start, end, metrics=None):
    start, end = ts(start), ts(end)
    if not 0 < (end - start).total_seconds() <= 24 * 3600:
        raise ValueError("Window must be positive and no longer than 24 hours")
    pg = matched_events(pg_doc, pg_stream, start, end)
    em = matched_events(em_doc, resource_id, start, end)
    markers = []
    for event in pg:
        match = identify(event.get("message", ""))
        if match:
            kind, pid = match
            markers.append({"time": iso(event_time(event)), "kind": kind, "pid": pid})
    markers.sort(key=lambda m: (m["time"], m["kind"]))
    samples = []
    for event in em:
        try:
            data = json.loads(event["message"])
        except (ValueError, KeyError, TypeError):
            continue
        if not isinstance(data, dict) or data.get("instanceID") != reader_id or data.get("instanceResourceID") != resource_id:
            continue
        try:
            at = ts(data["timestamp"])
        except (ValueError, KeyError, TypeError, AttributeError):
            continue
        if not start <= at <= end:
            continue
        memory = data.get("memory") or {}
        swap = data.get("swap") or {}
        rows = []
        # Omit process names: they may contain SQL or session identifiers.
        for p in data.get("processList") or []:
            if numeric(p.get("rss")) and isinstance(p.get("id"), int):
                rows.append({"pid": p["id"], "rss_kib": p["rss"], "tgid":p.get("tgid")})
        samples.append({"time": iso(at), "memory_free_kib": memory.get("free"),
                        "memory_total_kib": memory.get("total"), "swap_free_kib": swap.get("free"),
                        "processes": rows})
    samples.sort(key=lambda s: s["time"])
    oom = [m for m in markers if m["kind"] == "OOM_ALLOCATION_ERROR"]
    kills = [m for m in markers if m["kind"] == "SIGKILL"]
    recovery = [m for m in markers if m["kind"] == "RESTART_OR_RECOVERY"]
    correlated = any(0 <= (ts(r["time"]) - ts(o["time"])).total_seconds() <= 300
                     for o in oom for r in recovery)
    if correlated:
        severity, finding = "CRITICAL", "OOM allocation error and restart/recovery markers close in time; cause requires verification."
    elif oom:
        severity, finding = "HIGH", "OOM allocation error observed; restart linkage not established."
    elif kills:
        severity, finding = "HIGH", "SIGKILL observed; OOM cause not established."
    elif recovery:
        severity, finding = "REVIEW", "Restart/recovery marker observed; cause not established."
    else:
        severity, finding = "UNKNOWN", "No recognized incident markers; absence of evidence does not establish health."
    # Rank process observations in the five minutes preceding the first relevant marker.
    # Do not sum RSS: shared pages can be counted for multiple processes.
    anchor = ts((oom or kills or recovery)[0]["time"]) if (oom or kills or recovery) else None
    candidates = []
    if anchor:
        by_pid = {}
        marker_pids = {m["pid"] for m in oom + kills if m["pid"] is not None
                       and abs((ts(m["time"]) - anchor).total_seconds()) <= 300}
        for sample in samples:
            delta = (anchor - ts(sample["time"])).total_seconds()
            if not 0 <= delta <= 300:
                continue
            for p in sample["processes"]:
                key = p["pid"]
                prev = by_pid.get(key)
                if prev is None or p["rss_kib"] > prev["rss_kib"]:
                    by_pid[key] = {"pid": key, "rss_kib": p["rss_kib"], "time": sample["time"],
                                   "seconds_before_anchor": delta, "log_pid_overlap":key in marker_pids}
        candidates = sorted(by_pid.values(), key=lambda p: (not p["log_pid_overlap"], -p["rss_kib"]))[:20]
    cw = []
    for row in metrics or []:
        if row.get("instance") == reader_id and start <= ts(row["time"]) <= end and row.get("metric") in (
                "FreeableMemory","SwapUsage","DatabaseConnections","CPUUtilization") and numeric(row.get("value")):
            cw.append({k: row[k] for k in ("time","metric","statistic","value","unit")})
    return {"severity": severity, "finding": finding, "reader": reader_id,
            "window_start": iso(start), "window_end": iso(end), "anchor": iso(anchor) if anchor else None,
            "coverage": {"pg_events":len(pg), "enhanced_monitoring_samples":len(samples),
                         "enhanced_monitoring_events_rejected":len(em)-len(samples), "cloudwatch_points":len(cw)},
            "markers": markers, "process_candidates": candidates,
            "memory": [{k:v for k,v in s.items() if k != "processes"} for s in samples],
            "cloudwatch": cw,
            "limitations": ["A PostgreSQL allocation failure is not proof of an OS OOM kill.",
                "A SIGKILL or startup message alone is not OOM proof.",
                "60-second sampling may miss the terminating process or brief peaks; RSS includes shared pages.",
                "PID overlap is not definitive attribution; PIDs can be reused and query IDs are not supplied by Enhanced Monitoring.",
                "This report covers one selected reader and time window; verify exact instance stream and historical role.",
                "No raw log text or process names are written. Inspect original records securely; log formats may need additional parsers."]}

def render(report):
    esc = lambda v: html.escape(str(v), quote=True)
    def table(headers, rows):
        return "<table><thead><tr>" + "".join("<th>"+esc(x)+"</th>" for x in headers) + "</tr></thead><tbody>" + "".join(
            "<tr>"+"".join("<td>"+esc(x)+"</td>" for x in row)+"</tr>" for row in rows) + "</tbody></table>"
    mb = lambda v: round(v/1024,1) if numeric(v) else "Unavailable"
    color = {"CRITICAL":"#b91c1c","HIGH":"#b45309","REVIEW":"#805b10","UNKNOWN":"#475569"}[report["severity"]]
    out = ['<!doctype html><html lang="en"><meta charset="utf-8"><title>Reader incident evidence</title>',
        '<style>body{font:16px system-ui;max-width:1100px;margin:32px auto;padding:0 20px;color:#182638}table{border-collapse:collapse;width:100%;font-size:14px}th,td{padding:9px;border-bottom:1px solid #cbd5e1;text-align:left}th{background:#eef2f7}section{margin:26px 0}h1{font-size:30px}</style>',
        '<h1>pgHealth Insights | Reader incident evidence</h1>',
        f'<h2 style="color:{color}">{esc(report["severity"])} — {esc(report["finding"])}</h2>',
        f'<p>{esc(report["reader"])} | {esc(report["window_start"])} – {esc(report["window_end"])}</p>',
        '<h2>Evidence coverage</h2>', table(["Source","Count"], report["coverage"].items()),
        '<h2>Incident timeline — recognized log markers</h2>',
        table(["UTC","Marker","PID"], [[m["time"],m["kind"],m["pid"] or "—"] for m in report["markers"]]),
        '<h2>Top resident-memory process observations</h2><p>Five minutes before first selected incident marker; no summed RSS or query attribution.</p>',
        table(["PID","Peak observed RSS (MiB)","Sample UTC","Seconds before marker","Log PID overlap"],
          [[p["pid"],mb(p["rss_kib"]),p["time"],p["seconds_before_anchor"],p["log_pid_overlap"]] for p in report["process_candidates"]]),
        '<h2>Enhanced Monitoring memory timeline</h2><p>OS free memory is not CloudWatch FreeableMemory.</p>',
        table(["UTC","OS free (MiB)","OS total (MiB)","Swap free (MiB)"],[[s["time"],mb(s["memory_free_kib"]),mb(s["memory_total_kib"]),mb(s["swap_free_kib"])] for s in report["memory"]]),
        '<h2>CloudWatch metric timeline</h2>', table(["UTC","Metric","Statistic","Value","Unit"],[[m["time"],m["metric"],m["statistic"],m["value"],m["unit"]] for m in report["cloudwatch"]]),
        '<h2>Interpretation and limitations</h2><ul>', "".join("<li>"+esc(s)+"</li>" for s in report["limitations"]),"</ul></html>"]
    return "".join(out)

def main():
    p = argparse.ArgumentParser(description=__doc__)
    for name in ("pg-log","em-log","pg-stream","resource-id","reader-id","start","end","output"):
        p.add_argument("--"+name,required=True)
    p.add_argument("--metrics")
    a = p.parse_args()
    load = lambda path: json.loads(pathlib.Path(path).read_text(encoding="utf-8"))
    try:
        report = analyze(load(a.pg_log),load(a.em_log),a.pg_stream,a.resource_id,a.reader_id,a.start,a.end,
                         load(a.metrics) if a.metrics else None)
        private_write(a.output+".json",json.dumps(report,indent=2))
        private_write(a.output+".html",render(report))
        print(f'{report["severity"]}: saved incident report')
    except (ValueError, KeyError, OSError, TypeError) as exc:
        print("Reader incident report failed; check input JSON, exact streams, time window and output path.",file=sys.stderr)
        return 1
    return 0
if __name__ == "__main__":
    raise SystemExit(main())
