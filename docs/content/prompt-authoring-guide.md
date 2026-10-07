# 프롬프트 저작 가이드 (외부 협업자용)

- 최초 작성일은 2026-08-19이며, RP 저작·검증 기준을 2026-09-07에 갱신했다.
- 이 가이드는 JSON revision으로 프롬프트를 저작하는 협업자를 대상으로 한다. `data/` 파일은 구조와
  과거 실험의 참고 자료이며, 신규 저작의 정본과 운영 발행은 backoffice workspace가 소유한다.

먼저 [캐릭터 RP 프롬프트 저작 실무](../character-authoring/roleplay-prompt-authoring-practice.md)를 읽고
[생성 계약 카드](../character-authoring/r5-templates/generation-contract-card-template.md)를 작성한다.
연구와 제품 판단의 구분은 [내부 권고 표준](../character-authoring/research-grounded-persona-writer-standard-v1.md),
서비스 발행·활성화 절차는 [온보딩 런북](../runbooks/agent-character-onboarding.md)을 따른다.
스키마와 실제 실행 계약은 코드가 정본이다.

## 1. 무엇이 어디에 있나

| 바꾸고 싶은 것 | 파일 | kind |
|---|---|---|
| 캐릭터 역할·구어체 규범·loop rules·boundary·priority·output contract·repair·최종 행동 대필(ghostwriter)·공유 reason code 설명(`assessment.reasonSemantics`) | `data/prompt_frames/split-frame-*.json` | `prompt_frame` (여러 챕터가 참조하며 자체 pointer는 없음) |
| 챕터별 dialogue/assessment/final 계약, final 응답 문맥, beat 지시 | `data/split_prompt_bundles/*.json` | `split_prompt_bundle` (v2, `frameRevision`으로 frame 참조) |
| 캐릭터 정본·개인어·상황별 반응의 인과 | `data/personas/*.json` | `persona` |
| 챕터별 관계 프로필(말투·원하는 것·이유·지금 마음 범위) | `data/relationship_profiles/*.json` | `relationship_profile` |
| 장면 사실·작품 후보 | `data/chapters/*.json` | `chapter_asset` |
| 소개팅/우연 문맥 문장, 게이트, 표시 메타 | `data/chapter_definitions/*.json` | `chapter_definition` |

코드에 남는 것(고치려면 개발자):

- 메시지 조립 순서와 실제 이력의 주입 방식은 코드가 소유한다. 섹션 라벨 일부는 frame의 template이
  소유하므로 코드와 현재 frame을 함께 확인한다.
- `[REASON_AXIS_MATRIX]`의 행(엔진 규칙표 `RelationshipRuleSet`에서 파생 — validator와 같은 표를 보여주는 것이 목적이라 코드가 정본이다). 이 행렬이 축·최대 크기의 **유일한** 목록이다 — 번들이나 frame에 같은 표를 문장으로 다시 적지 않는다.
- 출력 검증과 내부 structured response 스키마는 코드가 소유한다. 과거 문장 선택 실험의 `sentence_ids`는 내부
  응답이며 사용자에게 전달하는 일반 대화는 텍스트다.
- 아래 §4의 가드·라우터 어휘(대사를 막거나 최종 제안을 라우팅하는 정규식).

frame은 공유 가능한 immutable revision이다. 새 frame을 참조하도록 번들과 연결 자산을 재발급해야
해당 후보에 반영된다. 발행된 frame 파일을 덮어쓰거나 기존 run의 고정 revision이 자동으로 바뀐다고
가정하지 않는다. 번들은 장면별 계약, frame은 공통 역할·실행 규범을 소유한다.

assessor 프롬프트의 세 조각은 이렇게 나뉜다:

- **공유 reason code 설명**(FLIRTATIOUS_TENSION의 성립 조건, SINCERE_COMPLIMENT와
  GENERIC_COMPLIMENT의 구분, 겹침 축 선택 규칙 등)은 `prompt_frame`의
  `assessment.reasonSemantics`에 있다. 활성 챕터 공용이므로 한 곳만 고친다.
- **축·최대 크기 표**는 저작 대상이 아니다 — 코드가 `[REASON_AXIS_MATRIX]`로 렌더한다.
- **장면 로컬 규칙**(그 챕터에서만 무변화인 운영 질문, 그 챕터의 topic 사건 등)만 번들
  `assessment.contract`에 남는다. 공유 문장을 번들에 다시 적으면 서빙 wire에 같은 불릿이
  두 번 실린다.
- **assessor가 보는 캐릭터 문맥**은 frame의 `assessment.contextMode`가 정한다.
  `character`(기본, v28 이하)는 writer와 같은 페르소나·반응 루프·이전 챕터 참조 블록을
  앞에 붙인다. `scene`(v29부터)은 그것을 빼고 `[ASSESSMENT_CONTEXT]` 한 블록(actor,
  chapter/scene/stage, 장면 사실, `[SCENE_BOUNDARIES]`, 있으면 `[CHAPTER_PREREQUISITE]`)만
  넣는다. assessor는 사용자 행동을 분류하고, 캐릭터가 그 행동을 얼마나 반기는지는
  가중치 표가 정한다는 분리다(`docs/superpowers/specs/2026-09-14-affinity-score-evidence-vocab-v3-design.md`
  §10). 도입부 문장은 선택 필드 `assessment.sceneContextIntro`로 바꿀 수 있다.

## 2. 절차

1. 기존 저작물을 참고해 backoffice workspace의 문서를 수정하고 새 immutable revision을 만든다.
   이미 발행된 revision은 덮어쓰지 않는다. Git 파일 복사는 과거 fixture를 재현할 때만 사용한다.
2. 새 저작은 backoffice workspace→immutable revision→Draft→validate→submit→독립 review→promotion
   경로로 반입한다. 실제 api-svc UID 원장의 연속 편성과 stage/predecessor 계약을 따르며, 기본 템플릿의
   3+1 구성을 고정 개수 제약으로 적용하지 않는다. 모든 FREE_CHAT은 api-svc의 1급
   `character_chapter` 원장 행으로 저장되며 FREE_CHAT-only 편성도 허용된다.
3. backoffice validation으로 저작 closure를 검증하고, 로컬 compiler 검토에는 `scripts/gate_serving.sh`를
   돌린다. Git fixture의 `pack-validate`는 운영 promotion을 대신하지 않는다. served-wire 스냅샷이 달라지면
   먼저 의도한 차이인지 검토한다. 필요할 때만 `uv run python scripts/freeze_served_wire.py`로
   `tests/fixtures/prompt_hashes/served-wire.json`을 재생성하고 게이트를 다시 돌린다.
4. 같은 모델·입력 조건으로 기준안과 후보를 비교하고, 실제 최종 발화를 이어받는 progression 여정과
   모든 FREE_CHAT 배경을 검사한다. FREE_CHAT-only 편성에는 허구의 progression을 만들지 않는다.
   정적 검증만으로 역할 유지와 자연스러움을 입증할 수 없다.
5. Draft에는 실제 authoring revision과 변경 근거를 연결하고, 검증 evidence에 실패·재검사 기록을 남긴다.
   compiler나 fixture 변경이 별도로 필요할 때만 해당 코드 PR에 참조·fixture·검증 기록을 포함한다.
   새 실행 옵션을 쓰면 이를 지원하는 코드 배포도 명시한다.
6. 승인된 대상 환경에 발행한 뒤 새 run이 검증한 릴리스를 선택하는지 확인한다. 일반적인 프롬프트 개선을
   이유로 콘텐츠 DB나 대화 데이터를 초기화하지 않는다. 기존 run의 고정 revision은 유지한다.

## 3. Revision과 코드 PR 규칙

- 이미 발행된 revision은 고치지 않는다. 변경은 새 persona/profile/bundle/definition/quest revision으로 만든다.
- 번들의 `promptVersion` 문자열은 본문이 바뀌면 함께 올린다(한 이름 = 한 wire). 신규 저작은 workspace와
  immutable revision의 참조를 함께 검증한다. 아래 `bump` 설명은 Git fixture를 재현하는 경로에 한정한다.
  `bump --frame`은 기본적으로 세 역할(dialogue/assessment/finalDialogue)의
  `promptVersion`을 자동으로 다음 revision으로 민다
  (assessor의 `[TURN_ASSESSOR: ...]` 헤더도 같이 갱신). frame 변경이 그 챕터 wire에 영향이
  없다고 **입증 가능**할 때만 `--keep-prompt-versions`로 이를 끈다. `bump --bundle`은 저작자가
  이미 만든 번들을 그대로 연결하므로 이 자동 갱신을 하지 않는다 — 저작자가 직접 올린다.
- persona·관계 프로필·장면 자산을 새 revision으로 저작했으면 같은 bump leaf로 연결한다.
  `--persona CHARACTER_SLUG=REV`(quest 재발급), `--profile CHAPTER_ID=REV`(quest 바인딩만),
  `--asset CHAPTER_ID=REV`(정의와 quest), `--meeting-contexts CHAPTER_ID=FILE`(정의의
  `scene.meetingContexts` 전체, 기존 키 유지), `--background CHAPTER_ID:KEY=REV`(자유 통화 배경 하나).
  여러 leaf를 한 번에 주면 챕터마다 정의 하나, 캐릭터마다 quest 하나로 묶여 발급된다.
- 판정 계약의 버전 문자열(`runtime.settlementRuleSetVersion`·`runtime.metricCatalogVersion`)도
  정의 파일을 손으로 고치지 않는다. `bump --settlement-versions RULE_SET,METRIC_CATALOG`이
  `runtime.gate.affinity`를 저작한 활성 정의만 새 쌍으로 재발급한다. 게이트를 저작하지 않은
  계약은 대상에서 빠지므로 그쪽 정산 digest는 바뀌지 않고, wire는 어느 쪽도 건드리지 않는다.
- assessor 계약에 reason code를 더하거나 빼는 것은 코드 변경(`RelationshipRuleSet`·응답
  스키마)이 필요하다 — 개발자에게 넘긴다. 번들 `assessment.contract`에는 reason code 목록을
  나열하지 않는다 — `[REASON_AXIS_MATRIX]`가 규칙표에서 파생되므로 계약이 코드를 빠뜨렸는지
  검사하지 않는다. 코드 설명이 필요하면 frame의 `assessment.reasonSemantics`에 쓴다.
- Langfuse UI에서 프롬프트를 고쳐도 서빙에는 반영되지 않는다 — mirror는 repo → Langfuse
  단방향이고 평가 전용이다.
- actor wire와 전체 생성 경로의 변경을 구분한다. 과거 `writer.speechEdit` 실험은 actor 요청을 그대로
  두면서 최종 발화를 바꿨다. 현재 실행 여부는 코드·실제 요청으로 확인하며 필드만 보고 활성화됐다고
  판단하지 않는다. 후처리가 실제로 있다면 그 요청·검증·최종문까지 기록한다.
- 실제 provider 검사에서 가드가 새 문체를 막거나 의미를 바꾸는지 확인한다. 형식 통과율과 개인어·구어성은
  별도로 보고한다. 검토한 사례 수, 오류, 미실행, 재검사 범위를 숨기지 않는다.

## 4. 대사를 막거나 라우팅하는 어휘 (코드)

| 어디 | 무엇 | 역할 |
|---|---|---|
| `domain/chapter_output_contracts.py` | 제안·수락·보류·거절·beat 관련 표현과 각 출력 계약 | 해당 계약의 dialogue/final guard |
| `domain/turn_proposal_validation.py` | 내부 수치·규칙 누설, 장면 이탈, 말높임 관련 표현 | 대사 검증 |
| `domain/prompting/spoken_dialogue.py`, `application/spoken_dialogue.py` | 과거 문장 선택 실험의 필수 문장·순서·길이 검증과 재현 helper | 현재 serving의 호출 여부는 별도 확인 |
| `domain/chapter/proposal_router.py` | 챕터 1 최종 제안(뮤지컬 애프터) 라우팅 regex | 라우터 |
| `domain/chapter/mutual_interest_router.py` | 챕터 2 상호 호감 확인 라우팅 regex | 라우터 |
| `domain/chapter/confess_router.py` | 챕터 3 고백 라우팅 regex | 라우터 |

표의 경로는 `src/relationship_quest_chat/` 기준이다. 새 어투가 출력 계약과 어긋나면 수정 요청이나
거부가 발생할 수 있다. 정규식·문장 선택 검증의 변경은 코드 변경이며 해당 실패를 재현하는 검증이 필요하다.
코드에 남아 있는 final 관련 구성과 실제 호출 경로를 구분한다. 현행 `/finalize`는 정산만 수행한다.

## 5. RP 저작 완료 기준

1. 새 ko persona는 v6(`character-persona-v6`)으로 쓴다. 여덟 칸의 뜻과 경계는
   [저작 구조 문서](../character-authoring/persona-decision-model-v1.md)를 따른다. `readingAndTension`은 주고 싶은 것,
   거절 해석, 반복 방어, 전환 감정을 하나의 핵심 긴장으로 잇는다(v5는 첫 self-story가 이 역할이었다).
   활성 ko persona의 `readingAndTension`·`choices`는 언어학·심리학 개념어(귀인, 체면 위협, 직접·간접 화행, 재확인 추구,
   사과 화행의 보상 제안·재발 방지 약속 등)로 쓴다(가설 보드 D7, 사용자 결정). 문장이 다루는 상황과 선택은 구체적으로
   남기고 개념어는 설명 어휘로만 쓴다. 나머지 칸과 `voice`는 인물 주어의 쉬운 문장으로 쓴다.
2. v6은 loop를 두지 않는다. 상황에 따른 선택은 `choices`에 "자주 고르는 경향"으로 쓰고, 고정 대사나 항상
   실행되는 반응으로 쓰지 않는다. 선택 문장 하나가 한 턴의 말투를 통째로 끌 수 있으므로(예: "불안하면 괜찮다고
   짧게 말한다"가 달래기 반복으로, K60) 지금 마음과 장면이 우선한다는 frame 안내에 기대지 말고 조건을 좁힌다.
   과거 v5 persona(en·ja)의 loop는 스키마 검증만 통과하면 된다. 활성 ko·en·ja·hi persona는 v6이며,
   활성 frame(v40·en-v10·ja-v2·hi-v1)은 loop를 wire에 넣지 않는다.
3. 말투 중 개인어는 persona(`voice`), 청자 대우법과 전환 조건은 profile이 소유한다. v6 `voice`에는 말높임
   소유 문장을 넣지 않는다(frame이 싣는다). `voice`는 현재 턴 지시에 한 번 더 실려 다른 칸보다 강하게 작동한다.
   존댓말을 복종으로 해석하지 않는다.
4. profile의 첫 entry posture는 chapter asset의 현재 장면 사실에서 나온 상태값이다.
5. 관계 설정 v3의 지금 마음(`moodRange`)은 금지 문장이 아니라 상태 문장으로 쓴다. 단계가 오를수록 "다정해진다"가 아니라 "덜 조심해도 될 것 같다"처럼 경계가 풀리는 쪽으로 쓰고, 문장은 그 챕터의 장면 사실과 대조한다. 깊은 이야기는 "꺼내지 않는다"로 막지 않고 `trustedStory`에 "이 사람을 믿게 되면 꺼낼 수도 있다"로 둔다. 옛 v2의 disclosure ceiling은 pin된 run에서만 읽힌다.
6. 일반 발화는 대개 1~2문장, 설명이 필요하면 3문장, 꼭 필요한 경우에도 4문장·400자 이하다. 글자 수 하한과 매 턴 구체적 사실·질문 할당을 두지 않는다.
7. assessor bundle은 `[REASON_CODE_SPLIT]`에 장면별 긍정/부정 쌍을 적고 공통 정의보다 우선한다고 선언한다.
8. 정적 검증 뒤 실제 provider에서 progression이 있는 캐릭터의 전체 여정을 두 번 연속 통과한다. FREE_CHAT은 모든 배경을 검증하며, FREE_CHAT-only 편성에는 progression을 요구하지 않는다.
9. 이력 0에서도 장면과 역할을 유지하고, 고정 오프닝의 이름·장소·대우법이 현재 자산과 일치한다.
10. 모욕·일상 불평·정당한 항의에 다르게 반응하며, 비노골적 로맨스와 경계 표현에서도 개인어를 유지한다.
11. 원문과 최종문을 직접 읽어 자연스러움과 의미 보존을 평가한다. 문장 수 감소나 챕터 PASS를 사람의 선호로 표현하지 않는다.
12. 대사 예시·가짜 수락 턴·용어 압축을 기본 해법으로 추가하지 않는다. 필요하면 실제 native request와 고정 대조군으로 검증한다.


## 콘텐츠 언어별 revision

기본 콘텐츠 언어는 `ko`이며, `content-pointers-v2.json`의 `(kind, key, locale)`이 활성
quest를 선택한다. 같은 캐릭터와 챕터는 언어가 달라도 UID를 공유한다. 활성 다섯 캐릭터의 Git
fixture는 `ko`·`en`·`ja`·`hi` 전체 팩을 가진다. Git fixture의 main 머지는 콘텐츠 DB 발행이 아니다.

비-ko 자산은 `<base>-<locale>-v<N>` 또는 `-r<N>` 이름과 root `locale`을 가진다. 기존 ko
파일은 바꾸지 않는다. persona·profile·bundle·frame·chapter definition·배경 자산을 모두 준비하고,
FREE_CHAT을 포함한 캐릭터 전체 챕터를 한 팩으로 저작한다. frame의 `assessment`와 번들의 assessor
계약은 현행 한국어 원문을 유지한다. writer에는 선택된 콘텐츠 언어로 답하도록 명시한다.

힌디어(`hi`)는 데바나가리로 저작하며 `POLITE`는 `आप`, `CASUAL`은 `तुम`을 사용한다.
`FLEXIBLE`은 관계 profile의 전환 조건을 따르고, 여성 캐릭터의 자기 발화에는 여성형을 쓴다.
상대 성별은 이름만으로 추정하지 않는다. 인물·장소·문화적 배경과 UID·runtime 계약을 보존한다.
문장 종결 기호 `।`·`॥`를 쓸 수 있으며 실제 provider의 자연스러움과 발음은 별도로 검수한다.

새 언어 팩의 입력 파일은 다음 모양이다. 각 `payload`는 해당 종류의 완전한 문서이며, `revision`과
문서 내부 revision 필드가 같아야 한다. 기존 revision은 덮어쓰지 않는다.

```json
{"definitions": [{"kind": "quest", "revision": "example-quest-en-v1", "payload": {}}]}
```

위 빈 payload는 형식 설명용이다. 실제 입력에는 quest·챕터·언어별 leaf 자산을 넣고 참조를 완성한다.
파일 트리에 직접 연결하지 않고 다음 도구로 dry-run을 검토한 뒤 적용한다.

```bash
uv run python -m scripts.db_ops.content_release bump --locale en --localized-pack /path/to/pack.json
uv run python -m scripts.db_ops.content_release bump --locale en --localized-pack /path/to/pack.json --write
```

도구는 임시 트리에서 교차 참조를 검증한 뒤 신규 파일과 pointer를 배치한다. v1 입력은 v2로
승격하며 기존 ko 항목을 보존한다. 승격 중 중단되어 두 manifest가 남으면 로더가 명시적으로
실패하므로 파일 상태를 확인해야 한다. 일반 `bump --locale en --frame ...`도 해당 언어만 재발급한다.

`publish`는 manifest 전체를 발행하고 `verify --locale en`은 언어별 대조를 수행한다. 발행 전
완전성·캐릭터/챕터 locale 일치·자산 분리·구조 동일성 게이트를 통과해야 한다. 카탈로그 기본 표시는
ko를 사용하므로 모든 캐릭터는 ko 팩을 포함해야 한다. 배포 전 두 테스트 게이트를 통과시키고,
평가 품질 검토는 별도로 Backoffice `eval-svc`에서 진행한다.

`scripts/freeze_served_wire.py`는 manifest의 모든 활성 locale을 검사한다. ko의 기존 key는 유지하고
다른 언어의 key에는 `/locale`을 붙인다. 새 언어 연결 뒤 스냅샷을 재생성해 기존 ko 해시가 보존되는지
확인한다. 힌디어 팩도 `bump --locale hi --localized-pack /path/to/pack.json`으로 먼저 검토한 뒤
`--write`로 연결한다.


### 말투 슬롯의 중립화

새 말투 슬롯은 `POLITE`·`CASUAL`·`FLEXIBLE`이다. 과거 `POLITE_KOREAN`·`CASUAL_KOREAN`도 읽지만
파싱만으로 저장된 값을 바꾸지 않는다. 기존 run의 프롬프트를 보존하기 위해서다. frame은 legacy 키
집합 또는 중립 키 집합을 완전히 가져야 하며 혼합하면 거절한다.

```bash
uv run python -m scripts.db_ops.content_release bump --locale ko --neutralize-speech-level
uv run python -m scripts.db_ops.content_release bump --locale ko --neutralize-speech-level --write
uv run python -m scripts.db_ops.content_release bump --locale en --neutralize-speech-level --write
```

언어 간 `speechLevel` 구조 검사가 있으므로 제공 중인 모든 locale을 바꾼 뒤 전체 발행 게이트를
검증한다. 도구는 frame·profile·bundle·chapter·quest를 새 revision으로 만들고 assessor 블록과
assessor prompt version은 그대로 둔다. 새 writer wire의 스냅샷 diff는 포함하되, 기존 pinned
revision의 프롬프트는 `legacy-speech-wire.json` 회귀 테스트로 보존한다.
