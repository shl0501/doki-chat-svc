import pytest

from scripts.capacity.fake_provider import ControlState, output_text


def test_opt_in_dialogue_is_exact_bounded_utf8_and_default_unchanged():
    baseline = output_text("dialogue", {})
    assert len(output_text("dialogue", {}, dialogue_characters=8000)) == 8000
    assert output_text("dialogue", {}) == baseline
    with pytest.raises(ValueError):
        output_text("dialogue", {}, dialogue_characters=8001)


def test_dialogue_controls_are_bounded_and_other_roles_cannot_enlarge_output():
    control = ControlState()
    control.update({"role": "dialogue", "dialogue_characters": 8000, "chunk_characters": 1})
    assert control.controls["dialogue"]["chunk_characters"] == 1
    for body in [
        {"role": "dialogue", "dialogue_characters": 8001},
        {"role": "dialogue", "chunk_characters": 0},
        {"role": "assessment", "dialogue_characters": 8000},
        {"role": "dialogue", "dialogue_characters": True},
    ]:
        with pytest.raises(ValueError):
            control.update(body)
    assert control.controls["dialogue"]["dialogue_characters"] == 8000


def test_sized_provider_stream_preserves_exact_text_in_small_native_chunks():
    import json

    from fastapi.testclient import TestClient

    from scripts.capacity.fake_provider import create_fake_app

    with TestClient(create_fake_app("secret")) as client:
        headers = {"X-RQC-Internal-Token": "secret", "X-Capacity-Role": "dialogue"}
        assert (
            client.post(
                "/control",
                headers=headers,
                json={
                    "role": "dialogue",
                    "delay_seconds": 0,
                    "dialogue_characters": 32,
                    "chunk_characters": 1,
                },
            ).status_code
            == 200
        )
        response = client.post(
            "/v1beta/models/synthetic:streamGenerateContent", headers=headers, json={}
        )
        pieces = [
            json.loads(line[6:])["candidates"][0]["content"]["parts"][0]["text"]
            for line in response.text.splitlines()
            if line.startswith("data: ")
        ]
        assert len(pieces) == 32 and all(len(piece) == 1 for piece in pieces)
        assert "".join(pieces) == output_text("dialogue", {}, dialogue_characters=32)
        metrics = client.get("/metrics", headers=headers).json()["roles"]["dialogue"]
        assert metrics["active"] == 0 and metrics["completed"] == 1


@pytest.mark.parametrize(
    "parameters",
    [
        {"characters": 8001},
        {"characters": True},
        {"chunk_characters": 0},
        {"chunk_characters": 257},
        {"provider_seconds": float("nan")},
        {"duration": 61},
    ],
)
def test_invalid_fixture_parameters_fail_before_runtime(parameters):
    from scripts.capacity.api_backpressure_fixture import profile_for

    with pytest.raises(ValueError):
        profile_for("no-read", **parameters)


def test_valid_fixture_keeps_role_hook_and_synthetic_limits():
    from scripts.capacity.api_backpressure_fixture import profile_for

    profile = profile_for("trickle")
    assert profile["users"] == profile["active_users"] == profile["api_http_replicas"] == 1
    assert profile["api_sender_probe_id"] == "BoundedSenderOne"
    assert profile["backpressure"]["characters"] == 8000
