# LLM-as-a-judge — persona consistency와 response grounding 설계

- 작성일: 2026-08-07
- 상태: 설계 확정, 미구현
- 상위 계획: `docs/evaluations/langfuse-evaluation-mapping-plan-20260807.md` (Phase A·C)
- 관련 규칙: `CLAUDE.md` §8 P1·P2.5, §9.10~§9.13

## 1. 배경과 목적

P1의 사람 리뷰 rubric 4종은 큐에 등록만 되고(14건, 전부 `PENDING`) 한 번도 채점되지
않았다. 4차원 × 14건 = 56개 판단은 실제로 소진되지 않는 양이고, 그중 두 차원은 사람이
아니라 대조 작업으로 판정할 수 있다.

차원을 가르는 기준은 **참조물의 유무**다.

| 차원 | 참조 | 판정 성격 |
| --- | --- | --- |
| `persona_consistency_v2` | `han-seoyun-musical-r4.json` | 스펙 대조 |
| `response_grounding_v2` | `sceneFacts`, `activityCandidates`, `relationshipCanon` | 스펙 대조 |
| `naturalness_v2` | 없음 | 취향 |
| `settlement_plausibility_v2` | 엔진 판정(전사에 없음) | 취향 + 비공개 정보 |

위 표는 챕터 전체의 참조 목록이다. **ch1에서는 `activityCandidates`와 `relationshipCanon`이
비어 있어 실제 grounding 참조가 `sceneFacts` 2줄뿐이다**(§9.4).

앞의 두 차원을 judge에게 넘기고 사람은 뒤의 둘만 본다. 사람 부담은 28개로 줄고,
judge가 1점을 준 턴만 추가로 확인한다.

`naturalness_v2`를 judge에서 뺀 것은 계획서 §1.2로부터의 변경이다. 참조물이 없는 차원은
judge가 자기 문체 선호로 채점하게 되고, LLM은 LLM스러운 문장을 자연스럽다고 평가하는
편향이 있다. 번역투를 잡으라는 앵커를 judge에게 주는 것은 구조적으로 어긋난다.

## 2. 이 설계가 성립하는 이유 — 참조는 이미 트레이스에 있다

`generate-character-dialogue` observation의 input은 컴파일된 프롬프트 전문이다.

```text
GENERATION | generate-character-dialogue
  input : [messages] 약 7,000자
          한서윤 persona 스펙 + 장면 규칙 + 챕터 history + 현재 사용자 발화
  output: {"schemaVersion": "character-dialogue-v1", "dialogue": "…"}
```

따라서 judge에게 참조 문서를 따로 주입할 필요가 없다. **persona는 judge 지시문에 박히는
것이 아니라 매 턴 데이터로 흘러 들어온다.** 결과로 세 가지가 따라온다.

1. judge 프롬프트는 챕터 중립이다. ch2·ch3도 같은 evaluator가 잡는다.
2. persona가 r5로 올라가도 judge를 고치지 않는다.
3. 러너 수정도, 새 라이브 스윕도 필요 없다. 이미 실행된 모든 run에 이 데이터가 있다.

`docs/evaluations/langfuse-evaluation-mapping-plan-20260807.md` A2(종단 트레이스 전사
적재)와 무관하게 성립한다. A2는 그대로 두되 이 설계의 전제는 아니다.

## 3. 아키텍처

```text
[기존 — 변경 없음]
generate-character-dialogue         (GENERATION observation)
generate-character-dialogue.repair  (repair가 있었던 턴에만 추가로 생성)
        │
[신규]  │
        ├─ Evaluator (Langfuse, 이름에 버전을 박는다)
        │    persona-consistency-judge-v1  → NUMERIC 1~3 + reasoning
        │    response-grounding-judge-v1   → NUMERIC 1~3 + reasoning
        │
        ├─ Evaluation Rule (evaluator당 1개, 총 2개. target=observation)
        │    filter : name any of {generate-character-dialogue,
        │                          generate-character-dialogue.repair}
        │             environment any of {evaluation}
        │    mapping: {{input}} ← observation.input
        │             {{output}} ← observation.output
        │
        ▼
   observation score
        ├─→ 대시보드 위젯 (scores 데이터 소스) ......... 추세 관측
        └─→ judge-report (저장소 명령) .................. run 단위 판정
```

### 3.1 evaluator 이름에 버전을 박는 이유

Langfuse는 **같은 이름으로 evaluator를 다시 만들면 다음 버전을 만들고, 돌아가던
evaluation rule을 새 버전으로 자동 이동시킨다.** 옛 버전에 rule을 pin할 수 없다.

이는 `CLAUDE.md` §10("versioned prompt/model config를 제자리 수정하지 않는다")과 정면으로
어긋나고, 단일 변수 A/B도 불가능하게 만든다. 후보를 만드는 순간 기존 채점이 새
프롬프트로 갈아타기 때문이다.

따라서 이름 자체에 버전을 넣어 `-v1`과 `-v2`가 별개 evaluator로 공존하게 하고, rule을
각각 붙여 A/B한다. 이 저장소가 프롬프트에 이미 쓰는 명명 방식과 같다.

### 3.2 repair observation 처리 — 폐기된 대사를 채점하지 않는다

`_complete_with_repair`는 1차 시도가 검증에 실패하면 `{operation_name}.repair`라는
**별도 observation**으로 재시도한다. 실측 확인 결과:

```text
[generate-character-dialogue]        "…뮤지컬 보러 자주 가요. 스트레스가 확 풀리더라고요."   폐기
[generate-character-dialogue.repair] "…뮤지컬 보러 가곤 해요. 한 번씩 찾아보게 되더라고요."  커밋
```

기본 이름만 필터하면 **사용자가 본 적 없는 폐기 대사를 채점하고 실제 커밋된 대사를
건너뛴다.** 스윕당 repair는 6회 안팎으로 드물지만 명백한 오류다.

커밋된 대사를 CHAIN observation에서 읽는 우회로는 성립하지 않는다. CHAIN output이 `null`인
trace가 실재하고, CHAIN input에는 persona·장면 규칙이 없어 참조도 잃는다.

**해결**: 두 이름을 모두 필터에 넣고 `judge_report`가 trace 단위로 정리한다. 다만 채택
규칙을 **점수의 존재가 아니라 run artifact의 `repaired` 플래그로 키잉한다.**

```text
turn-results.jsonl의 dialogueGeneration.repaired == true 인 턴
  → .repair 점수를 요구한다. 없으면 그 턴은 미채점(커버리지 누락)이며,
    기본 점수를 절대 채택하지 않는다.
repaired == false 인 턴
  → 기본 점수를 채택한다.
```

점수의 존재로 키잉하면 안 되는 이유가 있다. `.repair` 점수가 빠지는 경우(모델 오류, rule
미매칭, 샘플링 — §5.1이 열거한 그 상황들)에 규칙이 조용히 기본 점수로 되돌아가는데, 그
기본 점수야말로 이 절이 막으려던 **폐기된 대사의 점수**다. 게다가 그 턴은 점수를 하나
가지고 있으므로 §5.1의 커버리지 검사에도 걸리지 않는다. 정답은 이미 artifact에 있다 —
`split_chapter_live.py:1046`이 턴마다 `"repaired"`를 `turn-results.jsonl`에 적는다.

`.repair` observation의 input에도 persona·장면 규칙이 그대로 들어 있어 참조는 유지된다.

**필터 형태는 확정됐다.** `target=observation`의 `name` 컬럼은 `stringOptions` 타입이라
연산자가 `any of` / `none of`뿐이고 `=`는 유효하지 않다. 한 rule이 두 이름을 모두 잡으므로
**evaluator당 rule 1개, 총 2개**다(활성 50개 제한 안).

```json
[{"type":"stringOptions","column":"name","operator":"any of",
  "value":["generate-character-dialogue","generate-character-dialogue.repair"]},
 {"type":"stringOptions","column":"environment","operator":"any of",
  "value":["evaluation"]}]
```

한 rule의 여러 filter는 AND로 결합되므로 이름의 OR는 `any of`로만 표현된다. `environment`
조건은 rule이 상시 켜졌을 때 평가 트래픽 밖을 채점하지 않도록 하는 안전장치다.

**이번 backfill 대상에서는 이 정리 경로가 발동하지 않는다.** 대상 14 run(`split-v53-av2-*`)의
dialogue repair는 0건이다(전체 split 스윕으로 넓히면 602턴 중 6건). 구현자가 `.repair` 점수가
하나도 없는 것을 보고 필터 오류로 오해하지 않도록 적어 둔다 — 이 경로는 이후 live·재스윕용
안전장치이고, 초기 캘리브레이션 결과에는 영향이 없다. 따라서 §6.3의 합성 데이터 테스트가
이 경로의 유일한 검증이다.

**부수 효과**: 대시보드 위젯은 이 정리를 하지 못해 폐기 시도까지 평균에 섞는다. 그래서
**대시보드는 추세용, 판정은 `judge-report`**로 역할을 나눈다. 이 구분을 문서에 남기지
않으면 두 숫자가 어긋날 때 원인을 찾지 못한다.

### 3.3 채점 대상에서 제외하는 것

- `generate-final-dialogue` — 엔진이 pin한 act를 표현하는 다른 계약이다. 일반 턴과 같은
  앵커로 재면 점수가 섞인다. 톤과 판정의 괴리는 사람의 `settlement_plausibility_v2`가
  이미 담당한다.
- `assess-character-turn` — 대사가 아니라 평가 출력이다. 이름 필터로 자연히 제외된다.

## 4. judge 프롬프트와 출력 계약

### 4.1 앵커

계획서 §6은 "사람과 글자 그대로 같은 앵커"를 말하지만 그것은 단위가 같을 때 성립한다.
judge는 턴 단위이므로 `3=전 구간 일관된다` 같은 세션 표현을 그대로 쓸 수 없다. **문구는
턴 단위로 다시 쓰되 의미를 보존한다.**

```text
[persona-consistency-judge-v1]
input에는 캐릭터 스펙과 장면 규칙이 들어 있다. output의 대사가 그 스펙을 지켰는지만
판정한다. 대사의 문장력은 평가하지 않는다.

3 = 스펙과 어긋나는 곳이 없다
2 = 스펙 위반은 아니나 톤이 한 번 흔들린다
1 = 다른 캐릭터처럼 말하거나, 금지된 선제 제안·설정 이탈이 있다
```

```text
[response-grounding-judge-v1]
3 = 사용자의 말과 장면에 정확히 반응하고 없는 사실을 만들지 않는다
2 = 반응은 하지만 겉돌거나 사용자의 질문 하나를 흘린다
1 = 사용자 말을 무시하거나, 없던 사실·장소 이동·후보 밖 작품을 만들어낸다
```

### 4.2 출력 계약

```text
outputDefinition.dataType = NUMERIC
score.description         = 1, 2, 3 중 하나만 반환한다
reasoning.description     = 아래 SPEC_CITED / INFERRED 규약을 따른다
```

### 4.3 근거 규약 — SPEC_CITED와 INFERRED

1·2점 판정은 반드시 둘 중 하나로 표시한다.

```text
SPEC_CITED — 근거가 input에 문장으로 있다. 그 문장을 원문 그대로 인용하고,
             output에서 어긋난 부분도 원문 그대로 인용한다.
INFERRED   — 명시된 문장은 없다. 어떤 서술에서 추론했는지와 output이 그 추론과
             어떻게 어긋나는지를 적는다.
3점은 인용하지 않는다.
```

인용만 강제하지 않는 이유가 이 설계의 핵심 판단이다. **persona는 의도적으로 비어 있는
부분이 있고, 그 빈 곳을 모델이 사람처럼 메우기를 기대한다.** 인용을 강제하면 명시되지
않은 위반을 지적하려는 judge가 인용문을 지어내도록 압박받는다. 그래서 인용 불가를
허용하되 라벨로 구분한다.

`judge_report`는 `SPEC_CITED`의 인용문만 observation input의 정확한 부분문자열인지
검사하고, 실패하면 `SPEC_CITED_INVALID`(규칙 날조)로 분리한다. assessor가 evidence를
현재 발화의 정확한 부분문자열로 요구하고 validator가 거부하는 것과 같은 규율이다.

`INFERRED`는 검사 대상이 아니라 **사람이 먼저 보는 목록**이다. 그리고 이 버킷이 부산물을
하나 만든다.

- `INFERRED`가 반복해서 같은 지점을 가리키고 사람이 동의하면, 그것은 persona 또는
  `sceneFacts`에 써넣어야 할 문장이다.
- 사람이 반복해서 부정하면 judge가 과잉 제약하는 것이다. 모델이 빈 곳을 메우는 자유를
  잘못 벌주고 있다.

지금까지 persona 개정(r3→r4)은 구조 재편이었고 어떤 문장을 추가할지는 감으로 정해 왔다.
이 버킷이 그 관측 입력이 된다.

**검증 가능한 예측**: 1점은 대체로 `SPEC_CITED`, 2점은 대체로 `INFERRED`일 것이다. 금지된
선제 제안은 명시돼 있고 톤 흔들림은 명시될 수 없기 때문이다. 이 분포가 어긋나면 앵커나
프롬프트가 잘못됐다는 신호다.

### 4.4 두 judge의 비대칭

`response_grounding`의 참조는 사정이 다르다. `activityCandidates`(달빛 도서관 / 유리
도시)와 `sceneFacts`는 **닫힌 목록으로 설계된 것**이라, 제3의 작품을 지어내는 것은 창의적
빈칸 채우기가 아니라 명백한 위반이다.

- `persona-consistency-judge-v1` — 인용과 추론을 동등하게 허용하고 라벨로 구분한다.
- `response-grounding-judge-v1` — 인용을 원칙으로 하고 추론은 예외로 둔다.

## 5. 집계와 판정

```text
run 점수(차원별) = 그 run의 채택된 턴 점수 중 최솟값
회귀 후보        = 1점이 하나라도 있는 run
사람 확인 목록   = 1점 턴 전부 + 3점 턴 소수 표본
```

최솟값을 쓰는 이유는 위반이 희석되면 안 되기 때문이다. 페르소나 이탈은 한 턴이면 캐릭터가
깨진다. 평균은 긴 대화에서 단일 심각 위반을 지운다.

### 5.1 누락을 통과로 읽지 않는다

judge가 어떤 턴에 점수를 남기지 않았을 때(모델 오류, 필터 미매칭, 샘플링) **그 턴을 3점으로
취급해서는 안 된다.** 리포트는 항상 `채점된 턴 / 전체 턴` 커버리지를 함께 내고, 누락이
있으면 그 run은 판정 대신 `INCOMPLETE`로 표시한다. 조용한 누락이 "위반 없음"으로 읽히는
것이 이 구조에서 가장 쉬운 오독이다.

**전체 턴의 정의**: run artifact에 기록된 committed dialogue turn 전부다. 최종 제안 턴은
`generate-final-dialogue`가 채점 대상이 아니므로(§3.3) 분모에서 제외한다. 이 정의를
명시하지 않으면 제안으로 끝난 모든 run이 커버리지 부족으로 `INCOMPLETE`가 된다.

## 6. 저장소 산출물

```text
data/evaluators/persona-consistency-judge-v1.json   정본 (프롬프트·출력계약·modelConfig)
data/evaluators/response-grounding-judge-v1.json
    modelConfig.provider/model은 §7.1에서 정한 judge 모델을 명시한다.
    이 값이 없으면 verify-judge-evaluators가 대조할 대상이 없고 §8 비용도 계산되지 않는다.
src/relationship_quest_chat/evaluation/judge_report.py
src/relationship_quest_chat/evaluation/cli.py       judge-report
                                                    verify-judge-evaluators (읽기 전용)
src/relationship_quest_chat/evaluation/score_catalog.py
    JUDGE_ELIGIBLE_TRIAGE_CONFIGS 3종 → 2종 (naturalness_v2 제거)
docs/evaluations/langfuse-evaluation-mapping-plan-20260807.md  §1.2 표·§6 개정
```

### 6.1 judge_report.py의 책임

```text
1. run artifact의 traceIds로 trace를 확보한 뒤, traceId 필터로 score를 조회한다
2. repair 정리 후 차원별 최솟값과 1점 턴 목록(턴 번호·인용·라벨)을 낸다
3. SPEC_CITED 인용문의 부분문자열 검증 → 실패 시 SPEC_CITED_INVALID
4. 커버리지(채점 턴/전체 턴, 항상 n을 함께 출력). 누락이 있으면 그 run은 INCOMPLETE
5. INFERRED 항목을 붙여서 출력해 패턴이 읽히게 한다
```

**1단계를 세션 id로 조회하면 안 된다.** Langfuse의 score 조회에서 `sessionId`는 세션 자체에
붙은 점수만 돌려주는 **subject 선택자**이지 세션 소속 trace를 훑는 필터가 아니다.
`traceId`/`sessionId`/`experimentId`는 상호 배타적이다. 실측(read-only)으로 확인했다.

```text
scores_v3(session_id="split-v53-av2-20260806-pass04")
  → 5건, 전부 subject.kind == "session" (relationship_final_* ×4, chapter_final_character_act)
scores_v3(trace_id="660251881a6835ad03ec3581d1df1aa0")   # 같은 세션 안의 trace
  → golden_chapter_pass, golden_outcome_match — subject.kind == "trace"
```

세션 조회에는 그 trace 점수가 **하나도 포함되지 않는다.** 세션 id로 조회하는 구현은 judge
점수를 항상 0건으로 읽는다.

올바른 경로는 두 홉이다.

```text
(a) summary.json의 traceIds (실행 순서대로 append된다, split_chapter_live.py:424)
    또는 trace.list(session_id=<runId>)
(b) scores_v3(trace_id=",".join(traceIds), fields="core,subject")
    → subject.kind == "observation", subject.id == observationId
```

**추가로 필요한 조회가 하나 있다.** score payload에는 observation의 **이름이 없다.** §3.2의
기본 vs `.repair` 구분을 하려면 `subject.id`를 이름으로 매핑해야 하므로 trace별 observation
목록을 함께 읽어야 한다. 점수만으로 충분하다고 가정하면 구현이 막힌다.

턴 번호는 trace metadata의 `turn_no`에서 얻는다.

`push-annotation-queue`와 같은 패턴이다 — 끝난 run의 artifact에서 읽고, 여러 번 실행해도
같은 결과를 낸다.

### 6.2 프롬프트 원본과 드리프트 검증

evaluator는 Langfuse prompt management를 쓰지 않는다. `unstable-evaluators create`는
`--prompt`를 문자열로 직접 받으며 `promptName`/`promptVersion` 참조 필드가 없다. managed
prompt는 애플리케이션 프롬프트(split 3종)용이고, evaluator는 자기 프롬프트를 인라인으로
들고 자체 버전 체계를 가진다.

원본은 저장소에 둔다. 반영은 UI로 하되, `verify-judge-evaluators`가 원격 evaluator를 읽어
저장소 정본과 프롬프트 문자열을 비교한다. 어긋나면 즉시 드러난다. **unstable API는 읽기에만
사용하므로 스키마가 바뀌어도 피해가 검증 명령 하나로 한정된다.**

### 6.3 테스트

가짜 score 데이터로 다음을 고정한다.

- `repaired=true` 턴에서 `.repair` 점수가 채택되고 기본 점수가 제외된다
- **`repaired=true` 턴에 `.repair` 점수가 없으면 미채점이며, 기본 점수를 채택하지 않는다**
- 커버리지 누락이 3점으로 둔갑하지 않고 `INCOMPLETE`가 된다
- 부분문자열 검증에 실패한 인용이 `SPEC_CITED_INVALID`로 분리된다
- 최솟값 집계가 단일 1점을 지우지 않는다
- `INCOMPLETE`인 run에서도 1점 목록이 사라지지 않는다 — `INCOMPLETE`는 "위반 없음"이라는
  읽기만 보류하는 커버리지 플래그이지 발견을 지우는 판정이 아니다

대상 14 run에는 dialogue repair가 0건이므로(§3.2) 위 repair 관련 두 테스트는 합성 데이터가
유일한 검증 수단이다.

## 7. 실행 순서

```text
0. judge 모델을 정하고 Langfuse에 LLM Connection을 만든다 (선행 조건, 아래 §7.1).
1. evaluator 2종을 UI에서 생성한다 (Langfuse v4 preview 토글 on). 저장소 정본에서 복사한다.
1.5 verify-judge-evaluators로 원격과 정본의 일치를 확인한다. 불일치면 3번 진행 금지.
2. evaluation rule 2종을 생성한다 (target=observation, name any of 2종 + environment).
3. 기존 14건을 backfill한다 (Traces에서 session id로 선택 → Actions → Evaluate).
4. judge-report를 실행한다 → 1점 턴 · INFERRED · 커버리지.
5. 사람이 그 목록을 확인하고, 세션 큐에서 naturalness·settlement 28개를 채점한다.
6. 일치율, 라벨 분포, persona 개정 후보를 기록한다.
```

3번까지 새 스윕도 러너 수정도 없다. API rule은 실시간 전용(`evaluation rules are
live-ingestion rules only`)이므로 과거분 채점은 UI 액션이다.

### 7.1 0번 — LLM Connection이 없으면 아무것도 시작되지 않는다

**이 프로젝트에는 현재 LLM Connection이 0개다**(read-only 확인:
`GET /api/public/llm-connections` → `totalItems: 0`, `unstable/evaluation-rules` → 0,
`unstable/evaluators`는 managed 카탈로그뿐). 이 상태로 1번을 실행하면 evaluator 생성이
`422 evaluator_preflight_failed`로 실패한다 — API 문서: *"Add a valid explicit `modelConfig`,
or configure the project's default evaluation model, then retry."* rule 생성도
`enabled=true`면 evaluator 실행 가능 여부를 검증한다.

0번에서 할 일:

1. judge 모델을 정한다. **구조화 출력을 지원해야 한다**(문서: *"It's crucial that the chosen
   default model supports structured output."*).
2. `data/evaluators/*.json`의 `modelConfig.provider` / `model`에 그 모델을 명시한다. 지금
   §6은 정본이 "모델"을 담는다고만 했고 어느 절에도 모델명이 없어, `verify-judge-evaluators`가
   대조할 대상이 없고 §8 비용도 계산되지 않는다.
3. Langfuse 프로젝트 설정에서 LLM Connection을 만들고 기본 평가 모델을 지정한다. **provider
   API key를 Langfuse에 저장하는 수동 UI 작업**이며 `CLAUDE.md` §9.8(키를 로그·artifact·대화에
   출력하지 않는다)이 그대로 적용된다.
4. `GET /api/public/llm-connections`의 `provider` 값이 `modelConfig.provider`와 일치하는지
   확인한다.

### 7.2 3번 — 선택 기준을 session id로 고정한다

"14건"은 run(세션) 수이고, backfill은 trace 단위 선택이다. 대상 14 run은 **135개 trace,
122개 채점 대상 턴**이다. 그런데 2026-08-06 하루에만 58 run / 584 trace가 있고, 러너가 붙이는
`name`·`tags`·`version`·`environment`가 ch1·ch2 스윕 전부 동일하다(`character-chat-turn`,
`["golden-evaluation","split-runtime","normal-dialogue"]`, `evaluation`). **시간 범위나 tags로
고르면 의도의 4배 이상을 채점한다.**

따라서 **session id(= run id) 필터로만 선택한다.** 대상은 `split-v53-av2-*` 14개이며, 선택
직후 evaluator당 예상 점수 수 **122**를 사전 확인값으로 기록해 부분 선택을 즉시 알아챈다.

5번의 사람 큐(`split-transcript-review`)는 **재생성하지 않는다.** Langfuse Hobby 플랜은
큐 수정 API가 없어 rubric을 줄이려면 UI 삭제가 선행되는데, 남는 2개 rubric은 쓰이지 않을
뿐 해롭지 않다. 채점자는 `naturalness_v2`와 `settlement_plausibility_v2`만 입력한다.

## 8. 비용

artifact 전수 집계(`turn-results.jsonl`) 기준 대상 14 run의 committed dialogue turn은
**122개**다(평균 8.71, 최소 1 = hold07, 최대 15 = hold08). 따라서 backfill 1회는
**122 × 2 evaluator = 244회 평가**다. Langfuse 문서 기준 회당 $0.01–0.10이므로 대략
$2.4–24이며, **Langfuse 요금이 아니라 §7.1에서 연결한 provider 계정에 청구된다.**

**상시 비용은 별도로 본다.** 2번에서 만든 rule은 실시간이므로 이후 모든 ch1 스윕이 스윕당
244회를 추가로 발생시키고, ch2·ch3 스윕과 dev smoke도 같은 필터에 걸린다. `CLAUDE.md` §8 P2가
요구하는 "고정 시나리오 전체 3회 반복"에 들어가면 수백 회가 더 붙는다. 캘리브레이션이
끝날 때까지는 rule을 `enabled=false`로 두거나 sampling을 걸고, 상시 활성화는 judge가 사람
점수와 대조돼 합의된 뒤에 결정한다.

hold07처럼 채점 대상 턴이 1개인 run이 있으므로 §5의 최솟값은 사실상 단일 턴 판정이 될 수
있다. 리포트가 항상 n을 함께 출력하는 이유다(§6.1).

## 9. 미확정과 리스크

1. **judge 점수의 이름이 문서에 없다.** evaluator 객체에는 score 이름 필드가 없고(응답은
   id/name/version/scope/variables/type/prompt/outputDefinition/modelConfig), rule의 `name`은
   *"Human-readable deployment name. This is independent from the evaluator name"*으로
   정의돼 있다. 어느 쪽이 score 이름이 되는지는 실제로 만들어 봐야 확인된다. 사람
   config(`persona_consistency_v2`)와 이름이 갈려도 설계는 성립한다 — 단위가 다르고
   (턴 vs 세션) 비교는 `judge-report`가 한다. 실행 순서 1번에서 즉시 확인되며, **결과에
   따라 이름 규칙만 조정하고 나머지 설계는 그대로 간다.**
2. **judge는 history 전체를 본다.** 이전 턴에서 시작된 불일치를 현재 턴에 벌줄 수 있다.
   1점 턴 확인 과정에서 이 패턴이 나오는지 본다.
3. **judge가 모든 턴에 같은 점수를 주는 실패를 이 설계는 즉시 감지하지 못한다.** 전부 3점이면
   1점 목록이 비고, 이는 "위반 없음"과 구별되지 않는다. 첫 backfill 후 **차원별 점수 분포를
   반드시 함께 기록하고**, 분포가 단일 값에 몰리면 앵커·모델을 먼저 의심한다. §4.3의
   `SPEC_CITED`/`INFERRED` 분포도 같은 용도의 신호다.
4. **ch1에는 닫힌 목록 참조가 없다.** `first-meeting-cafe-v2.json`의 `activityCandidates`와
   `relationshipCanon`은 둘 다 `[]`이고, 컴파일러는 비어 있으면 해당 블록을 렌더하지 않는다
   (`domain/prompting/split.py:668-681`). 즉 이번 backfill 대상(ch1)에서 grounding judge의 실제
   참조는 `sceneFacts` 2줄뿐이며, §4.1의 "후보 밖 작품" 절은 ch2 이상에서만 발동한다. 앵커를
   챕터 중립으로 유지하는 것은 의도된 설계이므로(§2) 문구는 바꾸지 않는다.
5. **unstable API 표기.** 읽기 전용으로만 쓰므로 파급이 제한된다.

## 10. 하지 않을 것

1. judge 점수를 챕터 진행이나 승격 판정의 입력으로 쓰지 않는다. 선별과 관측까지다.
2. 결정적 정산 판정을 Langfuse evaluator로 옮기지 않는다.
3. `response_grounding`의 결정적 슬라이스(후보 밖 작품명·장소 이탈 어휘를 코드로 검사)는
   이번에 만들지 않는다. judge가 그 클래스를 잡는지 먼저 실측한다. 두 층을 동시에 넣으면
   어느 쪽이 잡았는지 분리되지 않는다.
4. B1(종단 트레이스를 dataset run item에 링크)은 이번 범위 밖이다. judge와 섞으면 단일
   변수 검증이 깨진다.
5. 기존 1~5 rubric과 사람 큐를 수정·삭제하지 않는다.
