from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlparse


class ImmutableModelConfigChanged(RuntimeError):
    """Raised when a versioned model configuration mutates in-process."""


@dataclass(frozen=True, slots=True)
class WriterModelConfig:
    config_version: str
    provider: str
    endpoint: str
    base_url: str | None
    api_key_env: str
    model: str
    reasoning_effort: str
    temperature: float | None
    max_output_tokens: int
    timeout_seconds: float
    max_retries: int
    store: bool
    source_digest: str


_MODEL_CONFIG_FIELDS = frozenset(
    {
        "configVersion",
        "provider",
        "endpoint",
        "baseUrl",
        "apiKeyEnv",
        "model",
        "reasoningEffort",
        "temperature",
        "maxOutputTokens",
        "timeoutSeconds",
        "maxRetries",
        "store",
    }
)
_REASONING_EFFORTS = frozenset({"none", "minimal", "low", "medium", "high", "xhigh"})


class LocalModelConfigRegistry:
    _FIELDS = _MODEL_CONFIG_FIELDS
    _REASONING_EFFORTS = _REASONING_EFFORTS

    def __init__(self, directory: Path) -> None:
        self._directory = directory
        self._digests: dict[str, str] = {}

    def resolve(self, version: str) -> WriterModelConfig:
        path = self._directory / f"{version}.json"
        raw = path.read_bytes()
        payload = json.loads(raw)
        if not isinstance(payload, dict):
            raise ValueError(f"model config root must be an object: {path}")
        digest = hashlib.sha256(raw).hexdigest()
        config = parse_model_config(version, payload, digest)
        previous = self._digests.setdefault(version, digest)
        if previous != digest:
            raise ImmutableModelConfigChanged(f"model config {version} changed after it was pinned")
        return config


def parse_model_config(key: str, payload: dict[str, Any], digest: str) -> WriterModelConfig:
    """저장소 중립 모델 설정 파서 (설계 §8.1).

    `apiKeyEnv`는 Phase 3의 벤더별 키 배선(§9.6)이 읽는 필드다 — 검증을 여기서 잃으면
    콘텐츠만으로 vendor를 갈아끼웠을 때 잘못된 키로 호출된다.
    """

    actual = frozenset(payload)
    if actual != _MODEL_CONFIG_FIELDS:
        missing = sorted(_MODEL_CONFIG_FIELDS - actual)
        unknown = sorted(actual - _MODEL_CONFIG_FIELDS)
        raise ValueError(f"model config fields differ; missing={missing}, unknown={unknown}")
    _validate_model_config(payload, key)
    return WriterModelConfig(
        config_version=payload["configVersion"],
        provider=payload["provider"],
        endpoint=payload["endpoint"],
        base_url=payload["baseUrl"],
        api_key_env=payload["apiKeyEnv"],
        model=payload["model"],
        reasoning_effort=payload["reasoningEffort"],
        temperature=payload["temperature"],
        max_output_tokens=payload["maxOutputTokens"],
        timeout_seconds=float(payload["timeoutSeconds"]),
        max_retries=payload["maxRetries"],
        store=payload["store"],
        source_digest=digest,
    )


def _validate_model_config(payload: dict[str, Any], version: str) -> None:
    if payload["configVersion"] != version:
        raise ValueError("model config file name and configVersion differ")
    for field in (
        "configVersion",
        "provider",
        "endpoint",
        "apiKeyEnv",
        "model",
    ):
        if not isinstance(payload[field], str) or not payload[field].strip():
            raise ValueError(f"model config {field} must be non-empty text")
    if not re.fullmatch(r"[A-Z][A-Z0-9_]*", payload["apiKeyEnv"]):
        raise ValueError("model config apiKeyEnv must be an uppercase environment name")
    base_url = payload["baseUrl"]
    if base_url is not None and (not isinstance(base_url, str) or not base_url.strip()):
        raise ValueError("model config baseUrl must be null or non-empty text")
    if payload["endpoint"] not in {"responses", "openai-chat-completions"}:
        raise ValueError("writer model config endpoint transport is unsupported")
    if base_url is not None:
        parsed = urlparse(base_url)
        if (
            parsed.scheme != "https"
            or not parsed.netloc
            or parsed.username is not None
            or parsed.password is not None
            or parsed.query
            or parsed.fragment
        ):
            raise ValueError("model config baseUrl must be a credential-free HTTPS URL")
    if payload["reasoningEffort"] not in _REASONING_EFFORTS:
        raise ValueError("model config reasoningEffort is unsupported")
    temperature = payload["temperature"]
    if temperature is not None and (
        isinstance(temperature, bool)
        or not isinstance(temperature, (int, float))
        or not 0 <= temperature <= 2
    ):
        raise ValueError("model config temperature must be null or 0..2")
    if (
        not isinstance(payload["maxOutputTokens"], int)
        or isinstance(payload["maxOutputTokens"], bool)
        or payload["maxOutputTokens"] < 1
    ):
        raise ValueError("model config maxOutputTokens must be positive")
    timeout = payload["timeoutSeconds"]
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or timeout <= 0:
        raise ValueError("model config timeoutSeconds must be positive")
    retries = payload["maxRetries"]
    if not isinstance(retries, int) or isinstance(retries, bool) or retries < 0:
        raise ValueError("model config maxRetries must be non-negative")
    if not isinstance(payload["store"], bool):
        raise ValueError("model config store must be boolean")
