# GLM 실행 작업 분할

모델은 opencode-go/glm-5.3-flash, effort max를 사용한다. 요청한 xhigh는 지원하지 않아 high보다 높은 지원값 max를 사용한다. 각 작업은 실패 테스트→최소 구현→관련 회귀→직접 검토 순서이며 독립 파일 범위만 병렬 처리한다. 소스는 격리 worktree에서 수정하고 커밋/푸시/운영 발행은 수행하지 않는다.

| ID | 결과물 | 담당 | 선행 |
|---|---|---|---|
| G01 | 출력 validator와 저장 port 계약 교정 | controller | 없음 |
| G02 | Gemini transport timeout과 smoke 안전성 | GLM | 없음 |
| G03 | bundle/frame의 새 schema와 optional role 타입 | GLM | 없음 |
| G04 | content compiler·decoder·bump 배선 | GLM | G03 |
| G05 | bounded prompt renderer와 pinned client factory | GLM | G03 |
| G06 | bounded DB context·입력 읽기 | GLM / DeepSeek | G01 |
| G07 | PG claim·finish·migration | GLM | G01,G06 |
| G08 | 동일 계약의 in-memory 저장소 | GLM | G01,G06 |
| G09 | provider의 nonblocking 추천 admission | GLM | 없음 |
| G10 | 추천 실행기와 service | controller | G02,G05,G06,G07,G08,G09 |
| G11 | 내부 HTTP·auth·lifespan | controller | G10 |
| G12 | 모든 확정 응답 prefetch hook | controller | G10 |
| G13 | public API schema·소유권 service | GLM | 고정 wire |
| G14 | public route·설정·문서 | GLM | G13 |
| G15 | WEB API·취소와 polling state | GLM | 고정 wire |
| G16 | WEB 채팅·통화 UI 연결 | GLM | G15 |
| G17 | iOS API·stream turnId 반환 | GLM | 고정 wire |
| G18 | iOS 채팅·통화 UI 연결 | GLM | G17 |
| G19 | eval-svc offline 검증·보고 | GLM | 고정 평가 계약 |
| G20 | wire·콘텐츠 fixture·통합·전체 gate | controller | G04,G11,G12,G14,G16,G18,G19 |

GLM 작업은 파일 범위를 확정한 brief로 전달한다. 대형 변경은 다음 단계에 넘기지 않고 이 단계에서 검증한다. 기존 9개 Task의 요구사항은 유지하고 이 표는 실제 실행 순서를 세분화한다. 실제 품질 평가는 자동 테스트와 구분하며 사람 판정이나 배포 완료를 만들어내지 않는다.

## Fallback 실행

GLM의 provider stream이 terminal 없이 중단된 뒤 사용자가 DeepSeek 전환을 허용했다. 완료된
G03·G08 변경은 유지하고, 진행 중 작업을 `opencode-go/deepseek-v4.1-flash`, effort `high`로
넘겼다. controller는 G05 prompt 준비·G07 PostgreSQL mutation·G14 public route도 직접 맡아
의존 경로를 줄인다. 작업 분할과 검증 기준은 그대로 유지한다.

## 통합 검증 결과

이 표는 작업 분할 기록이다. GLM 실패 뒤 실제 실행은 위 Fallback 정책을 따랐고, 공유 경계와
최종 통합은 controller가 직접 검토했다. 현재 구현 범위·테스트 결과·남은 출시 검증은
[구현 검증 보고서](2026-09-20-reply-suggestions-implementation-report.md)를 따른다.

사용자 최종 범위 변경: G17·G18 iOS 구현은 롤백했다. 기존 iOS baseline은 보존했고 서버·WEB·Backoffice 결과는 유지했다.
