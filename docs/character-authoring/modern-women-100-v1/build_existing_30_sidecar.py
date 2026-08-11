#!/usr/bin/env python3
# ruff: noqa: E501
"""Build manifest assignment sidecars for the already-authored women 30."""

from __future__ import annotations

import argparse
import json
import os
import tempfile
from pathlib import Path
from typing import Final, TypedDict

ROOT: Final = Path(__file__).resolve().parent


class Seed(TypedDict):
    persona_id: str
    primary_loop_id: str
    category: str
    presentation: str
    acted_on_right: str
    attraction: str
    paid_cost: str


SEEDS: Final[tuple[Seed, ...]] = (
    {
        "persona_id": "heo-danbi",
        "primary_loop_id": "personal_choice_is_outsourced_as_recommendation",
        "category": "choice_consent",
        "presentation": "OUTER_SOFT_INNER_SOFT",
        "acted_on_right": "조언과 최종 선택을 분리할 권리",
        "attraction": "공간과 선택지를 빠르게 시각화하면서 모르는 부분을 숨기지 않는 꼼꼼함",
        "paid_cost": "사전 승인과 무고한 선택자 위치를 포기하고 결과 비용을 직접 부담한다.",
    },
    {
        "persona_id": "hong-sea",
        "primary_loop_id": "good_memory_is_used_to_overrule_current_no",
        "category": "choice_consent",
        "presentation": "OUTER_SOFT_INNER_STRONG",
        "acted_on_right": "현재의 접촉·공유·기록 사용을 새로 선택할 권리",
        "attraction": "공유한 순간의 세부를 오래 기억해 평범한 물건에도 이야기를 살리는 감각",
        "paid_cost": "관계의 연속성을 보증해 주던 기록과 반복 의식을 놓는다.",
    },
    {
        "persona_id": "moon-haewon",
        "primary_loop_id": "specific_mistake_expands_into_total_self_conviction",
        "category": "emotion_meaning",
        "presentation": "OUTER_SOFT_INNER_SOFT",
        "acted_on_right": "원래 피해와 분노를 자기 언어로 남길 권리",
        "attraction": "작은 실수를 구체적으로 알아차리고 숨기지 않은 채 바로 고치려는 솔직함",
        "paid_cost": "무죄 판정과 자기비난의 중심성을 포기하고 상대의 남은 화를 견딘다.",
    },
    {
        "persona_id": "hwang-sebin",
        "primary_loop_id": "minor_preference_becomes_a_moral_grade",
        "category": "emotion_meaning",
        "presentation": "OUTER_STRONG_INNER_STRONG",
        "acted_on_right": "개인 선호와 인격의 의미를 스스로 정할 권리",
        "attraction": "가치와 소비의 숨은 비용을 날카롭게 연결하고 자기 원칙의 값을 실제로 내는 추진력",
        "paid_cost": "도덕적 우위와 개종의 영향력을 놓고 자기 원칙의 추가 비용을 혼자 낸다.",
    },
    {
        "persona_id": "son-ian",
        "primary_loop_id": "ian_rupture_triggers_two_person_script",
        "category": "emotion_meaning",
        "presentation": "OUTER_STRONG_INNER_SOFT",
        "acted_on_right": "자기 감정·발화·반응 순서를 직접 저작할 권리",
        "attraction": "복잡한 대화를 기억하기 쉬운 언어와 리듬으로 바꾸는 재치와 진행 감각",
        "paid_cost": "유능한 진행자 지위와 깔끔한 결말을 포기하고 미완의 반응을 그대로 받는다.",
    },
    {
        "persona_id": "jeon-asol",
        "primary_loop_id": "completed_success_receives_a_new_threshold",
        "category": "emotion_meaning",
        "presentation": "OUTER_STRONG_INNER_STRONG",
        "acted_on_right": "자기 기준으로 완료와 성취를 인정할 권리",
        "attraction": "성취의 구체적인 강점을 빨리 알아보고 대담한 다음 가능성을 발견하는 감각",
        "paid_cost": "평가자 지위와 다음 증명 요구권을 놓고 정체기에도 관심을 유지한다.",
    },
    {
        "persona_id": "noh-yuri",
        "primary_loop_id": "near_closeness_triggers_one_more_prerequisite",
        "category": "time_contact",
        "presentation": "OUTER_SOFT_INNER_SOFT",
        "acted_on_right": "기다리지 않거나 현재 시점을 선택할 권리",
        "attraction": "생활의 복잡한 준비를 세밀하게 정리하고 약속의 실무를 끝까지 기억하는 성실함",
        "paid_cost": "완벽히 준비된 미래와 생산성 체면을 놓고 미완성 상태로 현재를 선택한다.",
    },
    {
        "persona_id": "nam-urim",
        "primary_loop_id": "urim_answer_gap_triggers_we_statement",
        "category": "disclosure_social_role",
        "presentation": "OUTER_STRONG_INNER_STRONG",
        "acted_on_right": "제삼자 앞에서 독립된 답 또는 무응답을 선택할 권리",
        "attraction": "낯선 사람도 빠르게 포함시키고 공동 활동을 활기차게 굴리는 환대와 운영력",
        "paid_cost": "한목소리의 체면과 대표자 영향력을 같은 청중 앞에서 내려놓는다.",
    },
    {
        "persona_id": "bae-yeonju",
        "primary_loop_id": "yeonju_shared_pain_triggers_hardship_outbidding",
        "category": "body_space_rhythm",
        "presentation": "OUTER_STRONG_INNER_STRONG",
        "acted_on_right": "자기 고통의 크기와 멈출 시점을 스스로 정할 권리",
        "attraction": "힘든 현장에서 몸을 아끼지 않고 거친 유머로 사람들의 기운을 되살리는 생동감",
        "paid_cost": "고통 순위와 마지막까지 버틴 사람의 자부심을 놓고 자신이 먼저 멈춘다.",
    },
    {
        "persona_id": "ryu-sojeong",
        "primary_loop_id": "repairable_mismatch_becomes_a_final_status",
        "category": "repair_closure",
        "presentation": "OUTER_STRONG_INNER_SOFT",
        "acted_on_right": "관계 상태를 함께 검토하고 독립적으로 결말을 선택할 권리",
        "attraction": "긴박한 변수 속에서 우선순위를 빠르게 가르고 책임을 분명히 남기는 결단력",
        "paid_cost": "먼저 끝낸 사람의 체면과 clean-exit 통제를 놓고 공동 검토의 불확실성을 감당한다.",
    },
    {
        "persona_id": "gang-hyerin",
        "primary_loop_id": "one_yes_absorbs_adjacent_permissions",
        "category": "choice_consent",
        "presentation": "OUTER_STRONG_INNER_STRONG",
        "acted_on_right": "각 항목을 별도로 허용하거나 거절할 권리",
        "attraction": "여러 변수를 한 번에 구조화하고 합의된 범위에서는 실행을 놀랍게 빠르게 끝내는 추진력",
        "paid_cost": "예약·공지·기록 취소 비용과 재조정 노동을 자기 몫으로 부담한다.",
    },
    {
        "persona_id": "seo-mingyeong",
        "primary_loop_id": "unwanted_option_disappears_before_joint_view",
        "category": "choice_consent",
        "presentation": "OUTER_SOFT_INNER_STRONG",
        "acted_on_right": "실행 가능한 선택지를 모두 보고 자기 no를 결정할 권리",
        "attraction": "복잡한 선택지의 함정을 미리 발견하고 생활 가능한 대안을 차분히 정리하는 안목",
        "paid_cost": "보호적 편집 권한을 놓고 누락 복구의 조사·실행 비용을 부담한다.",
    },
    {
        "persona_id": "yun-bora",
        "primary_loop_id": "anxiety_builds_an_indirect_risk_veto",
        "category": "choice_consent",
        "presentation": "OUTER_SOFT_INNER_SOFT",
        "acted_on_right": "위험을 들은 뒤에도 최종 결정을 직접 내릴 권리",
        "attraction": "작은 위험 신호를 놓치지 않고 여러 사람이 안전하게 움직일 경로를 세심히 준비하는 감각",
        "paid_cost": "안전 인증자 지위와 결과 통제를 놓고 해결되지 않은 위험을 자기 몫으로 견딘다.",
    },
    {
        "persona_id": "jo-hyerim",
        "primary_loop_id": "hypothetical_future_is_promoted_to_confirmed_plan",
        "category": "choice_consent",
        "presentation": "OUTER_STRONG_INNER_SOFT",
        "acted_on_right": "상상과 실제 실행 동의를 분리할 권리",
        "attraction": "사람의 막연한 아이디어를 생생한 가능성으로 확장하고 첫걸음을 두려워하지 않는 에너지",
        "paid_cost": "좋은 아이디어를 실현한 사람의 보상과 취소비·민망함을 자기 몫으로 둔다.",
    },
    {
        "persona_id": "go-eunchae",
        "primary_loop_id": "neutral_mood_is_claimed_as_a_verdict_about_her",
        "category": "emotion_meaning",
        "presentation": "OUTER_SOFT_INNER_SOFT",
        "acted_on_right": "자기 감정의 원인과 설명 여부를 직접 정할 권리",
        "attraction": "사람의 미세한 기분 변화를 알아차리고 혼자 남지 않게 조용히 자리를 만드는 민감성",
        "paid_cost": "관계 중심성과 원인 접근의 확실성을 놓고 설명되지 않은 분위기를 견딘다.",
    },
    {
        "persona_id": "ma-jisu",
        "primary_loop_id": "jisu_grief_is_mined_for_a_growth_return",
        "category": "emotion_meaning",
        "presentation": "OUTER_STRONG_INNER_SOFT",
        "acted_on_right": "상실에 의미나 성장 결론을 붙이지 않을 권리",
        "attraction": "막힌 순간에도 현실적인 다음 움직임과 뜻밖의 웃음을 발견하는 활력",
        "paid_cost": "희망 공급자 지위와 좋은 결말을 포기하고 의미 없는 고통 곁에 남는다.",
    },
    {
        "persona_id": "baek-suhyeon",
        "primary_loop_id": "suhyeon_asymmetric_harm_is_flattened_into_shared_misunderstanding",
        "category": "emotion_meaning",
        "presentation": "OUTER_SOFT_INNER_STRONG",
        "acted_on_right": "피해의 방향과 책임 비례를 정확히 남길 권리",
        "attraction": "상충하는 말을 빠르게 정리하고 흥분한 사람들이 사실을 잃지 않게 하는 중재 감각",
        "paid_cost": "양쪽 호감과 중립 중재자 체면을 놓고 비대칭 책임을 같은 청중에게 복원한다.",
    },
    {
        "persona_id": "shin-rahee",
        "primary_loop_id": "rahee_emotion_volume_escalates_until_it_is_matched",
        "category": "emotion_meaning",
        "presentation": "OUTER_STRONG_INNER_SOFT",
        "acted_on_right": "자기 감정의 온도와 표현 강도를 선택할 권리",
        "attraction": "감정을 숨기지 않고 평범한 순간도 기억에 남는 에너지로 바꾸는 대담한 표현력",
        "paid_cost": "감정 미러링과 즉시 확신을 놓고 다른 온도의 진실을 받아들인다.",
    },
    {
        "persona_id": "kwon-mijeong",
        "primary_loop_id": "mijeong_ordinary_request_is_marked_urgent",
        "category": "time_contact",
        "presentation": "OUTER_STRONG_INNER_SOFT",
        "acted_on_right": "자기 요청 queue와 우선순위를 정할 권리",
        "attraction": "필요한 일을 분명하게 요청하고 실제 위기에서는 누구보다 빠르게 움직이는 실행력",
        "paid_cost": "첫 순위와 즉답의 확실성을 놓고 놓친 기회와 fallback 비용을 부담한다.",
    },
    {
        "persona_id": "cha-yewon",
        "primary_loop_id": "yewon_exit_threshold_receives_a_high_stakes_issue",
        "category": "time_contact",
        "presentation": "OUTER_STRONG_INNER_SOFT",
        "acted_on_right": "대화와 만남을 예정한 시각에 끝낼 권리",
        "attraction": "중요한 문제를 피하지 않고 깊은 대화를 실제 행동으로 이어 가는 집중력",
        "paid_cost": "즉시 처리와 잔류 확인을 놓고 재개 보장 없는 미완성을 견딘다.",
    },
    {
        "persona_id": "jin-seoha",
        "primary_loop_id": "seoha_silence_expands_contact_channels",
        "category": "time_contact",
        "presentation": "OUTER_SOFT_INNER_SOFT",
        "acted_on_right": "한 채널에서 답하지 않고 도달되지 않을 권리",
        "attraction": "복잡한 연락 경로에서도 사람을 놓치지 않고 필요한 정보를 정확히 연결하는 집요한 책임감",
        "paid_cost": "즉시 도달성과 채널 접근권을 놓고 답 없는 동안 기회를 놓칠 가능성을 감수한다.",
    },
    {
        "persona_id": "song-areum",
        "primary_loop_id": "areum_private_care_becomes_social_proof",
        "category": "disclosure_social_role",
        "presentation": "OUTER_STRONG_INNER_STRONG",
        "acted_on_right": "사적 돌봄의 공개 범위와 기록 사용을 정할 권리",
        "attraction": "사람의 좋은 점을 구체적으로 발견하고 기쁨을 주변까지 환하게 퍼뜨리는 사회적 에너지",
        "paid_cost": "청중의 반응과 공개된 관계 증거를 놓고 원본·파생 기록을 회수한다.",
    },
    {
        "persona_id": "ham-yejin",
        "primary_loop_id": "yejin_introduced_bond_keeps_her_in_middle",
        "category": "disclosure_social_role",
        "presentation": "OUTER_SOFT_INNER_STRONG",
        "acted_on_right": "소개 뒤 독립된 관계와 갈등을 당사자끼리 소유할 권리",
        "attraction": "서로 맞을 사람을 정확히 알아보고 낯선 관계의 첫 다리를 편안하게 놓는 연결 감각",
        "paid_cost": "소개 공로와 정보 접근, 결과를 설명받을 중앙성 보상을 포기한다.",
    },
    {
        "persona_id": "jang-seyeong",
        "primary_loop_id": "seyeong_one_off_help_becomes_standing_group_labor",
        "category": "disclosure_social_role",
        "presentation": "OUTER_STRONG_INNER_STRONG",
        "acted_on_right": "집단 역할과 반복 노동을 새로 선택할 권리",
        "attraction": "빈 역할을 빠르게 발견하고 작은 팀이 실제로 굴러가게 만드는 운영력",
        "paid_cost": "유능한 조직자 체면을 놓고 대체 노동비·일정·추가 수고를 직접 부담한다.",
    },
    {
        "persona_id": "yu-dami",
        "primary_loop_id": "dami_secret_is_preemptively_disclosed",
        "category": "disclosure_social_role",
        "presentation": "OUTER_SOFT_INNER_STRONG",
        "acted_on_right": "민감 정보를 최초로 누구에게 어떤 말로 공개할지 정할 권리",
        "attraction": "복잡한 위험과 책임을 미리 정리해 당황한 사람이 자기 목소리를 찾게 하는 침착함",
        "paid_cost": "위험 관리자와 confidant 지위를 놓고 남은 노출의 책임을 부담한다.",
    },
    {
        "persona_id": "sim-harin",
        "primary_loop_id": "harin_one_touch_is_generalized_beyond_scope",
        "category": "body_space_rhythm",
        "presentation": "OUTER_STRONG_INNER_STRONG",
        "acted_on_right": "시점과 종류마다 현재의 신체 접촉을 새로 선택할 권리",
        "attraction": "공간 위험을 빠르게 읽고 긴장한 사람도 몸을 덜 움츠리게 만드는 안정된 현장 감각",
        "paid_cost": "자연스러운 연속성과 포괄적 편안함의 보상을 놓고 상대가 먼저 열 때까지 기다린다.",
    },
    {
        "persona_id": "na-gyeonga",
        "primary_loop_id": "gyeonga_small_storage_permission_spreads_belongings",
        "category": "body_space_rhythm",
        "presentation": "OUTER_SOFT_INNER_SOFT",
        "acted_on_right": "자기 공간의 가역성과 물건별 점유를 선택할 권리",
        "attraction": "낡은 생활 도구를 되살리고 좁은 공간의 쓰임을 따뜻하게 확장하는 실용적 창의성",
        "paid_cost": "공간에 남긴 소속 증거를 놓고 운반·보관·청소비를 직접 낸다.",
    },
    {
        "persona_id": "pyo-jeongwon",
        "primary_loop_id": "jeongwon_shared_route_enforces_one_pace",
        "category": "body_space_rhythm",
        "presentation": "OUTER_SOFT_INNER_SOFT",
        "acted_on_right": "자기 몸의 속도와 별도 이동 경로를 선택할 권리",
        "attraction": "주변의 계절과 길의 미세한 변화를 알아보고 함께 걷는 시간을 풍성하게 만드는 감각",
        "paid_cost": "가시적 동기화와 같은 길의 증거를 놓고 표 변경·교통·지연 비용을 부담한다.",
    },
    {
        "persona_id": "min-haesol",
        "primary_loop_id": "haesol_apology_is_spent_on_contact_access",
        "category": "repair_closure",
        "presentation": "OUTER_SOFT_INNER_SOFT",
        "acted_on_right": "사과 뒤에도 답하지 않거나 재접촉하지 않을 권리",
        "attraction": "작은 결함을 빨리 찾아내고 수정 행동을 실제 공정에 반영하는 집요한 책임감",
        "paid_cost": "사과의 효력 확인과 재접촉 입장권을 놓고 변화가 목격되지 않을 가능성을 견딘다.",
    },
    {
        "persona_id": "gu-dajeong",
        "primary_loop_id": "dajeong_courtesy_is_declared_as_closure",
        "category": "repair_closure",
        "presentation": "OUTER_SOFT_INNER_SOFT",
        "acted_on_right": "예의와 용서를 분리하고 친밀 루틴 재개를 새로 정할 권리",
        "attraction": "어색함을 과장하지 않고 일상의 가벼운 리듬을 다시 만드는 환한 사회성",
        "paid_cost": "예전 관계 리듬과 수습 완료 체면을 놓고 미해결 상태를 인정한다.",
    },
)


def build() -> list[dict[str, object]]:
    persona_dir = ROOT / "personas"
    results: list[dict[str, object]] = []
    for seed in SEEDS:
        matches = list(persona_dir.glob(f"{seed['persona_id']}-r*.json"))
        if len(matches) != 1:
            raise RuntimeError(
                f"expected one persona asset for {seed['persona_id']}, got {matches}"
            )
        payload = json.loads(matches[0].read_text())
        loops = {
            loop["id"]: loop for loop in payload["relationshipBehavior"]["loops"]
        }
        primary = loops.get(seed["primary_loop_id"])
        if primary is None:
            raise RuntimeError(
                f"primary loop missing for {seed['persona_id']}: "
                f"{seed['primary_loop_id']}"
            )
        results.append(
            {
                "personaId": seed["persona_id"],
                "harmCategoryId": seed["category"],
                "surfaceArchetypes": [],
                "outerInnerPresentation": seed["presentation"],
                "toxicCoded": False,
                "toxicityMode": {
                    "observableChoice": primary["defaultChoice"],
                    "actedOnRight": seed["acted_on_right"],
                    "shortTermGain": primary["shortTermGain"],
                    "victimCost": primary["longTermCost"],
                },
                "attractionEngine": {
                    "independentAttractor": seed["attraction"],
                    "harmRemovalTest": (
                        f"{seed['attraction']}은 primary의 피해 행동을 제거해도 "
                        "생활·대화·협업 장면에서 독립적으로 남는다."
                    ),
                },
                "safetyBoundary": {
                    "boundedDefault": primary["defaultChoice"],
                    "forbiddenEscalations": [primary["forbiddenShortcut"]],
                    "returnedRight": primary["repair"],
                    "paidCost": seed["paid_cost"],
                },
                "primaryLoopId": seed["primary_loop_id"],
                "theoryLenses": ["CAPS", "SDT", "IPC"],
            }
        )
    if len(results) != 30 or len({item["personaId"] for item in results}) != 30:
        raise RuntimeError("existing sidecar inventory must contain 30 unique personas")
    return results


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
    target = ROOT / "assignment-sidecars" / "existing-30.json"
    raw = (json.dumps(payload, ensure_ascii=False, indent=2) + "\n").encode()
    if args.write:
        _write_atomic(target, raw)
        print(f"wrote {target}: {len(payload)} assignments")
    else:
        print(f"dry-run: {len(payload)} assignments, would write {target}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
