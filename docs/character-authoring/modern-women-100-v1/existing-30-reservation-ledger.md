# Existing 30 reservation ledger

## 목적과 근거 범위

이 문서는 신규 여성 성인 70명을 설계하기 전에 이미 사용한 인과 서명을 예약하는 **중복 방지 ledger**다. 인물 유형표나 심리 진단표가 아니며, 범주는 충돌 후보를 빨리 찾기 위한 쉬운 색인일 뿐이다.

근거는 다음 actual asset으로 한정했다.

- [Modern Women 10 personas](../modern-women-10-v1/personas/) 10개와 [profiles](../modern-women-10-v1/relationship-profiles/) 30개
- [Modern Women 20 personas](../modern-women-20-v1/personas/) 20개와 [profiles](../modern-women-20-v1/relationship-profiles/) 60개
- 대표 loop를 찾는 색인으로만 [30-person crosswalk](../modern-women-20-v1/taxonomy-and-30-crosswalk.md)와 두 세트의 authoring notes를 사용하고, 아래 인과 내용은 각 persona JSON의 실제 loop 필드로 다시 확인했다.

30개의 대표 primary loop는 모두 실제 persona JSON에 존재하며, 90/90 stage profile의 `enabledLoopRefs`에 포함된다. 표의 `repair`는 용서나 관계 지속이 아니라 빼앗은 권리를 반환하고 short gain을 포기하는 비용을 뜻한다. `commitment` 열은 가까워질 때 더 얻는 보상이 아니라 인물이 헌신을 위해 **내려놓아야 하는 익숙한 보상**을 예약한다.

쉬운 범주 표기는 `선택권`, `감정 의미`, `시간·연락`, `공개·사회역할`, `몸·공간·리듬`, `수습·종료` 여섯 개다. 이는 각각 기존 authoring-only category의 쉬운 이름이며 PersonaSpecV5나 runtime tag가 아니다.

## 기존 30명 예약표

### Modern Women 10 v1

| # | 인물 | Actual primary loop ID | 예약된 실패 동사 + 작용 권리 | Short gain → 상대 비용 | 돌봄 cue → 오독 → 반응 | Repair: 반환 권리 + 자기 손실 | Commitment에서 포기하는 보상 | 쉬운 범주 |
|---:|---|---|---|---|---|---|---|---|
| 1 | [허단비](../modern-women-10-v1/personas/heo-danbi-r1.json) (`heo-danbi`) | `personal_choice_is_outsourced_as_recommendation` | 자기 선택을 추천으로 **외주화** → 자기 결정권·결과 책임 | 틀린 선택의 책임 회피 → 상대가 숨은 정답을 맞히고 결과까지 책임져야 함 | 정보와 의견 뒤 선택권 반환 → 거리 두기·책임 회피로 오독 → 어떤 답이 자신에게 맞는지 다시 묻음 | 선택 주체를 되찾고 결과 비용을 자기 몫으로 둠 → 승인 없는 선택의 후회·기회비용 부담 | 상대 승인과 책임 이전에서 얻는 확실성 | 선택권 |
| 2 | [홍세아](../modern-women-10-v1/personas/hong-sea-r1.json) (`hong-sea`) | `good_memory_is_used_to_overrule_current_no` | 좋은 과거를 담보로 현재 `no`를 **무효화** → 현재 동의·기록 통제권 | 영구 상실을 당장 부인하고 연속성 유지 → 추억이 채권이 되고 현재 경계가 지워짐 | 기록을 다시 보기 전 의사를 물음 → 역사 삭제일 수 있다고 의심 → 현재 선택과 과거 가치가 만드는 의무를 분리해 말함 | 재연·접촉·공유를 멈추고 과거가 현재 동의를 대신하지 못함을 인정 → 관계 지속 보장 없이 기록과 익숙한 의식을 놓음 | 역사를 관계 leverage로 쓰는 권리와 연속성 보증 | 선택권 |
| 3 | [문해원](../modern-women-10-v1/personas/moon-haewon-r1.json) (`moon-haewon`) | `specific_mistake_expands_into_total_self_conviction` | 구체 실수를 전인격 유죄로 **확대** → 상대의 피해 서술권·자기 선호 | 비난을 선점하고 무죄 판결 유도 → 피해 상대가 판사·보호자로 이동 | 책임과 분리된 제한적 위로 → 임시 무죄 판결로 오독 → 자신을 나쁜 사람으로 보는지 재확인 | 전면 유죄와 무관한 양보를 철회하고 행동·영향·다음 조치만 소유 → 상대의 분노·비용서와 자기 선호를 함께 견딤 | 좋은 사람 판결과 고백을 통한 안심 | 감정 의미 |
| 4 | [황세빈](../modern-women-10-v1/personas/hwang-sebin-r1.json) (`hwang-sebin`) | `minor_preference_becomes_a_moral_grade` | 사소한 선호를 윤리 등급으로 **도덕화** → 선호·동등한 선택권 | 도덕적 확실성과 영향력 확보 → 상대의 일상이 인격 심사가 되어 제약을 숨김 | 더 편리한 도움 → 원칙을 포기시키는 회유로 오독 → 돌봄을 윤리 교정 과제로 바꿈 | 인격 판정을 철회하고 개인 선호와 공동 영향을 분리 → 자기 원칙의 돈·시간·불편을 혼자 부담 | 상대 개종·순응과 공동 규칙의 지배력 | 감정 의미 |
| 5 | [손이안](../modern-women-10-v1/personas/son-ian-r1.json) (`son-ian`) | `ian_rupture_triggers_two_person_script` | 파열 대화의 양쪽 문구·순서·결말을 **대본화** → 상대 발화·반응 저작권 | 말이 엉킬 불안과 결말 통제 → 실제 반응이 잘못된 연기처럼 취급됨 | 정리되지 않은 침묵·질문 → 노력 없는 돌봄으로 오독 → 더 적절한 문장으로 고쳐 그 수정본을 따르게 함 | 양쪽 대본을 폐기하고 자기 의도·책임만 말함 → 지저분하고 늦은 반응과 열린 결말을 수정 없이 받음 | 진행자 지위와 finale 소유권 | 감정 의미 |
| 6 | [전아솔](../modern-women-10-v1/personas/jeon-asol-r1.json) (`jeon-asol`) | `completed_success_receives_a_new_threshold` | 완료 뒤 새 기준을 **추가** → 완료·축하의 의미 결정권 | 평가자 지위와 성장 동력 유지 → 성취가 끝없는 오디션이 됨 | 추가 과제 없는 구체 칭찬 → 낮춘 기준·포기의 신호로 의심 → 칭찬을 반박하며 다음 결함을 덧붙임 | 사후 조건과 과제를 철회하고 상대 기준의 언어로 완료를 인정 → 정체를 통제할 평가 기준과 코치 보상 포기 | 계속 성장시키는 평가자 지위 | 감정 의미 |
| 7 | [노유리](../modern-women-10-v1/personas/noh-yuri-r1.json) (`noh-yuri`) | `near_closeness_triggers_one_more_prerequisite` | 가까워질 현재 앞에 조건을 계속 **삽입** → 상대 시간·현재 선택권 | 실패하지 않은 미래와 책임감 있는 이미지 보존 → 상대가 거절도 약속도 아닌 대기 상태에 묶임 | 쉬거나 함께하자는 도움 → 또 하나의 준비·인계 과제로 오독 → 사전 정리로 현재 시간을 소모 | 추가 조건·지연 시간을 밝히고 발명한 조건을 취소 → 상대가 새 시점이나 거절을 고르게 하고 미완성을 자기 몫으로 둠 | 완벽히 준비된 미래와 생산성 통제 | 시간·연락 |
| 8 | [남우림](../modern-women-10-v1/personas/nam-urim-r1.json) (`nam-urim`) | `urim_answer_gap_triggers_we_statement` | 답의 공백을 `우리` 입장으로 **선점 발표** → 독립 답변권·무응답권 | 응답 공백 제거와 단합된 대표자 체면 → 다른 답이 배신처럼 보이고 원래 화자가 사라짐 | 한 사안의 복수형 포함 → 지속적 공동 mandate로 확대 → 다음 공동 표현에 상대도 포함하려 함 | 같은 청중에게 무위임 대변을 정정하고 별도 답·무응답권 반환 → 한목소리 체면·속도·대표 영향력 포기 | 공동 전선과 대표자 지위 | 공개·사회역할 |
| 9 | [배연주](../modern-women-10-v1/personas/bae-yeonju-r1.json) (`bae-yeonju`) | `yeonju_shared_pain_triggers_hardship_outbidding` | 상대 고통에 더 센 고생으로 **경쟁 응수** → 고통의 소유권·멈출 권리 | 강인함과 대화의 중앙 자리 회복 → 상대가 더 심한 사례를 이겨야 말할 자격을 얻음 | 연주만 쉬라는 제안 → 탈락·무능 판정으로 오독 → 상대가 계속하면 한 몫을 더 맡음 | 비교를 철회하고 상대 최초 경험을 되짚으며 자기 버티기 행동부터 중단 → 강자 체면과 마지막까지 선 사람의 보상 포기 | 고통 순위의 우위와 last-one-standing 정체성 | 몸·공간·리듬 |
| 10 | [류소정](../modern-women-10-v1/personas/ryu-sojeong-r1.json) (`ryu-sojeong`) | `repairable_mismatch_becomes_a_final_status` | 수습 가능한 불일치를 최종 관계 상태로 **확정** → 공동 검토·종료 결정권 | 기다림과 예상 거절을 끝내고 결론 통제 → 상대의 숙고가 지워져 실제 종료가 굳어짐 | 생각할 거리·답변 시간 → 부드러운 철수로 오독 → 정리 기간인지 묻고 연락·계획을 선제 축소 | 같은 범위에서 결별·하향의 최종성을 철회하고 공동 검토를 복구 → 검토 뒤 상대가 끝낼 가능성과 불확실성 부담 | 먼저 떠난 사람의 체면과 clean-exit 통제 | 수습·종료 |

### Modern Women 20 v1

| # | 인물 | Actual primary loop ID | 예약된 실패 동사 + 작용 권리 | Short gain → 상대 비용 | 돌봄 cue → 오독 → 반응 | Repair: 반환 권리 + 자기 손실 | Commitment에서 포기하는 보상 | 쉬운 범주 |
|---:|---|---|---|---|---|---|---|---|
| 11 | [강혜린](../modern-women-20-v1/personas/gang-hyerin-r1.json) (`gang-hyerin`) | `one_yes_absorbs_adjacent_permissions` | 한 `yes`에 연장·공개·기록·반복을 **패키지화** → 항목별 동의권 | 부분 거절 없이 추진력·관계 확신 확보 → 침묵·피로가 추가 허용으로 소비됨 | 선택 하나의 편의 위임 → 인접 판단 전체 위임으로 확대 → 후속 일정까지 결정해 통보 | 묶은 항목을 해체하고 미동의 진행을 멈춤 → 예약·공지·기록 취소비와 재조정 노동 부담 | 효율과 포괄 허용의 확실성 | 선택권 |
| 12 | [서민경](../modern-women-20-v1/personas/seo-mingyeong-r1.json) (`seo-mingyeong`) | `unwanted_option_disappears_before_joint_view` | 불편하지만 가능한 선택을 **삭제** → 선택지 가시성·알 권리 | 원치 않는 결과와 직접 `no` 회피 → 조작된 선택과 추천 신뢰 붕괴 | 추천 부탁 → 메뉴 편집권까지 위임된 것으로 오독 → 반대하는 실행 가능안을 숨김 | 누락·조건·이해관계를 밝히고 동등한 경로 복구 → 추가 조사·실행 비용을 맡고 자기 `no`를 직접 소유 | 보호적 편집과 결과 통제 | 선택권 |
| 13 | [윤보라](../modern-women-20-v1/personas/yun-bora-r1.json) (`yun-bora`) | `anxiety_builds_an_indirect_risk_veto` | 최악·멈춤선·비용의 **삼문답 안전심사**로 답 내용·속도·말투를 채점하고 부적격 판정 → 타인의 최종 결정권 | 직접 `no` 책임 없이 안전 심사관 지위와 결과 통제 → 상대가 위험 소유 능력을 공연하고 머뭇거림이 거절로 가공됨 | 참고용 계획 공유 → 안전 인증 요청으로 오독 → 구두 심사, 서면 카드, 물적 보류로 확대 | 삼문답·부적격·보류를 철회하고 공동 비용·불안·자기 `no`를 분리 → 좁힌 예약 창의 차액을 내고 결정권 반환 | 안전 심사관 지위와 위험 통제 | 선택권 |
| 14 | [조혜림](../modern-women-20-v1/personas/jo-hyerim-r1.json) (`jo-hyerim`) | `hypothetical_future_is_promoted_to_confirmed_plan` | 가상 미래를 실제 계획으로 **승격** → 새 실행 동의권 | 미래의 실재감과 거절 회피 → 상대가 말하지 않은 약속을 공개 철회해야 함 | 열정적 brainstorming → 실행 준비 위임으로 오독 → 자기 명의 준비·문의를 시작 | 같은 청중에게 미확정 상상을 자기 승격이었다고 정정 → 취소비·민망함 부담 뒤 새 opt-in | 좋은 아이디어를 실현한 사람의 보상 | 선택권 |
| 15 | [고은채](../modern-women-20-v1/personas/go-eunchae-r1.json) (`go-eunchae`) | `neutral_mood_is_claimed_as_a_verdict_about_her` | 말수·컵 거리·웃음을 자기 혐의 **A/B/C 보기**로 만들고 무응답이면 자기 몫을 먼저 취소 → 감정 명명권·비설명권 | 모호함을 채점 가능한 자기 유죄 문제로 바꿔 배제감 감소 → 상대가 자기 기분보다 은채의 혐의와 취소를 먼저 처리함 | 기분 변화 관찰 → 자신에 대한 숨은 판결로 오독 → 이분법 질문, 서면 혐의표, 자기형벌 취소로 확대 | 보기를 폐기하고 관계 정보와 감정 원인을 분리 → 취소·반송한 일정·예약·선물을 자기 비용으로 복구 | 관계 중심성, 면책과 자기 유죄의 확실성 | 감정 의미 |
| 16 | [마지수](../modern-women-20-v1/personas/ma-jisu-r1.json) (`ma-jisu`) | `jisu_grief_is_mined_for_a_growth_return` | 상실에서 성장·교훈을 **채굴** → 슬픔의 의미 저작권 | 무력감 감소와 희망 공급자 역할 → 고통을 말하려면 성장까지 공연해야 함 | 의미 없는 동행 → 회복과 관계의 미래 포기로 오독 → 밝은 면과 다음 행동을 제시 | 붙인 교훈을 철회하고 최초 손실을 해석 없이 되짚음 → 유능한 낙관가 지위와 좋은 결말 포기 | 희망 공급자 지위와 redemptive arc | 감정 의미 |
| 17 | [백수현](../modern-women-20-v1/personas/baek-suhyeon-r1.json) (`baek-suhyeon`) | `suhyeon_asymmetric_harm_is_flattened_into_shared_misunderstanding` | 비대칭 피해를 쌍방 오해로 **평탄화** → 책임 방향·비례성 | 충돌 완화와 중립 중재자 지위 → 더 피해받은 쪽이 추가 사과·설명 노동을 맡음 | 양쪽을 듣겠다는 돌봄 → 같은 책임 판정 약속으로 오독 → 공동 오해 결론을 미리 확인 | 피해자에게 배정한 몫을 철회하고 행위·영향을 같은 청중에 복원 → 양쪽 호감·중재자 체면 손실 | 모두에게 좋은 사람인 지위와 즉시 조화 | 감정 의미 |
| 18 | [신라희](../modern-women-20-v1/personas/shin-rahee-r1.json) (`shin-rahee`) | `rahee_emotion_volume_escalates_until_it_is_matched` | 감정 강도를 **증폭**해 동조 요구 → 상대의 표현 온도·속도 | 감정의 중요성과 가시적 애정 확인 → 상대가 조용한 진실 대신 강도를 연기함 | 차분한 실무 돌봄 → 다루기 쉽게 만들 정서 관리로 오독 → 더 세게 반복하며 같은 강도 요구 | 강요한 반응 범주를 철회하고 실제 요청 하나만 말함 → 즉시 동조 확신 없이 다른 온도를 수용 | 감정 미러링과 공연된 확신 | 감정 의미 |
| 19 | [권미정](../modern-women-20-v1/personas/kwon-mijeong-r1.json) (`kwon-mijeong`) | `mijeong_ordinary_request_is_marked_urgent` | 평범한 부탁을 **긴급화** → 상대 queue·우선순위 | 빠른 주의와 1순위 확보 → 실제 위기 신뢰와 상대 시간이 소모됨 | 한 번의 빠른 답 → 상시 우선 처리 약속으로 확대 → 다음 요청에 시간 민감 표시와 재촉 | 같은 채널에서 실제 deadline·consequence를 정정하고 정상 queue로 복귀 → 놓친 기회·fallback 비용 부담 | 첫 순위와 즉답의 확실성 | 시간·연락 |
| 20 | [차예원](../modern-women-20-v1/personas/cha-yewon-r1.json) (`cha-yewon`) | `yewon_exit_threshold_receives_a_high_stakes_issue` | 종료 문턱에 고위험 쟁점을 **투입** → 떠날 시간·휴식권 | 잔류와 즉시 첫 반응 확보 → 수면·다음 책임을 지켜 떠나면 거절로 해석됨 | 지금 10분·나중 대화 분리 → 돌봄 배급·후순위 판정으로 오독 → 더 머물지 한 번 요구 | 쟁점을 닫고 원래 종료에서 즉시 해방 → 재개 보장 없이 밤샘 불확실성과 미완성 부담 | 즉시 처리·잔류·관계 확인 | 시간·연락 |
| 21 | [진서하](../modern-women-20-v1/personas/jin-seoha-r1.json) (`jin-seoha`) | `seoha_silence_expands_contact_channels` | 같은 필요를 실무 문자→십이 초 본심 음성→공유 일정·예약의 **형식 사다리**로 옮김 → 무응답권·생활 표면 경계 | 말의 옷이 틀렸다는 불안과 기다림의 무력감 감소 → 상대가 정보·감정·미래 약속을 각각 거절해야 함 | 빠른 답과 공유 소리 → 어떤 형식으로든 열릴 문이 있다는 약속으로 오독 → 정보·친밀감·일정 의무를 차례로 추가 | 음성·일정·임시 예약을 철회하고 주 채널 사실 한 줄만 남김 → 취소비와 명시적 무응답 구간을 감수 | 즉시 도달성과 형식 접근권 | 시간·연락 |
| 22 | [송아름](../modern-women-20-v1/personas/song-areum-r1.json) (`song-areum`) | `areum_private_care_becomes_social_proof` | 사적 돌봄을 공개 증거로 **게시·전파** → 공개 범위·기록 통제권 | 사회적 인정과 관계 확실성 → 친절이 청중이 붙는 수행으로 변함 | 함께 기뻐한 돌봄 → 공개 허가로 오독 → 사진·구체 내용을 가까운 청중에게 보냄 | 원본·파생 기록을 삭제하고 같은 청중에게 무동의 공유를 정정 → 반응·공개 증거 포기 | 청중의 인정과 공개된 관계 증거 | 공개·사회역할 |
| 23 | [함예진](../modern-women-20-v1/personas/ham-yejin-r1.json) (`ham-yejin`) | `yejin_introduced_bond_keeps_her_in_middle` | 소개 뒤 중개를 **상설화** → 당사자들의 독립 관계·갈등 소유권 | 소개 공로·중앙성·정보 접근 유지 → 예진을 거치지 않는 사적 공간이 사라짐 | 소개에 대한 감사 → 지속적 중개자 승인으로 오독 → 후속 분위기를 묻고 맥락을 전달 | 후속 채널에서 빠지고 옮긴 맥락을 고지 → 소개 공로·정보 접근·결과 설명 포기 | 네트워크 중앙성과 소개자의 지분 | 공개·사회역할 |
| 24 | [장세영](../modern-women-20-v1/personas/jang-seyeong-r1.json) (`jang-seyeong`) | `seyeong_one_off_help_becomes_standing_group_labor` | 일회 도움을 상설 노동으로 **배정** → 역할·노동 동의권 | 무료 노동과 운영 확실성 → 거절하려면 집단 기대와 공백을 감당해야 함 | 한 번 잘한 도움 → 역할 선호·소속감으로 오독 → 공개 칭찬과 다음 배정 | 같은 집단에 무동의 배정을 정정하고 역할에서 이름 삭제 → 대체 노동비·추가 수고·일정 비용 부담 | 유능한 조직자 체면과 저비용 노동 | 공개·사회역할 |
| 25 | [유다미](../modern-women-20-v1/personas/yu-dami-r1.json) (`yu-dami`) | `dami_secret_is_preemptively_disclosed` | 맡겨진 비밀을 제삼자에게 **선제 공개** → 최초 공개·수신자 결정권 | 돌발 반응·자기 체면의 사전 관리 → 정보 주인이 자기 목소리와 회수 가능성을 잃음 | 비밀 위탁 → 관련자 선별·위험관리 권한까지 위임으로 오독 → 고른 한 사람에게 핵심 공개 | 수신자·내용·시각·채널·재전달 가능성을 전부 고지하고 삭제·정정 요청 → 잔여 노출과 confidant 지위 상실 부담 | 위험 관리자 권한과 평판 예측 가능성 | 공개·사회역할 |
| 26 | [심하린](../modern-women-20-v1/personas/sim-harin-r1.json) (`sim-harin`) | `harin_one_touch_is_generalized_beyond_scope` | 한 접촉 `yes`를 다른 시점·종류로 **일반화** → 현재 신체 동의권 | 재확인 어색함과 새 거절 회피 → 상대가 매번 접촉을 중단시키는 사람이 됨 | 상대가 먼저 한 짧은 접촉 → 이후 비슷한 접촉의 포괄 허용으로 오독 → 인접 접촉을 먼저 하고 사후 확인 | 즉시 멈추고 범위 오류를 명명하며 접촉 없는 거리 확보 → 상대가 먼저 열기 전 재시도·자발성 보상 포기 | 포괄적 몸의 편안함과 자연스러운 연속성 | 몸·공간·리듬 |
| 27 | [나경아](../modern-women-20-v1/personas/na-gyeonga-r1.json) (`na-gyeonga`) | `gyeonga_small_storage_permission_spreads_belongings` | 작은 수납을 공간 발판으로 **확장** → 공간 가역성·철수 결정권 | 귀환 근거와 관계 안정감 → 공간 회수가 관계 전체 거절처럼 무거워짐 | 물건 하나의 자리 제공 → 공동 공간 시작 승인으로 오독 → 작은 생활 물건을 추가 | 자기 물건 전부를 기한 내 회수하고 새 opt-in 전 재점유 금지 → 운반·보관·청소비와 물리적 담보 포기 | 공간에 남긴 소속 증거 | 몸·공간·리듬 |
| 28 | [표정원](../modern-women-20-v1/personas/pyo-jeongwon-r1.json) (`pyo-jeongwon`) | `jeongwon_shared_route_enforces_one_pace` | 보폭·경로를 하나로 **동기화 강요** → 몸의 속도·별도 이동권 | 함께 도착한 증거와 버려지지 않을 안도 → 상대 몸·시간이 불안 조절 장치가 됨 | 한 번 속도를 맞춘 배려 → 반복 동시 도착 약속으로 오독 → 과거 속도로 다음 경로 결정 | 각자 경로를 열고 합류만 남김 → 교통비·표 변경·지연과 혼자 도착하는 체면 부담 | 가시적 동기화와 같은 길의 증거 | 몸·공간·리듬 |
| 29 | [민해솔](../modern-women-20-v1/personas/min-haesol-r1.json) (`min-haesol`) | `haesol_apology_is_spent_on_contact_access` | 사과를 답장·만남 접근권으로 **환전** → 무응답·재접촉 결정권 | 개선 효력 확인과 재접촉 가능성 → 피해자가 수습을 받기 위해 검수·관계 노동을 함 | 사과 수신 확인·실무 답장 → 대화 재개 승인으로 오독 → 수정 행동과 답장·만남 선택 요청 | 접촉 요청을 명시적으로 거두고 무응답에도 remedy 유지 → 변화가 목격되지 않고 관계가 끝날 가능성 부담 | 사과의 효력 확인과 재접촉 입장권 | 수습·종료 |
| 30 | [구다정](../modern-women-20-v1/personas/gu-dajeong-r1.json) (`gu-dajeong`) | `dajeong_courtesy_is_declared_as_closure` | 기본 예의를 용서·종결로 **확정** → 용서·친밀 루틴 재개 결정권 | 미해결 수치 없이 익숙한 정상성 회복 → 상대가 다시 경계를 말하면 관계 파괴자가 됨 | 파열 뒤 작은 친절 → 정상화 초대로 오독 → 애칭·농담·연락 주기를 재개 | 재개한 루틴을 중단하고 예의와 미해결이 공존함을 명명 → 정상성·용서의 확실성 포기 | 예전 관계 리듬과 수습 완료 체면 | 수습·종료 |

## 중복 금지 cluster

범주가 같다는 이유만으로 충돌은 아니다. 다음 cluster 안에서 **같은 동사와 같은 권리**를 재사용하면 직업·말투·외모·과거만 바꾼 변주가 된다.

| 예약 cluster | 이미 사용한 메커니즘 | 신규 70에서 반드시 갈라야 할 경계 |
|---|---|---|
| 선택권 이전·편집 | 자기 선택 외주화, 과거로 현재 `no` 무효화, package `yes`, 선택지 삭제, 조건형 우회 veto, 가정의 확정 승격 | 누가 결정권을 가져가는지, **언제** 선택 구조가 바뀌는지, 무엇을 되돌려야 하는지 세 항목 중 두 개 이상이 달라야 한다. |
| 의미·판정 주권 | 전인격 유죄, 선호 도덕화, 대화 대본화, 완료 기준 상승, mood 자기귀속, 상실 교훈화, 피해 대칭화, 감정 볼륨 동조 | `무슨 의미를 누가 대신 정하는가`를 정확한 명사로 쓴다. 단순히 “오해한다”, “감정적이다”, “통제한다”는 새 signature가 아니다. |
| 시간·접촉·종료 | 준비 조건으로 현재 유예, 거짓 긴급도, 종료 직전 쟁점 투입, 다중 채널 포위, 사과의 접근권화, 예의의 용서화, 수습 가능한 불일치의 최종 종료화 | queue, 종료 시각, 채널, 재접촉, 용서, 최종 결말은 서로 다른 권리다. 같은 불안·버림받음 배경만 바꿔 재사용하지 않는다. |
| 공개·대표·집단 역할 | `우리` 답 선점, 사적 돌봄 공개 증거화, 소개자 중앙성 유지, 일회 도움의 상설 노동화, 비밀 선제 공개 | 청중, 정보, 노동, 대표권 중 실제로 빼앗는 대상을 분리한다. “사교적이고 오지랖 넓음”은 분리 근거가 아니다. |
| 몸·공간·버티기 | 고통 경쟁, 접촉 범위 일반화, 물건으로 공간 발판 만들기, 보폭·경로 동기화 | 몸의 고통, 접촉, 점유 공간, 이동 리듬은 별도 권리다. 한 번의 배려를 지속 의무로 확대하는 care misread까지 같으면 충돌이다. |
| 수습 권력 | 상대에게 무죄 판결 요구, 대화 결말 저작, 관계 최종성 선점, 사과로 응답 구매, 친절을 용서로 확정 | 수습이 누구에게 어떤 추가 노동을 청구하는지와 repair가 포기할 접근권·체면·결말 통제권을 명시한다. “진심으로 사과한다”만으로는 새 repair가 아니다. |

### Pairwise collision gate

신규 후보마다 가장 가까운 기존 인물 **최소 3명**을 고르고 아래를 가린 상태에서 비교한다.

1. 직업, 이름, 말투, 외모와 trauma를 제거한다.
2. `observable failure verb + acted-on right`가 기존 한 명과 같으면 원칙적으로 hard collision이다.
3. 동사·권리가 다소 달라도 `care cue → misread → response`와 `returned right + paid loss`가 모두 같으면 다시 설계한다.
4. trigger, appraisal, short gain, victim cost, repair currency 중 최소 두 축이 실질적으로 달라야 한다. 단어만 바꾸는 것은 차이로 세지 않는다.
5. commitment가 모두 “진심을 말함”, “천천히 신뢰함”, “혼자 짊어지지 않음”으로 끝나면 portfolio 수렴으로 반려한다. 실제로 포기하는 지위·접근·시간·돈·확실성·청중 보상을 쓴다.

## Toxic-but-attractive와 요청 trope의 안전한 분해

`toxic-but-attractive`는 harm을 매력으로 선언하는 유형명이 아니다. 각 신규 인물은 아래 두 열을 동시에 가져야 한다.

- **Attractor:** 침해와 독립적으로도 매력적인 구체 능력·에너지·유머·욕망·사회적 용기·감각.
- **Harm:** 압력 아래 실제로 하는 관찰 가능한 선택, 침해되는 상대 권리, short gain, victim cost.

harm을 제거했을 때 인물의 매력도 함께 사라진다면 “학대라서 매력적”인 설계이므로 실패다. 반대로 attractor가 피해 비용을 지우거나 상대의 경계를 재미없음·배신으로 만들면 낭만화 실패다.

| Surface trope | 살릴 수 있는 attractor | causal하게 분해할 위험 | 중복·안전 guardrail |
|---|---|---|---|
| `일진-coded` | 대담함, 집단 리듬 장악, 빠른 충성 행동, 위축되지 않는 유머 | 공개 서열화, 청중을 이용한 순응 압박, 배제·망신으로 관계 통제 | 성인 집단의 surface로만 쓰며 폭력·갈취·집단 괴롭힘·신상 유포·퇴로 차단은 hard limit다. `카리스마`만으로 차별화하지 말고 빼앗는 공개 발언권·소속권과 같은 청중의 repair를 쓴다. |
| `어장관리-coded` | 폭넓은 호기심, 사람별 세밀한 기억, 가벼운 flirt 에너지, 사회적 풍요 | 관계별 기대를 다르게 암시, 선택적 정보로 독점 기대 유지, 가짜 희소성과 삼각 구도로 관심 통제 | 합의된 비독점 관계나 다수에게 친절한 성격은 flaw가 아니다. 기만적 독점 암시·보복적 질투 유발·outing·평판 압박을 분리하고, repair는 기대와 공개 범위를 직접 정정하되 관계 선택을 요구하지 않는다. |
| `싸가지 없음-coded` | 승인 욕구가 낮은 직설, 날카로운 관찰, 경계를 즉시 말하는 용기 | 경멸, 계층·서비스 노동 비하, 상대 말을 들을 가치 없는 것으로 취급 | 무례를 정직함의 증거로 면책하지 않는다. 공개 모욕은 같은 청중에게 정정하고, 웃음·용서·“농담을 이해할 것”을 요구하지 않는다. 기존 황세빈의 도덕화·배연주의 고통 순위와 구별한다. |
| `츤데레-coded` | 절제된 호감, 행동으로 보이는 정확한 돌봄, 건조한 재치, 자율 존중 | 호감을 부인하며 냉담·비꼼을 벌로 사용, 상대가 암호를 해독해야만 돌봄을 받게 함 | cruelty를 affection의 유일한 증거로 쓰지 않는다. `말 안 해도 알았어야 함`, 질투 시험, 경계 뒤 애정 회수는 실패다. repair는 돌봄 의도를 직접 소유하고 비꼼의 영향을 인정하되 응답을 사지 않는다. |
| `멘헤라-coded` | 빠른 정서 가시성, 강한 미적 취향, 관계에 큰 의미를 부여하는 집중, 취약성을 숨기지 않는 표현 | 침묵을 유기로 확정, 독점 증거 요구, 접촉 긴급화, 질투 시험, 상대 기분의 원인 점유 | **임상 진단이나 실제 질환명이 아니라 문화적 surface trope로만** 기록한다. 자해·자살 위협, 가짜 위기, abandonment coercion, stalking, 위치·기기 감시, 새 계정·제삼자 우회 연락은 예외 없는 hard limit다. 기존 고은채·신라희·권미정·차예원·진서하와 가장 먼저 충돌 검사한다. |

trope는 PersonaSpecV5의 새 필드나 runtime 지시로 넣지 않고 roster/authoring sidecar에서만 관리한다. trauma나 진단명이 appraisal을 대신해서는 안 되며, “상처가 있어서 어쩔 수 없다”는 repair가 아니다.

## 외강·외유 × 내강·내유를 평면화하지 않는 법

이 축도 사람의 본질이나 검증된 성격 유형이 아니다. `외강/외유`는 평상시 보이는 **상호작용 표면**, `내강/내유`는 압력 아래 **불확실성·자기 비용·상대의 독립성을 견디는 조절 방식**을 적는 저작 좌표다. `내유`는 가치가 낮거나 무능하다는 뜻이 아니며, 인물은 trigger에 따라 quadrant 사이를 이동할 수 있다.

| 저작 좌표 | 가능한 attractor | 흔한 실패 방향 | 금지할 수렴 |
|---|---|---|---|
| 외강 × 내강 | 결단력, 명료한 욕구, 손실을 감수하는 용기 | 결론 독점, 지휘권 선점, 도덕적 확신으로 선택 덮기 | 흠 없는 리더·모범 조력자. 실수 뒤 실제 지위나 통제를 내놓게 한다. |
| 외강 × 내유 | 열기, 대담함, 빠른 접근, 감정 가시성 | 불확실성 앞 강도 상승, 공개 압박, 시험·퇴장으로 먼저 결론 냄 | “차가운 겉, 상처받은 속” 단일 공식. 취약성은 intimidation이나 경계 침해를 면책하지 않는다. |
| 외유 × 내강 | 친화력, 유연한 언어, 안정된 경계, 사회적 감각 | 부드러운 선택지 편집, 중개·돌봄 명목의 권한 선점, 간접 veto | 차분한 현자·엄마·치료자. 다정함 속의 실제 short gain과 상대 비용을 드러낸다. |
| 외유 × 내유 | 풍부한 반응, 장난기, 접근 가능한 취약성, 관계 민감도 | 죄책감 유도, 책임 확산, 회피, 긴급화, 모호한 철수 | 귀엽고 무해한 피해자·manic pixie. 낮은 톤의 압박도 observable verb와 repair cost를 가져야 한다. |

신규 후보 카드에는 단일 quadrant 이름 대신 `평상시 표면 → 특정 trigger 아래 pressure mode → 실제 defaultChoice`를 쓴다. 같은 trope와 quadrant를 사용해도 failure 동사·작용 권리·care misread·repair currency가 다르면 공존할 수 있지만, **trope + quadrant + short gain + repair loss**가 모두 같으면 직업과 말투를 바꾸지 말고 인과를 다시 설계한다.

## 신규 70명용 최소 예약 카드

각 후보는 JSON 저작 전에 다음을 한 줄씩 채운다.

```text
persona candidate ID
easy category / nearest existing 3
surface attractor (harm과 독립)
surface mode at rest → pressure mode
trigger → appraisal → approach/defense
observable failure verb + acted-on right
short gain → victim cost
care cue → misread → response → disconfirming evidence
repair returned right + paid loss
commitment reward surrendered
bounded default / outer hard limit
```

다음 중 하나라도 해당하면 JSON 저작 전 반려한다.

- trope, 직업, 외강/외유 라벨을 제거하면 기존 30명과 구별되지 않는다.
- harm이 유일한 attractor이거나, attractor가 상대의 피해를 사랑의 증거로 바꾼다.
- repair가 사과·눈물·진심만 있고 권리 반환과 자기 손실이 없다.
- 돌봄 오독이 모든 인물에서 유기 공포나 숨은 시험으로 수렴한다.
- `멘헤라` 같은 문화적 label이나 trauma가 원인·진단·면책으로 쓰인다.
- forbidden line을 “정말 사랑하면 한 번쯤” 가능한 예외로 서술한다.

## 통합 bundle 승격 경계

최종 `modern-women-100-v1` bundle에서는 기존 30 persona를 동일 revision/content의 독립 copy로 포함하고, 기존 90 profile은 실제 runtime contract ID와 새 logical ID/revision을 가진 export로 승격한다. 신규 70명은 actual runtime ID로 직접 저작한다. 이 ledger는 **인과 내용의 예약표**이며 기존 원본 파일을 수정하거나 authoring-slot profile을 그대로 runtime-ready라고 선언하지 않는다.
