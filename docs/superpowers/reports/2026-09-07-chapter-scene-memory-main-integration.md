# 챕터 장면 기억 처리의 main 통합 검증

2026-09-07. 사용자가 이번 세션 변경의 커밋, main 병합, 원격 main 푸시를 요청했다.

구현 커밋은 `77250a6859410d22db845bd10616283bac9c2851`이며, 통합 기준 main은
`d4265a0f4f2f97ce11afe24098995f36500a08d9`이다. 통합은 기존 작업 폴더의
`codex/chapter-scene-memory-main-20260907` 브랜치에서 수행했다.

main에는 오프닝 음성 참조를 바꾼 콘텐츠가 먼저 들어와 있었다. 같은 이름을 사용한
챕터 15개와 퀘스트 5개는 main의 내용을 보존하고, 공식 콘텐츠 `bump` 도구로
장면 기억 처리용 새 버전을 발급했다. main의 기존 챕터·퀘스트 파일 515개는
바이트 단위로 유지되며, 오프닝 음성 참조 15개도 변경되지 않았다.
프레임 v28, 번들 20개, 영상통화 챕터 v11 5개는 구현 커밋과 동일하다.

활성 퀘스트는 이서연 v23, 이하은 v24, 한소민 v24, 박세라 v27, 서지안 v24이다.
모든 활성 챕터 20개가 v28 프레임을 사용한다. 기존 main의 동적 콘텐츠 테스트
헬퍼, Admin 경로 퇴역, 종료 처리 변경은 유지했다.

병합 결과에서 다음 검증을 완료했다.

| 검증 | 결과 |
|---|---|
| 전체 서빙 테스트 `python -m pytest -q` | 2,609 passed, 251 skipped |
| 평가 패키지 테스트 | 908 passed |
| 독립 PostgreSQL 게이트 | 254 passed, 2,606 deselected, skipped 0 |
| 테스트 DB migration → 콘텐츠 발행 → verify | 성공했으며 drift 0이다 |
| Golden v5.3.1, v5.7.0, causal challenge 검증 CLI | 세 명령 모두 종료 코드 0이다 |
| Ruff 및 Git diff 검사 | 통과했다 |

기본 서빙 테스트에서 환경 의존 항목을 건너뛴 결과와 별도 PostgreSQL 게이트를
구분했다. DB 게이트는 새 테스트 전용 PostgreSQL 컨테이너의 일회용 DB에서만
실행했으며, 완료 후 게이트가 해당 DB를 삭제한 것을 확인했다. 기존 FastAPI
TestClient 사용 중단 예정 경고 1건이 있었고 테스트 실패는 없었다.

모델 검증 원본인 `plan.json`, `requests.json`, `results.jsonl`, `semantic-review.json`은
구현 커밋과 바이트 단위로 동일하다. 원본 커밋의 소스와 콘텐츠를 함께 추출해
오프라인으로 입력을 재생성했을 때도 plan과 requests가 원본과 일치했다.
통합 후 새 버전으로 컴파일한 36개 요청은 퀘스트·챕터 revision 메타데이터만
달라졌으며, 메시지 전체·프롬프트 해시·모델 설정·archive digest는 모두 동일했다.
이 동등성은 별도 회귀 테스트로 고정했고 추가 모델 호출은 하지 않았다.

라이브 결과의 의미와 한계는
[`outputs/chapter-scene-memory-20260907/README.md`](../../../outputs/chapter-scene-memory-20260907/README.md)에
기록했다. 기준선에서도 원래 샌드위치 지속 오류가 재현되지 않았으므로 운영 오류율
개선을 입증했다고 해석하지 않는다.

이 기록은 Git 통합과 로컬 검증에 관한 것이다. 운영 서버 배포와 운영 DB 콘텐츠
반영은 포함하지 않는다. 운영 반영에는 호환 코드 배포와 backoffice의
validation/review/promotion 절차가 필요하며, 기존 run의 콘텐츠 pin은 자동으로
변경하지 않는다.
