"""Frozen dependency assembly for the private Admin process."""

from __future__ import annotations

from dataclasses import dataclass

from relationship_quest_chat.application.admin.artifacts import (
    CharacterPackArtifactValidator,
    ContentSourceFactory,
)
from relationship_quest_chat.application.admin.drafts import DraftService
from relationship_quest_chat.application.admin.promotions import PromotionService
from relationship_quest_chat.application.admin.queries import AdminQueryService
from relationship_quest_chat.application.admin.rbac import RbacService
from relationship_quest_chat.application.admin.reviews import ReviewService
from relationship_quest_chat.ports.admin_control_plane import AdminRepository
from relationship_quest_chat.ports.content_artifact import ContentArtifactStore
from relationship_quest_chat.ports.content_publication import ContentPublicationGateway


@dataclass(frozen=True, slots=True)
class AdminApplication:
    drafts: DraftService
    reviews: ReviewService
    rbac: RbacService
    queries: AdminQueryService
    promotions: PromotionService


def assemble_admin_application(
    *,
    repository: AdminRepository,
    artifact_store: ContentArtifactStore,
    publication_gateway: ContentPublicationGateway,
    source_factory: ContentSourceFactory,
    environment: str,
) -> AdminApplication:
    artifact_validator = CharacterPackArtifactValidator(
        artifact_store,
        source_factory=source_factory,
    )
    return AdminApplication(
        drafts=DraftService(repository, artifact_validator=artifact_validator),
        reviews=ReviewService(repository),
        rbac=RbacService(repository),
        queries=AdminQueryService(repository),
        promotions=PromotionService(
            repository,
            artifact_validator,
            publication_gateway,
            environment=environment,
        ),
    )


__all__ = ["AdminApplication", "assemble_admin_application"]
