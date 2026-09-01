"""프로세스 로깅 배선 — ops 이벤트 JSON 라인을 래핑 없이 stdout 으로.

`emit_operational_event`(events.py)는 검증된 JSON 한 줄을 만들지만, 그 줄이
stdout 에 어떻게 실리는지는 프로세스 로깅 설정 몫이다. API 프로세스는 지금까지
`basicConfig` 를 부르지 않아 uvicorn 기본 포맷터가 `INFO:     {"event"...}` 로
래핑했고(수집기가 JSON 필드를 추출하지 못한다), 생성·발표 워커는 핸들러가
아예 없어 INFO 이벤트가 lastResort(WARNING 미만 버림)에 걸려 유실됐다.

여기서 한 가지만 한다: JSON 한 줄로 온 메시지는 손대지 않고 통과시키고,
그 외 일반 로그에만 접두 포맷을 붙인다. `emit_operational_event` 자체는
건드리지 않는다 — caplog 로 이벤트를 검증하는 테스트가 로거·메시지 원형에
기대고 있고, 포맷터 층에서 해결하는 편이 어느 쪽 계약도 깨지 않는다.
"""

from __future__ import annotations

import logging
import sys

_PREFIX_FORMAT = "%(asctime)s %(levelname)s %(name)s %(message)s"


class OpsEventPassthroughFormatter(logging.Formatter):
    """JSON 한 줄(ops 이벤트)은 무접두 통과, 그 외에는 접두 포맷."""

    def format(self, record: logging.LogRecord) -> str:
        message = record.getMessage()
        if message.startswith("{\"") and not record.exc_info:
            return message
        return super().format(record)


def _handler() -> logging.StreamHandler:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(OpsEventPassthroughFormatter(_PREFIX_FORMAT))
    return handler


def configure_logging(level: int = logging.INFO) -> None:
    logging.basicConfig(level=level, handlers=[_handler()], force=True)


def uvicorn_log_config() -> dict:
    """uvicorn 의 자체 dictConfig 를 대체한다 — 같은 포맷터·stdout 으로.

    `disable_existing_loggers: False` 가 필수다. True(dictConfig 기본값)면
    이미 만들어진 앱 로거들이 통째로 침묵한다.
    """
    return {
        "version": 1,
        "disable_existing_loggers": False,
        "formatters": {
            "ops_passthrough": {
                "()": f"{__name__}.OpsEventPassthroughFormatter",
                "format": _PREFIX_FORMAT,
            },
        },
        "handlers": {
            "default": {
                "class": "logging.StreamHandler",
                "formatter": "ops_passthrough",
                "stream": "ext://sys.stdout",
            },
        },
        "loggers": {
            "uvicorn": {"handlers": ["default"], "level": "INFO", "propagate": False},
            "uvicorn.error": {"handlers": ["default"], "level": "INFO", "propagate": False},
            "uvicorn.access": {"handlers": ["default"], "level": "INFO", "propagate": False},
        },
    }
