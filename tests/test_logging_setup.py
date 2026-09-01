"""프로세스 로깅 배선 — ops 이벤트 JSON 라인이 래핑 없이 stdout 에 닿는가.

`emit_operational_event` 의 산출 라인은 손대지 않는다는 것이 계약이다: 수집기
(CloudWatch Logs Insights)는 @message 전체가 JSON 일 때만 필드를 추출하므로,
접두가 붙는 순간 이벤트 스키마 전체가 무용해진다.
"""

from __future__ import annotations

import io
import json
import logging
import logging.config

from relationship_quest_chat.operations.events import emit_operational_event
from relationship_quest_chat.operations.logging_setup import (
    OpsEventPassthroughFormatter,
    uvicorn_log_config,
)


def _format_through(formatter: logging.Formatter, logger_name: str, message: str) -> str:
    record = logging.LogRecord(
        name=logger_name,
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="%s",
        args=(message,),
        exc_info=None,
    )
    return formatter.format(record)


def test_ops_event_json_line_passes_through_unwrapped() -> None:
    logger = logging.getLogger("test.logging_setup.capture")
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(
        OpsEventPassthroughFormatter("%(asctime)s %(levelname)s %(name)s %(message)s")
    )
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    logger.propagate = False
    try:
        emit_operational_event(logger, "worker.heartbeat", role="assessment")
    finally:
        logger.removeHandler(handler)

    line = stream.getvalue().strip()
    # 라인 전체가 JSON 하나 — 접두·꼬리 없음.
    parsed = json.loads(line)
    assert parsed["event"] == "worker.heartbeat"
    assert parsed["schemaVersion"] == "rqc-ops-event-v1"


def test_plain_log_line_keeps_the_prefix_format() -> None:
    formatter = OpsEventPassthroughFormatter("%(levelname)s %(name)s %(message)s")
    rendered = _format_through(formatter, "relationship_quest_chat.worker", "claimed job 3")
    assert rendered == "INFO relationship_quest_chat.worker claimed job 3"


def test_uvicorn_log_config_shape() -> None:
    config = uvicorn_log_config()
    # True(dictConfig 기본값)면 이미 만들어진 앱 로거가 통째로 침묵한다.
    assert config["disable_existing_loggers"] is False
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        assert config["loggers"][name]["handlers"] == ["default"]
    # 실제 dictConfig 로딩이 되는지까지 — 포맷터 팩토리 경로 오타를 잡는다.
    # (uvicorn 로거만 배선하므로 루트·앱 로거는 건드리지 않는다.)
    logging.config.dictConfig(config)
