"""Compatibility aliases for the generation assembly now owned by application."""

from relationship_quest_chat.application.pipeline import (
    ASSESSOR_MODEL_CONFIG_VERSION,
    DEFAULT_USER_PROFILE_DISPLAY_NAME,
    DIALOGUE_MODEL_CONFIG_VERSION,
    FINAL_DIALOGUE_MODEL_CONFIG_VERSION,
    build_role_clients,
)
from relationship_quest_chat.application.pipeline import (
    PipelineFactory as PocPipelineFactory,
)
from relationship_quest_chat.application.pipeline import (
    RoleClients as PocRoleClients,
)

__all__ = [
    "ASSESSOR_MODEL_CONFIG_VERSION",
    "DEFAULT_USER_PROFILE_DISPLAY_NAME",
    "DIALOGUE_MODEL_CONFIG_VERSION",
    "FINAL_DIALOGUE_MODEL_CONFIG_VERSION",
    "PocPipelineFactory",
    "PocRoleClients",
    "build_role_clients",
]
