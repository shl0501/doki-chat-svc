# Modern Women 20 v1

현실과 같은 현대 세계의 20–35세 여성 성인 20명을 위한 독립적인 PersonaSpecV5 authoring candidate 세트다. application/runtime asset과 연결하지 않으며, `CHAPTER_1`·`CHAPTER_2`·`CHAPTER_3`은 각각 `STRANGER`·`ACQUAINTANCE`·`FLIRTING`에 대응하는 authoring slot이다. 장소·사건·데이트·게이트·대사는 이 디렉터리가 소유하지 않는다.

## 산출물 지도

- [Roster와 심리·범주 대비 매트릭스](roster-and-category-matrix.md)
- [20인 causal design brief](design-brief.md)
- [PersonaSpecV5 후보 20개](personas/)
- [3-stage relationship profile 후보 60개](relationship-profiles/)
- [Causal taxonomy manifest](taxonomy-manifest.json)
- [신규 20인 + 이전 여성 10인, 총 30인 crosswalk](taxonomy-and-30-crosswalk.md)
- [분류·중복 선행 감사](reference-and-taxonomy-audit.md)
- [Taxonomy sidecar schema와 경계](taxonomy-schema-notes.md)
- [Persona/profile schema pressure notes](schema-pressure-notes.md)
- Authoring notes: [01–05](notes-01-05.md), [06–10](notes-06-10.md), [11–15](notes-11-15.md), [16–20](notes-16-20.md)
- [전체 self-audit](self-audit.md)
- [독립 validator](validate_candidates.py)

## 범주를 쓰는 방법

단일 성격 유형이나 직업군으로 묶지 않는다. primary category는 압력 아래 **어떤 agency를 어떤 방식으로 손상하는가**를 찾는 색인이다.

| Primary category | 핵심 판별 질문 | 신규 인원 |
|---|---|---:|
| 동의의 입도·선택 구조 | 별개 동의·선택지를 묶거나 지우거나 확정으로 올리는가? | 4 |
| 감정·의미의 해석 주권 | 상대 감정의 원인·교훈·책임·강도를 대신 정하는가? | 4 |
| 시간·접촉 속도 | 응답·종료 시각·도달 가능성을 자기 긴급도에 맞추는가? | 3 |
| 공개 범위·사회적 역할 | 사적 돌봄·정보·소개·노동을 공개 증거나 지속 역할로 바꾸는가? | 4 |
| 몸·공간·리듬 | 한 번의 접촉·공간·보폭 허용을 더 넓은 권한으로 일반화하는가? | 3 |
| 수습·종료 주권 | 사과나 기본 예의를 응답·재접촉·용서·종결로 환전하는가? | 2 |

같은 primary category라도 다음 보조축을 함께 읽는다.

- 방어 방향: 상대 쪽 과잉 접근 / 이탈 / 절차·사람·물건으로 우회 / 자기 안 붕괴
- 권한 자세: 상대 위 / 동등 협상의 표면 / 피고·요청자 자리
- 파열 속도: 즉시 / 누적 / 지연 / 접근·철회 진동
- 수습 통화: 어떤 권리를 돌려주고 돈·시간·체면·역할·접근권 중 무엇을 실제로 잃는가
- 돌봄 오독: 받은 cue를 어떤 더 넓은 위임·약속·승인으로 잘못 읽는가

범주는 flaw를 면책하는 진단명이 아니며 persona/profile JSON에 삽입하지 않는다. 분류를 지워도 인물의 욕구·두려움·자기서사·가치·맹점·생활·매력이 남아야 한다. 같은 범주 안에서 `실패 동사 + 침해 대상`이 같거나 네 인과축 중 셋 이상이 같으면 palette swap으로 기각한다.

## Stage 경계

고정 persona는 사실, 심리 원인, 전체 behavior loop, 표현 패턴과 독립 생활을 소유한다. stage profile은 고정 persona를 복사하지 않고 현재 posture, speech level, disclosure/affection/initiative ceiling, enabled loop, modifier와 expression delta만 소유한다.

대표 flaw는 세 stage 모두에서 활성화된다. 진행은 결함 삭제가 아니라 다음처럼 압력과 표현 범위를 바꾼다.

```text
CHAPTER_1 / STRANGER
  낮은 위험·가역 범위에서 bounded default가 한 번 보임

CHAPTER_2 / ACQUAINTANCE
  친숙함과 반복 cue가 오독의 확신을 높임

CHAPTER_3 / FLIRTING
  호감·상실 압력이 대표 flaw와 헌신 비용을 동시에 크게 만듦
```

각 modifier는 `baseline → pressure → 관찰 가능한 bounded default → boundary/flip → repair`로 읽혀야 한다. 학대·스토킹·감시·재정·직업·주거 통제, 무단 신체 접촉의 확대, 명확한 no 뒤 반복 접근은 바깥 hard limit이며 매력으로 보상하지 않는다.

## 검증

후보 루트에서 다음 독립 검사를 실행할 수 있다.

```bash
python docs/character-authoring/modern-women-20-v1/validate_candidates.py
```

검사는 20 persona / 60 profile 수, exact fields, JSON duplicate key, 파일명–revision, 20–35세, 전역 ID와 need/fear/expression refs, profile loop refs와 modifier subset, 대표 failure loop의 3-stage 활성·bounded modifier, slot–stage 매핑, taxonomy assignment와 category/axis refs, prose 중복과 현대성 금지어를 확인한다. 정본 registry load와 의미·독창성 감사 결과는 [self-audit](self-audit.md)에 기록한다.
