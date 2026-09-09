# Accepted-only EOF archive extraction

Run only after runtime archive finalization:

```
PYTHONPATH=src python -m scripts.capacity.accepted_eof_archive \
  /private/tmp/rqc-fleet-normal1000-2-20260910/database-archive.sql \
  /private/tmp/rqc-fleet-normal1000-2-accepted-eof-private.json
```

This is a streaming, offline COPY reader, with no database connection or process
launch. It anchors the archive SHA256 and exclusively creates a mode0600 report.
It locates the two exact recorded API turn IDs, requires their expected run IDs,
and extracts final job/attempt identity plus all events, generation jobs, dialogue,
assessment, lifecycle, receipt, control projection and finalization rows for those
runs. Receipt identities select matching ACK tombstones. Text and token fields are
hashed; operational event fields are retained. Timestamps stay as archived strings.

Interpretation must compare each job's accepted and terminal event payload attempt
with the final API generation_attempt. The final API row can have advanced after a
retry; it alone does not prove the attempt on the original wire. A failed job can
share its intended turn number with a later successful job, so canonical existence
must also bind client_message_id rather than turn number alone. This extractor
reports evidence rather than declaring that a terminal/canonical match passed.

Final cursor equality cannot identify the historical GENERATION_PENDING gate.
Request-time telemetry or previously captured snapshots are required to distinguish
an active generation, assessment gap, API applied gap, or delayed local wakeup.
