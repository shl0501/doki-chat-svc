# 에이전트 주도 캐릭터 온보딩 런북

이 문서는 Codex나 Claude Code 같은 코딩 에이전트가 신규 캐릭터 한 명을 반복 가능하고 안전하게
투입할 때 따르는 절차를 규정한다. 운영 데이터베이스가 이미 떠 있는 상태를 전제로 하며, 캐릭터를
추가하기 위해 매번 새로운 데이터 마이그레이션을 작성하지 않는다.

이 런북의 범위는 chat-svc(relationship-quest-chat)의 콘텐츠 저작과 발행, 그리고 api-server
Admin API를 통한 원장 등록과 활성화까지다. 페르소나 문장 자체를 어떻게 쓰는지는
[R5 저작 템플릿 README](../character-authoring/r5-templates/README.md)와 저작 방법론 문서가 소유한다.

이 절차를 처음 적용한 PDF 정본 5인의 변경 범위, 프로젝트별 커밋과 일회용 리허설 결과는
[PDF 정본 5인 캐릭터 전환 기록](../deployment/pdf-five-character-rollout-20260828.md)에 정리되어 있다.

## 서비스 경계

두 서비스는 서로 다른 식별자를 소유하며, 그 경계를 넘는 값은 하나뿐이다.

| 소유자 | 식별자 | 성격 |
|---|---|---|
| api-server (`backend2.character`) | 숫자 캐릭터 ID | 환경마다 값이 달라지는 로컬 기본키다. 프로필, voice, 미디어, 팔로우, 대화 이력이 이 ID에 붙는다. |
| 두 서비스가 공유 | `chat_character_id` (= chat-svc handle) | 환경을 넘어 안정적으로 유지되는 유일한 교차 서비스 키다. |
| chat-svc | quest·persona·chapter revision | 위 handle을 키로 페르소나와 챕터를 저장하고 서빙한다. |
| chat-svc(정본) → api-server `character_chapter`(사본) | 챕터 ID와 순서, 표시 문구·턴 수 | 발행 카탈로그가 정본이고, api-server는 활성화·재동기화 시점에 그 값을 복사해 앱에 서빙한다. |

숫자 ID는 chat-svc의 콘텐츠 JSON에도, 콘텐츠 데이터베이스 행에도 절대 들어가지 않는다. api-server가
chat-svc에 위임할 때 전달하는 값은 `chat_character_id` 하나이며, chat-svc는 숫자 ID를 요구하지도,
저장하지도 않는다.

`chat_character_id`가 NULL일 때의 동작은 두 경로가 서로 다르므로 구분해서 이해해야 한다.

- 기존 캐릭터 채팅 경로(`app/services/character_chat/service.py`)는 `is_delegated =
  character.chat_character_id is not None`으로 위임 여부를 판정하고, NULL이면 위임하지 않은 채 로컬 LLM과
  클립 재생 경로로 응답을 만든다.
- 스트리밍 경로(`app/services/chat_stream/context.py`의 `resolve_stream_context`)는 폴백하지 않는다.
  `chat_character_id`가 NULL이면 `ChatStreamNotAvailable`을 던져 `409 CHAT_STREAM_NOT_AVAILABLE`로
  위임 시작 자체를 거부한다.

즉 스트리밍 대화를 제공하려면 `chat_character_id`가 반드시 채워져 있어야 하며, 이 값이 비어 있는 캐릭터는
스트리밍을 시작할 수 없다.

따라서 두 서비스의 작업 순서는 다음과 같이 정해진다. chat-svc 콘텐츠를 먼저 발행해 handle을
실재하게 만들고, 그다음에 api-server 원장이 그 handle을 가리키게 한다. 순서를 뒤집으면 원장이
존재하지 않는 handle을 가리키는 구간이 생긴다.

## 안전한 투입 순서

신규 캐릭터 한 명을 투입할 때는 다음 순서를 지킨다. 각 단계는 앞 단계가 통과해야 시작한다.

1. api-server에 **비활성 초안 행**을 만든다. `POST /api/v1/admin/characters`의 `isActive` 기본값은
   `false`이므로, 이 필드를 생략하면 비활성 행이 만들어지고 숫자 ID가 반환된다. 이 행은 공개 API에
   노출되지 않는다. 구현상 `POST`에 `isActive=true`를 실을 수도 있고 그 경우에도 `PATCH`와 동일한
   chat-svc 검증을 통과해야 하지만, 운영 절차로는 콘텐츠 발행 전에 활성 행을 만들지 않도록 생성 요청에
   `isActive=true`를 넣지 않는다.
2. Git 저장소에서 캐릭터 팩 11개 파일을 저작하고 `pack-validate`로 검증한다. 이 단계는 데이터베이스에
   전혀 쓰지 않는다.
3. 평가 환경의 파일 overlay로 세 챕터 라이브 생성 게이트를 수행한다. 캐릭터별 Langfuse session에서
   1장→2장→3장을 carryover로 실행하고 실제 대사의 길이·말높임·설정 누출·금지된 선제 제안을 확인한다.
4. chat-svc 콘텐츠를 `publish`하고 `verify`한다. 이 시점에 handle이 chat-svc 카탈로그에 실재하게 된다.
5. 숫자 ID로 voice와 미디어를 붙인다. 이 작업은 api-server 안에서만 일어난다.
6. `PATCH /api/v1/admin/characters/{id}`로 `chatCharacterId`를 설정하고 `isActive=true`를 함께 보낸다.
   활성화는 chat-svc 카탈로그 조회가 200을 반환할 때만 성공하며, api-server는 그 응답의 챕터를
   `character_chapter`에 함께 저장한다. 앱은 `GET /api/v1/characters/{characterId}/chapters`로 읽는다.
7. 공개 가시성을 확인한다. 공개 프로필 조회, chat-svc 카탈로그 조회, 실제 대화 세션 한 건을 모두 통과해야
   투입이 끝난 것으로 본다.

콘텐츠를 재발행한 뒤에는 `POST /api/v1/admin/characters/{characterId}/chapters/sync`를 한 번 호출해
api-server의 챕터 사본을 현재 발행본에 맞춘다. 이 호출은 `number` 기준 upsert라서 여러 번 보내도 행이
늘지 않으며, 응답의 `created`·`updated`·`deleted`로 무엇이 바뀌었는지 확인한다. 온보딩 7단계 자체는
늘지 않는다.

활성화 요청이 실패하는 경우는 네 가지다. 슬러그가 없거나 chat-svc에 발행되지 않았으면 422를 반환하고,
카탈로그에 챕터가 0건이거나 챕터의 `entryStage`가 `number` 기대값(1=STRANGER, 2=ACQUAINTANCE,
3=FLIRTING)과 어긋나도 422를 반환하며, 카탈로그 검증 자체가 불가능하면 503을 반환한다. 모든 경우에
예외가 커밋 이전에 발생하므로 변경이 저장되지 않으며, 행은 기존 상태 그대로 남는다. 따라서 사용자에게
절반만 완성된 캐릭터가 노출되지 않는다.

이미 활성화된 행에서 `chatCharacterId`를 지우거나 다른 값으로 바꾸는 요청도 같은 검증을 거친다. 최종 상태가
활성인데 슬러그가 비어 있으면 422로 거부되므로, 활성 상태와 슬러그 부재가 동시에 성립하는 조합은 만들어지지
않는다.

재시도할 때는 `POST`를 다시 보내지 않는다. `GET /api/v1/admin/characters`로 같은 handle을 가진 기존 행을
찾은 뒤 그 행에 `PATCH`를 보낸다. `POST`를 반복하면 handle 유일 제약에 걸리거나 고아 행이 남는다.

## Git-우선 발행 절차

신규 캐릭터의 저작·발행 정본 경로는 chat admin API의 Draft 반입→검증→승인→발행 절차다.
전체 순서의 정본은 backoffice의 `docs/runbooks/character-onboarding.md`다. 저작을 시작하기 전에
platform admin에서 `characterUid` 1개와 챕터 슬롯의 `chapterUid` 3개를 발급받고, 그 값을
`character-quest-v3` 퀘스트에 기입해야 한다.

git `data/` 커밋과 CLI 발행은 기존 다섯 캐릭터의 이력 보존용으로 동결한다. 활성 다섯
캐릭터를 UID가 포함된 v3 퀘스트로 재발급한 작업이 이 경로의 마지막 발행이다. 아래 명령은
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

`pack-validate`는 데이터베이스에 쓰지 않는 첫 번째 결정적 게이트다. 후보 팩의 chapter ID를 현재 ACTIVE
quest들과 비교해, 같은 캐릭터의 기존 revision은 교체 후보로 제외하면서 다른 캐릭터와의 ID 충돌만 잡아낸다.

`publish`는 새로운 불변 정의를 만들고 pointer 행을 갱신하며, 같은 입력으로 다시 실행하면 아무것도 만들지
않고 기존 정의를 그대로 재사용한다. `verify`는 발행된 내용과 소스가 어긋나지 않았음을 `"driftCount": 0`으로
보고한다.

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

## 라이브 생성 승격 게이트

`pack-validate`는 구조와 참조를 검증하지만 확률적으로 생성되는 대사의 길이·말높임·주도권은 증명하지 않는다.
따라서 운영 발행 전에 평가 환경에서 [생성 계약 카드](../character-authoring/r5-templates/generation-contract-card-template.md)를
기준으로 라이브 게이트를 수행한다.

- 캐릭터별 Langfuse session 하나를 만들고 챕터별 trace를 남긴다.
- 1장→2장→3장을 같은 여정의 carryover로 실행한다.
- summary의 PASS만 보지 않고 실제 생성 대사를 읽는다.
- 기본 1~3문장과 500자 절대 상한, 인용·감탄·혼잣말·호칭까지 포함한 말높임을 확인한다.
- 원형 캐릭터 이름과 이전 직업·설정의 누출 여부를 확인한다.
- 일반 대사에서 캐릭터가 다음 데이트, 상호 호감, 고백 결론을 먼저 확정하지 않는지 확인한다.
- 생성은 확률적이므로 단일 PASS만으로 안정성을 확정하지 않는다. 수정한 실패 유형은 문제 시나리오로
  반복하고, 표본 수와 한계를 기록한다.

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

2026-08-28에 도커로 띄운 일회용 PostgreSQL 16에서 실측한 결과는 다음과 같다.

| 단계 | 결과 |
|---|---|
| `alembic upgrade head` | `0015_admin_control_plane`까지 정상 적용되었다. |
| `pack-validate` 다섯 건 | 모두 통과했다. |
| 최초 `publish` | 정의 231건을 새로 만들고 pointer 11건을 갱신했다. |
| 최초 `verify` | `"driftCount": 0`이었다. |
| 재실행 `publish` | 새로 만든 정의가 0건이고 231건이 unchanged였으며, pointer 갱신도 0건이었다. release ID도 최초 실행과 동일했다. |
| 재실행 `verify` | 다시 `"driftCount": 0`이었다. |

pointer 11건은 quest 8건(ACTIVE 5건과 RETIRED 3건)과 chapter asset 3건의 합계다. 재실행이 동일한 release ID를
돌려주고 pointer를 하나도 바꾸지 않는다는 점이 멱등성의 근거이며, 발행을 중간에 실패해도 같은 명령을 다시
실행하는 방식으로 안전하게 복구할 수 있다.

## 완료 판정 체크리스트

- [ ] `pack-validate`가 대상 quest 전부에 대해 통과했다.
- [ ] 생성 계약 카드의 정본·성격 불변값·말높임·응답 예산·initiative 상한이 확정됐다.
- [ ] Langfuse에서 세 챕터 carryover와 실제 생성 대사를 검토했고 실패 유형을 분류했다.
- [ ] `publish` 뒤 `verify`가 `"driftCount": 0`을 보고했다.
- [ ] `publish`를 다시 실행해도 새 정의가 생기지 않는다는 사실을 확인했다.
- [ ] api-server 행이 비활성 상태로 먼저 만들어졌고, 활성화는 chat-svc 검증 통과 뒤에 이루어졌다.
- [ ] 활성화 이후 공개 프로필 조회, chat-svc 카탈로그 조회, 대화 세션 한 건이 모두 정상이었다.
- [ ] chat-svc 콘텐츠 어디에도 api-server 숫자 ID가 들어가지 않았다.
