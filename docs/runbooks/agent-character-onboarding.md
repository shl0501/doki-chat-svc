# 에이전트 주도 캐릭터 온보딩 런북

이 문서는 Codex나 Claude Code 같은 코딩 에이전트가 신규 캐릭터 한 명을 반복 가능하고 안전하게
투입할 때 따르는 절차를 규정한다. 운영 데이터베이스가 이미 떠 있는 상태를 전제로 하며, 캐릭터를
추가하기 위해 매번 새로운 데이터 마이그레이션을 작성하지 않는다.

이 런북의 범위는 chat-svc(relationship-quest-chat)의 콘텐츠 저작과 발행, 그리고 api-svc
Admin API를 통한 원장 등록과 활성화까지다. 페르소나 문장 자체를 어떻게 쓰는지는
[R5 저작 템플릿 README](../character-authoring/r5-templates/README.md)와 저작 방법론 문서가 소유한다.

이 절차를 처음 적용한 PDF 정본 5인의 변경 범위, 프로젝트별 커밋과 일회용 리허설 결과는
[PDF 정본 5인 캐릭터 전환 기록](../deployment/pdf-five-character-rollout-20260828.md)에 정리되어 있다.

## 서비스 경계

두 서비스는 로컬 숫자 키를 공유하지 않는다. 서비스 경계를 넘는 캐릭터·챕터
정체성은 UUID뿐이다.

| 소유자 | 식별자 | 성격 |
|---|---|---|
| api-svc (`backend2.character`) | 숫자 캐릭터 ID | 환경마다 값이 달라지는 로컬 기본키다. 프로필, voice, 미디어, 팔로우, 대화 이력이 이 ID에 붙는다. api-svc가 캐릭터·챕터 카탈로그의 **authoritative ledger**다. |
| 두 서비스가 공유 | `characterUid`, `chapterUid` | 환경과 표시 이름을 넘어 안정적인 UUID 정체성이다. |
| chat-svc | UID-keyed release projection | api-svc 원장의 UID를 키로 컴파일한 immutable Character Aggregate, Chapter Aggregate, Generation Profile Aggregate와 release membership/head를 대화 런타임에 투영한다. |
| api-svc(원장) → chat-svc(투영) | 챕터 UID와 순서 | api-svc가 canonical ledger를 소유하고, chat-svc는 그 UID를 변경하거나 별도 카탈로그 원장으로 재해석하지 않는다. |

숫자 ID는 chat-svc의 콘텐츠 JSON이나 콘텐츠 데이터베이스 행에 들어가지 않는다.
api-svc는 검증된 UUID를 그대로 전달하며 chat-svc는 slug, 숫자 ID, 레거시 handle을
정체성으로 해석하지 않는다. `characterSlug`와 `chapterSlug`는 nullable 표시 메타데이터다.
생략·중복·변경은 정렬, 검색, 프롬프트, 게이트, 세션, 캐시에 영향을 주지 않는다.
chat-svc HTTP path, query, body에는 canonical lowercase-hyphenated UUID 문자열만 전달한다.
대문자·하이픈 없는 값·중괄호 표기·비문자열은 `422`이며 UUID 객체로 검증된 뒤에만 application으로 넘어간다.
`X-User-Id`는 api-svc가 앱 token/JWT를 검증한 뒤 전달하는 member ID이고 토큰 자체가 아니다.

따라서 platform admin에서 `characterUid` 1개와 1~3번 `CHAPTER`, 4번
`FREE_CHAT`의 `chapterUid` 4개를 먼저 발급하고, chat-svc의 모든 binding을 그 UID로
발행한 뒤 catalog를 원장에 동기화한다. UID-to-slug 매핑표나 fallback 경로는 두지 않는다.

## 안전한 투입 순서

신규 캐릭터 한 명을 투입할 때는 다음 순서를 지킨다. 각 단계는 앞 단계가 통과해야 시작한다.

1. api-svc에 **비활성 초안 행**을 만든다. `POST /api/v1/admin/characters`의 `isActive` 기본값은
   `false`이므로, 이 필드를 생략하면 비활성 행이 만들어지고 숫자 ID, `characterUid`,
   그리고 1~4번 `chapterSlots`가 반환된다. 1~3번은 `CHAPTER`, 4번은 `FREE_CHAT`이다. 이 행은 공개 API에
   노출되지 않는다. 구현상 `POST`에 `isActive=true`를 실을 수도 있고 그 경우에도 `PATCH`와 동일한
   chat-svc 검증을 통과해야 하지만, 운영 절차로는 콘텐츠 발행 전에 활성 행을 만들지 않도록 생성 요청에
   `isActive=true`를 넣지 않는다.
2. 발급된 UID 다섯 개를 `character-quest-v4`의 `characterUid`와 순서대로 네 개의
   `chapters[].chapterUid` binding에 복사한다. Git 저장소에서 최소 메인 팩 11개 파일을
   저작하고 `pack-validate`로 검증한다. 분할 프롬프트 번들과 FREE_CHAT을 포함하면 파일 수는
   늘어난다. 이 단계는 데이터베이스에 전혀 쓰지 않는다.
3. 평가 환경의 파일 overlay로 세 챕터 라이브 생성 게이트를 수행한다. 캐릭터별 Langfuse session에서
   1장→2장→3장을 carryover로 실행하고 실제 대사의 길이·말높임·설정 누출·금지된 선제 제안을 확인한다.
4. publisher/compiler가 저작 입력을 immutable Aggregate version으로 컴파일하고 release membership을 만든 뒤 `content_release_head`를 전진시킨다. `publish` 뒤 `verify`한다.
5. 숫자 ID로 voice와 미디어를 붙인다. 이 작업은 api-svc 안에서만 일어난다.
6. `POST /api/v1/admin/characters/{id}/chapters/sync`로 catalog의 1~4번 binding을 원장과
   동기화한 뒤 `PATCH /api/v1/admin/characters/{id}`로 `isActive=true`를 보낸다. 활성화는
   chat-svc release projection과 네 개 원장 행이 모두 일치할 때만 성공한다. 앱은
   `GET /api/v1/characters/{characterId}/chapters`로 `FREE_CHAT`을 포함한 전체 원장을 읽는다.
7. 공개 가시성을 확인한다. 공개 프로필 조회, chat-svc 카탈로그 조회, 실제 대화 세션 한 건을 모두 통과해야
   투입이 끝난 것으로 본다.

콘텐츠를 재발행한 뒤에는 `POST /api/v1/admin/characters/{characterId}/chapters/sync`를 한 번 호출해
api-svc의 챕터 원장을 현재 검증된 projection에 맞춘다. 이 호출은 이미 발급된 UID와 순서를
검증한 뒤 content 사본 필드를 한 트랜잭션에 저장하며, 응답의 `synced`로 전체 행 수를
확인한다. 원장에 없는 UID를 생성하거나 행을 삭제하지 않는다. 온보딩 7단계 자체는
늘지 않는다.

활성화 요청은 chat-svc에 UID가 발행되지 않았으면 422를 반환하고,
편성에 1~3번 `CHAPTER`나 4번 이상의 `DATING/FREE_CHAT`이 없거나, `entryStage`가
`number` 기대값(1=STRANGER, 2=ACQUAINTANCE, 3=FLIRTING, 4+=DATING)과 일치하지 않아도 422를 반환한다.
카탈로그 검증 자체가 불가능하면 503을 반환한다. 모든 경우에
예외가 커밋 이전에 발생하므로 변경이 저장되지 않으며, 행은 기존 상태 그대로 남는다. 따라서 사용자에게
절반만 완성된 캐릭터가 노출되지 않는다.

이미 활성화된 행에서 `characterUid`를 지우거나 다른 값으로 바꾸는 요청도 같은 검증을 거친다.
slug는 nullable 메타데이터이므로 활성 여부를 결정하지 않는다.

재시도할 때는 `POST`를 다시 보내지 않는다. `GET /api/v1/admin/characters`로 같은 handle을 가진 기존 행을
찾은 뒤 그 행에 `PATCH`를 보낸다. `POST`를 반복하면 UID 유일 제약에 걸리거나 고아 행이 남는다.

## Git-우선 발행 절차

신규 캐릭터의 저작·발행 정본 경로는 chat admin API의 Draft 반입→검증→승인→발행 절차다.
전체 순서의 정본은 backoffice의 `docs/runbooks/character-onboarding.md`다. 저작을 시작하기 전에
platform admin에서 `characterUid` 1개와 `chapterUid` 4개를 발급받고, 그 값을
`character-quest-v4` 퀘스트의 `characterUid`와 네 `chapters[].chapterUid`에 순서대로 기입해야 한다.
앞의 세 항목은 `CHAPTER`, 네 번째는 `DATING/FREE_CHAT`이며 모두 api-svc
`character_chapter` 원장에 1급 행으로 저장된다. 추가 FREE_CHAT은 5번부터 연속된 번호로 발급한다.

git `data/` 커밋과 CLI 발행은 기존 다섯 캐릭터의 이력 보존용으로 동결한다. 활성 다섯
캐릭터를 UID가 포함된 v4 퀘스트로 재발급한 작업이 이 경로의 마지막 발행이다. 아래 명령은
동결된 Git-우선 경로의 이력과 검증 원칙을 설명하기 위해서만 남겨 두며, 신규 캐릭터나 기존
캐릭터의 후속 콘텐츠를 발행하는 데 사용하지 않는다.

다섯 캐릭터를 기준으로 한 동결 당시의 명령 순서는 다음과 같다. `pack-validate` 다섯 건이 모두
통과한 뒤에만 `publish`를 실행하고, `publish` 직후에 반드시 `verify`를 실행했다.

```bash
uv run relationship-quest-content pack-validate --data-dir data --quest lee-seoyeon-quest-v1
uv run relationship-quest-content pack-validate --data-dir data --quest lee-haeun-quest-v1
uv run relationship-quest-content pack-validate --data-dir data --quest han-somin-quest-v1
uv run relationship-quest-content pack-validate --data-dir data --quest park-sera-quest-v1
uv run relationship-quest-content pack-validate --data-dir data --quest seo-jian-quest-v1
uv run relationship-quest-content publish --data-dir data
uv run relationship-quest-content verify --data-dir data
```

`pack-validate`는 데이터베이스에 쓰지 않는 첫 번째 결정적 게이트다. 후보 팩의
character/chapter UID를 현재 ACTIVE quest들과 비교해 전역 UID 충돌과 참조 오류를 잡아낸다.

`publish`는 저작 입력을 immutable Character/Chapter/Generation Profile Aggregate version으로
컴파일하고 release membership을 기록한 뒤 `content_release_head`를 전진시킨다. 같은 입력으로 다시
실행하면 동일한 version/release를 재사용한다. `verify`는 발행된 Aggregate와 소스가 어긋나지 않았음을
`"driftCount": 0`으로 보고한다. 새 run은 현재 head를 `runtime.run_content_snapshots`에 캡처하고,
기존 run은 저장된 snapshot으로 재개한다.

Admin control plane의 Draft, 검증, 승인, 발행 절차가 신규 콘텐츠의 유일한 발행 경로다. 아티팩트
반입 경로, `content` 스키마 데이터베이스 권한, release head 선행 조건 중 하나라도 준비되지 않은
환경에서는 신규 발행을 중단하고 환경을 먼저 준비한다. 준비되지 않은 admin 환경을 이유로 동결된
CLI 발행 경로로 우회하면 안 된다.

## Evidence-only 챕터 규칙

PDF 정본에서 파생된 다섯 캐릭터의 챕터는 공유 활동 자산을 참조하지 않는 evidence-only 챕터다. 장면 산문에는
클럽이나 도서관 같은 구체적인 활동이 등장하지만, 그 활동은 런타임 계약의 대상이 아니다. 따라서 다음 네 필드는
모두 `null`을 유지한다.

- `scene.activityRevision`은 `null`이며, 장면 자산은 활동 revision을 pin하지 않는다.
- `runtime.terminalAction.activityRevision`은 `null`이며, 터미널 판정이 특정 활동에 묶이지 않는다.
- `runtime.gate.prerequisiteActivityRevision`은 `null`이며, 선행 활동을 요구하지 않는다.
- `runtime.gate.prerequisiteKind`는 `null`이며, topic 선행조건도 걸지 않는다.

이때 라우터 pin을 활동 템플릿에서 그대로 복사하면 안 된다. 활동 템플릿은 `activity-invitation-router-v2`를
쓰지만, 이 값은 활동 revision이 존재하는 정의에만 유효하다. `activityRevision`이 `null`인 상태에서
런타임이 실제로 고르는 라우터는 활동이 없는 쪽이므로, `USER_PROPOSE_ACTIVITY` 터미널을 가진 evidence-only
챕터는 다음 pin을 써야 한다.

```text
runtime.terminalAction.routerVersion = "first-meeting-final-proposal-router-v1"
```

이 값이 어긋나면 스키마 검증은 통과하지만 첫 메시지부터 라우터 버전 불일치로 실패한다. 저작 후 반드시
`pack-validate`와 런타임 테스트를 함께 돌려서 확인한다.

## 정산 정책은 바뀌지 않는다

챕터 통과 판정은 다음 세 조건에만 의존한다.

1. 터미널 blocker가 하나도 발생하지 않아야 한다.
2. 긍정적이고 유의미한 이벤트가 4건 이상 쌓여야 한다.
3. 그 긍정 이벤트의 reason code가 서로 다른 종류로 2가지 이상이어야 한다.

사용자가 특정 활동을 제안하는지 여부는 통과 조건이 아니다. 활동 제안을 요구하는 게이트를 새로 넣지 않으며,
선행조건이 `null`인 챕터에서는 선행조건 검사가 공허하게 충족된다. 신규 캐릭터를 저작할 때
`minPositiveMeaningful`은 4, `minDistinctReasons`는 2, `requiredReasonCode`는 `null`을 유지한다.

## 현행 팩 형태와 저작 소유권

현행 퀘스트는 `character-quest-v4`다. 앞의 세 항목은 `CHAPTER`이며
`STRANGER → ACQUAINTANCE → FLIRTING` 진입 단계를 갖는다. 활성 캐릭터는 이후에 1개 이상의
`FREE_CHAT`을 가져야 하며, 각 항목은 `DATING` 진입 단계, `turnLimit: null`, gate·정산 writer가
없는 dialogue-only 계약이어야 한다. 추가 FREE_CHAT은 5번부터 중간 누락 없이 연속해야
하며, 모든 FREE_CHAT은 platform 원장의 1급 행이다. 동기화 응답의 `synced`는 진행
챕터와 FREE_CHAT을 합한 전체 원장 행 수이므로, 현재 카탈로그의 성공 값은 `synced: 4`다.

프롬프트 소유권은 다음처럼 한 곳에만 둔다.

| 자산 | 소유하는 정보 |
|---|---|
| persona | 변하지 않는 정본, 핵심 긴장, 욕구·두려움, 감정 loop, 개인어 |
| relationship profile | 챕터 진입 상태, 청자 대우법, 공개 순서·상한, initiative |
| chapter asset | 현재 장소와 관찰 가능한 장면 사실·경계 |
| split prompt bundle | 응답 예산, 장면별 금지·중단 규칙, reason-code 분류 |
| shared frame | 모든 캐릭터가 공유하는 실행 순서와 wire 형식 |

메인 팩 최소 11개에 FREE_CHAT을 더할 때는 definition 1개, DATING profile 1개,
dialogue-only bundle 1개, 배경 수만큼의 place-only chapter asset, quest binding 1개가 추가된다.

## 라이브 생성 승격 게이트

`pack-validate`는 구조와 참조를 검증하지만 확률적으로 생성되는 대사의 길이·말높임·주도권은 증명하지 않는다.
따라서 운영 발행 전에 평가 환경에서 [생성 계약 카드](../character-authoring/r5-templates/generation-contract-card-template.md)를
기준으로 라이브 게이트를 수행한다.

- 캐릭터별 Langfuse session 하나를 만들고 챕터별 trace를 남긴다.
- 1장→2장→3장을 같은 여정의 carryover로 실행한다.
- summary의 PASS만 보지 않고 실제 생성 대사를 읽는다.
- 1~4문장, 120~250자 목표, 400자 절대 상한과 인용·감탄·혼잣말·호칭까지 포함한 말높임을 확인한다.
- 원형 캐릭터 이름과 이전 직업·설정의 누출 여부를 확인한다.
- 일반 대사에서 캐릭터가 다음 데이트, 상호 호감, 고백 결론을 먼저 확정하지 않는지 확인한다.
- 생성은 확률적이므로 단일 PASS만으로 안정성을 확정하지 않는다. 대상 캐릭터별로 메인 여정 전체가
  두 번 연속 통과해야 하며, FREE_CHAT은 모든 배경에서 기본 대화와 캐릭터 선제 제안 가능성을 각각 확인한다.
  수정한 실패 유형은 문제 시나리오로 반복하고, 표본 수와 한계를 기록한다.

실패는 `생성 계약 위반`, `정산 증거 부족`, `선행 챕터 실패`로 분류한다. 긍정 의미 턴 수가 부족한 것은
캐릭터 말투 오류가 아니며, 앞 장이 실패해 건너뛴 뒤 장은 PASS가 아니다. 이 분류를 섞으면 정상 캐릭터를
불필요하게 수정하거나 검증하지 않은 챕터를 출시할 수 있다.

## 운영 데이터베이스 취급

이 런북의 리허설과 검증은 운영 데이터베이스나 운영 API에 쓰기를 수행하지 않는다. 발행 리허설은 일회용 또는
로컬 PostgreSQL 인스턴스에서만 진행하고, 리허설이 끝나면 해당 인스턴스를 폐기한다. 운영 발행은 별도의 승인
절차를 거친 뒤에 수행한다.

### 일회용 PostgreSQL 리허설

일회용 인스턴스를 띄운 뒤 다음 순서로 확인한다.

```bash
export RQC_DATABASE_URL='postgresql+psycopg://rqc:<throwaway>@localhost:<port>/rqc'
uv run alembic upgrade head
# 위의 pack-validate 다섯 건, publish, verify를 그대로 실행한다
uv run relationship-quest-content publish --data-dir data   # 멱등성 재실행
uv run relationship-quest-content verify --data-dir data
```

현재 리허설은 squashed baseline만 대상으로 한다. 이전 번호별 migration/definition/pointer 건수는
과거 구현의 측정값이라 현재 운영 판정에 사용하지 않는다.

| 단계 | 결과 |
|---|---|
| `alembic upgrade head` | `0001_initial_schema` baseline 위 head `0005_release_playthrough_writes`가 정상 적용된다. |
| `pack-validate` 다섯 건 | 모두 통과했다. |
| 최초 `publish` | immutable Aggregate version과 release membership을 생성하고 head를 전진시킨다. |
| 최초 `verify` | `"driftCount": 0`이었다. |
| 재실행 `publish` | 같은 입력이면 Aggregate version과 release ID가 그대로인 멱등 결과를 낸다. |
| 재실행 `verify` | 다시 `"driftCount": 0`이었다. |

재실행이 동일한 release ID를 돌려준다는 점이 멱등성의 근거이며, 발행을 중간에 실패해도 같은 명령을
다시 실행하는 방식으로 안전하게 복구할 수 있다.

## 완료 판정 체크리스트

- [ ] `pack-validate`가 대상 quest 전부에 대해 통과했다.
- [ ] 생성 계약 카드의 정본·성격 불변값·말높임·응답 예산·initiative 상한이 확정됐다.
- [ ] persona 첫 문단이 핵심 긴장을 설명하고, 모든 loop가 trigger가 아닌 경계와 감정 전환을 명시한다.
- [ ] profile이 장면 상태값과 공개 순서·직후 후속 행동을 명시하고, bundle이 1~4문장·120~250자·400자 상한 및 장면별 `REASON_CODE_SPLIT`을 가진다.
- [ ] Langfuse에서 세 챕터 carryover를 두 번 연속 통과했고, FREE_CHAT 모든 배경의 실제 생성 대사를 검토했다.
- [ ] `publish` 뒤 `verify`가 `"driftCount": 0`을 보고했다.
- [ ] `publish`를 다시 실행해도 새 Aggregate version/release가 생기지 않는다는 사실을 확인했다.
- [ ] api-svc 행이 비활성 상태로 먼저 만들어졌고, 활성화는 chat-svc 검증 통과 뒤에 이루어졌다.
- [ ] 활성화 이후 공개 프로필 조회, chat-svc 카탈로그 조회, 대화 세션 한 건이 모두 정상이었다.
- [ ] chat-svc 콘텐츠 어디에도 api-svc 숫자 ID가 들어가지 않았다.
