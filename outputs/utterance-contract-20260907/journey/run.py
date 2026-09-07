"""Interactive live journey through the real application services and assessor worker."""

from __future__ import annotations

import argparse
import dataclasses
import hashlib
import json
import subprocess
import sys
import time
from pathlib import Path
from uuid import UUID, uuid4

from relationship_quest_chat.adapters.content.compiled_repository import CompiledContentRepository
from relationship_quest_chat.adapters.http.service import RunStore
from relationship_quest_chat.adapters.llm.role_clients import EnvRoleClientFactory
from relationship_quest_chat.application.pipeline import PipelineFactory
from relationship_quest_chat.content_cli.compiler import AggregateCompiler
from relationship_quest_chat.content_cli.loader import load_data_tree
from relationship_quest_chat.domain.content.aggregates import GenerationModelConfigSelection
from relationship_quest_chat.ports.author import RoleClients
from scripts.pdf_five_character_live import _drain_assessments, load_isolated_provider_env

ROOT = Path(__file__).resolve().parents[3]
OUT = Path(__file__).resolve().parent
CHARACTER = UUID("c6fca6ba-406f-4ec2-a3dd-9677f7215dfe")
CHAPTERS = (
    UUID("74d2ca6b-83b0-4cc4-94c2-5d61e0962166"),
    UUID("4b0be885-922a-406c-9f66-31a048155c93"),
    UUID("d0a2c19d-3ea5-4d37-9f7a-0fcea8a37ac5"),
    UUID("0a7c5ad6-a7a4-42aa-b1a7-f582ee0d6afa"),
)
USER_ID = "live-journey-" + uuid4().hex
BUDGET = 100
CALLS: list[dict] = []
STEPS: list[dict] = []


def write_json(path: Path, value: object) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, default=str) + "\n")


class RecordingClient:
    def __init__(self, inner, role: str):
        self.inner = inner
        self.role = role

    def invoke(self, method: str, request, *args, **kwargs):
        if len(CALLS) >= BUDGET:
            raise RuntimeError("live provider call budget exhausted")
        record = {
            "call": len(CALLS) + 1,
            "role": self.role,
            "method": method,
            "request": dataclasses.asdict(request),
        }
        CALLS.append(record)
        started = time.monotonic()
        try:
            result = getattr(self.inner, method)(request, *args, **kwargs)
            record["completion"] = dataclasses.asdict(result)
            return result
        except Exception as exc:
            record["errorType"] = type(exc).__name__
            record["error"] = str(exc)
            raise
        finally:
            record["elapsedMs"] = round((time.monotonic() - started) * 1000)
            write_json(OUT / "provider-calls.json", CALLS)

    def complete_text_stream(self, request, on_text_delta=None):
        return self.invoke("complete_text_stream", request, on_text_delta)

    def complete_structured(self, request):
        return self.invoke("complete_structured", request)

    def complete_structured_stream(self, request, on_text_delta):
        return self.invoke("complete_structured_stream", request, on_text_delta)


class RecordingFactory:
    def __init__(self):
        self.inner = EnvRoleClientFactory(langfuse_tracing=False)

    def clients_for(self, **kwargs):
        clients = self.inner.clients_for(**kwargs)
        values = {}
        for role in ("dialogue", "assessor", "final", "user_final"):
            client = getattr(clients, role)
            values[role] = RecordingClient(client, role) if client is not None else None
        return RoleClients(
            **values, user_final_model_config_version=clients.user_final_model_config_version
        )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--execute", action="store_true")
    parser.add_argument("--env-file", type=Path)
    args = parser.parse_args()
    selection = GenerationModelConfigSelection.application_policy()
    compiled = AggregateCompiler(ROOT / "data").compile(load_data_tree(ROOT / "data"), selection)
    repository = CompiledContentRepository(compiled)
    plan = {
        "sourceCommit": subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True
        ).strip(),
        "character": "lee-seoyeon",
        "characterUid": str(CHARACTER),
        "chapterUids": [str(x) for x in CHAPTERS],
        "mode": "live-provider-application-services-in-memory",
        "maxRoleCallsIncludingRepairs": BUDGET,
        "maxGatedTurns": 30,
        "maxFreeChatTurns": 10,
        "modelSelection": dataclasses.asdict(selection),
        "dialogue": json.loads(
            (ROOT / "data/models/dialogue-gemini-3-6-flash-native-minimal-v1.json").read_text()
        ),
        "assessor": json.loads(
            (ROOT / "data/models/assessor-gemini-3-6-flash-low-v1.json").read_text()
        ),
        "frameSha256": hashlib.sha256(
            (ROOT / "data/prompt_frames/split-frame-r5-v25.json").read_bytes()
        ).hexdigest(),
        "dialoguePolicy": "adapt to actual replies; no injected assistant history",
        "progressionPolicy": "real assessment and finalize; no seeded PASS or score edits",
        "checks": [
            "chapter locks",
            "three PASS settlements",
            "DATING free chat",
            "register",
            "recall",
            "non-graphic affection",
            "hangup",
            "call carryover",
        ],
        "tracing": False,
        "tts": False,
        "database": False,
    }
    if not args.execute:
        write_json(OUT / "plan.json", plan)
        print(json.dumps(plan, ensure_ascii=False))
        return
    assert json.loads((OUT / "plan.json").read_text()) == plan
    assert not (OUT / "steps.json").exists(), "refusing to overwrite live evidence"
    assert args.env_file is not None
    load_isolated_provider_env(args.env_file)
    factory = PipelineFactory(RecordingFactory(), user_profile_display_name="민준")
    store = RunStore(pipeline_factory=factory, content_repository=repository)
    current = None
    print(json.dumps({"ready": True, "sourceCommit": plan["sourceCommit"]}), flush=True)
    for line in sys.stdin:
        command = json.loads(line)
        record = {"step": len(STEPS) + 1, "command": command, "callsBefore": len(CALLS)}
        started = time.monotonic()
        try:
            operation = command["op"]
            if operation == "open":
                chapter = command["chapter"]
                dto = store.resume_or_create_session(
                    CHARACTER,
                    CHAPTERS[chapter - 1],
                    user_id=USER_ID,
                    idempotency_key=uuid4().hex,
                    user_display_name="민준",
                    meeting_context="ARRANGED_INTRODUCTION" if chapter == 1 else None,
                    background=command.get("background"),
                )
                current = dto["runId"]
            elif operation == "send":
                store.send_message(
                    current,
                    command["message"],
                    user_id=USER_ID,
                    client_message_id=uuid4().hex,
                    allow_terminal_route=False,
                )
                record["assessmentsProcessed"] = _drain_assessments(store)
                dto = store.get(current, user_id=USER_ID)
            elif operation == "finalize":
                dto = store.finalize(current, user_id=USER_ID, client_action_id=uuid4().hex)
            elif operation == "end":
                dto = store.end(current, user_id=USER_ID, client_action_id=uuid4().hex)
            elif operation == "reload":
                store = RunStore(
                    pipeline_factory=factory,
                    content_repository=repository,
                    repository=store._repository,
                )
                dto = store.get(current, user_id=USER_ID) if current else {}
            elif operation == "inspect":
                dto = store.get(current, user_id=USER_ID)
            elif operation == "exit":
                break
            else:
                raise ValueError("unknown operation")
            record["dto"] = dto
            record["journey"] = store.character_journey(CHARACTER, user_id=USER_ID)
            if current in store._runs:
                rec = store._runs[current]
                record["snapshot"] = dataclasses.asdict(rec.snapshot)
                record["contentRef"] = dataclasses.asdict(rec.content.ref)
        except Exception as exc:
            record["errorType"] = type(exc).__name__
            record["error"] = str(exc)
        record["callsAfter"] = len(CALLS)
        record["elapsedMs"] = round((time.monotonic() - started) * 1000)
        STEPS.append(record)
        write_json(OUT / "steps.json", STEPS)
        summary = {k: v for k, v in record.items() if k not in {"snapshot", "dto"}}
        if "dto" in record:
            summary["dto"] = {k: v for k, v in record["dto"].items() if k != "messages"}
            summary["latestMessages"] = record["dto"].get("messages", [])[-2:]
        print(json.dumps(summary, ensure_ascii=False, default=str), flush=True)


if __name__ == "__main__":
    main()
