"""Run the unchanged real Chat HTTP app against local PG and a fake provider wire."""

import argparse
import json

from scripts.capacity.fake_provider import configure_runtime, install_provider_boundary
from scripts.capacity.telemetry import (
    configure_telemetry,
    install_event_timestamps,
    instrument_http_pools,
)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--runtime", required=True)
    parser.add_argument(
        "--check", action="store_true", help="validate/import only; no HTTP listener"
    )
    args = parser.parse_args()
    data = configure_runtime(args.runtime)
    configure_telemetry()
    install_event_timestamps()
    instrument_http_pools()
    install_provider_boundary(data)
    from relationship_quest_chat.adapters.http.app import app
    from relationship_quest_chat.config import RuntimeSettings
    from relationship_quest_chat.operations.logging_setup import configure_logging

    settings = RuntimeSettings.from_env()
    settings.validate_api()
    configure_logging()
    print(
        json.dumps(
            {
                "fixture": "chat-local-sdk-wire",
                "executionMode": settings.generation_execution_mode.value,
                "textOnly": settings.text_only_beta,
                "overrides": data.get("CHAT_ENV", {}),
                "providerConcurrency": settings.provider_max_concurrency,
                "providerRPM": settings.provider_rpm,
                "providerTPM": settings.provider_tpm,
                "inlineConcurrency": settings.inline_generation_max_in_flight,
                "dbPool": settings.db_pool_size,
                "dbOverflow": settings.db_max_overflow,
            }
        ),
        flush=True,
    )
    if args.check:
        print(
            "Chat app imports and configuration passed; no database readiness claim.",
            flush=True,
        )
        return
    import uvicorn

    from scripts.capacity.loop_lag import RecordLoopLag

    uvicorn.run(
        RecordLoopLag(app),
        host=settings.api_host,
        port=settings.api_port,
        access_log=False,
        log_config=None,
    )


if __name__ == "__main__":
    main()
