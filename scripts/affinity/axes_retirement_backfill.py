"""이미 저장된 프로브 JSON의 원장 필드(turnReasonCodes·evidenceEnvelope·axisImpacts)를
측정 DB에서 다시 읽어 채운다.

프로브는 원장을 읽는 DSN이 옛 DB로 굳어 있어 Task 3 배치(post.json)의 이유 코드가 전부
빈 값으로 저장됐다. 재생은 12분이 걸리므로 다시 돌리지 않고, 각 run의 runId로 원장 행만
다시 읽어 JSON을 제자리에서 고친다.

사용:
    PROBE_DB_URL=postgresql://dokilabs:dokilabs-local@127.0.0.1:54329/chat_svc_axes_probe \
        .venv/bin/python scripts/affinity/axes_retirement_backfill.py <probe.json>
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from axes_retirement_baseline import reason_codes_for  # noqa: E402


def main() -> int:
    path = Path(sys.argv[1])
    data = json.loads(path.read_text(encoding="utf-8"))
    filled = missing = 0
    for run in data["runs"]:
        run_id = run.get("runId")
        if not run_id or not run.get("turns"):
            continue
        ledger = reason_codes_for(run_id)
        for rec in run["turns"]:
            info = ledger.get(rec["turnNo"], {})
            codes = info.get("turnReasonCodes", [])
            rec["turnReasonCodes"] = codes
            rec["axisImpacts"] = info.get("impacts", [])
            rec["evidenceEnvelope"] = info.get("envelope")
            if codes:
                filled += 1
            else:
                missing += 1
        print(f"{run['character']} a{run['attempt']} {run_id} -> {len(ledger)} 턴", flush=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"wrote {path} (코드 있음 {filled}턴, 빈 턴 {missing}턴)", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
