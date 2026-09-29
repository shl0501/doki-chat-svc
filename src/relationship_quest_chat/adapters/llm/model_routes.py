"""역할별 모델 호출 순서(model route)를 프로세스 환경에서 정한다.

모델 선택은 콘텐츠가 아니라 배포 설정이다. 역할마다 환경 변수 하나에 model config
revision을 쉼표로 나열하면 첫 값이 기본 모델, 나머지가 순서대로 예비 모델이 된다.
비워 두면 `DEFAULT_MODEL_ROUTES`를 쓴다.

고를 수 있는 값은 저장소 `data/models`에 있는 설정뿐이다(이미지에 함께 실린다). 목록에
없는 revision이나 빈 항목·중복은 조립 시점에 `ModelRouteError`로 거절한다 — 오타가 첫
provider 호출까지 숨어 있지 않게 한다. 운영 앱은 저작용 콘텐츠 소스(`file_source`·
`resolvers`)를 import하지 않으므로, 이 모듈은 설정 파일만 직접 읽고 도메인 파서로 검증한다.

발행된 generation profile의 model config는 콘텐츠 정합성(번들 ↔ 프로필) 검사에만 남고
실제 호출 모델을 정하지 않는다. 실제로 응답한 모델은 completion의 `model`과
`provider.fallback` 운영 이벤트가 기록한다.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from pathlib import Path

from relationship_quest_chat.domain.model_config import WriterModelConfig, parse_model_config

MODEL_ROUTE_ENV: Mapping[str, str] = {
    "dialogue": "RQC_DIALOGUE_MODEL_CONFIGS",
    "assessor": "RQC_ASSESSOR_MODEL_CONFIGS",
    "final": "RQC_FINAL_DIALOGUE_MODEL_CONFIGS",
    "user_final": "RQC_USER_FINAL_MODEL_CONFIGS",
}

# 기본은 Gemini 3.8 Flash(low)이고, 일시적 provider 오류면 3.6 Flash(minimal)로 넘어간다.
DEFAULT_MODEL_ROUTES: Mapping[str, tuple[str, ...]] = {
    "dialogue": (
        "dialogue-gemini-3-8-flash-native-low-v1",
        "dialogue-gemini-3-6-flash-native-minimal-v1",
    ),
    "assessor": (
        "assessor-gemini-3-8-flash-low-v1",
        "assessor-gemini-3-6-flash-minimal-v1",
    ),
    "final": (
        "final-dialogue-gemini-3-8-flash-low-v1",
        "final-dialogue-gemini-3-6-flash-minimal-v1",
    ),
    "user_final": (
        "dialogue-gemini-3-8-flash-low-v1",
        "dialogue-gemini-3-6-flash-minimal-v1",
    ),
}

# 예비를 끝없이 늘리면 한 턴의 최악 지연이 그만큼 길어진다.
MAX_ROUTE_LENGTH = 3
_REVISION = re.compile(r"[a-z0-9][a-z0-9.-]{0,127}\Z")

type ModelRoutes = Mapping[str, tuple[WriterModelConfig, ...]]


class ModelRouteError(ValueError):
    """A model route environment value is malformed or names an unknown config."""


def route_revisions(env: Mapping[str, str], role: str) -> tuple[str, ...]:
    """Return the ordered config revisions for `role` (environment, else default)."""

    name = MODEL_ROUTE_ENV[role]
    raw = env.get(name)
    if raw is None or not raw.strip():
        return DEFAULT_MODEL_ROUTES[role]
    revisions = tuple(part.strip() for part in raw.split(","))
    if any(not revision for revision in revisions):
        raise ModelRouteError(f"{name} has an empty entry")
    if len(set(revisions)) != len(revisions):
        raise ModelRouteError(f"{name} lists a model config twice")
    if len(revisions) > MAX_ROUTE_LENGTH:
        raise ModelRouteError(f"{name} lists more than {MAX_ROUTE_LENGTH} model configs")
    for revision in revisions:
        if not _REVISION.fullmatch(revision):
            raise ModelRouteError(f"{name} has a malformed model config revision")
    return revisions


def resolve_model_routes(
    env: Mapping[str, str], models_dir: Path
) -> dict[str, tuple[WriterModelConfig, ...]]:
    """Resolve every role's route against the shipped `data/models` catalog."""

    routes: dict[str, tuple[WriterModelConfig, ...]] = {}
    for role, name in MODEL_ROUTE_ENV.items():
        routes[role] = tuple(
            _load_model_config(models_dir, name, revision)
            for revision in route_revisions(env, role)
        )
    return routes


def _load_model_config(models_dir: Path, name: str, revision: str) -> WriterModelConfig:
    path = models_dir / f"{revision}.json"
    if not path.is_file():
        raise ModelRouteError(f"{name} names unknown model config {revision}")
    raw = path.read_bytes()
    payload = json.loads(raw)
    if not isinstance(payload, dict):
        raise ModelRouteError(f"model config {revision} root must be an object")
    return parse_model_config(revision, payload, hashlib.sha256(raw).hexdigest())


__all__ = [
    "DEFAULT_MODEL_ROUTES",
    "MAX_ROUTE_LENGTH",
    "MODEL_ROUTE_ENV",
    "ModelRouteError",
    "ModelRoutes",
    "resolve_model_routes",
    "route_revisions",
]
