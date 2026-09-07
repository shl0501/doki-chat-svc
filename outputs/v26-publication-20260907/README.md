# v26 콘텐츠 발행 기록

2026-09-07. 사용자 요청에 따라 **기존 로컬 테스트 환경 `dokilabs-clean`에 v26 콘텐츠를 발행했다.**

| 항목 | 확인한 값 |
|---|---|
| 소스 커밋 | `a6a066de001e8e4d926c91fdf4ba3de328f0357d` |
| 작업 브랜치 | `codex/rp-natural-dialogue` |
| 콘텐츠 프레임 | `split-frame-r5-v26` |
| 발행 릴리스 | `release-be17012992784a05bb487621f30b3fc6` |
| 이전 릴리스 | `release-fc3f8dfbca194e9abf1aecc4b302b5cb` |
| 발행 범위 | 캐릭터 5명, 챕터 20개, 불변 버전 45개 생성 |
| Manifest SHA-256 | `dc843b26f3b3d73c52e54519484f1035a7eabb2205f717422487ddf4b691e9d6` |
| 발화 모델 | Gemini 3.6 Flash native / minimal / 최대 600토큰 |
| 발행 후 verify | drift 0건 |

발행 직전에 소스와 콘텐츠가 커밋과 일치하는지 확인하고, 컴파일된 manifest와 20개 프레임·모델 설정을 사전 계획에 대조했다. 현재 publisher의 `publish(..., expected_release_id=...)`를 사용해 사전에 확인한 릴리스가 그대로일 때만 head를 전환했다. 기존 버전 payload를 수정하거나 삭제하지 않았다.

## 실제 적용 검증

실행 중인 chat API 컨테이너의 기존 콘텐츠 로더로 새 릴리스의 5명·20개 챕터를 모두 읽었다. 모두 v26과 고정 발화 모델로 해석됐다. HTTP 세션 생성 경로에서 전용 검증 사용자로 새 세션 하나를 만들고, DB에서 다음 값을 확인했다.

- 새 run: `run_fed746032858b527116e906b`
- 고정 release: `release-be17012992784a05bb487621f30b3fc6`
- 고정 frame: `split-frame-r5-v26`
- 고정 모델: `gemini-3.6-flash`, `minimal`, 600토큰

대사 생성과 TTS는 요청하지 않았다. 기존 대화 13개의 콘텐츠 스냅샷을 발행 전후 ID별 해시로 비교해 모두 동일함을 확인했다. 검증 세션 한 개가 추가되어 전체 스냅샷은 14개다. 이후 새 세션부터 v26을 사용하며 기존 세션을 강제로 다시 고정하지 않았다.

기존 앱 이미지 `relationship-quest-chat:rp-4b49761`는 v26과 호환되며 이미 단일 호출 스트리밍을 지원한다. 실제 앱의 로더에서도 호환성을 확인했으므로 이번에는 앱을 교체하지 않았다. chat API·평가 워커·결과 전달 워커 세 개 모두 healthy다. DB 스키마 `0003_ordered_terminal_delivery`도 그대로다. 클라우드 배포나 main 브랜치 변경은 수행하지 않았다.

## 검증과 보존 자료

- 서빙 게이트: canary 43개 + 일반 2,898개 통과. 254개 건너뜀, 기존 경고 2개.
- 격리 PostgreSQL 게이트: 257개 통과, 건너뜀 0개. 임시 DB에서 migrate/publish/verify를 실행했고 종료 후 임시 DB를 제거했다.
- 커밋할 트리만 별도 디렉터리에 꺼내 콘텐츠·저작 템플릿 검사 63개 통과. 다른 작업의 미커밋 문서에 의존하지 않는 것을 확인했다.
- [코드 검토](review.md): 중대한 문제 없음. 배포 중인 구버전 프레임 파서로 현재 20개 번들을 읽는 오프라인 검사도 통과.
- Ruff 및 커밋 대상 diff 검사 통과.

최초 서빙 검사는 샌드박스의 로컬 HTTP 서버 바인딩 제한으로 중단됐고 허용된 환경에서 재검사했다. 최초 PostgreSQL 검사에서는 테스트 하나가 이전 챕터 리비전 v15를 기대했다. 실제 발행된 v16을 기대하도록 수정한 뒤 전체 DB 검사가 통과했다. 프레임 v26과 챕터 정의 v16은 서로 다른 리비전 체계다.

발행 전에 content 스키마만 로컬 `_workspace/v26-publication-20260907/content-before.dump`로 백업했다. 사용자 대화가 있는 runtime 스키마는 포함하지 않았으며 백업은 Git에서 제외했다. `backup.json`에는 범위·크기·해시만 기록했다.

`publish-result.json`, `verify-result.json`, `deployed-runtime-verification.json`, `fresh-session.json`, `post-publication-verification.json`에 결과를 보존했다. 원본 테스트 로그는 로컬에 두고 무손실 `.xz` 사본을 커밋한다. 실험 후보 두 개는 발행 대상에 포함하지 않았다.
