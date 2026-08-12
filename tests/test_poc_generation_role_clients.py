"""`poc_api.generation.build_role_clients(source)` — 콘텐츠 모델 설정과 `apiKeyEnv`
기반 키 배선 (Phase 3 Task 5, §9.6).

`tests/test_poc_generation.py`는 병행 세션이 소유한 파일이라 이 스위트와 별도로 둔다
— `evaluation.cli`를 import해 그 세션의 `evaluation/` 작업과 수집 단계에서 충돌할 수
있고, `default_role_clients()`(레거시 단일 `GEMINI_API_KEY` 경로)의 회귀 테스트도 그
파일이 계속 소유한다. 이 파일은 신규 `build_role_clients(source)`만 검증한다.
"""

from __future__ import annotations

import importlib
from pathlib import Path

import pytest

from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.poc_api import generation

REPO = Path(__file__).resolve().parents[1]


def _file_source() -> FileContentSource:
    return FileContentSource(REPO / "data")


class NeverCalledClient:
    """제작 단계 테스트에서 provider가 절대 호출되지 않음을 고정한다."""

    def complete_structured(self, request):
        raise AssertionError("provider must not be called during pipeline construction")


def test_build_role_clients_reads_the_key_named_by_the_model_config(monkeypatch):
    """§9.6: 세 역할이 각자 모델 설정의 `apiKeyEnv`가 지목하는 변수를 읽는다.
    현행 세 설정은 모두 `GEMINI_API_KEY`이므로 그 변수 하나로 셋 다 구성된다."""

    monkeypatch.setattr(generation, "load_dotenv", lambda *args, **kwargs: None)
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    seen: list[tuple[str, str]] = []

    def _fake_build(*, config, api_key, langfuse_tracing=False, langfuse_prompt=None):
        seen.append((config.config_version, api_key))
        return NeverCalledClient()

    monkeypatch.setattr(generation, "build_author_client", _fake_build)

    clients = generation.build_role_clients(_file_source())

    assert isinstance(clients, generation.PocRoleClients)
    assert seen == [
        (generation.DIALOGUE_MODEL_CONFIG_VERSION, "test-key"),
        (generation.ASSESSOR_MODEL_CONFIG_VERSION, "test-key"),
        (generation.FINAL_DIALOGUE_MODEL_CONFIG_VERSION, "test-key"),
    ]


def test_build_role_clients_names_the_missing_variable(monkeypatch):
    """vendor를 콘텐츠만으로 갈아끼울 수 있게 되는 순간, 없는 키는 '어느 변수가
    없는지'를 말하며 실패해야 한다(§9.6)."""

    monkeypatch.setattr(generation, "load_dotenv", lambda *args, **kwargs: None)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)

    with pytest.raises(RuntimeError, match="GEMINI_API_KEY"):
        generation.build_role_clients(_file_source())


def test_build_role_clients_reads_the_environment_lazily(monkeypatch):
    """import는 환경을 건드리지 않는다 — 호출 시점에만 읽는다."""

    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    importlib.reload(generation)  # 재import 자체가 예외를 던지지 않아야 한다
