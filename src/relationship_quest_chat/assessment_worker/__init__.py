"""assessment-worker — assessment outbox의 폴링 워커 (스펙 §6·§6.1).

chat-svc와 **같은 코드베이스·같은 이미지의 다른 엔트리포인트**다. HTTP 서버가 없고 도메인·
저장소 코드를 API와 공유한다. 실행은 `python -m relationship_quest_chat.assessment_worker`
(또는 콘솔 스크립트 `relationship-quest-assessment-worker`; 구 이름
`relationship-quest-chat-worker` / `relationship_quest_chat.chat_worker`는 한 주기 별칭).
"""

from relationship_quest_chat.assessment_worker.loop import AssessmentWorker, WorkerConfig

__all__ = ["AssessmentWorker", "WorkerConfig"]
