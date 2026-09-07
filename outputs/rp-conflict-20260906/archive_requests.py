"""Losslessly compress large experiment inputs while retaining verifiable hashes."""

from __future__ import annotations

import hashlib
import json
import lzma
from pathlib import Path

ROOT = Path(__file__).resolve().parent
MANIFEST = ROOT / "compressed-artifacts.json"
rows = json.loads(MANIFEST.read_text()) if MANIFEST.exists() else []
for path in sorted([*ROOT.rglob("*.jsonl"), *ROOT.glob("*.log")]):
    if path.name not in {
        "requests.jsonl",
        "request-templates.jsonl",
        "focused-tests.log",
        "gate-all.log",
        "voice-template-red.log",
        "local-image-build.log",
        "local-publish.log",
    }:
        continue
    raw = path.read_bytes()
    packed = lzma.compress(raw, preset=6)
    assert lzma.decompress(packed) == raw
    target = path.with_suffix(path.suffix + ".xz")
    target.write_bytes(packed)
    rows.append(
        {
            "path": str(target.relative_to(ROOT)),
            "originalBytes": len(raw),
            "compressedBytes": len(packed),
            "originalSha256": hashlib.sha256(raw).hexdigest(),
            "compressedSha256": hashlib.sha256(packed).hexdigest(),
        }
    )
    path.unlink()
MANIFEST.write_text(json.dumps(rows, indent=2) + "\n")
print(f"Verified archives: {len(rows)}")
