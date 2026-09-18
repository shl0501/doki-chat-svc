"""기준선 JSON에서 Task 0·Task 3의 비교 숫자를 낸다.

이유 코드 일치율, 최종 점수 분포, 축 delta와 공략도 turnTotal의 관계를 낸다. 축이 사라진
뒤에는 axisImpacts가 비므로 3장 수치는 0으로 떨어지고, 1·2장은 그대로 비교된다.

사용:
    uv run python scripts/affinity/axes_retirement_summary.py <baseline.json>
"""

from __future__ import annotations

import json
import sys
from collections import Counter, defaultdict
from collections.abc import Sequence
from pathlib import Path
from typing import Any


def jaccard(left: Sequence[str], right: Sequence[str]) -> float:
    a, b = set(left), set(right)
    if not a and not b:
        return 1.0
    return len(a & b) / len(a | b)


def corr(xs: Sequence[float], ys: Sequence[float]) -> float:
    n = len(xs)
    mx = sum(xs) / n
    my = sum(ys) / n
    num = sum((a - mx) * (b - my) for a, b in zip(xs, ys, strict=True))
    dx = sum((a - mx) ** 2 for a in xs) ** 0.5
    dy = sum((b - my) ** 2 for b in ys) ** 0.5
    return num / (dx * dy) if dx and dy else float("nan")


def main() -> int:
    data = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    runs = [run for run in data["runs"] if run.get("turns")]
    by_char: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for run in runs:
        by_char[run["character"]].append(run)

    out: list[str] = []
    w = out.append

    w("## 실행 개요\n")
    w("| 대본 | 실행 | runId | 턴 수 | 최종 점수 | 목표 50 |")
    w("|---|---|---|---|---|---|")
    total_turns = 0
    for slug in sorted(by_char):
        for run in sorted(by_char[slug], key=lambda x: x["attempt"]):
            count = len(run["turns"])
            total_turns += count
            score = (run["final"]["affinity"] or {}).get("score")
            verdict = "통과" if (score or 0) >= 50 else "미달"
            w(f"| {slug} | a{run['attempt']} | {run['runId']} | {count} | {score} | {verdict} |")
    w(f"\n총 실행 {len(runs)}회, 총 턴 {total_turns}턴.\n")

    w("## 1. 같은 턴에서 이유 코드가 얼마나 같았나\n")
    w("| 대본 | 3회 모두 같음 | 2회만 같음 | 모두 다름 | 완전일치율 | 과반일치율 | Jaccard 평균 |")
    w("|---|---|---|---|---|---|---|")
    all_same = majority = none_same = 0
    all_j: list[float] = []
    detail: list[tuple[str, int, list[list[str]]]] = []
    for slug in sorted(by_char):
        attempts = sorted(by_char[slug], key=lambda x: x["attempt"])
        turn_count = min(len(run["turns"]) for run in attempts)
        same = maj = diff = 0
        js: list[float] = []
        for index in range(turn_count):
            sets = [frozenset(run["turns"][index]["turnReasonCodes"]) for run in attempts]
            top = Counter(sets).most_common(1)[0][1]
            if top == len(attempts):
                same += 1
            elif top >= 2:
                maj += 1
            else:
                diff += 1
            js.extend(
                jaccard(sets[x], sets[y]) for x in range(len(sets)) for y in range(x + 1, len(sets))
            )
            detail.append((slug, index + 1, [sorted(item) for item in sets]))
        all_same += same
        majority += maj
        none_same += diff
        all_j.extend(js)
        total = same + maj + diff
        w(
            f"| {slug} | {same} | {maj} | {diff} | {same / total:.0%} | "
            f"{(same + maj) / total:.0%} | {sum(js) / len(js):.2f} |"
        )
    total = all_same + majority + none_same
    w(
        f"| **전체** | {all_same} | {majority} | {none_same} | "
        f"**{all_same / total:.0%}** | **{(all_same + majority) / total:.0%}** | "
        f"**{sum(all_j) / len(all_j):.2f}** |"
    )

    w("\n## 2. 최종 공략도 점수 분포\n")
    w("| 대본 | a1 | a2 | a3 | 최소~최대 | 폭 | 평균 | 50 통과 |")
    w("|---|---|---|---|---|---|---|---|")
    spreads: list[int] = []
    scores: list[int] = []
    for slug in sorted(by_char):
        attempts = sorted(by_char[slug], key=lambda x: x["attempt"])
        got = [(run["final"]["affinity"] or {}).get("score") or 0 for run in attempts]
        scores.extend(got)
        spreads.append(max(got) - min(got))
        passed = sum(1 for score in got if score >= 50)
        cells = " | ".join(str(score) for score in got)
        w(
            f"| {slug} | {cells} | {min(got)}~{max(got)} | {max(got) - min(got)} | "
            f"{sum(got) / len(got):.1f} | {passed}/{len(got)} |"
        )
    median_spread = sorted(spreads)[len(spreads) // 2]
    w(
        f"\n실행 간 점수 폭: 중앙값 {median_spread}점, 최대 {max(spreads)}점. "
        f"전체 {len(scores)}회 중 목표 50 통과 {sum(1 for s in scores if s >= 50)}회.\n"
    )

    w("## 3. 축 delta와 공략도 turnTotal의 관계\n")
    rows: list[dict[str, Any]] = []
    for run in runs:
        for turn in run["turns"]:
            last = turn["affinity"]["lastTurn"] or {}
            rows.append(
                {
                    "character": run["character"],
                    "attempt": run["attempt"],
                    "turnNo": turn["turnNo"],
                    "axisAbs": sum(abs(i["delta"]) for i in turn["axisImpacts"]),
                    "axisSigned": sum(i["delta"] for i in turn["axisImpacts"]),
                    "turnTotal": last.get("turnTotal") or 0,
                    "nImpacts": len(turn["axisImpacts"]),
                    "nCodes": len(turn["turnReasonCodes"]),
                    "codes": turn["turnReasonCodes"],
                    "penalty": last.get("penalty") or 0,
                    "gains": last.get("gains") or [],
                }
            )

    if not any(x["nImpacts"] for x in rows):
        # 축이 은퇴한 배치에서는 impact 행이 비는 것이 정상이다. 대신 이유 코드가 그 턴의
        # gains·penalty로 정확히 옮겨졌는지를 본다. 부정 코드는 gains가 아니라 penalty로
        # 가야 하므로 두 경로를 나눠서 센다.
        w("이 배치는 축이 은퇴해 impact 행이 없다. 대신 이유 코드와 gains·penalty의 정합을 본다.\n")
        negative = {
            "DISMISSIVE",
            "DISENGAGED_RESPONSE",
            "RUSHED",
            "INAPPROPRIATE",
            "SELF_CENTERED",
            "HOSTILE",
            "INATTENTIVE",
        }
        bad: list[tuple[dict[str, Any], list[str], list[str]]] = []
        for x in rows:
            codes = set(x["codes"])
            gains = {name for name, _gain in x["gains"]}
            want_gains = codes - negative
            want_penalty = codes & negative
            if gains != want_gains or (x["penalty"] > 0) != bool(want_penalty):
                bad.append((x, sorted(gains), sorted(want_gains)))
        w(f"- 이유 코드와 gains·penalty가 어긋난 턴 {len(bad)}턴 / {len(rows)}턴.")
        w(f"- 차감이 난 턴 {sum(1 for x in rows if x['penalty'] > 0)}턴.")
        empty = sum(1 for x in rows if not x["codes"])
        w(f"- 이유 코드가 빈 턴 {empty}턴.")
        if bad:
            w("\n### 어긋난 턴\n")
            w("| 대본 | 실행 | 턴 | 이유 코드 | gains | 기대 gains |")
            w("|---|---|---|---|---|---|")
            for x, got, want in bad:
                codes = ", ".join(x["codes"]) or "없음"
                w(
                    f"| {x['character']} | a{x['attempt']} | {x['turnNo']} | {codes} | "
                    f"{', '.join(got) or '없음'} | {', '.join(want) or '없음'} |"
                )
        w("\n### 턴별 이유 코드 3회 비교\n")
        w("| 대본 | 턴 | a1 | a2 | a3 |")
        w("|---|---|---|---|---|")
        for slug, turn_no, sets in detail:
            cells = " | ".join(", ".join(item) or "—" for item in sets)
            w(f"| {slug} | {turn_no} | {cells} |")
        print("\n".join(out))
        return 0

    both_zero = sum(1 for x in rows if x["axisAbs"] == 0 and x["turnTotal"] == 0)
    both_move = sum(1 for x in rows if x["axisAbs"] > 0 and x["turnTotal"] > 0)
    axis_only = [x for x in rows if x["axisAbs"] > 0 and x["turnTotal"] == 0]
    aff_only = [x for x in rows if x["axisAbs"] == 0 and x["turnTotal"] > 0]
    agree = (both_zero + both_move) / len(rows)
    w(
        f"- 전체 {len(rows)}턴 중 둘 다 0인 턴 {both_zero}턴, 둘 다 움직인 턴 {both_move}턴 "
        f"→ 같은 방향으로 움직인 턴이 {agree:.0%}."
    )
    w(
        f"- 축만 움직이고 공략도는 0인 턴 {len(axis_only)}턴, "
        f"공략도만 오르고 축은 그대로인 턴 {len(aff_only)}턴."
    )
    axis_vs_total = corr([x["axisAbs"] for x in rows], [x["turnTotal"] for x in rows])
    code_vs_impact = corr([x["nCodes"] for x in rows], [x["nImpacts"] for x in rows])
    w(f"- 턴별 축 delta 절대합 vs turnTotal 피어슨 상관 **{axis_vs_total:.2f}** (n={len(rows)}).")
    w(f"- 이유 코드 개수 vs 축 impact 개수 상관 {code_vs_impact:.2f}.")
    mismatch = [x for x in rows if x["nCodes"] != x["nImpacts"]]
    w(f"- 이유 코드 수와 축 impact 수가 다른 턴 {len(mismatch)}턴 / {len(rows)}턴.")
    w(f"- 차감이 난 턴 {sum(1 for x in rows if x['penalty'] > 0)}턴.")

    if axis_only or aff_only or mismatch:
        w("\n### 어긋난 턴\n")
        w("| 대본 | 실행 | 턴 | 이유 코드 | 축 delta 합 | turnTotal | 비고 |")
        w("|---|---|---|---|---|---|---|")
        seen: set[tuple[str, int, int]] = set()
        for x in axis_only + aff_only + mismatch:
            key = (x["character"], x["attempt"], x["turnNo"])
            if key in seen:
                continue
            seen.add(key)
            if x in axis_only:
                note = "축만 움직임"
            elif x in aff_only:
                note = "공략도만 움직임"
            else:
                note = "코드수 != impact수"
            codes = ", ".join(x["codes"]) or "없음"
            w(
                f"| {x['character']} | a{x['attempt']} | {x['turnNo']} | {codes} | "
                f"{x['axisSigned']} | {x['turnTotal']} | {note} |"
            )

    w("\n### 턴별 이유 코드 3회 비교\n")
    w("| 대본 | 턴 | a1 | a2 | a3 |")
    w("|---|---|---|---|---|")
    for slug, turn_no, sets in detail:
        cells = " | ".join(", ".join(item) or "—" for item in sets)
        w(f"| {slug} | {turn_no} | {cells} |")

    print("\n".join(out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
