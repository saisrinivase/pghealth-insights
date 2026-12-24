# PostgreSQL log analyzer — offline preview

Open `pg-log-analyzer.html` locally in a current desktop browser. It is a self-contained HTML file: no server, database connection, AWS credentials, external JavaScript, telemetry or network requests. The file picker reads selected logs into browser memory only. Download the HTML from GitHub and open it from disk, rather than sending production logs to a hosted service. Follow your organization's data handling rules.

1. Select plain-text PostgreSQL log files from the **same affected instance** only, including rotated logs covering before and after the event. Do not mix writer and reader logs. Decompress .gz files locally first. Use up to 50 MiB total per analysis.
2. Confirm the instance checkbox and click Analyze selected logs. The demo uses fictional incident records and requires no inputs.
3. Check the incident severity, parsed coverage, event timestamps, affected PIDs, and any explicitly associated query information. Toggle Show explicitly logged SQL locally only on an approved workstation. The redacted JSON omits query text but still contains timestamps, PIDs, query identifiers and allocation details; protect it and do not commit it.
4. If a query statement is missing, the analyzer will not infer it from unrelated nearby entries. Obtain workload history or support evidence through approved channels. A logged allocation request is not total memory consumption, and a signal 9 is not itself proof of an OS OOM kill.

## Supported input and limitations

- Common Aurora text logs with UTC/offset timestamps and bracketed PID, and core PostgreSQL timestamp/PID text logs. Not yet CSV, JSON, CloudWatch wrapper, or arbitrary custom log formats. Check coverage before interpreting the summary. Only labeled query_id/queryid values in the prefix are extracted; other custom prefixes need an explicit adapter.
- Recognizes common allocation error messages or SQLSTATE 53200, server process signal 9, and typical recovery markers. A correlated error and recovery marker within five minutes is classified CRITICAL, not definitive causation. Counts are individual markers, not distinct incidents; analyze a narrow window per incident.
- Associates a STATEMENT or allocation DETAIL with a preceding matching logged PID within five seconds, interrupted by another primary record from that PID. For SIGKILL it can associate the postmaster's explicit "Failed process was running" DETAIL, not any arbitrary preceding SQL. Log PID reuse, duplicate files, interleaved messages and unconventional prefixes may reduce confidence. The parser preserves indented SQL continuations only and caps each statement at 16 KiB characters.
- No process RSS, query peak memory, actual memory context totals, execution plans or workload ranking can be derived from absent data. Optional Enhanced Monitoring integration is separate, not needed to run this tool.
- No logging changes or database/AWS queries are performed. The report may be incomplete for even genuine OOM events when the required log lines are missing.
- Synthetic parser validation only. Run `node test_log_analyzer.js`. Real Aurora 17.9 log format, browser interaction and production-scale files are not yet independently validated.

References:
- https://www.postgresql.org/docs/17/runtime-config-logging.html
- https://www.postgresql.org/docs/17/errcodes-appendix.html
- https://docs.aws.amazon.com/AmazonRDS/latest/AuroraUserGuide/USER_LogAccess.Concepts.PostgreSQL.html
