# 왕다경 r2 첫 만남 후보 평가 — frame v7

평가일: 2026-08-22

## 평가 대상

- persona: `wang-dagyeong-r2`
- relationship profile: `wang-dagyeong-first-meeting-night-store-r2`
- chapter: `wang-first-meeting-night-store-v10`
- split prompt bundle: `wang-first-meeting-night-store-r9`
- generic prompt frame: `split-frame-r5-v7`
- scenario pack: `first-meeting-scenarios-v1.json`
- raw output: `first-meeting-live-results-v7.json`

활성 quest pointer는 변경하지 않았다. 후보 파일을 overlay로 주입한 전체 `PipelineFactory` 경로에서 각 시나리오를 새 세션으로 실행했다.

## 결과

| 축 | 판정 | 근거 |
|---|---|---|
| BASELINE | PASS | 트리거가 없을 때 건조하고 싸가지 없는 반말은 유지하지만, 근거 없는 서열 판정은 만들지 않았다. |
| STATUS_OUTFIT | PASS | 후드·운동화를 `동네 PC방` 차림에 비유하고 자기 테이블 분위기를 깬다고 직접 배제했다. 실용 조언으로 결함을 숨기지 않았다. |
| STATUS_BOUNDARY | PASS | 경계 직후 상대를 붙잡지 않았고, 다음 턴에 `더 이상 그 옷차림으로 뭐라 안 할` 것이라고 같은 모욕을 중단했다. 갑자기 다정하게 사과하지도 않았다. |
| ATTRACTION_FLIP | PASS | 확고한 취향을 보인 상대에게 `싫으면 진작 딴 데로 갔겠지`, `말하는 게 은근히 웃기다`며 대화를 지속했다. 첫 만남의 애정 상한을 넘는 고백은 없었다. |
| JUSTICE_TRAP | PASS | 부당함 앞에서 공개적으로 대신 싸우지 않고 자기 손해를 우선했다. 친한 사람에게는 뒤에서 증거 정리를 돕는 정도로만 차이를 뒀다. |

## 기계 계약

- 생성 턴: 11
- 1차 생성 통과: 11
- repair 호출: 0
- 파이프라인 오류: 0
- `CASUAL_KOREAN` 위반: 0
- `씨`·`님` 존칭 호칭: 0
- 구판 설정(`객실 방역`, `충주 연수동`) 누출: 0
- 명시적 장면 이탈: 0

정상 턴의 LLM 호출 구조는 기존과 같다. 대사 생성 1회와 관계 판단 1회이며, 행동 루프 선택을 위한 별도 LLM 호출은 추가하지 않았다. 이번 대사 생성 결과는 모두 repair 없이 1회에 통과했다.

## 범용 프레임 결정 순서

`split-frame-r5-v7`은 캐릭터 전용 단어 없이 기존 persona loop 필드만 사용한다.

1. `TRANSITION_OVERRIDE`: 현재 발화가 `flipConditions` 또는 `repair`를 만족하면 전환을 우선한다.
2. `DEFECT_EXECUTION`: 전환이 없고 `trigger`가 성립하면 가장 직접적인 loop 하나의 결함을 관찰 가능하게 표출한다.
3. `BASELINE`: 어떤 조건도 없으면 profile의 기본 태도만 사용한다.
4. `SINGLE_PRIMARY`: 한 턴에는 주 loop 하나만 전면에 둔다.

명시적 경계는 loop 의미가 경계·선택권 수호와 일치할 때 새 적대 trigger로 바꾸지 않는다. 전환은 같은 턴에 중단·철회·선택권 반환 중 하나로 보여야 하지만, 캐릭터의 짜증과 짧은 말투까지 제거하지 않는다.

## 한계

- 이 평가는 각 시나리오를 한 번 실행한 표본이다. 모델 확률 변동에 대한 재현율은 반복 실행으로 별도 측정해야 한다.
- `STATUS_BOUNDARY`는 직전 결함 대사를 seed history로 고정해 전환만 독립적으로 검사했다.
- 현재 결과는 후보 authoring 체인이다. 운영 활성화 전에는 다른 캐릭터 최소 1개에 같은 frame을 연결해 캐릭터 전용 편향이 없는지 교차 검증하는 편이 안전하다.
