# RP 발화 연구: 첫 개발 실험과 사람 평가 자료

2026-09-07. **결론은 HOLD다. 현행 v26을 유지했다.** 새 후보가 더 자연스럽거나 캐릭터답다는 사람 평가 결과는 아직 없다. 이번 작업은 서빙 코드·활성 포인터를 변경하거나 publish하지 않았다.

## 실제 실행 결과

Gemini 3.6 Flash native/minimal, 최대 출력 600토큰, 재시도 0으로 고정했다. 캐릭터 5명 × 챕터 1·2·3·연인 통화의 20개 문맥을 각각 두 번 생성했다. 이 문맥은 기존 개발 자료의 시나리오 틀 10개를 재사용한다. 완전히 독립적인 40개 사례나 새 holdout이 아니다.

| 조건 | 생성 성공 | 평균 문장 수 | 평균 글자 수 | 2~3문장 | 4문장 초과 |
|---|---:|---:|---:|---:|---:|
| 현행 v26 | 40/40 | 2.50 | 64.45 | 36/40 | 1/40 |
| 상황·발화 목적을 쉬운 말로 정의 | 40/40 | 2.90 | 76.40 | 34/40 | 1/40 |
| 같은 취지를 언어학 용어로 정의 | 40/40 | 2.775 | 74.075 | 34/40 | 1/40 |

원문 델타와 완료 텍스트는 120개 모두 일치했다. Judge 호출과 사람 라벨은 각각 0개다. 길이는 자연스러움 점수가 아니므로 이 수치만으로 전체 품질의 승자를 정하지 않는다. 각 arm의 시간 순서를 무작위로 배정하지 않았으므로 지연 차이를 인과 효과로 해석하지 않는다.

## Langfuse에 생성한 자료

기존 chat-svc 루트 `.env`의 개발 프로젝트를 확인하고, 새 데이터셋 이름과 `evaluation` 환경을 사용했다. 운영 DB는 열지 않았다. 비밀값은 결과물에 저장하지 않는다.

- [실험 데이터셋: 40개 입력](https://jp.cloud.langfuse.com/project/cmsahto6g0060ad0k0et9g9ph/datasets/cmtq3iykv0001ad0d40udcg0b)
- [현행 v26 실행](https://jp.cloud.langfuse.com/project/cmsahto6g0060ad0k0et9g9ph/datasets/cmtq3iykv0001ad0d40udcg0b/runs/a23f4a2d-4ab8-4bc3-96c7-42aab611b1fb)
- [쉬운 말 후보 실행](https://jp.cloud.langfuse.com/project/cmsahto6g0060ad0k0et9g9ph/datasets/cmtq3iykv0001ad0d40udcg0b/runs/85a072b6-015b-4e46-ba6d-5561478ab823)
- [언어학 용어 후보 실행](https://jp.cloud.langfuse.com/project/cmsahto6g0060ad0k0et9g9ph/datasets/cmtq3iykv0001ad0d40udcg0b/runs/3413938a-de78-493d-b354-f88fde6570d5)
- [블라인드 사람 평가 데이터셋: 80개 응답 쌍](https://jp.cloud.langfuse.com/project/cmsahto6g0060ad0k0et9g9ph/datasets/cmtq3q3gt000sad0d6wu6o7x1)

실험 입력은 `DRAFT_NOT_HUMAN_VALIDATED`이며 정답 대사 대신 행동 조건을 담는다. 블라인드 자료는 `UNLABELED`이고 원본 trace/observation과 연결했다. 아직 검증된 golden set이라고 부르지 않는다.

사람 평가용 score config 4개를 만들었다. 선호는 `A / B / TIE / BOTH_BAD / UNSURE`, 각 응답의 구어 자연스러움은 1~3, 선택 이유는 텍스트다. 범주 코드의 숫자를 평균 내면 안 된다. 새 annotation queue 생성은 `Maximum number of annotation queues reached on Hobby plan.`으로 거절됐다. 기존 `split-transcript-review` 대기열은 변경하지 않았다.

## 사람 평가 방법

[블라인드 평가 화면](human-review.html)을 브라우저에서 연다. 본인을 구별할 별칭을 입력하고 **이 평가자로 시작하기**를 누른 뒤 문맥과 A/B를 읽고 평가한다. 같은 별칭으로 다시 시작하면 해당 브라우저에 저장한 기록을 불러온다. 평가자별 저장소가 분리되며 다른 별칭으로 전환해도 기존 기록의 평가자를 바꾸지 않는다. 다른 사람이 같은 별칭을 공유하면 독립 평가로 구분할 수 없으므로 서로 다른 별칭을 사용한다.

자연스러움은 1=부적합, 2=거슬리는 부분이 있음, 3=그대로 자연스러움이다. 짧다는 이유만으로 선호하지 않는다. 질문에 필요한 답을 했는지, 관계에 맞는 말높임인지, 이 인물이 실제로 할 법한 반응인지 함께 본다. 선택하지 못해도 점수나 이유만 남길 수 있고, 내려받는 JSON에도 그 기록이 포함된다.

평가는 로컬 브라우저에 저장하며 **Langfuse에 자동으로 전송하지 않는다**. 완료한 JSON을 내려받아 보관한다. 평가자 식별자·응답 쌍 ID·자료 해시·기록 시간이 함께 들어간다. 원격 trace에 수동 점수를 남기는 방법도 있지만 두 방식의 기록을 중복 집계하지 않는다. Judge 보정 전에 독립적인 한국어 화자 평가와 불일치 조정이 필요하다. 현재 화면은 선호·구어성·근거를 수집하는 첫 도구이며 모든 루브릭 차원의 최종 주석 도구는 아니다.

`private-unblinding.json`은 분석자용 후보 대응표다. 독립 평가자에게는 이 파일과 생성 arm별 결과·자동 점수·실험 가설을 보여 주지 않는다. 평가용 HTML에는 이 대응표를 넣지 않았다. A/B 위치는 무작위화했지만 정확히 반씩 배치되지는 않았다. 첫 비교의 현행 A 위치는 22/40, 두 번째 비교의 용어 후보 A 위치는 24/40이다.

## 파일과 재현 범위

- [연구·평가 설계 보고서](../../docs/evaluations/2026-09-07-rp-research-and-evaluation-cycle.md): 논문 근거, 채점 기준, 보정·holdout·여정 평가 방식.
- [후보 정의](../../data/evaluation/spoken-rp-cycle-v1/arms.json), [루브릭](../../data/evaluation/spoken-rp-cycle-v1/rubric.json), [judge 초안](../../data/evaluation/spoken-rp-cycle-v1/judge-draft.json): 모두 연구용이다. Judge 초안은 아직 실행·보정하지 않았다.
- `run_cycle.py`, `plan.json`, `dataset-items.json`: 입력과 실행 코드의 해시, 모델 설정, 호출 예산, 원문 프롬프트 스냅샷.
- `*-results.jsonl`, `*-live.log`, `summary.json`: 120개 원문·완료 정보·측정값과 집계.
- `prepare_review.py`, `blind-review.json`, `private-unblinding.json`, `human-review.html`: 원문을 변형하지 않은 80쌍과 검토 화면.
- `langfuse-*.json`, `human-score-configs.json`, `human-queue.json`, `remote-verification.json`: 생성한 원격 자료의 ID와 확인 기록.
- [코드 검토 기록](code-review.md): 실험 입력·원문·블라인드 무결성 검사와 한계.
- [평가 화면 검증 하네스](verify_human_review.cjs): `node outputs/rp-research-cycle-20260907/verify_human_review.cjs`로 실행한다. 80쌍의 원문 출처와 평가자 전환·부분 점수 내보내기 등 8개 동작 검사를 통과했다. 가상 DOM과 메모리 저장소를 사용한 검사이며 실제 사람 라벨을 만들지 않는다. Python lint, HTML JavaScript 문법 검사, 입력·실행 코드 해시 검사도 통과했다.

실행 때의 저장소 HEAD는 `2d09e9a24488883a1f04317fe9d4cb94b9388460`이고, 입력에 사용한 미커밋 콘텐츠는 스냅샷과 해시로 보존했다. Python Langfuse SDK는 4.14.2였다. 모델 설정은 고정했지만 adapter·전체 의존성·제공자 응답의 별도 모델 식별자까지 완전히 고정한 것은 아니다. 제공자 오류가 나면 부분 델타와 시간을 남기지 못하는 한계가 있으며, 이번 오류는 0개다.

연구 스크립트의 제공자 콜백 검사는 HTTP SSE 검사가 아니다. 단일 호출은 호출 카운터와 재시도 0 설정으로 제한했고 별도 네트워크 계측은 하지 않았다. 기존 서빙의 단일 생성·즉시 SSE 구조는 이번에 변경하지 않았다.

원본 JSON/JSONL/log는 로컬에 두고 손실 없는 `.xz` 사본을 버전 관리 대상으로 보존한다. 새 checkout에서는 필요한 사본을 `xz -dk 파일명.xz`로 풀어 읽는다. `human-review.html`은 단독으로 열 수 있다. 비밀값을 담은 `.env`는 이 자료에 포함하지 않는다.

원래 실행 순서는 `uv run python outputs/rp-research-cycle-20260907/run_cycle.py prepare`, 이후 `sync --env-file <경로>`, 각 arm에 대한 `run --arm <이름> --env-file <경로>`였다. **`run`은 유료 모델 호출을 발생시킨다.** 현재 완료된 디렉터리에서는 스냅샷·결과 덮어쓰기를 거부한다. 다른 연구를 실행하려면 새 버전과 출력 경로를 만들고 새 계획을 고정해야 한다. 평가 화면만 재생성하는 `build_html`에는 모델 호출이 없다.
