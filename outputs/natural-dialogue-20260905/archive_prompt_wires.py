"""Preserve exact experiment prompt wires as deterministic, verified lzma files."""

from __future__ import annotations

import hashlib
import json
import lzma
from pathlib import Path

root = Path(__file__).resolve().parent
records = []
for path in sorted(root.rglob("*.jsonl")):
    if not (
        path.name in {"requests.jsonl", "request-templates.jsonl"}
        or path.name.endswith("-requests.jsonl")
    ):
        continue
    raw = path.read_bytes()
    compressed = lzma.compress(raw, preset=6)
    assert lzma.decompress(compressed) == raw
    target = path.with_suffix(path.suffix + ".xz")
    target.write_bytes(compressed)
    records.append(
        {
            "rawPath": str(path.relative_to(root)),
            "xzPath": str(target.relative_to(root)),
            "sha256": hashlib.sha256(raw).hexdigest(),
            "xzSha256": hashlib.sha256(compressed).hexdigest(),
            "bytes": len(raw),
            "xzBytes": len(compressed),
        }
    )
(root / "prompt-wire-archive-manifest.json").write_text(
    json.dumps({"schemaVersion": "prompt-wire-archive-v1", "files": records}, indent=2) + "\n"
)
print(
    json.dumps(
        {
            "files": len(records),
            "rawBytes": sum(r["bytes"] for r in records),
            "xzBytes": sum(r["xzBytes"] for r in records),
        }
    )
)
