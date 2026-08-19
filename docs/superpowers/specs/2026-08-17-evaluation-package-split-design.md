# 평가 하네스 패키지 분리 — `relationship-quest-eval` workspace 분리

- 작성일: 2026-08-17
- 상태: 구현 완료 (2026-08-17, 결과는 §15 아래)
- 전제 코드: `main` @ `32f8a9b`
- 선행: `docs/superpowers/specs/2026-08-15-hexagonal-package-alignment-design.md`
  (§16 패키지 표는 이 문서로 개정된다 — evaluation·legacy가 서빙 distribution 밖으로 나간다)
- 후속: 2차 "evaluator 개선"(re-pin 사이클, 사람 라벨, r5 wire Golden 확충)은 이 분리가
  끝난 뒤 별도 스펙으로 진행한다. 사람 라벨링은 코드와 무관하므로 이 사이클과 병렬로 시작한다.

## 1. 목표

chat-svc는 배포용 서비스다. 그런데 배포 이미지(`docker/chat-svc.Dockerfile`)가 `src` 전체와
`data` 전체를 복사해, 평가 하네스(`src/relationship_quest_chat/evaluation`, 30.5k LOC — 서빙
26.5k LOC보다 크다), 평가 데이터셋 42개(`data/evaluation`, 3.1M), judge 정본
(`data/evaluators`), `relationship-quest-eval` 엔트리포인트가 통째로 프로덕션 이미지에 들어간다.
테스트도 1778건 중 ~629건이 평가 코드 테스트라 배포 게이트와 섞여 있다.

한 줄: **평가 하네스는 같은 repo에 두되(white-box 결속이 신뢰의 근거), 배포 단위·테스트
레인·환경에서는 서빙과 분리한다.**

같은 repo에 두는 이유(다른 repo로 나누지 않는 이유):

- 하네스는 서빙과 **같은** `SplitPromptCompiler`로 프롬프트를 재컴파일해 `promptHash`를
  대조하고, **같은** `ChapterRuntime`·`RelationshipRuleSet`으로 assessment를 재생해 정산을 다시
  만든다. 보정 결과는 effective evaluator digest(입력 직렬화·프롬프트·scorer 코드 바이트)에
  묶인다. 다른 repo·다른 버전이면 "무엇을 평가했는가"가 뒤바뀌는 실패 클래스가 새로 생긴다.
- 서빙↔평가 정합을 고정하는 테스트(response_context parity, hex 경계, 콘텐츠 계약)가 한
  트리에서 한 커밋에 같이 깨져야 한다.

## 2. 확정 결정

1. **이동 범위 = `evaluation/` + `legacy/`.** `legacy/`(결합형 Core 보존 구역)는 서빙 import 0,
   평가의 은퇴 러너(`live.py`/`chapter_live.py`)만 import한다. 같이 옮긴다.
2. **평가 데이터는 제자리.** `data/evaluation/`, `data/evaluators/`, `data/models/`의 judge·벤더
   A/B config는 경로 불변. 이미지에서만 제외한다(문서 47편·manifest·테스트 참조 보존).
3. **CI 레인은 명령·스크립트 수준.** repo에 CI 워크플로가 없고 게이트는 수동 pytest/ruff다.
   두 레인을 스크립트와 CLAUDE.md·README에 고정하고, 외부 CI가 생기면 그대로 옮긴다.
4. **환경 분리는 규약 1페이지 + `.env.eval` 로드까지.** 별도 Langfuse 프로젝트 생성·mirror
   재등록은 2차(re-pin 사이클)로 미룬다.
5. **평가 테스트는 eval 패키지 자기 `tests/`로 이동.** 규칙: *서빙 `tests/`는 eval을 import하지
   않는다. eval tests는 서빙을 import해도 된다.*
6. **패키징 = uv workspace 멤버 + 루트 dev 그룹 의존.** (아래 §4)
7. **호환 shim 없음.** `relationship_quest_chat.evaluation` / `.legacy` 별칭을 서빙 패키지에
   남기면 분리 목적이 무너진다. 하드 컷이며 hex 경계 테스트의 alias-gone 목록에 두 이름을
   추가해 재도입을 막는다.

## 3. 목표 레이아웃

```text
relationship-quest-chat/                 # 루트 = 서빙 distribution (이름·버전 불변)
├─ pyproject.toml                        # + [tool.uv.workspace] members = ["packages/*"]
│                                        # + [dependency-groups] dev += relationship-quest-eval (workspace)
│                                        # − [project.scripts] relationship-quest-eval 제거
│                                        # + [tool.pytest.ini_options] pythonpath = ["src", "."]
├─ src/relationship_quest_chat/          # evaluation/, legacy/ 사라짐 — 나머지 불변
├─ tests/                                # 서빙 테스트만 (relationship_quest_eval import 0)
│   ├─ conftest.py                       # pg fixture만 유지
│   └─ support/                          # 서빙 테스트 공용 헬퍼 (make_pass_archive 등)
├─ packages/relationship-quest-eval/
│   ├─ pyproject.toml                    # name = relationship-quest-eval, dependencies = [relationship-quest-chat]
│   │                                    # [tool.uv.sources] relationship-quest-chat = { workspace = true }
│   │                                    # [project.scripts] relationship-quest-eval = relationship_quest_eval.cli:main
│   ├─ src/relationship_quest_eval/      # ← 구 evaluation/ (observability/ 포함) + legacy/
│   │   ├─ paths.py                      # repo_root() · eval_package_root() 단일 해석점
│   │   ├─ legacy/                       # ← 구 relationship_quest_chat.legacy
│   │   ├─ observability/                # 그대로
│   │   └─ testing/                      # eval 테스트 공용 헬퍼 (설치되는 모듈)
│   └─ tests/                            # eval 테스트 + legacy 테스트 + parity 테스트 + conftest.py (no __init__.py)
├─ data/                                 # 위치 불변
├─ scripts/gate_serving.sh · gate_evaluation.sh · gate_all.sh
├─ docker/chat-svc.Dockerfile            # 빌드 스테이지에 packages/*/pyproject.toml만 COPY
└─ .dockerignore                         # + packages/*/src, packages/*/tests, data/evaluation, data/evaluators
```

## 4. 패키징

- 루트 `pyproject.toml`: `[tool.uv.workspace] members = ["packages/*"]`; `[dependency-groups]
  dev`에 `relationship-quest-eval` 추가, `[tool.uv.sources] relationship-quest-eval = { workspace = true }`.
- 멤버 `packages/relationship-quest-eval/pyproject.toml`: setuptools `src/` layout,
  `dependencies = ["relationship-quest-chat"]`, `[tool.uv.sources] relationship-quest-chat = { workspace = true }`.
- 개발자의 `uv sync`(dev 포함 기본값)는 서빙 + eval 둘 다 editable 설치 — 개발 경험 불변.
- Dockerfile은 이미 `uv sync --frozen --no-dev` → eval은 dev 그룹이므로 자동 제외.
  `--no-editable`로 빌드되는 서빙 wheel은 `src/relationship_quest_chat`만 담으므로
  evaluation·legacy는 구조적으로 부재. **실제 구현(Task 7)**: `.dockerignore`가
  `packages/*/src`·`packages/*/tests`를 무시하고, 빌드 스테이지는 `COPY
  packages/relationship-quest-eval/pyproject.toml
  packages/relationship-quest-eval/pyproject.toml`로 멤버 pyproject 하나만 명시 COPY한다
  (음의 패턴 `!packages/*/pyproject.toml`이 아니라 소스·테스트만 무시하고 pyproject는 원래
  무시 대상이 아니므로 명시 COPY로 충분하다 — 결과는 동일: workspace 해석에 멤버 pyproject가
  있고 소스는 없다). 런타임 스테이지는 `/opt/rqc-venv` + `src`만 복사하므로 eval 소스는
  어차피 들어가지 않는다.
- lockfile 1개(`uv.lock`), 명령 1개(`uv sync`).
- eval 전용 서드파티 의존은 현재 없다(langfuse·openai는 서빙도 쓴다). 이번 분리의 이득은
  코드·데이터·엔트리포인트 부재와 레인 분리이지 의존성 축소가 아니다.

검토한 대안과 기각 이유: 루트 optional extra(`relationship-quest-chat[eval]`)는 루트→eval→루트
순환 의존과 `--extra` 기억 부담; 독립 프로젝트(별도 `uv.lock`)는 lockfile 2개·드리프트로 repo
분리의 단점을 절반 다시 들여온다.

## 5. 코드 이동·rename 규칙 (기계적, 의미 변경 0)

| 원본 | 대상 |
|---|---|
| `src/relationship_quest_chat/evaluation/**` | `packages/relationship-quest-eval/src/relationship_quest_eval/**` (하위 구조·`observability/` 그대로) |
| `src/relationship_quest_chat/legacy/**` | `packages/relationship-quest-eval/src/relationship_quest_eval/legacy/**` |
| import `relationship_quest_chat.evaluation.X` | `relationship_quest_eval.X` |
| import `relationship_quest_chat.legacy.X` | `relationship_quest_eval.legacy.X` |
| `[project.scripts] relationship-quest-eval` (루트) | eval 패키지 pyproject, 대상 `relationship_quest_eval.cli:main` |

- `git mv`로 옮겨 이력을 보존한다. 파일 내용 변경은 import 경로와 §6의 root 해석뿐이다.
- 서빙 트리(`src/relationship_quest_chat`)의 변경은 **삭제뿐** — 로직 diff 0.
  `application/run_support.py`의 "evaluation을 import하지 말라" 주석 문구만 새 이름으로 갱신.
- `domain/chapter/judge.py`(ChapterJudge, 결합형 시절 도메인)처럼 legacy만 쓰는 도메인 모듈은
  **이번에 건드리지 않는다.** 도메인 정리는 별도 사이클(§13 범위 밖에 기록).

## 6. repo-root 해석 단일화

현재 `evaluation/` 안에서 `Path(__file__).parents[3]`으로 repo 루트를 잡는 곳이 15군데다
(`cli.py` 9, `split_golden_loader.py`, `modular_golden.py`, `response_contract_judge.py`,
`judge_evaluators.py`, `causal_challenge_loader.py`, `completion_model_identity_policy.py`).
패키지가 `packages/relationship-quest-eval/src/relationship_quest_eval/`로 내려가면 전부 틀린
경로를 가리킨다.

- 새 모듈 `relationship_quest_eval/paths.py`:
  - `repo_root()`: `RQC_REPO_ROOT` env가 있으면 그것, 없으면 `__file__`에서 위로 올라가며
    `pyproject.toml`에 `name = "relationship-quest-chat"`이 있는 디렉터리를 찾는다. 못 찾으면
    명확한 오류.
  - `eval_package_root()`: eval 패키지 루트(`packages/relationship-quest-eval`).
- 15군데를 전부 `repo_root()`로 교체한다. `data/`, `.env`, `data/evaluators`, `data/evaluation`
  참조가 여기에 걸린다. 이동 직후 `grep -rn "parents\[" packages/relationship-quest-eval/src`가
  허용하는 잔존은 `relationship_quest_eval/paths.py` 자기 자신 안(해석점 구현 그 자체,
  `eval_package_root()`의 `parents[2]`)뿐이어야 한다. `response_contract_judge.py:165`는
  Task 3에서 컴포넌트별 상대 경로 대신 `repo_root()` 호출로 전환됐다(§15 실행 결과 참조).

## 7. hex 경계 테스트 갱신 (`tests/test_hexagonal_boundaries.py`)

- application/domain/ports/adapters의 "evaluation·legacy 금지" 규칙은 이름을
  `relationship_quest_eval*`로 바꾸어 **유지**한다(개발 환경에서는 설치돼 있으므로 서빙이
  import하면 여전히 실패해야 한다).
- `SRC/evaluation/observability/__init__.py` 존재 단언 → eval 테스트로 이동
  (`packages/.../src/relationship_quest_eval/observability/__init__.py`).
- alias-gone 목록에 `relationship_quest_chat.evaluation`, `relationship_quest_chat.legacy` 추가.
- **신규 가드**: 루트 `tests/**`가 `relationship_quest_eval`을 import하지 않는다(정적 스캔).
  배포 게이트가 eval 미설치 환경에서도 도는 것을 테스트로 고정한다.

## 8. 테스트 분할

규칙 한 줄: *서빙 `tests/`는 eval을 import하지 않는다. eval tests는 서빙을 import해도 된다.*

- 이동 대상 = `relationship_quest_chat.evaluation` 또는 `.legacy`를 import하는 파일 전부:
  eval 60파일 + legacy 전용 4파일(`test_replay`, `test_chapter_judge`, `test_author_turn_generator`,
  `test_in_memory_repository`) → `packages/relationship-quest-eval/tests/`.
- 서빙 테스트 안의 eval 의존 조각만 분리해 옮긴다:
  - `test_poc_live_generation.py`의 parity 3건(`test_response_context_matches_evaluation_source_ch{1,2,3}`)
    → eval 테스트 파일로.
  - `test_poc_generation.py`의 r5 arm 비교(`evaluation_cli._r5_chapter_arm_context` 사용부) → eval 테스트로.
  - `make_pass_archive` 등 서빙 헬퍼는 `tests/support/`로 추출해 `chapter_unlock`·carryover
    테스트가 eval 없이 import한다.
- eval 테스트 디렉터리는 **`__init__.py` 없음** — 루트 `tests` 패키지와 이름이 충돌하지
  않게(pytest prepend 모드에서 basedir 삽입). eval 테스트끼리 공유하던 헬퍼
  (`test_langfuse_split_prompt_gateway`, `test_cross_chapter_live`, `test_r5_langfuse_gateway`에서
  import되던 것)는 설치 모듈 `relationship_quest_eval.testing`으로 추출한다.
- 서빙 쪽 공용 헬퍼(`tests.content_contracts`, `tests.support.*`)는 루트 pytest
  `pythonpath = ["src", "."]`로 eval 테스트에서도 import 가능하다.
- conftest 분리: 루트 conftest는 pg fixture(`pg_engine`·`pg_clean`·`pg_content_clean`)만 유지.
  `external_call_sentinel`·`passing_proposals`·`hold_proposals`(legacy CoreTurnProposal 픽스처,
  사용처가 전부 이동 대상)는 eval conftest로.
- 루트 `testpaths = ["tests"]` 유지 → `uv run pytest`만 치면 **서빙 게이트**. eval 레인은
  `uv run pytest packages/relationship-quest-eval/tests`. 두 레인은 한 pytest 세션에서 섞지 않는다
  (스크립트가 순차 실행).
- 완료 조건: 두 레인 합계 = 현재 1778 passed / 158 skipped(+ §7 신규 가드 테스트 수).

## 9. 레인과 스크립트

| 레인 | 명령 | 스크립트 |
|---|---|---|
| 배포 게이트 | `uv run ruff check .` + `uv run pytest -q` (= `tests/`만) | `scripts/gate_serving.sh` |
| 평가 레인 | `uv run pytest -q packages/relationship-quest-eval/tests` + 네트워크 0 검증 2개: `relationship-quest-eval validate-split-chapter-dataset --dataset data/evaluation/core-split-chapter-golden-v5.3.1`, `relationship-quest-eval validate-causal-challenge --dataset data/evaluation/character-chat-causal-challenge-v1.0.0` | `scripts/gate_evaluation.sh` |
| 전체(로컬 기본) | 위 둘 순차 | `scripts/gate_all.sh` |

CLAUDE.md §6·§11의 "작업 재개 시 먼저 실행" 블록을 이 셋으로 갱신한다. Dockerfile은 게이트
스크립트를 부르지 않는다(빌드는 지금처럼 `uv sync --no-dev`).

## 10. 이미지 (`docker/chat-svc.Dockerfile`, `.dockerignore`)

- `.dockerignore` 추가(실제 구현): `packages/*/src`, `packages/*/tests`, `data/evaluation`,
  `data/evaluators` — 소스·테스트 트리만 무시하고 pyproject는 애초에 무시 대상이 아니다.
- Dockerfile 빌드 스테이지(실제 구현): `COPY pyproject.toml uv.lock README.md ./` 다음에
  `COPY packages/relationship-quest-eval/pyproject.toml
  packages/relationship-quest-eval/pyproject.toml`로 멤버 pyproject를 명시 COPY(음의 패턴
  없음). 나머지 불변.
- 검증(완료 조건): 빌드한 이미지 안에서
  - `python -c "import relationship_quest_eval"` → ImportError
  - `command -v relationship-quest-eval` → 부재
  - `/app/data/evaluation`, `/app/data/evaluators` → 부재
  - `relationship-quest-chat-api --help`류 기존 엔트리포인트 정상
- 알려진 잔여물: `data/models/`의 judge·벤더 A/B 모델 config는 콘텐츠 publish가 읽는
  디렉터리라 이번엔 이동하지 않는다(2차 후보로 기록).

## 11. 환경·Langfuse 규약 (`docs/evaluations/evaluation-environment-policy.md`, 1페이지)

1. 평가 실행은 `.env.eval`을 쓴다 — 자체 Langfuse 프로젝트 키(`environment=evaluation`), 자체
   provider 키·예산. 서빙 `RQC_DATABASE_URL`·prod Langfuse 프로젝트에 붙지 않는다.
2. eval CLI의 dotenv 로드(현 `cli.py`의 `load_dotenv(<repo>/.env)`)를 **`.env.eval` 우선, 없으면
   `.env` + 경고**로 바꾼다(1차). 강제(없으면 오류)는 별도 Langfuse 프로젝트가 실제로 생기는
   2차 re-pin 사이클에서.
3. `.env.eval.example` 추가. `.dockerignore`의 `.env*` 규칙이 이미 덮는다.
4. release-gate artifact 정본 = `character_eval_release`의 결정(`PROMOTE/HOLD/REJECT` + 사유)을
   `evaluation-runs/<run>/release-decision.json`으로 기록하는 것으로 **지명만** 한다. 소비자
   (배포 파이프라인)는 2차 이후.

## 12. 문서 갱신 범위

*살아 있는 문서만* 갱신하고, 역사 문서(평가 일지 47편·과거 스펙)의 옛 경로는 그 시점의 사실이므로
손대지 않는다.

- CLAUDE.md: §5 파일 목록의 `src/relationship_quest_chat/evaluation/...`·`legacy/` 경로, §6/§11
  명령, §9에 "eval 패키지 분리" 함정 1줄(서빙 tests는 eval을 import하지 않는다 / `uv run pytest`는
  서빙 레인만), §8 hex 절에 "evaluation·legacy는 `relationship-quest-eval` distribution" 추가.
- README: 실행·평가 명령.
- `docs/superpowers/specs/2026-08-15-hexagonal-package-alignment-design.md` §16 패키지 표에 개정
  각주(evaluation/legacy → 별도 distribution, 2026-08-17, 이 문서 링크).
- `docs/evaluations/evaluation-criteria-and-langfuse-runbook.md` §8 "설정·실행 순서"의 명령.
- 이 스펙의 §16 옛 경로 매핑 표가 독자의 대조표다.

## 13. 범위 밖 (기록)

- 별도 Langfuse 프로젝트 생성·prompt/dataset mirror·score config·큐 재등록 → 2차 re-pin 사이클.
- `data/evaluation`·`data/evaluators`·judge 모델 config의 eval 패키지 아래 이동.
- `domain/chapter/judge.py` 등 legacy만 쓰는 도메인 모듈 정리, `legacy/` 자체 삭제.
- 은퇴 러너(`run-live`/`run-chapter-live`, `live.py`/`chapter_live.py`) 삭제.
- 외부 CI 워크플로 작성, release-decision 소비자.
- evaluator 개선 전반(re-pin, 사람 라벨 계측, r5 wire Golden 확충, judge v2 측정).

## 14. 마이그레이션 순서 (한 브랜치, 단계별 커밋)

1. workspace 뼈대: `packages/relationship-quest-eval/pyproject.toml`(빈 패키지), 루트 pyproject
   workspace·dev 그룹·`pythonpath`, `uv lock`. 코드 이동 없음 → 전체 테스트 통과 확인.
2. `git mv` evaluation → eval 패키지, import rename(sed + ruff — `src`와 루트 `tests`의 import
   문 전부), `paths.py` 도입·15군데 교체, 스크립트 엔트리 이동. 테스트 파일은 아직 루트에 둔
   채(import 경로만 바뀐 상태) 전체 통과 확인.
3. `git mv` legacy → eval 패키지, rename.
4. 테스트 분할: 이동 대상 64파일 + parity·arm 조각 이동, `tests/support/`·
   `relationship_quest_eval.testing` 추출, conftest 분리. 두 레인 합계 검증.
5. hex 경계 테스트 갱신 + 신규 가드(서빙 tests가 eval 미import) + alias-gone 목록.
6. Dockerfile·`.dockerignore` 갱신 → 이미지 빌드·§10 부재 검증.
7. 스크립트 3개, `.env.eval` 로드, 규약 문서, CLAUDE.md/README/hex §16/runbook §8 갱신.
8. 최종: 두 레인 + ruff + 이미지 검증 + `git diff --stat main -- src/relationship_quest_chat`이
   삭제(와 주석 문구)만 보이는지 확인.

## 15. 완료 기준

- 서빙 이미지에 eval 코드·데이터·엔트리포인트 없음(§10 검증 셋).
- 두 레인 합계 = 이전 전체 수치(1778 passed / 158 skipped + 신규 가드) · ruff clean(작성 시점
  기준 수치. 실행 시점 `main` 기준 수치는 1802 passed / 161 skipped — §15 실행 결과 참조).
- `src/relationship_quest_chat` 로직 diff 0(삭제와 주석 문구만).
- 서빙 `tests/`가 eval을 import하지 않음(§7 가드 통과).
- `grep parents\[` 잔존 0건 — `paths.py` 내부(해석점 자체) 2건 제외, §15 실행 결과 참조.
- CLAUDE.md·README·hex §16·runbook §8·규약 문서 갱신 완료.

### 실행 결과 (2026-08-17)

커밋 범위 `cd2e744..c006a73`(`..`는 `cd2e744` 제외, 13 커밋 — `git log --oneline
cd2e744..c006a73 | wc -l` = 13, `worktree-eval-package-split` @ base `main`
`e79f638`)로 §14 8단계까지 실행했다. `scripts/gate_all.sh` 전체 재실행 결과:

- **배포 게이트**(`scripts/gate_serving.sh` = `uv run ruff check .` + `uv run pytest -q`):
  `ruff check .` → `All checks passed!`. `pytest -q` → **983 passed, 161 skipped**.
- **평가 레인**(`scripts/gate_evaluation.sh`): `pytest -q packages/relationship-quest-eval/tests`
  → **826 passed**(skip 0) + `validate-split-chapter-dataset`·`validate-causal-challenge` 네트워크 0
  검증 2건 통과 → `evaluation lane: OK`.
- **합계**: 983 + 826 = **1809 passed**, skipped **161** — 분리 전 기준(1802 passed / 161
  skipped) + 신규 가드 7건(paths 테스트 6 + hex 신규 가드
  `test_serving_tests_do_not_import_evaluation_package` 1)과 정확히 일치.
- **`git diff --stat main -- src/relationship_quest_chat`**: 64 files changed, 2
  insertions(+), 31127 deletions(-) — evaluation/legacy 62개 파일 순수 삭제 + 아래 §"이탈
  기록 (1)" 두 파일의 주석 1줄씩.
- **`grep -rn "parents\[" packages/relationship-quest-eval/src`**: 2건, 전부
  `relationship_quest_eval/paths.py` 안(1건은 docstring 설명문, 1건은 `eval_package_root()`의
  실제 구현 `Path(__file__).resolve().parents[2]`) — 단일 해석점 자체의 구현이므로 허용 범위
  안이다. 설계 승인 시점 §6 원안이 열어 둔 예외(`response_contract_judge.py:165`)는 Task 3에서
  `repo_root()` 호출로 대체돼 사라졌다(외부 잔존 0, 해석점 내부 구현만 2건). 이번 개정에서
  §6·§15 완료 기준 문구를 이 실측에 맞춰 갱신했다.
- **`grep -rn "relationship_quest_chat.evaluation\|relationship_quest_chat.legacy" src packages
  tests --include='*.py'`**: `tests/test_hexagonal_boundaries.py`의 alias-gone 리스트
  literal 2줄뿐.
- **Docker 이미지**(`docker build -f docker/chat-svc.Dockerfile -t rqc-chat:split-check .`):
  빌드 성공. 컨테이너 안에서
  - `python -c "import relationship_quest_eval"` → `ModuleNotFoundError`, `exit=1`
  - `command -v relationship-quest-eval` → `exit=127`(부재)
  - `/app/data/evaluation`, `/app/data/evaluators` → 둘 다 부재(`test -d` exit=1)
  - `relationship-quest-chat-api --help` → 정상 동작
  - (알려진 잔존, §10) `/app/data/models/`에 judge 벤더 config
    (`response-contract-judge-openai-gpt-5-6-luna-low-defaulttemp-4k-v1.json`) 존재 — 설계상
    이번 사이클 범위 밖.

**이탈 기록 (1) — 서빙 트리 텍스트 변경 2건(로직 diff 아님)**: `git diff --stat main --
src/relationship_quest_chat`는 삭제 외에 정확히 두 파일에서 각 1줄 변경을 보인다.

  - `src/relationship_quest_chat/application/run_support.py`: 주석
    `` `relationship_quest_chat.evaluation.*` `` → `` `relationship_quest_eval.*` ``.
  - `src/relationship_quest_chat/adapters/storage/__init__.py`: docstring 포인터
    `` relationship_quest_chat.legacy.in_memory `` → `` relationship_quest_eval.legacy.in_memory ``.

  둘 다 §5가 예고한 "주석 문구만 새 이름으로 갱신"에 해당하는 포인터 텍스트 교정이며 로직
  변경은 없다. 완료 기준의 "로직 diff 0(삭제와 주석 문구만)"과 일치한다.

**이탈 기록 (2) — `.dockerignore`/Dockerfile 표기**: §4·§10 원문의
`packages/**` + `!packages/*/pyproject.toml` / `COPY packages ./packages` 서술은 실제로는
`packages/*/src` + `packages/*/tests` ignore와 `COPY
packages/relationship-quest-eval/pyproject.toml packages/relationship-quest-eval/pyproject.toml`
명시 COPY로 구현됐다(음의 패턴 없이 같은 결과). 본 개정에서 §4·§10 본문을 실제 구현으로
갱신했다.

§12가 지정한 `docs/superpowers/specs/2026-08-15-hexagonal-package-alignment-design.md`
§16 개정 각주는 `c006a73`에 이미 포함돼 있음을 확인했다(403행, "개정 (2026-08-17)").

### 최종 리뷰 수정 (2026-08-17, 2차 — HEAD `8e0d606` 기준)

전체 브랜치 리뷰에서 나온 항목을 한 파도로 반영했다.

- **F1 — 서빙 전용 테스트를 배포 게이트로 환원**:
  `packages/relationship-quest-eval/tests/test_legacy_path_retired.py`의 9개 중
  `evaluation_cli.main`을 부르는 `test_run_live_command_is_retired` 1개만 남기고(파일도
  `test_retired_live_commands.py`로 개명), `data/`·`relationship_quest_chat`만 쓰는 나머지
  8개(quest-v1 거절·rehydrate pin 거절·worker `_pins`·catalog 생략·챕터 진행·
  `SplitPromptCompiler()` 가드·contract 게이트·legacy fallback import 금지)는
  `tests/test_legacy_path_retired.py`로 되돌렸다. `test_first_date_replay.py`의
  beat-resolution 경계 테스트 2개
  (`test_beat_boundary_turn_four_option_selected_is_included_in_selection_window`,
  `test_beat_resolution_ignores_new_option_selected_for_a_different_candidate`)도 같은
  이유로 `tests/test_first_date_beat_resolution.py`로 옮겼다 — Golden dataset도 eval import도
  필요 없는 순수 `ChapterRuntime` 테스트였다.
- **F2 — 머지 후 stale `__pycache__` 방지**: `tests/test_hexagonal_boundaries.py`의
  `not (SRC / "evaluation").exists()`·`not (SRC / "legacy").exists()`·
  `find_spec(...) is None` 단언에 힌트 메시지를 추가했다(단언 자체는 완화하지 않음).
  CLAUDE.md §9-21에도 정리 명령 한 줄을 추가했다.
- **F3 — 주석 포인터 정정**: `run_support.py`의 parity 테스트 경로 주석을
  `tests/test_poc_live_generation.py` → `packages/relationship-quest-eval/tests/
  test_response_context_parity.py`로 갱신했다(§7이 이미 예고한 이동을 주석이 못 따라간 것).
- **F4/F7 — §7의 `EVAL_SRC` 양성 단언 분리**: `test_adapters_observability_package_is_gone`과
  구 `test_legacy_package_holds_the_combined_runtime`(→ `test_legacy_package_left_the_serving_tree`
  로 개명, 음성 단언만 유지)이 갖고 있던 `EVAL_SRC` 양성 존재 확인 2건을
  `packages/relationship-quest-eval/tests/test_package_layout.py`(신규, `eval_package_root()`
  사용)로 옮겨 배포 게이트가 eval 소스 트리를 더 이상 들여다보지 않는다. 같은 파일에 eval
  `tests/` 디렉터리가 패키지가 아님을 고정하는 가드(`test_eval_tests_directory_is_not_a_package`)
  도 추가했다. 루트 hex 테스트 수는 19개로 불변.
- **갱신된 레인 수치**: 배포 게이트 **993 passed, 161 skipped**, 평가 레인 **819 passed** →
  합계 **1812 passed, 161 skipped**(분리 전 기준 1802 + 이 브랜치가 추가한 10건: 최초 7건 +
  이번 F4/F7 신규 가드 3건). `scripts/gate_all.sh`와 `uv run pytest -q
  tests/test_hexagonal_boundaries.py`(19 passed)로 재확인했다.

## 16. 옛 경로 → 새 경로 매핑 (역사 문서 대조용)

| 옛 | 새 |
|---|---|
| `src/relationship_quest_chat/evaluation/<x>.py` | `packages/relationship-quest-eval/src/relationship_quest_eval/<x>.py` |
| `src/relationship_quest_chat/evaluation/observability/<x>.py` | `packages/relationship-quest-eval/src/relationship_quest_eval/observability/<x>.py` |
| `src/relationship_quest_chat/legacy/<x>.py` | `packages/relationship-quest-eval/src/relationship_quest_eval/legacy/<x>.py` |
| `relationship_quest_chat.evaluation.<mod>` | `relationship_quest_eval.<mod>` |
| `relationship_quest_chat.legacy.<mod>` | `relationship_quest_eval.legacy.<mod>` |
| `tests/test_<eval>.py` (eval·legacy import) | `packages/relationship-quest-eval/tests/test_<eval>.py` |
| `uv run relationship-quest-eval …` | 불변(엔트리포인트 이름 동일, eval 패키지가 제공) |
| `uv run pytest -q` (전체) | `uv run pytest -q`(서빙) + `uv run pytest -q packages/relationship-quest-eval/tests`(평가) 또는 `scripts/gate_all.sh` |
| `data/evaluation/**`, `data/evaluators/**` | 불변 |

**2026-08-19 legacy-prompting-extraction 사이클 추가분** (정본
`docs/superpowers/specs/2026-08-19-legacy-prompting-extraction-design.md` — 서빙
`domain/prompting/`에 남아 있던 결합형 PromptIR 파이프라인과 r3/r4 flat persona 컴파일
분기를 이 사이클이 같은 원칙으로 eval `legacy/`로 이관했다):

| 옛 | 새 |
|---|---|
| `src/relationship_quest_chat/domain/prompting/frames.py` | `packages/relationship-quest-eval/src/relationship_quest_eval/legacy/frames.py` |
| `src/relationship_quest_chat/domain/prompting/builder.py` | `packages/relationship-quest-eval/src/relationship_quest_eval/legacy/prompt_builder.py` |
| `src/relationship_quest_chat/domain/prompting/compiler.py`(단 `hash_messages`는 `domain/prompting/hashing.py`로 서빙 잔류) | `packages/relationship-quest-eval/src/relationship_quest_eval/legacy/prompt_compiler.py` |
| `src/relationship_quest_chat/domain/prompting/policy.py::BehaviorPolicyCompiler` | `packages/relationship-quest-eval/src/relationship_quest_eval/legacy/behavior_policy.py` |
| `src/relationship_quest_chat/domain/prompting/models.py::{PromptBundle,PromptBuildInput,PromptIR,CompiledPrompt}` | `packages/relationship-quest-eval/src/relationship_quest_eval/legacy/prompt_models.py` |
| `src/relationship_quest_chat/adapters/content/local_registries.py::LocalPromptRegistry` | `packages/relationship-quest-eval/src/relationship_quest_eval/legacy/local_prompt_registry.py` |
| `src/relationship_quest_chat/domain/prompting/split.py`의 legacy(r3/r4) 갈래·상수·텍스트 빌더 | `packages/relationship-quest-eval/src/relationship_quest_eval/legacy/split_compiler.py`(`LegacySplitPromptCompiler`) |
| `tests/test_prompt_compiler.py`, `tests/test_prompt_frames.py`, `tests/test_prompt_golden_wire.py`, `tests/test_some_date_stub_pipeline.py`, `tests/test_split_prompting.py`/`test_assessor_v3_prompt.py`/`test_split_generation.py`/`test_modular_split_prompting.py`의 legacy 절반 | `packages/relationship-quest-eval/tests/legacy_prompting/…` |
| `tests/fixtures/prompt_golden/`, `tests/fixtures/prompt_hashes/legacy-r4.json` | `packages/relationship-quest-eval/tests/fixtures/…` |

## 17. 리스크와 대응

- `parents[3]` 잔존 → §6의 grep 0건을 4단계 완료 조건에 포함.
- 루트 `tests`와 eval 테스트 모듈 이름 충돌 → eval tests에 `__init__.py` 없음 + 두 레인을 한
  pytest 세션에서 섞지 않음.
- Docker에서 workspace 멤버 pyproject 부재로 `uv sync --frozen` 실패 가능 → 빌드 스테이지에
  `packages/*/pyproject.toml`만 COPY. 6단계에서 실빌드로 확인.
- 문서 링크 깨짐 → 살아 있는 문서만 갱신 + §16 매핑 표.
- 2차 작업(re-pin)과의 충돌 → 이 사이클 동안 `evaluation/`에 다른 변경을 넣지 않는다
  (사용자 결정: 여유 있을 때 큰 변화 한 번).
- 커밋은 사용자가 요청할 때만 한다(저장소 규칙).
