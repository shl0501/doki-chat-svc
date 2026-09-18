"""4축 은퇴 전후의 평가기 동작을 같은 대본으로 재어 비교 가능하게 만든다.

축(familiarity·trust·comfort·attraction)을 걷어내면 이유 코드 분포와 공략도 점수가
달라졌는지 봐야 하는데, 평가기는 같은 대본에도 실행마다 다른 코드를 낸다. 그래서 제거
전(Task 0)과 제거 후(Task 3)가 같은 스크립트로 각각 3회씩 돌고, 그 차이를 평가기 자체의
표본 변동과 견준다. 제품 코드는 건드리지 않고 HTTP와 저장소 조회만 한다.

대본은 지어내지 않는다. outputs/character-natural-langfuse-20260914/sessions의 세션 기록에서
사용자 발화를 턴 순서대로 읽는다 — 문장이 바뀌면 이유 코드 분포가 바뀌어 비교의 기준이
흔들린다.

이유 코드는 run DTO에 없다. runtime.relationship_events의 kind='TURN' 행 payload.reasonCodes가
engine.py의 turn_reasons와 같은 집합이라 그것을 직접 읽는다. 같은 테이블의 kind='IMPACT'
행이 엔진이 실제로 적용한 축 delta다 — DTO의 relationship.deltas는 조회 때마다 0이라
(prev_axes를 저장하지 않는다) 턴별 축 변화로 쓸 수 없다.

실행마다 사용자 ID가 다른 것은 계약이다. 세션 열기는 같은 사용자의 열린 run을 이어받으므로
(application/journey.py의 resume 분기) 같은 ID로 세 번 열면 한 run에 24턴이 붙는다.
표시 이름은 사용자 ID가 아니라 상수라 대사에는 영향이 없다.

사용:
    uv run python scripts/affinity/axes_retirement_baseline.py \
        --turns 8 --attempts 3 --out outputs/axes-retirement-baseline-20260916/baseline.json
    uv run python scripts/affinity/axes_retirement_summary.py \
        outputs/axes-retirement-baseline-20260916/baseline.json

PROBE_TAG를 배치마다 바꾸면 앞 배치가 남긴 열린 run을 이어받지 않는다.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
import uuid
from pathlib import Path
from typing import Any

import httpx

ROOT = Path(__file__).resolve().parents[2]
SESSIONS = ROOT / "outputs" / "character-natural-langfuse-20260914" / "sessions"

ACTIVE_CHARACTERS = (
    ("lee-seoyeon", "c6fca6ba-406f-4ec2-a3dd-9677f7215dfe", "74d2ca6b-83b0-4cc4-94c2-5d61e0962166"),
    ("lee-haeun", "481c1c0e-d1c8-46c1-bd9c-823660c1e39a", "4a0d2292-c644-42ad-852f-97a892854fdd"),
    ("han-somin", "b505a441-2f48-4616-9c87-d6a16589d7b5", "495aea8d-fd46-474b-a1b3-62d718020e03"),
    ("park-sera", "79a8a81a-aa02-4a97-b4de-36e37bd923ae", "8912e677-4f33-47b5-9cc3-a4a5c4c2a9e9"),
    ("seo-jian", "d52fae6c-e439-4b47-beb7-8c00485be58f", "d999f04d-58ec-47d5-863f-551d92f977b2"),
)

BASE_URL = os.environ.get("PROBE_BASE_URL", "http://127.0.0.1:8011")
USER_ID = os.environ.get("PROBE_USER_ID", "axes-baseline-20260916")
TOKEN = os.environ.get("RQC_INTERNAL_AUTH_TOKEN", "local-chat-token")
TAG = os.environ.get("PROBE_TAG", "t0")


def current_head() -> str:
    """배치를 돌린 리비전을 산출물에 남긴다. 전후 비교에서 어느 코드였는지가 기준이다."""
    try:
        out = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=True,
        )
        return out.stdout.strip()
    except Exception:  # noqa: BLE001
        return "unknown"


def load_turn_texts(slug: str, count: int) -> list[str]:
    record = json.loads((SESSIONS / f"{slug}--r1.json").read_text(encoding="utf-8"))
    texts: list[str] = []
    for turn in sorted(record.get("turns", []), key=lambda i: i.get("turn", 0)):
        t = (turn.get("user") or "").strip()
        if t:
            texts.append(t)
        if len(texts) >= count:
            break
    return texts


class Client:
    def __init__(self, user_id: str = USER_ID) -> None:
        self.user_id = user_id
        self.c = httpx.Client(
            base_url=BASE_URL,
            headers={"X-User-Id": user_id, "X-RQC-Internal-Token": TOKEN},
            timeout=httpx.Timeout(180.0, read=180.0),
        )

    def open_session(self, character_uid: str, chapter_uid: str) -> dict[str, Any]:
        r = self.c.post(
            f"/v1/me/characters/{character_uid}/chapters/{chapter_uid}/session",
            json={},
            headers={"Idempotency-Key": f"axes-baseline-{uuid.uuid4()}"},
        )
        r.raise_for_status()
        return r.json()

    def drain_opening(self, run_id: str) -> None:
        with self.c.stream(
            "POST",
            f"/v1/runs/{run_id}/opening:stream",
            json={"clientMessageId": f"open-{uuid.uuid4()}"},
        ) as r:
            r.raise_for_status()
            for _ in r.iter_lines():
                pass

    def post_turn(self, run_id: str, text: str, cmid: str) -> None:
        with self.c.stream(
            "POST",
            f"/v1/runs/{run_id}/messages:stream",
            json={"userMessage": text, "clientMessageId": cmid},
        ) as r:
            r.raise_for_status()
            for _ in r.iter_lines():
                pass

    def get_run(self, run_id: str) -> dict[str, Any]:
        r = self.c.get(f"/v1/runs/{run_id}")
        r.raise_for_status()
        return r.json()


def wait_assessed(
    client: Client, run_id: str, turn_no: int, timeout: float = 90.0
) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    dto = client.get_run(run_id)
    while time.monotonic() < deadline:
        dto = client.get_run(run_id)
        debug = dto.get("debug") or {}
        through = debug.get("assessedThroughTurn")
        last = (dto.get("affinity") or {}).get("lastTurn") or {}
        if (through is not None and through >= turn_no) or last.get("turnNo") == turn_no:
            return dto
        if (dto.get("evaluation") or {}).get("phase") not in (None, "IN_PROGRESS"):
            return dto
        time.sleep(0.4)
    return dto


def reason_codes_for(run_id: str) -> dict[int, dict[str, Any]]:
    import psycopg

    # 원장을 읽는 DB는 배치마다 다르다. 기본값은 기준선(Task 0)을 뜬 DB이고,
    # 격리된 DB로 재는 배치는 PROBE_DB_URL로 그 DB를 넘긴다.
    dsn = os.environ.get(
        "PROBE_DB_URL", "postgresql://dokilabs:dokilabs-local@127.0.0.1:54329/chat_svc"
    )
    out: dict[int, dict[str, Any]] = {}
    with psycopg.connect(dsn) as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT turn_no, seq, kind, axis, delta, reason, payload "
            "FROM runtime.relationship_events WHERE run_id = %s ORDER BY turn_no, seq",
            (run_id,),
        )
        for turn_no, _seq, kind, axis, delta, reason, payload in cur.fetchall():
            row = out.setdefault(turn_no, {"turnReasonCodes": [], "impacts": [], "envelope": None})
            if kind == "TURN":
                row["turnReasonCodes"] = sorted((payload or {}).get("reasonCodes", []))
                row["envelope"] = {
                    "meaningful": (payload or {}).get("meaningful"),
                    "positive": (payload or {}).get("positive"),
                    "ruleSetVersion": (payload or {}).get("ruleSetVersion"),
                }
            elif kind == "IMPACT":
                row["impacts"].append(
                    {
                        "axis": axis,
                        "delta": delta,
                        "reason": reason,
                        "noveltyBasisPoints": (payload or {}).get("noveltyBasisPoints"),
                    }
                )
            else:
                row.setdefault("other", []).append({"kind": kind, "reason": reason, "axis": axis})
    return out


def run_once(
    slug: str, character_uid: str, chapter_uid: str, attempt: int, turns: int
) -> dict[str, Any]:
    # 실행마다 새 사용자 ID를 쓴다. 세션 열기는 같은 사용자의 열린 run을 이어받으므로
    # (journey._create_session의 resume 분기) 같은 ID로는 3회가 한 run에 붙는다.
    # 표시 이름은 사용자 ID가 아니라 DEFAULT_USER_PROFILE_DISPLAY_NAME 상수라 대본에 영향이 없다.
    user_id = f"{USER_ID}-{TAG}-{slug}-a{attempt}"
    client = Client(user_id)
    texts = load_turn_texts(slug, turns)
    session = client.open_session(character_uid, chapter_uid)
    run_id = str(session["runId"])
    if not session.get("messages"):
        client.drain_opening(run_id)
    print(f"[{slug} a{attempt}] run={run_id} scripted={len(texts)}", flush=True)

    records: list[dict[str, Any]] = []
    for index, text in enumerate(texts, start=1):
        started = time.monotonic()
        error = None
        retries = 0
        # 생성이 PROVIDER_UNAVAILABLE로 실패하면 그 턴은 만들어지지 않는다. 그대로 다음
        # 대사로 넘어가면 턴 번호가 한 칸씩 밀려 실행 전체가 비교 불가가 되므로,
        # 턴이 실제로 늘었는지 확인하고 같은 대사를 다시 보낸다.
        for send in range(1, 4):
            suffix = "" if send == 1 else f"-r{send}"
            try:
                client.post_turn(run_id, text, f"axes-baseline-{run_id}-{index}{suffix}")
            except Exception as exc:  # noqa: BLE001
                error = repr(exc)
            used = (client.get_run(run_id).get("turn") or {}).get("used")
            if used is not None and used >= index:
                break
            retries += 1
            print(f"  t{index} 생성 실패, 재전송 {retries}회", flush=True)
            time.sleep(3.0)
        dto = wait_assessed(client, run_id, index)
        affinity = dto.get("affinity") or {}
        relationship = dto.get("relationship") or {}
        records.append(
            {
                "turnNo": index,
                "userMessage": text,
                "elapsedSeconds": round(time.monotonic() - started, 2),
                "postError": error,
                "resends": retries,
                "aligned": ((dto.get("affinity") or {}).get("lastTurn") or {}).get("turnNo")
                == index,
                "affinity": {
                    "score": affinity.get("score"),
                    "target": affinity.get("target"),
                    "rulesVersion": affinity.get("rulesVersion"),
                    "categoryTotals": affinity.get("categoryTotals"),
                    "lastTurn": affinity.get("lastTurn"),
                },
                "relationship": {
                    "stage": relationship.get("stage"),
                    "axes": relationship.get("axes"),
                    "deltas": relationship.get("deltas"),
                    "blockers": relationship.get("blockers"),
                },
                "debug": dto.get("debug"),
                "evaluationPhase": (dto.get("evaluation") or {}).get("phase"),
            }
        )
        last = affinity.get("lastTurn") or {}
        print(
            f"  t{index} score={affinity.get('score')} turnTotal={last.get('turnTotal')} "
            f"top={last.get('topCategory')} axes={relationship.get('axes')}",
            flush=True,
        )

    final = client.get_run(run_id)
    ledger = reason_codes_for(run_id)
    for rec in records:
        info = ledger.get(rec["turnNo"], {})
        rec["turnReasonCodes"] = info.get("turnReasonCodes", [])
        rec["axisImpacts"] = info.get("impacts", [])
        rec["evidenceEnvelope"] = info.get("envelope")
    settlement = final.get("settlement")
    return {
        "character": slug,
        "attempt": attempt,
        "runId": run_id,
        "userId": user_id,
        "scriptedTurns": len(texts),
        "turns": records,
        "final": {
            "affinity": final.get("affinity"),
            "relationship": final.get("relationship"),
            "evaluation": final.get("evaluation"),
            "settlement": settlement,
        },
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--turns", type=int, default=8)
    ap.add_argument("--attempts", type=int, default=3)
    ap.add_argument("--characters", default="")
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    wanted = [s.strip() for s in args.characters.split(",") if s.strip()]
    chars = [c for c in ACTIVE_CHARACTERS if not wanted or c[0] in wanted]

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    runs: list[dict[str, Any]] = []
    for slug, cuid, chuid in chars:
        for attempt in range(1, args.attempts + 1):
            try:
                runs.append(run_once(slug, cuid, chuid, attempt, args.turns))
            except Exception as exc:  # noqa: BLE001
                print(f"[{slug} a{attempt}] FAILED {exc!r}", flush=True)
                runs.append(
                    {"character": slug, "attempt": attempt, "error": repr(exc), "turns": []}
                )
            out_path.write_text(
                json.dumps(
                    {
                        "capturedAt": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                        "head": current_head(),
                        "runs": runs,
                    },
                    ensure_ascii=False,
                    indent=2,
                ),
                encoding="utf-8",
            )
    print(f"wrote {out_path}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
