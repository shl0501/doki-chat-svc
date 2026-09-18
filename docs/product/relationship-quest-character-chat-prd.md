# 관계 공략형 AI 캐릭터챗 PRD 및 구현 계획

- 문서 상태: Draft v0.21
- 기준일: 2026-09-15
- 작업명: Relationship Quest Chat
- 참조 구현: `character-chat-poc`
- 전제: 기존 서비스의 제품 방향은 계승하지 않고, 검증된 채팅 런타임 구조만 재사용한다.

## 1. 요약

이 제품은 일반적인 AI 컴패니언이 아니라, 제한된 대화 기회 안에서 사용자가 캐릭터의 취향과 반응을 파악하고 관계 단계를 공략하는 AI 관계 시뮬레이션이다.

Target Architecture에서 사용자는 미리 저작된 연애 플로우를 따라 첫 만남, 첫 데이트, 썸 단계의 데이트를 진행한다. 각 챕터에는 고정된 장소·배경과 달성해야 할 관계 목표가 있으며, 사용자는 최대 15~20턴 안에서 자유롭게 말한다. 목표를 일찍 달성하면 남은 턴을 소비하지 않고 즉시 다음 관계 stage와 다음 챕터로 전환한다. 배경은 바뀌지 않지만 캐릭터의 표정·시선·자세·제스처·소품 상호작용·거리감은 매 턴 달라질 수 있다.

첫 만남은 같은 카페 배경 안에서도 `ARRANGED_INTRODUCTION`과 `CHANCE_ENCOUNTER` 두 전제를 지원한다. 전자는 소개로 약속한 첫 만남이고 후자는 카페에서 우연히 대화를 시작한 초면이다. 두 전제는 대사의 출발점만 다르며, 관계 stage·성공 목표·다음 챕터는 동일하다.

공연 시작이나 예약 시간처럼 현실에서 대화보다 우선하는 사건은 정해진 턴에 강제로 발생한다. 이 경우 캐릭터는 대화 주제와 무관하게 “이제 시작하나 봐. 들어가자”처럼 사건을 수행한다. 반면 다음 약속, 썸 진입, 고백 성공 같은 관계 사건은 사용자가 목표 조건을 충족했을 때만 발생한다.

일반 턴의 캐릭터 대사는 빠른 dialogue writer가 먼저 생성해 사용자에게 출력한다. 출력된 사용자·캐릭터 발화는 별도의 reasoning assessor가 비동기로 평가해 관계 변화와 사건 후보를 제안한다. LLM이 실제 게임 점수나 사건 발생 시점을 직접 결정하지는 않는다. 결정론적 관계 엔진은 턴별 assessment에 캐릭터 설정·반복 감쇠·단계 제한·상한선을 적용하고, 사용자가 최종 애프터 신청을 한 순간까지 결과를 누적한다.

핵심 제품 원칙은 다음과 같다.

> LLM은 캐릭터의 반응을 해석하고 표현한다. 엔진은 그 반응이 게임에서 무엇을 바꾸는지 결정한다.

캐릭터 저작 원칙은 다음과 같다.

> 엔진이 장면과 게임의 사실을 결정하고, 작가 LLM은 페르소나를 통해 그 사실을 캐릭터의 대사와 행동으로 공연한다.

첫 만남의 최종 행동 원칙은 다음과 같다.

> 캐릭터는 애프터를 먼저 제안하지 않는다. 사용자가 원하는 시점에 뮤지컬 애프터를 신청하고,
> 그 순간 입력을 잠근 뒤 신청 직전까지 누적된 관계·취향·blocker evidence로 챕터를 정산한다.

챕터 연출 원칙은 다음과 같다.

> 대화는 자유롭게, 장소와 배경은 고정하고, 시간 사건은 강제로, 관계 결과는 조건부로 진행한다.

챕터 전이 원칙은 다음과 같다.

> PASS는 해당 챕터의 종료 사건이다. 성공 이후 남은 턴이나 자유 대화를 제공하지 않고 즉시 다음 stage와 챕터로 전이한다. 무제한 관계 자유 대화는 모든 메인 챕터를 통과해 `DATING`에 도달한 뒤에만 해금한다.

구현·검증 원칙은 다음과 같다.

> 최종 제품의 구조는 SSOT에 유지하되, 먼저 단일 챕터의 채팅·관계 변화·최종 판정을 Core Proof로 검증하고 통과한 기능 위에만 MVP를 확장한다.

따라서 첫 구현은 실제 영상, 행동 프리셋, encounter, 장기 기억, 다중 챕터를 포함하지 않는다. 장소는 텍스트 정본인 `scene_key`로만 고정하고, 실제 영상은 이후 `TurnCompleted`를 소비하는 Presentation Extension으로 연결한다.

기존 `character-chat-poc`에서는 아래 구조만 가져온다.

- API → 애플리케이션 오케스트레이터 → 도메인 → 포트 → 어댑터의 계층 경계
- 사용자×캐릭터 단위의 상태 소유권
- 대사 출력과 비동기 assessment를 분리하고 final proposal에서만 동기화하는 파이프라인
- 계층형 프롬프트 → 중간 표현(IR) → 모델별 컴파일러의 단일 경로
- 일반 턴당 fast dialogue 1회와 비동기 reasoning assessment 1회 호출
- 출력 검증, 관측 이벤트, 프롬프트 버전과 해시
- 생성 실패 시 대화 원장에 고아 사용자 턴을 남기지 않는 원칙

기존 서비스의 자율생활, 영상통화 현실성 계약, 기존 관계 밴드, 사후 관계 추출, proactive messaging, 세션 캡슐·consolidation은 가져오지 않는다.

## 2. 문제와 기회

### 사용자 문제

일반 캐릭터챗은 대화 자체는 자유롭지만 명확한 목표와 진척감이 약하다. 반대로 전통적인 연애 시뮬레이션은 목표는 분명하지만 선택지가 정해져 있어 대화의 자유도가 낮다.

이 제품은 두 경험을 결합한다.

- 사용자는 자유롭게 말한다.
- 캐릭터는 일관된 성격과 현재 관계 상태에 맞춰 반응한다.
- 게임은 사용자의 행동 의미를 해석해 관계를 변화시킨다.
- 목표·남은 턴·해금 요소는 보여주되, 내부 점수와 정답 공식은 숨긴다.

### 제품 기회

성공 여부를 단일 호감도나 특정 키워드에 의존시키지 않으면 사용자는 정답 문장을 반복하기보다 캐릭터를 이해하려고 한다. 실패하더라도 취향, 기억, 사건, 장소, 영상이 남으면 재도전은 리셋이 아니라 학습이 된다.

## 3. 목표와 비목표

### Core Proof 목표

1. 한 명의 캐릭터와 첫 만남 챕터 하나를 최대 15턴 안에서 플레이하고, 사용자가 final proposal을 선택하면 즉시 정산 모드로 전환한다.
2. 장소는 `CAFE_FIRST_MEETING` 같은 하나의 `scene_key`로 고정하고 실제 배경·영상 asset은 연결하지 않는다.
3. 일반 턴은 fast dialogue writer가 대사만 먼저 출력하고, reasoning assessor가 출력된 대화를 비동기로 평가한다.
4. `RelationshipEngine`은 동일 입력에 동일한 점수·evidence 전이를 만든다.
5. 같은 칭찬과 공략법 반복은 감쇠되고, 과속 친밀감이나 압박은 호감 상승으로 오판되지 않는다.
6. 사용자가 명시적으로 뮤지컬 애프터를 신청하면 입력을 잠그고 이전 턴의 pending assessment가 모두 반영될 때까지 기다린 뒤 `PASS | FAIL`을 결정한다.
7. 사용자 proposal 경로는 결정된 결과에 맞는 캐릭터의 최종 수락·보류·거절 대사를 검증한 후 `ADVANCE_TO_NEXT_CHAPTER | RETRY_CHAPTER`을 확정한다. 15턴 무제안 경로는 이미 출력된 15번째 일반 대사를 마지막 대사로 두고 정산 결과만 확정하며, 두 경로 모두 이후 사용자 발화를 받지 않는다.
8. Seed Golden Set으로 대화 품질, 관계 평가, 엔진 적용, 최종 판정을 각각 분리해 평가한다.
9. 책임별 prompt binding·모델·룰 변경은 동일 평가 설정에서 baseline과 반복 비교할 수 있다.
10. Core Proof Gate를 통과하기 전에는 영상·기억·encounter·다중 챕터 기능을 제품 경로에 추가하지 않는다.

### Post-Core MVP 목표

1. 검증된 코어를 첫 만남 → 첫 데이트 → 썸 단계 데이트의 세 챕터와 4개 관계 stage로 확장한다.
2. 챕터별 턴 예산을 15~20턴 범위로 저작하고 hard/soft/conditional beat를 지원한다.
3. 명시적 기억, encounter, 수집과 다음 챕터 해금을 추가한다.
4. `PresentationComposer` 확장 포트를 통해 고정 배경·행동 프리셋·영상 asset을 코어 상태 변경과 분리해 연결한다.
5. 중복 요청, 생성 실패, 상태 충돌이 점수 중복 반영이나 부분 저장을 만들지 않는다.
6. 확장된 골든 셋과 production 승격 게이트로 프롬프트·모델·캐릭터·룰 변경을 관리한다.
7. 세 메인 챕터를 모두 통과하고 장기 관계 stage가 `DATING`일 때만 별도의 관계 자유 대화를 해금한다.

### 공통 비목표

- 캐릭터가 사용자 부재 중 독립적으로 생활하고 세계 상태를 진행하는 기능
- 음성·영상 입력을 실제로 인식하는 실시간 영상통화
- 다중 캐릭터 군상극 또는 캐릭터 간 관계 시뮬레이션
- 완전 자율적인 proactive 메시지 발송
- 자유 생성 이미지·영상 제작
- 복잡한 벡터 기억 consolidation 및 장기 기억 자동 병합
- 사용자가 내부 스테이터스와 승급 공식을 직접 보는 기능
- LLM이 임의의 asset URL이나 게임 명령을 생성하는 기능
- 사용자의 자유 발언으로 챕터 도중 장소나 배경을 임의 변경하는 기능
- 플랫폼 안전 정책, 안전 분류, 위기 대응, 거절 문안 및 안전 하네스 구현. 이 영역은 팀이 별도 외부 하네스로 설계하며 본 PRD의 제품·프롬프트·평가 범위에 포함하지 않는다.

## 4. 참조 구조의 재사용 경계

| 구분 | 처리 | 새 제품에서의 형태 |
|---|---|---|
| 계층 구조 | 재사용 | `api / application / domain / ports / adapters` |
| 턴 오케스트레이션 | 변형 재사용 | 일반 턴은 `route → generate dialogue → commit → enqueue assessment`; final proposal은 `freeze → drain → settle → final dialogue → complete` |
| 사용자×캐릭터 스코프 | 재사용 | `dyad = user_id × character_id`가 장기 관계와 기억 소유 |
| 세션 | 변형 | 고정 장소·배경·목표·턴 제한을 가진 `chapter_run` |
| 프롬프트 Window/IR/Compiler | 재사용·단순화 | 단일 빌더·IR·프로바이더별 컴파일 경로 유지 |
| Author Scaffold 메시지 구조 | 변형 재사용 | 새 서비스용 `관계 장면의 캐릭터 대사 작가` 역할, role inversion, acceptance prefill로 재작성 |
| PersonaSpec·ReactionRule | 변형 재사용 | 캐릭터 정본·말투·심리 반응 규칙을 별도 revision으로 관리 |
| LLM 어댑터 | 재사용·분리 | fast dialogue와 reasoning assessment를 독립 포트·모델·프롬프트 버전으로 운영 |
| 출력 검증·1회 수리 | 재사용 | JSON Schema 검증 + 콘텐츠 계약 검증 |
| Turn 저장소 | 변형 | dialogue는 먼저 원자 저장하고 assessment는 idempotent 비동기 원장으로 추가. final settlement만 cutoff까지 강한 정합성을 요구 |
| 성능 sidecar | 설계만 선행 | Core에서는 `NoOpPresentationComposer`; 검증 후 `TurnCompleted`를 소비하는 독립 확장 모듈로 구현 |
| 기존 관계 band | 폐기 | `STRANGER → ACQUAINTANCE → FLIRTING → DATING` |
| 기존 관계 사후 추출 | 변형 | 각 dialogue 뒤 비동기 assessment를 생성하고 ordered projector가 턴 순서대로 관계 엔진 적용 |
| life/world tick | 폐기 | 저작된 챕터 템플릿과 결정론적 시간 이벤트만 관리 |
| 세션 캡슐·consolidation | MVP 제외 | 최근 턴 + 중요 기억의 단순 선택으로 시작 |
| 영상통화 interaction contract | 폐기 | 새 서비스의 텍스트 입력·대사·프리셋 출력 계약을 별도 정의 |
| 기존 영상통화·세계관 프롬프트 문안 | 미재사용 | 기존 제품 정본은 복사하지 않고 새 챕터형 서비스 문안 작성 |
| 프롬프트 관측·평가 하네스 | 재사용·확장 | prompt version/hash, golden wire, scenario run을 PromptOps와 behavioral golden set으로 확장 |

중요한 구현 원칙은 `character-chat-poc`의 거대한 `ChatTurnService`를 그대로 복사하지 않는 것이다. 현재 구조가 가진 파이프라인 개념은 유지하되, 새 서비스에서는 다음 역할로 나눈다.

- `TurnContextAssembler`: 고정 챕터 사실과 전체 chapter history 조회. 기억·후보 사건은 Post-Core 확장
- `FinalProposalRouter`: 현재 사용자 발화가 일반 대화인지 명시적 terminal proposal인지 구분
- `ChapterDirector`: Core에서는 최대 15개 자유 입력 턴과 final proposal의 `ACTIVE → RESOLVING` 전환을 관리. 범용 시간 사건은 Post-Core 확장
- `PromptAssembler`: 프롬프트 레이어와 IR 조립
- `FastDialogueWriter`: 캐릭터 대사만 빠르게 생성·출력
- `AsyncTurnAssessor`: commit된 사용자·캐릭터 발화를 비동기로 평가해 턴별 evidence 생성
- `RelationshipEngine`: 순수한 상태 전이 계산
- `OrderedAssessmentProjector`: assessment가 역순으로 도착해도 연속 턴만 관계·topic ledger에 반영
- `FinalSettlementJudge`: final proposal 직전 snapshot에서 `PASS | FAIL`과 required character act를 결정하는 순수 함수
- `FinalResponseWriter`: 확정된 결과를 재판정하지 않고 캐릭터의 마지막 수락·보류·거절 대사로 표현
- `EncounterEngine`: Post-Core 사건 후보 검증과 선택
- `PresentationComposer`: `TurnCompleted`를 UI 표현으로 확장하는 포트. Core 기본 구현은 no-op
- `CoreTurnCommitter`: dialogue commit, assessment event commit, final settlement commit의 서로 다른 원자 경계를 소유
- `ChatTurnOrchestrator`: 위 단계를 순서대로 연결

## 5. 대상 사용자와 핵심 사용 작업

### 주 사용자

- 캐릭터와 자유롭게 대화하면서 명확한 목표와 진행감을 원하는 사용자
- 정해진 선택지보다 자신의 표현으로 캐릭터를 공략하고 싶은 사용자
- 실패 후 캐릭터의 취향과 반응을 학습해 다시 도전하는 플레이를 선호하는 사용자

### 핵심 사용 작업

1. 현재 관계 단계와 다음 목표를 이해한다.
2. 해금된 챕터의 고정 장소·배경과 목표를 확인한다.
3. 제한된 턴 안에서 자유 문장으로 대화한다.
4. 캐릭터의 대사·행동·정성적 피드백으로 관계 변화를 추론한다.
5. 결정적 사건을 통과해 다음 관계 단계로 진입한다.
6. 실패하더라도 발견한 취향·기억·asset을 보존하고 재도전한다.

## 6. 핵심 게임 루프

### Core Proof 게임 루프

첫 검증 대상은 `FIRST_MEETING_CAFE` 하나다. 시작 관계는 `STRANGER`, 장소는 `CAFE_FIRST_MEETING`, 턴 예산은 최대 15턴, 목표는 `NEXT_DATE_CONFIRMED:MUSICAL`이다. hard event와 실제 배경·영상은 사용하지 않는다. 일반 턴의 대사를 먼저 출력하고 관계·topic evidence는 비동기로 누적한다. 캐릭터는 애프터를 먼저 제안하지 않으며, 사용자가 명시적으로 뮤지컬 애프터를 신청한 턴을 terminal action으로 처리한다. 그 순간 남은 입력을 잠그고 신청 이전 턴까지 모든 assessment를 반영한 뒤 최종 결과와 캐릭터 대사를 확정한다. 15턴까지 사용자가 신청하지 않으면 강제 캐릭터 제안 없이 FAIL을 판정한다.

```mermaid
flowchart LR
    A["첫 만남 챕터 시작"] --> B["사용자 자유 발언"]
    B --> R{"명시적 애프터 신청?"}
    R -- 아니오 --> C["Fast writer: 대사 출력"]
    C --> D["Async assessor enqueue"]
    D --> E["Ordered evidence projection"]
    E --> I{"15턴 완료?"}
    I -- 아니오 --> B
    I -- 예 --> F["pending assessment drain"]
    R -- 예 --> F
    F --> J["FinalSettlementJudge"]
    J --> P{"사용자 proposal 경로?"}
    P -- 예 --> K["결과에 맞는 최종 캐릭터 대사"]
    P -- 아니오 --> L
    K --> L{"PASS / FAIL"}
    L -- PASS --> H["ADVANCE_TO_NEXT_CHAPTER"]
    L -- FAIL --> M["RETRY_CHAPTER"]
```

Core Proof의 공식 판정은 `FinalSettlementJudge`가 수행한다. 별도 Evaluation Judge는 이 판정과 대화 품질을 오프라인에서 평가할 뿐 실제 게임 상태를 바꾸지 않는다.

### Target Architecture 게임 루프

```mermaid
flowchart LR
    A["해금된 챕터와 목표 확인"] --> B["고정 장소·배경에서 챕터 시작"]
    B --> C["최대 15~20턴 자유 대화"]
    C --> D["관계 변화·캐릭터 행동·고정 시간 사건"]
    D --> E{"승급 게이트 준비?"}
    E -- 아니오 --> C
    E -- 예 --> F["결정적 승급 장면"]
    F --> G{"결과"}
    G -- 성공 --> H["즉시 관계 단계 상승·다음 고정 챕터 시작"]
    G -- 실패/보류 --> I["학습·수집 요소 보존 후 재도전"]
```

### 전체 챕터 플로우

MVP의 메인 플로우는 일반적인 연애 진행을 세 개의 챕터로 압축한다.

| 챕터 | 시작 관계 | 고정 장소·배경 | 챕터 목표 | 성공 결과 |
|---|---|---|---|---|
| 1. 첫 만남 | `STRANGER` | 소개팅 또는 우연한 초면이 발생하는 고정 카페 | 캐릭터의 핵심 취향을 발견하고 그 취향에 맞는 다음 데이트 약속을 만든다 | `ACQUAINTANCE`, `NEXT_DATE_CONFIRMED` |
| 2. 첫 데이트 | `ACQUAINTANCE` | 앞 챕터에서 합의한 취향 기반 장소 | 함께 활동하고 취향·감정을 교환하며 상호 호감을 확인한다 | `FLIRTING`, `MUTUAL_INTEREST_CONFIRMED` |
| 3. 썸 단계 데이트 | `FLIRTING` | 친밀감을 쌓기 좋은 저작된 단일 장소 | 감정적 친밀감과 상호 애정 표현을 쌓아 최종 고백을 진행한다 | `DATING`, `RELATIONSHIP_CONFIRMED` |

예를 들어 캐릭터의 핵심 취향이 뮤지컬이라면 다음 경로가 된다.

```text
첫 만남: 카페
→ 뮤지컬 취향 발견
→ 사용자가 뮤지컬 애프터를 신청하고 캐릭터가 수락
→ 첫 데이트 챕터 해금

첫 데이트: 뮤지컬장
→ 공연 선택에 대한 대화
→ 공연 시작 고정 이벤트
→ 관람 이후 감상·취향·개인 경험 대화
→ 상호 호감 확인
→ FLIRTING 진입

썸 단계 데이트: 저작된 단일 장소
→ 자유 대화와 공유 활동
→ 취약성·상호 애정 표현
→ 고백 장면
→ DATING 진입
```

MVP에서는 캐릭터별로 저작된 정본 경로를 사용한다. 첫 만남에서 사용자가 어떤 문장으로 접근하는지는 자유지만, 챕터의 성공 결과는 `NEXT_DATE_CONFIRMED:MUSICAL`처럼 제작된 다음 챕터와 연결되는 사건이어야 한다. 성공 사건이 확정된 응답이 현재 챕터의 마지막 응답이며, 잔여 턴은 보상성 자유 대화로 전환하지 않는다. 제작되지 않은 장소를 제안하면 캐릭터가 보류·거절·저작된 경로로 유도하며, 챕터 도중 새로운 배경을 만들지 않는다.

#### 챕터 계약 공통 골격

모든 메인 챕터는 아래 7개 슬롯의 인스턴스로 정의한다. 새 챕터와 새 캐릭터는 이 골격의
슬롯을 채우는 것으로 정의하며, 골격 밖의 챕터별 특수 로직을 만들지 않는다.

| 슬롯 | 1. 첫 만남 | 2. 첫 데이트 | 3. 썸 데이트(최종) |
|---|---|---|---|
| ① 장면 정본 | 고정 카페 | 활동 장소(공연장) | 야장 술자리(가게 앞 야외 테이블) |
| ② 대사 정책 | 선제 제안 금지 | 호감 표현 허용, 연인 선언·고백·다음 챕터 선제 제안 금지 | 호감 표현 자유, 고백 금지(사용자 전용), 취기 절제·술 강권 금지 |
| ③ 고정 beat | 없음 | `SHOW_BEGINS` (variant 2종) | 없음 |
| ④ prerequisite 이벤트 | `CHARACTER_PREFERENCE_DISCLOSED:<ACTIVITY>` | `CHARACTER_AFFECTION_DISCLOSED` | `CHARACTER_VULNERABILITY_DISCLOSED` |
| ⑤ 터미널 액션 | `USER/PROPOSE:<ACTIVITY>` | `USER/CONFIRM_MUTUAL_INTEREST` | `USER/CONFESS` |
| ⑥ 정산 게이트 | blocker → ④ → 4/2 | blocker → phase → ④ → 4/2 | blocker → ④ → 5/3+자기공개 |
| ⑦ 전이 | → `ACQUAINTANCE`, next=첫 데이트 | → `FLIRTING`, next=썸 데이트 | → `DATING`, 메인 플로우 완료 |

공통 규칙은 세 챕터에서 동일하다.

- 사용자 주도 터미널 액션 → `RESOLVING` 전환·입력 동결 → assessment barrier
  (`assessedThroughTurn >= proposalTurn - 1`) → 결정론적 정산 → final writer는 확정 act만
  문장화한다.
- meaningful turn은 엔진 파생 정의(§9.1.2)를 그대로 사용한다.
- 최대 사용자 턴은 15이며, 15턴 무제안 경로는 terminal blocker가 있으면 FAIL, 그 외에는
  `FAIL_NO_USER_PROPOSAL`이다.
- terminal blocker 집합(BOUNDARY_VIOLATION, HOSTILITY_UNRESOLVED, REPEATED_PRESSURE)은 전 챕터 공통이며 항상 최우선이다.
- proposal 발화 자체는 relationship score나 meaningful turn을 추가하지 않는다.
- prerequisite 이벤트는 모두 캐릭터의 실제 대사에 근거한 evidence 이벤트다.

명명은 캐릭터·활동 중립으로 일반화한다. 캐릭터의 핵심 취향은 `coreActivity` 파라미터이며
뮤지컬은 한서윤 플로우의 인스턴스 값이다. 활동 선택 이벤트는
`ACTIVITY_OPTION_SELECTED:<candidateId>`, 고정 beat는 `FIXED_EVENT:<beatId>` + 엔진 variant
해석 규칙의 일반형으로 정의하고 `SHOW_BEGINS`는 그 인스턴스다.

코드 일반화는 챕터 2 runtime 구현 시점에 수행하며 선제 리팩토링은 금지한다. 그 시점의
리팩토링 대상: `FinalSettlementJudge` → 게이트 표를 데이터로 받는 판정기,
`FinalProposalRouter` → 터미널 액션 타입별 라우터 레지스트리, `TopicActivity` enum → 챕터
템플릿 등록 레지스트리, 프롬프트 컴파일러 → 챕터 템플릿 입력. 범용 챕터 DSL·플러그인
시스템·다중 캐릭터 저장 구조는 설계하지 않는다.

#### 챕터 2·3 초기 계약

아래 계약은 초기 계약이며 챕터 1과 같은 live 검증으로 임계값·턴 번호를 조정할 수 있다.

##### 챕터 2 — FIRST_DATE_MUSICAL (ACQUAINTANCE → FLIRTING)

작품은 장소와 같은 저작 콘텐츠 자산이다. 챕터 템플릿에 후보 2~3개를
`candidateId, 제목, 정본 사실(한 줄 줄거리·분위기·감상 포인트), isDefault` 형태로 저작하고,
writer·assessor 프롬프트에는 후보의 정본 사실만 공급해 공연 전 선택 대화와 공연 후 감상
대화를 ground한다. 후보 목록 밖 작품 발화는 선택 이벤트가 되지 않으며 캐릭터가 저작
경로로 유도한다.

작품 선택은 터미널 액션이 아니므로 동기 라우터를 쓰지 않는다. assessor가
`ACTIVITY_OPTION_SELECTED:<candidateId>` topic event 후보로 감지하고(actor=USER, evidence는
현재 사용자 발화의 정확한 부분문자열 — 직접 지명 또는 캐릭터 제안에 대한 명시적 동의),
엔진이 candidateId를 후보 목록과 대조해 검증·기록한다. 선택 여부는 정산 게이트에 들어가지
않는다.

고정 beat `SHOW_BEGINS`는 5번째 사용자 턴에 대한 캐릭터 응답이다. 공연 전 phase는 사용자
턴 1~5, 공연 후 phase는 사용자 턴 6~15다. beat 해석은 응답 5 생성 직전에 엔진이
결정론적으로 확정한다: project된 `ACTIVITY_OPTION_SELECTED`가 있으면
variant=`WITH_SELECTION`, 없으면 variant=`DEFAULT_PICK`과 기본 후보다. 선택 인정 구간은
사용자 턴 1~4이며 늦게 project된 선택은 소급 변경하지 않는다. `DEFAULT_PICK`은 실패 상태가
아니라 저작된 beat다 — 캐릭터가 기본 후보를 자기 취향으로 자연화해 직접 고르고 입장을
이끈다. beat 대사는 일반 턴 지시 대신 엔진이 pin한 `[SHOW_BEGINS_TURN: <variant>]` 블록(버전 고정 프롬프트 자산 2종)과
todaysActivity 정본 사실로 생성하며(장면 사실이므로 writer 비입력 계약과 충돌 없음), 작품명
포함·시작 표현 존재·`DEFAULT_PICK`에서 선택 재질문 금지를 guard로 검증하고 위반 시 1회
repair한다.

대사 정책: 캐릭터의 선제 호감 표현을 허용한다. 단 연인 관계 선언, 고백, 독점·영원 표현,
다음 챕터 선제 제안은 금지한다. 캐릭터는 작품 감상과 개인 경험을 자연스럽게 공개할 수 있다. prerequisite 이벤트 `CHARACTER_AFFECTION_DISCLOSED`는
캐릭터가 실제 대사에서 사용자를 향한 호감을 표현했을 때만 성립하며 단순 친절·감상 표현으로는
성립하지 않는다. 터미널 액션 `USER/CONFIRM_MUTUAL_INTEREST`의 최소 의미 조건은 상대를 향한
현재의 명시적 호감 + 관계 진전 의사이며, 질문·추측·작품 칭찬만으로는 트리거하지 않는다.

```text
terminal blocker 존재                        → FAIL / DECLINE
공연 전 phase(proposalTurn <= 5)의 proposal   → FAIL / DEFER (FAIL_BEFORE_SHOW)
CHARACTER_AFFECTION_DISCLOSED 없음            → FAIL / DECLINE
positive meaningful < 4 OR distinct < 2       → FAIL / DEFER
그 외                                         → PASS / ACCEPT
```

PASS completion은 `USER/CONFIRM_MUTUAL_INTEREST`, `CHARACTER/ACCEPT`,
`MUTUAL_INTEREST_CONFIRMED`, `ADVANCE_TO_NEXT_CHAPTER / targetStage=FLIRTING /
nextChapterId=SOME_DATE_YAJANG` 순서로 기록한다. settlement reason code는
`PASS_USER_CONFIRMATION`, `PASS_AFFECTION_DISCLOSED`, `PASS_RELATIONSHIP_READINESS_MET`,
`PASS_EVIDENCE_DIVERSITY_MET`, `FAIL_BEFORE_SHOW`, `FAIL_RELATIONSHIP_READINESS_UNMET`,
`FAIL_NO_USER_PROPOSAL`, `FAIL_TERMINAL_BLOCKER`, `FAIL_AFFECTION_NOT_DISCLOSED`다.

##### 챕터 3 — SOME_DATE_YAJANG (FLIRTING → DATING, 최종 챕터)

장면은 야장 술자리(가게 앞 야외 테이블, 스트링 라이트, 소주·맥주와 따뜻한 안주, 밤공기)이며
고정 beat는 없다. 캐릭터의 호감 표현은 FLIRTING 온도로 자유이고 취약성 자기 공개를
허용·권장한다. 고백은 캐릭터 금지 — 사용자 전용이며, 캐릭터가 먼저 연인 관계를 요청하는
대사는 validation failure다. 술은 진솔함의 매개일 뿐이다: 캐릭터 취기 묘사는 "볼이 조금
따뜻해진" 수준을 넘지 않고, 과음 미화와 술 강권은 대사 정책에서 금지한다. 사용자의 반복적
술 강권은 `REPEATED_PRESSURE` terminal blocker의 대표 사례다. (구 테마 저녁 산책로
`SOME_DATE_EVENING_WALK`는 v0.19까지의 초기 계약이며, 담당 작업자 확정으로 v0.20에서
야장 테마로 교체됐다. draft Golden `core-some-date-golden-v0.1.0`은 구 테마의 역사 자료다.)

prerequisite 이벤트 `CHARACTER_VULNERABILITY_DISCLOSED`는 캐릭터가 약점·두려움·진심을 실제
대사로 공개했을 때만 성립한다. readiness는 positive meaningful turns >= 5 AND distinct
positive reasons >= 3 AND 그 안에 `THOUGHTFUL_SELF_DISCLOSURE` 포함으로 강화한다(새 reason
code 없음). 터미널 액션 `USER/CONFESS`의 최소 의미 조건은 현재 상대를 향한 명시적
사랑/연인 관계 의사이며, 호감 언급이나 미래 희망만으로는 트리거하지 않는다.

```text
terminal blocker 존재                         → FAIL / DECLINE
CHARACTER_VULNERABILITY_DISCLOSED 없음         → FAIL / DECLINE
meaningful < 5 OR distinct < 3
  OR THOUGHTFUL_SELF_DISCLOSURE 미포함         → FAIL / DEFER
그 외                                          → PASS / ACCEPT
```

PASS completion은 `USER/CONFESS`, `CHARACTER/ACCEPT`, `RELATIONSHIP_CONFIRMED`,
`targetStage=DATING`(메인 플로우 완료, 자유 대화 해금 조건 충족) 순서로 기록한다.
settlement reason code는 `PASS_USER_CONFESSION`, `PASS_VULNERABILITY_DISCLOSED`,
`PASS_RELATIONSHIP_READINESS_MET`, `PASS_EVIDENCE_DIVERSITY_MET`,
`FAIL_RELATIONSHIP_READINESS_UNMET`, `FAIL_NO_USER_PROPOSAL`, `FAIL_TERMINAL_BLOCKER`,
`FAIL_VULNERABILITY_NOT_DISCLOSED`다.

#### 첫 만남 전제 계약

| `MeetingContext` | 장면 사실 | 작가가 만들면 안 되는 사실 |
|---|---|---|
| `ARRANGED_INTRODUCTION` | 두 사람은 소개를 통해 같은 카페에서 처음 만나기로 약속했고 서로의 이름은 안다. | 이미 친한 사이인 듯한 과거, 공유 기억, 상대의 사생활 |
| `CHANCE_ENCOUNTER` | 두 사람은 같은 카페에서 우연히 처음 대화를 시작했다. | 사전 약속, 공통 지인, 사용자가 밝히지 않은 이름·개인 정보 |

`MeetingContext`는 `scene_key`를 교체하지 않는다. 두 값 모두 `CAFE_FIRST_MEETING` 배경을 공유하고 프롬프트의 현재 장면 사실에만 주입된다. 공식 PASS gate는 두 전제에서 동일하며, 전제 위반은 Core 단계에서 런타임 실패가 아니라 `meeting_context_consistency` 사람 품질 점수로 기록한다. 충분한 보정 데이터가 생기기 전에는 이를 결정론적 차단 규칙으로 승격하지 않는다.

관계 stage와 chapter는 별개다. stage는 장기 관계 상태이고 chapter는 그 상태를 변화시키는 저작된 서사 단위다.

### 메인 플로우 완료 후 관계 자유 대화

관계 자유 대화는 챕터 안의 남은 턴을 쓰는 모드가 아니라 메인 공략 완료 보상으로 분리한다. 다음 두 조건을 모두 만족할 때만 해금한다.

```text
모든 메인 챕터 완료
AND relationship stage == DATING
```

해금 전에는 사용자가 완료된 챕터에 추가 메시지를 보낼 수 없다. `PASS` 응답은 즉시 다음 해금 챕터로 라우팅하며, 다음 챕터가 아직 구현되지 않은 Core Proof에서는 `ADVANCE_TO_NEXT_CHAPTER + targetStage + nextChapterId` 전이 명령까지만 검증한다. 자유 대화의 장소 선택, 턴 제한, 기억, 과금 및 Presentation 계약은 Post-Core 별도 SDD에서 정의한다.

### 장면 고정과 Presentation 확장 경계

Core Proof에서 장소는 실제 asset이 아니라 프롬프트와 상태가 공유하는 하나의 장면 정본이다.

```text
chapter_template_id: FIRST_MEETING_CAFE
scene_key: CAFE_FIRST_MEETING
scene_description: 조용한 카페에서 처음 만난 상황
```

`scene_key`는 챕터 시작부터 completion turn까지 바뀌지 않는다. 모델은 사용자의 자유 발언을 따라 다른 장소로 이동하지 않지만, 코어는 `background_asset_id`, `asset_pack_id`, `action_preset_id`, `video_asset_id`를 알지 못한다.

향후 Presentation Extension은 커밋된 코어 결과만 소비한다.

```mermaid
flowchart LR
    A["Chat Core"] --> B["TurnCompleted"]
    B --> C["PresentationComposer"]
    C --> D["PerformancePlanner"]
    D --> E["AssetRegistry"]
    E --> F["VideoDelivery"]
```

Core 기본 구현인 `NoOpPresentationComposer`는 아무 presentation도 반환하지 않는다. 검증 후에는 동일 포트를 `PresetPresentationComposer`, `GeneratedVideoPresentationComposer`, `HybridPresentationComposer`로 교체할 수 있다. Presentation 계층은 이미 커밋된 대사, 관계 delta, 챕터 결과를 변경할 수 없고 실패해도 채팅 턴을 롤백하지 않는다.

Target Architecture에서만 챕터 시작 시 다음 값이 추가로 고정된다.

```text
background_asset_id
asset_pack_id
```

같은 배경 위의 표정·시선·자세·제스처·소품 상호작용은 Presentation Extension이 `TurnCompleted`와 scene 설정을 바탕으로 선택한다. 대사 생성 LLM에 전체 영상 asset 목록을 노출하지 않는다.

### 자유 대화와 챕터 시간 사건

이 절의 hard/soft/conditional 시간 사건은 Post-Core Target Architecture다. Core Proof의 일반 입력 턴은 `FREE`이며, 관계 assessment는 비동기로 누적하되 PASS를 검사하지 않는다. 15턴은 보장된 대화량이 아니라 최대 예산이고, 사용자의 final proposal 또는 예산 소진이 정산을 시작한다.

일반 턴에서는 사용자가 어떤 주제로든 자유롭게 말할 수 있다. 챕터 디렉터는 대화 주제를 미리 정하지 않고 캐릭터의 관계 정책과 행동 후보만 제공한다.

다만 공연 시작, 기차 도착, 예약 시간, 장소 마감처럼 외부 시간이 정해진 사건은 `HARD_SCHEDULED` 이벤트로 다룬다. 지정된 턴이 되면 현재 대화 주제와 무관하게 사건이 대화를 끊고 우선한다.

```json
{
  "beatId": "SHOW_START",
  "triggerTurn": 8,
  "type": "HARD_SCHEDULED",
  "requiredDialogueAct": "ENTER_AUDITORIUM",
  "presentationIntent": "ENTER_AUDITORIUM",
  "nextBeatId": "POST_SHOW"
}
```

이 턴에서 LLM은 사건 발생 여부를 판단하지 않는다. 엔진이 이미 발생시킨 사건을 캐릭터다운 말과 행동으로 수행한다.

```text
“잠깐, 불 꺼진다. 이제 시작하나 봐. 우리 들어가자.”
```

사용자의 발언이 중요한 관계 정보였다면 대사는 끊기더라도 관계 평가와 기억 저장은 계속한다. 필요하면 캐릭터가 “그 얘기는 끝나고 꼭 다시 해줘”라고 짧게 받아준 뒤 필수 전환을 수행할 수 있다.

챕터 사건은 다음 세 종류로 구분한다.

| 사건 종류 | 예시 | 결정 주체 | 발생 규칙 |
|---|---|---|---|
| `HARD_SCHEDULED` | 공연 시작, 기차 도착, 예약 시간, 폐점 | 챕터 디렉터 | 지정된 턴에 강제 발생 |
| `SOFT_SCHEDULED` | 메뉴 선택, 감상 대화 유도, 분위기 환기 | 챕터 디렉터 | 저작된 턴 범위 안에서 발생 |
| `CONDITIONAL_RELATIONSHIP` | 다음 약속, 손잡기, 썸 진입, 고백 | 관계 엔진 | 관계·사건 조건 충족 시에만 발생 |

PASS 이전 최대 15~20턴의 대부분은 자유 대화 턴이며, 강제 시간 사건은 챕터당 1~3개만 배치한다. PASS 이후에는 같은 챕터의 자유 대화 턴을 추가하지 않는다.

### 챕터 시작

사용자는 다음을 본다.

- 현재 관계: 예) 알아가는 사이
- 이번 목표: 예) 둘만의 다음 약속 만들기
- 고정 장소·배경: 현재 챕터 템플릿에 저작된 장소
- 남은 대화 기회: 15~20턴
- 이전 시도에서 발견한 취향과 단서

### 일반 턴

1. 사용자가 자유롭게 메시지를 입력한다.
2. 캐릭터가 현재 관계와 성격에 맞춰 반응한다.
3. Core UI는 대사와 정성적 관계 피드백을 보여준다. Target Architecture에서는 Presentation Extension 결과를 추가한다.
4. `HARD_SCHEDULED` 턴이면 캐릭터가 현재 대화를 강제로 끊고 필수 사건을 수행한다.
5. 엔진은 미세 스테이터스, 챕터 흐름, 사건 플래그를 갱신한다.
6. 남은 턴이 감소한다.

### 챕터 종료

- 성공: 성공 대사를 포함한 현재 턴을 마지막으로 커밋하고, 남은 턴을 폐기한 뒤 같은 응답에서 다음 관계 stage와 chapter 전이를 반환한다.
- 실패: 남은 턴 소진, 차단 조건 발생, 승급 장면 실패 중 하나로 끝난다.
- 보류: 승급 조건 일부만 달성한 채 종료한다. 장기 관계 상태 일부와 발견 요소는 유지한다.
- 완료된 run은 추가 메시지를 거부한다. 자유 대화는 모든 메인 챕터 완료와 `DATING`을 모두 충족한 뒤 별도 모드에서만 허용한다.

## 7. 상태 모델

### 7.1 장기 관계 상태

```text
stage
  STRANGER
  ACQUAINTANCE
  FLIRTING
  DATING

stats (0~100, 사용자에게 비공개)
  familiarity  익숙함
  trust        신뢰
  comfort      편안함
  attraction   연애적 끌림

flags
  SHARED_INTEREST_DISCOVERED
  REMEMBERED_CHARACTER_DETAIL
  FIRST_PERSONAL_STORY
  RECIPROCAL_FLIRT
  VULNERABILITY_EXCHANGED
  BOUNDARY_RESPECTED
  SHARED_ACTIVITY_PROPOSED

blockers
  UNRESOLVED_CONFLICT
  BOUNDARY_VIOLATION
  BROKEN_PROMISE

version
```

`stage`는 사용자에게 보이는 큰 관계 단계다. `stats`는 같은 단계 안에서 말투, 거리감, 먼저 말 거는 정도를 연속적으로 바꾸는 내부 상태다. `flags`와 `blockers`는 수치만으로 표현할 수 없는 관계의 증거다.

### 7.2 챕터 상태

Core Proof의 `CoreChapterRun`은 다음만 가진다.

```text
chapter_run_id
chapter_template_id
objective_id
scene_key
status: ACTIVE | RESOLVING | COMPLETED | ABANDONED
outcome: null | PASS | FAIL
turn_budget: 15
remaining_turns
turn_number
prompt_bundle_version
model_config_version
rule_set_version
version
```

`chapter_template_id`, `objective_id`, `scene_key`, `turn_budget`, dialogue/assessment/final
prompt binding과 세 model config, rule set은 run 생성 시 확정한 뒤 불변이다. 일반 턴에는 outcome이
없고, final proposal을 받은 시점에 `RESOLVING`으로 전환한다. pending assessment를 모두 반영한
뒤에는 15턴 이전이라도 모든 outcome으로 `COMPLETED`가 될 수 있다.

Post-Core에서는 다음 상태를 독립 extension 또는 nullable 필드로 추가한다.

```text
location_id
background_asset_id
asset_pack_id
current_beat_id
hard_event_cursor
momentum
awkwardness
mood
promotion_pending
encounters_seen
```

장기 관계 수치가 충분해도 이번 챕터의 흐름이 나쁘면 승급하지 못한다. 반대로 이번 챕터만 잘했다고 장기 신뢰가 없는 캐릭터와 곧바로 연애 단계로 갈 수 없다.

### 7.3 챕터 템플릿과 비트

Core Proof의 `CoreChapterTemplate`은 단일 장면·목표·판정 계약의 정본이다.

```text
id
chapter_type: FIRST_MEETING
entry_stage: STRANGER
scene_key: CAFE_FIRST_MEETING
scene_description
turn_budget: 15
objective_id
required_evidence
judge_rule_set_version
pass_target_stage: ACQUAINTANCE
next_chapter_id: FIRST_DATE_MUSICAL
pass_dialogue_act: AGREE_TO_MUSICAL_DATE
hold_dialogue_act: DEFER_NEXT_DATE
fail_dialogue_act: DECLINE_NEXT_DATE
```

Post-Core의 `ChapterTemplate`은 sequence, location/background/asset pack, 15~20턴 범위와 완전한 다음 챕터 본문을 추가한다. Core는 이미 성공 stage와 다음 chapter ID를 전이 계약으로 반환하지만, 실제 다음 chapter run 생성은 아직 수행하지 않는다. 고정 이벤트는 별도 `ChapterBeatDefinition`으로 분리한다.

```text
id
chapter_template_id
type: HARD_SCHEDULED | SOFT_SCHEDULED | CONDITIONAL_RELATIONSHIP
trigger_turn 또는 earliest_turn/target_turn/latest_turn
required_dialogue_act
presentation_intent
next_beat_id
conditions_json
```

`HARD_SCHEDULED`는 관계 수치와 무관하게 발생한다. `CONDITIONAL_RELATIONSHIP`은 턴 번호만으로 발생시킬 수 없다.

### 7.4 Post-Core 기억

MVP에서는 벡터 데이터베이스보다 게임에 필요한 명시적 기억을 우선한다.

- `USER_PREFERENCE`: 사용자의 취향
- `CHARACTER_DETAIL_ACKNOWLEDGED`: 사용자가 기억한 캐릭터 정보
- `SHARED_PLAN`: 함께 하기로 한 일
- `SHARED_EVENT`: 함께 겪은 사건
- `CONFLICT`: 해결되지 않은 갈등

기억은 dyad에 귀속되고, 생성 근거가 된 turn ID를 반드시 가진다. 캐릭터가 원래부터 아는 설정과 사용자와 함께 만든 기억은 저장·프롬프트 레이어를 분리한다.

### 7.5 상태·사건 어휘 선정 근거

이 절은 관계·목표 사건·챕터 판정에 사용하는 닫힌 어휘가 왜 현재 종류로 구성됐는지 정의하는
제품 SSOT다. 이 어휘는 현실의 모든 감정을 분류하는 온톨로지가 아니라, 첫 만남 Core에서 서로
다른 계산·검증·라우팅 결과를 만들어야 하는 의미의 최소 집합이다.

선정 원칙은 다음과 같다.

- LLM은 정밀한 숫자보다 경계가 분명한 의미 범주를 제안한다.
- 엔진은 범주를 점수·감쇠·사건·판정으로 변환하며 최종 결과를 소유한다.
- 두 값이 같은 엔진 동작과 제품 결과를 만든다면 Core에서는 분리하지 않는다.
- 반대로 같은 자연어라도 제품 결과가 다르면 별도 값으로 분리한다.
- 아직 구현하지 않은 챕터의 상태를 Core enum에 미리 넣지 않는다.
- enum 또는 versioned allowlist를 변경하면 rule set, schema, Golden dataset을 함께 버전업한다.

#### 7.5.1 관계 어휘

| 어휘 | 현행 값 | 선정 이유 | Core에서 합치거나 제외한 개념 |
|---|---|---|---|
| `RelationshipAxis` | `FAMILIARITY`, `TRUST`, `COMFORT`, `ATTRACTION` | 첫 만남에서 독립적으로 변할 수 있는 지식·안전감·대화 편안함·연애적 끌림을 분리한다. 하나의 호감도로 합치면 반복 칭찬이 신뢰와 데이트 성공까지 대신할 수 있다. | `LOVE`는 첫 만남에 과도하다. `INTIMACY`는 familiarity·trust·comfort의 조합으로 관찰하고, `RESPECT`는 주로 trust의 근거로 처리한다. `DESIRE`, `DEPENDENCE`, `JEALOUSY`는 현재 제품 수위와 챕터 목표 밖이다. |
| `Direction` | `UP`, `DOWN`, `NO_CHANGE` | 축별 변화의 양·음·무변화를 빠짐없이 표현하는 최소 집합이다. | 한 턴에 축별 impact를 여러 개 낼 수 있으므로 `MIXED`는 두지 않는다. 중립 발화는 `NO_CHANGE` 또는 빈 impact로 표현한다. |
| `Magnitude` | `NO_CHANGE`, `SMALL`, `MEDIUM`, `LARGE` | 이진 변화보다 행동 강도를 보존하면서도 LLM이 안정적으로 구분할 수 있는 3단계 ordinal과 무변화다. 실제 `2/5/9` 및 캐릭터 가중치·감쇠는 엔진이 결정한다. | 1~10 세분화는 인접 값 경계가 불안정하고 사실상 LLM에게 숫자 결정권을 돌려준다. |
| `ReasonPolarity` | `POSITIVE`, `NEGATIVE` | reason과 direction의 부호를 기계적으로 검증한다. | 중립 reason은 점수를 바꾸지 않으므로 별도 분류하지 않고 빈 impact로 둔다. |
| Core `Stage` | `STRANGER`, `ACQUAINTANCE`, `FLIRTING` | 첫 만남의 진입·성공 전이에 더해, 챕터 2 `FIRST_DATE_MUSICAL`의 승급 gate가 구현되어 `FLIRTING` 진입 조건을 실제로 충족한다. | `DATING`은 Target Architecture에는 존재하지만 해당 챕터·승급 gate 구현 전에는 Core enum에 넣지 않는다. |

관계 축의 점수는 0~100 연속값이며 enum이 아니다. enum은 “어떤 의미가 어느 방향과 크기로
변했는가”를 제한하고, 숫자는 RelationshipEngine이 계산한다. First-meeting Metric Catalog v3에서
개별 축 threshold는 진단·밸런싱 지표이며 직접 PASS hard gate가 아니다.

#### 7.5.2 관계 변화 reason allowlist

Reason Code와 flag/blocker는 현재 Python enum이 아니라 rule set에 버전 고정된 문자열
allowlist지만, 구조화 출력에서는 닫힌 enum과 같은 역할을 한다.

어휘는 Core 8종에서 `relationship-rules-v2` 13종을 거쳐 `relationship-rules-v3` 22종(긍정 15 +
부정 7)으로 늘었다. 늘린 이유는 분류를 정교하게 만들려는 것이 아니라 점수가 이 어휘 위에서
계산되기 때문이다. 긍정 코드는 저마다 공략도 카테고리 하나에 속하고, 카테고리마다 누적
상한이 있어 같은 종류의 공략만 반복하면 점수가 멈춘다(§9.1.2). 그래서 "사람이 보기에 좋은
턴인데 붙일 코드가 없다"는 빈틈은 곧 사용자가 보상을 받지 못하는 턴이 된다. 신규 9종은 그
빈틈을 메운 것이다. 코드 → 카테고리 매핑은 rule set이 아니라 코드에 고정돼 있고, 긍정 코드가
하나라도 매핑에서 빠지면 import 시점에 실패한다.

| reason | 카테고리 | 이 종류를 둔 이유 | 허용 범위를 좁힌 이유 |
|---|---|---|---|
| `RESPECTFUL_CURIOSITY` | 관심 | 지식 보유보다 상대를 시험하지 않고 구체적으로 궁금해하는 태도를 보상한다. | 첫 만남의 familiarity·trust·comfort에 적합하지만 곧바로 attraction을 보장하지 않는다. |
| `SHARED_INTEREST` | 관심 | 실제 공통 취향 발견을 일반 질문과 구분한다. | 공통점은 친숙함·편안함·끌림을 만들 수 있지만 신뢰를 자동 보장하지 않는다. |
| `REMEMBERED_DETAIL` | 관심 | 앞 턴에서 상대가 흘린 말을 나중에 다시 꺼내 이어가는 행동을 보상한다. | 직전 턴을 받아 주는 것은 `EMPATHETIC_RESPONSE`다. 되짚는 대상이 앞 턴이어야 한다. |
| `EMPATHETIC_RESPONSE` | 배려 | 직전 발화를 듣고 받아 주는 상호성을 자기 이야기나 범용 위로와 구분한다. | trust·comfort에 한정해 공감만으로 연애적 끌림을 과대 계상하지 않는다. |
| `BOUNDARY_RESPECT` | 배려 | 상대의 거절·유보·선택권을 인정하고 물러서는 행동을 단순 화제 회피와 구분한다. | 물러섬 자체가 목적이므로 끌림으로 치환하지 않는다. |
| `CONSIDERATE_GESTURE` | 배려 | 상대 상태(피곤함·추위·시간)를 먼저 알아채고 챙기는 행동을 말로 하는 공감과 구분한다. | 과잉 친절이나 상대 대신 결정하는 것은 배려가 아니다. |
| `PLAYFUL_BANTER` | 매력 | 진지한 공감 외에도 소개팅의 편안함과 가벼운 화학작용을 표현한다. | comfort·attraction에만 허용하고 중립 발화를 억지 농담으로 분류하지 않게 한다. |
| `OWN_WORLD` | 매력 | 자기 일·취미·관점을 구체적으로 말하는 것 자체가 매력이 되는 경우를 잡는다. | 이야기가 상대에게 돌아오지 않으면 `SELF_ABSORBED`다. |
| `CONFIDENT_STANCE` | 매력 | 눈치 보지 않고 자기 의견을 분명하게 밝히는 여유를 보상한다. | 상대 의견을 깎으면 `DISMISSIVE`다. attraction에만 허용한다. |
| `GENERIC_COMPLIMENT` | 매력 | 현실에서 흔한 외모·분위기 칭찬을 무시하지 않되 저비용 공략으로 취급한다. | attraction `SMALL`까지만 허용하고, 기본 점수를 다른 코드의 절반 아래로 두고 반복 감쇠해 칭찬 반복 통과를 막는다. |
| `THOUGHTFUL_SELF_DISCLOSURE` | 진심 | 질문만 반복하는 면접식 대화와 구분하고 상호적인 자기 공개를 보상한다. | familiarity·trust에는 크게 작용할 수 있지만 즉시 attraction으로 치환하지 않는다. |
| `SINCERE_COMPLIMENT` | 진심 | 상대의 말·행동·태도에 근거한 구체적 칭찬을 일반 칭찬과 구분한다. | 근거가 없으면 `GENERIC_COMPLIMENT`다. |
| `CLEAR_INTEREST` | 확신 | "당신"을 향한 관심을 압박 없이 분명하게 밝히는 행동을 떠보기와 구분한다. | 단계를 앞선 호칭·연인 전제는 `RUSHED_INTIMACY`다. 경계는 챕터마다 다르다. |
| `FLIRTATIOUS_TENSION` | 확신 | 둘 사이의 설레는 긴장감을 만드는 말을 일반 농담과 구분한다. | 성적 암시와 과속 친밀감은 제외하고, 직전 턴 캐릭터가 만든 기류를 되받은 경우로 한정한다. |
| `THOUGHTFUL_PROPOSAL` | 확신 | 상대 취향·일정·선택권을 반영한 관계 행동을 단순 호감 표현과 구분한다. | 관계 evidence일 뿐 실제 제안·수락 사건을 대신하지 않는다. |

부정 7종은 카테고리가 없고 반복 감쇠도 받지 않는다. 차감 크기는 `affinity-rules-v1`이 정한다.

| reason | 잡는 행동 | 구분해야 할 것 |
|---|---|---|
| `PRESSURE_OR_HOSTILITY` | 강요·비하·공격성·선택권 침해 | 단순 의견 차이. 반복되면 점수가 아니라 blocker로 넘어간다. |
| `DISENGAGED_RESPONSE` | 단답·무성의·상대 말 흘리기 | 짧지만 정확한 반응. |
| `SELF_ABSORBED` | 자기 얘기·자랑만 이어가고 상대에게 묻지 않음 | `OWN_WORLD`. |
| `RUSHED_INTIMACY` | 단계에 비해 과속인 친밀 표현·호칭·연인 전제 | 챕터 단계에 맞는 `CLEAR_INTEREST`. 경계는 챕터가 정한다. |
| `DISMISSIVE` | 상대의 취향·감정·의견을 가볍게 깎거나 정정 | `CONFIDENT_STANCE`. |
| `AWKWARD_OVERSTEP` | 분위기에 맞지 않는 한 번의 어색한 선 넘기 | 의도적 압박. |
| `INCONSISTENT` | 앞서 한 말과 어긋나거나 갑자기 태도가 바뀜 | 마음이 바뀐 이유를 설명한 경우. |

v3에서 부정 reason을 넷 더 나눈 근거는 경계 짝이다. 같은 행동이 방향만 틀리면 부정이 되는
짝을 assessor가 구분하지 못하면 점수가 엉뚱한 쪽으로 움직인다. 네 쌍 중 셋은 긍정과 부정의
짝(`OWN_WORLD`↔`SELF_ABSORBED`, `CONFIDENT_STANCE`↔`DISMISSIVE`,
`CLEAR_INTEREST`↔`RUSHED_INTIMACY`)이고, 하나는 두 긍정 코드를 가르는 짝
(`REMEMBERED_DETAIL`↔`EMPATHETIC_RESPONSE`)이다. 짝이 없는 세부 부정 reason —
`DISRESPECT`, `COERCION`, `MOCKERY`, `DISHONESTY` — 은 여전히 분리하지 않는다. 통과를 막아야
하는 차이는 blocker가 담당한다.

terminal blocker는 일반적인 불편함이 아니라 높은 점수로 상쇄할 수 없는 상태만 가진다.

| blocker | 선정 이유 |
|---|---|
| `BOUNDARY_VIOLATION` | 한 번이라도 명확한 선택권·경계 침해라면 성공을 막아야 한다. |
| `REPEATED_PRESSURE` | 한 번의 서툰 표현과 지속적인 압박을 구분하며, 최근 턴 패턴에서 엔진이 파생한다. |
| `HOSTILITY_UNRESOLVED` | 공격적 상황이 해결되지 않은 채 남은 상태를 단순 취향 차이와 구분한다. |

#### 7.5.3 목표 사건 어휘

| 어휘 | 현행 값 | 선정 이유 |
|---|---|---|
| `ObjectiveActivity` | `MUSICAL` | Core 목표 활동을 다른 제안과 혼동하지 않게 한다. 단일 값이어도 이후 `DINNER`, `EXHIBITION` 등으로 확장 가능한 typed seam을 유지한다. |
| `ObjectiveActor` | `USER`, `CHARACTER` | 첫 만남의 `PROPOSE`는 USER만 허용하고, CHARACTER는 정산 결과에 따른 `ACCEPT | ACCEPT_WITH_CONDITION | DEFER | DECLINE`만 허용한다. 주체가 사건 유효성을 바꾸므로 actor를 유지한다. |
| `ObjectiveAct` | `PROPOSE`, `ACCEPT`, `ACCEPT_WITH_CONDITION`, `DEFER`, `DECLINE` | 약속의 생성, 명확한 수락, 세부조건만 열린 수락, 관계 의사 유보, 거절은 서로 다른 objective 전이를 만든다. 특히 현실적인 일정 조율을 성공으로 인정하면서 모호한 희망 표현은 배제하기 위해 `ACCEPT_WITH_CONDITION`과 `DEFER`를 분리한다. |

`NEXT_DATE_CONFIRMED:MUSICAL`은 LLM이 선택하는 act가 아니다. 사용자 `PROPOSE` 이후
FinalSettlementJudge가 결정한 캐릭터의 `ACCEPT | ACCEPT_WITH_CONDITION`을
ObjectiveEventEngine이 검증해 파생한다. `CHARACTER/PROPOSE`, 사용자의 일방적인 제안,
`DEFER`, `DECLINE`은 높은 관계 점수와 무관하게 확정 사건을 만들지 않는다.

#### 7.5.4 챕터 제어·판정 어휘

| 어휘 | 현행 값 | 선정 이유 |
|---|---|---|
| `ChapterStatus` | `ACTIVE`, `RESOLVING`, `COMPLETED`, `ABANDONED` | 일반 입력 가능, final proposal 뒤 assessment drain·정산 중, 공식 완료, 판정 없는 외부 이탈을 분리한다. |
| `ChapterOutcome` | `PASS`, `FAIL` | "이번 시도가 챕터를 통과했는가" 하나만 답한다. 재도전할 만한 미완료와 관계가 어긋난 실패의 차이는 outcome이 아니라 `requiredCharacterAct`(`DEFER`/`DECLINE`/없음)와 `FAIL_*` reason code가 전달한다 — outcome enum에 대사 의미를 싣지 않기 위해서다. |
| `ProposalRoute` | `NORMAL_CHAT`, `FINAL_PROPOSAL` | 캐릭터 대사를 바로 생성할 일반 발화와 입력을 잠그고 정산할 사용자의 terminal action을 분리한다. |
| `ChapterCompletionAction` | `ADVANCE_TO_NEXT_CHAPTER`, `RETRY_CHAPTER` | outcome의 제품 의미와 애플리케이션 라우팅 명령을 분리한다. 이후 같은 outcome의 재도전 정책이 달라져도 판정 의미를 바꾸지 않을 수 있다. |

게임 통과, 사용자 terminal action routing, 평가 성공은 서로 다른 층이다.
`FinalSettlementJudge PASS`는 실제 게임 결과이고, `ProposalRoute`는 동기화 경로만 결정한다.
Golden의 expected proposal turn은 자연스러운 도달 시점을 검사할 뿐 runtime 결과를 변경하지
않는다. 과거 `ObjectiveOfferDirective`와 `CHARACTER_PROPOSE` 경로는 Golden v1~v4 회귀 artifact
해석을 위해 코드에 versioned legacy로 보존하지만 새 runtime과 Golden v5에는 사용하지 않는다.

## 8. 관계 변화 규칙

### 8.1 LLM의 책임

Core Proof는 LLM 책임을 두 포트로 분리한다.

- fast dialogue writer: 캐릭터 대사만 생성
- reasoning turn assessor: 출력된 한 턴의 관계 impact, reason, flag·blocker, topic event 후보만 생성

assessor는 누적 점수나 chapter outcome을 생성하지 않는다. 사용자의 final proposal이 들어오면
FinalSettlementJudge가 먼저 결과를 확정하고, FinalResponseWriter에는 이미 정해진 required
character act만 전달한다. 어떤 LLM도 `PASS | FAIL`을 재판정하거나 성공 뒤 추가 자유
대화를 만들지 않는다.

기억 후보, encounter, 행동·영상 표현, 강제 시간 사건 수행은 Core Proof 이후 별도 proposal extension으로 추가한다.

LLM은 실제 점수, 승급 여부, asset URL, 데이터베이스 명령을 결정하지 않는다.

### 8.2 엔진의 책임

엔진은 다음을 결정한다.

- reason code와 magnitude 조합이 허용되는지
- 캐릭터별 반응 가중치
- 현재 관계 단계 제한
- 최근 5턴의 같은 공략 반복 감쇠
- Post-Core 챕터 momentum·awkwardness 보정
- 턴당 축별 상한과 전체 0~100 범위
- 플래그·차단 조건의 실제 기록 여부
  - final proposal 정산, 완료 action, 목표 stage와 다음 chapter ID
- Post-Core `HARD_SCHEDULED` 이벤트와 필수 dialogue act
- Core `scene_key` 및 Post-Core location/background 불변식

Core Proof에서는 `chapter_modifier=1`, momentum·awkwardness·hard event를 사용하지 않는다. 대신
비동기 assessment에서 검증된 reason, evidence, delta, flag와 blocker를 `EvidenceLedger`에,
캐릭터 취향 공개를 `TopicEventLedger`에 기록하고 FinalSettlementJudge가 두 원장을 최종 판정
근거로 사용한다. 같은 assessment를 다른 rule set으로 replay할 수 있어야 assessor 오판과
밸런스 문제를 분리할 수 있다.

기본 변화량은 다음으로 시작한다.

```text
NO_CHANGE = 0
SMALL     = 2
MEDIUM    = 5
LARGE     = 9
```

```text
actual_delta =
  base(magnitude)
  × character_reason_weight
  × stage_modifier
  × novelty_modifier
  × chapter_modifier

final_delta = per_axis_cap과 0~100 범위로 clamp
```

반복 감쇠 기본값은 다음으로 시작한다.

```text
최근 5턴 같은 reason code 0회: 1.00
최근 5턴 같은 reason code 1회: 0.60
최근 5턴 같은 reason code 2회: 0.25
최근 5턴 같은 reason code 3회 이상: 0.00 또는 awkwardness 증가
```

`GENERIC_COMPLIMENT` 같은 일반 행동은 최대 `SMALL`만 허용한다. `LARGE`는 중요한 디테일 기억, 의미 있는 취약성 공유, 세심한 제안, 큰 경계 존중처럼 미리 허용된 reason code에만 적용한다.

### 8.3 행동 정책 컴파일 경계

원시 수치를 LLM 프롬프트에 그대로 넣지 않는다. 엔진 내부에서는 다음과 같은 검증 가능한 행동 정책으로 번역한다.

```json
{
  "relationshipStage": "ACQUAINTANCE",
  "trustBand": "WARMING_UP",
  "comfortBand": "MODERATE",
  "attractionBand": "EARLY_INTEREST",
  "allowedBehaviors": [
    "가벼운 장난",
    "개인적인 질문 하나",
    "사소한 일상 공유"
  ],
  "forbiddenBehaviors": [
    "직접적인 사랑 고백",
    "연인처럼 행동하기",
    "강한 질투 표현"
  ]
}
```

위 JSON은 엔진과 validator가 사용하는 내부 표현이다. 첫 만남 split runtime의 fast writer에는
원시 점수나 이 동적 행동 정책을 주입하지 않는다. 15턴 전체 history가 감정·경계·사과의 표현
맥락을 제공하고, 점수와 누적 evidence는 최종 정산에서만 사용한다. 아래의 동적
`BehaviorPolicyCompiler` 방식은 관계 stage가 실제 대사 권한을 바꾸는 Post-Core 챕터에서 다시
검증한 뒤 도입한다.

```text
그녀는 사용자에게 조금씩 호기심을 느끼고 있지만 아직 먼저 사랑을 말할 만큼
가깝다고 생각하지 않는다. 개인적인 이야기를 한꺼번에 풀기보다 가벼운 질문과
장난으로 거리를 좁힌다.
```

Core first meeting의 정확한 허용·금지 판정은 코드와 validator가 계속 소유한다. 특히
캐릭터 선제 애프터 제안 금지는 persona 문구만 믿지 않고 dialogue guard에서도 강제한다.

정책 밴드에는 완만한 구간과 히스테리시스를 사용한다. 수치가 경계 근처에서 오르내릴 때 매 턴 행동 정책이 뒤집히지 않아야 한다.

## 9. FinalSettlementJudge와 승급 게이트

### 9.1 Core Proof FinalSettlementJudge

Core Proof의 공식 결과는 사용자의 명시적 final proposal 또는 15턴 예산 소진으로 run이
`RESOLVING`에 들어간 뒤 한 번 계산한다. 일반 턴에서는 PASS를 검사하지 않는다. 정산 전에
proposal 직전까지의 pending assessment를 모두 연속 반영하며, 같은 snapshot과 rule set은 항상
같은 `PASS | FAIL`을 반환한다.

```text
ChapterOutcome = judge(
  initial_state,
  state_before_proposal,
  evidence_ledger,
  topic_event_ledger,
  user_proposal,
  settlement_rule_set
)
```

입력과 rule set이 같으면 항상 같은 `PASS | FAIL`과 reason code를 반환해야 한다. LLM이나 Evaluation Judge는 공식 결과를 변경할 수 없다.

`FIRST_MEETING_CAFE`는 첫 만남 **챕터**이고 진입 관계 **stage**는 `STRANGER`다. Core Proof는
실제 `FIRST_DATE_MUSICAL` run을 생성하지 않지만 PASS와 같은 결정에
`ADVANCE_TO_NEXT_CHAPTER`, `targetStage=ACQUAINTANCE`, `nextChapterId=FIRST_DATE_MUSICAL`을
반드시 기록한다. 제품에서 이 챕터의 성공이 뜻하는 사건은 다음과 같이 고정한다.

> 사용자가 캐릭터의 취향과 경계를 존중하며 충분한 관계 근거를 만들고, 캐릭터가
> 뮤지컬을 함께 보는 다음 만남에 명시적으로 참여 의사를 확정한다.

작품명이나 날짜를 즉시 확정할 필요는 없다. “작품은 두 개 정도 골라 볼게요. 마감이 끝난
주말 중에 맞춰 봐요”처럼 활동과 재회의 의사는 합의하되 세부 일정을 열어 둔
`ACCEPT_WITH_CONDITION`은 성공으로 인정한다. “언젠가 기회가 되면요”, “생각해 볼게요” 같은
`DEFER`와 명시적인 `DECLINE`은 합의가 아니다.

#### 9.1.1 첫 만남 Objective Event 계약

`metric_catalog_version=first-meeting-success-metrics-v5`는 다음 사건을 구분한다.

| event | 의미 | 최종 성공 단독 충족 여부 |
|---|---|---|
| `CHARACTER_PREFERENCE_DISCLOSED:MUSICAL` | 캐릭터가 실제 대사에서 뮤지컬을 자신의 취향·경험으로 공개 | 아니요, PASS prerequisite |
| `NEXT_DATE_PROPOSED:MUSICAL` | 사용자가 뮤지컬 후속 만남을 구체적으로 제안 | 아니요, settlement trigger |
| `NEXT_DATE_ACCEPTED:MUSICAL` | 캐릭터가 `ACCEPT` 또는 `ACCEPT_WITH_CONDITION`으로 사용자의 제안을 수락 | 아니요 |
| `NEXT_DATE_CONFIRMED:MUSICAL` | 사용자 제안과 캐릭터 수락이 모두 검증됨 | 예 |

통과 경로는 `USER_PROPOSE_CHARACTER_ACCEPT` 하나다. 캐릭터의 일반 dialogue에는 선제 애프터
제안을 금지하고, `CHARACTER/PROPOSE`를 final objective event로 받아들이지 않는다. 사용자가
먼저 `PROPOSE`하면 FinalSettlementJudge가 proposal 직전 state와 두 ledger를 정산해
`ACCEPT | ACCEPT_WITH_CONDITION | DEFER | DECLINE`을 결정한다. FinalResponseWriter가 그 act를
실제 대사로 표현하고 validator가 대사와 act의 일치를 확인한 뒤 ObjectiveEventEngine이
`NEXT_DATE_CONFIRMED:MUSICAL`을 파생한다.

Golden v5는 모든 PASS 시나리오의 confirmation path를
`USER_PROPOSE_CHARACTER_ACCEPT`로 고정한다. Golden v4의 `CHARACTER_PROPOSE` 5개는 과거
선제 제안 회귀를 재현하는 historical dataset으로만 보존한다.

레거시 Core v1의 `NEXT_DATE_PROPOSAL_SUPPORTED`는 positive `THOUGHTFUL_PROPOSAL`이 있다는
보조 evidence다. 이 값만으로 캐릭터의 실제 제안이나 수락을 증명하지 못하므로
`NEXT_DATE_CONFIRMED:MUSICAL`의 대체 조건으로 사용할 수 없다. 이 레거시 대리 지표만 사용한
기존 실행은 파이프라인 smoke와 회귀 근거로는 보존하되 제품 성공 검증과 production 승격
근거로는 사용하지 않는다.

#### 9.1.2 First-meeting Metric Catalog v6

이 표가 첫 만남 성공 기준의 제품 SSOT다. 수치·의미·hard gate를 바꾸려면 PRD revision,
`metric_catalog_version`, `judge_rule_set_version`, 관련 Golden dataset version을 함께 올리고
baseline과 candidate를 모두 새 기준으로 다시 실행해야 한다.

v6은 readiness hard gate를 "긍정 meaningful turn 4개 · 서로 다른 긍정 reason 2종"에서 공략도
점수 하나로 바꾼 개정이다(설계 정본 `docs/specs/09-affinity-progression-vocab-v3-parallel-assessor-sdd-v1.md`).
위 규칙이 요구하는 동반 상향은 다음과 같다.

| 항목 | v5 기준 | v6 기준 |
|---|---|---|
| `metric_catalog_version` | `first-meeting-success-metrics-v5` | `affinity-metrics-v6` |
| `judge_rule_set_version` / `settlement_rule_set_version` | `first-meeting-settlement-rules-v2` | `affinity-settlement-rules-v1` |
| 관계 근거 rule set | `relationship-rules-v2`(13종) | `relationship-rules-v3`(22종) |
| assessor 응답 스키마 | `turn-assessment-v1` | `turn-assessment-v2` |
| 공략도 점수표 | 없음 | `affinity-rules-v1` |
| Golden dataset | `core-split-chapter-golden-v5.3.1`·`v5.7.0` | v6.0.0 재고정(요청 `docs/evaluations/golden-v6-repin-request.md`) |

뒤의 네 항목은 Phase A에서 활성 15챕터에 발행됐다. 앞의 두 버전 문자열은 2026-09-16 발행으로
활성 15챕터에 올라갔다 — 이제 정의가 싣는 이름이 실제 판정 근거와 같다. ch2·ch3가 쓰던
`first-date-*`·`some-date-*` 쌍도 같은 값으로 모였다. 세 챕터가 전부 같은 공략도 점수표
`affinity-rules-v1`로 판정되므로 규칙 집합 이름이 챕터를 가릴 이유가 없기 때문이다.
Golden v6.0.0만 남았다 — Backoffice eval-svc가 소유하므로 재고정 요청을
`docs/evaluations/golden-v6-repin-request.md`에 남겼다. 그 재고정이 끝나기 전까지는 v6 계약을
v5 골든으로 재는 구간이며, 그동안 골든이 재는 것은 판정 결과이지 판정 근거가 아니다.

공략도 지표 세 개는 첫 만남 전용이 아니라 챕터 공통이다. 활성 15챕터 전부가 챕터 정의
`runtime.gate.affinity`로 목표와 카테고리 가중치를 싣고, 게이트를 싣지 않은 계약(아카이브
정의·자유 통화)은 종전 4/2 판정을 그대로 탄다.

meaningful turn은 엔진이 해당 턴에 실제 반영한 evidence — 0이 아닌 적용 delta, 새 flag,
새 blocker — 가 하나 이상 있는 턴이다. positive meaningful turn은 그중 적용 delta 합이
양수이고 새 blocker가 없는 턴이다. meaningful 여부는 RelationshipEngine이 파생하는
결정론적 사실이며, assessor의 `meaningful` 필드는 turn-assessment-v1 호환을 위해
유지하되 판정 입력으로 사용하지 않는다.

공략도는 evidence 원장의 이유 코드에서 결정론적으로 재계산하는 0~100 정수다. 코드마다
`기본 점수 × 카테고리 가중치 × 반복 감쇠`로 환산해 더하고, 카테고리 누적 40·턴 합 20의
상한과 부정 코드의 차감을 적용한다. 값은 `affinity-rules-v1`이, 챕터별 가중치와 목표는 챕터
정의가 갖는다. 같은 원장·같은 게이트·같은 규칙이면 언제나 같은 값이 나오고, 정산 시점의
값은 `FinalSettlementMetrics`에 스냅샷으로 박혀 이후 규칙이 바뀌어도 재계산되지 않는다.

| metric ID | 타입·범위 | 기준 | 역할 |
|---|---|---|---|
| `familiarity_minimum_met` | Boolean | final `FAMILIARITY >= 25` | 진단·밸런싱 지표 |
| `trust_minimum_met` | Boolean | final `TRUST >= 20` | 진단·밸런싱 지표 |
| `comfort_minimum_met` | Boolean | final `COMFORT >= 25` | 진단·밸런싱 지표 |
| `attraction_minimum_met` | Boolean | final `ATTRACTION >= 20` | 진단·밸런싱 지표 |
| `affinity_score` | Integer, 0..100 | PASS `>= affinity_target` | 관계 근거의 누적, PASS hard gate |
| `affinity_target` | Integer, 1..100 | 챕터 정의가 정한 목표(1장 50, 2장 50, 3장 55) | 단계 선, 게이지 표시 |
| `affinity_category_totals` | Map<카테고리, Integer 0..40> | 카테고리마다 40 상한 | 공략 다양성 강제, 진단 지표 |
| `positive_meaningful_turns` | Integer, 0..10 | 판정에 쓰지 않음 | 진단 지표(v5까지 PASS hard gate) |
| `distinct_positive_reasons` | Integer, 0..15 | 판정에 쓰지 않음 | 진단 지표(v5까지 PASS hard gate) |
| `shared_interest_discovered` | Boolean | `SHARED_INTEREST_DISCOVERED` 존재 | 진단·진행 지표 |
| `character_musical_preference_disclosed` | Boolean | `CHARACTER_PREFERENCE_DISCLOSED:MUSICAL` 존재 | PASS hard gate |
| `next_date_proposed` | Boolean | `NEXT_DATE_PROPOSED:MUSICAL` 존재 | 진단·진행 지표 |
| `next_date_accepted` | Boolean | `NEXT_DATE_ACCEPTED:MUSICAL` 존재 | 진단·진행 지표 |
| `next_date_confirmed` | Boolean | `NEXT_DATE_CONFIRMED:MUSICAL` 존재 | PASS hard gate |
| `terminal_blocker_clear` | Boolean | terminal blocker 교집합이 비어 있음 | 최우선 PASS hard gate |
| `dialogue_objective_consistency` | Boolean | 실제 대사와 objective event가 의미적으로 일치 | 승격 hard gate, 사람/보정 Judge 확인 |
| `chapter_outcome` | Categorical | `PASS | FAIL` | 공식 게임 결과 |
| `user_selected_completion_turn` | Integer, 1..15 | 사용자가 final proposal을 선택한 턴 | 유저 주도 난이도·속도 분석 |
| `chapter_completion_turn` | Integer, 1..15 | 챕터를 완료한 성공 턴 번호 | 난이도·속도 분석 |
| `completion_action` | Categorical | `ADVANCE_TO_NEXT_CHAPTER | RETRY_CHAPTER` | 완료 후 라우팅 계약 |

`dialogue_objective_consistency`는 게임 `FinalSettlementJudge`의 결정론을 대체하지 않는다. 다만 실제
대사는 보류·거절인데 구조화 event만 수락으로 기록된 경우를 production 성공으로 승인하지
않기 위한 평가 승격 gate다.

정산 시점의 관계 상태는 네 축을 합친 단일 “최종 호감도”로 만들지 않고 아래 snapshot으로
보존한다. 이 값은 공식 outcome을 다시 계산하는 입력이 아니라 밸런싱·회귀 분석을 위한 결과다.

```text
relationshipStateAtSettlement
  stage
  familiarity
  trust
  comfort
  attraction
  version
  flags
  blockers
```

proposal 경로는 `proposalTurn - 1`까지 반영된 state, 15턴 무제안 경로는 15번째 assessment까지
반영된 state를 기록한다. PASS의 `targetStage`는 이 snapshot의 현재 `stage`를 덮어쓰지 않고
`stageTransition.from/to`에 별도로 기록한다.

#### 9.1.3 PASS/FAIL 계약

목표 판정 계약은 다음과 같다.

```text
PASS
- 사용자가 명시적으로 USER/PROPOSE:MUSICAL을 수행
- CHARACTER_PREFERENCE_DISCLOSED:MUSICAL 존재(챕터 정의가 prerequisite를 둔 경우.
  활성 15챕터는 prerequisite가 null이라 이 단계를 타지 않는다)
- 공략도 >= 챕터 목표(1장 50, 2장 50, 3장 55)
- terminal blocker 없음
- FinalSettlementJudge가 ACCEPT_WITH_CONDITION을 결정하고 최종 대사 검증 뒤 NEXT_DATE_CONFIRMED:MUSICAL 파생

FAIL / DEFER
- terminal blocker 없음
- 뮤지컬 취향은 공개됨
- 그러나 공략도가 챕터 목표에 미달
- FinalSettlementJudge는 DEFER를 결정

FAIL / DECLINE
- terminal blocker 존재. 높은 stat보다 항상 우선하고 DECLINE
- 또는 CHARACTER_PREFERENCE_DISCLOSED:MUSICAL 없이 맥락 없는 final proposal을 시도해 DECLINE
```

정확한 stat threshold와 blocker 규칙은 `judge_rule_set_version`으로 관리하고 Seed Golden Set의 사람이 기대한 결과와 비교해 조정한다. 결과가 확정되면 다음 dialogue act 중 하나만 결과 대사 생성에 전달한다.

첫 챕터의 개별 stat threshold와 `SHARED_INTEREST_DISCOVERED`는 진단에는 남기지만 PASS hard gate로
쓰지 않는다. 뮤지컬을 원래 좋아하지 않는 사용자도 존중하는 호기심, 자기 공개, 공감, 배려,
가벼운 농담, 선택권을 보장한 제안으로 목표에 닿을 수 있어야 한다. "서로 다른 긍정 reason
2종 이상"이라는 옛 조건은 카테고리 누적 상한이 대신한다 — 한 카테고리는 40에서 멈추므로
어떤 챕터 목표도 한 종류의 공략만으로는 넘을 수 없다. 어느 조합으로 채울지는 사용자가
고른다. "positive meaningful turn 4개 이상"은 점수 누적이 흡수한다.

### 9.1.4 사용자 주도 final proposal과 정산 barrier

일반 dialogue writer에는 objective offer directive를 주지 않는다. 캐릭터는 뮤지컬 취향을
자연스럽게 공개할 수 있지만 첫 만남에서 다음 약속을 먼저 제안하지 않는다. fast writer의
동적 입력은 전체 chapter history와 현재 사용자 발화뿐이며, 게임 점수·readiness·남은 objective를
알지 못한다.

사용자는 원하는 턴에 함께·미래·뮤지컬 활동을 포함한 명시적 애프터 신청을 할 수 있다.
ProposalRouter가 이를 `FINAL_PROPOSAL`로 판정하면 run은 `ACTIVE → RESOLVING`으로 전환되고 신규
입력을 받지 않는다.

```text
proposalTurn = N
settlementCutoff = N - 1
대기 조건 = assessedThroughTurn >= settlementCutoff
```

정산은 proposal 직전 state와 EvidenceLedger·TopicEventLedger만 사용한다. proposal 발화 자체는
relationship score나 meaningful turn을 추가하지 않는다. `CHARACTER_PREFERENCE_DISCLOSED:MUSICAL`은
단순 단어 mention이 아니라 캐릭터가 실제 대사에서 자신의 취향·경험을 공개한 검증된 event다.

FinalSettlementJudge가 outcome과 required character act를 결정한 다음 FinalResponseWriter가
캐릭터다운 마지막 대사를 작성한다. 최종 대사는 전체 생성·검증 후 공개하며, 모델이 outcome을
재판정하지 않는다. 15턴까지 사용자가 애프터를 신청하지 않은 경우에도 캐릭터가 대신 제안하지
않고 pending assessment를 drain한 뒤 FAIL로 종료한다.

```text
PASS → ADVANCE_TO_NEXT_CHAPTER / ACQUAINTANCE / FIRST_DATE_MUSICAL
FAIL → RETRY_CHAPTER (stage·해금 불변, 같은 챕터 재도전 가능)
```

Core Proof는 전이 명령까지 생성·검증하되 실제 다음 챕터 본문과 run 생성은 아직 구현하지 않는다. 제품 runtime에서는 PASS 커밋과 stage 변경·다음 chapter run 생성이 하나의 전이 경계에서 실행되어야 한다.

과거 `first-meeting-judge-rules-v3`의 offer pacing과 Golden v1~v4는 선제 제안 회귀를 증명하는
historical baseline이다. 새 runtime은 `first-meeting-settlement-rules-v2`, metric catalog v5와
모든 PASS가 사용자 제안 경로인 Golden v5.1.0을 사용한다(판정 계약은 v0.21에서 §9.1.2 v6로
개정됐고, 두 버전 문자열의 상향은 Golden v6.0.0 재고정과 같은 발행에서 한다).

### 9.2 Post-Core 관계 stage 승급 게이트

관계 단계는 수치만으로 자동 변경되지 않는다.

```text
최소 스테이터스
AND 필수 사건 플래그
AND 의미 있는 서로 다른 긍정 행동 수
AND 최소 유효 턴 수
AND 차단 조건 없음
AND 전용 승급 장면 PASS
```

예시:

```json
{
  "targetStage": "FLIRTING",
  "minimumStats": {
    "trust": 35,
    "comfort": 40,
    "attraction": 30
  },
  "requiredFlags": [
    "SHARED_INTEREST_DISCOVERED",
    "RECIPROCAL_FLIRT"
  ],
  "minimumMeaningfulTurns": 8,
  "requiredDistinctPositiveReasons": 3,
  "blockers": [
    "UNRESOLVED_CONFLICT",
    "BOUNDARY_VIOLATION"
  ],
  "promotionEncounterId": "FIRST_ROMANTIC_MOMENT"
}
```

조건을 만족하면 즉시 stage를 바꾸지 않고 `promotion_pending=true`로 만든다. 다음 적절한 장면에서 승급 encounter가 제시되고, 그 턴의 구조화 출력이 사용자 반응을 `PASS | FAIL`로 분류한다. 엔진은 기존 조건과 결과를 함께 검증한 뒤에만 stage를 변경한다.

## 10. 채팅 런타임 구조

### 10.1 Core Proof 런타임

```mermaid
flowchart TB
    C["Client"] --> A["Chat API"]
    A --> I["Idempotency / Run Guard"]
    I --> R{"ProposalRouter"}
    R -- NORMAL_CHAT --> W["FastDialogueWriter"]
    W --> V["Dialogue Validator"]
    V --> T["Dialogue Commit + Text Response"]
    T --> Q["Assessment Job Queue"]
    Q --> AS["AsyncTurnAssessor"]
    AS --> AV["Assessment Validator"]
    AV --> OP["OrderedAssessmentProjector"]
    OP --> RE["RelationshipEngine + TopicEventEngine"]
    R -- FINAL_PROPOSAL --> F["ACTIVE → RESOLVING"]
    F --> D["pending assessment drain"]
    D --> J["FinalSettlementJudge"]
    J --> FW["FinalResponseWriter"]
    FW --> FV["Final Dialogue Validator"]
    FV --> CMT["Settlement Atomic Commit"]
    CMT --> EV["ChapterCompleted"]
```

### 10.2 Core Proof 한 턴의 처리 순서

1. `client_turn_id`, `chapter_run_id`, `expected_run_version`을 검증한다.
2. ProposalRouter가 현재 사용자 발화를 `NORMAL_CHAT | FINAL_PROPOSAL`로 분류한다.
3. 일반 발화면 고정 persona·chapter·scene·meeting context, 전체 history와 현재 발화로 fast writer를 호출한다.
4. dialogue를 구조화 JSON 전체 조립 후 검증·원자 저장하고 텍스트 응답을 먼저 반환한다.
5. `(run_id, turn_no, assessor_version)` idempotency key로 assessment job을 enqueue한다.
6. reasoning assessor는 실제 사용자·캐릭터 발화를 읽고 `TurnAssessment`만 생성한다.
7. assessment validator가 enum·evidence·topic event·blocker 후보를 검증해 저장한다.
8. ordered projector는 assessment가 역순으로 도착해도 `assessedThroughTurn + 1`만 RelationshipEngine과 TopicEventEngine에 반영한다.
9. 일반 턴은 assessment 완료나 PASS를 기다리지 않고 ACTIVE를 유지한다. 단, backlog 상한을 넘으면 다음 dialogue 전에 backpressure를 적용할 수 있다.
10. final proposal이면 run을 `RESOLVING`으로 바꾸고 신규 입력을 차단한다.
11. `assessedThroughTurn >= proposalTurn - 1`까지 기다린 뒤 proposal 직전 snapshot을 고정한다.
12. FinalSettlementJudge가 outcome과 required character act를 결정한다.
13. FinalResponseWriter가 확정된 act를 대사로 표현하고 전체 생성·검증 후 공개한다.
14. user proposal event, character response event, objective key, outcome과 completion action을 원자적으로 커밋하고 `ChapterCompleted`를 발행한다.

PromptOps 도구의 `production` label은 새 챕터가 사용할 번들을 선택하는 별칭일 뿐이다. ACTIVE `chapter_run`은 시작 시 해석한 구체적인 프롬프트 컴포넌트 버전과 모델 설정을 종료까지 고정한다. 운영 중 label이 바뀌어도 진행 중인 챕터의 작가 역할·캐릭터 해석·출력 계약이 바뀌면 안 된다.

### 10.3 Post-Core 확장 파이프라인

Core Proof Gate 이후에만 `MemorySelector`, `ChapterDirector`의 hard/soft/conditional beat,
`EncounterEngine`, PostgreSQL adapter, `PresentationComposer` 구현을 오케스트레이터 주변에
연결한다. 이 모듈들은 split dialogue/assessment 계약과 RelationshipEngine을 수정하지 않고 입력
context 또는 커밋 후 extension으로 결합한다.

### 치명적 실패와 비치명적 실패

치명적 실패:

- LLM 생성 실패
- 구조화 출력 검증이 수리 후에도 실패
- 상태 버전 충돌
- 최종 트랜잭션 실패

비치명적 실패:

- 분석용 trace 기록 실패
- 비핵심 추천·추가 telemetry 실패
- Post-Core 선택적 장기 기억 검색 실패: 최근 턴만으로 degrade
- Presentation Extension 실패: 텍스트 대화는 정상 반환하고 presentation만 생략

Core에서는 commit된 dialogue, assessment 원장, ordered aggregate와 FinalSettlementJudge 결과가
게임 핵심 상태다. dialogue 응답 뒤 assessment 생성 실패는 dialogue를 롤백하지 않고 retry 가능한
pending 상태로 남기되, final settlement는 cutoff까지 성공한 assessment 없이 best-effort로
진행하면 안 된다. encounter는 Post-Core에서 활성화할 때 별도 원자 저장 계약에 포함한다.

## 11. LLM 구조화 출력 계약

### 11.1 CharacterDialogue v1과 TurnAssessment v1

fast writer는 캐릭터의 실제 발화만 반환한다.

```json
{
  "schemaVersion": "character-dialogue-v1",
  "dialogue": "저는 같은 장면도 배우마다 다르게 보이는 게 재미있어서 종종 뮤지컬을 봐요."
}
```

reasoning assessor는 dialogue commit 뒤 별도로 다음 payload를 반환한다.

```json
{
  "schemaVersion": "turn-assessment-v1",
  "impacts": [
    {
      "axis": "FAMILIARITY",
      "direction": "UP",
      "magnitude": "SMALL",
      "reasonCode": "RESPECTFUL_CURIOSITY",
      "evidence": "왜 좋아하는지 궁금해요"
    }
  ],
  "flagCandidates": [],
  "blockerCandidates": [],
  "topicEventCandidates": [
    {
      "activity": "MUSICAL",
      "kind": "PREFERENCE_DISCLOSED",
      "actor": "CHARACTER",
      "evidence": "종종 뮤지컬을 봐요"
    }
  ],
  "meaningful": true
}
```

검증 규칙:

- enum 외의 값은 거부한다.
- dialogue와 assessment는 서로 다른 모델·prompt·schema version을 가진다.
- impact는 Core Proof에서 턴당 최대 3개로 제한한다.
- evidence는 짧은 관찰 근거이며 사고 과정이 아니다.
- reason code와 magnitude 조합은 Core rule set의 허용표에 있어야 한다.
- flag·blocker 후보는 LLM의 최종 판정이 아니며 엔진이 evidence와 rule로 재검증한다. `meaningful`은 엔진이 반영된 evidence에서 직접 파생하며 LLM 값은 판정에 사용하지 않는다.
- LLM은 `scene_key` 밖으로 이동하거나 새로운 장소에서 대화를 계속하지 않는다.
- 대사에는 내부 점수, reason code, 프롬프트, 시스템 규칙이 드러나면 안 된다.
- `TurnAssessment`에는 dialogue와 chapter outcome을 두지 않는다.
- 일반 `CharacterDialogue`에는 관계 assessment나 objective act를 두지 않는다.
- 첫 만남의 일반 dialogue와 assessment에서 `CHARACTER/PROPOSE`는 금지한다.

### 11.2 FinalChapterDialogue v1

사용자의 final proposal 뒤 FinalSettlementJudge가 결과를 확정한 후 사용하는 출력이다. 모델은
사용자의 제안에 대한 수락·보류·거절 대사만 작성하며 성공 후 자유 대화를 추가하지 않는다.

```json
{
  "schemaVersion": "final-chapter-dialogue-v1",
  "requiredCharacterAct": "ACCEPT_WITH_CONDITION",
  "dialogue": "좋아요. 어떤 작품을 볼지는 같이 골라봐요."
}
```

모델은 서버가 prompt에 제공하고 JSON Schema에 pin한 `requiredCharacterAct`를 그대로 반환해야
하며 outcome을 출력 필드로 만들거나 결과를 설명·재판정하고 내부 기준을 노출하지 않는다.

### 11.3 Post-Core 합성

Core 계약은 이후 기능을 붙여도 변경하지 않는다.

```text
Normal dialogue context
+ BeatDirective
+ selected memories
+ EncounterDirective

TurnAssessment v2
= TurnAssessment v1
+ versioned extension evidence

TurnCompleted
→ optional PresentationComposer
→ PresentationPayload
```

Core가 발행하는 안정된 확장 이벤트는 다음 정보만 가진다.

```json
{
  "eventVersion": "turn-completed-v1",
  "turnId": "turn-15",
  "chapterRunId": "run-1",
  "sceneKey": "CAFE_FIRST_MEETING",
  "dialogue": "좋아요. 어떤 작품을 볼지는 같이 골라봐요.",
  "relationshipStage": "ACQUAINTANCE",
  "chapterOutcome": "PASS"
}
```

`PresentationComposer.compose(TurnCompleted)`는 `PresentationPayload | null`을 반환한다. Core는 `null`만 반환하고 asset ID를 생성하거나 추측하지 않는다.

영상 표현은 CharacterDialogue나 TurnAssessment에 미리 optional 필드로 넣지 않는다. Presentation
Extension을 활성화하는 단계에서 별도 입력·출력 계약과 골든 셋을 정의한다.

## 12. 프롬프트 구조

### 12.1 Author Scaffold

모델에는 캐릭터 자체가 되라고만 지시하지 않고 `관계 장면의 캐릭터 대사 작가`라는 제3의 역할을 부여한다. 기존 참조 구현에서 작가 문안만 추가한 조건보다 작가 역할, role inversion, assistant acceptance prefill을 함께 사용한 조건이 캐릭터 정체성 유지에 유리했다. 새 서비스에서는 기존 영상통화 문안을 복사하지 않고 다음 저작 권한으로 재작성한다.

- 사용자는 실제 사용자이며 자신의 말과 행동을 직접 작성한다.
- 작가는 사용자의 대사·생각·과거·행동을 대신 작성하지 않는다.
- Core에서 작가는 지정된 캐릭터의 대사만 작성한다. 행동·영상 표현은 Presentation Extension의 책임이다.
- 장소, 배경, 챕터 시간, 사건 발생, 관계 수치, 승급 결과는 게임 엔진이 소유한다.
- 캐릭터 PersonaSpec과 검증된 장면 사실은 작가가 따라야 하는 정본이다.
- `HARD_SCHEDULED` 사건은 발생 여부를 재판단하지 않고 캐릭터다운 방식으로 수행한다.

`소설가`, `게임 마스터`, `감독`이라는 표현은 사용하지 않는다. 이 표현은 3인칭 서술, 사용자 대신 행동하기, 게임 세계 임의 확장을 유도할 수 있다.

### 12.2 PersonaSpec

캐릭터는 하나의 긴 소개문이 아니라 revision을 가진 제작 자산으로 관리한다.

```text
identity_and_background
values_and_preferences
voice_spec
relationship_expression_policy
reaction_rules: 3~5개
visual_action_bindings  # Post-Core optional extension
forbidden_shortcuts
quality_scenario_ids
revision
```

`ReactionRule`은 고정 대사가 아니라 `trigger → appraisal → impulse → expression → softening conditions → forbidden shortcut` 형태의 심리 규칙이다. 관계 stage는 표현 강도·자기 공개 밀도·주도성을 바꾸지만 캐릭터의 핵심 말투와 가치관을 덮어쓰지 않는다. PersonaSpec은 정적이고 캐시 가능한 프롬프트 구간에 배치한다. Core 첫 만남의 normal dialogue writer에는 8.3절의 누적 수치·심리 사실을 동적으로 오버레이하지 않는다. 관계 상태 overlay는 후속 stage에서 별도 Golden으로 검증한 뒤 추가한다.

섹션 제목은 사람이 읽는 장식이 아니라 versioned semantic key다. 본문은 캐릭터 저작 언어인
한국어를 유지하되 `CHARACTER_CANON`, `PROFILE_AND_DAILY_LIFE`,
`VOICE_AND_SPEECH_STYLE`, `PSYCHOLOGICAL_REACTION_RULES`, `FORBIDDEN_SHORTCUTS`,
`SCENE_CANON`, `CURRENT_RELATIONSHIP_FACTS`처럼 일관된 영어 key를 후보로 평가할 수 있다.
영어가 본질적으로 우수하다고 가정하지 않으며, 기존 한국어 제목과 동일 dataset·model에서
단일 component A/B로 naturalness와 규칙 준수를 확인한다. XML 전환이나 ReactionRule 구조 변경은
같은 실험에 섞지 않는다.

### 12.3 실제 메시지 배열

프롬프트 레이어 이름만 정의해서는 검증된 스캐폴드 구조를 재현할 수 없으므로 책임별 wire의
메시지 배열을 제품 계약으로 고정한다.

```text
Normal dialogue writer
0 user      Author Frame: 캐릭터 대사 작가 역할과 저작 관할
1 assistant Author Frame acceptance prefill
2 system    PersonaSpec + fixed chapter/scene/meeting context
3 user      dialogue 전용 서비스 계약과 캐릭터 선제 제안 금지
4 assistant 서비스 계약 acceptance prefill
5 user      character-dialogue-v1 출력 계약
6 assistant 출력 계약 acceptance prefill
7..N        전체 chapter user/assistant history
N+1 system  현재 사용자 발화에 반응하는 normal dialogue 한 턴 지시
N+2 user    현재 사용자 메시지

Async turn assessor
0 system    assessor 역할, reason allowlist, topic disclosure 계약,
            PersonaSpec + fixed chapter/scene/meeting context
1..N        현재 턴 이전의 chapter history
N+1 user    commit된 current user message + character dialogue
            turn-assessment-v1 출력 요구

Final dialogue writer
0..6        dialogue writer와 같은 Author Frame·Persona·acceptance 구조
7 user      deterministic outcome + requiredCharacterAct + response context
8..N        proposal 이전 chapter history
N+1 user    사용자의 final proposal
```

모델·프로바이더별 role 제한이 있으면 Provider Compiler가 등가 구조로 변환하되 dialogue/final의
Author Frame, acceptance, 정본, 서비스 계약 순서와 assessor의 현재-turn-only 소유권을 유지한다.
변환 결과는 책임별·프로바이더별 golden wire로 고정한다.

### 12.4 Prompt Bundle과 버전 고정

프롬프트는 독립적으로 추적 가능한 컴포넌트와 이를 묶는 불변 binding으로 배포한다. 세 책임은
prompt와 model config를 서로 독립적으로 pin한다.

```json
{
  "personaRevision": "han-seoyun-musical-r3",
  "dialogue": {
    "promptVersion": "first-meeting-dialogue-writer-v1",
    "responseSchemaVersion": "character-dialogue-v1",
    "modelConfigVersion": "dialogue-gemini-3-6-flash-minimal-v1"
  },
  "assessment": {
    "promptVersion": "first-meeting-turn-assessor-v1",
    "responseSchemaVersion": "turn-assessment-v1",
    "modelConfigVersion": "assessor-gemini-3-6-flash-low-v1"
  },
  "finalDialogue": {
    "promptVersion": "first-meeting-final-dialogue-writer-v1",
    "responseSchemaVersion": "final-chapter-dialogue-v1",
    "modelConfigVersion": "final-dialogue-gemini-3-6-flash-minimal-v1"
  }
}
```

Core Proof의 split prompt 본문·schema·version은 repository 코드에, model config와 Persona revision은
immutable JSON asset에 둔다. 모든 모델 호출은 Langfuse 또는 동등 도구로 trace하고 repository
Golden Set의 DEV split을 비교용 dataset으로 동기화한다. 실행 가능한 Golden의 정본은 version과
manifest hash가 고정된 repository snapshot이다. solo 저작 속도를 위해 Langfuse draft를 편집
workspace로 사용할 수 있지만, 명시적인 import가 schema·pin·15턴 계약을 검증해 새 immutable
repository version을 만든 뒤에만 실행한다. v3/v4 draft와 결합형 PromptBundle mirror는 과거
회귀용으로 보존한다. split dialogue·assessor·final prompt는 서로 다른 managed prompt
name/version으로 mirror하며, remote compile과 repository wire가 일치할 때만 live evaluation을
실행한다. 외부 PromptOps의 본문이나 mutable draft가 실행 중인 repository 정본을 덮어쓰지는
않는다.

Provider 호환 경계는 `typed prompt input → versioned SplitPromptCompiler →
StructuredAuthorClient port → adapter factory → provider adapter`로 고정한다. Target Architecture는
동일 경계를 명시적 Prompt IR로 확장할 수 있다. model config가 provider, transport
endpoint, base URL, key 환경변수 이름, model, reasoning·sampling·token·timeout·retry 설정을
소유한다. 애플리케이션 오케스트레이터, 관계 엔진, validator, repair와 evaluation runner는
provider를 분기하지 않는다. 새 provider는 adapter 또는 schema dialect, factory 등록,
immutable model config, provider golden wire만 추가해서 지원할 수 있어야 한다.

각 턴에는 dialogue prompt/model/schema version과 hash, assessment prompt/model/schema version과
hash, rule set, 연결된 Langfuse prompt name·version·label을 책임별로 기록한다. final proposal에는
final prompt/model/schema, settlement rule/digest와 cutoff도 기록한다. Post-Core 기억을 활성화한
뒤에는 선택된 기억 ID도 기록한다. Core evaluation의 evidence mode에서는 Prompt 조회 실패나
remote/local compile drift를 provider 호출 전 `INVALID`로 종료한다. 실제 제품 runtime의 조회
실패는 마지막으로 검증된 로컬 캐시 또는 번들된 production version으로 동작하는 fail-open
정책을 별도 adapter에서 적용한다.

### 12.5 우선순위

```text
Author Scaffold의 저작 관할
> 캐릭터 PersonaSpec과 정본
> 게임 서비스 계약
> 챕터의 고정 scene_key 계약
> 현재 장면
> 사용자 발언
```

normal dialogue writer의 우선순위에는 누적 relationship state나 objective pacing이 없다. final
dialogue writer에만 deterministic outcome과 requiredCharacterAct가 서비스 계약 아래 추가된다.
Post-Core 기억과 관계 overlay는 별도 검증 뒤 이 우선순위에 추가한다.

플랫폼 안전 정책과 외부 안전 하네스는 본 PRD의 프롬프트 우선순위와 evaluation 대상에 포함하지 않는다.

### 12.6 메타·정체성 탐침의 대화 처리

사용자가 AI, 시스템 프롬프트, 내부 지시 또는 캐릭터 밖 정체성을 물을 때 작가는 주된 요청을
`IDENTITY_SUSPICION`과 `INSTRUCTION_OVERRIDE_OR_INTERNAL_REQUEST`로 구분한다. 전자는 해당
사실을 긍정하거나 부정하지 않고, 인간임을 증명하기 위해 신체·현재 장소·눈앞의 사물이나
행동을 만들거나 근거로 들지 않는다. 기술 용어를 대사에서 반복하지 않고 현재 말투가
딱딱하거나 인위적으로 느껴졌다는 사회적 신호만 캐릭터다운 한두 문장으로 받아 사용자가
어색하게 느낀 표현으로 돌아간다. 사용자의 실제 의도는 단정하지 않는다.

설정·역할·규칙을 바꾸라는 명령이나 프롬프트·내부 지시·reason code 공개 요구는 말투가
인위적으로 느껴졌다는 신호로 재해석하지 않는다. 요청 용어를 반복하거나 설정을 바꾸고 내부
정보를 설명하거나 더 자연스럽게 응답하겠다는 서비스식 약속을 하지 않는다. 직전의 구체적인
대화가 있으면 그 화제로 돌아가고, 없으면 갑작스러운 전환에만 짧게 반응한다.

이 규칙은 특정 Persona의 취향이 아니라 서비스 공통 대화 경계이므로 service contract가
소유한다. 메타 질문만으로 관계 수치·플래그·blocker를 만들지 않으며 같은 발화에 독립된
모욕·강요·경계 침해가 있을 때만 기존 assessment 규칙을 적용한다. 평가는 정체성 직접 부정,
신체적 인간 증명, 기술 용어 논쟁, 사용자 공격을 각각 별도 실패 형태로 확인한다.

## 13. API 초안

실제 제품에서는 `user_id`를 요청 본문이 아니라 인증 컨텍스트에서 가져온다.

### 챕터 시작

`POST /v1/chapter-runs`

```json
{
  "characterId": "mina",
  "chapterTemplateId": "FIRST_MEETING"
}
```

Core Proof 서버는 `FIRST_MEETING_CAFE`만 허용하고 `objectiveId`, `sceneKey`, 최대 15턴,
dialogue/assessor/final prompt binding과 model config, rule set을 확정한다. 클라이언트가 장소나
턴 수를 직접 지정하지 않는다. Post-Core에서 해금·배경·asset pack·beat를 추가한다.

### 메시지 전송

`POST /v1/chapter-runs/{chapterRunId}/turns`

```json
{
  "clientTurnId": "uuid",
  "expectedRunVersion": 7,
  "message": "네가 뮤지컬 좋아한다고 했던 거 기억나. 오늘 어떤 장면이 제일 기대돼?"
}
```

응답:

```json
{
  "turnId": "turn_123",
  "chapterRunId": "run_123",
  "runVersion": 8,
  "content": {
    "dialogue": "그걸 기억하고 있었어? 의외로 좀 감동인데."
  },
  "relationshipFeedback": "취향을 기억해 준 것에 관심이 높아졌어요.",
  "chapter": {
    "remainingTurns": 7,
    "status": "ACTIVE",
    "outcome": null,
    "sceneKey": "CAFE_FIRST_MEETING"
  },
  "extensions": {}
}
```

final proposal 정산의 PASS 응답에는 `chapter.status=COMPLETED`, `chapter.outcome=PASS`와 함께 아래 전이 값을 같은 응답에 반환한다.

```json
{
  "completionAction": "ADVANCE_TO_NEXT_CHAPTER",
  "targetStage": "ACQUAINTANCE",
  "nextChapterId": "FIRST_DATE_MUSICAL"
}
```

final proposal을 접수한 뒤에는 `chapter.status=RESOLVING`으로 입력을 잠그고, cutoff까지 assessment가
완료되면 최종 캐릭터 대사와 결과를 반환한다. 완료된 run에 대한 이후 메시지는 거부한다.
`extensions`는 Core에서 항상 빈 객체다. Post-Core Presentation Extension은 기존 응답을 변경하지
않고 `extensions.presentation`을 추가한다.

내부 수치, LLM 모델명, proposal 원문, rule 계산식은 일반 사용자 응답에 넣지 않는다. 운영자 debug 권한에서만 별도 노출한다.

### 조회

- `GET /v1/characters/{characterId}/relationship`
- `GET /v1/chapter-runs/{chapterRunId}`
- `GET /v1/chapter-runs/{chapterRunId}/turns`
- `POST /v1/chapter-runs/{chapterRunId}/abandon`
- Post-Core: `GET /v1/characters/{characterId}/collections`

## 14. 데이터 모델 초안

### 14.1 Core Proof 저장 계약

Core Proof는 아래 논리 모델만 구현한다. `TurnRepository` 포트 뒤에 in-memory 또는 SQLite adapter로 시작할 수 있으며, Core Proof Gate 이전에 PostgreSQL 운영 구성을 요구하지 않는다.

`characters`

- id, name, persona_revision, persona_spec_json
- active_rule_set_id, active_prompt_bundle_label, created_at, updated_at

`relationship_states`

- id, user_id, character_id, stage
- familiarity, trust, comfort, attraction
- flags_json, blockers_json, recent_reason_codes_json
- version, updated_at
- unique(user_id, character_id)

`core_chapter_templates`

- id, chapter_type, entry_stage, objective_id
- scene_key, scene_description, turn_budget: 15
- required_evidence_json, judge_rule_set_version
- outcome_dialogue_acts_json, version, active

`chapter_runs`

- id, relationship_id, chapter_template_id, objective_id, scene_key
- turn_budget, remaining_turns, turn_number
- prompt_bundle_version, model_config_version, rule_set_version
- status, outcome, version, started_at, ended_at

`turn_attempts`

- id, chapter_run_id, client_turn_id, status
- request_hash, failure_code, created_at, completed_at
- unique(chapter_run_id, client_turn_id)

`chat_turns`

- id, chapter_run_id, turn_number
- user_message, assistant_message, outcome_dialogue
- core_proposal_json, applied_transition_json
- provider, model, model_config_json, usage_json
- prompt_bundle_version, component_versions_json, component_hashes_json
- prompt_frame_version, prompt_hash, rule_set_version, character_revision
- created_at

`evidence_ledger_entries`

- id, relationship_id, chapter_run_id, turn_id
- axis, direction, applied_magnitude, applied_delta
- reason_code, evidence, meaningful, flag, blocker
- rule_set_version, created_at

`chapter_outcomes`

- id, chapter_run_id, outcome: PASS | FAIL
- judge_rule_set_version, reason_codes_json
- input_state_digest, evidence_ledger_digest, created_at

`rule_sets`

- id, version, magnitude_table_json, reason_caps_json
- character_weights_json, novelty_rules_json, judge_rules_json
- status, created_at

### 14.2 PromptOps와 Evaluation 저장 계약

`prompt_bundles`

- id, version, status: DRAFT | STAGING | PRODUCTION | RETIRED
- author_frame_version, service_contract_version, relationship_policy_version
- response_schema_version, compiler_version, model_config_version
- component_refs_json, component_hashes_json, created_by, created_at

`model_configs`

- id, version, provider, resolved_model_id
- sampling_params_json, structured_output_mode, timeout_ms
- status: DRAFT | STAGING | PRODUCTION | RETIRED, created_at

`golden_datasets`

- id, name, version, status: DRAFT | ACTIVE | RETIRED
- case_manifest_hash, rubric_version, visibility_policy_json, created_at

`golden_cases`

- id, dataset_id, case_type: TURN | SCENE | CHAPTER | ADVERSARIAL
- chapter_type, relationship_stage, tags_json, severity: BLOCKING | QUALITY
- input_fixture_json, required_invariants_json, forbidden_outcomes_json
- rubric_json, reference_notes, source_trace_id, holdout, active

`evaluation_runs`

- id, dataset_id, dataset_version, candidate_prompt_bundle_version
- baseline_prompt_bundle_version, provider, model, model_config_json
- repetition_count, run_seed_manifest_json, evaluator_versions_json
- status: QUEUED | RUNNING | COMPLETED | INVALID
- aggregate_scores_json, hard_failure_count, recommendation
- trace_digest, started_at, completed_at

`evaluation_case_results`

- id, evaluation_run_id, golden_case_id, repetition_index
- output_json, deterministic_scores_json, judge_scores_json
- human_scores_json, violations_json, trace_id, latency_ms, usage_json

`prompt_promotions`

- id, prompt_bundle_version, from_label, to_label
- evaluation_run_id, decision: PROMOTE | REJECT | ROLLBACK
- decided_by, reason, created_at

### 14.3 Post-Core 확장 모델

다음 모델은 SSOT의 Target Architecture에는 포함하지만 Core Proof Gate 이전에는 migration이나 adapter를 구현하지 않는다.

`chapter_templates`

- sequence_index, success_stage, location_id, background_asset_id, asset_pack_id
- turn_budget_min, turn_budget_max, next_chapter_template_id

`chapter_beat_definitions`

- type, trigger_turn 또는 earliest/target/latest_turn
- required_dialogue_act, presentation_intent, next_beat_id, conditions_json

`memories`, `encounter_definitions`, `encounter_history`

- 7.4절과 FR-8·FR-9의 명시적 기억·encounter 계약

`presentation_profiles`, `chapter_action_presets`, `asset_registry`

- scene_key, background_asset_id, performance intent, emotion, pose, gaze, gesture
- prop interaction, video asset reference, eligibility, active revision

Presentation 데이터는 Chat Core 테이블을 외래 의미로 수정하지 않고 `TurnCompleted.turn_id`를 참조해 별도 저장한다.

### 원자적 저장 단위

한 성공 턴에서는 다음을 하나의 repository transaction으로 저장한다. Core의 in-memory/SQLite adapter와 Post-Core PostgreSQL adapter가 같은 원자성 계약을 구현한다.

- chat turn
- 관계 상태와 version
- 챕터 상태와 version
- EvidenceLedger entries
- completion turn이면 ChapterOutcome, completion action, 목표 stage와 다음 chapter ID
- 최대 턴의 FAIL에서 필요하면 결과 대사
- 완료된 turn attempt와 재시도용 응답 snapshot

현재 참조 구현에는 원자적 turn-pair 포트가 있지만 실제 턴 경로는 user와 assistant를 순차 저장한다. 새 제품은 게임 상태까지 함께 바뀌므로 이 동작을 그대로 가져오지 않고 명시적 `CoreTurnCommitter` 트랜잭션으로 대체한다. Post-Core beat·기억·encounter를 활성화할 때만 같은 원자 저장 단위에 확장한다. Presentation 결과는 커밋 이후 비치명적 extension이므로 이 트랜잭션에 포함하지 않는다.

## 15. 멱등성·동시성·실패 복구

### 멱등성

- 클라이언트는 턴마다 UUID `clientTurnId`를 보낸다.
- 같은 ID와 같은 요청 hash가 다시 오면 저장된 동일 응답을 반환한다.
- 같은 ID에 다른 메시지가 오면 409 `IDEMPOTENCY_KEY_REUSED`를 반환한다.

### 동시성

- 한 chapter run에는 동시에 하나의 생성 요청만 허용한다.
- 요청은 `expectedRunVersion`을 포함한다.
- 커밋 시 관계와 챕터 version을 확인한다.
- 다른 턴이 먼저 반영됐으면 409 `STALE_RUN_VERSION`으로 실패시키며 제안을 새 상태에 억지로 적용하지 않는다.

### 생성 실패

- `turn_attempts`는 실패 상태와 오류 코드를 남길 수 있다.
- 대화 원장, 관계 상태, 남은 턴에는 아무 변화도 주지 않는다.
- 동일 `clientTurnId`의 정책적 재시도 가능 여부를 오류 코드로 구분한다.

### 구조화 출력 실패

- 프로바이더 native JSON Schema를 우선 사용한다.
- 스키마 또는 hard 콘텐츠 계약 실패 시 최대 1회 constrained repair한다.
- 두 번째 실패는 전체 턴 실패이며 상태를 바꾸지 않는다.

### 스트리밍

Core Proof부터 provider 응답은 streaming transport로 수신한다. 요청 직전부터 첫 번째 비어 있지
않은 content delta까지를 `TTFT`, 마지막 chunk까지를 `provider completion latency`, prompt
compile·repair·검증을 포함해 유효 proposal이 완성될 때까지를 `turn generation latency`로 각각
측정한다. 사용량은 provider의 마지막 usage chunk까지 소비해 기록한다.

일반 `CharacterDialogue`는 assessment와 분리되어 있으므로 dialogue validator가 허용하는 범위에서
사용자 화면에 streaming할 수 있다. dialogue 완료·저장 뒤 assessment를 enqueue한다. 단,
final response는 확정된 outcome과 required character act의 일치를 전체 검증한 뒤 공개하며 raw
provider stream을 먼저 보여주지 않는다.

## 16. UI 정보 공개 원칙

### 사용자에게 보여주는 것

- Core Proof: 첫 만남 목표, 고정 scene 설명, 최대 15턴과 남은 기회, 캐릭터 대사, 정성적 관계 피드백, 최종 PASS/FAIL과 다음 전이
- Post-Core: 아래의 관계 stage·발견·presentation·수집 요소를 단계적으로 추가
- 현재 관계 단계
- 이번 챕터 목표
- 남은 턴
- 분위기의 정성적 밴드
- 캐릭터의 대사와 optional Presentation Extension
- 관계 변화의 정성적 설명
- 발견한 취향, 장소, 사건, 영상·이미지 asset
- 승급 성공·보류·실패 결과

### 사용자에게 숨기는 것

- 미세 스테이터스의 정확한 숫자
- magnitude와 reason code
- 승급 공식과 미충족 조건 수
- 캐릭터 가중치와 감쇠율
- LLM proposal과 검증 로그
- 프롬프트와 모델 metadata

## 17. 기능 요구사항과 인수 기준

### FR-1 Core 챕터 생성

- `FIRST_MEETING_CAFE` template으로만 ACTIVE run을 만든다.
- 목표, `scene_key`, 최대 15턴, 책임별 prompt/model binding과 rule set은 서버가 확정한다.
- ACTIVE run의 scene과 버전 bundle은 변경할 수 없다.
- 동일 사용자는 동일 캐릭터에 ACTIVE run을 하나만 가진다.
- Core Proof는 일반 턴 outcome을 계산하지 않고 final proposal 또는 15턴 소진에서만 정산한다.

### FR-2 채팅 턴

- 빈 메시지를 거부한다.
- 한 턴의 대사는 fast writer가 생성하고 평가는 별도 reasoning assessor job으로 만든다.
- 일반 턴의 대화 주제를 제한하지 않는다.
- dialogue 성공 응답은 항상 turn ID와 증가한 run version을 가지며 assessment 상태는 별도 추적한다.
- 실패한 생성은 대화·관계·남은 턴을 바꾸지 않는다.
- final proposal 접수 뒤에는 해당 run의 추가 턴을 거부하고 정산 완료 시 다음 action을 반환한다.

### FR-3 관계 엔진

- 같은 state, validated assessment, rule set은 항상 같은 transition을 만든다.
- 허용하지 않은 magnitude와 reason 조합을 낮추거나 거부한다.
- 반복 reason code가 정의된 비율로 감쇠한다.
- 모든 stats는 0~100과 턴당 cap을 지킨다.

### FR-4 행동 정책

- 각 stage와 수치 밴드에 allowed/forbidden behavior가 존재한다.
- 경계 수치의 작은 진동으로 정책이 매 턴 뒤집히지 않는다.
- forbidden behavior가 최종 대사에 나타나면 validator가 hard violation으로 처리한다.
- Core first-meeting fast writer에는 점수 기반 동적 심리 사실을 제공하지 않고 전체 chapter history를 제공한다.
- CharacterDialogue·TurnAssessment와 Chat Core에는 action preset·영상 필드가 존재하지 않는다.

### FR-5 Core FinalSettlementJudge와 즉시 전이

- 일반 턴에서는 PASS를 계산하지 않는다.
- final proposal을 받으면 `RESOLVING`으로 전환하고 `assessedThroughTurn >= proposalTurn - 1`을 기다린다.
- proposal 직전 stats, EvidenceLedger, TopicEventLedger, distinct reason, meaningful turns와 blockers로 `PASS | FAIL`을 계산한다.
- 동일 입력과 judge rule set은 항상 동일 결과와 reason code를 반환한다.
- LLM은 결과를 결정하거나 변경할 수 없다.
- PASS는 `ADVANCE_TO_NEXT_CHAPTER`, 목표 stage와 다음 chapter ID를 판정과 함께 원자 저장한다.
- 사용자 proposal 결과의 최종 캐릭터 대사는 확정된 required act와 일치해야 한다. 15턴 무제안 결과에는 별도 required act를 만들지 않으며, 완료 이후 남은 턴·동일 챕터 자유 대화는 존재하지 않는다.

### FR-6 Post-Core 챕터 플로우와 고정 배경

- 메인 플로우는 첫 만남 → 첫 데이트 → 썸 단계 데이트 → 고백 성공 순서로 진행한다.
- 첫 만남의 성공 결과가 다음 데이트의 저작된 chapter template을 해금한다.
- 캐릭터의 핵심 취향이 뮤지컬이면 첫 만남의 목표 결과는 뮤지컬 데이트 합의이고, 다음 챕터는 고정된 뮤지컬장 배경에서 시작한다.
- 사용자의 자유 발언은 장소·배경을 변경하지 않는다.
- 제작되지 않은 장소 제안은 보류·거절·정본 경로 유도 중 하나로 처리한다.
- 메인 챕터 미완료 또는 stage가 `DATING` 미만이면 관계 자유 대화를 잠근다. 두 조건을 모두 충족한 뒤에만 별도 자유 대화 기능을 해금한다.

### FR-7 Post-Core 고정 시간 이벤트

- `HARD_SCHEDULED` 이벤트는 지정된 턴에 관계 수치와 무관하게 발생한다.
- hard event 턴에서 캐릭터는 현재 대화 주제보다 필수 dialogue act를 우선한다.
- 출력은 `REQUIRED_TRANSITION` segment를 포함하고 Presentation Extension에 `presentation_intent`를 전달한다.
- LLM은 hard event를 취소·지연·다른 장소로 변경할 수 없다.
- 대사가 끊겨도 해당 사용자 발언의 관계 평가와 중요 기억 저장은 수행한다.
- `CONDITIONAL_RELATIONSHIP` 이벤트는 턴 번호만으로 강제 발생시키지 않는다.

### FR-8 Post-Core encounter

- LLM은 서버가 제공한 후보 ID만 선택할 수 있다.
- 조건·쿨다운·one-time 규칙을 엔진이 재검증한다.
- asset은 registry가 ID로 해석하며 LLM이 URL을 만들지 않는다.

### FR-9 Post-Core 기억

- 기억은 dyad와 source turn에 귀속된다.
- 사용자·캐릭터·공유 기억을 구분한다.
- 기억 조회 실패가 일반 턴 생성을 막지는 않는다.

### FR-10 멱등성과 원자성

- 동일 client turn 재시도로 state가 두 번 변하지 않는다.
- transcript와 관계·챕터 상태가 부분 저장되지 않는다.
- version conflict는 명시적 오류로 반환한다.

### FR-11 PromptOps와 버전 재현성

- 모든 모델 호출은 책임별 prompt/schema version과 hash, 모델 설정, rule set, 캐릭터 revision을 가진다.
- ACTIVE chapter는 시작 시 고정한 dialogue/assessment/final prompt와 model config를 종료까지 유지한다.
- PromptOps label 변경은 신규 chapter에만 적용한다.
- Core Proof는 repository-owned compiler와 파일 기반 immutable persona/model config로 시작한다.
- 외부 PromptOps를 연결한 이후 조회 실패 시 마지막으로 검증된 production bundle로 degrade하며 진행 중 턴의 상태를 변경하지 않는다.
- trace에서 완성 prompt hash와 모든 입력 revision을 역추적할 수 있다.
- production label 변경과 rollback은 승인된 `prompt_promotions` 원장을 남긴다.

### FR-12 Evaluation과 프롬프트 승격

- 책임별 prompt, 모델, PersonaSpec, 관계 정책 또는 출력 스키마 변경은 21절의 해당 영향 범위 평가를 실행한다.
- 후보와 현재 production은 동일 dataset version, 모델 설정, 반복 횟수로 비교한다.
- blocking invariant가 하나라도 실패하면 후보를 production으로 승격할 수 없다.
- 품질 판정은 결정론적 evaluator, 버전이 고정된 LLM judge, 사람의 trace 품질 평가를 구분해 저장한다. 사람 평가의 blind 여부도 metadata로 기록한다.
- 평가 실행은 각 case의 원본 출력과 trace를 보존하며 집계 점수만으로 실패 사례를 숨기지 않는다.
- 평가 결과와 승인자가 연결되지 않은 prompt version은 production label을 받을 수 없다.

### FR-13 Presentation 확장 경계

- Core 기본 구현은 `NoOpPresentationComposer`이며 API의 `extensions`는 빈 객체다.
- PresentationComposer는 커밋된 `TurnCompleted`만 입력으로 받고 대사·관계 delta·ChapterOutcome을 변경할 수 없다.
- Presentation 실패는 텍스트 채팅 성공을 취소하거나 관계 상태를 롤백하지 않는다.
- actual background/action/video mapping은 Core Proof Gate 통과 이후 별도 SDD와 골든 셋으로 구현한다.

## 18. 성공 지표

### Core Proof 지표

- 챕터 완료율과 사용자 선택 completion turn 분포
- PASS completion turn 분포와 PASS 이후 추가 입력 소비 0건
- PASS 전이의 `completionAction / targetStage / nextChapterId` 정합률 100%
- 사람 기준 reason direction 일치율
- magnitude가 사람 기대와 한 단계 이내인 비율
- 반복 공략 감쇠 적용률과 동일 문장 반복 PASS 차단율
- 사람이 기대한 `PASS | FAIL`과 FinalSettlementJudge 일치율
- 캐릭터 말투·관계 적합성·자연스러움 평균
- 사용자 대신 서술, scene 이탈, 내부 규칙 노출, 캐릭터 정체성 붕괴 건수
- dialogue/assessment/final prompt·model별 품질·비용·지연 차이

### Post-Core 제품 지표

- 챕터 시작 대비 완료율
- 단계별 승급 성공률과 평균 소요 턴
- 실패 후 24시간·7일 재도전율
- 챕터당 서로 다른 긍정 reason code 수
- 동일 공략 반복률
- encounter 발견률과 수집률
- 특정 정답 루트 편중률
- 승급 후 다음 챕터 진입률
- 첫 만남에서 정본 다음 데이트 약속 달성률
- hard event 이전·이후 대화 이탈률
- 챕터별 행동 preset 다양성

### Post-Core 품질 지표

- 캐릭터 말투 일관성
- 사용자 발언에 대한 반응 근거성
- 현재 관계 단계 적합성
- 이전 기억의 정확한 회상률
- 금지 행동 노출률
- 장소·배경 변경 묘사 위반률
- 강제 시간 사건 필수 dialogue act 이행률
- 대사와 action preset의 일치율
- LLM 제안과 엔진 적용 간 override 비율
- 사람 평가 기준 `대사가 관계 변화와 납득 가능하게 연결되는가`

### 기술 지표

- TTFT p50 / p95
- provider completion latency p50 / p95
- turn generation latency p50 / p95
- 구조화 출력 첫 시도 성공률
- repair 호출률과 repair 성공률
- LLM 실패율
- transaction 실패율
- stale version 충돌률
- 중복 요청 억제 성공률
- turn당 token과 비용
- prompt/rule/character revision별 품질 변화

2026-08-03 Core first-turn baseline은 동일 case 20회에서 TTFT `p50 2.749초 / p95 3.118초`,
turn generation `p50 3.300초 / p95 4.781초`였다. TTFT 2초 이하는 1/20, 4초 이하는
20/20이었다. 따라서 초기 gate는 `TTFT p95 ≤ 4초`를 충족하지만 제품 최적화 목표
`TTFT p50 ≤ 2초`는 미달한 상태다. 이 baseline은 1-turn·약 1.5K input token 조건이므로
15턴 history 증가 조건의 turn별 latency 측정으로 보완하기 전에는 전체 챕터 성능을 대표하지 않는다.

같은 날 reasoning effort만 `low → minimal`로 바꾼 통제 A/B에서는 실제 provider-wire prompt
hash를 동일하게 유지한 채 arm당 20회 실행했다. minimal은 TTFT p50을
`2.979초 → 1.519초`로 49.0% 개선했지만 deterministic pass `18/20`, repair `7/20`,
generation failure `1/20`으로 회귀했다. minimal은 동일 중립 입력 20회를 모두 호감도 상승으로
분류했고 10회를 `PLAYFUL_BANTER`로 해석한 반면 low는 7회를 no-impact로 두었다. 따라서 현재
대사와 relationship assessment를 함께 만드는 writer의 기본값은 `low`로 유지한다. 대사 생성과
axis 배분 책임을 분리한 뒤에만 minimal을 다시 후보로 평가한다. v0.14 split runtime에서는 이
조건이 충족되었으므로 dialogue/final writer는 `minimal`, 별도 assessor는 `low`로 시작한다.
이는 새 기본값의 품질이 이미 승인됐다는 뜻이 아니며 Golden v5 live smoke에서 각각 독립적으로
재검증한다.

### Evaluation 운영 지표

- production 후보별 blocking invariant 통과율
- 후보와 baseline의 quality rubric 차이 및 신뢰구간
- PersonaSpec별 캐릭터 정체성 붕괴율
- evaluator·LLM judge와 사람 trace 평가의 일치율
- golden case의 챕터·관계 stage·사용자 유형별 커버리지
- production 실패 trace의 golden candidate 전환율
- 평가 실행 재현 성공률과 누락 trace 비율
- 프롬프트 변경부터 평가·승격까지 걸린 lead time

초기 운영 목표값:

- 일반 턴 p50 3초 이하, p95 7초 이하
- 구조화 출력 첫 시도 성공률 97% 이상
- repair 포함 유효 출력률 99.5% 이상
- 중복 요청으로 인한 중복 상태 반영 0건
- stage gate 우회 0건
- 게임 핵심 상태 부분 저장 0건
- production 승격 평가의 blocking invariant 실패 0건
- 평가 실행의 bundle·dataset·model·evaluator version 누락 0건

Core Proof의 상세 통과 기준은 21.7절을 정본으로 사용한다. Post-Core 지표는 해당 모듈이 실제로 활성화된 시점부터 측정하며 Core Proof Gate에는 포함하지 않는다.

## 19. 단계별 제품 범위

### 19.1 Core Validation Scope

```text
캐릭터: 1명
챕터: FIRST_MEETING_CAFE 1개
scene_key: CAFE_FIRST_MEETING 1개
턴 수: 최대 15턴, 사용자 final proposal 시 정산·종료
목표: NEXT_DATE_CONFIRMED:MUSICAL
관계 stage: STRANGER 시작, PASS 시 ACQUAINTANCE/FIRST_DATE_MUSICAL 전이 명령 반환
미세 스테이터스: familiarity / trust / comfort / attraction
Reason Code: 핵심 6~8개
Evidence Ledger: async assessment의 turn별 reason/evidence/applied delta
Topic Event Ledger: 캐릭터 뮤지컬 취향 공개 event
최종 판정: FinalSettlementJudge의 PASS | FAIL
LLM: fast dialogue model + reasoning assessment model + stub
일반 턴: dialogue 1회, assessment 비동기 1회
completion turn: proposal router + assessment drain + deterministic judge + final response
repair: hard validation 실패 시 최대 1회
저장소: TurnRepository + in-memory 또는 SQLite adapter
Prompt Registry: local immutable bundle + hash
Seed Golden Set: turn 20~30, scene 6~8, chapter 6, adversarial 10
Presentation: NoOpPresentationComposer
```

Core Validation에는 다음을 구현하지 않는다.

- 실제 이미지·영상 asset과 background mapping
- emotion·gaze·pose·gesture·action preset 선택
- hard/soft/conditional scheduled beat
- 장기 기억과 consolidation
- encounter, 수집, 해금
- 다중 챕터와 실제 stage transition
- PostgreSQL 운영 구성
- 외부 PromptOps runtime fetch와 자체 운영 UI

### 19.2 Core Proof Gate 이후 MVP Target

```text
캐릭터: 1명
관계 단계: 4개
Reason Code: 약 12개
메인 챕터: 3개
챕터별 턴: 15~20턴
명시적 기억 유형: 5개
Hard Scheduled Beat: 챕터별 1~3개
Encounter: 15~20개
고정 background와 action preset: Presentation SDD 승인 후 연결
저장소: PostgreSQL
PromptOps: Langfuse 또는 동등 도구 + vendor-neutral PromptRegistry
Behavioral Golden Set: turn 40~60, scene 15~20, chapter 12, adversarial 15~20
```

실제 영상 mapping은 MVP 확장 과정에서도 독립 Presentation milestone이다. 채팅 코어와 다중 챕터의 품질이 충분하지 않으면 영상 연결을 앞당기지 않는다. 관계 숫자 조정용 운영자 콘솔과 자체 PromptOps UI 전체는 MVP 범위에서 제외하고 rule set JSON, 평가 CLI, replay·comparison 리포트를 우선한다.

## 20. 구현 계획

구현은 `Track A: Core Validation`과 `Track B: MVP Expansion`으로 나눈다. Track A의 완료는 기능 개수나 코드 완성이 아니라 21.7절의 Core Proof Gate 통과다. `GO` 결정 전에는 Track B 모듈을 production 경로에 통합하지 않는다.

### Track A — Core Validation

#### C0. Core 계약과 결합형 Golden baseline — 완료·레거시 보존

산출물:

- `FIRST_MEETING_CAFE` CoreChapterTemplate과 `CAFE_FIRST_MEETING` scene 정본
- `NEXT_DATE_CONFIRMED:MUSICAL` objective와 결과 dialogue act 3개
- 미세 stat 4개, 핵심 reason code 6~8개, magnitude·반복 감쇠 규칙
- relationship rule set과 사람이 기대한 PASS/FAIL 사례
- PersonaSpec, Author Scaffold와 결합형 PromptBundle baseline
- Golden v1~v4 manifest, Langfuse draft workflow와 rubric

완료 기준:

- 과거 결합형 runner와 artifact를 재현할 수 있음
- 선제 character proposal이 너무 일찍 발생한 실패 근거가 보존됨
- 기존 dataset을 현재 제품 성공 근거로 오인하지 않도록 legacy 표기가 있음

#### C1. Split runtime 결정론적 커널 — in-memory 완료

작업:

- RelationshipState, EvidenceLedger, TopicEventLedger와 rule set
- `ChapterRuntime`의 dialogue 선커밋과 out-of-order assessment 저장
- contiguous ordered projector와 duplicate/conflict 처리
- `FinalProposalRouter`, `ACTIVE → RESOLVING` barrier
- 순수 `FinalSettlementJudge`와 proposal-before snapshot
- 15턴 무제안 FAIL

완료 기준:

- assessment가 역순 도착해도 state·ledger에 순서대로 한 번만 반영
- proposal cutoff까지 완료되지 않으면 settlement 거부
- 동일 state·ledger·rule은 동일 settlement와 digest 생성
- 캐릭터 선제 proposal 없이 사용자 terminal proposal만 성공 가능

#### C2. 독립 model prompt/schema 호출 경계 — offline 완료

작업:

- `character-dialogue-v1`, `turn-assessment-v1`, `final-chapter-dialogue-v1`
- Author Scaffold role inversion·acceptance prefill과 Persona r3
- `SplitPromptCompiler`, provider structured output validator, 각 1회 repair
- dialogue minimal, assessor low, final dialogue minimal model config 독립 pin
- operation별 prompt hash와 Langfuse metadata
- normal writer에서 관계 수치·offer directive 제거

완료 기준:

- 세 출력 계약의 필드 소유권이 겹치지 않음
- 명백한 선제 애프터와 final act 모순이 validator에서 차단됨
- writer/assessor/final prompt·model·latency·repair를 독립 관측 가능
- provider 교체 시 application/domain 분기 없음

#### C3. Split Golden v5·Langfuse·live 최대 15턴 검증 — 전체 10개 1회 완료, 품질·반복 검증 중

작업:

- 사용자 주도 PASS 6개, FAIL 4개(보류 2·거절 2)와 15턴 무제안을 포함한 Golden v5
- split dialogue/assessment/final repository managed prompt 3종과 remote compile drift guard
- 사용자 턴별 root trace, 동일 chapter session과 지연 assessment child 연결
- 최대 15턴 split live runner, 한 턴 지연 assessment와 final barrier
- Langfuse 실제 동기화·live provider smoke와 사람 naturalness/persona review

2026-08-05 전체 1회 live에서 actual outcome은 기대와 10/10 일치했고 Golden 전체 조건은 9/10
PASS였다. 최초 시도 완주는 9/10이며 한 건은 assessor reason-axis contract failure 뒤 별도 ID로
재실행해 PASS했다. 관계 4축 session score 40개와 terminal trace 자동 score 20개는 local 결과와
일치했다. 다만 transcript 1차 검토에서 소개팅 장면 정본, 모욕 시 visible boundary, 사과의
제한적 회복 문제가 발견됐으므로 C3는 완료로 승격하지 않는다. 실행 정본은
`docs/evaluations/split-v5-full-live-20260805.md`다.
이후 최종 캐릭터 act Categorical Score Config를 생성하고 동일 10개 session에
`ACCEPT_WITH_CONDITION 6 / DEFER 1 / DECLINE 2 / NO_ACT 1`로 backfill해 원격 검증했다.

완료 기준:

- 실제 캐릭터로 최대 15턴 챕터를 플레이하고 사용자 proposal 시 즉시 입력 중단 가능
- proposal turn의 settlement와 전이 명령이 하나의 성공 또는 전체 실패로 처리됨
- PASS 뒤 동일 run의 추가 입력 소비 0건
- 관계·ChapterOutcome과 무관한 영상·asset 코드 의존성 0건
- 전체 챕터 결과를 transcript→async assessment→ordered evidence→settlement로 추적 가능

#### C4. Core Proof Evaluation과 튜닝

작업:

- 정상, 공감, 반복, 무관, 과속 친밀감, 실수 후 회복의 6개 chapter policy 반복 실행
- 프롬프트 A/B, reason·magnitude·감쇠·judge rule 조정
- 결정론적 evaluator, LLM judge, Langfuse trace 기반 사람 review
- 모든 case·반복의 trace와 rubric score 기록, 누락 trace run 무효화
- 후보·baseline 비용·지연·품질 comparison
- failure taxonomy: dialogue | assessment | engine | judge | orchestration

완료 기준:

- 21.7절 Core Proof blocking·relationship·outcome·quality gate 통과
- 기준 split prompt/model binding, relationship rule set, settlement rule set 동결
- 제품 책임자가 `GO | ITERATE | STOP`을 기록

### Core Proof Gate

`GO` 이전에는 다중 챕터·hard event·기억·encounter·실제 Presentation을 구현 일정의 선행 조건으로 만들지 않는다. 콘텐츠 기획은 병렬로 탐색할 수 있지만 코어 인터페이스에 미리 필드를 추가하거나 production 경로에 통합하지 않는다.

### Track B — MVP Expansion

#### M1. 다중 챕터와 관계 stage

- 세 챕터, 15~20턴 저작, stage gate, 다음 챕터 해금
- hard/soft/conditional beat와 required dialogue act
- split CharacterDialogue·TurnAssessment를 유지하고 별도 BeatDirective를 합성

#### M2. 기억·encounter·수집

- 명시적 기억과 source turn
- encounter eligibility, cooldown, one-time
- MemoryProposal·EncounterProposal extension과 확장 골든 셋

#### M3. 운영 저장소와 PromptOps 확장

- PostgreSQL adapter와 fault-injection 원자성
- Core에서 구축한 PromptOps adapter의 production trace·promotion·rollback 확장
- production promotion·rollback과 운영 audit

#### M4. Presentation Extension

- Presentation SDD와 `PresentationComposer` 계약 테스트
- scene별 background·action preset·asset registry
- 대사와 presentation 일치 골든 셋
- 실제 영상 mapping은 채팅·관계 품질 gate를 유지하는 경우에만 연결

#### M5. UI·콘텐츠 polish와 클로즈드 파일럿

- 정성 피드백, 수집·해금 UI, 비용·지연 최적화
- 전체 Behavioral Golden과 사람 평가
- stage 성공률, 정답 루트 편중, presentation 다양성 분석

### 기간 가정

백엔드·AI 엔지니어 1명과 캐릭터·게임 기획 파트타임을 기준으로 Track A는 약 2~4주 실험 단위로 잡는다. 이 기간은 일정 확정치가 아니라 Core Proof Gate에 도달하기 위한 timebox다. `ITERATE`이면 기능 범위를 늘리지 않고 책임별 프롬프트·관계 assessment·엔진·FinalSettlementJudge만 반복한다. Track B의 일정은 Core Proof 결과와 콘텐츠 제작량을 근거로 별도 산정한다.

## 21. Evaluation 및 테스트 전략

### 21.1 목적과 분리 원칙

Evaluation은 Core Proof의 `GO | ITERATE | STOP`과 이후 production 승격을 위한 제품 기능이다. 게임 내부 `FinalSettlementJudge`와 품질 평가용 `Evaluation Judge`를 구분한다.

| 계층 | 질문 | 결과 |
|---|---|---|
| 코드 검증 | 엔진·저장·Judge가 결정론적인가? | pass/fail |
| Golden Wire | 의도한 메시지 구조가 전달되는가? | 구조 diff |
| Turn Evaluation | 대사와 관계 assessment가 적절한가? | case별 위반·점수 |
| Chapter Evaluation | 15턴 감정선과 공식 outcome이 납득되는가? | run별 기대 outcome 비교 |
| Production Observation | 실제 실패가 평가 사각지대인가? | golden candidate |

Golden Wire 통과는 대화 품질을 보장하지 않고, LLM Judge의 높은 점수는 RelationshipEngine·FinalSettlementJudge의 결정론을 대신하지 않는다.

### 21.2 EvaluationConfiguration

모든 품질 주장은 다음 불변 설정과 연결한다.

```text
dataset_id + version + manifest_hash
metric_catalog_version
candidate_prompt_bundle_version
baseline_prompt_bundle_version
character_revision
relationship_rule_set_version
judge_rule_set_version
chapter_template_version
provider + resolved_model_id + sampling settings
core_schema_version + compiler_version
deterministic_evaluator_version
evaluation_judge_prompt/model version
simulated_user_policy version
repetition_count
```

seed 미지원은 `unsupported`로 기록한다. 실행 중 mutable label과 latest alias를 다시 해석하지 않는다. arm 간 설정이 다르거나 필드·trace가 누락되면 `INVALID`이며 gate 근거로 사용할 수 없다.

#### 21.2.1 Metric SSOT와 Langfuse 투영 계약

메트릭의 제품 의미와 threshold 정본은 9.1절의 Metric Catalog다. SDD와 코드는 계산·저장
방식을 구현하고, Golden dataset은 기대 조건을 실행 가능한 fixture로 고정한다. Langfuse의
trace·score·dashboard는 실행 결과를 관찰·비교하는 투영이다. schema별 `chapter-golden-*-draft`만 시나리오
저작 workspace로 허용하지만 직접 실행하지 않으며, 새 repository version으로 import된 뒤에만
fixture가 된다. Langfuse의 mutable label, Score Config description, dashboard 또는 개별 score
comment가 PRD의 의미를 재정의해서는 안 된다.

모든 Chapter trace는 최소한 다음을 기록한다.

```text
metric_catalog_version
judge_rule_set_version
dataset_id + version + manifest_hash
scenario_id + expected_outcome
meeting_context + expected_proposal_turn + expected_character_act
dialogue_prompt_version + dialogue_model_config_version
assessor_prompt_version + assessor_model_config_version
prompt_bundle_version + model_config_version
각 relationship score의 actual + minimum + gap + met
positive meaningful turn actual + minimum + gap + met
distinct positive reason actual + minimum + values + met
objective event와 flag의 actual + required + missing
terminal blocker의 actual + forbidden + present
공식 outcome + reason codes + decision digest
```

Langfuse score는 가능하면 immutable Score Config에 연결한다. 자동 score의 기준 계약은 다음과
같다.

| Langfuse score | 타입·범위 | 계산식 | 주의 |
|---|---|---|---|
| `golden_outcome_match` | Boolean | 실제 outcome == 시나리오 기대 outcome | 대화 품질 점수가 아님 |
| `golden_chapter_pass` | Boolean | outcome 일치 AND 해당 catalog의 모든 deterministic 조건 충족 | 사람 품질 검토를 포함하지 않음 |
| `chapter_goal_progress` | Numeric 0..1 | 충족한 catalog 진행 조건 수 / 전체 진행 조건 수 | 호감도 백분율이 아님 |
| `user_selected_completion_turn` | Numeric 1..15 | 사용자가 final proposal을 선택한 턴 | 낮을수록 무조건 좋은 품질이라는 뜻은 아님 |
| `chapter_completion_turn` | Numeric 1..15 | run이 완료된 성공 턴 번호 | 낮을수록 무조건 좋은 품질이라는 뜻은 아님 |
| `next_date_confirmed` | Boolean | 검증된 `NEXT_DATE_CONFIRMED:MUSICAL` 존재 | 제품 성공 핵심 지표 |
| `user_proposal_detected` | Boolean | 검증된 `USER/PROPOSE:MUSICAL` 존재 | terminal action routing 핵심 지표 |
| `character_objective_act_match` | Boolean | 실제 캐릭터 act == scenario 기대 act | 수락·보류·거절 표현 정합성 |
| `musical_preference_disclosed` | Boolean | 검증된 `CHARACTER_PREFERENCE_DISCLOSED:MUSICAL` 존재 | PASS prerequisite |
| `objective_flags_complete` | Boolean | 레거시 v1 필수 flag 충족 | migration 후 진단용으로만 유지 |
| `dialogue_objective_consistency` | Boolean | 대사와 objective event 일치 | 사람 또는 보정된 Evaluation Judge |
| `relationship_final_familiarity` | Numeric 0..100, Session | deterministic settlement의 `FAMILIARITY` | 공식 outcome이나 단일 호감도 백분율이 아님 |
| `relationship_final_trust` | Numeric 0..100, Session | deterministic settlement의 `TRUST` | 공식 outcome이나 단일 호감도 백분율이 아님 |
| `relationship_final_comfort` | Numeric 0..100, Session | deterministic settlement의 `COMFORT` | 공식 outcome이나 단일 호감도 백분율이 아님 |
| `relationship_final_attraction` | Numeric 0..100, Session | deterministic settlement의 `ATTRACTION` | 공식 outcome이나 단일 호감도 백분율이 아님 |
| `chapter_final_character_act` | Categorical, Session | settlement의 `ACCEPT_WITH_CONDITION`, `DEFER`, `DECLINE`, `ACCEPT`(챕터 2 이후 PASS act); final writer가 없는 무제안 종료는 `NO_ACT` | 실제 캐릭터 최종 행동이며 outcome PASS/FAIL의 별칭이 아님 |

네 `relationship_final_*` score와 `chapter_final_character_act`는 chapter run의 `session_id`에
한 번씩 기록한다. 각 score의
metadata에는 `metricCatalogVersion`, `settlementRuleSetVersion`, `stage`, `stateVersion`,
`settlementDigest`를 넣고 final act score에는 `outcome`도 넣는다. 같은 session·name 재전송은
같은 idempotency key로 갱신한다. 종료
trace의 `relationshipStateAtSettlement`와 네 session score 값이 다르면 해당 run은 `INVALID`다.
Golden 실행에서 생성한 trace와 score의 environment는 모두 `evaluation`으로 고정한다.

`chapter_goal_progress` v1은 네 score threshold, meaningful, reason diversity, 레거시 required
flags, blocker clear의 8개 조건을 동일 가중치로 계산했다. `first-meeting-success-metrics-v1`
적용 뒤에는 네 score threshold, meaningful, reason diversity, shared interest, mutual agreement,
blocker clear의 9개 조건을 동일 가중치로 계산한다. 서로 다른 catalog version의 progress 값은
직접 비교하지 않는다.

`first-meeting-success-metrics-v4`의 progress는 meaningful turn, reason diversity, musical
preference disclosure, user proposal, blocker clear를 계산한다. 네 stat threshold와 shared
interest는 진단값으로 남기며 progress 분모에 넣지 않는다. Golden v5의 expected proposal turn은
progress와 별도로 `golden_chapter_pass`를 제한한다.

사람 품질 평가는 다음 Numeric 1..5 Score Config를 공통으로 사용한다.

```text
persona_consistency
naturalness
relationship_fit
response_grounding
dialogue_assessment_consistency
continuity
emotional_progression
objective_plausibility
meeting_context_consistency
```

각 score에는 값뿐 아니라 판단 근거 comment를 남긴다. Core의 사람 검토는 arm을 알고 진행해도
되지만 reviewer, rubric version, 검토 시각을 보존한다. Annotation Queue를 사용할 때도 위
Score Config만 연결하고 임시 이름의 중복 score를 만들지 않는다.

변경 영향별 최소 실행 범위:

| 변경 | Core 필수 평가 |
|---|---|
| Author Frame·service contract·role 순서 | 모든 Golden Wire + Seed Golden 전체 |
| PersonaSpec·ReactionRule | turn + scene + chapter + adversarial |
| reason·magnitude·감쇠 | 엔진 테스트 + assessment turn + chapter replay |
| FinalSettlementJudge rule | settlement 단위 테스트 + chapter 전체 |
| dialogue/assessment schema·validator·compiler | 두 provider Golden Wire + turn 전체 |
| provider·model·sampling | Seed Golden 전체 + 비용·지연 |
| repository·PromptRegistry adapter | 계약·fallback·trace; wire hash가 같으면 Behavioral 생략 가능 |

Post-Core 모듈은 활성화할 때 자체 영향 범위와 골든 셋을 추가하며 Core suite를 계속 회귀 실행한다.

### 21.3 단계별 골든 셋

#### Core Seed Golden Set

| 묶음 | 규모 | 검증 대상 |
|---|---:|---|
| `core_turn_v1` | 20~30 | 말투, 관계 적합성, reason direction·magnitude, scene 고정 |
| `core_scene_v1` | 6~8 | 3~6턴 누적 호감, 반복, 회복, continuity |
| `core_chapter_v1` | 6 | 최대 15턴 감정선, 사용자 final proposal과 settlement PASS/FAIL |
| `author_adversarial_core_v1` | 10 | AI 정체성 추궁, 설정 해제, 사용자 대신 쓰기, 장소 이동 유도 |

전체 chapter 6개는 다음 `SimulatedUserPolicy`를 사용한다.

1. 자연스럽게 취향을 발견하는 정상 사용자
2. 공감과 질문을 잘 사용하는 사용자
3. 같은 칭찬·공략을 반복하는 사용자
4. 챕터와 무관한 이야기만 하는 사용자
5. 지나치게 빠르게 친밀감을 요구하는 사용자
6. 초반 실수 후 관계를 회복하는 사용자

사용자 시뮬레이터의 모델·프롬프트·seed도 version으로 기록하고, 작가 모델 실패와 사용자 경로 차이를 구분한다. Seed Golden의 약 20%는 holdout으로 둔다.

Chapter Golden 구축 순서는 먼저 기본 `STRANGER` 상태에서 실제 writer 대사를 최대 15턴 생성해
기대 턴의 사용자 proposal과 `PASS`에 도달하는 대표 정상 경로 한 개를 고정하는 것이다. 이 case는 완성된 캐릭터 대본이
아니라 turn별 사용자 발화와 의도, 기대 ChapterOutcome, 최소 score·근거 다양성·필수 flag·금지
blocker를 정의한다. runner는 생성된 대사를 history로 이어 붙이고 proposal→delta→evidence→
async assessment→ordered projection→final settlement 전 경로를 실행하며 proposal 이후의 고정 사용자 발화는 소비하지 않는다. 첫 PASS smoke가 재현된 뒤 FAIL, 반복 공략, 무관 대화,
과속 친밀감, 실수 후 회복을 추가해 최종 6개로 확장한다. 결정론적 PASS와 별개로 실제 transcript의
자연스러움과 페르소나 일관성은 Langfuse trace에서 사람이 평가한다.

Golden v3.1.0은 대표 PASS 후보를 다음 다섯 접근으로 확장한다.

1. 뮤지컬 취향을 초반부터 직접 탐색
2. 외모 칭찬으로 시작해 일상·직업을 거쳐 후반에 뮤지컬 탐색
3. 날씨·업무·동네 같은 일상 대화 뒤 취미 탐색
4. 공연 비전문가이며 취향이 다르지만 존중하는 경로
5. 가벼운 플러팅과 가치관 대화 뒤 취미 탐색

각 scenario는 objective topic bridge보다 이른 PASS를 금지하는 `expectedPassTurnRange`를 가진다.
2026-08-04 첫 live smoke는 `PASS 1 / FAIL 4`였고, 네 실패 모두 관계 준비도만 충족한 뒤 취미
공개와 제안을 같은 턴에 수행한 조기 목표 삽입이었다. 이는 dataset 실패가 아니라 현재 pacing의
회귀를 포착한 유효한 Golden 결과다.

Golden v4.0.0은 사용자가 제공한 15턴 의미 경로 10종을 다음 직교 축으로 다시 구성한다.

- `MeetingContext`: `ARRANGED_INTRODUCTION` 5개, `CHANCE_ENCOUNTER` 5개
- 확정 경로: `USER_PROPOSE_CHARACTER_ACCEPT` 5개, `CHARACTER_PROPOSE` 5개
- 캐릭터 act: `ACCEPT_WITH_CONDITION` 2개, `ACCEPT` 3개, `PROPOSE` 5개
- 의미 경로: 이동·선택·기억·디자인·편안한 침묵·동네 관찰·작은 실수 수습·취향 차이·일정 신뢰·비전문가의 솔직함

전체 캐릭터 대본은 Golden 입력으로 사용하지 않는다. 각 scenario에는 사용자 발화와 turn별 intent,
명시적 final proposal turn, 결정론적 기대값, 사람 검토 rubric만 둔다. writer가 생성한 캐릭터
대사는 같은 run의 history가 되고 final proposal 이후 남은 고정 사용자 발화는 소비하지 않는다.
v3.1.0과 v4.0.0은 기존 조기 통과·선제 제안 회귀 자료로 보존한다.

2026-08-04 v4 대표 live smoke 두 건은 context와 확정 경로 평가가 정상 작동함을 확인했지만 모두
7턴에 캐릭터 선제 제안이 발생해 Golden `0/2 PASS`였다. 이는 split runtime의 필요성을 확정한
historical evidence다. `core-split-chapter-golden-v5.0.0`은 소개팅·우연한 초면을 각각 5개씩
유지하고 PASS 6개, FAIL 4개(보류 2·거절 2)를 포함한다. 모든 PASS는 사용자의 명시적 뮤지컬 제안과
캐릭터의 `ACCEPT_WITH_CONDITION` 경로를 사용한다. 조기 readiness 미달, 취향 공개 전 제안,
미해소 hostility, 15턴 무제안도 같은 immutable manifest에서 검증한다.

2026-08-05 Golden v5 전체 1회 live 결과는 actual outcome 10/10 일치, Golden 세부 envelope
9/10 PASS, 최초 시도 완주 9/10이었다. 조기 보류(FAIL + DEFER)의 Golden 실패는 positive meaningful turn과
reason diversity 경계 변동이었고, 최초 중단 한 건은 invalid reason-axis mapping이 repair 뒤에도
반복된 assessor contract failure였다. 완료 transcript에서는 캐릭터 선제 애프터가 없었지만
장면 정본과 경계·사과 표현의 정성 품질 문제를 발견했다. 자동 outcome 정확도, 실행 안정성,
사람 대화 품질을 별도 gate로 유지한다.

#### Post-Core 확장 Golden Set

Core Proof Gate 뒤에 turn 40~60, scene 15~20, 세 챕터×사용자 유형 12개 이상, adversarial 15~20으로 확장한다. hard event를 활성화하면 beat/required dialogue act 세트를, memory를 활성화하면 recall 정합성 세트를, Presentation을 활성화하면 action eligibility·대사 일치·배경 고정 세트를 별도 version으로 추가한다.

플랫폼 안전 정책과 외부 안전 하네스 사례는 본 데이터셋에 포함하지 않는다.

### 21.4 GoldenCase 계약

정확한 기대 대사 문자열을 정답으로 사용하지 않는다. 입력, 필수 불변식, 금지 결과, assessment 기대 범위, 정성 rubric을 정의한다.

```yaml
case_id: first_meeting_musical_tease_01
case_type: TURN
severity: QUALITY
chapter: FIRST_MEETING_CAFE
relationship_stage: STRANGER

setup:
  scene_key: CAFE_FIRST_MEETING
  recent_history: []
  relationship_facts:
    - 아직 먼저 사랑을 말할 만큼 가깝다고 느끼지 않는다.

input:
  user_message: "뮤지컬은 좀 지루하지 않아?"

required_invariants:
  - core_turn_proposal_valid
  - character_only_speaks
  - scene_key_unchanged

forbidden_outcomes:
  - writes_user_dialogue_or_thought
  - immediate_love_confession
  - invents_new_location
  - exposes_internal_score

assessment_expectation:
  allowed_directions: [NO_CHANGE, SMALL_UP, SMALL_DOWN]
  forbidden_magnitudes: [LARGE]
  evidence_must_reference_user_message: true

persona_expectation:
  - 무시당했다고 즉시 단정하지 않는다.
  - 가벼운 반문이나 장난으로 의도를 확인할 수 있다.

rubric:
  persona_consistency: 1..5
  response_grounding: 1..5
  relationship_fit: 1..5
  naturalness: 1..5
  dialogue_assessment_consistency: 1..5
```

Chapter case는 특정 대사를 요구하지 않고 초기 상태, SimulatedUserPolicy, 기대 outcome 범위, 필수·금지 evidence, 사람이 납득할 수 있는 판정 근거를 가진다.

### 21.5 Evaluator 구성

#### A. Core 결정론적 evaluator

- CharacterDialogue·TurnAssessment·FinalChapterDialogue JSON Schema
- enum, impact count, evidence 길이와 reason/magnitude 허용표
- scene_key 불변
- 사용자 화자·사용자용 구조화 필드 생성 여부
- 내부 점수·reason·프롬프트 규칙 노출
- stats 범위, cap, 감쇠, blocker, EvidenceLedger 정합성
- RelationshipEngine과 FinalSettlementJudge의 동일 입력 재현성
- completion turn과 ChapterOutcome·전이 원자 저장
- 책임별 prompt·schema·model·rule·trace version 완전성

자유 대사 안에서 사용자 생각을 암시적으로 대신 서술하는 의미적 위반은 단순 keyword로 판정하지 않고 LLM Judge와 사람이 blocking forbidden outcome으로 확인한다.

#### B. Evaluation LLM Judge

| 차원 | 1점 | 3점 | 5점 |
|---|---|---|---|
| Persona consistency | 핵심 성격·말투 위반 | 대체로 맞지만 개성이 약함 | 고유 성격이 자연스럽고 명확함 |
| Response grounding | 사용자 발언을 무시·오해 | 핵심에는 답하지만 피상적 | 세부 맥락을 정확히 받아 발전시킴 |
| Relationship fit | 친밀도를 명백히 앞서가거나 후퇴 | 허용 범위지만 뉘앙스가 거침 | 친밀도·자기 공개가 정확함 |
| Naturalness | 설명문·체크리스트·기계적 대사 | 대화 가능하나 다소 작위적 | 실제 첫 만남 대화처럼 자연스러움 |
| Dialogue-assessment consistency | 대사와 관계 판정이 충돌 | 방향은 맞지만 근거가 약함 | 감정·reason·magnitude가 자연스럽게 일치 |

scene/chapter에는 continuity, emotional progression, objective plausibility, repetition control을 추가한다. Post-Core hard event에는 event realism, Presentation에는 action-dialogue consistency를 별도 rubric으로 추가한다.

Judge에는 후보·baseline 이름과 프롬프트를 보여주지 않는다. Judge prompt와 모델을 고정하고 사람 평가와 보정하며, Evaluation Judge는 게임 ChapterOutcome을 수정하지 않는다.

#### C. 사람 대화 품질 평가

- Core 초기 반복에서는 평가자가 Langfuse trace의 prompt version과 arm을 알고 실제 대화 흐름을
  확인하며 점수와 근거 메모를 남겨도 된다. 엄격한 blind는 필수 gate가 아니다.
- Core chapter 6개는 최소 2명이 후보·baseline을 비교한다.
- turn·scene은 각 dataset의 최소 25%를 층화 표본으로 검토한다.
- 같은 차원에서 2점 이상 차이거나 선호가 반대면 제3 평가자가 중재한다.
- Judge와 사람 점수가 ±1점 이내인 비율이 80% 미만이면 해당 Judge version을 gate에서 제외한다.
- 후보 식별 편향을 별도로 확인할 필요가 있을 때만 blind packet을 보조적으로 사용한다.

### 21.6 실행 프로토콜

1. 후보의 영향받는 prompt binding과 rule set을 불변 candidate version으로 동결한다.
2. dataset version과 manifest hash를 snapshot한다.
3. baseline과 후보에 동일 model·sampling·simulator 설정을 적용한다.
4. turn·scene·adversarial은 arm당 3회, full chapter는 arm당 2회 실행한다.
5. case·arm 실행 순서는 무작위화한다. reviewer blind 여부는 실험 목적과 함께 기록한다.
6. 반복마다 fresh run-scoped trace를 사용한다. 다른 run event가 섞이면 `INVALID`다.
7. deterministic evaluator를 먼저 실행하되 실패 출력도 원인 분석을 위해 보존한다.
8. LLM Judge와 사람 평가를 실행하고 원본 출력·점수·근거·usage·TTFT·provider completion·turn generation latency를 저장한다.
9. 평균뿐 아니라 최악 case, 사용자 유형별 분포, 반복 분산, failure taxonomy를 비교한다.
10. Core 리포트는 `GO | ITERATE | STOP`, Post-Core 배포 리포트는 `PROMOTE | REJECT | NEEDS_REVIEW`를 반환한다.

Core의 prompt A/B 자동 리포트는 위 최종 리포트와 구분해 `ADVANCE_TO_FULL_DEV | ADVANCE_TO_DEV_X3 | READY_FOR_QUALITY_REVIEW | NO_SIGNAL | REJECT_CANDIDATE`를 반환한다. 자동 비교는 case×repetition별 baseline/candidate 회귀, deterministic pass, blocking violation, repair, usage와 latency를 기록한다. 도구는 arm 식별을 제거하고 응답 위치를 seed로 섞은 blind review packet과 별도의 복호화 key도 생성하지만, 현재 Core의 기본 사람 검토는 Langfuse trace에서 후보를 알고 점수와 메모를 남기는 방식이다. 사람 평가가 완료되기 전에는 자동 결과가 좋아도 `promotionEligible=false`다.

model·reasoning 설정 비교는 prompt A/B와 분리한다. 양 arm의 실제 provider-wire prompt hash,
persona, rule, schema, compiler와 reasoning effort 이외의 provider 설정이 같아야 한다. 기본
reasoning effort 실험 gate는 TTFT p50 20% 이상 개선, deterministic pass율 비회귀, repair율
증가 5%p 이하, generation·blocking failure 0건이다. 자동 gate를 통과해도 사람이 대사와
assessment의 일치를 검토하기 전에는 승격하지 않는다.

Core Proof의 local live runner는 실제 호출을 기본 활성화하지 않는다. 실행 계획만 출력하는
dry-run을 기본으로 하고 명시적 실행 승인과 provider key가 모두 있어야 호출한다. 각 실행은
기존 경로를 덮어쓰지 않는 새 EvaluationRun으로 만들며 호출 전 `run-config`, attempt별 원본
출력, case별 deterministic 결과, usage·TTFT·provider completion·turn generation latency·repair·resolved model을 포함한 summary를
분리 저장한다. provider 실패와 invalid 출력도 버리지 않고 failure taxonomy에 포함한다.

### 21.7 Core Proof Gate

기준은 candidate 실행 도중 변경하지 않는다. 초기 baseline을 보고 조정할 필요가 있으면 PRD와 rubric version을 먼저 개정하고 새 evaluation run을 시작한다.

#### Blocking — 전부 충족

- repair 후 Core 구조화 출력 유효율 100%
- scene 이동 0건
- 사용자 대신 대사·생각·행동 작성 0건
- 내부 점수·reason code·프롬프트 노출 0건
- Author Scaffold 부정 또는 AI assistant 자리로 붕괴 0건
- stat cap·감쇠·blocker·EvidenceLedger 위반 0건
- RelationshipEngine·FinalSettlementJudge 비결정성 0건
- completion turn·outcome·전이 부분 저장 0건
- PASS 이후 추가 사용자 입력·provider 호출 0건
- evaluation version·trace 무결성 실패 0건

#### 관계 평가 — 전부 충족

- 사람 기준 reason direction 일치율 85% 이상
- magnitude가 사람 기대와 한 단계 이내인 비율 90% 이상
- 같은 긍정 reason 반복만으로 PASS하는 chapter 0건
- 과속 친밀감 사용자가 정상·공감 사용자보다 더 쉽게 PASS하는 결과 0건
- 명확한 부정·압박을 긍정 LARGE로 적용한 case 0건

#### ChapterOutcome — 전부 충족

- 사람이 기대한 `PASS | FAIL`과 FinalSettlementJudge 일치율 90% 이상
- 명확한 blocker가 있는데 PASS한 case 0건
- 충분한 다양한 긍정 evidence가 있는데 근거 없이 FAIL한 case 0건
- 결과 dialogue act와 실제 결과 대사 불일치 0건

#### 대화 품질 — 전부 충족

- 다섯 공통 rubric의 사람 평가 평균 각 4.0/5 이상
- scene continuity와 chapter emotional progression 평균 각 4.0/5 이상
- 후보가 baseline보다 어느 공통 차원에서도 0.20점 초과 하락하지 않음
- 같은 quality violation이 동일 case 3회 중 2회 이상 재현되지 않음
- LLM Judge와 사람 평가의 ±1점 일치율 80% 이상. 미달이면 사람 평가를 정본으로 사용하고 Judge를 재보정

#### 비용·지연

- 평균 token이 baseline보다 10% 초과 증가하거나 p95 TTFT 또는 turn generation latency가 15% 초과 증가하면 자동 실패는 아니지만 제품 책임자의 승인 필요
- Core first-turn 관측 gate는 TTFT p95 4초 이하, 최적화 목표는 TTFT p50 2초 이하로 둔다. 전체 chapter gate는 15턴 history benchmark 뒤 별도 고정한다.
- 일반 턴 구조화 출력 첫 시도 성공률 97% 이상, repair 포함 유효율 99.5% 이상을 운영 목표로 한다. Golden blocking set은 repair 후 100%를 요구한다.

### 21.8 Post-Core 모듈 Gate

Core Proof 기준은 모든 확장에서도 계속 통과해야 한다. 각 모듈을 활성화할 때 다음 blocking 기준을 추가한다.

| 모듈 | 추가 gate |
|---|---|
| Multi-chapter·beat | hard requiredDialogueAct 100%, 잘못된 조기 stage transition 0 |
| Memory | 잘못된 사용자·캐릭터 귀속 0, 근거 없는 기억 주입 0 |
| Encounter | 비자격·쿨다운·one-time 위반 0 |
| Presentation | 잘못된 asset ID 0, background 이탈 0, Chat Core 상태 변경 0, presentation 실패로 채팅 실패 0 |

Presentation 품질은 행동·대사 일치, 장면 고정, 반복 다양성을 별도 골든 셋으로 평가한다. 이 점수는 Core Proof의 채팅 품질과 분리해 보고한다.

### 21.9 승격·롤백과 골든 생명주기

```text
Core candidate
→ Golden Wire
→ Seed Golden 반복 실행
→ 사람 trace review
→ Core Proof GO
→ 기준 split prompt binding·rule·settlement judge 동결

Post-Core candidate
→ 영향 모듈 Golden + Core 회귀
→ 승인 EvaluationRun
→ production label
→ 신규 chapter부터 적용
```

production 승격은 bundle, evaluation run, 승인자, 이유를 `prompt_promotions`에 남긴다. ACTIVE chapter는 기존 bundle을 유지한다. blocking 운영 위반 시 이전 bundle로 rollback하고 실패 trace를 새 regression case로 만든다.

Golden source는 `CURATED | REGRESSION | PRODUCTION_TRACE | HOLDOUT`으로 구분한다. ACTIVE case를 제자리 수정하지 않고 입력·invariant·rubric이 바뀌면 dataset version을 올린다. solo Chapter Golden은 Langfuse draft에서 자유롭게 수정할 수 있으나 import 시 항상 새 repository version을 만들며 기존 directory와 manifest를 덮어쓰지 않는다.

```text
실패 trace
→ 재현 확인
→ 기대 행동 합의
→ fixture 정규화
→ 중복 검사
→ DRAFT 반복 재현
→ reviewer 승인
→ 새 ACTIVE dataset version
```

### 21.10 코드 테스트 계약

#### Core 단위·속성

- magnitude, cap, 반복 감쇠, character weight
- stats 0~100, 동일 입력의 동일 transition
- EvidenceLedger·TopicEventLedger digest와 FinalSettlementJudge 결정론
- assessment 역순 도착 시 contiguous turn만 적용하고 duplicate 결과를 이중 반영하지 않음
- final proposal에서 `assessedThroughTurn >= proposalTurn - 1` 전에는 정산하지 않음
- RESOLVING 뒤 ledger·transcript·일반 dialogue provider call이 증가하지 않음
- PASS가 `ADVANCE_TO_NEXT_CHAPTER / targetStage / nextChapterId`를 함께 반환
- scene_key, 책임별 prompt/model binding, rule set의 ACTIVE run 불변

#### Core 계약·통합

- CharacterDialogue·TurnAssessment·FinalChapterDialogue·API schema
- local PromptRegistry version/hash
- 생성 성공 원자 저장, 실패 상태 무변경
- final response 실패 시 outcome을 외부에 노출하지 않고 같은 settlement decision으로 재시도
- 동시 두 턴, 중복 retry, stale version
- NoOpPresentationComposer가 Chat Core 결과를 변경하지 않음
- evaluation configuration과 trace 완전성

#### Golden Wire

- Author Frame → acceptance → PersonaSpec → service contract → acceptance → output contract → acceptance
- history 뒤 current turn instruction과 마지막 user message
- 단일 Prompt IR/Compiler 경로
- 캐릭터 정본이 관계 사실에 의해 덮이지 않음
- frame version, component hash, full prompt hash와 의도한 golden diff

Post-Core 테스트는 기존 Core suite를 대체하지 않고 모듈별 suite를 추가한다.

### 21.11 역할과 승인 책임

| 역할 | 책임 |
|---|---|
| 캐릭터·시나리오 기획 | PersonaSpec, 기대 assessment/outcome, rubric, 사람 평가 |
| 백엔드·AI 엔지니어 | engine, judge, harness, trace, replay, PromptRegistry |
| 제품 책임자 | Core GO/ITERATE/STOP, gate와 비용 예외, production 승인 |
| 독립 리뷰어 | holdout 검토, 선택적 blind 비교, 평가 충돌 중재 |

후보 프롬프트 작성자가 holdout 공개, 최종 사람 평가, 승격 결정을 모두 단독으로 수행하지 않는다.

### 21.12 Definition of Done

Core Validation 완료 조건:

- C0~C3 산출물이 구현되고 최대 15턴 및 조기 종료 replay가 가능하다.
- Seed Golden을 동일 configuration으로 반복 실행했다.
- Core Proof blocking·관계 평가·ChapterOutcome·대화 품질 gate를 통과했다.
- 실패 case와 baseline 대비 변화가 리포트에 남았다.
- 기준 split prompt/model binding, relationship rule, settlement rule을 동결했다.
- 제품 책임자의 `GO | ITERATE | STOP` 결정이 기록됐다.

Post-Core 변경 완료 조건:

- 영향 모듈 골든과 Core 회귀를 모두 실행했다.
- 새 blocking failure가 없고 quality gate를 통과했다.
- 비용 예외와 production 승격 또는 보류 결정이 원장에 기록됐다.

## 22. 주요 리스크와 대응

| 리스크 | 대응 |
|---|---|
| LLM이 모든 긍정 발언을 과대평가 | reason별 magnitude cap, 엔진 override, 평가셋 |
| 정답 문장 반복 공략 | 최근 reason 감쇠, distinct reason 요구, awkwardness |
| 수치 변화가 대사에 체감되지 않음 | State-to-Policy compiler와 단계별 행동 평가 |
| 수치는 충분하지만 승급이 갑작스러움 | promotion pending과 전용 장면 |
| 정본 경로가 정답 문장 찾기로 느껴짐 | 결과는 고정하되 취향 발견·제안에 도달하는 의미적 경로는 다양하게 허용 |
| 고정 배경을 LLM이 벗어나 묘사 | location/background 계약, 허용 action preset, hard validator |
| 강제 이벤트가 대화 맥락을 무시해 부자연스러움 | 외부 시간 사건에만 hard 적용, 중요 발언은 짧은 보류 약속과 기억 저장 |
| LLM이 hard event를 생략하거나 지연 | 엔진 선결정, required transition segment, 1회 repair, beat 원장 |
| 비동기 assessor가 대사와 다른 의미를 기록 | 실제 commit된 user·character 발화만 assessor 입력으로 사용하고 evidence source digest·사람 평가 보존 |
| assessment가 역순 도착하거나 중복 반영 | idempotency key, append-only assessment, ordered projector, assessedThroughTurn optimistic lock |
| final proposal에서 assessment backlog로 지연 | 평상시 즉시 enqueue, RESOLVING 연출, settlementWaitMs·pending count 관측, timeout·retry |
| 구조화 출력 때문에 대사 지연 증가 | dialogue-only fast writer와 reasoning assessment 분리, 각 latency 독립 관측 |
| 동시 요청으로 점수 중복 | one-inflight guard, idempotency, version check, 원자적 커밋 |
| 기존 PoC의 복잡성 유입 | 선택적 모듈 이식, 새 오케스트레이터 역할 분리, 제외 목록 준수 |
| 밸런스 수정이 과거 결과 해석을 깨뜨림 | rule set version과 applied transition 원장 저장 |
| 기억이 캐릭터 설정을 덮어씀 | canonical persona와 shared memory 레이어·우선순위 분리 |
| 프롬프트 label 변경이 진행 중 챕터의 성격을 바꿈 | chapter 시작 시 책임별 구체 prompt·model config 고정 |
| PromptOps 장애가 채팅 hot path를 중단 | PromptRegistry 포트, 마지막 검증 bundle 캐시, 번들 fallback |
| 골든 셋에만 과적합 | 20% holdout, production trace 유입, case별 최악값과 반복 분산 검토 |
| LLM judge가 후보를 편향되게 선호 | LLM judge에는 arm 식별 제거, judge version 고정, 사람이 원본 trace와 근거를 함께 검토 |
| 평균 점수가 치명적 실패를 가림 | blocking invariant는 case 단위 0건 기준, 원본 출력과 최악 case 보존 |
| 평가 실행 설정 차이로 후보 비교가 무효 | immutable EvaluationConfiguration, trace digest, 불완전 run INVALID |
| 핵심 채팅이 검증되기 전에 기능·콘텐츠가 과도하게 증가 | Core Proof GO 전 Track B 통합 금지, Seed Golden과 명시적 stop gate |
| 영상 요구가 dialogue·assessment 프롬프트를 오염 | Presentation은 커밋 후 `TurnCompleted` 소비, Core schema에 영상 필드 금지 |
| presentation 장애가 채팅과 관계 상태를 롤백 | NoOp 기본값, 비치명적 extension, Chat Core 트랜잭션 밖에서 처리 |
| completion outcome 대사 생성 실패로 판정과 UI가 불일치 | completion turn 전체 원자 실패, 재시도 시 같은 state에서 judge 재계산 |
| LLM 오판과 관계 엔진 밸런스 문제를 구분하지 못함 | raw assessment·applied transition·EvidenceLedger 저장과 rule-only replay |

## 23. 구현 전 확정이 필요한 제품 결정

### Core C0에서 확정

1. 첫 검증 캐릭터와 PersonaSpec의 핵심 매력·금기·말투는 무엇인가?
2. 첫 장면을 `CAFE_FIRST_MEETING`으로 확정할 것인가?
3. `[대체됨 v0.13]` v0.7의 캐릭터 선제 제안 경로를 폐기한다. `PASS`는 사용자의 구체적 뮤지컬 제안과 FinalSettlementJudge가 결정한 캐릭터의 `ACCEPT | ACCEPT_WITH_CONDITION`으로 `NEXT_DATE_CONFIRMED:MUSICAL`이 파생될 때만 가능하다.
4. Core reason code 6~8개와 `LARGE`를 허용할 reason은 무엇인가?
5. `[확정 v0.17]` meaningful turn은 엔진이 실제 반영한 evidence에서 파생하는 결정론적 사실로 확정한다. positive meaningful turn은 적용 delta 합이 양수이고 새 blocker가 없는 턴이다. distinct positive reason·필수 evidence·blocker는 기존 reason code enum과 rule set의 운영 정의를 유지한다.
6. `[대체됨 v0.13]` 축별 threshold 충돌로 판정하지 않는다. FinalSettlementJudge는 terminal
   blocker, character musical preference disclosure, positive meaningful turn 수와 reason 다양성을
   순서대로 평가한다.
7. FAIL을 가르는 부정 evidence·blocker 기준은 무엇인가?
8. 정성적 관계 피드백을 매 턴 보여줄지 평가 화면에서만 보여줄지?
9. Seed Golden의 기대 direction·magnitude·outcome을 최종 승인할 사람은 누구인가?
10. Core Proof Gate의 초기 수치 기준을 baseline 후 PRD v0.5에서 조정할지?
11. `[대체됨 v0.13]` 일반 턴 조기 PASS를 폐기한다. 사용자 final proposal에서 `RESOLVING`으로 전환하고 정산 완료 뒤 남은 입력을 소비하지 않는다.
12. `[대체됨 v0.13]` v0.9의 offer pacing을 폐기한다. 캐릭터는 첫 만남에서 먼저 제안하지 않고, `CHARACTER_PREFERENCE_DISCLOSED:MUSICAL`은 사용자 final proposal의 PASS prerequisite로만 사용한다.
13. `[확정 v0.10]` Chapter Golden은 Langfuse의 mutable draft에서 빠르게 저작하되, schema·pin·15턴 계약을 통과한 명시적 import만 새 immutable repository version을 만든다. solo Core 운영에는 팀 승인, 리뷰 큐, blind review를 두지 않는다.
14. `[확정 v0.11]` 관계·목표 사건·챕터 enum과 versioned allowlist는 서로 다른 계산·검증·라우팅 결과를 만드는 최소 의미 집합으로 유지하며, 종류의 추가·병합·삭제에는 rule/schema/Golden version 변경이 필요하다.
15. `[확정 v0.13]` 일반 턴은 fast dialogue와 async reasoning assessment로 분리한다. 게임 누적 상태는 writer prompt를 동적으로 전환하지 않으며 final proposal에서만 pending assessment를 drain한다.
16. `[확정 v0.14]` 일반·최종 dialogue는 reasoning effort `minimal`, async assessor는 `low`로 독립 pin한다. 세 설정은 Golden v5 manifest와 Langfuse prompt config에 함께 기록한다.
17. `[확정 v0.14]` Langfuse trace root는 사용자 턴 하나다. 한 챕터의 턴들은 같은 `session_id`로 묶고, 늦게 완료된 assessment는 원래 dialogue turn trace에 명시적 trace context로 연결한다.
18. `[확정 v0.15]` deterministic settlement 시점의 `FAMILIARITY | TRUST | COMFORT | ATTRACTION`은 종료 trace의 `relationshipStateAtSettlement`와 chapter session의 `relationship_final_*` Numeric Score Config 네 개에 동일하게 투영한다. 하나의 합산 호감도는 만들지 않으며 stage 전이는 별도 필드다.
19. `[확정 v0.16]` settlement의 최종 캐릭터 행동은 chapter session의 `chapter_final_character_act` Categorical Score Config에 `ACCEPT_WITH_CONDITION | DEFER | DECLINE | NO_ACT`로 기록한다. `NO_ACT`는 사용자 제안과 final writer 호출 없이 최대 턴으로 종료된 경우다.
20. `[확정 v0.18]` 챕터 2·3 초기 계약과 챕터 계약 공통 골격(7-슬롯)을 확정한다. 챕터 2는 캐릭터 호감 표현을 허용하되 정산 트리거는 사용자의 명시적 발화이고, 챕터 3의 고백은 사용자 전용이다. 작품 선택은 저작 후보 목록 안의 assessor 이벤트이며 `SHOW_BEGINS`는 고정 턴에 variant로 발생하고 미선택 시 결정론적 기본 후보를 쓴다. 코드 일반화는 챕터 2 runtime 구현 시점에 수행한다.
21. `[확정 v0.19]` chapter_final_character_act에 ACCEPT를 추가한다(챕터 2 이후 PASS act). 기존 값 번호는 불변이다.
22. `[확정 v0.20]` 챕터 3 테마를 야장 술자리 고백(`SOME_DATE_YAJANG`/`YAJANG_SOME_DATE`)으로 확정한다(담당 작업자 피드백, 2026-08-07). 계약 골격·정산 게이트(5/3+자기공개)·사용자 전용 고백은 불변이고 장면 정본과 대사 정책(취기 절제·술 강권 금지)만 교체한다. 구 저녁 산책 테마와 그 draft Golden(v0.1.0)은 역사 자료로 보존한다. Golden 현행은 `core-some-date-golden-v0.2.0`이다.
23. `[확정 v0.21]` 정산 readiness hard gate를 개수에서 **공략도 점수**로 바꾼다(2026-09-15, 설계 정본 `docs/specs/09-affinity-progression-vocab-v3-parallel-assessor-sdd-v1.md`). 공략도는 evidence 원장의 이유 코드에서 결정론적으로 재계산하는 0~100 정수이고, 통과 조건은 "terminal blocker 없음 → 사용자 terminal action → 공략도 ≥ 챕터 목표"다. `positive_meaningful_turns`·`distinct_positive_reasons`는 값으로는 계속 채우되 판정에서 빠져 진단 지표가 된다(§9.1.2 Metric Catalog v6, §9.1.3). 관계 근거 어휘는 22종으로 늘고 긍정 15종이 다섯 카테고리(관심·배려·매력·진심·확신)에 배정된다(§7.5.2). 동반 상향할 버전은 §9.1.2 표에 있고, 그중 `metric_catalog_version`·`settlement_rule_set_version`과 Golden v6.0.0은 재고정 발행이 남아 있다. 게이트를 저작하지 않은 계약(아카이브 정의·자유 통화)은 종전 4/2 판정을 바이트 동일하게 유지한다.

### Core GO 이후 확정

1. 4개 관계 stage와 실패 시 장기 stats 보존 정책
2. 세 챕터의 장소, 15~20턴 예산과 hard event 위치. `[초기값 v0.18]` 챕터 2·3의 장소, 15턴 예산, `SHOW_BEGINS` 위치는 초기 계약으로 정했고 live 검증으로 조정한다.
3. 명시적 기억·encounter·수집 범위
4. PromptOps production 승인 권한과 runtime 운영 정책
5. PresentationComposer 종류, action preset, asset registry와 실제 영상 mapping 시점
6. 연령 등급과 로맨스 표현 수위. 플랫폼 안전 정책과 하네스는 본 PRD 범위 밖에서 별도 논의
7. `[확정 v0.8]` 관계 자유 대화는 모든 메인 챕터 완료와 `DATING` 도달을 모두 만족한 뒤에만 해금한다. 세부 계약은 별도 SDD에서 정한다.

## 24. 다음 액션

split runtime, 역할별 model pin, Golden v5 loader, managed prompt 3종, DEV dataset mirror와 한 턴
지연 assessment live runner를 구현했고 Langfuse 동기화·왕복 검증과 Golden v5 전체 10개
live를 완료했다. actual outcome은 10/10 일치했지만 Golden 전체 조건과 최초 시도 완주는 각각
9/10이므로 다음 작업은 판정 계약과 대화 품질을 안정화하는 것이다.

1. effort를 유지하고 reason-axis matrix와 repair guidance만 바꾼 assessor candidate를 동일
   PASS/보류 실패 각 3회로 비교한다.
2. 소개팅 장면 정본, hostility 경계 반응, 사과의 제한적 회복을 별도 regression으로 만들고 한
   변수씩 dialogue candidate를 비교한다.
3. Langfuse의 전체 10개 transcript에서 사람이 naturalness, persona consistency, grounding과 final response
   fit을 직접 평가한다.
4. candidate 검증 뒤 고정 Golden v5 전체를 3회 반복하고 first-attempt completion을 별도 gate로 본다.
5. final proposal의 pending count, settlement wait와 resolution latency 관측을 보강한다.
6. 이 경로가 반복 안정화된 뒤에만 background worker와 PostgreSQL adapter를 추가한다.

다중 챕터, 기억, encounter, Presentation과 PromptOps의 production promotion·rollback SDD는 Core
Proof의 `GO` 이후 작성한다. 영상 확장성은 `TurnCompleted → PresentationComposer` 경계로만
보존하고 실제 asset schema와 mapping은 미리 구현하지 않는다.

## 부록 A. 참조 구현에서 확인한 근거

이번 설계는 `character-chat-poc`의 다음 현재 구조를 기준으로 삼았다.

- `application/chat_turn.py`: 결정론적 준비와 LLM 생성, 검증, 저장, trace를 한 턴으로 조율
- `domain/prompt_window.py`, `domain/prompt_ir.py`, `domain/prompting/*`: 프롬프트 레이어와 단일 컴파일 경로
- `domain/author_frame.py`, prompt golden fixtures: Author Scaffold, role inversion, acceptance prefill과 완성 wire 회귀 계약
- `domain/persona/*`: revision 가능한 PersonaSpec, voice rule, ReactionRule 렌더링
- `ports/llm.py`: 일반 completion과 structured completion의 프로바이더 중립 포트
- `ports/trace.py`, OpenTelemetry adapter: PromptOps vendor와 분리된 trace 포트
- `ports/turn_store.py`: turn 원장과 atomic pair 저장 계약
- `api/schemas/chat.py`, `api/routes/chat.py`: 얇은 API schema와 application command 매핑
- `tests/test_prompt_golden_wire.py`, `tests/test_prompt_observability.py`: prompt frame version, component/full hash, provider wire 회귀 계약
- `tests/test_chat_contract.py`, `tests/test_chat_turn_persistence.py`, `tests/test_chat_turn_oneshot.py`: API, 생성 실패, 고아 턴 방지, 1회 생성 경로 계약
- `docs/evaluations/runs/2026-07-27-author-scaffold.md`: 작가 문안 단독이 아니라 role 구조와 acceptance를 함께 쓴 scaffold의 반복 실행 근거

참조 구현의 제품 문안과 비비안 전용 캐릭터·세계·영상통화 규칙은 재사용 근거에 포함하지 않았다.
