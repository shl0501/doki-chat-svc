"""One owned synthetic API-client TCP fault case; never vendor traffic.

Each invocation creates a fresh fixture through the existing runtime owner.
The runtime retains process/container cleanup; this module does not kill services.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
from pathlib import Path
from types import SimpleNamespace

from scripts.capacity.fake_provider import output_text


def profile_for(mode, characters=500, chunk_characters=1, provider_seconds=12, duration=45):
    from scripts.capacity.profiles import load_profile

    if mode not in {"no-read", "trickle", "reading"}:
        raise ValueError("unknown TCP observation mode")
    if (
        type(characters) is not int
        or not 2 <= characters <= 500
        or type(chunk_characters) is not int
        or not 1 <= chunk_characters <= 256
        or type(provider_seconds) not in (float, int)
        or not 1 <= provider_seconds <= 30
        or type(duration) not in (float, int)
        or not provider_seconds + 5 <= duration <= 60
    ):
        raise ValueError("bounded synthetic parameters required before fixture creation")
    text = output_text("dialogue", {}, dialogue_characters=characters)
    # Check segmentation offline; the explicit bound above enforces length.
    # TextSegment itself only validates its identifier.
    from relationship_quest_chat.domain.chapter_output_contracts import CharacterDialogueValidator
    from relationship_quest_chat.domain.turn_output import character_text_segments

    CharacterDialogueValidator().validate_text(text)
    character_text_segments(text)
    profile = load_profile("normal-1000-probe", workers=1)
    profile.update(
        name=f"api-backpressure-{mode}",
        users=1,
        active_users=1,
        rate=0.15,
        duration=1,
        lifecycle_overhead_seconds=90,
        api_http_replicas=1,
        api_sender_probe_id="BoundedSenderOne",
        execution_state=True,
        process_owned_generation=True,
        run_events=True,
        session_heads=True,
        bound_run_admission=True,
        event_driven_recovery=True,
        backpressure=dict(
            mode=mode,
            characters=characters,
            chunk_characters=chunk_characters,
            provider_seconds=provider_seconds,
            duration=duration,
        ),
    )
    return profile


def opening_owner(runtime_path, api_turn_id, user):
    from scripts.capacity.audit import _connection, _rows

    with _connection(runtime_path, "api") as conn:
        rows = _rows(
            conn,
            "SELECT chat_svc_run_id FROM chat_stream_turn "
            "WHERE id=%s AND member_id=%s AND character_id=%s AND status='completed'",
            (api_turn_id, user.member_id, user.character_id),
        )
    if len(rows) != 1 or not rows[0]["chat_svc_run_id"]:
        raise ValueError("exact completed opening binding required")
    run_id = rows[0]["chat_svc_run_id"]
    with _connection(runtime_path, "chat") as conn:
        rows = _rows(conn, "SELECT user_id FROM runtime.chapter_runs WHERE id=%s", (run_id,))
    if len(rows) != 1:
        raise ValueError("exact canonical opening owner required")
    return run_id, rows[0]["user_id"]


async def reading_control(config, output, user, measurements, fixture):
    """Validate real SDK/public-stream/canonical output before a TCP fault case."""
    import httpx

    from scripts.capacity.driver import Driver
    from scripts.capacity.transport_probe import private_report
    from scripts.probe_api_client_backpressure import inspect_canonical

    async with (
        asyncio.timeout(45),
        httpx.AsyncClient(
            base_url=config["API_URLS"][0],
            timeout=40,
            trust_env=False,
            headers={"X-Capacity-Probe-Id": config["PROFILE"]["api_sender_probe_id"],
                 "X-RQC-Internal-Token": config["INTERNAL_TOKEN"]},
        ) as client,
    ):
        driver = Driver(client, measurements, SimpleNamespace(stream_deadline=40))
        ok, frames, _ = await driver.stream(
            user,
            f"/api/v1/conversations/{user.character_id}/messages:stream",
            json.loads(fixture["target"]["body"]),
            "message",
            client_message_id=fixture["client_message_id"],
        )
        accepted = [frame for frame in frames if frame["event"] == "accepted"]
        ready = [frame for frame in frames if frame["event"] == "output_ready"]
        if not ok or len(accepted) != 1 or len(ready) != 1:
            raise ValueError("reading control requires one accepted and READY frame")
        data = accepted[0]["data"]
        identity = dict(
            job_id=data["generationJobId"],
            attempt=data["attempt"],
            turn_no=data["turnNo"],
            accepted_event_id=int(accepted[0]["id"]),
        )
        canonical = await asyncio.to_thread(inspect_canonical, fixture, identity)
        checks = dict(
            exact_identity=canonical["identity_exact"],
            canonical_ready=canonical["status"] == "READY",
            exact_dialogue=canonical["dialogue_exact"],
            lease_released=canonical["lease_released"],
            exact_terminal=canonical["terminals"]
            == [dict(event_id=int(ready[0]["id"]), event_type="output_ready")],
            exact_committed_turn=canonical["committed_turn_no"] == identity["turn_no"],
        )
        report = dict(
            result="OBSERVED" if all(checks.values()) else "FAIL",
            checks=checks,
            scope="fully reading synthetic control; no backpressure qualification",
            canonical=canonical,
            frame_count=len(frames),
        )
        private_report(output / "reading-control.json", report)
        return 0 if all(checks.values()) else 1


async def case(*, config, output, processes, inventory, descriptors, launch):
    import httpx

    from scripts.capacity.driver import Driver, User
    from scripts.capacity.measure import Measurements
    from scripts.capacity.transport_probe import private_report
    from scripts.probe_api_client_backpressure import probe

    settings = config["PROFILE"]["backpressure"]
    seed = json.loads((output / "seed.json").read_text())
    row = seed["members"][0]
    user = User(
        int(row.get("member_id", row.get("id"))),
        row.get("token", row.get("access_token")),
        int(seed["character_id"]),
    )
    measurements = Measurements(output / "preparation")
    try:
        async with (
            asyncio.timeout(60),
            httpx.AsyncClient(
                base_url=config["API_URLS"][0], timeout=30, trust_env=False
            ) as client,
        ):
            driver = Driver(client, measurements, SimpleNamespace(stream_deadline=30))
            if not await driver.begin(user):
                raise ValueError("opening preparation failed")
            opening = measurements.expected[-1]
            run_id, owner_id = await asyncio.to_thread(
                opening_owner, output / "runtime.json", opening["api_turn_id"], user
            )
            async with httpx.AsyncClient(timeout=3, trust_env=False) as control:
                response = await control.post(
                    config["FAKE_URL"] + "/control",
                    headers={"X-RQC-Internal-Token": config["INTERNAL_TOKEN"]},
                    json=dict(
                        role="dialogue",
                        delay_seconds=settings["provider_seconds"],
                        dialogue_characters=settings["characters"],
                        chunk_characters=settings["chunk_characters"],
                    ),
                )
                response.raise_for_status()
        message = "오늘은 차분히 이야기를 나누고 싶어요."
        dialogue = output_text("dialogue", {}, dialogue_characters=settings["characters"])
        client_message_id = "synthetic-bounded-backpressure-one"
        private = dict(
            synthetic_only=True,
            run_id=run_id,
            owner_id=owner_id,
            client_message_id=client_message_id,
            user_sha256=hashlib.sha256(message.encode()).hexdigest(),
            dialogue_sha256=hashlib.sha256(dialogue.encode()).hexdigest(),
            probe_id=config["PROFILE"]["api_sender_probe_id"],
            internal_token=config["INTERNAL_TOKEN"],
            chat_url=config["CHAT_URL"],
            fake_url=config["FAKE_URL"],
            synthetic_output=dict(
                draft_bytes=len(dialogue.encode()), provider_seconds=settings["provider_seconds"]
            ),
            target=dict(
                process="api-http-0",
                url=config["API_URLS"][0]
                + f"/api/v1/conversations/{user.character_id}/messages:stream",
                method="POST",
                headers={
                    "Authorization": f"Bearer {user.token}",
                    "Content-Type": "application/json",
                },
                body=json.dumps({"message": message, "client_message_id": client_message_id}),
            ),
        )
        private_report(
            output / "backpressure-parameters.json",
            {
                **settings,
                "synthetic_only": True,
                "performance_qualification": False,
                "dialogue_utf8_bytes": len(dialogue.encode()),
                "fake_provider_sha256": hashlib.sha256(
                    (Path(__file__).parent / "fake_provider.py").read_bytes()
                ).hexdigest(),
            },
        )
        fixture_path = output / "private-backpressure.json"
        private_report(fixture_path, private)
        previous = os.environ.get("RQC_API_BP_DATABASE_URL")
        os.environ["RQC_API_BP_DATABASE_URL"] = config["RQC_DATABASE_URL"]
        try:
            if settings["mode"] == "reading":
                return await reading_control(config, output, user, measurements, private)
            return await probe(
                SimpleNamespace(
                    fixture=fixture_path,
                    output=output / "backpressure.json",
                    mode=settings["mode"],
                    duration=settings["duration"],
                )
            )
        finally:
            if previous is None:
                os.environ.pop("RQC_API_BP_DATABASE_URL", None)
            else:
                os.environ["RQC_API_BP_DATABASE_URL"] = previous
    except Exception as exc:
        private_report(
            output / "preparation-failure.json",
            {"result": "FAIL", "error_type": type(exc).__name__},
        )
        return 1
    finally:
        measurements.output.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("no-read", "trickle", "reading"), required=True)
    parser.add_argument("--api-source", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--characters", type=int, default=500)
    parser.add_argument("--chunk-characters", type=int, default=1)
    parser.add_argument("--provider-seconds", type=float, default=12)
    parser.add_argument("--duration", type=float, default=45)
    args = parser.parse_args()
    profile = profile_for(
        args.mode, args.characters, args.chunk_characters, args.provider_seconds, args.duration
    )
    from scripts.capacity.runtime import execute

    return execute(
        profile,
        api_source=args.api_source,
        output=args.output,
        case_runner=lambda **kwargs: asyncio.run(case(**kwargs)),
    )


if __name__ == "__main__":
    raise SystemExit(main())
