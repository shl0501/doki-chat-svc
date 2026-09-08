# Admin 제어 평면 분리 설계

- 작성일: 2026-08-30
- 상태: 설계 확정, 구현 계획 작성 전
- 대체됨(목적지·발행 경계): → backoffice `docs/superpowers/specs/2026-09-05-chat-authoring-control-plane-design.md` — backoffice가 chat RDS에 직접 발행한다. 아래 본문은 역사 기록이다.
- 대상: `relationship-quest-chat`(chat-svc), 신규 저장소 `relationship-quest-admin`,
  `backoffice`(문서 갱신)
- 선행: `2026-08-24-character-pack-admin-control-plane-design.md`(현행 admin 제어 평면.
  본 spec이 그 배치 구조를 대체한다),
  api-server `2026-08-30-character-uid-ledger-design.md`(저작 단일 경로 확정)

## 1. 결론

admin 제어 평면을 chat-svc 패키지에서 분리하여 별도 프로젝트로 옮긴다. chat-svc는
검증·발행을 내부 API로 노출하고, 새 admin 프로젝트는 Draft·승인·RBAC·감사·멱등성
워크플로만 소유한다. 경계 규칙은 "콘텐츠 지식은 chat-svc, 절차는 admin"이다.

이번 브레인스토밍에서 확정한 결정은 다음과 같다.

- **새 저장소는 `~/projects/relationship-quest-admin`이며, chat-svc와 같은
  Python/FastAPI/PostgreSQL 스택을 쓴다.** 기존 admin 코드를 최대한 옮겨 재사용한다.
- **운영자용 `/admin/v1` 와이어 계약을 그대로 승계한다.** 라우트, 헤더
  (`X-RQC-Admin-Token`·`X-Actor-Id`·`Idempotency-Key`), 요청·응답 형태, 에러 봉투와
  코드를 바꾸지 않는다. 운영자 JWT 전환(D2)은 기존대로 후속 작업이다.
- **콘텐츠 파서·검증기·발행기는 chat-svc에 남는다.** 파서의 주 소비자가 런타임
  카탈로그·채팅 엔진이므로, 반입 검증과 서빙이 같은 배포 단위의 같은 코드를 써야
  "admin 검증은 통과했는데 런타임이 못 읽는 팩"을 구조적으로 막을 수 있다. 공유
  라이브러리 추출은 스키마 변경마다 패키지 배포가 끼는 마찰 때문에 기각을 유지한다.
- **아티팩트는 참조로 전달한다.** API는 `artifactUri`와 `artifactSha256`만 나르고,
  바이트는 chat-svc가 자기 쪽에 마운트된 아티팩트 루트에서 읽는다. 이번 범위에서는
  파일 루트를 유지하고, S3 전환(Object Lock 기반 WORM 포함)은 후속 작업으로 남긴다.
  `ContentArtifactStore` port와 논리 `artifact://` URI 덕분에 어댑터 교체만으로
  전환할 수 있다.
- **admin DB는 새로 시작한다.** 새 프로젝트가 자기 소유 DB에 첫 마이그레이션으로
  현행 `admin` 스키마와 같은 구조를 만들고, 데이터는 옮기지 않는다. 보존할 운영
  데이터가 없다(현행 admin은 로컬 compose에만 배포됨). chat-svc에는 `admin` 스키마를
  내리는 마이그레이션을 추가한다.
- **병행 운영 없이 한 번에 전환한다.** 새 프로젝트가 계약 테스트와 로컬 온보딩
  리허설을 통과한 뒤, 같은 작업 흐름의 마지막 커밋으로 chat-svc의 admin 코드를
  제거한다. 리허설 통과 전까지 기존 코드는 참조 구현으로 남긴다.
- **내부 API는 거친 입자(coarse-grained) 조작 4개로 노출한다.** `validate`,
  `publish`(재검증→발행→verify 일괄), `head`, `reconcile`이다. 가는 입자
  미러링은 publish와 verify 사이에 새 크래시 창을 만들어 기각했고, chat-svc 쪽
  발행 작업(job) 리소스는 절차 상태가 chat-svc로 새어 들어가 기각했다.

## 2. 목표와 성공 기준

chat-svc에서 워크플로 관심사(누가 언제 무엇을 발행하기로 했는가)를 들어내되, 콘텐츠
판정(그 팩이 유효한가, 발행이 직렬화되는가)의 의미론은 한 글자도 바꾸지 않는다.

성공 기준은 다음과 같다.

- 새 admin 프로젝트가 기존 `/admin/v1` 계약 테스트를 그대로 통과한다.
- 로컬 온보딩 리허설(Draft 반입→validate→submit→approve→promotion)이 실제 chat-svc
  내부 API를 상대로 완주되고 `state=PUBLISHED`·`verifyStatus=PASSED`를 확인한다.
- `expectedReleaseId` 직렬화, stale head 409, 크래시 창 수렴, run pin 불변이 내부 API
  계층 위에서 기존 PostgreSQL 통합 테스트와 같은 보장으로 증명된다.
- 새 admin 프로젝트에는 콘텐츠 파서, 콘텐츠 DB 자격 증명, 아티팩트 바이트 접근이
  없다.
- backoffice 온보딩 절차서는 실질 변경 없이 유효하다.

## 3. 범위

### 포함

- chat-svc: `/internal/content/v1` 내부 콘텐츠 제어 API(라우트 4개), 전용 토큰 인증,
  기존 검증·발행 코드의 콘텐츠 패키지 이동(`application/content_control/`).
- chat-svc: admin 코드 전체 제거와 `admin` 스키마 drop 마이그레이션.
- 신규 저장소: Draft·리뷰·RBAC·감사·멱등성 서비스 이식, 자기 DB 마이그레이션,
  chat-svc HTTP 클라이언트 어댑터, `/admin/v1` HTTP 계층, 로컬 compose 구성.
- 문서: backoffice 계약 문서·런북 참조 갱신, chat-svc 배포 문서에 내부 API 추가,
  현행 admin spec에 대체 표기.

### 제외

- 아티팩트 저장의 S3 전환(후속. 이번에는 파일 루트 유지).
- 운영자 JWT 전환(D2), 아티팩트 업로드 API(B-2), admin 프로덕션 배포 절차(후속).
- `/admin/v1` 계약 변경. 라우트·헤더·에러 코드는 그대로다.
- 발행기·verify·로더·파서·`content` 스키마·expected-head seam의 의미론 변경.
- admin 프론트엔드·BFF.

## 4. 전체 구조와 소유 경계

분리 후의 시스템은 두 배포 단위로 구성된다.

```text
저작자(AI 에이전트)
  │  tar를 아티팩트 루트에 배치
  ▼
[아티팩트 디렉터리 (읽기: chat-svc)]
                                        ┌─ relationship-quest-admin ─┐
운영자/에이전트 ──/admin/v1 (기존 계약)──▶│ Draft·리뷰·RBAC·감사·멱등성 │
                                        │        (admin DB)          │
                                        └──────────┬─────────────────┘
                                                   │ /internal/content/v1
                                                   │ (validate·publish·head·reconcile)
                                        ┌──────────▼─────────────────┐
                                        │  chat-svc: 파서·검증기·     │
                                        │  발행기·verify·content DB   │
                                        └────────────────────────────┘
```

**chat-svc**는 콘텐츠 지식 전부를 유지한다. 파서, 팩 검증기, 로더, 발행기, verify,
`content` 스키마는 지금 자리에 남는다. 새로 생기는 것은 내부 콘텐츠 제어 API
하나뿐이다. 제거되는 것은 admin 워크플로 코드 전부다.

**relationship-quest-admin**은 절차 전부를 소유한다. Draft 라이프사이클, 리뷰·승격
워크플로, RBAC, 감사, 멱등성, 자기 소유의 PostgreSQL DB를 갖는다. 콘텐츠에 관한
판단이 필요한 지점마다 chat-svc 내부 API를 호출한다. 이 프로젝트에는 콘텐츠 파서가
한 줄도 없고, 콘텐츠 DB 자격 증명도 없으며, 아티팩트 바이트도 읽지 않는다.

캐릭터 정체성(UUID 발급·원장)은 기존 결정대로 api-server 소유이며 이번 작업과
무관하게 유지된다.

기존 코드의 이동 방식은 "복사 후 치환"이다. `application/admin/`의 서비스들(drafts,
reviews, rbac, queries, idempotency, errors)은 거의 그대로 새 저장소로 옮겨지고,
콘텐츠 의존 두 지점만 바뀐다. `artifacts.py`의 로컬 검증기 자리는 validate API 호출
클라이언트로, `promotions.py`의 `ContentPublicationGateway` 호출은 publish/reconcile
API 호출로 치환된다. port의 이름과 형태를 유지한 채 구현만 로컬 함수 호출에서 HTTP
클라이언트로 바뀌므로, 순수 애플리케이션 테스트 대부분이 그대로 이식된다.

## 5. chat-svc 내부 콘텐츠 제어 API

### 5.1 공통 규약

- prefix는 `/internal/content/v1`이다. 기존 공개 앱(`app.py`)에 라우터로 합류한다.
  이 라우트는 기존 발행기·검증기를 그대로 호출하는 얇은 HTTP 껍데기라서 독립
  프로세스가 필요 없다.
- 모든 라우트가 `X-RQC-Content-Control-Token` 헤더를 요구한다. 토큰은
  `RQC_CONTENT_CONTROL_TOKEN`으로 설정하며, `RQC_INTERNAL_AUTH_TOKEN`
  (api-server 카탈로그 조회용)과 값이 달라야 한다는 검증을 config에 둔다. 권한
  수준이 다른 두 호출자를 한 토큰에 섞지 않는다.
- 토큰이 설정되지 않으면 라우터를 마운트하지 않는다(fail-closed).
- JSON은 camelCase이고 요청의 unknown 필드는 422로 거부한다. `X-Request-Id`는
  선택이며 로그 상관관계에 쓴다. 에러 봉투는 `{"error": {"code", "message",
  "metadata"}}` 형태를 재사용한다.

### 5.2 라우트

| 라우트 | 성격 | 요청 본문 | 성공 응답 |
|---|---|---|---|
| `GET /head` | 읽기 | 없음 | `{"releaseId": "release-..." \| null}` (빈 DB는 null) |
| `POST /validate` | 읽기(부수효과 없음) | `artifactUri`, `artifactSha256`, `questRevision` | `closureDigest`와 현행과 같은 `closureReport` |
| `POST /publish` | 유일한 쓰기 | validate와 같은 셋 + `expectedReleaseId`(필수) | `targetReleaseId`, `verifyStatus`, 한정된 `errorCode` |
| `POST /reconcile` | 읽기 | publish와 동일 | `outcome` 판정(§5.3) |

`publish`는 한 호출 안에서 실체화→다이제스트 재검증→트리 재검증→발행기 호출→verify를
완주한다. `expectedReleaseId`는 요청 본문에서 발행기의 `engine.begin()` 트랜잭션
안까지 그대로 전달되어, 현행과 동일하게 advisory lock 아래에서 비교된다. 직렬화
지점은 이동하지 않고, 내부 API는 두 번째 직렬화 지점을 만들지 않는다. chat-svc는 이
경계에 워크플로 상태나 멱등성 장부를 두지 않는다. 발행이 이미 커밋된 뒤의 맹목
재시도는 stale expected head라서 `409 CONTENT_RELEASE_HEAD_CONFLICT`로 거부되며,
모호한 결과의 해소는 `reconcile`이 맡는다.

실체화 동시성은 현행 `BoundedSemaphore` 관문을 chat-svc 쪽에 유지해서 디스크 사용을
한정한다.

### 5.3 reconcile 판정

`reconcile`은 admin이 PENDING 승격을 재시도할 때 호출한다. chat-svc가 head 확인과
후계 release 스냅샷 대조(파싱된 트리가 필요해서 네트워크를 건널 수 없는 부분)를
수행하고, 현행 복구 로직의 다섯 분기를 판정으로 돌려준다.

| `outcome` | 의미 | admin의 처리 |
|---|---|---|
| `HEAD_UNCHANGED` | 발행이 커밋되지 않았다 | 원래 `expectedReleaseId`로 `publish`를 다시 호출한다 |
| `SUCCESSOR_CURRENT` | 우리 발행이 현재 head다 | 동봉된 `verifyStatus`로 `PUBLISHED` 또는 `FAILED`를 확정한다 |
| `SUCCESSOR_SUPERSEDED` | 발행됐으나 이미 추월됐다 | `FAILED`(`VERIFY_SUPERSEDED_BEFORE_RECOVERY`)로 확정한다 |
| `SUCCESSOR_MISMATCH` | 후계 스냅샷이 우리 트리와 다르다 | `CONFLICT`로 확정한다 |
| `NO_SAFE_SUCCESSOR` | 안전한 후계를 식별할 수 없다 | `CONFLICT`로 확정한다 |

### 5.4 에러 계약

| Status | 코드 | 의미 |
|---:|---|---|
| 401 | `CONTENT_CONTROL_AUTHENTICATION_FAILED` | 토큰 불일치 |
| 409 | `CONTENT_RELEASE_HEAD_CONFLICT` | expected/current release ID만 노출한다 |
| 409 | `ARTIFACT_DIGEST_MISMATCH` | 아티팩트 재해시 불일치 |
| 422 | `CHARACTER_PACK_INVALID` | 한정된 위반 식별자만 노출한다 |
| 422 | `CONTENT_INPUT_INVALID` | 요청 형식 위반 |
| 503 | `CONTENT_DEPENDENCY_UNAVAILABLE` | 아티팩트 루트·DB 의존성 불가 |

응답과 로그 어디에도 콘텐츠 본문(페르소나·프롬프트·시나리오 원문)이 실리지 않는
현행 규칙을 유지한다.

## 6. admin 프로젝트 구조와 승격 상태 기계

### 6.1 패키지 구조

chat-svc의 현행 구조를 승계한다. `application/` 아래에 drafts·reviews·rbac·queries·
idempotency·promotions 서비스가 오고, `adapters/http/`에 기존 `admin_app.py`·
`admin_auth.py`에 해당하는 HTTP 계층이, `adapters/storage/postgres/`에 admin
repository와 첫 마이그레이션 `0001_admin_control_plane`(현행 `admin` 스키마와 같은
테이블 구조)이 온다. RBAC 역할 체계, bootstrap owner 절차, 멱등성 규칙, 감사 규칙은
현행 spec(2026-08-24)의 계약을 변경 없이 승계한다.

콘텐츠와 닿는 자리는 port 두 개로 봉인한다. 현행 `ContentArtifactStore`+로컬 검증기
자리는 `ContentValidationClient`(validate API 호출)로, `ContentPublicationGateway`
자리는 `ContentPublicationClient`(head·publish·reconcile API 호출)로 바뀐다. 구현은
`adapters/chat_svc/` 아래의 HTTP 클라이언트 하나이고, 타임아웃·재시도 정책과
`503 → ADMIN_DEPENDENCY_UNAVAILABLE` 변환을 여기서 처리한다.

### 6.2 승격 흐름

현행 다섯 단계 흐름을 유지하되, 재해시→발행→verify가 로컬 호출 세 번에서 원격 호출
한 번(`publish`)으로 줄어든다.

```text
[승격 요청]
  1. 멱등성 키 청구 + PENDING 행 + 의도 감사    (admin DB 트랜잭션)
  2. chat-svc POST /publish                     (원격, 검증·발행·verify 일괄)
  3. 결과로 터미널 상태 확정 + 응답 스냅샷 + 결과 감사 (admin DB 트랜잭션)
```

크래시 창은 2단계 전후 두 곳이고, 재시도 시 PENDING 행이 발견되면 `reconcile`을
먼저 호출해서 §5.3의 다섯 판정으로 해소한다. 판정 집합은 현행 복구 절차와 같고,
판정 주체만 admin 내부 코드에서 chat-svc API로 바뀐다.

원격화로 새로 생기는 사례는 `publish` 호출이 네트워크 오류나 타임아웃으로 결과
미상으로 끝나는 경우다. 이때 승격을 PENDING으로 남기고, 운영자의 같은 키 재시도가
reconcile 경로로 수렴한다. "결과 미상"을 별도 상태로 만들지 않고 기존 PENDING
의미론에 흡수한다.

promotion의 사전 검사(actor 역할, Draft 상태·버전, 리뷰 바인딩, 생산 환경 두 사람
규칙, `RQC_DEPLOY_ENV` 정책)는 전부 admin에 남는다. chat-svc 내부 API는 호출자가 이
절차를 통과했는지 알지 못하고 알 필요도 없다. 토큰을 가진 호출자의 요청을 콘텐츠
규칙만으로 판정한다. 절차적 권한과 콘텐츠 판정의 분리가 이 경계의 정의다.

### 6.3 validate 경로

Draft validate는 `ContentValidationClient`를 호출하고, 반환된 `closureDigest`·
`closureReport`를 현행처럼 Draft 행에 캐시한다. 승인·제출 시의 지문 대조 규칙
(artifact SHA-256 + closure digest 고정)은 변경이 없다.

## 7. chat-svc 변경 상세

### 7.1 추가

- 내부 콘텐츠 제어 라우트를 `app.py`에 합류시킨다. 구현 재료는 현행
  `application/admin/artifacts.py`의 검증 시퀀스와
  `adapters/content/admin_publication.py`의 발행 게이트웨이이며, 소유 위치를
  `application/content_control/`로 옮긴다. 이 코드들은 삭제가 아니라 이동이다.
- 설정에 `RQC_CONTENT_CONTROL_TOKEN`과 `RQC_CONTENT_ARTIFACT_ROOT`(chat-svc 쪽
  설정이 된다)를 추가하고, 발행용 content DB 자격 증명(`RQC_CONTENT_DATABASE_URL`)을
  chat-svc 프로세스 설정으로 옮긴다.
- 보안 표면의 변화: 지금까지 공개 앱은 runtime DB 자격만 가졌는데, 이제 발행 쓰기
  자격도 갖는다. 토큰 미설정 시 fail-closed 마운트 생략과, 내부 라우트가 사설
  네트워크 밖으로 노출되지 않아야 한다는 배포 문서 요구로 한정한다.

### 7.2 제거

- `application/admin/` 전체, `adapters/http/admin_app.py`·`admin_main.py`·
  `admin_auth.py`, `adapters/storage/postgres/admin_repository.py`·`admin_schema.py`,
  `ports/admin_control_plane.py`를 제거한다.
- entrypoint `relationship-quest-admin-api`·`relationship-quest-admin-grant`와
  compose의 admin 서비스 정의를 제거한다.
- 마이그레이션 `0016_drop_admin_control_plane`이 `admin` 스키마를 통째로 내린다.
  보존할 운영 데이터가 없으므로 데이터 이전 없이 drop한다. downgrade는 `0015`의
  upgrade를 재실행하는 형태로 남겨 되돌림 가능성을 유지한다.

### 7.3 유지

- `ports/content_publication.py`·`ports/content_artifact.py`는 내부 API 구현의 내부
  경계로 계속 쓰인다.
- 발행기, verify, 로더, 파서, `content` 스키마는 변경이 없다. expected-head seam
  (발행기의 advisory lock 아래 head 비교)은 한 줄도 바뀌지 않고, 호출자만 admin
  패키지에서 내부 API 라우트로 바뀐다.

## 8. 전환 순서

다섯 단계이고, 각 단계는 앞 단계에만 의존하므로 독립적으로 되돌릴 수 있다.

1. chat-svc에 내부 콘텐츠 제어 API를 추가한다. 기존 admin 코드는 아직 그대로이므로
   이 커밋은 순수 추가이고, 이 시점부터 두 경로가 같은 발행기를 공유한다.
2. 새 저장소 relationship-quest-admin을 세운다. 자기 DB 마이그레이션, 이식된 서비스,
   HTTP 클라이언트 어댑터, `/admin/v1` 계약 테스트까지 포함한다.
3. 로컬 compose에서 새 admin을 기동하고 온보딩 리허설을 완주한다. bootstrap owner
   생성, 역할 부여, Draft 반입→validate→submit→approve→promotion까지 실제 chat-svc
   내부 API를 상대로 통과시키고 `state=PUBLISHED`·`verifyStatus=PASSED`를 확인한다.
4. 리허설 통과 후 chat-svc에서 admin 코드를 제거하고 `0016`을 적용한다.
5. 문서를 갱신한다(§9).

## 9. 문서 영향

- backoffice 온보딩 절차서(`docs/runbooks/character-onboarding.md`)는 와이어 계약
  승계 덕분에 실질 변경이 없고, chat admin의 기동 주체가 새 프로젝트라는 사실만
  반영한다.
- backoffice 계약 문서(`docs/contracts/character-apis.md`)는 3장의 코드 정본 참조
  (`admin_app.py` 경로)와 로컬 기동 참조를 새 저장소로 바꾸고, 후속 항목 표의 배포
  항목을 갱신한다.
- chat-svc의 `docs/runbooks/local-admin-api.md`는 새 저장소의 기동 런북으로
  대체된다. 내부 API 라우트는 chat-svc 배포 문서에 사설 네트워크 요구와 함께
  추가된다.
- 현행 admin control plane spec(2026-08-24)에는 본 spec으로 배치 구조가 대체됐다는
  상태 표기를 단다. 워크플로·RBAC·멱등성 계약 자체는 새 프로젝트가 승계하므로 그
  절들은 계속 유효한 참조다.

## 10. 테스트 전략

chat-svc:

- 내부 API 계약 테스트가 토큰 인증, 에러 봉투, 다섯 reconcile 판정을 고정한다.
- 현행 PostgreSQL 통합 테스트 중 발행·복구·동시성 테스트(stale head 불변 검사,
  크래시 창 수렴, run pin 불변)를 내부 API 계층 위로 이식해서 같은 보장을 증명한다.
- 아키텍처 테스트가 admin 패키지 부재와 내부 라우트의 토큰 fail-closed를 강제한다.
- 기존 gate 스크립트(serving·postgres·all)가 계속 통과한다.

relationship-quest-admin:

- 순수 애플리케이션 테스트를 port 테스트 더블로 이식한다. RBAC 매트릭스, Draft 상태
  전이, 지문 고정, 멱등성 replay/conflict, PENDING 복구 판정 처리까지 현행 테스트
  목록을 승계한다.
- `/admin/v1` HTTP 계약 테스트가 현행 계약 문서의 요청·응답 예시와 일치함을
  증명한다.
- 자기 DB 마이그레이션의 upgrade/downgrade와 repository 동작 테스트를 갖춘다.
- 통합 리허설: 로컬 compose에서 실제 chat-svc를 상대로 온보딩 전체 흐름을 완주한다.

## 11. 후속 작업

- 아티팩트 저장의 S3 전환. 버킷 버저닝과 Object Lock으로 WORM을 강제하고, 저작
  주체에 `PutObject`만, chat-svc에 `GetObject`만 부여한다. admin은 참조 문자열만
  다루므로 버킷 권한이 필요 없다. 로컬은 MinIO 또는 파일 루트 구현을 쓴다.
- 운영자 JWT 전환(D2): platform 발급 ES256 JWT + JWKS.
- 아티팩트 업로드 API(B-2): 백오피스에서 tar를 올리는 표면.
- admin 프로덕션 배포 절차: production grant 순서, 두 사람 규칙 운영 검증.
- 기존 다섯 캐릭터의 콘텐츠 변경 워크플로를 admin API 경로로 실제 이관하는 리허설
  (UUID 원장 spec의 후속 항목과 공유).
