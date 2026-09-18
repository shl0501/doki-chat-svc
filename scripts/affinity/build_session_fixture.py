#!/usr/bin/env python3
"""실제 세션 5개의 assessor 이유 코드를 공략도 궤적 픽스처로 굳힌다.

입력은 assessor contextMode 비교 러너가 남긴 원시 결과
(outputs/assessor-context-mode-compare-20260914/results-flash-3-6-minimal*.jsonl)이고,
그중 scene 모드 행만 쓴다. character 모드는 같은 턴을 페르소나까지 넣고 평가한 별도
관측이라 섞으면 한 세션 안에서 어휘 세대가 달라진다(설계 §10.1).

출력은 tests/fixtures/affinity/sessions-2026-09-15.json 하나이고 결정론적이다. 세션 키와
턴은 정렬 순서로 고정하고, 턴마다 이유 코드도 중복을 없앤 뒤 정렬한다. 부정 코드
(AWKWARD_OVERSTEP 등)도 원본 그대로 남긴다 — 궤적이 깎이는 지점이 픽스처의 목적이다.

사용:
    uv run python scripts/affinity/build_session_fixture.py           # 픽스처 재생성
    uv run python scripts/affinity/build_session_fixture.py --check   # 재생성 결과와 비교만
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
RAW_DIR = ROOT / "outputs" / "assessor-context-mode-compare-20260914"
RAW_FILES = (
    RAW_DIR / "results-flash-3-6-minimal.jsonl",
    RAW_DIR / "results-flash-3-6-minimal-rest.jsonl",
)
FIXTURE_PATH = ROOT / "tests" / "fixtures" / "affinity" / "sessions-2026-09-15.json"

SCENE_MODE = "scene"
EXPECTED_SESSIONS = (
    "han-somin-ch1",
    "lee-haeun-ch1",
    "lee-seoyeon-ch1",
    "park-sera-ch1",
    "seo-jian-ch1",
)
EXPECTED_TURNS = tuple(range(1, 11))


class RawDataError(RuntimeError):
    """원시 데이터가 5세션 × 10턴을 채우지 못했다."""


def read_scene_rows() -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for path in RAW_FILES:
        if not path.exists():
            raise RawDataError(f"원시 결과 파일이 없다: {path}")
        for line_no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError as error:
                raise RawDataError(f"{path.name}:{line_no} JSON 파싱 실패: {error}") from error
            if row.get("mode") == SCENE_MODE:
                rows.append(row)
    return rows


def session_key(pair_id: str) -> str:
    """pairId \"lee-seoyeon-ch1-t4\" → 세션 키 \"lee-seoyeon-ch1\"."""
    head, _, tail = pair_id.rpartition("-t")
    if not head or not tail.isdigit():
        raise RawDataError(f"pairId 형식을 알 수 없다: {pair_id!r}")
    return head


def group_turns(rows: list[dict[str, Any]]) -> dict[str, dict[int, list[str]]]:
    grouped: dict[str, dict[int, list[str]]] = defaultdict(dict)
    problems: list[str] = []
    for row in rows:
        key = session_key(row["pairId"])
        turn_no = int(row["turn"])
        if turn_no in grouped[key]:
            problems.append(f"{key} t{turn_no}: scene 행이 두 번 있다")
            continue
        if not row.get("ok", False):
            problems.append(f"{key} t{turn_no}: ok=false ({row.get('error')!r})")
            continue
        grouped[key][turn_no] = sorted(set(row.get("codes") or []))
    if problems:
        raise RawDataError("사용할 수 없는 행: " + "; ".join(problems))
    return grouped


def build_fixture(grouped: dict[str, dict[int, list[str]]]) -> dict[str, Any]:
    missing: list[str] = []
    for key in EXPECTED_SESSIONS:
        turns = grouped.get(key, {})
        missing += [f"{key} t{turn_no}" for turn_no in EXPECTED_TURNS if turn_no not in turns]
    unexpected = sorted(set(grouped) - set(EXPECTED_SESSIONS))
    if missing or unexpected:
        raise RawDataError(
            "세션/턴이 맞지 않는다 — "
            f"빠진 턴: {missing or '없음'}, 모르는 세션: {unexpected or '없음'}"
        )
    return {
        key: {
            "turns": [
                {"turnNo": turn_no, "reasonCodes": grouped[key][turn_no]}
                for turn_no in EXPECTED_TURNS
            ]
        }
        for key in sorted(EXPECTED_SESSIONS)
    }


def render(fixture: dict[str, Any]) -> str:
    # 세션 키는 build_fixture가 정렬해 넣고 턴 키는 turnNo·reasonCodes 순으로 넣으므로
    # sort_keys 없이도 결정론적이고, 읽는 사람에게는 턴 번호가 먼저 보인다.
    return json.dumps(fixture, ensure_ascii=False, indent=2) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--check",
        action="store_true",
        help="파일을 쓰지 않고 현재 픽스처가 재생성 결과와 같은지만 본다",
    )
    args = parser.parse_args()

    try:
        fixture = build_fixture(group_turns(read_scene_rows()))
    except RawDataError as error:
        print(f"원시 데이터 오류: {error}", file=sys.stderr)
        return 2

    rendered = render(fixture)
    if args.check:
        if not FIXTURE_PATH.exists():
            print(f"픽스처가 없다: {FIXTURE_PATH}", file=sys.stderr)
            return 1
        if FIXTURE_PATH.read_text(encoding="utf-8") != rendered:
            print(f"픽스처가 재생성 결과와 다르다: {FIXTURE_PATH}", file=sys.stderr)
            return 1
        print(f"픽스처가 재생성 결과와 같다: {FIXTURE_PATH.relative_to(ROOT)}")
        return 0

    FIXTURE_PATH.parent.mkdir(parents=True, exist_ok=True)
    FIXTURE_PATH.write_text(rendered, encoding="utf-8")
    turn_count = sum(len(session["turns"]) for session in fixture.values())
    print(f"{FIXTURE_PATH.relative_to(ROOT)} — {len(fixture)}세션 {turn_count}턴")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
