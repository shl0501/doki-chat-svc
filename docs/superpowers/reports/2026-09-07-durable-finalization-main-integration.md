# Durable Finalization Main Integration

2026-09-07에 사용자가 두 저장소의 변경을 `main`에 병합하고 push하도록 요청했다. 기존 작업 공간의 미커밋 파일을 보존하기 위해 최신 `origin/main`에서 별도 통합 작업 공간을 만들었다.

CHAT은 `e8ff948`에 기능 브랜치 `3e20ee5`를 병합했다. 파일 충돌은 없었으며 `tests/test_application_services.py`가 자동 병합됐다. 종료·생성 동시성을 수정한 런타임 파일 6개는 라이브 검증한 기능 브랜치와 동일하다. 최신 main의 콘텐츠·오프닝 UUID·저작 도구 이관·DB 역할 변경은 유지했다.

API는 `8fc942c`와 기능 브랜치 `8979835`를 통합해 `f571f39`를 만들었다. 시작·종료 수명주기의 음성 오프닝 resolver와 영속 finalization worker를 함께 유지했고, 폐기한 `schedule_finalize`를 참조하던 새 upstream 테스트 mock만 제거했다. 두 문서 이력을 보존했으며 Alembic은 `059_durable_call_finalization` 단일 head다.

| 검증 | 결과 |
| --- | --- |
| CHAT 비-PostgreSQL 전체 테스트 | 2,584개가 통과했다. PostgreSQL 254개는 아래 별도 실행으로 검증했다. |
| CHAT PostgreSQL gate | 254개가 모두 통과했고 skip은 0개였다. migration·content publish·verify를 실행했으며 drift는 0개였다. |
| CHAT 정적 검증 | 전체 Ruff와 병합 diff 검사가 통과했다. |
| API 전체 테스트 | 632개가 통과했고 PostgreSQL 환경이 필요한 26개는 별도 실행으로 검증했다. |
| API PostgreSQL·migration | 36개가 통과했다. 기본 실행과 일부 중복되므로 고유 테스트 수로 더하지 않는다. |
| API 오프닝·수명주기 및 문서 | 관련 22개 테스트, LLMWiki validate, agent skill 동기화와 diff 검사가 통과했다. |

CHAT 첫 일반 테스트 실행은 샌드박스의 localhost 바인딩 제한으로 실패해 중단했다. `PermissionError: Operation not permitted`를 확인한 뒤 로컬 HTTP를 허용한 환경에서 위 전체 실행이 통과했다. 코드 수정으로 우회하지 않았다. 각 PostgreSQL gate는 새 전용 DB·컨테이너를 사용했고 종료 후 제거했다. 기존 로컬 스택과 라이브 검증용 스택은 변경하지 않았다.

실제 provider를 호출한 라이브 검증은 앞선 기능 커밋을 대상으로 수행했다. 그 결과와 약 165초의 복구 지연은 별도 라이브 보고서에 보존했다. 이번 병합 검증에서 provider를 추가 호출하거나 iOS 실행·부하 테스트를 수행하지 않았다.
