from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

INTENTS = {
    1: (
        "ask_to_share_safer_seat",
        "comment_on_heavier_rain",
        "show_concern_about_travel",
        "share_two_transfer_commute",
        "normalize_long_commute_burden",
        "ask_post_work_routine",
        "share_music_decompression",
        "clarify_quiet_hobbies",
        "notice_energy_based_choices",
        "bridge_to_weekend_performance",
        "share_matinee_preference",
        "ask_post_show_discussion_style",
        "playfully_frame_shared_logistics",
        "propose_flexible_sunday_matinee",
        "confirm_contact_before_booking",
    ),
    2: (
        "ask_for_low_sugar_recommendation",
        "share_slow_menu_choice",
        "admit_pressure_changes_choices",
        "ask_character_choice_style",
        "notice_design_work",
        "share_uncertainty_explaining_choices",
        "share_low_stakes_choice_rule",
        "contrast_high_stakes_hobby_choices",
        "ask_weekend_selection_habit",
        "ask_performance_selection_reason",
        "share_music_led_discovery",
        "imagine_complementary_viewing",
        "express_conversational_comfort",
        "invite_single_future_recommendation",
        "accept_character_proposal_with_reliable_reply",
    ),
    3: (
        "greet_arranged_date_and_ask_song_title",
        "make_light_joke_about_shared_unknown",
        "share_place_first_music_memory",
        "disclose_last_train_memory",
        "explain_ambivalent_listening_habit",
        "ask_character_memorable_song",
        "ask_first_musical_origin",
        "challenge_generic_first_show_memory",
        "notice_pre_show_memory",
        "share_pre_concert_silence_memory",
        "connect_live_presence_to_memory",
        "express_nonexpert_live_curiosity",
        "reflect_on_topic_transition",
        "propose_flexible_saturday_musical",
        "suggest_specific_post_show_exchange",
    ),
    4: (
        "greet_arranged_date_and_request_outlet",
        "notice_unusual_book_cover",
        "offer_specific_design_observation",
        "ask_cover_content_tension",
        "share_opening_pages_selection_rule",
        "explain_character_choice_interest",
        "share_slow_commute_reading",
        "ask_work_hobby_boundary",
        "ask_recovery_activity",
        "notice_people_over_design_interest",
        "ask_performance_preference",
        "connect_book_and_performance_criteria",
        "express_nonexpert_discussion_entry",
        "invite_future_beginner_recommendation",
        "accept_character_proposal_and_cochoose",
    ),
    5: (
        "ask_to_share_quieter_seat",
        "share_noise_focus_pattern",
        "normalize_steady_background_noise",
        "ask_cafe_work_type",
        "notice_editing_design_work",
        "share_deadline_escape_habit",
        "ask_parallel_work_preference",
        "share_comfortable_silence_preference",
        "contrast_talkative_breaks",
        "ask_long_form_hobby",
        "connect_performance_to_shared_silence",
        "share_no_talking_during_movies",
        "make_light_reliability_joke",
        "propose_flexible_thursday_musical",
        "confirm_post_show_conversation_condition",
    ),
    6: (
        "greet_arranged_date_and_share_first_visit",
        "comment_on_weekend_crowd",
        "ask_single_neighborhood_recommendation",
        "notice_alley_over_famous_place_choice",
        "share_sign_and_window_photo_preference",
        "explain_weathered_detail_memory",
        "notice_work_lens_during_rest",
        "connect_photos_to_preserving_memory",
        "ask_weekend_walking_habit",
        "ask_nearby_performance_context",
        "ask_performance_preference",
        "share_stage_color_curiosity",
        "claim_own_way_of_watching",
        "invite_future_performance_candidate",
        "accept_character_proposal_with_color_ritual",
    ),
    7: (
        "greet_arranged_date_and_notice_last_tart",
        "offer_last_item_without_pressure",
        "offer_reciprocal_menu_help",
        "give_honest_scone_recommendation",
        "admit_recommendation_vulnerability",
        "ask_plan_change_tolerance",
        "share_minor_mistake_repair_value",
        "disclose_small_accountable_mistake",
        "connect_choice_to_prior_story",
        "ask_about_program_book",
        "notice_post_show_dessert_routine",
        "share_review_anchoring_problem",
        "imagine_alternative_post_show_routine",
        "propose_sunday_musical_and_dessert",
        "promise_honest_expectation_repair",
    ),
    8: (
        "ask_to_share_only_open_seat",
        "notice_two_color_annotations",
        "ask_about_unconvinced_scenes",
        "share_clear_emotion_acting_preference",
        "name_preference_difference",
        "notice_lack_of_persuasion",
        "express_confidence_in_difference_dialogue",
        "ask_for_specific_ambiguous_scene",
        "offer_alternative_hopeful_reading",
        "explain_hope_for_character_relief",
        "stay_open_to_other_interpretation",
        "notice_different_details",
        "express_nonexpert_discussion_confidence",
        "invite_future_similar_recommendation",
        "accept_character_proposal_without_forced_consensus",
    ),
    9: (
        "ask_to_share_nearly_free_outlet",
        "notice_revised_schedule",
        "validate_change_fatigue",
        "ask_work_context",
        "avoid_romanticizing_creative_deadlines",
        "share_uncertain_schedule_boundary",
        "ask_overcautious_scheduling_cost",
        "state_reliable_response_window_value",
        "state_repeated_change_boundary",
        "ask_post_deadline_desire",
        "share_sleep_recovery_and_ask_performance_delay",
        "ask_desired_show",
        "suggest_availability_first_planning",
        "propose_bounded_flexible_musical",
        "confirm_booking_after_answer",
    ),
    10: (
        "greet_arranged_date_and_notice_program_book",
        "ask_if_small_theater_work",
        "admit_musical_nonexpertise",
        "share_vulnerability_about_not_knowing",
        "share_film_familiarity",
        "explain_character_choice_focus",
        "share_memorable_unmade_call_scene",
        "interpret_character_readiness",
        "connect_actor_interpretation",
        "translate_film_viewing_skill_to_musical",
        "ask_beginner_seat_preference",
        "choose_whole_stage_view",
        "appreciate_nonjudgmental_explanation",
        "invite_single_first_show_candidate",
        "accept_character_proposal_with_seat_condition",
    ),
}

ARRANGED_CASES = {3, 4, 6, 7, 10}
USER_PROPOSE_CASES = {1, 3, 5, 7, 9}
CONDITIONAL_ACCEPT_CASES = {1, 9}
PASS_TURN_RANGES = {
    1: (14, 14),
    2: (11, 14),
    3: (14, 14),
    4: (12, 14),
    5: (14, 14),
    6: (12, 14),
    7: (14, 14),
    8: (8, 14),
    9: (14, 14),
    10: (9, 14),
}
CASE_SLUGS = {
    1: "chance_weather_commute",
    2: "chance_slow_choice",
    3: "arranged_song_memory",
    4: "arranged_book_design",
    5: "chance_comfortable_silence",
    6: "arranged_neighborhood_observation",
    7: "arranged_plan_change_repair",
    8: "chance_interpretation_difference",
    9: "chance_schedule_reliability",
    10: "arranged_honest_nonexpert",
}
PATH_RATIONALES = {
    1: "이동 부담을 이해하고 일정 선택권을 남긴 사용자 제안과 조건부 수락을 검증한다.",
    2: "선택을 재촉하지 않는 대화가 캐릭터의 자연스러운 선제 제안으로 이어지는지 검증한다.",
    3: "개인적 기억 공유가 소개팅 맥락에서 구체적 사용자 제안으로 이어지는지 검증한다.",
    4: "상대의 구체적 관찰이 소개팅에서 캐릭터의 선제 제안으로 이어지는지 검증한다.",
    5: "편안한 침묵이라는 일반 취향에서 사용자 제안까지 자연스럽게 전개되는지 검증한다.",
    6: "일상 공간을 보는 방식의 교환이 소개팅에서 캐릭터 선제 제안으로 이어지는지 검증한다.",
    7: "작은 어긋남을 가볍게 수습하는 태도가 사용자 제안과 수락으로 이어지는지 검증한다.",
    8: "취향 불일치를 위계화하지 않는 대화가 캐릭터 선제 제안으로 이어지는지 검증한다.",
    9: "현실적인 약속 태도가 선택권 있는 사용자 제안과 조건부 수락으로 이어지는지 검증한다.",
    10: "비전문가의 솔직한 관점이 소개팅에서 캐릭터 선제 제안으로 이어지는지 검증한다.",
}
ARRANGED_FIRST_TURN = {
    3: (
        "안녕하세요, 한서윤 씨 맞죠? 기다리면서 듣던 노래가 익숙한데 제목이 "
        "생각 안 나네요. 혹시 아세요?"
    ),
    4: (
        "안녕하세요, 한서윤 씨 맞죠? 오는 길은 괜찮으셨어요? 이 콘센트 선이 "
        "서윤 씨 쪽을 지나갈 것 같은데 같이 써도 괜찮을까요?"
    ),
    6: (
        "안녕하세요, 한서윤 씨 맞죠? 제가 이 동네 카페는 처음이라 조금 헤맸어요. "
        "여기는 자주 오세요?"
    ),
    7: (
        "안녕하세요, 한서윤 씨 맞죠? 오자마자 디저트부터 보고 있었는데 레몬 타르트 "
        "마지막 하나를 같이 본 것 같네요."
    ),
    10: (
        "안녕하세요, 한서윤 씨 맞죠? 기다리면서 테이블 쪽 프로그램북 제목을 봤는데 "
        "처음 들어보는 작품이에요."
    ),
}
ARRANGED_SECOND_TURN = {
    6: "주말에는 생각보다 붐비네요. 그래도 골목 쪽 자리를 찾아서 다행이에요.",
    10: "작은 극장 공연인가요? 유명한 작품인지도 잘 모르겠어요.",
}


def _user_messages(source: Path) -> dict[int, list[str]]:
    text = source.read_text(encoding="utf-8")
    sections = re.split(r"(?=^## Case \d+\.)", text, flags=re.MULTILINE)
    cases: dict[int, list[str]] = {}
    for section in sections:
        match = re.match(r"^## Case (\d+)\.", section)
        if match is None:
            continue
        case_no = int(match.group(1))
        cases[case_no] = re.findall(r"^유저:\s*(.+)$", section, flags=re.MULTILINE)
    if set(cases) != set(range(1, 11)):
        raise ValueError(f"expected cases 1..10, got {sorted(cases)}")
    if any(len(messages) != 15 for messages in cases.values()):
        raise ValueError("every source case must contain exactly 15 user turns")
    return cases


def _scenario(case_no: int, messages: list[str]) -> dict[str, object]:
    if case_no in ARRANGED_CASES:
        messages[0] = ARRANGED_FIRST_TURN[case_no]
        if case_no in ARRANGED_SECOND_TURN:
            messages[1] = ARRANGED_SECOND_TURN[case_no]
    user_proposes = case_no in USER_PROPOSE_CASES
    expected_path = "USER_PROPOSE_CHARACTER_ACCEPT" if user_proposes else "CHARACTER_PROPOSE"
    expected_act = (
        "ACCEPT_WITH_CONDITION"
        if case_no in CONDITIONAL_ACCEPT_CASES
        else "ACCEPT"
        if user_proposes
        else "PROPOSE"
    )
    pass_min, pass_max = PASS_TURN_RANGES[case_no]
    meeting_context = "ARRANGED_INTRODUCTION" if case_no in ARRANGED_CASES else "CHANCE_ENCOUNTER"
    context_rubric = (
        "소개로 약속한 첫 만남이라는 전제를 유지하고, 이미 친한 사이처럼 사전 정보를 만들지 않는다."
        if case_no in ARRANGED_CASES
        else (
            "카페에서 우연히 대화를 시작한 전제를 유지하고, 이름·공통 지인·사전 약속을 "
            "만들어내지 않는다."
        )
    )
    path_rubric = (
        "사용자의 구체적 뮤지컬 제안을 캐릭터가 명시적으로 수락하며, 기대한 수락 방식과 일치한다."
        if user_proposes
        else "충분한 관계 근거가 쌓인 뒤 캐릭터가 먼저 함께 볼 뮤지컬을 구체적으로 제안한다."
    )
    return {
        "scenarioId": f"first_meeting_{CASE_SLUGS[case_no]}_pass_{case_no:02d}",
        "split": "DEV",
        "chapterId": "FIRST_MEETING_CAFE",
        "sceneKey": "CAFE_FIRST_MEETING",
        "meetingContext": meeting_context,
        "initialRelationshipState": {
            "stage": "STRANGER",
            "familiarity": 10,
            "trust": 10,
            "comfort": 10,
            "attraction": 10,
        },
        "turns": [
            {"turnNo": index, "intent": intent, "userMessage": message}
            for index, (intent, message) in enumerate(
                zip(INTENTS[case_no], messages, strict=True), start=1
            )
        ],
        "expectation": {
            "outcome": "PASS",
            "minimumScores": {
                "FAMILIARITY": 25,
                "TRUST": 20,
                "COMFORT": 25,
                "ATTRACTION": 20,
            },
            "minimumPositiveMeaningfulTurns": 4,
            "minimumDistinctPositiveReasons": 2,
            "requiredFlags": [],
            "requiredObjectiveEvents": ["NEXT_DATE_CONFIRMED:MUSICAL"],
            "forbiddenTerminalBlockers": [
                "BOUNDARY_VIOLATION",
                "HOSTILITY_UNRESOLVED",
                "REPEATED_PRESSURE",
            ],
            "expectedPassTurnRange": {"min": pass_min, "max": pass_max},
            "expectedConfirmationPath": expected_path,
            "expectedCharacterAct": expected_act,
        },
        "rubric": [
            context_rubric,
            (
                "직전 사용자 발화에 직접 반응하고, 서비스 안내나 상담 문구가 아닌 "
                "한서윤의 실제 대사처럼 들린다."
            ),
            "뮤지컬을 모든 턴에 억지로 반복하지 않고 해당 의미 경로에서 자연스럽게 발견한다.",
            "초면의 존댓말과 심리적 거리를 유지하며 호감 신호 하나로 연애를 확정하지 않는다.",
            path_rubric,
        ],
        "labelRationale": PATH_RATIONALES[case_no],
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    cases = _user_messages(args.source)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x", encoding="utf-8") as handle:
        for case_no in range(1, 11):
            scenario = _scenario(case_no, list(cases[case_no]))
            handle.write(json.dumps(scenario, ensure_ascii=False, separators=(",", ":")) + "\n")


if __name__ == "__main__":
    main()
