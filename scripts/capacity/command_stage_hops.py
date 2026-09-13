"""Rebuild per-call hop latencies from an api.command-stages.jsonl record.

Offline reader for one measurement run. It joins the closed command-stage spans
of one call back together and reports how long each hop of an end request took,
reproducing the R04 frozen-measurement breakdown that was first done by hand.

Only closed spans (event == "command_stage") are used. Request-side spans of an
end request (intent_commit, observer_wait, response_end) carry call_id while the
consumer-side spans (http_send, settlement_commit) carry run_id. observer_wait
carries both, so it is the join that puts call-only and run-only spans into one
call.

Hops of one end request, all in milliseconds:

1. intent_commit          intent_commit(end) start -> end
2. claim_wait             intent_commit(end) end -> http_send(end) start
3. http_send              http_send(end) start -> end (Chat accepts the command)
4. execution_and_pickup   http_send(end) end -> start of the first
                          settlement_commit without command_kind that started
                          afterwards (Chat runs, API collects the completion)
5. completion_settlement  that settlement_commit start -> end
6. observer_wake          that settlement_commit end -> observer_wait(end) end
total                     intent_commit(end) start -> observer_wait(end) end

Session commands have no request-side span in this file, so their claim wait
comes from command_stage_readiness rows: due_age_ms is how long the command had
been due when the consumer observed it eligible (eligible_observed_ns). The
same readiness rows give the arrival and claim counts of the 10-second table
that --buckets prints to locate load waves.

Percentiles use the sorted sample at index int(q * n) clamped to the last
sample, the same rank the R04 ad-hoc analysis used, so the figures agree with
the frozen record (end100 total p50 2,997 ms / p95 4,671 ms). Empty samples are
reported as missing (None / "-"), never as 0.

Usage:
    python -m scripts.capacity.command_stage_hops RUN_DIR [--buckets] [--json]
"""

from __future__ import annotations

import argparse
import json
import sys
from bisect import bisect_left
from collections import defaultdict
from pathlib import Path

from scripts.capacity.completion_measurement_report import COMMAND_STAGE_SCHEMA_VERSION

COMMAND_STAGES_FILENAME = "api.command-stages.jsonl"
NS_PER_MS = 1_000_000
DEFAULT_BUCKET_SECONDS = 10

END_HOPS = (
    ("intent_commit", "1 intent_commit(end)"),
    ("claim_wait", "2 intent end -> http_send start (API consumer claim wait)"),
    ("http_send", "3 http_send(end) (Chat accept)"),
    ("execution_and_pickup", "4 http_send end -> completion settlement start"),
    ("completion_settlement", "5 completion settlement_commit"),
    ("observer_wake", "6 settlement end -> observer_wait end"),
    ("total", "TOTAL intent_commit start -> observer_wait end"),
)
SESSION_HOPS = (
    ("claim_wait", "readiness due_age_ms (due -> observed eligible)"),
    ("observed_to_send", "eligible observed -> http_send(session) start"),
    ("http_send", "http_send(session) (Chat accept)"),
    ("identity_lookup", "http_send(session, identity_lookup)"),
    ("send_to_settlement", "http_send end -> settlement_commit(session) start"),
    ("settlement", "settlement_commit(session)"),
)
BUCKET_PHASES = ("dispatch_claim", "http_send", "settlement_commit")


def percentile(values, q):
    """Sorted sample at rank int(q * n), clamped; matches the R04 ad-hoc figures."""
    if not values:
        return None
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(q * len(ordered)))]


def distribution(values):
    samples = [v for v in values if v is not None]
    if not samples:
        return {"count": 0, "p50_ms": None, "p95_ms": None, "max_ms": None}
    return {
        "count": len(samples),
        "p50_ms": round(percentile(samples, 0.5), 3),
        "p95_ms": round(percentile(samples, 0.95), 3),
        "max_ms": round(max(samples), 3),
    }


def resolve_input(target):
    path = Path(target)
    if path.is_dir():
        path = path / COMMAND_STAGES_FILENAME
    if not path.is_file():
        raise FileNotFoundError(f"command-stage record not found: {path}")
    return path


def read_rows(path):
    """Yield parsed JSON objects; malformed or non-object lines are counted, not raised."""
    malformed = 0
    rows = []
    with Path(path).open("r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except ValueError:
                malformed += 1
                continue
            if not isinstance(row, dict):
                malformed += 1
                continue
            rows.append(row)
    return rows, malformed


def _is_ns(value):
    return isinstance(value, int) and not isinstance(value, bool)


def closed_spans(rows):
    """Closed api command-stage spans with integer start/end, in file order."""
    spans = []
    for row in rows:
        if row.get("event") != "command_stage":
            continue
        if row.get("schema_version") != COMMAND_STAGE_SCHEMA_VERSION:
            continue
        if row.get("role") not in (None, "api"):
            continue
        started, ended = row.get("started_ns"), row.get("ended_ns")
        if not (_is_ns(started) and _is_ns(ended)) or ended < started:
            continue
        spans.append(row)
    return spans


def readiness_rows(rows):
    out = []
    for row in rows:
        if row.get("event") != "command_stage_readiness":
            continue
        due_age = row.get("due_age_ms")
        observed = row.get("eligible_observed_ns")
        if isinstance(due_age, bool) or not isinstance(due_age, (int, float)):
            continue
        if not _is_ns(observed):
            continue
        out.append(row)
    return out


class CallLink:
    """call_id -> run_id learned from observer_wait spans.

    A call normally has one observer_wait. If it has several (one per end
    request), a call-only span is attached to the observer_wait that starts at
    or after the span itself, which is the request the span belongs to.
    """

    def __init__(self, spans):
        waits = defaultdict(list)
        for span in spans:
            if span.get("phase") != "observer_wait":
                continue
            call_id, run_id = span.get("call_id"), span.get("run_id")
            if call_id is None or run_id is None:
                continue
            waits[call_id].append((span["started_ns"], run_id))
        self._waits = {call: sorted(items) for call, items in waits.items()}
        self._starts = {call: [s for s, _ in items] for call, items in self._waits.items()}
        self.ambiguous_calls = sorted(
            call for call, items in self._waits.items() if len({r for _, r in items}) > 1
        )

    def run_for(self, call_id, started_ns):
        items = self._waits.get(call_id)
        if not items:
            return None
        index = bisect_left(self._starts[call_id], started_ns)
        if index >= len(items):
            index = len(items) - 1
        return items[index][1]

    def run_id_of(self, span):
        run_id = span.get("run_id")
        if run_id is not None:
            return run_id
        call_id = span.get("call_id")
        if call_id is None:
            return None
        return self.run_for(call_id, span["started_ns"])


def _ms(delta_ns):
    return delta_ns / NS_PER_MS


def _first(spans):
    return min(spans, key=lambda s: s["started_ns"]) if spans else None


def end_hops(spans, link):
    """One record per end request, keyed by run_id, with each hop in ms or None."""
    by_run = defaultdict(lambda: defaultdict(list))
    for span in spans:
        run_id = link.run_id_of(span)
        if run_id is None:
            continue
        by_run[run_id][(span.get("phase"), span.get("command_kind"))].append(span)

    records = []
    for run_id, phases in by_run.items():
        intent = _first(phases.get(("intent_commit", "end"), []))
        observer = _first(phases.get(("observer_wait", "end"), []))
        if intent is None or observer is None:
            continue
        send = _first(phases.get(("http_send", "end"), []))
        settlement = None
        if send is not None:
            settlement = _first(
                [
                    s
                    for s in phases.get(("settlement_commit", None), [])
                    if s["started_ns"] >= send["ended_ns"]
                ]
            )
        record = {
            "run_id": run_id,
            "call_id": intent.get("call_id"),
            "request_id": intent.get("request_id"),
            "intent_started_ns": intent["started_ns"],
            "intent_commit": _ms(intent["ended_ns"] - intent["started_ns"]),
            "claim_wait": None,
            "http_send": None,
            "execution_and_pickup": None,
            "completion_settlement": None,
            "observer_wake": None,
            "total": _ms(observer["ended_ns"] - intent["started_ns"]),
        }
        if send is not None:
            record["claim_wait"] = _ms(send["started_ns"] - intent["ended_ns"])
            record["http_send"] = _ms(send["ended_ns"] - send["started_ns"])
        if settlement is not None:
            record["execution_and_pickup"] = _ms(settlement["started_ns"] - send["ended_ns"])
            record["completion_settlement"] = _ms(settlement["ended_ns"] - settlement["started_ns"])
            record["observer_wake"] = _ms(observer["ended_ns"] - settlement["ended_ns"])
        records.append(record)
    records.sort(key=lambda r: r["intent_started_ns"])
    return records


def session_hops(spans, readiness):
    """One record per session command (by call_id) with each hop in ms or None."""
    observed = {}
    for row in readiness:
        if row.get("command_kind") != "session" or row.get("call_id") is None:
            continue
        observed.setdefault(row["call_id"], row)

    by_call = defaultdict(lambda: defaultdict(list))
    for span in spans:
        if span.get("command_kind") != "session" or span.get("call_id") is None:
            continue
        by_call[span["call_id"]][(span.get("phase"), span.get("reason"))].append(span)

    records = []
    for call_id in sorted(set(by_call) | set(observed), key=lambda c: (str(type(c)), c)):
        phases = by_call.get(call_id, {})
        ready = observed.get(call_id)
        send = _first(phases.get(("http_send", None), []))
        lookup = _first(phases.get(("http_send", "identity_lookup"), []))
        settlement = _first(phases.get(("settlement_commit", None), []))
        record = {
            "call_id": call_id,
            "claim_wait": float(ready["due_age_ms"]) if ready else None,
            "observed_to_send": None,
            "http_send": None,
            "identity_lookup": None,
            "send_to_settlement": None,
            "settlement": None,
        }
        if send is not None:
            record["http_send"] = _ms(send["ended_ns"] - send["started_ns"])
            if ready is not None:
                record["observed_to_send"] = _ms(send["started_ns"] - ready["eligible_observed_ns"])
        if lookup is not None:
            record["identity_lookup"] = _ms(lookup["ended_ns"] - lookup["started_ns"])
        if settlement is not None:
            record["settlement"] = _ms(settlement["ended_ns"] - settlement["started_ns"])
            last_send = max(
                [s for s in (send, lookup) if s is not None],
                key=lambda s: s["ended_ns"],
                default=None,
            )
            if last_send is not None:
                record["send_to_settlement"] = _ms(settlement["started_ns"] - last_send["ended_ns"])
        records.append(record)
    return records


def readiness_claim_wait(readiness):
    by_kind = defaultdict(list)
    for row in readiness:
        by_kind[row.get("command_kind") or "unknown"].append(float(row["due_age_ms"]))
    return {kind: distribution(values) for kind, values in sorted(by_kind.items())}


def bucket_table(spans, readiness, origin_ns, bucket_seconds=DEFAULT_BUCKET_SECONDS):
    """Per bucket: arrivals (due) and claims (observed) by kind, phase p50s."""
    width_ns = int(bucket_seconds) * 1_000_000_000

    def bucket_of(ns):
        return int((ns - origin_ns) // width_ns) * int(bucket_seconds)

    arrivals = defaultdict(lambda: defaultdict(int))
    claims = defaultdict(lambda: defaultdict(int))
    for row in readiness:
        kind = row.get("command_kind") or "unknown"
        claimed_ns = row["eligible_observed_ns"]
        due_ns = claimed_ns - int(round(float(row["due_age_ms"]) * NS_PER_MS))
        arrivals[bucket_of(due_ns)][kind] += 1
        claims[bucket_of(claimed_ns)][kind] += 1

    durations = {phase: defaultdict(list) for phase in BUCKET_PHASES}
    observer = defaultdict(list)
    for span in spans:
        phase = span.get("phase")
        if phase == "settlement_commit" and span.get("command_kind") is None:
            # completion settlements carry no command; the table tracks command work
            continue
        if phase in durations:
            durations[phase][bucket_of(span["started_ns"])].append(
                _ms(span["ended_ns"] - span["started_ns"])
            )
        elif phase == "observer_wait":
            observer[bucket_of(span["started_ns"])].append(
                _ms(span["ended_ns"] - span["started_ns"])
            )

    keys = set(arrivals) | set(claims) | set(observer)
    for series in durations.values():
        keys |= set(series)
    rows = []
    for start in sorted(keys):
        row = {
            "start_s": start,
            "arrivals": {
                "total": sum(arrivals[start].values()),
                "session": arrivals[start].get("session", 0),
                "end": arrivals[start].get("end", 0),
            },
            "claims": {
                "total": sum(claims[start].values()),
                "session": claims[start].get("session", 0),
                "end": claims[start].get("end", 0),
            },
        }
        for phase in BUCKET_PHASES:
            samples = durations[phase].get(start, [])
            row[phase] = {
                "count": len(samples),
                "p50_ms": _round(percentile(samples, 0.5)),
            }
        samples = observer.get(start, [])
        row["observer_wait"] = {
            "count": len(samples),
            "p50_ms": _round(percentile(samples, 0.5)),
            "p95_ms": _round(percentile(samples, 0.95)),
        }
        rows.append(row)
    return {"bucket_seconds": int(bucket_seconds), "rows": rows}


def _round(value):
    return None if value is None else round(value, 3)


def analyze(target, buckets=False, bucket_seconds=DEFAULT_BUCKET_SECONDS):
    path = resolve_input(target)
    rows, malformed = read_rows(path)
    spans = closed_spans(rows)
    readiness = readiness_rows(rows)
    link = CallLink(spans)
    ends = end_hops(spans, link)
    sessions = session_hops(spans, readiness)
    origin_ns = min(s["started_ns"] for s in spans) if spans else None

    report = {
        "source": str(path),
        "rows": len(rows),
        "malformed_lines": malformed,
        "closed_spans": len(spans),
        "readiness_rows": len(readiness),
        "origin_ns": origin_ns,
        "ambiguous_calls": link.ambiguous_calls,
        "end": {
            "count": len(ends),
            "hops": {name: distribution(r[name] for r in ends) for name, _ in END_HOPS},
        },
        "session": {
            "count": len(sessions),
            "hops": {name: distribution(r[name] for r in sessions) for name, _ in SESSION_HOPS},
        },
        "readiness_claim_wait": readiness_claim_wait(readiness),
    }
    if buckets:
        report["buckets"] = (
            bucket_table(spans, readiness, origin_ns, bucket_seconds)
            if origin_ns is not None
            else {"bucket_seconds": int(bucket_seconds), "rows": []}
        )
    return report


def _cell(value, width=8):
    if value is None:
        return "-".rjust(width)
    if isinstance(value, float):
        return f"{value:.0f}".rjust(width)
    return str(value).rjust(width)


def _hop_lines(title, count, hops, labels):
    lines = [f"{title} (n={count})"]
    lines.append(f"  {'hop':62s}{'count':>7}{'p50_ms':>9}{'p95_ms':>9}{'max_ms':>9}")
    for name, label in labels:
        stats = hops[name]
        lines.append(
            f"  {label:62s}{_cell(stats['count'], 7)}{_cell(stats['p50_ms'], 9)}"
            f"{_cell(stats['p95_ms'], 9)}{_cell(stats['max_ms'], 9)}"
        )
    return lines


def render(report):
    lines = [
        f"source: {report['source']}",
        f"rows={report['rows']} closed_spans={report['closed_spans']} "
        f"readiness_rows={report['readiness_rows']} malformed_lines={report['malformed_lines']}",
    ]
    if report["ambiguous_calls"]:
        lines.append(
            "calls with more than one observer_wait run: "
            + ", ".join(str(c) for c in report["ambiguous_calls"])
        )
    lines.append("")
    lines += _hop_lines("end requests", report["end"]["count"], report["end"]["hops"], END_HOPS)
    lines.append("")
    lines += _hop_lines(
        "session commands", report["session"]["count"], report["session"]["hops"], SESSION_HOPS
    )
    lines.append("")
    lines.append("readiness claim wait (due_age_ms by command_kind)")
    lines.append(f"  {'kind':12s}{'count':>7}{'p50_ms':>9}{'p95_ms':>9}{'max_ms':>9}")
    for kind, stats in report["readiness_claim_wait"].items():
        lines.append(
            f"  {kind:12s}{_cell(stats['count'], 7)}{_cell(stats['p50_ms'], 9)}"
            f"{_cell(stats['p95_ms'], 9)}{_cell(stats['max_ms'], 9)}"
        )
    if "buckets" in report:
        width = report["buckets"]["bucket_seconds"]
        lines.append("")
        lines.append(
            f"{width}s buckets from the first closed span: arrivals=readiness due time, "
            "claims=eligible observed time, p50 by span start"
        )
        lines.append(
            f"  {'t_s':>6} {'arrivals(sess/end)':>20} {'claims':>7} | "
            f"{'claim_p50':>9} {'http_p50':>9} {'settle_p50':>10} | "
            f"{'obs_p50':>8} {'obs_p95':>8}"
        )
        for row in report["buckets"]["rows"]:
            arrivals = row["arrivals"]
            lines.append(
                f"  {row['start_s']:>6} "
                f"{arrivals['total']:>7}({arrivals['session']:>5}/{arrivals['end']:>5}) "
                f"{row['claims']['total']:>7} | "
                f"{_cell(row['dispatch_claim']['p50_ms'], 9)} "
                f"{_cell(row['http_send']['p50_ms'], 9)} "
                f"{_cell(row['settlement_commit']['p50_ms'], 10)} | "
                f"{_cell(row['observer_wait']['p50_ms'], 8)} "
                f"{_cell(row['observer_wait']['p95_ms'], 8)}"
            )
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument(
        "target", help=f"run directory containing {COMMAND_STAGES_FILENAME}, or the file itself"
    )
    parser.add_argument(
        "--buckets",
        action="store_true",
        help="add the per-bucket arrival/claim/p50 table used to locate load waves",
    )
    parser.add_argument(
        "--bucket-seconds",
        type=int,
        default=DEFAULT_BUCKET_SECONDS,
        help=f"bucket width for --buckets (default {DEFAULT_BUCKET_SECONDS})",
    )
    parser.add_argument("--json", action="store_true", help="print the machine-readable report")
    args = parser.parse_args(argv)
    if args.bucket_seconds <= 0:
        parser.error("--bucket-seconds must be positive")
    try:
        report = analyze(args.target, buckets=args.buckets, bucket_seconds=args.bucket_seconds)
    except FileNotFoundError as exc:
        parser.exit(2, f"{exc}\n")
    if args.json:
        print(json.dumps(report, indent=2, sort_keys=True))
    else:
        print(render(report))
    return 0


if __name__ == "__main__":
    sys.exit(main())
