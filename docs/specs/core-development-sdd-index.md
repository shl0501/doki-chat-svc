# Core Development SDD Index

- 상위 SSOT: `relationship-quest-character-chat-prd.md` Draft v0.19
- 대상: Track A — Core Validation
- 원칙: 아래 순서로 계약을 고정하고 C1 구현을 시작한다.

| 순서 | 문서 | 상태 | 주요 책임 |
|---:|---|---|---|
| 1 | `01-core-first-meeting-chapter-and-judge-sdd-v1.md` | Legacy combined baseline v1.6 | Golden v1~v4의 ChapterJudge·offer pacing 재현 |
| 2 | `02-core-reason-magnitude-evidence-ledger-sdd-v1.md` | Active domain baseline v1.3 | split assessor가 재사용하는 reason·magnitude·cap·감쇠·blocker |
| 3 | `03-persona-author-scaffold-local-prompt-bundle-sdd-v1.md` | Legacy combined prompt baseline v1 | 재사용할 PersonaSpec·작가 프레임과 과거 wire |
| 4 | `04-core-turn-proposal-outcome-dialogue-validator-sdd-v1.md` | Legacy combined output baseline v1 | 과거 결합 schema·validator·repair |
| 5 | `05-seed-golden-dataset-core-proof-evaluation-sdd-v1.md` | Legacy Golden v1~v4 운영 기준 v1.5 | 과거 dataset·Langfuse 실행 재현 |
| 6 | `06-split-dialogue-async-assessment-final-settlement-sdd-v1.md` | Draft v1.7 · 대표 live 검증 기준 | split prompt/model, Golden v5, ordered projector, settlement barrier, Langfuse live runner |
| 7 | `07-chapter-contract-generalization-first-date-runtime-sdd-v1.md` | Draft v1.1 · 로컬 replay 검증 기준(live는 Phase D) | `ChapterContract`/게이트 표 일반화, 라우터 레지스트리, persona ByStage(r4), 챕터 2 `FIRST_DATE_MUSICAL` beat·정산 stub runtime |
| 8 | `08-some-date-yajang-runtime-sdd-v1.md` | Draft v1.1 | 챕터 3 야장 계약 슬롯, 일반화 2건 |
| 9 | `09-affinity-progression-vocab-v3-parallel-assessor-sdd-v1.md` | Draft v1.0 · 미구현 | 공략도 진행도(evidence 원장 위 결정론 누적기)·readiness 게이트 교체, 어휘 v3(22종)·assessor 스키마 v2, 턴 DTO `affinity`/`reaction`, writer와 병렬인 assessor, api-svc 경계(ADR-0017) |

## 의존 순서

```text
01 Chapter & Judge
 ├─ 02 Reason & Evidence
 ├─ 03 Persona & Prompt
 └─ 04 Output Contract
       └─ 05 Seed Golden & Evaluation
             └─ 06 Split Runtime & Final Settlement
                   └─ 07 Chapter Contract Generalization & First-Date Runtime
                         └─ 08 Some-Date Yajang Runtime
                               └─ 09 Affinity Progression · Vocab v3 · Parallel Assessor
```

현재 C1 baseline의 결합형 dialogue+assessment replay와 Golden v1~v4는 회귀 증거로 보존한다.
문서 6은 새 정본인 사용자 주도 terminal proposal, 비동기 assessment와 final settlement를
정의하며, 새 versioned runtime이 검증될 때까지 과거 artifact의 의미를 소급 변경하지 않는다.

Langfuse trace·prompt mirror·DEV dataset experiment는 Core evaluation evidence 기반으로 먼저
구현했다. PostgreSQL, 다중 챕터, 기억, encounter와 Presentation 관련 SDD는 Core Proof `GO`
이후에 작성한다.
