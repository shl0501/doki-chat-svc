# 콘텐츠 언어 재설계 — 언어 설정 위치, 도메인 분리 여부, 저장 모델, 로딩 체인

작성일: 2026-09-21. 상태: chat-svc 구현 완료(2026-09-22). 2026-09-19 M1 배선을 전제로 하되, 그 문서가 답하지
않은 네 질문(언어 설정 위치 · 도메인 분리 여부 · 언어별 프롬프트 저장 · 로딩 체인)을 닫는다. 코드·`data/`
실측(2026-09-21)을 근거로 쓴다.

- 대체 관계: `2026-09-19-content-locale-wiring-design.md` §5 M2("locale-aware pointer manifest에 EN revision을
  얹고 persona·bundle만 갈아낀다")를 이 문서 §4·§5로 대체한다. 09-19의 M1 배선(migration 0025, 토큰 문법,
  콘텐츠 존재 판정, 완전성 게이트, HTTP 계약)은 그대로 살아 있다.

이번 구현 범위는 chat-svc다. 앱의 언어 설정 화면과 api-svc 사용자 프로필 저장·전달은
다른 저장소의 후속 작업이며, 아래의 소유권 결정이 그 구현 완료를 뜻하지는 않는다.

## 1. 질문과 한 줄 답

| 질문 | 결정 |
|---|---|
| 언어는 어디서 설정하나 | 유저가 앱에서 명시 선택 → api-svc 유저 프로필 `content_locale` → chat-svc 세션·run 생성의 `locale` → `chapter_runs.locale`에 pin. chat-svc는 설정을 갖지 않는다. |
| 프롬프트 전환인가, 도메인 분리인가 | 프롬프트 전환(데이터 축). 도메인·리전 분리는 언어와 직교하는 별개 축이며 이 문서 범위 밖이다. |
| 언어별 프롬프트를 DB에 어떻게 저장하나 | quest→chapter→persona→profile→bundle→frame 트리를 locale마다 별도 revision으로 두고, rule set·model config는 공유한다. 같은 `chapterUid`의 locale 변형끼리는 `runtime` 블록이 동일해야 한다(구조 동일성 게이트). pointer manifest는 `(kind, key, locale)`로 확장한다. |
| 로딩 로직은 어떻게 바뀌나 | 해석 체인은 09-19 그대로(`run.locale` → membership → compiled snapshot). 바뀌는 건 compiler가 locale마다 트리를 따로 해석하는 것, 언어별 version ID로 캐시를 구분하는 것, speech level enum이 언어 중립 이름으로 바뀌는 것, 카탈로그가 캐릭터별 `availableLocales`를 노출하는 것이다. |

## 2. 언어 설정 위치

세 가지 언어를 구분한다. 앱 UI 언어, 콘텐츠 언어(캐릭터가 말하는 언어), 유저 입력 언어. chat-svc가 받는 값은
콘텐츠 언어 하나다.

- **소유자는 유저 선택이다.** 기기 locale·IP·국적은 온보딩 첫 화면의 기본값 제안에만 쓴다. 시스템이 추정해
  확정하지 않는다(09-19 §1 합의 유지).
- **저장 위치는 api-svc 유저 프로필**(`user.content_locale`)이다. chat-svc는 유저를 모르므로 세션 생성과
  `POST /v1/runs` body의 `locale`로만 받는다. 이 계약은 09-19 §3 그대로다.
- **run 단위 pin.** run 생성 시 `chapter_runs.locale`에 고정되고 진행 중에는 바뀌지 않는다. 유저가 설정을
  바꾸면 다음 run부터 적용된다. resume은 요청의 locale을 무시하고 pin을 따른다.
- **관계 상태는 언어와 무관하다.** `AffinityLedger`·챕터 진행도·carryover는 유저×캐릭터의 것이고 locale을
  키에 넣지 않는다. 언어를 바꿔도 공략도는 이어진다.
- **카탈로그가 제공 언어를 알린다.** `GET /v1/characters` 캐릭터 항목에 `availableLocales: ["ko", "en"]`를
  추가한다. 앱은 이 목록으로 선택지를 좁히고, `409 LOCALE_NOT_AVAILABLE`은 계약 위반 시에만 보게 된다.
  폴백은 두지 않는다 — 요청 언어 콘텐츠가 없으면 `ko`로 조용히 떨어지지 않고 거절한다.

## 3. 도메인 분리를 하지 않는 이유

`jp.`·`en.` 도메인으로 유저를 재접속시키는 안은 채택하지 않는다.

- **언어에 따라 달라지는 건 텍스트뿐이다.** 정산·게이트·근거 어휘 22종(`relationship-rules-v3`)·공략도
  규칙(`affinity-rules-v1`)·model config·run 상태기계는 언어 중립이다. 텍스트 때문에 시스템 전체를 복제할
  이유가 없다.
- **도메인 분리는 프롬프트 선택을 해결하는 데 필요하지 않다.** 여러 도메인도 같은 API·DB·원장을 공유할 수 있다.
  다만 언어별 접속 주소와 재접속 처리가 추가되므로, 이번에는 같은 서비스에서 `locale`로 콘텐츠를 선택한다.
- **리전 분리는 별개 축이다.** 데이터 거주(일본 개인정보), 지연, 국가별 결제·규제가 생기면 같은 코드·같은
  locale 배선을 리전마다 배포한다. 리전 안에서도 `locale`은 데이터 축으로 남는다. 지금 도메인을 언어로 나누면
  나중에 리전을 나눌 때 두 축이 묶여 풀기 어렵다.

## 4. 저장 모델

### 4.1 자산 분류 (2026-09-21 `data/` 실측)

| 자산 | 언어 텍스트 | 분류 |
|---|---|---|
| quest (`character-quest-v4`) | `display.name`·`tagline` | locale별 revision |
| chapter definition (`chapter-definition-v2`) | `display`(title·goalSummary·inputHint)·`opening.text` | locale별 revision. 단 `runtime` 블록은 locale 간 동일 |
| persona (`PersonaSpecV5`) | 거의 전부 | locale별 revision |
| relationship profile | `entryPosture`·`addresseeStance`·`initiativePolicy`·`expressionDelta`·`loopModifiers.adjustments` — 사실상 전부 | locale별 revision. `speechLevel`·`enabledLoopRefs`·stage는 locale 간 동일 |
| split prompt bundle · prompt frame | 전부 | locale별 revision |
| opening reply suggestions(09-20) | 전부 | locale별 (해당 스펙이 locale을 받도록 후속) |
| rule set(`relationship-rules`·`affinity-rules`) · model config · scene/activity 구조 | 없음 | 공유. `locale` 없음 |

이전 논의에서 relationship profile을 "구조/텍스트"로 쪼개는 안을 냈으나, 실측 결과 profile은 텍스트가
본체라 쪼개면 남는 구조가 `speechLevel`·`enabledLoopRefs`·stage 셋뿐이다. 자산 분할 대신 **트리 전체를
locale별 revision으로 두고 구조 필드의 동일성을 게이트로 강제**하는 쪽이 저작·검토 비용이 낮다.
chapter definition도 같은 이유로 쪼개지 않는다.

### 4.2 규칙

1. **revision 이름에 locale을 넣는다.** `lee-seoyeon-quest-en-v1`, `lee-seoyeon-persona-ja-r1`,
   `split-frame-r5-ja-v1`. `ko`는 기존 이름을 유지한다. 비-ko 자산 payload에는 `locale` 필드를
   넣고 payload hash에 포함한다. 기존 ko 자산은 hash 보존을 위해 필드를 추가하지 않으며 부재는 `ko`다.
   실행 시 언어를 파일명에서 추론하지 않는다. 콘텐츠 존재 게이트는 locale별 revision 분기를 검사한다.
2. **`chapterUid`·`characterUid`는 locale 간 공유한다.** 언어가 달라도 같은 챕터다. 이것이 관계 원장·
   carryover·카탈로그 정체성의 근거다.
3. **구조 동일성 게이트(publish).** 같은 `(release, characterUid, chapterUid)`의 locale 변형끼리 다음이
   같아야 한다: chapter `runtime` 블록 전체(entryStage·targetStage·initialState·gates·affinity 목표), quest의
   챕터 순서와 `chapterId` 집합, profile의 `speechLevel`·`enabledLoopRefs`·`appliesToStage`, 참조하는
   rule set·model config revision. 하나라도 다르면 publish 거절. 게이트 결과·공략도가 언어마다 달라지는 걸
   막는 장치다.
4. **완전성 게이트 유지(09-19).** 캐릭터의 전 챕터(FREE_CHAT 포함)가 같은 locale 집합을 가진다. 캐릭터
   단위이므로 `ko`만 있는 캐릭터와 `ko`·`ja`가 있는 캐릭터는 한 릴리스에 공존한다.
5. **pointer manifest `content-pointer-manifest-v2`.** 항목 키를 `(kind, key, locale)`로 확장한다. 공유
   자산(rule set·model config)은 locale pointer 대신 공통 revision 참조로 선택한다. v1 manifest는 모든 항목을 `locale: "ko"`로 읽는 호환
   로더를 둔다.
6. **DB.** `content.release_chapters.locale`·`runtime.chapter_runs.locale`·`run_content_snapshots.locale`은
   0025 그대로. 자산 version 테이블에는 컬럼을 추가하지 않는다 — locale은 payload와 revision 이름에 있고
   membership 행이 언어를 결정한다. 캐릭터 persona도 언어별로 선택해야 하므로 `0027_release_character_locale`에서
   `content.release_characters.locale`과 snapshot의 캐릭터 membership FK를 추가한다.
7. **speech level enum 중립화.** `POLITE_KOREAN`·`CASUAL_KOREAN` → `POLITE`·`CASUAL`(`FLEXIBLE` 유지).
   frame의 `speechLevelBlocks` 키도 새 revision부터 같이 바뀐다. 과거 토큰과 revision의 렌더링은 보존한다. 일본어 敬語/タメ口, 영어 formal/familiar가 같은 슬롯에
   매핑되고 지시문은 각 언어 frame이 갖는다. 이는 ko 자산 revision 재발급을 동반하므로(profile·frame),
   `content_release bump` 한 번으로 묶어 처리하고 서빙 fingerprint 변경을 그 릴리스에 귀속시킨다.
8. **토큰 추가.** `SUPPORTED_CONTENT_LOCALES = ("ko", "en", "ja")`. 09-19 결정대로 migration 불필요.

## 5. 로딩 체인

```
api-svc user.content_locale
  → POST /v1/me/characters/{characterUid}/chapters/{chapterUid}/session · /v1/runs { locale }
  → chapter_runs.locale (pin, 이후 불변)
  → content.release_chapters (release, characterUid, chapterUid, locale)
  → compiled snapshot[chapter × locale]  ← 공유 자산 + locale 자산
  → writer 프롬프트 조립 (frame·bundle·persona·profile: locale)
  → assessor · settlement · affinity (언어 중립)
```

바뀌는 곳:

- **compiler**: 릴리스 컴파일 시 공유 자산을 한 번, locale 자산을 locale마다 해석해 챕터×locale compiled
  결과를 만든다. §4.2-3 구조 동일성 게이트는 발행 전에 컴파일 결과를 검사한다.
- **`compiled_repository`·`pipeline_cache`**: membership 조회는 `(release, character, chapter, locale)`로
  수행한다. 이후 캐시는 언어별로 선택된 version ID·revision을 사용하므로 언어 간 결과가 섞이지 않는다.
- **`assembly.py`**: frame·bundle 선택이 run의 locale을 따른다. speech level 블록 키가 중립 enum으로 바뀐다.
  유저 이름 주입·관계 문맥 삽입은 그대로다.
- **입력 언어 불일치**: 프롬프트 로직으로 다루지 않는다. 각 언어 frame에 "상대가 다른 언어로 말해도 이 언어로
  답한다" 한 줄을 둔다.
- **assessor**: 지시문은 언어별로 나누지 않는다. 현행 frame의 `assessment` 블록(한국어)을 **그대로 두고**
  모든 locale frame이 byte-identical하게 복사해 갖는다(2026-09-21 결정, §7-1). 이 동일성은 §4.2-3 구조
  동일성 게이트 항목에 포함한다. 대화 원문은 언어 그대로 넣고, 근거 어휘 22종·`turn-assessment-v3` 스키마는
  그대로다. 판정 지시문의 언어 교체(영어화 등)는 이 재설계와 분리된 후속 릴리스로 한다 — 판정은 언어 중립
  구조라 나중에 바꿔도 이 설계에 영향이 없다. `assessment`를 별도 공유 자산으로 분리하는 것도
  `GenerationProfile` 구조 변경을 동반하므로 이번 범위에 넣지 않는다.
- **카탈로그**: `availableLocales`를 membership에서 집계해 내려준다.
- **CLI**: `publish`는 manifest의 모든 locale을 한 릴리스로 발행한다. `verify`는 기본적으로 전체를
  검사하고 `--locale`로 대조 범위를 좁힌다. `bump --locale`은 선택 언어의 체인을 재발급하고 다른 언어의 pointer를 보존한다.

## 6. 불변 조건과 게이트

- **ko 서빙 wire 불변.** §4.2-7 enum 중립화 릴리스를 제외하면 ko 컴파일의 payload hash·서빙 fingerprint가
  바뀌지 않아야 한다. `scripts/freeze_served_wire.py` 재생성 diff 없음으로 증명한다. enum 중립화 릴리스는
  fingerprint 변경을 명시 기록한다.
- `scripts/gate_all.sh`·`scripts/gate_postgres.sh` GREEN.
- 새 언어 발행 시 완전성 게이트 + 구조 동일성 게이트 + 콘텐츠 존재 게이트 셋 모두 통과.

## 7. 미결 — 결정 필요

1. **assessor 지시문 언어.** **→ 닫힘(2026-09-21): 현행 한국어 지시문을 모든 locale에서 그대로 쓴다.**
   영어 단일화는 매력적이지만 ko frame revision과 서빙 fingerprint를 함께 바꾸므로, 이 재설계에서 떼어내
   후속 릴리스로 미룬다. 그때 검증 순서는 (a) ko `turn-assessment-v3` 골든 회귀 없음, (b) `en`·`ja`
   샘플 evidence 추출 정확도다. 새 언어 발행 전에 `en`·`ja` 대화에 대한 한국어 지시문의 추출 정확도를
   eval-svc에서 한 번 보는 것은 권장 사항이지 게이트가 아니다.
2. **09-20 추천 답변의 locale.** 해당 스펙은 "영어 추천은 포함하지 않는다"로 닫혀 있다. locale 자산으로
   편입할지, 당분간 `ko` run에서만 생성할지.
3. **enum 중립화 시점.** **→ 닫힘(2026-09-22): Task 6으로 ko·en 자산을 새 revision으로 발급했다.**
   기존 pinned revision의 출력과 한국어 assessor는 보존했다. 실제 일본어 콘텐츠 발행은 후속이다.

## 8. 실행 순서 (제안)

1. pointer manifest v2 + compiler locale 해석 + 캐릭터 membership migration + 발행 게이트.
2. 카탈로그 `availableLocales` + 내부 API 문서 갱신.
3. `en` 자산 정식 revision화 후 disposable DB에서 발행·run 생성 검증.
4. `ja` 토큰 추가. 실제 일본어 콘텐츠 저작·발행은 후속 작업이며 현재는 `409`로 응답한다.
5. speech level enum 중립화 + 새 자산 발급. 기존 pinned revision의 출력과 assessor 한국어 지시문은 보존한다.
