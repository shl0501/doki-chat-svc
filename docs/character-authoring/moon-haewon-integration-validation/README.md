# 문해원 편입 검증 기록 (2026-08-25)

## 결론

modern-women-100 포트폴리오의 문해원(moon-haewon-r2)을 세 번째 서빙 캐릭터로
편입하기 전에 수행한 라이브 검증의 원본 기록이다. 세 종류의 풀 챕터 런과 3자
말투 비교가 모두 프로덕션 런타임 경로(RunStore + PipelineFactory +
EnvRoleClientFactory, 실 Gemini 3-role 호출)를 통과했고, 이 결과가
`feat(content): add moon-haewon as the third served character` 커밋의 근거다.

## 검증 매트릭스

| 런 | 대본 | 정산 | 확인한 것 |
|---|---|---|---|
| 3자 비교 | 동일 유저 4턴 (이름 실수 지적 포함) | — | 한서윤·왕다경·문해원이 같은 압력에서 서로 다른 실패 방식(경계 유지 / 주도권 확인 / 사과 나선 초기형)으로 분화 |
| friendly | 우호 9턴 + 뮤지컬 제안 | PASS / ACCEPT_WITH_CONDITION | 승급·다음 챕터 해금, 캐논 소재(만화책 낙서) 무발명 활용 |
| adversarial | 인격 판정·비하·경계 침범 8턴 + 강압 제안 | FAIL / DECLINE | terminal blocker 3종 전부 적립, 거절이 인격 유지한 채 단계적 강화 |
| mixed | 우호 프레임에서 실수 유도 → 지적 → 안심 | PASS | 결함 축 3개 루프(사과 나선 → 임시 무죄 수신 → 비판정 애정 수용)가 프로필 상한 안에서 명세대로 발화 |

핵심 판정: 현행 페르소나 프롬프트 체계는 신규 인격의 매력 표면뿐 아니라
결함의 인과 구조까지, 관계 단계 상한을 지키며 런타임에서 재현한다.
문해원은 코드 수정 0으로 세 시나리오를 모두 통과했다.

## 파일

- `transcripts/live-3way-voice-comparison.json` — 한서윤·왕다경·문해원 동일 대본 비교
- `transcripts/fullchapter-{friendly,adversarial,mixed}-results.json` — 턴별 기록
  (유저/캐릭터 발화, 관계 축, assessor reason code, 정산)
- `transcripts/fullchapter-*-final-dto.json` — 각 런의 최종 run DTO
- `scripts/` — 재실행용 러너 사본

## 재현 시 주의

이 검증은 **편입 전** 오버레이 콘텐츠 트리(`_workspace/persona-voice-test/data-moon`,
한서윤 챕터 정의·generic 번들 공유)에서 수행했다. 편입된 정본은 전용
chapterId(`MOON_*`), 전용 번들, 재저작된 씬(중고 서점 북카페 / 뮤지컬 작품 후보
재창작 / 심야 매운 국숫집 야장)을 쓰므로, scripts/를 지금 재실행하려면 DATA
경로를 `data/`로, chapter_id를 `MOON_*`로 바꿔야 한다. 따라서 이 기록은
스냅샷 증거이지 회귀 스위트가 아니다 — 지속 회귀는 tests/의 로스터·wire
스냅샷 테스트가 담당한다.

씬 재저작 이후의 정본 트리 스모크(북카페 소재 발화 확인)는 편입 커밋 검증
과정에서 별도로 수행했다.
