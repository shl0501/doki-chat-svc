"""Immutable, bounded wire facts; never contain dialogue or request bodies."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import datetime, timedelta

MAX_EVENT_BYTES = 16 * 1024
COMMON = {
    "eventId",
    "eventKind",
    "schemaVersion",
    "ownerId",
    "runId",
    "characterUid",
    "chapterUid",
    "stateVersion",
    "committedAt",
}
GENERATION = {
    "jobId",
    "attempt",
    "turnNo",
    "terminalEventId",
    "outcome",
    "canonicalResultRef",
    "segmentCount",
}
FAILURE = {"errorCode", "retryable", "committedTurnNo"}
ASSESSMENT = {"jobId", "attempt", "turnNo", "affinity"}
STATE = {
    "admissionClosed",
    "status",
    "turnLimit",
    "usedTurns",
    "assessedThroughTurn",
    "cutoffTurn",
    "contentRef",
}


def canonical_json(payload: dict) -> str:
    return json.dumps(
        payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    )


def _integer(value, name):
    if type(value) is not int or not 0 <= value <= 9_223_372_036_854_775_807:
        raise ValueError(f"{name} must be a nonnegative integer")


def _identifier(value, name):
    if not isinstance(value, str) or not 1 <= len(value) <= 128:
        raise ValueError(f"{name} must be a bounded identifier")


@dataclass(frozen=True, slots=True)
class RunEventV1:
    _wire_json: str

    @classmethod
    def create(cls, payload: dict) -> RunEventV1:
        data = json.loads(canonical_json(payload))
        supplied_digest = data.pop("digest", None)
        kind = data.get("eventKind")
        fields = {
            "GENERATION_TERMINAL": GENERATION,
            "RUN_STATE": STATE,
            "ASSESSMENT_READY": ASSESSMENT,
        }
        if kind not in fields:
            raise ValueError("unknown or missing run event fields")
        required = COMMON | fields[kind]
        if kind == "GENERATION_TERMINAL" and data.get("outcome") == "FAILED":
            required |= FAILURE
        if set(data) != required:
            raise ValueError("unknown or missing run event fields")
        if type(data["schemaVersion"]) is not int or data["schemaVersion"] != 1:
            raise ValueError("unsupported schema version")
        for name in ("eventId", "ownerId", "runId", "characterUid", "chapterUid"):
            _identifier(data[name], name)
        _integer(data["stateVersion"], "stateVersion")
        try:
            instant = datetime.fromisoformat(data["committedAt"].replace("Z", "+00:00"))
            if instant.utcoffset() != timedelta(0):
                raise ValueError("timestamp must be UTC")
        except (TypeError, AttributeError) as error:
            raise ValueError("invalid committedAt") from error
        if kind == "GENERATION_TERMINAL":
            for name in ("attempt", "turnNo", "segmentCount"):
                _integer(data[name], name)
            for name in ("jobId", "terminalEventId"):
                _identifier(data[name], name)
            if data["outcome"] not in {"READY", "FAILED"}:
                raise ValueError("invalid generation outcome")
            reference = data["canonicalResultRef"]
            committed = data.get("committedTurnNo")
            if data["outcome"] == "FAILED":
                _identifier(data["errorCode"], "errorCode")
                if type(data["retryable"]) is not bool:
                    raise ValueError("retryable must be boolean")
                if committed is not None:
                    _integer(committed, "committedTurnNo")
            has_result = data["outcome"] == "READY" or committed is not None
            expected = {
                k: data[k] for k in ("ownerId", "runId", "jobId", "attempt", "terminalEventId")
            }
            if reference != (expected if has_result else None):
                raise ValueError("canonical reference does not match event identity")
        elif kind == "ASSESSMENT_READY":
            _identifier(data["jobId"], "jobId")
            for name in ("attempt", "turnNo"):
                _integer(data[name], name)
            affinity = data["affinity"]
            if not isinstance(affinity, dict) or set(affinity) != {
                "score", "target", "rulesVersion", "categoryTotals", "lastTurn",
            }:
                raise ValueError("unknown or missing affinity fields")
            for name in ("score", "target"):
                _integer(affinity[name], name)
            _identifier(affinity["rulesVersion"], "rulesVersion")
            if not isinstance(affinity["categoryTotals"], dict):
                raise ValueError("categoryTotals must be an object")
            for category, total in affinity["categoryTotals"].items():
                _identifier(category, "category")
                _integer(total, "category total")
            last = affinity["lastTurn"]
            if last is not None:
                if not isinstance(last, dict):
                    raise ValueError("lastTurn must be an object or null")
                _integer(last.get("turnNo"), "lastTurn.turnNo")
                if last["turnNo"] != data["turnNo"]:
                    raise ValueError("lastTurn does not match the assessed turn")
        else:
            if type(data["admissionClosed"]) is not bool:
                raise ValueError("admissionClosed must be boolean")
            for name in ("usedTurns", "assessedThroughTurn"):
                _integer(data[name], name)
            for name in ("turnLimit", "cutoffTurn"):
                if data[name] is not None:
                    _integer(data[name], name)
            _identifier(data["status"], "status")
            _identifier(data["contentRef"], "contentRef")
        digest = hashlib.sha256(canonical_json(data).encode("utf-8")).hexdigest()
        if supplied_digest is not None and supplied_digest != digest:
            raise ValueError("run event digest mismatch")
        data["digest"] = digest
        serialized = canonical_json(data)
        if len(serialized.encode("utf-8")) > MAX_EVENT_BYTES:
            raise ValueError("run event exceeds 16KiB")
        return cls(serialized)

    def to_wire(self) -> dict:
        return json.loads(self._wire_json)
