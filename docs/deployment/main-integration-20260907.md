# 최신 main 병합 검증 — 2026-09-07

사용자의 main 병합·원격 push 요청에 따라 수행한 소스 통합 검증이다. 운영 RDS migration,
콘텐츠 발행, 서비스 활성화 및 수동 배포의 증거가 아니다. 이전 검증 기록
[`late-upstream-integration-20260907.md`](late-upstream-integration-20260907.md)의 원래 핀과 결과는
역사 기록으로 유지하며, 이번에 추가된 upstream 변경은 아래 결과를 따른다.

## 병합 입력과 경계

| 저장소 | 검토가 끝난 작업 브랜치 | 이번에 반영한 원격 main |
| --- | --- | --- |
| chat-svc | `5fabebda6e627ea5e87cb6ad6ea75f05b90a7547` | `90bcdc3aacf2badd591c6ea7c78e2706280d0cab` |
| backoffice | `40e422d453dd97c8fbd4615d9d14be49e97bb545` | `e7045c1356fff3aee6fd61ebf5c5d44b297dab31` |
| api-svc | `5b7ffa692b59419fb4596cbd7d4737f3d5faf4df` | `44c2a188a5fe96e9def21fc7c4f685df1be56106` |

- api-svc의 application, 모델, migration, seed와 schema/ERD는 원격 main과 byte-identical이다.
  현재 head는 `058_file_store_service_prefix`다. 문서 인덱스 충돌은 양쪽 항목을 보존했다.
- chat-svc의 최신 `data/`와 chapter parser는 원격 main과 byte-identical이다. 기존 migration
  이력과 `0007_authoring_workspace`는 바꾸지 않았다. Admin 코드·운영 역할·publisher
  entrypoint의 퇴역은 유지했다. bump 충돌은 원격 로직을 보존하고 모듈 설명과 줄바꿈만 정리했다.
- backoffice 신규 저작은 `opening.audioRef`에 canonical lowercase UUID 또는 null만 허용한다.
  과거 Git 정의는 안전한 옛 상대 키를 복사본에서 음성 없음으로 해석하며 원문은 수정하지 않는다.
  CRLF 허용은 pointer manifest에만 적용하고 불변 정의 파일의 인코딩 제약은 유지했다.
- 3+1은 기본 생성 템플릿이다. 실제 UID 원장 편성 검증, 캐릭터·챕터 부분 발행, 독립 승인,
  expected-head 비교, 진행 중 run pin 보존은 유지한다.

## 최종 검증

| 검증 | 결과 |
| --- | --- |
| chat-svc `scripts/gate_all.sh` | Ruff 통과, canary 43 passed, 나머지 서비스 2524 passed / 237 skipped |
| chat-svc `scripts/postgres_gate.py` | 240 passed; 5캐릭터·20챕터·45버전, drift 0 |
| api-svc 전체 pytest | 590 passed / 20 skipped |
| api-svc PostgreSQL 16 migration | 29 passed; 실제 `upgrade head`로 058 도달 |
| api-svc 문서 후속 검사 | 6 passed, llmwiki validate 및 agent-skill sync 통과 |
| backoffice api-svc 전체 pytest | 137 passed |
| backoffice chat-svc 기본 pytest | 447 passed / 86 skipped |
| backoffice chat-svc 전체 PostgreSQL | 532 passed / 0 skipped |
| 실제 세 저장소 연결 acceptance | 1 passed; 9단계, audit 32개, 활성화 전후 gate 및 재기동 pin 보존 |
| voice 전체 | API 15 + backoffice 93 + voice-lab 243 = 351 passed; PostgreSQL 15·React 화면 4건 포함 |
| voice 웹 build | 627 modules, exit 0 |

기본 테스트의 DB opt-in skip은 별도 disposable PostgreSQL 레인으로 검증했다. 평가 구현과
Golden fixture는 이번 병합에서 바꾸지 않았으며, 유료 생성·평가나 live provider 호출은 하지 않았다.
기존 Starlette/Alembic deprecation, wiki freshness 3건과 Vite chunk-size 경고는 남아 있다.

전체 컴파일러 비교는 CHAT runtime compiler와 BO importer/promotion compiler를 별도 프로세스로
실행했다. 5캐릭터·20챕터·20 Generation Profile의 본문, metadata, payload hash, membership과
전역 manifest가 모두 일치했다. 원본 JSON 1157개가 바뀌지 않았음도 확인했다.

```text
manifestHash=c554feaf4eed5605c9d666bd1b53662a1cc21b79d0c4fccb4afd6f98684b8104
```

회귀 테스트는 UUID 검증과 importer 호환성 결함을 먼저 실패시킨 뒤 수정하여 통과했다.
첫 chat-svc 병합 실행의 문서 검사 2건도 현재 head와 역사 설명을 정리한 뒤 전체 게이트로
재검증했다. 샌드박스에서 대기한 별도 문서 검사는 종료했으며 성공 근거에 포함하지 않았다.
최종 독립 읽기 전용 리뷰에서 critical/important/minor 잔여 지적은 없었다.

## 운영상 주의

모든 DB 작업은 고유한 localhost disposable PostgreSQL 16 컨테이너/DB에 한정했다. 해당
컨테이너는 제거하고 부재를 확인했다. 운영 자격 증명이나 provider key는 테스트에 사용하지 않았다.
기존 main 체크아웃의 사용자 미커밋 작업은 병합 대상에 포함하지 않는다.

main push는 기존 CI의 테스트·이미지 발행·배포 후보 알림을 촉발할 수 있다. CI 성공, 운영 schema
상태, rollout 및 실제 콘텐츠 승격은 이 소스 검증만으로 완료됐다고 간주하지 않는다. voice 발행은
direct/session-affine PostgreSQL 연결을 요구하며, 이전 보고서의 remote-retire crash 복구 제한도
그대로 적용된다.
