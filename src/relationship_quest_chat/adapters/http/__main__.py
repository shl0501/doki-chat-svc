def main() -> None:
    import argparse

    import uvicorn

    from relationship_quest_chat.config import RuntimeSettings
    from relationship_quest_chat.operations.logging_setup import (
        configure_logging,
        uvicorn_log_config,
    )

    parser = argparse.ArgumentParser(description="Run the Relationship Quest chat API.")
    parser.parse_args()

    # Parse/validate only after argparse option selection, keeping
    # module import and `--help` free of database/provider side effects.
    settings = RuntimeSettings.from_env()
    settings.validate_api()

    # ops 이벤트 JSON 라인이 uvicorn 기본 포맷터에 래핑되지 않게 — 수집기
    # (CloudWatch Logs Insights)는 @message 전체가 JSON 일 때만 필드를 추출한다.
    configure_logging()
    uvicorn.run(
        "relationship_quest_chat.adapters.http.app:app",
        host=settings.api_host,
        port=settings.api_port,
        reload=False,
        log_config=uvicorn_log_config(),
        # 없으면 열린 SSE 연결을 무한정 기다려 ECS stop_timeout 의 SIGKILL 로만 끝난다.
        timeout_graceful_shutdown=settings.api_graceful_shutdown_seconds,
    )


if __name__ == "__main__":
    main()
