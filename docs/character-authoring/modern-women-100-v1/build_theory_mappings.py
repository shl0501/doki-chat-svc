#!/usr/bin/env python3
"""Build a non-diagnostic theory overlay from the completed portfolio.

The PersonaSpecV5 BehaviorLoop remains the source of truth.  This sidecar only
indexes four removable readings per persona in the requested presentation order:
CAPS causal structure -> process lenses -> harm domain -> concrete loop evidence.
"""

from __future__ import annotations

import argparse
import json
import os
import tempfile
from pathlib import Path
from typing import Any, Final

ROOT: Final = Path(__file__).resolve().parent
MANIFEST_PATH: Final = ROOT / "portfolio-manifest.json"
OUTPUT_PATH: Final = ROOT / "theory-mappings.json"

CAUSAL_FIELDS: Final = (
    "trigger",
    "appraisal",
    "approachImpulse",
    "defenseImpulse",
    "defaultChoice",
    "shortTermGain",
    "longTermCost",
    "flipConditions",
    "repair",
)

CATEGORY_LABELS: Final = {
    "choice_consent": "동의와 선택 대신 정하기",
    "emotion_meaning": "감정과 의미 대신 정하기",
    "time_contact": "연락과 종료권 밀어붙이기",
    "disclosure_social_role": "사적 정보·호의·역할을 밖으로 넓히기",
    "body_space_rhythm": "몸·공간·속도 밀어붙이기",
    "repair_closure": "사과·예의로 관계 결론 앞지르기",
}

CONSTRUCTS: Final = {
    "caps_if_then_signature": {
        "lensId": "CAPS",
        "label": "상황별 if–then 행동 서명",
        "definition": "특정 단서에서 평가를 거쳐 선택·보상·비용·수습으로 이어지는 조건부 행동 연쇄",
    },
    "sdt_autonomy_support_frustration": {
        "lensId": "SDT",
        "label": "자율성 지지·좌절",
        "definition": (
            "상대가 자기 행동을 자발적으로 승인하고 선택할 여지를 "
            "지지하거나 침해하는 과정"
        ),
    },
    "sdt_relatedness_support_frustration": {
        "lensId": "SDT",
        "label": "관계성 지지·좌절",
        "definition": "연결·돌봄을 유지하는 방식이 소속 압력이나 관계 보증 청구로 바뀌는 과정",
    },
    "ipc_agency_communion_posture": {
        "lensId": "IPC",
        "label": "주도성×친화성 자세",
        "definition": "상대 위·아래·나란히에서 주도성과 연결을 조직하는 관찰 가능한 대인 자세",
    },
    "mentalization_epistemic_certainty": {
        "lensId": "Mentalization",
        "label": "타인 마음에 대한 과도한 확신",
        "definition": "상대의 감정·의도·의미를 가설이 아니라 사실처럼 확정하는 해석 자세",
    },
    "ier_other_emotion_regulation": {
        "lensId": "IER",
        "label": "타인의 정서 조절 시도",
        "definition": "상대의 정서 강도·이름·표현을 바꿔 자기 또는 관계 상태를 안정화하려는 기능",
    },
    "dw_demand_pursuit_component": {
        "lensId": "DemandWithdraw",
        "label": "요구·추격 성분",
        "definition": "무응답·거리·종료 단서 뒤 확인·접촉 요구를 늘리는 한쪽 상호작용 성분",
    },
    "cpm_privacy_ownership_boundary_coordination": {
        "lensId": "CPM",
        "label": "프라이버시 소유·경계 조율",
        "definition": "사적 정보의 주체·공동소유 규칙·수신자와 공개 범위를 조율하는 과정",
    },
    "proxemics_space_distance_scope": {
        "lensId": "Proxemics",
        "label": "거리·영역·리듬 조절",
        "definition": "접촉·소지품·자리·보폭·경로·감각 환경으로 물리적 거리와 영역을 조직하는 과정",
    },
    "repair_accountable_right_restoration": {
        "lensId": "RuptureRepair",
        "label": "책임 인정과 권리 반환",
        "definition": "영향을 인정하고 침해한 권리를 돌려주며 자기 비용을 실제로 부담하는 수습",
    },
    "repair_not_equal_reconciliation": {
        "lensId": "RuptureRepair",
        "label": "수습≠용서·재접촉",
        "definition": "수습을 이행하되 답장·용서·관계 재개나 종결 동의를 대가로 청구하지 않는 원칙",
    },
    "reactance_freedom_threat_impact": {
        "lensId": "Reactance",
        "label": "자유 위협의 예상 영향",
        "definition": "선택 삭제·조건 누적·역할 강요가 상대의 자유 회복 동기를 자극할 가능성",
    },
    "consent_scope_specific_revocable": {
        "lensId": "ConsentEthics",
        "label": "범위·시점별 철회 가능한 동의",
        "definition": "한 번의 yes를 인접 행위·시간·반복으로 자동 확장하지 않는 권리 안전선",
    },
    "consent_informed_choice_undue_influence": {
        "lensId": "ConsentEthics",
        "label": "정보 있는 선택과 부당 압력",
        "definition": (
            "실행 가능한 선택을 보이게 두고 조건·비용·권위로 "
            "사실상 포기시키지 않는 안전선"
        ),
    },
    "consent_emotional_meaning_authorship": {
        "lensId": "ConsentEthics",
        "label": "감정·의미의 당사자 명명권",
        "definition": (
            "당사자가 자기 감정·의도·경험의 의미를 말하고 수정할 권리를 "
            "외부 해석이 대체하지 않는 안전선"
        ),
    },
    "consent_disclosure_publication_authority": {
        "lensId": "ConsentEthics",
        "label": "공개·전달 권한",
        "definition": "정보 주체가 수신자·순서·매체·공개 범위를 결정하는 안전선",
    },
    "consent_exit_contact_no_response": {
        "lensId": "ConsentEthics",
        "label": "종료·접촉·무응답 권리",
        "definition": "사과·예의·긴급도·과거 친밀감을 답장·연장·재접촉 권리로 바꾸지 않는 안전선",
    },
    "consent_bodily_spatial_scope": {
        "lensId": "ConsentEthics",
        "label": "몸·공간 범위 동의",
        "definition": "접촉 종류·시점·공간·감각 환경·이동 범위를 각각 가역적으로 합의하는 안전선",
    },
}

CATEGORY_PLAN: Final = {
    "choice_consent": (
        "sdt_autonomy_support_frustration",
        "ipc_agency_communion_posture",
        "consent_informed_choice_undue_influence",
    ),
    "emotion_meaning": (
        "mentalization_epistemic_certainty",
        "ier_other_emotion_regulation",
        "consent_emotional_meaning_authorship",
    ),
    "time_contact": (
        "dw_demand_pursuit_component",
        "reactance_freedom_threat_impact",
        "consent_exit_contact_no_response",
    ),
    "disclosure_social_role": (
        "cpm_privacy_ownership_boundary_coordination",
        "ipc_agency_communion_posture",
        "consent_disclosure_publication_authority",
    ),
    "body_space_rhythm": (
        "proxemics_space_distance_scope",
        "sdt_autonomy_support_frustration",
        "consent_bodily_spatial_scope",
    ),
    "repair_closure": (
        "repair_not_equal_reconciliation",
        "sdt_relatedness_support_frustration",
        "consent_exit_contact_no_response",
    ),
}

LENS_CAVEATS: Final = {
    "CAPS": "저작된 if–then 구조의 적합도이며 반복 관찰이나 안정된 성격 점수가 아니다.",
    "SDT": "욕구 만족·좌절의 해석일 뿐 동의 유효성이나 개인의 SDT 점수를 판정하지 않는다.",
    "IPC": "한 loop의 대인 자세이며 안정된 지배성·친화성 점수나 악의를 뜻하지 않는다.",
    "Mentalization": (
        "한 appraisal의 확신도를 읽을 뿐 전반적 공감 능력·임상 기능을 "
        "진단하지 않는다."
    ),
    "IER": "행동의 정서조절 기능을 읽을 뿐 모든 위로나 조율을 조작으로 취급하지 않는다.",
    "DemandWithdraw": "상대 자료와 반복 관찰이 없어 완전한 양자 순환을 주장하지 않는다.",
    "CPM": "정보 경계의 소유·조율을 읽을 뿐 접근 사실이 공개 권한을 뜻하지 않는다.",
    "Proxemics": "거리·영역은 문화·신체·환경 의존적이며 보편적인 정상 거리를 가정하지 않는다.",
    "RuptureRepair": "치료동맹 연구를 저작 수습에 유추하며 용서·재결합·효과를 예측하지 않는다.",
    "Reactance": "자유 위협의 가능한 영향을 해석할 뿐 상대의 실제 반응을 측정하지 않는다.",
    "ConsentEthics": "심리 이론이나 진단이 아니라 권리 guardrail이며 법률 판단을 대체하지 않는다.",
}


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def _read(path: Path) -> Any:
    return json.loads(path.read_text(), object_pairs_hook=_unique_object)


def _primary_summary(loop: dict[str, Any]) -> str:
    return (
        f"단서: {loop['trigger']} → 평가: {loop['appraisal']} → "
        f"선택: {loop['defaultChoice']} → 즉시 이득: {loop['shortTermGain']} → "
        f"장기 비용: {loop['longTermCost']} → 전환: {loop['flipConditions']} → "
        f"수습: {loop['repair']}"
    )


def _evidence(loop: dict[str, Any], fields: tuple[str, ...]) -> str:
    labels = {
        "trigger": "단서",
        "appraisal": "평가",
        "approachImpulse": "접근 충동",
        "defenseImpulse": "방어 충동",
        "defaultChoice": "선택",
        "shortTermGain": "즉시 이득",
        "longTermCost": "장기 비용",
        "flipConditions": "전환",
        "repair": "수습",
        "forbiddenShortcut": "외곽 안전선",
    }
    return " → ".join(f"{labels[field]}: {loop[field]}" for field in fields)


def _mapping(
    *,
    sequence: int,
    persona_id: str,
    category_id: str,
    primary_loop_id: str,
    primary_summary: str,
    loop: dict[str, Any],
    construct_id: str,
    role: str,
    confidence: str,
    evidence_grade: str,
    fields: tuple[str, ...],
) -> dict[str, Any]:
    construct = CONSTRUCTS[construct_id]
    lens_id = construct["lensId"]
    return {
        "mappingId": f"MAP-{sequence:03d}",
        "personaId": persona_id,
        "capsPrimaryLoopId": primary_loop_id,
        "capsCausalSummary": primary_summary,
        "lensId": lens_id,
        "constructId": construct_id,
        "mappingRole": role,
        "confidence": confidence,
        "evidenceGrade": evidence_grade,
        "harmCategoryId": category_id,
        "harmCategoryLabel": CATEGORY_LABELS[category_id],
        "evidenceLoopId": primary_loop_id,
        "evidenceFields": list(fields),
        "evidenceParaphrase": _evidence(loop, fields),
        "counterHypothesis": (
            "같은 조건에서 다른 선택이 반복되거나 더 단순한 상황·규범 "
            "설명이 우세하면 이 해석은 약화된다."
        ),
        "caveat": LENS_CAVEATS[lens_id],
    }


def build() -> dict[str, Any]:
    manifest = _read(MANIFEST_PATH)
    if manifest.get("portfolioId") != "modern-women-100-v1":
        raise RuntimeError("unexpected portfolio manifest")
    assignments = manifest.get("assignments")
    if not isinstance(assignments, list) or len(assignments) != 100:
        raise RuntimeError("theory mapping requires exactly 100 assignments")

    personas: dict[str, dict[str, Any]] = {}
    for path in sorted((ROOT / "personas").glob("*.json")):
        payload = _read(path)
        personas[payload["personaId"]] = payload

    mappings: list[dict[str, Any]] = []
    sequence = 1
    for assignment in assignments:
        persona_id = assignment["personaId"]
        category_id = assignment["harmCategoryId"]
        primary_loop_id = assignment["primaryLoopId"]
        persona = personas[persona_id]
        loops = {
            loop["id"]: loop for loop in persona["relationshipBehavior"]["loops"]
        }
        if primary_loop_id not in loops:
            raise RuntimeError(f"unknown primary loop for {persona_id}: {primary_loop_id}")
        loop = loops[primary_loop_id]
        summary = _primary_summary(loop)

        mappings.append(
            _mapping(
                sequence=sequence,
                persona_id=persona_id,
                category_id=category_id,
                primary_loop_id=primary_loop_id,
                primary_summary=summary,
                loop=loop,
                construct_id="caps_if_then_signature",
                role="primary",
                confidence="HIGH",
                evidence_grade="DIRECT_PRIMARY_LOOP",
                fields=CAUSAL_FIELDS,
            )
        )
        sequence += 1

        process_one, process_two, ethics = CATEGORY_PLAN[category_id]
        expected_lenses = {
            "CAPS",
            CONSTRUCTS[process_one]["lensId"],
            CONSTRUCTS[process_two]["lensId"],
            "ConsentEthics",
        }
        if set(assignment["theoryLenses"]) != expected_lenses:
            raise RuntimeError(
                f"manifest theory lenses differ for {persona_id}: "
                f"{assignment['theoryLenses']} vs {sorted(expected_lenses)}"
            )
        for index, construct_id in enumerate((process_one, process_two), start=1):
            lens_id = CONSTRUCTS[construct_id]["lensId"]
            mappings.append(
                _mapping(
                    sequence=sequence,
                    persona_id=persona_id,
                    category_id=category_id,
                    primary_loop_id=primary_loop_id,
                    primary_summary=summary,
                    loop=loop,
                    construct_id=construct_id,
                    role="secondary",
                    confidence=(
                        "HIGH"
                        if lens_id in {"CPM", "Proxemics", "RuptureRepair"}
                        else "MEDIUM"
                    ),
                    evidence_grade="INTERPRETIVE_PRIMARY_LOOP",
                    fields=(
                        "appraisal",
                        "approachImpulse" if index == 1 else "defenseImpulse",
                        "defaultChoice",
                        "shortTermGain",
                        "longTermCost",
                    ),
                )
            )
            sequence += 1

        mappings.append(
            _mapping(
                sequence=sequence,
                persona_id=persona_id,
                category_id=category_id,
                primary_loop_id=primary_loop_id,
                primary_summary=summary,
                loop=loop,
                construct_id=ethics,
                role="guardrail",
                confidence="HIGH",
                evidence_grade="DIRECT_PRIMARY_LOOP",
                fields=(
                    "appraisal",
                    "defaultChoice",
                    "longTermCost",
                    "repair",
                    "forbiddenShortcut",
                ),
            )
        )
        sequence += 1

    if len(mappings) != 400:
        raise RuntimeError(f"expected 400 mappings, got {len(mappings)}")
    if len({item["mappingId"] for item in mappings}) != 400:
        raise RuntimeError("mapping ids are not unique")
    return {
        "schemaVersion": "persona-theory-mapping-sidecar-v1",
        "portfolioId": "modern-women-100-v1",
        "nonDiagnostic": True,
        "empiricallyValidatedForCandidates": False,
        "readingOrder": [
            "CAPS_CAUSAL_STRUCTURE",
            "OPTIONAL_PSYCHOLOGICAL_PROCESS_LENSES",
            "AUTHORING_HARM_DOMAIN",
            "CONCRETE_BEHAVIOR_LOOP_EVIDENCE",
        ],
        "consentEthicsRole": "SEPARATE_RIGHTS_GUARDRAIL",
        "confidenceMeaning": (
            "저작된 문구와 구성개념의 적합도이며 확률·성격점수·도덕등급·"
            "진단 신뢰도가 아니다."
        ),
        "constructDefinitions": [
            {"id": construct_id, **definition}
            for construct_id, definition in CONSTRUCTS.items()
        ],
        "mappings": mappings,
    }


def _write_atomic(path: Path, raw: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            handle.write(raw)
            handle.flush()
            os.fsync(handle.fileno())
            temporary = Path(handle.name)
        os.replace(temporary, path)
        temporary = None
    finally:
        if temporary is not None and temporary.exists():
            temporary.unlink()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args()
    payload = build()
    raw = (json.dumps(payload, ensure_ascii=False, indent=2) + "\n").encode()
    if args.write:
        _write_atomic(OUTPUT_PATH, raw)
        print(f"wrote {OUTPUT_PATH}: {len(payload['mappings'])} mappings")
    else:
        print(f"dry-run: {len(payload['mappings'])} mappings")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
