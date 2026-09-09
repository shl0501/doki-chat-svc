from types import SimpleNamespace

import pytest

from scripts.capacity.restore_audit import (
    archive_inventory,
    evaluate_delivery,
    remove_owned_container,
)


def test_restored_delivery_requires_exact_ack_identity_and_complete_drain():
    receipt = dict(
        event_id="e1", digest="abc", schema_version=1, state="applied", ack_pending=False
    )
    tombstone = dict(event_id="e1", digest="abc", schema_version=1)
    zero = dict(events=0, reservations=0, producers=0, credits=0)
    anchor = dict(receipts=[("e1", "abc", 1)], tombstones=[("e1", "abc", 1)])
    assert evaluate_delivery([receipt], [tombstone], zero, anchor)["ok"]
    for receipts, tombstones, counts in [
        ([receipt], [], zero),
        ([], [tombstone], zero),
        ([receipt | {"ack_pending": True}], [tombstone], zero),
        ([receipt | {"state": "deferred"}], [tombstone], zero),
        ([receipt], [tombstone | {"digest": "other"}], zero),
        ([receipt], [tombstone | {"schema_version": 2}], zero),
        ([receipt, receipt], [tombstone], zero),
        ([receipt], [tombstone], zero | {"producers": 1}),
        ([], [], zero),
    ]:
        assert not evaluate_delivery(receipts, tombstones, counts, anchor)["ok"]
    extended = {key: value + [("e2", "def", 1)] for key, value in anchor.items()}
    assert not evaluate_delivery([receipt], [tombstone], zero, extended)["ok"]


def test_archive_inventory_is_independent_of_provided_observations(tmp_path):
    path = tmp_path / "archive.sql"
    path.write_text(
        "COPY public.video_chatting (id) FROM stdin;\ncall1\ncall2\n\\.\n"
        "COPY runtime.chapter_runs (id) FROM stdin;\nrun1\nrun2\n\\.\n"
        "COPY public.chat_run_event_receipt (digest, event_id, schema_version) FROM stdin;\n"
        "abc\te1\t1\n\\.\n"
        "COPY runtime.run_event_tombstones (event_id, digest, schema_version) FROM stdin;\n"
        "e1\tabc\t1\n\\.\n"
    )
    anchor = archive_inventory(path)
    assert anchor == dict(
        calls=2, runs=2, receipts=[("e1", "abc", 1)], tombstones=[("e1", "abc", 1)]
    )
    path.write_text(path.read_text().removesuffix("\\.\n"))
    with pytest.raises(ValueError):
        archive_inventory(path)


@pytest.mark.parametrize("label,code", [("someone-else", 0), ("", 1)])
def test_restore_cleanup_never_deletes_without_positive_ownership(monkeypatch, label, code):
    calls = []

    def execute(args, **kwargs):
        calls.append(args)
        return SimpleNamespace(returncode=code, stdout=label)

    monkeypatch.setattr("scripts.capacity.restore_audit.subprocess.run", execute)
    with pytest.raises(RuntimeError):
        remove_owned_container("unique-task-container", "our-label")
    assert len(calls) == 1
    assert calls[0][1] == "inspect"
