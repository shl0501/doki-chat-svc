# en·ja v6 콘텐츠 재저작 검증

- 활성 ko 퀘스트 5개, `character-persona-v6` 5개, 관계 설정 v3 20개, 챕터 20개와 영상통화 배경 15개를 기준으로 삼았다.
- en·ja에 각각 새 immutable revision 101개를 발급하고 활성 quest pointer 5개씩 연결했다. 기존 revision은 수정하지 않았다.
- 언어별 frame은 `split-frame-r5-en-v10`과 `split-frame-r5-ja-v2`다. 두 frame에 v6의 여덟 섹션을 추가했다. 관계 설정의 `POLITE`·`CASUAL`·`FLEXIBLE`은 각 언어의 대우법으로 설명한다.
- 챕터 정의·장면 사실·오프닝·dialogue/final/reply suggestion 계약을 활성 ko를 기준으로 재저작했다. 판정 frame과 assessor 계약은 기존 정책대로 한국어를 유지했다.
- 활성 ko 퀘스트의 `display.tagline`은 새 persona의 직업과 불일치한다. 새 en·ja tagline은 해당 v6 persona의 현재 직업과 성향을 기준으로 작성했다. ko tagline의 수정은 별도 revision 작업으로 남는다.

## 확인 결과

- 로컬 compiler는 character membership 15개와 chapter membership 60개를 만들었다. locale 완전성, ko 자산 분리, 구조 동일성 게이트를 통과했다.
- `scripts/gate_all.sh`에서 ruff, canary 43개, 비PostgreSQL 테스트 3,902개가 통과했다. 3개는 skip됐고 639개는 gate 선택에서 제외됐다.
- 실제 Gemini writer로 en·ja 첫 챕터를 캐릭터마다 1회씩 생성해 10/10 성공했다. 응답은 모두 선택된 콘텐츠 언어로 나왔다. 단일 턴 검사이므로 progression과 영상통화 전체 대화 품질은 확정하지 않는다.
- 로컬에 `RQC_PG_TEST_ADMIN_URL`이 없어 격리 PostgreSQL 게이트는 실행하지 못했다. 배포 전 CI의 DB 게이트가 필요하다.
- Backoffice의 현재 저작 문서 키와 Git import 검증 경로는 locale을 구분하지 않는다. 따라서 로컬 Backoffice 검증기는 이번 en·ja 자산의 root `locale`을 거절한다. 운영 promotion에는 Backoffice의 다국어 저작·검증 경로가 별도로 필요하다.

## 적용 범위

이 작업은 Git fixture와 서빙 코드의 main 머지 대상이다. main 머지만으로 운영 콘텐츠 DB의 release head는 변경되지 않는다. 운영 반영에는 Backoffice 다국어 경로와 별도의 콘텐츠 검증·promotion이 필요하다.
