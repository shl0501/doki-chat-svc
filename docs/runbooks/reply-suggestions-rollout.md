# 추천 답변 활성화와 검증

추천 생성은 chat-svc가 담당한다. api-svc는 로그인 사용자와 공개 turnId의 소유권을 확인하고
내부 요청을 전달한다. WEB은 확정된 응답마다 추천을 요청하며, 선택한 문구를 입력창에
넣는다. 추천을 기다리는 동안에도 직접 입력할 수 있다. 입력 전송·화면 전환·통화 종료 시
이전 추천을 즉시 숨긴다.

## 배포 순서

1. chat-svc의 `0026_reply_suggestions`까지 migration을 적용한다. 추천 기능의 기본값은 꺼짐이다.
2. 새 prompt frame·bundle·model config를 포함한 콘텐츠를 기존 content release 절차로 발행한다.
   기존 revision을 덮어쓰지 않는다. 실행 중인 run의 profile pin은 바꾸지 않는다.
3. chat-svc와 api-svc, WEB을 배포한다. iOS는 이번 범위에서 제외했다. 구 api-svc의 404는 클라이언트가 추천 영역만 숨긴다.
4. 검증 환경에서 `RQC_REPLY_SUGGESTIONS_ENABLED=true`와
   `CHAT_REPLY_SUGGESTIONS_ENABLED=true`를 설정하고 새 한국어 run으로 검증한다.
   chat-svc 프로세스에 `GEMINI_API_KEY`를 주입한다. 키를 로그나 평가 파일에 넣지 않는다.
5. 오프닝·일반 턴·FREE_CHAT에서 각각 세 문구가 나오는지 확인한다. 다음 입력 직후 예전
   추천이 사라지는지, 추천 장애가 캐릭터 응답이나 정산에 영향을 주지 않는지 확인한다.

역할이 없는 과거 pinned profile과 한국어 이외 콘텐츠는 `disabled`다. 같은 run을 다시
열어도 새 콘텐츠로 자동 전환하지 않는다. 새 콘텐츠 확인에는 새 run이 필요하다.

## 품질과 속도 검증

단위 테스트의 가짜 모델 응답은 실제 품질·속도 근거가 아니다. 합성 입력의 live smoke도
연결 및 구조화 출력 호환성만 확인한다. 모델 비교와 출시에 필요한 품질 판단은 Backoffice의
`eval-svc`에서 한다. 추천 evaluator와 rubric은 해당 저장소에 있다.

300개 이상의 대표 입력에서 오프닝·일반 턴·각 관계 단계·FREE_CHAT을 포함한다. 생성 실패도
분모에 포함하고, cold 요청과 prefetch 완료 결과를 구분한다. 모델 완료 시간, 캐릭터 commit부터
추천 표시까지 걸린 시간, 공개 HTTP 시간을 각각 기록한다. 사람은 자연스러움·장면 적합성·
선택지 다양성·안전성·세트의 사용 가능 여부를 판정한다. 점수 개선은 같은 시작 상태를 복제한
세 후보를 독립적으로 기존 평가기에 넣어 확인한다. FREE_CHAT에 점수 개선 기준을 적용하지 않는다.

첫 비교 대상은 `gemini-3.5-flash-lite`다. DeepSeek를 비교할 때는 별도 model config revision과
같은 입력·평가 기준을 사용한다. 작업을 수행한 코딩 agent의 모델과 서비스 추론 모델은 별개다.

## 장애 대응

추천은 정상 대화용 provider slot 하나를 남기며, 일반 요청의 대기나 quota 부족이 있으면
대기열에 쌓지 않고 종료한다. 동일 run과 기준 턴은 한 세트를 재사용한다. 모델 오류와 timeout은
자동 재생성하지 않는다. 프로세스 유실로 lease가 만료된 세트만 같은 입력·pin으로 한 번 복구한다.

`reply_suggestions.generated`, `reply_suggestions.failed`,
`reply_suggestions.stale_discarded`, `reply_suggestions.prefetch_skipped` 이벤트로 추적한다.
이벤트에 대화 원문·추천 문구·키를 기록하지 않는다. SDK 정리가 확인되지 않으면 해당 실행
용량을 반환하지 않는다. 이 경우 프로세스를 재시작해 복구한다.

되돌릴 때는 먼저 public 또는 chat-svc 추천 플래그를 끈다. 대화·점수 데이터는 그대로 유지한다.
코드를 되돌려도 이미 배포된 schema와 콘텐츠 revision을 삭제할 필요는 없다.
