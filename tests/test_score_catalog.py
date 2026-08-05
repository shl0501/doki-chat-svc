from __future__ import annotations

from types import SimpleNamespace

from relationship_quest_chat.evaluation.langfuse_gateway import LangfuseEvaluationGateway
from relationship_quest_chat.evaluation.score_catalog import (
    SCORE_CONFIG_DEFINITIONS,
    LangfuseScoreConfigCatalog,
)


class FakeScoreConfigs:
    def __init__(self) -> None:
        self.values = []

    def get(self, *, limit: int):
        assert limit == 100
        return SimpleNamespace(data=self.values)

    def create(self, **kwargs):
        value = SimpleNamespace(
            id=f"config-{len(self.values) + 1}",
            is_archived=False,
            **kwargs,
        )
        self.values.append(value)
        return value


class FakeClient:
    def __init__(self) -> None:
        self.score_configs = FakeScoreConfigs()
        self.api = SimpleNamespace(score_configs=self.score_configs)
        self.score_calls = []

    def score_current_trace(self, **kwargs) -> None:
        self.score_calls.append(kwargs)

    def create_score(self, **kwargs) -> None:
        self.score_calls.append(kwargs)


def test_score_catalog_sync_is_idempotent() -> None:
    client = FakeClient()
    catalog = LangfuseScoreConfigCatalog(client)

    created = catalog.sync()
    unchanged = catalog.sync()

    assert len(created.created) == len(SCORE_CONFIG_DEFINITIONS)
    assert created.unchanged == ()
    assert unchanged.created == ()
    assert len(unchanged.unchanged) == len(SCORE_CONFIG_DEFINITIONS)


def test_score_catalog_defines_final_relationship_scores_from_zero_to_one_hundred() -> None:
    definitions = {definition.name: definition for definition in SCORE_CONFIG_DEFINITIONS}

    for name in (
        "relationship_final_familiarity",
        "relationship_final_trust",
        "relationship_final_comfort",
        "relationship_final_attraction",
    ):
        definition = definitions[name]
        assert definition.data_type.value == "NUMERIC"
        assert definition.min_value == 0
        assert definition.max_value == 100


def test_score_catalog_defines_final_character_act_categories() -> None:
    definitions = {definition.name: definition for definition in SCORE_CONFIG_DEFINITIONS}

    definition = definitions["chapter_final_character_act"]

    assert definition.data_type.value == "CATEGORICAL"
    assert [category.label for category in definition.categories or ()] == [
        "ACCEPT_WITH_CONDITION",
        "DEFER",
        "DECLINE",
        "NO_ACT",
        "ACCEPT",
    ]
    # Pre-existing category values are unchanged; ACCEPT (chapter 2+ PASS act) is
    # appended, not inserted or renumbered.
    assert [category.value for category in definition.categories or ()] == [0, 1, 2, 3, 4]


def test_gateway_links_scores_to_the_named_config() -> None:
    client = FakeClient()
    result = LangfuseScoreConfigCatalog(client).sync()
    expected_id = dict(result.config_ids)["next_date_confirmed"]
    gateway = LangfuseEvaluationGateway(client)

    gateway.score_current_trace(
        name="next_date_confirmed",
        value=True,
        data_type="BOOLEAN",
    )

    assert client.score_calls[0]["config_id"] == expected_id


def test_gateway_links_session_score_to_config_with_idempotency_key() -> None:
    client = FakeClient()
    result = LangfuseScoreConfigCatalog(client).sync()
    expected_id = dict(result.config_ids)["relationship_final_familiarity"]
    gateway = LangfuseEvaluationGateway(client)

    gateway.score_session(
        session_id="chapter-run-001",
        name="relationship_final_familiarity",
        value=42.0,
        data_type="NUMERIC",
    )

    score = client.score_calls[0]
    assert score["session_id"] == "chapter-run-001"
    assert score["config_id"] == expected_id
    assert score["score_id"]


def test_gateway_links_categorical_session_score_to_config() -> None:
    client = FakeClient()
    result = LangfuseScoreConfigCatalog(client).sync()
    expected_id = dict(result.config_ids)["chapter_final_character_act"]
    gateway = LangfuseEvaluationGateway(client)

    gateway.score_session(
        session_id="chapter-run-001",
        name="chapter_final_character_act",
        value="DECLINE",
        data_type="CATEGORICAL",
    )

    score = client.score_calls[0]
    assert score["session_id"] == "chapter-run-001"
    assert score["config_id"] == expected_id
    assert score["value"] == "DECLINE"
