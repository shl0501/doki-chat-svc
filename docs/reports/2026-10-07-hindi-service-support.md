# 힌디어 서비스 지원 — 2026-10-07

## 원격 main 동기화

연관 저장소 9개의 원격 `main`을 가져오고 로컬 `main` 참조를 같은 commit으로 갱신했다.
기존 미커밋 변경은 보존했다. chat-svc·Backoffice·deployments는 별도 최신 main 작업 공간을 준비했고,
frontend에서 원격 파일과 이름이 겹친 미추적 QA 문서 2개는 아래 경로에 보관했다.

`/Users/johnhuh619/.codex/worktrees/hindi-locale/sync-backups/frontend/`

| Repository | main commit | 변경을 검토할 경로 |
|---|---|---|
| relationship-quest-chat | `f4a4bbe1` | `/Users/johnhuh619/.codex/worktrees/hindi-locale/relationship-quest-chat` |
| api-svc | `be66f13d` | `/Users/johnhuh619/projects/api-svc` |
| frontend | `0cdc4825` | `/Users/johnhuh619/projects/frontend` |
| voice-service | `9bb3e331` | `/Users/johnhuh619/projects/voice-service` |
| streaming-gateway | `0f679e67` | `/Users/johnhuh619/projects/streaming-gateway` |
| backoffice | `82980c40` | `/Users/johnhuh619/.codex/worktrees/hindi-locale/backoffice` |
| infra | `2c317a4b` | `/Users/johnhuh619/projects/infra` |
| deployments | `4281951b` | `/Users/johnhuh619/.codex/worktrees/hindi-locale/deployments` |
| backend-deprecated | `be66f13d` | `/Users/johnhuh619/projects/backend-deprecated` |

`backend-deprecated`의 GitHub 원격 주소는 현재 api-svc 저장소로 연결되므로 두 원격 main의 commit이 같다.
힌디어 변경은 `codex/hindi-locale` 브랜치에 남겼으며 commit·push·배포·운영 DB 변경은 하지 않았다.

## 변경 범위

화면 언어는 `hi-IN`, 계정·콘텐츠·Voice 원장의 언어는 `hi`를 쓴다. 기존 웹·iOS·Android의
힌디어 화면 번역을 재사용하며, 설정 저장과 로그인 복원에서 계정 콘텐츠 언어도 함께 맞춘다.

chat-svc는 지원 locale에 `hi`를 추가하고 활성 캐릭터 5명의 전체 챕터·영상통화 배경을 새 immutable
revision으로 연결했다. 새 정의는 101개이며 기존 revision 파일은 수정하지 않았다.
`bump --locale hi --localized-pack`으로 연결을 검증하고 pointer를 갱신했다. assessor 블록 21개,
runtime 정산 블록 20개와 캐릭터 identity 5개는 영어 팩의 원문과 동일함을 확인했다.
캐릭터·장면·관계 설정·오프닝 문안은 데바나가리 힌디어로 옮겼다.

`POLITE`는 `आप`, `CASUAL`은 `तुम`을 쓰고 `FLEXIBLE`의 전환 조건은 profile을 따른다. 여성
캐릭터 자신의 동작은 여성형으로 표현하며 상대의 이름만으로 성별을 추정하지 않는다. 일반 writer와
final writer·ghostwriter는 힌디어 출력을 명시한다. 추천 답장은 기존처럼 `ko`에서만 제공한다.

`।`·`॥`는 TTS·스트리밍 문장 분할과 오프닝 문장 수 검사에 반영한다. provider 실패로 첫 마디를
대체하거나 모델 출력이 차단돼도 run이 pin한 언어를 유지한다. 차단 대사의 음성 segment도 정상적인
`TextSegment`로 만들므로 commit 경계를 통과한다.

wire 스냅샷은 manifest의 모든 활성 locale을 검사한다. ko의 기존 key와 호환성 probe를 유지하고
다른 언어는 `/locale` 접미사로 구분한다. 기존 run은 저장된 콘텐츠·Voice·locale pin을 유지한다.

api-svc는 계정 콘텐츠 언어, 프로필 카드와 스테이지 소개 패널의 힌디어 locale을 허용한다. 새 migration은
`125_content_locale_hi`이며 이전 migration을 수정하지 않는다. 힌디어 행이 남아 있으면 downgrade를
거절해 기존 사용자 설정이나 콘텐츠를 잘못 지우지 않는다.

API의 프로필 정본에는 힌디어 카드 7개, 인트로 정본에는 힌디어 21세트·243개 패널을 추가했다.
기존 한국어 항목의 바이트와 값, UID·단계·미디어·순서·enum을 보존했다. 힌디어 본문은
`intro_panels`로 제공하며 언어 컬럼이 없는 legacy `stages[].story`·`stages[].label`은 유지한다.

Backoffice는 `hi` Voice 선택, 감정 기본 정의, 감정 스크립트와 보정 대사를 준비한다. 원장의 언어
토큰 문법은 그대로이며 기존 저작·검수·발행 절차로 힌디어 음성을 준비할 수 있게 한다.
콘텐츠 저작 validator·scope·publisher도 locale과 v6 persona를 보존하도록 확장했다. 한 언어의
전체 bundle을 기존 workspace CAS와 immutable revision·review·promotion 경로로 발행하며,
membership의 locale을 구분해 기존 ko/en/ja version ID를 보존한다.

## 반영 순서와 검증 범위

이 변경은 로컬 코드와 콘텐츠 fixture 준비이며 운영 반영을 대신하지 않는다. 실제 provider의
힌디어 대화나 오디오는 생성하지 않았다. 원본에 있던 소민의 연애 기간 불일치와 지안의 일부 장면
혼재 문안은 번역에서 임의로 설정을 바꾸지 않고 보존했으며 별도 저작·품질 검토가 필요하다.

1. api-svc의 migration `125_content_locale_hi`를 적용한 뒤 API를 배포하고, 기존 배포 잡으로
   두 JSON의 프로필 카드와 인트로 패널을 적재한다.
2. chat-svc 서버 변경과 힌디어 전체 콘텐츠 closure를 배포·promotion한다. 실제 신규 저작과 운영
   활성화는 Backoffice workspace → immutable revision → Draft → validate → submit → review → promotion을 따른다.
   Backoffice는 실제 제품 DB head `0027_release_character_locale`과 role grants를 먼저 확인한다.
   `prepare_locale_authoring.py`와 실제 플랫폼 원장으로 한 언어의 전체 bundle을 준비한다.
3. Backoffice에서 힌디어 Voice를 생성·검수·발행하고 api-svc의 캐릭터별 `character_voice_language`에 연결한다.
   다른 언어 Voice로 대신 읽지 않는다. 준비되지 않은 언어의 통화는 `409 VOICE_LANGUAGE_UNAVAILABLE`로 거절한다.
4. 웹·iOS·Android의 변경을 배포하고 계정 `hi` 저장, 힌디어 새 run, 음성 재생과 통화 재진입을 확인한다.
5. Backoffice `eval-svc`에서 실제 provider 발화와 힌디어 자연스러움을 검토한다. 결정론 테스트를 자연스러움 평가로
   해석하지 않는다.

PostgreSQL 검증은 이 작업이 만든 전용 로컬 PostgreSQL 16.15 서버의 disposable `rqc_test_*` DB를
이용한다. dev·stage DB를 테스트 fixture로 연결하지 않는다. 최종 검증 결과는 아래에 기록한다.

chat-svc의 최종 `scripts/gate_all.sh`에서 Ruff 검사, 결정론 canary 43개와 비-PG 테스트 3,987개가
통과했다. 비-PG 테스트 3개는 skip됐으며 PG·capacity 범위 639개는 해당 실행에서 제외됐다.
Starlette의 기존 deprecation 경고 1개가 남았다. 전체 PostgreSQL 테스트 636개도 skip 없이 통과했다.
임시 release의 character 20개·chapter 80개·immutable version 180개를 발행하고 drift 0을 확인했다.
게이트가 만든 disposable DB는 검증 뒤 삭제됐다. 아래의 추가 Backoffice·앱 검증과 독립 검토도 마쳤다.

API 전체 pytest 2,772개가 통과했으며 실제 PostgreSQL 케이스는 210개다. migration 125의 6개
케이스에서 이전 행 보존, 힌디어 허용, 힌디어 행이 있을 때 downgrade 거절, 안전한 downgrade와
재적용을 확인했다. PostgreSQL 통화 세션 9개에서 언어별 Voice·locale·멱등 키 복구를 확인했다.
API 테스트가 만든 임시 DB도 모두 삭제됐다. 추가 프로필·인트로 저작은 실제 JSON 적재·
`GET locale=hi`의 실패를 먼저 재현한 뒤 관련 회귀 51개를 통과했다. 일곱 프로필과 21단계의
표시 본문에서 한국어 fallback이 남지 않는지 확인했다.

웹 최종 테스트 192개와 build가 통과했고 lint 오류는 없었다. 기존 lint 경고 46개는 남았다.
iOS 전체 Simulator 테스트 109개와 앱·테스트 target 빌드, Android 전체 단위 테스트 113개와 debug
빌드가 통과했다. 상세 요청·복원 검증은 frontend의
`docs/worklog/2026-10-07-hindi-content-locale.md`에 기록했다.

독립 검토에서 지연된 계정 복원, 빠른 언어 변경, 게스트의 새 통화, 저장 실패 뒤 재시도와 계정
전환 중 이전 저장의 오염을 재현했다. 웹은 계정별 저장 작업과 전체 복원 작업을 추적하고 통화
전에 완료·재시도를 기다린다. 네이티브도 같은 경계를 보완했고, cold start에서 통화가 복원 등록
전에 시작돼도 직접 초기 동기화를 수행한다. 상세 근거는 frontend의
`docs/worklog/2026-10-07-hindi-native-preference-review.md`에 있다.

Backoffice Voice는 최종 비-PG 테스트 2,560개, 웹 테스트 3개와 build가 통과했다. 기존 Voice 실패
4개는 변경이 없는 `82980c4`에서도 재현해 제외했고, 7개는 skip됐으며 Voice PG 테스트 44개는
실행하지 않았다. standalone `accept-model`·`stress-test`·dry-run도 원장의 힌디어를 사용하고
한국어 evidence 캐시를 재사용하지 않는다. 자세한 근거는 Backoffice의
`voice-svc/docs/HINDI-READINESS.md`에 기록했다. Backoffice api-svc의 기존 `character_clip`
스키마 대조 실패는 제품 API의 최신 main과 실제 모델 차이가 있음을 확인했으며 힌디어 경로와
별개의 기존 불일치다. 이 테스트의 기대값은 완화하지 않았다.

Backoffice chat-svc 전체 suite는 691개 통과·환경 설정 부족 5개 skip이었다. 추가 타깃 20개와
startup fence 2개, 마지막 seed·scope·문서 회귀 29개는 모두 통과했다. 실제 제품 migration
0027과 전체 data tree로 기존 release에 hi 5개를 추가하고 drift 0·전체 manifest 일치·기존
ko/en/ja membership ID 보존을 확인했다. 독립 검토도 실제 5명·20챕터 payload hash 일치를 확인했다.
별도 9단계 acceptance 1개는 기존 합성 fixture의 assessor schema 조합 때문에 실패했다.
원본 main과 같은 payload·같은 parser 실패임을 확인했으며 자세한 근거는 Backoffice의
`docs/runbooks/hindi-content-promotion.md`에 기록했다. 해당 acceptance의 전체 통과로 보고하지 않는다.
최종 Backoffice Ruff와 각 저장소 diff whitespace 검사도 통과했다.

검증 DB가 남지 않았음을 확인한 뒤 전용 PostgreSQL 컨테이너와 연결정보 파일을 삭제했다.
운영·dev·stage DB는 테스트에 연결하지 않았다. 마지막 독립 검토에서 웹·음성의 지적 사항이
해소됐고, 네이티브의 게스트·최신 선택·소유권·재시도·cold start 경계에도 추가 필수 수정이
없음을 확인했다. 미해결인 기존 Backoffice 테스트는 Voice 4개, API schema mirror 1개,
합성 acceptance fixture 1개다. 운영 힌디어 발음·대화 품질과 실제 음성통화 연동은 검증하지 않았다.

상세 결과는 다음 문서에서 확인할 수 있다.

- [API 변경과 힌디어 소개·인트로 검증](/Users/johnhuh619/projects/api-svc/llmwiki/raw/2026-10-07-hindi-locale.md)을 기록했다.
- [웹·앱 콘텐츠 언어 연결](/Users/johnhuh619/projects/frontend/docs/worklog/2026-10-07-hindi-content-locale.md)과 [네이티브 경쟁 조건 검증](/Users/johnhuh619/projects/frontend/docs/worklog/2026-10-07-hindi-native-preference-review.md)을 기록했다.
- [Backoffice 콘텐츠 발행 절차](/Users/johnhuh619/.codex/worktrees/hindi-locale/backoffice/docs/runbooks/hindi-content-promotion.md)와 [Voice 준비·검증](/Users/johnhuh619/.codex/worktrees/hindi-locale/backoffice/voice-svc/docs/HINDI-READINESS.md)을 기록했다.

기존 ko wire 해시는 모두 보존했다. 모든 활성 locale에서 compiler·wire·콘텐츠 경로를 검증한
선별 테스트 185개도 통과했다. 원격 main과 로컬 main 참조의 일치는 9개 저장소에서 다시 확인했다.
