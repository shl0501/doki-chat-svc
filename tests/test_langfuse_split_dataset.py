from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from relationship_quest_chat.evaluation.split_golden_loader import SplitGoldenDatasetLoader
from relationship_quest_chat.evaluation.split_langfuse_gateway import (
    LangfuseSplitDatasetGateway,
)

PROJECT_ROOT = Path(__file__).parents[1]
DATASET_DIR = (
    PROJECT_ROOT / "data" / "evaluation" / "core-split-chapter-golden-v5.3.0"
)


class NotFoundError(Exception):
    pass


class FakeLangfuseClient:
    def __init__(self) -> None:
        self.dataset = None
        self.items = []
        self.flush_count = 0

    def get_dataset(self, name: str):
        if self.dataset is None or self.dataset.name != name:
            raise NotFoundError(name)
        return self.dataset

    def create_dataset(self, **kwargs):
        self.dataset = SimpleNamespace(id="split-dataset-1", items=self.items, **kwargs)
        return self.dataset

    def create_dataset_item(self, **kwargs):
        item = SimpleNamespace(**kwargs)
        self.items.append(item)
        return item

    def flush(self) -> None:
        self.flush_count += 1


def test_split_dataset_sync_is_repository_backed_and_idempotent() -> None:
    snapshot = SplitGoldenDatasetLoader().load(DATASET_DIR)
    client = FakeLangfuseClient()
    gateway = LangfuseSplitDatasetGateway(client)

    created = gateway.sync_dev_dataset(snapshot)
    unchanged = gateway.sync_dev_dataset(snapshot)

    assert created.status == "CREATED"
    assert unchanged.status == "UNCHANGED"
    assert created.item_count == unchanged.item_count == 14
    assert client.flush_count == 1
    assert client.dataset.metadata["manifestHash"] == snapshot.manifest_hash
    assert client.dataset.metadata["sourceOfTruth"] == "repository"
    assert client.items[0].input["turns"]
    assert set(client.items[0].expected_output) == {"expectation", "rubric"}
