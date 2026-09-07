# 콘텐츠 문서 vs 관계형 정규화 — 결정 스펙

- 대체됨(2026-09-07 인덱스 감사): → `2026-09-01-aggregate-content-storage-cutover-design.md` §14 — 범용 `content_definitions` 서빙 결정 대체. reason 3직무 원칙은 생존. 본문은 역사 기록으로 불변. 인덱스는 `README.md`.
- 작성일: 2026-08-19
- 상태: 결정 스펙. 서빙 본문 3NF는 기각한다. reason은 세 직무·한 ID로 둔다. 이 문서만으로 코드를 바꾸지 않는다.
- 대상: `content_definitions` 저장 모델, assessor reason 배치, 런타임 조립, 운영 관리
- 선행 정본 (뒤집지 않는다):
  - `docs/deployment/chat-svc-schema.md` §2
  - `docs/superpowers/specs/2026-08-12-content-definitions-db-serving-design.md`
  - `docs/superpowers/specs/2026-08-13-content-schema-v2-design.md`
  - `docs/superpowers/specs/2026-08-16-assessor-vocab-13-promotion-design.md`
  - `docs/superpowers/specs/2026-08-19-prompt-code-separation-design.md`
  - `docs/content/prompt-authoring-guide.md`
- 관련 코드:
  - `src/relationship_quest_chat/ports/content_registry.py`
  - `src/relationship_quest_chat/domain/content/run_pins.py`
  - `src/relationship_quest_chat/domain/relationship/rules.py`
  - `src/relationship_quest_chat/domain/prompting/split.py`
  - `src/relationship_quest_chat/domain/prompting/frame.py`
  - `src/relationship_quest_chat/content_cli/publish.py`
  - `src/relationship_quest_chat/content_cli/loader.py`

## 1. 결론

서빙 정본은 이미 Postgres 문서다. 관리 단위는 현재 행이 아니라 발행된 불변 revision이다.

확장은 칸으로 쪼개 JOIN하는 것이 아니다. 여러 엔진이 같은 안정적 ID를 참조하고, 컴파일러가 이번 턴에 필요한 조각만 모델에 보낸다.

reason은 한 테이블이 아니다. 발생 기록, 점수 표, LLM 설명은 직무가 다르다. 연결은 코드 문자열 하나다.

## 2. 출발 질문과 답

| 질문 | 결정 |
|---|---|
| JSON `kind`만으로 확장이 막히나 | 아니다. 막힌 면은 본문 형식이 아니라 reason 설명 복사와 규칙표가 코드에 있는 것이다 |
| 라벨을 붙여 DB에 넣고 런타임에 와이어링해야 하나 | 이미 한다. 와이어링 대상은 공용 문장 행이 아니라 `(kind, revision)` 문서와 런타임 장부다 |
| assessor 프롬프트는 DB에 있어야 하나 | 이미 `split_prompt_bundle`·`prompt_frame` 발행 문서다 |
| 호감 규칙은 DB에 있어야 추가·수정이 유리한가 | 발생은 이미 장부. 표는 코드. 설명은 `prompt_frame`(이미 DB 문서). 행 `UPDATE` 테이블은 아니다 |
| 섹션을 일반화하면 캐릭터 제작이 쉬워지나 | 뼈대(키, 단계, reason id, 루프 id)는 공통. 문장은 그 사람 것. 공용 문장 행 JOIN은 동일화가 된다 |
| 같은 세션에서 호감→사랑으로 섹션을 끼우나 | 그 사람 문서의 슬라이스를 컴파일러가 고른다. 공용 라벨 문장이 아니다. 제품은 챕터 안에서 단계를 고정한다 |
| 미리 다 적으면 모델이 미래 문장을 꺼내지 않나 | 원본에는 둔다. 모델 API에는 지금 단계 조각만 보낸다 |
| 프롬프트는 계속 바뀌는데 문장 칸이 필요한가 | 문장으로 이미 나뉜다. 발행 단위는 그 문장이 들어 있는 문서의 새 revision이다 |
| 비개발자 SQL 편집 화면이 필요한가 | 지금 아니다. 필요해지면 저작 폼을 publish 앞에 둔다. 서빙 테이블을 쪼개지 않는다 |

## 3. 저장 모델

### 3.1 네 식별자

| 이름 | 역할 |
|---|---|
| `kind` | 문서 가족. 지금 9종. 새 kind = 행 + parser이지 ALTER가 아니다 |
| `revision` | 그 가족의 불변 판. 제자리 수정 시 publish 전체 중단 |
| `pointer` | 지금 새로 시작하는 대화가 쓸 판. `quest`는 characterId, `chapter_asset`은 chapterId |
| `pin` | 이미 시작된 이 대화가 끝까지 쓸 판. 키는 kind가 아니라 slot |

현행 kind: `persona`, `relationship_profile`, `quest`, `chapter_definition`, `chapter_asset`, `activity`, `split_prompt_bundle`, `model_config`, `prompt_frame`.

본문은 TEXT다. JSONB가 아니다. digest는 원본 바이트 sha256이다.

### 3.2 세 층

| 층 | 예 | 정본 | 바꾸면 |
|---|---|---|---|
| 저작 문서 | 페르소나, 챕터 자산, 번들, 프레임 | git JSON → DB 불변 본문 | 새 revision + publish. 이후 새 run만 |
| 닫힌 어휘 | reason 코드, 축, 크기 | 코드 `RelationshipRuleSet` | 새 규칙표 버전. pin된 run은 옛 표 |
| 런타임 상태 | 4축 점수, evidence, 이번 reason 발생 | runtime 장부 | 그 대화만. 매 턴 |

한 층을 칸으로 고친다고 다른 층의 통증이 사라지지 않는다.

### 3.3 저장은 통째로, 전송은 조각

발행 문서에는 그 사람·그 챕터의 문장을 둔다. 서버가 모델에 보내는 것은 파일 전체가 아니다. pin된 버전에서 지금 단계·지금 턴에 필요한 조각만 고른다. 점수와 이번 reason 발생은 문서가 아니라 장부에서 슬롯에 붙는다.

미리 적어 두는 것과 미리 보여 주는 것은 다르다.

## 4. 하지 말 것

- `content_definitions.content`를 페르소나/챕터 컬럼이나 문장 행으로 분해
- 공용 문장 뱅크를 JOIN해 캐릭터에 끼워 넣기
- `reason_types` 제자리 `UPDATE`
- pin 없는 현재 행 핫패치
- 프롬프트를 SQL로 조합
- 서빙 테이블을 고치는 운영 화면
- 이 문서만으로 어드민·기분 장부·규칙표 kind 신설

## 5. reason — 세 직무, 한 ID

같은 글을 세 곳에 복사하지 않는다. 일이 세 가지라 자리가 세 개다. 연결은 `SHARED_INTEREST` 같은 코드 문자열이다.

| 직무 | 무엇인가 | 정본 | 바꾸려면 |
|---|---|---|---|
| 발생 | 이 턴에 이 코드가 나왔다 | runtime 장부 | 기록이지 편집 대상이 아님 |
| 표 | 축, 극성, 최대 크기 | 코드 `RelationshipRuleSet` | 코드 배포 + 새 규칙표 버전 |
| 설명 | LLM이 코드를 어떻게 쓰는지 | `prompt_frame` assessment | 새 frame revision + `bump --frame` |

점수 물리(novelty 감쇠, 축 캡, 2/5/9 델타)는 표와 함께 코드에 남긴다. 운영 문장으로 바꾸지 않는다.

장면 로컬 문장(야장 술 강권, 포토부스 동선, 이 챕터는 topic 없음)은 직무가 아니다. `split_prompt_bundle.assessment.contract`에 남긴다.

새 사유 코드를 콘텐츠만으로 더하지 않는다. 목록 추가는 게임이 바뀌므로 Golden·평가와 같이 간다. 자주 바뀌는 것은 설명이다.

지금 나쁜 복사는 두 곳이다.

1. 번들 계약의 `- 이유와 최대 크기:` 한 줄 — 표와 바이트가 같고, 같은 턴 `REASON_AXIS_MATRIX`가 표를 다시 렌더한다. 폐기 대상.
2. v3 번들 12개에 바이트가 같은 공유 설명 10불릿 — 프레임으로 모은다.

포함 검사(`rule.code not in contract`)는 계약 부분문자열이 아니라 규칙표·행렬 쪽으로 옮긴다. 목록 줄만 빼면 첫 만남 번들이 `THOUGHTFUL_SELF_DISCLOSURE` 등에서 publish 거절된다.

규칙표를 새 content kind로 올리지 않는다. 표는 코드에 두기로 했으므로 지금 kind를 만들면 이름만 또 적게 된다. 프롬프트 밖 엔진이 같은 설명을 읽게 될 때 재검토한다.

## 6. 단계와 갈아끼움

한 챕터 안에서 관계 단계는 고정이다. 첫 만남은 첫 만남 프로필, 썸은 썸 프로필이다. 챕터를 넘어갈 때만 다른 루프·천장이 붙는다.

같은 대화 도중에 호감→사랑으로 섹션을 끼우지 않는다. 프로필이 페르소나 루프 중 지금 챕터 것을 켜고, 컴파일러가 그 슬라이스만 모델에 보낸다.

## 7. 운영

개발자가 프롬프트를 계속 고치는 경로는 지금과 같다. 문서 복사 → 문장 수정 → 새 revision → publish → 이후 새 run만 반영. git diff가 문장 단위를 보여 준다. 열린 대화는 pin이 지킨다.

`prompt_frame`은 이미 DB 문서다. 공통 설명의 운영 단위는 프레임 한 장 + `bump --frame`이다. 챕터가 늘어도 설명은 한곳이다.

비개발자가 PR 없이 매일 문장을 고치게 되면, 그때 저작 어드민을 publish 앞에 둔다. chat-svc는 초안을 소유하지 않는다.

## 8. Key Decisions

| # | 결정 |
|---|---|
| D1 | 서빙 본문은 불변 `(kind, revision, content TEXT)` 문서 |
| D2 | 런타임 상태(축, evidence, reason 발생)는 관계형 장부. 동적 주입은 컴파일러 슬롯 |
| D3 | 재사용 면은 안정적 ID. 공용 문장 행이 아니다 |
| D4 | reason 표의 제자리 UPDATE 금지. 새 코드 추가는 코드 배포 |
| D5 | 관리 정본은 발행 규율(publish / verify / pin / release) |
| D6 | 어드민이 생겨도 chat-svc는 초안을 소유하지 않음 |
| D7 | reason은 발생·표·설명 세 직무, 한 ID, 복사 없음 |
| D8 | 설명의 정본은 `prompt_frame`. 표의 정본은 `RelationshipRuleSet` |
| D9 | 원본은 통째로 저장, 모델에는 지금 조각만 전송 |
| D10 | 관계 단계는 챕터 안에서 고정 |
| D11 | 이 문서의 아키텍처는 잠긴다. 코드 변경은 별도 승인 |

## 9. 후속 구현 (이 문서만으로 착수하지 않음)

승인되면 별도 계획으로 한다.

1. 공유 reason 설명을 `prompt_frame` assessment로 옮긴다.
2. 번들 compact 목록 줄을 제거한다. `REASON_AXIS_MATRIX`가 표를 보여 준다.
3. publish 포함 검사를 계약 부분문자열에서 규칙표/행렬로 옮긴다.
4. `bump --frame`으로 영향 번들을 재발급한다. 제품 동작은 같아야 한다.

하지 않음: `relationship_rule_set` kind, 본문 3NF, 서빙 `UPDATE` 화면, 챕터 중 단계 핫스왑.

## 10. 이 문서가 바꾸지 않는 것

- 현행 publish 불변식과 pin contract v2
- assessor v3 / rules-v2 서빙 어휘
- Golden·Langfuse digest 계약
- 챕터 정산 문턱, meaningful turn 엔진 파생
- `docs/character-authoring/` 포트폴리오를 `data/`로 승격하는 절차


## 11. 작업 순서

1. 지금: §9 복사 제거. 공유 설명을 `prompt_frame`으로 옮기고, 번들 compact 목록 줄을 빼고, 포함 검사를 규칙표/행렬로 옮긴다. Admin API는 만들지 않는다.
2. 다음: 저작 admin. 페르소나·챕터 추가/수정은 폼 → 유일한 서빙 쓰기인 `publish` → DB. 서빙 행 `UPDATE`와 본문 3NF는 admin을 위해 미리 하지 않는다.
3. 로깅: `content_releases`와 `published_by`는 이미 있다. 빠진 것은 발행을 보는 운영 화면이다.
