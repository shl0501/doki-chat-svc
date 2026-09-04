# 활성 캐릭터 박세라 r5 재저작과 FREE_CHAT 온보딩 정비 설계

- 상태: 저작 이력 문서. FREE_CHAT 원장 계약은 후속 설계가 대체함.
- 대상 저장소: `relationship-quest-chat`, `api-svc`, `backoffice`
- 기준 문서: `docs/character-authoring/persona-authoring-methodology-v1.md` §16.7

> **중요: 이 문서의 원래 3슬롯 동기화 절차는 폐기됐다.** FREE_CHAT 원장화와
> 활성화에 관한 정본은
> `/Users/johnhuh619/projects/backoffice/docs/superpowers/specs/2026-09-04-free-chat-ledger-cutover-design.md`이다.
> 활성 캐릭터는 1~3번 `CHAPTER`와 4번부터 연속된 1개 이상의 `FREE_CHAT`을
> 가져야 하며, 모든 FREE_CHAT은 platform 원장의 1급 행이다. 이 문서에 남은 재저작
> 배경은 이 후속 계약을 기준으로 해석한다.

## 1. 목표

현재 ACTIVE인 이서연, 이하은, 한소민, 서지안의 콘텐츠를 박세라 r5에서 검증한 명료성
재구성 방식으로 다시 저작한다. 네 캐릭터는 기존 정체성, 직업, 생활 소재, 매력과 대표 결함을
유지하지만, persona와 관계 단계별 profile 및 chapter prompt의 책임을 최신 기준에 맞게 다시
분리한다.

각 캐릭터에는 메인 3챕터 완료 이후 반복해서 열 수 있는 `DATING/FREE_CHAT` 챕터를 하나씩
추가한다. FREE_CHAT은 해당 캐릭터의 기존 세 장면을 배경 선택지로 재해석하며, assessor,
settlement와 terminal outcome을 만들지 않는다.

온보딩 문서는 `character-quest-v4`와 "gate가 있는 메인 챕터 3개 + 뒤따르는 FREE_CHAT
1개 이상"을 활성 팩의 정본 구조로 설명하도록 고친다. DB는 재구축 가능한 상태를 전제로 하며, ACTIVE
pointer와 새 release는 최신 revision만 제공한다.

## 2. 비목표

- 과거 run을 chat-svc에서 재현하거나 이전 revision과 호환하는 경로는 만들지 않는다.
- 기존 persona의 인물 정체성, 직업, 핵심 생활 소재와 대표 결함을 다른 캐릭터로 교체하지 않는다.
- 공용 prompt frame, 모델 설정, relationship reason code와 정산 엔진을 캐릭터별 문제 때문에
  변경하지 않는다.
- FREE_CHAT 장기 히스토리 압축, 선제 메시지, UI, 실시간 음성·영상 입력은 다루지 않는다.
- FREE_CHAT 원장 행을 관계 진행 정산 슬롯으로 취급하지 않는다.

## 3. 하드 컷오프와 revision 정책

저작 자산은 기존 파일을 덮어쓰지 않고 새 revision 파일로 만든다. 이는 과거 호환 제공을 위한
정책이 아니라 source digest 충돌과 발행 중 불변 자산 변경을 피하기 위한 작성 규칙이다.

구현이 완료되면 ACTIVE pointer는 새 quest revision만 가리킨다. 재구축한 DB에는 새 release만
발행하며, 런타임은 v1 persona/profile/frame으로 돌아가는 fallback을 두지 않는다. 이전 파일은
Git 이력으로만 남는다.

## 4. 서비스와 UID 소유권

api-svc 원장은 캐릭터의 모든 실행 가능한 챕터 `chapterUid`를 소유한다. 활성
캐릭터는 관계 진행에 쓰이는 1~3번 `CHAPTER`와 4번부터 중간 누락 없이 연속된
1개 이상의 `FREE_CHAT` 원장 행을 가져야 한다. backoffice가 UID 발급, chat-svc catalog
동기화와 활성화 gate를 소유하며, product api-svc는 동기화 코드를 소유하지 않는다.

backoffice sync parser는 다음 계약을 검증한다.

- 카탈로그의 첫 세 항목은 `mode=CHAPTER`, number 1~3과 기존 stage 순서를 유지해야 한다.
- 네 번째 이후 항목은 `mode=FREE_CHAT`, `entryStage=DATING`, `turnLimit=null`이어야 한다.
- 전체 카탈로그에서 `chapterUid`가 중복되면 실패한다.
- 원장의 `(number, chapterUid, mode, entryStage)`와 catalog를 전체 항목에서 대조한다.
- 검증이 모두 끝난 뒤 전체 원장 행의 content 사본을 한 트랜잭션에 저장하고,
  응답의 `synced`는 FREE_CHAT을 포함한 전체 행 수를 반환한다.

이 계약은 `character_chapter`의 `mode`, `entry_stage`와 nullable `turn_limit`을 사용한다.
스키마·마이그레이션·시드 변경은 후속 FREE_CHAT 원장화 설계가 소유한다.

## 5. 온보딩 문서 정비

### 5.1 backoffice 정본

`backoffice/docs/runbooks/character-onboarding.md`를 다음 계약으로 바꾼다.

- 퀘스트 스키마는 `character-quest-v4`다.
- platform에서 발급받는 기본 UID는 캐릭터 하나와 `CHAPTER` 세 개, `FREE_CHAT` 하나다.
- 활성 팩은 persona, 메인 챕터 세 개, 1개 이상의 FREE_CHAT 챕터와 각 참조 closure를 포함한다.
- Draft 검증은 메인 3챕터의 고정 stage/terminal 계약과 trailing FREE_CHAT 계약을 각각 확인한다.
- platform sync의 `synced`는 FREE_CHAT을 포함한 전체 원장 행 수이며, 현재 팩의 성공 값은 4다.
- FREE_CHAT은 `DATING`, `turnLimit=null`, `gate=null`, `assessment=null`, `finalDialogue=null`이며
  메인 3챕터 PASS 뒤에만 열린다.
- 운영 활성화와 DB 재구축 절차에서 이전 revision fallback을 만들지 않는다.

### 5.2 chat-svc 보조 런북과 R5 템플릿

다음 문서를 같은 계약으로 맞춘다.

- `docs/runbooks/agent-character-onboarding.md`
- `docs/character-authoring/r5-templates/README.md`
- `docs/content/prompt-authoring-guide.md`
- `api-svc/docs/character-onboarding.md`

R5 템플릿의 "11개 파일"은 "메인 3챕터 최소 팩"으로 정의한다. FREE_CHAT을 추가하면 chapter
definition 1개, relationship profile 1개, split prompt bundle 1개와 배경 asset 1개 이상이
추가된다는 계산법을 제공한다. 템플릿 디렉터리에 캐릭터별 bundle을 복사해 넣지는 않는다.

프롬프트 소유권은 다음과 같이 통일한다.

- persona는 고정 정체성, 핵심 긴장, behavior loop와 개인어를 소유한다.
- relationship profile은 관계 단계, 청자 대우법, stage ceiling과 활성 loop를 소유한다.
- chapter asset은 객관적 장소와 장면 사실을 소유한다.
- chapter bundle은 장면 상태값을 실현하는 순서, 금지, 공개 순서, 응답 예산과 장면 전용 판정
  분류를 소유한다.
- prompt frame은 모든 캐릭터가 공유하는 작성 방식과 출력 계약만 소유한다.

## 6. 캐릭터별 persona 재저작

새 persona revision은 다음과 같다.

| 캐릭터 | 현재 | 신규 |
|---|---|---|
| 이서연 | `lee-seoyeon-r6` | `lee-seoyeon-r7` |
| 이하은 | `lee-haeun-r2` | `lee-haeun-r3` |
| 한소민 | `han-somin-r2` | `han-somin-r3` |
| 서지안 | `seo-jian-r3` | `seo-jian-r4` |

각 persona는 다음 계약을 충족해야 한다.

1. `selfStories[0]`은 주려는 것, 거절의 의미, 매번 붙이는 방어, 경계 뒤 동시에 생기는 두
   감정을 하나의 핵심 긴장 문단으로 설명한다.
2. needs와 fears는 핵심 긴장의 변형으로 이어지고, 하나의 fear가 나머지 두려움의 계보를
   명시한다.
3. 모든 loop는 감정을 먼저 이름 붙이고 접근 충동, 방어 충동, 관찰 가능한 행동과 flip 뒤
   처리 행동으로 이어진다.
4. 모든 trigger는 가까운 non-trigger 또는 flip 조건을 한 문장으로 구분한다.
5. 기존 기능을 screening, attraction, care receipt, primary failure, rupture repair,
   commitment로 추적할 수 있어야 한다. 기존 loop를 억지로 여섯 개로 줄이지 않고, 필요한 경우
   기능을 보강하거나 합친다.
6. `expression.voice[0]`은 개인어가 관계 단계와 무관하게 유지되고 speech level 및 호칭은
   profile이 정한다고 선언한다.
7. 기존 캐릭터의 매력, 유머, 생활 어휘와 대표 결함은 보존하고 박세라의 편애·체면·통제
   동사를 복사하지 않는다.

## 7. 메인 3챕터 재저작

네 캐릭터의 활성 메인 profile과 bundle을 모두 새 revision으로 발급한다. chapter asset의
객관적 장면 사실이 부족한 경우에만 asset도 새 revision으로 만든다. definition과 quest는 새
profile, bundle, persona를 pin하도록 새 revision을 발급한다.

### 7.1 relationship profile

- 기본 speech level은 캐릭터 고유 불변값이 없다면 `POLITE_KOREAN`, `FLEXIBLE`,
  `CASUAL_KOREAN` 순서를 유지한다.
- `addresseeStance`만 호칭, 전환 조건과 되돌림 금지를 소유한다.
- `entryPosture[0]`은 그 캐릭터의 loop가 실제로 읽는 장면 상태값을 선언하고 sceneFacts와
  같은 사실을 가리킨다.
- disclosure, affection, initiative ceiling은 현재 stage의 허용 범위만 적고 다음 stage의
  label이나 terminal outcome을 선점하지 않는다.
- enabled loop와 modifier는 대표 결함을 치료하지 않고 stage에 맞는 bounded form을 남긴다.

### 7.2 dialogue bundle

- 한 턴은 기본적으로 1~4문장, 120~250자를 목표로 하고 공백과 줄바꿈을 포함해 400자를
  넘기지 않는다.
- 한 턴에는 주된 반응 하나와 구체적인 사실 또는 선택 하나만 담는다.
- 장면 요구가 있으면 처음 몇 응답 안에 어떤 상충 행동을 드러낼지 정한다.
- 철회 조건은 해당 조건과 non-trigger를 함께 적고, 철회 뒤 같은 요구를 반복하지 않는다.
- 공개 상한은 언제 꺼내는지, 무엇보다 뒤에 꺼내는지, 직후 어떻게 덮거나 전환하는지를 적는다.
- 현재 챕터에서 반복될 가능성이 있는 긍정 발화를 서로 다른 reason code로 구분하는 장면 전용
  분류표를 assessor contract 첫 절에 둔다. 각 배정은 "분류한다/분류하지 않는다" 쌍으로 쓴다.
- 일반 대사는 다음 약속, 상호 호감과 고백 결과를 선점하지 않는다.

## 8. 네 캐릭터 FREE_CHAT 콘텐츠

각 캐릭터에 다음 자산을 추가한다.

- `<character>-video-call-v1` chapter definition.
- `<character>-video-call-r1` DATING relationship profile.
- `<character>-video-call-r1` dialogue-only split prompt bundle.
- 메인 세 장소에 대응하는 `<character>-video-call-<background>-context-r1` 배경 asset 세 개.
- 새 quest revision의 네 번째 binding과 전역 유일 UUID.

definition은 박세라 FREE_CHAT과 동일한 wire 계약을 사용한다.

- `runtime.mode=FREE_CHAT`이다.
- entry/target stage는 `DATING`이다.
- `initialState`, `terminalAction`, `gate`, settlement와 metric revision은 `null`이다.
- `completionEvents`는 빈 배열이다.
- bundle에는 dialogue만 있고 assessment와 final dialogue는 `null`이다.
- 같은 캐릭터의 기존 세 장면을 배경으로 제공하며 기본 배경은 세 번째 장소다.

DATING profile은 기존 결함을 삭제하지 않는다. 연인이 된 뒤 달라지는 access, attention,
disclosure와 initiative만 관찰 가능한 행동으로 늘린다. 사용자가 통화를 끊겠다고 하면 붙잡지
않고, 재력, 선물, 노동, 감정 표현과 다음 약속을 애정의 대가로 만들지 않는다.

## 9. 검증과 라이브 승격

### 9.1 정적 검증

- 네 신규 persona의 핵심 긴장, voice 소유권과 loop 감정 규칙 문형을 검사하는 회귀 테스트를
  먼저 실패시킨 뒤 자산을 저작한다.
- 메인 profile 12개의 상태값, speech level, addressee stance와 loop ref를 검사한다.
- 메인 bundle 12개의 400자 계약, 공개 순서와 assessor 분류표를 검사한다.
- FREE_CHAT 4개의 DATING profile, 배경 3개, dialogue-only bundle과 quest trailing 위치를
  검사한다.
- ACTIVE 다섯 팩의 `pack-validate`, prompt compilation, served wire snapshot과 전체 serving
  gate를 통과한다.
- backoffice는 `3 CHAPTER + 1..N FREE_CHAT` 카탈로그만 활성 편성으로 받아들이고,
  잘못된 mode, stage, nullable turn limit와 중복 UID를 거부하는 테스트를 통과한다.
- api-svc의 `python scripts/llmwiki validate`와 `python scripts/sync-agent-skills --check`를
  통과한다.

### 9.2 실제 provider 검증

메인 3챕터는 캐릭터별 같은 carryover 여정으로 두 차례 연속 실행한다. 각 실행에서 생성 계약,
긍정 meaningful turn 4개 이상과 reason 2종 이상을 확인한다. 실패하면 대사 생성 문제와
assessor 분류 문제를 분리하고 첫 owner 하나만 수정한다.

FREE_CHAT은 배경 세 개마다 오프닝과 일반 턴을 실행한다. 반말·존댓말, 장소 유지, 과거 챕터
기억, 캐릭터의 자연스러운 선제 약속, 종료 요구 존중과 응답 길이를 확인한다. 실제 provider
호출에는 명시적 실행 플래그를 사용하고 결과와 실패 표본을 `_workspace` 및 평가 보고서에
기록한다.

## 10. 완료 조건

- 세 저장소의 온보딩 문서가 v4, 메인 3챕터와 trailing FREE_CHAT 계약을 동일하게 설명한다.
- 네 캐릭터의 ACTIVE quest가 새 persona, 메인 profile/bundle과 FREE_CHAT을 pin한다.
- 다섯 ACTIVE 캐릭터가 모두 같은 최신 frame과 profile schema를 사용한다.
- 네 신규 persona와 메인 12챕터가 §16.7 정적 저작 계약을 통과한다.
- FREE_CHAT 네 개가 DATING, 세 배경, 무정산 반복 통화 계약을 통과한다.
- 정적 테스트와 pack validation이 모두 통과한다.
- backoffice sync가 FREE_CHAT을 포함한 전체 catalog를 platform 원장과 대조하고 동기화한다.
- 실제 provider에서 메인 3챕터가 캐릭터별 두 차례 연속 통과하고 FREE_CHAT 배경별 검토가
  완료된다.
- 사용자 소유의 기존 미커밋 변경은 수정하거나 커밋하지 않는다.
