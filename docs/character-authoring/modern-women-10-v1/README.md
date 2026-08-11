# Modern Women 10 v1

PersonaSpecV5가 20–35세의 현대 현실 여성 인물 10명을 서로 다른 causal signature로 표현할 수 있는지 검토하기 위한 독립 authoring candidate 세트다. 기존 `modern-cast-10-v1`과 application/runtime asset에는 연결되어 있지 않다.

## 구성

- `personas/`: PersonaSpecV5-compatible fixed persona JSON 10개
- `relationship-profiles/`: 인물별 3-stage relationship profile JSON 30개
- `design-brief.md`: JSON 저작 전에 확정한 roster와 causal card
- `roster-and-contrast-matrix.md`: 한눈에 보는 인구학·심리·실패·수습 대비
- `authoring-notes.md`: actual loop ID 기반 인물별 인과·애정·돌봄·시험·수습·헌신 해설
- `reference-and-duplication-audit.md`: 기존 10명 및 외부 reference와의 중복 금지 계약
- `schema-pressure-notes.md`: 현 R5에 직접 담기 어려운 정보와 스키마 선택지
- `self-audit.md`: 구조·참조·연령·현대성·섹션 경계·안전·독창성 감사
- `validate_candidates.py`: 표준 라이브러리만 사용하는 독립 validator

## authoring slot

| `chapterId` | `appliesToStage` | 범위 |
|---|---|---|
| `CHAPTER_1` | `STRANGER` | 제한된 공개와 초기 접근 상한 |
| `CHAPTER_2` | `ACQUAINTANCE` | 반복된 태도에 따른 공개·호감·수습 확대 |
| `CHAPTER_3` | `FLIRTING` | 직접 호감과 고유 commitment 비용을 감당하는 범위 |

세 `chapterId`는 runtime chapter가 아닌 authoring slot이다. profile에는 장소, 사건, 데이트 내용, 게이트, 대사, terminal outcome을 쓰지 않는다. runtime 채택 시 실제 contract에 맞춘 새 revision과 명시적 연결이 필요하다.

## roster

| slug | 인물 | 나이 | 고유 압력 실패 |
|---|---|---:|---|
| `moon-haewon` | 문해원 | 22 | 구체 잘못을 전인격 유죄 판결로 키워 상대에게 판정을 떠넘긴다 |
| `hwang-sebin` | 황세빈 | 31 | 취향과 편의 차이를 사람의 윤리 등급으로 바꾼다 |
| `ryu-sojeong` | 류소정 | 35 | 수습 가능한 불일치를 최종 결별·관계 하향으로 종결한다 |
| `bae-yeonju` | 배연주 | 27 | 상대 고통에 더 센 고생과 버티기 기록으로 응수한다 |
| `son-ian` | 손이안 | 30 | 파열 대화의 순서·문구·상대 답까지 배역화한다 |
| `nam-urim` | 남우림 | 33 | 상대 답과 공동 입장을 동의 전에 ‘우리’로 발표한다 |
| `heo-danbi` | 허단비 | 25 | 개인 선택을 상대에게 넘기고 결과 책임도 소급 전가한다 |
| `hong-sea` | 홍세아 | 28 | 공유된 좋은 기억으로 현재의 `no`와 변화를 무효화한다 |
| `jeon-asol` | 전아솔 | 20 | 성공·취약성마다 다음 기준을 붙여 완료를 허용하지 않는다 |
| `noh-yuri` | 노유리 | 34 | 준비 과제를 계속 늘려 현재의 기쁨과 가까움을 유예한다 |

## 검증

repository root에서 실행한다.

```bash
python3 docs/character-authoring/modern-women-10-v1/validate_candidates.py
```

validator는 exact schema, 10/30 count, 파일명과 revision, ID/ref, profile modifier subset, `CHAPTER_1/2/3` mapping, stage delta, 최소 저작 밀도, 인물 간 장문 복사, 판타지 키워드와 **모든 persona의 20–35세 연령**을 검사한다.

성공은 runtime 채택을 뜻하지 않는다. 자유 텍스트 인과, profile section boundary, 20인 교차 독창성, 윤리는 `self-audit.md`와 사람의 리뷰를 함께 통과해야 한다.
