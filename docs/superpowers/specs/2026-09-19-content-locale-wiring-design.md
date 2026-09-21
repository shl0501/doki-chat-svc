# 콘텐츠 locale 배선 설계 — 유저 국적 선택과 EN 프롬프트 로딩

- 대체됨(§5 M2 발행 모델: persona·bundle만 교체 → 트리 전체 locale별 revision + 구조 동일성 게이트; M1 배선은 유지): → `2026-09-21-content-locale-redesign-design.md`

작성일: 2026-09-19. 상태: **M1(배선만) 구현 완료**(커밋 전 working tree, `scripts/gate_all.sh` GREEN).
EN 콘텐츠는 발행하지 않았다. EN 자산 저작물은 `_workspace/en-live`와 `data/` 미추적 상태로 남고,
콘텐츠 릴리스는 ko-only다. 이 문서는 결정 배선이 왜 이 구조인지를 담고, 실제 EN 발행 절차는 §5 M2로 남긴다.

## 1. 배경과 문제

챕터 대사 프롬프트는 ko-only로 서빙된다. EN 프롬프트를 만들어 같은 챕터를 돌려본 결과 성격·관계
톤이 유지됐다(테스트 데이터로 확인). 그래서 언어 확장을 막지 않는 구조가 되어야 하고, 동시에
ko-only 시대의 데이터와 파이프라인은 그대로 돌아가야 한다.

합의된 방향은 다음과 같다.

- 국적(nationality)은 유저가 선택하는 값이다. 시스템이 추정하지 않는다.
- 유저가 EN 플래그를 활성화하면(앱에서 언어 선택) 그 언어의 캐릭터 프롬프트를 불러온다.
- M1에서는 **프롬프트를 영어로 발행하지 않고 배선만 준비한다.** 간결하게, 그러나 확장성을 놓치지 않는다.

## 2. 결정

| 항목 | 결정 |
|---|---|
| 축의 이름 | `locale`(콘텐츠 언어). nationality라는 화면 개념과 콘텐츠 축을 분리한다 — 콘텐츠 변형 축은 언어 태그 하나다. |
| membership 키 | `content.release_chapters` PK를 `(release_id, character_uid, chapter_uid)` 3컬럼에서 `locale`을 포함한 4컬럼으로 확장한다. run 스냅샷 FK도 6컬럼(`uq_release_chapters_locale_snapshot`)으로 재건한다 — 어떤 run이 어느 언어 콘텐츠를 pin했는지가 DB 계약이 된다. |
| 토큰 문법 | 소문자 2~3자 + 선택적 하위 태그(`ko`·`en`·`pt-BR`). DB check `locale ~ '^[a-z]{2,3}(-[A-Za-z0-9]{2,8})?$'`. IN 목록이 아닌 이유는 확장점이다 — 새 언어는 코드 상수(`SUPPORTED_CONTENT_LOCALES`) 확장 하나로 들어오고 migration은 필요 없다. |
| 발행 여부 판정 | 설정 플래그로 판정하지 않는다. 요청 언어의 발행물이 존재하는지(콘텐츠 존재)로만 판정한다. 플래그는 프롬프트 로딩이 아니라 유저 선택의 표현일 뿐이다. |
| ko 기본값 | 기존 행은 `server_default 'ko'`로 채우고, 새 행은 코드가 언제나 명시한다. |
| 부분 발행 방지 | 한 캐릭터의 모든 챕터(FREE_CHAT 포함)는 같은 locale 집합을 가져야 한다. 집합이 캐릭터 안에서 섞이면 publish가 거절한다(완전성 게이트). |
| ko-only 시대 되돌리기 | 0025 downgrade는 구조만 복원한다. locale이 붙은 행이 하나라도 있으면 3컬럼 PK 복원이 충돌하므로, downgrade는 ko-only 시대의 되돌리기라는 가정을 문서로 남긴다. |

## 3. M1에서 실은 것 (wire)

- **migration `0025_release_chapter_locale`**: `content.release_chapters`에 `locale`(check 문법, `server_default 'ko'`, PK 3→4컬럼), `runtime.chapter_runs`·`runtime.run_content_snapshots`에 locale 컬럼, run 스냅샷 FK를 5컬럼에서 locale을 포함한 6컬럼으로 재건(`use_alter` FK라 drop→add 순서가 계약이다). 기존 5컬럼 unique는 유지한다.
- **코드 상수**: `domain/content/aggregates.py`의 `SUPPORTED_CONTENT_LOCALES = ("ko", "en")`, `DEFAULT_CONTENT_LOCALE = "ko"`.
- **배선 범위**: compiler·publish·content/aggregate repository·run 생성(journey/run_handle)·HTTP·CLI까지 locale이 흐른다. 버전 payload 해시에는 locale이 들지 않는다 — locale은 membership 축이다.
- **publish 게이트 2개**: (1) 완전성 게이트 — 챕터별 locale 집합이 캐릭터 안에서 섞이면 거절. (2) 콘텐츠 존재 게이트 — ko가 아닌 언어를 발행하려 할 때 `(revision, payload_hash)` 집합이 ko 컴파일과 동일하면 "pointer manifest가 그 언어의 콘텐츠를 하나도 가리키지 않는다"고 판정하고 거절한다.
- **HTTP 계약**: 세션 생성·`POST /v1/runs` body에 `locale`(선택, 생략 시 `ko`). 지원 토큰이 아니면 `400 LOCALE_UNSUPPORTED`, 요청 언어의 발행물이 없으면 `409 LOCALE_NOT_AVAILABLE`. Resume은 run이 pin한 언어를 따른다. Run DTO에 `locale` 노출. 정본은 `docs/deployment/chat-svc-internal-api.md`.
- **테스트 지원**: pre-0025 마이그레이션 윈도우 시험(스키마를 옛 리비전으로 옮겨두고 데이터를 심는 시험)에서 현행 writer는 locale을 항상 쓰므로, `tests/support/postgres.py::bridge_locale_axis`가 0025 DDL을 임시로 올리고 `undo()`로 되돌린다. undo는 반드시 그 윈도우 뒤 첫 `command.upgrade(head)` 이전에 호출해야 한다 — 호출이 늦으면 현행 writer의 쓰기가 실제 0025 컬럼에 의존하는 순간이 생긴다. 0025가 이미 적용된 스키마에서 호출하면 no-op이다.
- **발행 정합성**: `fingerprint` pin `0a727224…a031`과 `scripts/freeze_served_wire.py` 재생성 diff 없음으로 서빙 wire가 불변임을 증명했다.

## 4. 플랫폼 측 계약(이 저장소 밖)

국적 선택은 앱 온보딩의 유저 선택 사항이다. chat-svc는 국적을 모른다 — api-svc가 선택 언어를 chat-svc 세션 생성의 `locale`로 전달한다. EN 플래그는 M1에서도 API 경계에서 이미 활성화 가능하지만, 발행물이 없으므로 `409 LOCALE_NOT_AVAILABLE`로 거절된다. 이것은 플래그가 활성화되면 프롬프트가 바뀌는 구조의 안전한 미리보기다: 배선이 살아 있고, 콘텐츠만 없다.

## 5. M2와 그 이후

M2는 locale-aware pointer manifest(`content-pointers-v1.json`의 locale 차원 확장)에 EN revision을 실제로 얹고 ko와 같은 `chapterUid`를 재사용해 persona·bundle만 갈아낀 EN 퀘스트를 발행하는 것이다. 이후 새 언어는 코드 상수 확장 하나로 들어오고 migration은 필요 없다. EN 자산 저작 가이드는 `docs/content/prompt-authoring-guide.md`를 따르고, 발행은 `uv run python -m scripts.db_ops.content_release bump`로만 한다.

## 6. 리스크와 완화

- **DDL 한 쌍 유지**: 브리지 DDL(`bridge_locale_axis`)과 migration 0025는 한 쌍이다. migration을 고치면 브리지도 함께 고친다 — 브리지 docstring이 이를 강제한다.
- **부분 발행**: 캐릭터 단위 완전성 게이트가 부분 발행을 차단한다. FREE_CHAT 포함이다.
- **되돌리기 함정**: locale이 붙은 행이 남은 시점의 0025 downgrade는 3컬럼 PK 충돌로 실패한다. ko-only 시대에만 되돌리는 가정은 migration docstring과 이 문서에 남겼다.

## 7. 게이트 결과

- `scripts/gate_all.sh` GREEN(ruff + 결정론 canary + 비-PG 테스트).
- `scripts/gate_postgres.sh`: disposable `rqc_test_*` DB에서 alembic upgrade head + publish/verify + `pytest -m pg` 레인. 마이그레이션 윈도우 시험 5건에 `bridge_locale_axis` 배선. 0025가 이미 적용된 상태에서 브리지를 호출하던 1건은 브리지 no-op화와 호출 제거로 해결했다.
