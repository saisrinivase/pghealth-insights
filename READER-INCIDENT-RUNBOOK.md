# Reader incident evidence pilot

This offline report investigates one already-ended Aurora PostgreSQL reader incident window using existing CloudWatch exports. It does not connect to PostgreSQL or AWS, change parameters, or claim to recover lost SQL text.

## Export the evidence on an authorized workstation

Select the affected reader's exact PostgreSQL log stream in its cluster's PostgreSQL log group, and its immutable DB resource ID (DbiResourceId), which is the stream in RDSOSMetrics. Do not use the writer or cluster load-balanced endpoint. Verify the historical role, especially after a failover. Use a 30–60 minute window centered on the known incident, including recovery. Enter UTC times and corresponding epoch milliseconds. Use an existing approved read-only AWS role and approved region/profile. Logs Insights or log export may incur AWS charges.

Example shell commands; substitute values privately. Keep all exports and reports outside the Git checkout, on protected storage. Do not upload source logs.

```sh
umask 077
mkdir -p "$HOME/pghealth-private"
cd "$HOME/pghealth-private"
# Set these to actual values before collection:
# AWS_REGION, CLUSTER, READER, PG_STREAM, RESOURCE_ID
# START_UTC, END_UTC (ISO-8601 UTC)
# START_MS, END_MS (epoch milliseconds)
aws logs filter-log-events --region "$AWS_REGION" \
  --log-group-name "/aws/rds/cluster/$CLUSTER/postgresql" \
  --log-stream-names "$PG_STREAM" --start-time "$START_MS" \
  --end-time "$END_MS" --output json --no-cli-pager > pg-reader.json
aws logs filter-log-events --region "$AWS_REGION" \
  --log-group-name RDSOSMetrics --log-stream-names "$RESOURCE_ID" \
  --start-time "$START_MS" --end-time "$END_MS" \
  --output json --no-cli-pager > em-reader.json
# Optional: use the existing metric export (read-only).
python3 /path/to/pghealth-insights/oom.py cloudwatch --instance "$READER" \
  --region "$AWS_REGION" --start "$START_UTC" --end "$END_UTC" --output cw-reader.json
```

The AWS CLI normally paginates filter-log-events automatically; do not use --no-paginate or --max-items. Verify that each export succeeded and is complete. If PostgreSQL logs were not exported to CloudWatch during the incident, collect them through your approved RDS log retrieval workflow; this pilot only accepts AWS filter-log-events JSON.

## Analyze offline

```sh
python3 /path/to/pghealth-insights/reader_oom.py \
  --pg-log pg-reader.json --em-log em-reader.json \
  --pg-stream "$PG_STREAM" --resource-id "$RESOURCE_ID" \
  --reader-id "$READER" --start "$START_UTC" --end "$END_UTC" \
  --metrics cw-reader.json --output reader-incident
```

Omit --metrics if no CloudWatch metric export is available. Open reader-incident.html locally.

The report identifies recognized OOM allocation errors, SIGKILL, and recovery/startup markers; marks OOM plus a recovery marker within five minutes as CRITICAL correlation, not confirmed causation; ranks observed process RSS in the five minutes preceding the selected marker; and displays OS memory and optional CloudWatch data. No recognized event means UNKNOWN, not PASS. Raw SQL/log messages and process names are intentionally omitted. A log PID is not necessarily a culprit and can be reused. RSS contains shared pages; never sum process RSS to infer actual total consumption. At 60-second resolution, a short spike may be missed. OS free memory and CloudWatch FreeableMemory are different.

The parser handles common PostgreSQL severity-prefixed log message formats. Verify unmatched or custom log formats in your own environment; this pilot has only synthetic input tests, not real AWS export validation. Multiple incidents should be analyzed in separate time windows. RDS event ingestion, automated AWS collection, query-ID correlation, and benchmark validation remain follow-up work.

References:
- https://docs.aws.amazon.com/AmazonRDS/latest/AuroraUserGuide/USER_Monitoring.OS.CloudWatchLogs.html
- https://docs.aws.amazon.com/AmazonRDS/latest/AuroraUserGuide/USER_Monitoring-Available-OS-Metrics.html
- https://docs.aws.amazon.com/AmazonRDS/latest/AuroraUserGuide/AuroraPostgreSQL.CloudWatch.Monitor.html
