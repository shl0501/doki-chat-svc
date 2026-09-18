"""활성 콘텐츠에서 대사 뒤 공략도 칩까지의 실제 간격을 잰다.

Task 2(평가 잡 발행 시점 이동)를 할지 말지를 정하는 숫자를 만든다. 그래서 같은
스크립트가 이동 전(--label baseline)과 이동 후(--label parallel) 두 번 돌고,
--compare가 두 결과 파일을 읽어 차이를 낸다. 재는 값은 SSE 프레임 두 개의 도착
시각 차이뿐이라 발행 시점이 바뀌어도 측정 방법은 그대로다.

한 run을 열고 N턴을 순서대로 보내되, 매 턴마다 GET /v1/runs/{runId}/events를
Last-Event-ID로 이어 붙여 output_ready와 assessment_ready 두 프레임의 도착 시각을
기록한다. 스트림을 먼저 열고 나서 턴을 보내므로 발행과 관측 사이에 빈틈이 없다.

사용:
    uv run python -m scripts.affinity.chip_latency_probe \
        --base-url http://127.0.0.1:8080 --characters 5 --turns 8 \
        --label baseline --out outputs/affinity-chip-latency-20260915
    uv run python -m scripts.affinity.chip_latency_probe --compare \
        --out outputs/affinity-chip-latency-20260915
"""

from __future__ import annotations

import argparse
import json
import threading
import time
import uuid
from collections.abc import Iterator, Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
SESSIONS = ROOT / "outputs" / "character-natural-langfuse-20260914" / "sessions"

# scripts/assessor_context_mode_compare.py와 같은 활성 5인. 턴 대본도 같은 세션
# 기록에서 읽는다 — 새 대본을 지어내면 이유 코드 분포가 달라져 비교가 흔들린다.
ACTIVE_CHARACTERS: tuple[tuple[str, str, str], ...] = (
    (
        "lee-seoyeon",
        "c6fca6ba-406f-4ec2-a3dd-9677f7215dfe",
        "74d2ca6b-83b0-4cc4-94c2-5d61e0962166",
    ),
    (
        "lee-haeun",
        "481c1c0e-d1c8-46c1-bd9c-823660c1e39a",
        "4a0d2292-c644-42ad-852f-97a892854fdd",
    ),
    (
        "han-somin",
        "b505a441-2f48-4616-9c87-d6a16589d7b5",
        "495aea8d-fd46-474b-a1b3-62d718020e03",
    ),
    (
        "park-sera",
        "79a8a81a-aa02-4a97-b4de-36e37bd923ae",
        "8912e677-4f33-47b5-9cc3-a4a5c4c2a9e9",
    ),
    (
        "seo-jian",
        "d52fae6c-e439-4b47-beb7-8c00485be58f",
        "d999f04d-58ec-47d5-863f-551d92f977b2",
    ),
)

# Task 1이 고른 유예 창(adapters/http/generation_sse.ASSESSMENT_GRACE_SECONDS).
# 칩을 이보다 오래 기다리면 그 연결에서는 못 보는 것이라 따로 센다.
GRACE_SECONDS = 20.0


@dataclass(frozen=True, slots=True)
class Sample:
    run_id: str
    turn_no: int
    output_ready_at: float
    assessment_ready_at: float | None
    gap_ms: int | None


@dataclass(frozen=True, slots=True)
class Summary:
    label: str
    count: int
    p50_ms: int
    p95_ms: int
    max_ms: int
    missing: int


def summarize(samples: Sequence[Sample], *, label: str) -> Summary:
    gaps = sorted(item.gap_ms for item in samples if item.gap_ms is not None)
    missing = sum(1 for item in samples if item.gap_ms is None)
    if not gaps:
        return Summary(label=label, count=0, p50_ms=0, p95_ms=0, max_ms=0, missing=missing)

    def percentile(fraction: float) -> int:
        # 최근접 순위. 표본이 수십 개라 보간은 정확도를 더하지 않고 읽기만 어렵게 한다.
        index = max(0, min(len(gaps) - 1, round(fraction * len(gaps) + 0.5) - 1))
        return gaps[index]

    return Summary(
        label=label,
        count=len(gaps),
        p50_ms=percentile(0.50),
        p95_ms=percentile(0.95),
        max_ms=gaps[-1],
        missing=missing,
    )


@dataclass
class Observation:
    """한 턴의 표본과, 그 표본을 어떻게 얻었는지에 대한 진단."""

    sample: Sample
    character: str
    reconnects: int = 0
    closed_before_chip: bool = False
    post_to_output_ready_ms: int | None = None
    error: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)

    def as_row(self) -> dict[str, Any]:
        row = asdict(self.sample)
        row.update(
            character=self.character,
            reconnects=self.reconnects,
            closedBeforeChip=self.closed_before_chip,
            postToOutputReadyMs=self.post_to_output_ready_ms,
            error=self.error,
        )
        row.update(self.extra)
        return row


@dataclass(frozen=True, slots=True)
class Frame:
    event_id: int | None
    event: str
    data: dict[str, Any]
    arrived_at: float


def parse_sse(lines: Iterator[str]) -> Iterator[Frame]:
    """도착한 줄을 프레임으로 모은다. 시각은 data 줄을 읽은 순간으로 잡는다."""

    event_id: int | None = None
    event_name = "message"
    data_parts: list[str] = []
    arrived_at: float | None = None
    for raw in lines:
        line = raw.rstrip("\n").rstrip("\r")
        if line.startswith(":"):
            continue
        if line == "":
            if data_parts and arrived_at is not None:
                try:
                    payload = json.loads("\n".join(data_parts))
                except json.JSONDecodeError:
                    payload = {}
                yield Frame(
                    event_id=event_id,
                    event=event_name,
                    data=payload,
                    arrived_at=arrived_at,
                )
            event_id = None
            event_name = "message"
            data_parts = []
            arrived_at = None
            continue
        name, _, value = line.partition(":")
        value = value[1:] if value.startswith(" ") else value
        if name == "id":
            event_id = int(value) if value.isdigit() else None
        elif name == "event":
            event_name = value
        elif name == "data":
            data_parts.append(value)
            if arrived_at is None:
                arrived_at = time.monotonic()


class Client:
    """chat-svc 내부 API를 그대로 부르는 얇은 클라이언트."""

    def __init__(self, base_url: str, *, user_id: str, token: str, timeout: float = 60.0) -> None:
        import httpx

        self._httpx = httpx
        self.base_url = base_url.rstrip("/")
        self.headers = {"X-User-Id": user_id, "X-RQC-Internal-Token": token}
        self._client = httpx.Client(base_url=self.base_url, headers=self.headers, timeout=timeout)

    def close(self) -> None:
        self._client.close()

    def open_session(self, character_uid: str, chapter_uid: str) -> dict[str, Any]:
        response = self._client.post(
            f"/v1/me/characters/{character_uid}/chapters/{chapter_uid}/session",
            json={},
            headers={"Idempotency-Key": f"chip-probe-{uuid.uuid4()}"},
        )
        response.raise_for_status()
        return response.json()

    def post_turn(self, run_id: str, text: str, client_message_id: str) -> dict[str, Any]:
        response = self._client.post(
            f"/v1/runs/{run_id}/messages",
            json={"userMessage": text, "clientMessageId": client_message_id},
        )
        response.raise_for_status()
        return response.json()

    def post_turn_stream(self, run_id: str, text: str, client_message_id: str) -> None:
        """인라인 토폴로지의 실제 대화 경로. 프레임은 버리고 끝까지 읽기만 한다.

        GENERATION_EXECUTION_MODE=inline인 스택(로컬 compose.inline.env가 그렇다)에서는
        생성이 이 POST 스트림을 쥔 프로세스 안에서 돈다. 평범한 POST /messages는 잡만
        만들고 대사를 만들지 않는다. 칩 시각은 어차피 GET /events에서 재므로 이 스트림은
        대사를 돌리는 역할만 한다.
        """

        with self._client.stream(
            "POST",
            f"/v1/runs/{run_id}/messages:stream",
            json={"userMessage": text, "clientMessageId": client_message_id},
        ) as response:
            response.raise_for_status()
            for _ in response.iter_lines():
                pass

    def drain_opening(self, run_id: str) -> None:
        """대사가 하나도 없는 run이면 오프닝을 커밋시킨다(writer 호출 1회)."""

        with self._client.stream("POST", f"/v1/runs/{run_id}/opening:stream", json={}) as response:
            response.raise_for_status()
            for _ in response.iter_lines():
                pass

    def stream_events(
        self,
        run_id: str,
        *,
        cursor: int | None,
        ready: threading.Event,
        timeout: float,
    ) -> Iterator[Frame]:
        headers = {} if cursor is None else {"Last-Event-ID": str(cursor)}
        with self._httpx.Client(
            base_url=self.base_url,
            headers=self.headers,
            timeout=self._httpx.Timeout(timeout, read=timeout),
        ) as client:
            with client.stream("GET", f"/v1/runs/{run_id}/events", headers=headers) as response:
                response.raise_for_status()
                ready.set()
                yield from parse_sse(response.iter_lines())


def load_turn_texts(slug: str, count: int) -> list[str]:
    path = SESSIONS / f"{slug}--r1.json"
    record = json.loads(path.read_text(encoding="utf-8"))
    texts: list[str] = []
    for turn in sorted(record.get("turns", []), key=lambda item: item.get("turn", 0)):
        text = (turn.get("user") or "").strip()
        if text:
            texts.append(text)
        if len(texts) >= count:
            break
    if len(texts) < count:
        raise RuntimeError(f"{slug}: 세션 기록의 턴이 {len(texts)}개뿐이다({count}개 필요)")
    return texts


class _Reader:
    """events 스트림을 배경에서 읽어 프레임을 모은다."""

    def __init__(self, client: Client, run_id: str, cursor: int | None, timeout: float) -> None:
        self.frames: list[Frame] = []
        self.error: BaseException | None = None
        self.closed = threading.Event()
        self.ready = threading.Event()
        self._stop = threading.Event()
        self._thread = threading.Thread(
            target=self._run, args=(client, run_id, cursor, timeout), daemon=True
        )

    def _run(self, client: Client, run_id: str, cursor: int | None, timeout: float) -> None:
        try:
            for frame in client.stream_events(
                run_id, cursor=cursor, ready=self.ready, timeout=timeout
            ):
                self.frames.append(frame)
                if self._stop.is_set():
                    break
        except BaseException as error:  # noqa: BLE001 - 진단용으로 그대로 남긴다
            self.error = error
        finally:
            self.ready.set()
            self.closed.set()

    def start(self) -> None:
        self._thread.start()
        self.ready.wait(timeout=10.0)

    def stop(self) -> None:
        self._stop.set()


def collect_run(
    client: Client,
    *,
    slug: str,
    character_uid: str,
    chapter_uid: str,
    turns: int,
    wait_seconds: float,
    transport: str,
) -> list[Observation]:
    run = client.open_session(character_uid, chapter_uid)
    run_id = str(run["runId"])
    if not run.get("messages"):
        client.drain_opening(run_id)
    texts = load_turn_texts(slug, turns)

    observations: list[Observation] = []
    cursor: int | None = None
    for index, text in enumerate(texts, start=1):
        observation, cursor = collect_turn(
            client,
            run_id=run_id,
            slug=slug,
            turn_index=index,
            text=text,
            cursor=cursor,
            wait_seconds=wait_seconds,
            transport=transport,
        )
        observations.append(observation)
        print(json.dumps(observation.as_row(), ensure_ascii=False), flush=True)
    return observations


def collect_turn(
    client: Client,
    *,
    run_id: str,
    slug: str,
    turn_index: int,
    text: str,
    cursor: int | None,
    wait_seconds: float,
    transport: str,
) -> tuple[Observation, int | None]:
    reader = _Reader(client, run_id, cursor, timeout=wait_seconds + 15.0)
    reader.start()
    posted_at = time.monotonic()
    client_message_id = f"chip-probe-{run_id}-{turn_index}"
    if transport == "stream":
        # 인라인 스택에서는 이 스트림이 대사를 돌린다. 배경에서 끝까지 읽어 버린다.
        poster = threading.Thread(
            target=client.post_turn_stream,
            args=(run_id, text, client_message_id),
            daemon=True,
        )
        poster.start()
    else:
        client.post_turn(run_id, text, client_message_id)

    deadline = posted_at + wait_seconds
    output_ready: Frame | None = None
    chip: Frame | None = None
    seen = 0
    reconnects = 0
    closed_before_chip = False
    turn_no: int | None = None

    while time.monotonic() < deadline:
        while seen < len(reader.frames):
            frame = reader.frames[seen]
            seen += 1
            if frame.event_id is not None:
                cursor = frame.event_id
            if frame.event == "output_ready" and output_ready is None:
                output_ready = frame
                turn_no = frame.data.get("turnNo")
            elif frame.event == "assessment_ready" and chip is None:
                if turn_no is None or frame.data.get("turnNo") == turn_no:
                    chip = frame
        if output_ready is not None and chip is not None:
            break
        if reader.closed.is_set():
            if output_ready is not None and chip is None:
                closed_before_chip = True
            if reader.error is not None and output_ready is None:
                break
            # 유예가 끝났거나 스트림이 닫혔다. 칩은 durable 행이므로 커서를 이어
            # 다시 붙어 기다린다. 이 재접속 횟수가 유예 창의 적정성을 말해 준다.
            reconnects += 1
            reader = _Reader(client, run_id, cursor, timeout=wait_seconds + 15.0)
            reader.start()
        time.sleep(0.05)

    reader.stop()

    if output_ready is None:
        sample = Sample(
            run_id=run_id,
            turn_no=turn_index,
            output_ready_at=0.0,
            assessment_ready_at=None,
            gap_ms=None,
        )
        return (
            Observation(
                sample=sample,
                character=slug,
                reconnects=reconnects,
                error=f"output_ready 없음: {reader.error!r}",
            ),
            cursor,
        )

    gap_ms = (
        None if chip is None else int(round((chip.arrived_at - output_ready.arrived_at) * 1000))
    )
    sample = Sample(
        run_id=run_id,
        turn_no=int(turn_no if turn_no is not None else turn_index),
        output_ready_at=output_ready.arrived_at,
        assessment_ready_at=None if chip is None else chip.arrived_at,
        gap_ms=gap_ms,
    )
    return (
        Observation(
            sample=sample,
            character=slug,
            reconnects=reconnects,
            closed_before_chip=closed_before_chip,
            post_to_output_ready_ms=int(round((output_ready.arrived_at - posted_at) * 1000)),
        ),
        cursor,
    )


def results_path(out_dir: Path, label: str) -> Path:
    return out_dir / ("results.jsonl" if label == "baseline" else f"results-{label}.jsonl")


def write_results(out_dir: Path, label: str, observations: Sequence[Observation]) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    path = results_path(out_dir, label)
    with path.open("w", encoding="utf-8") as handle:
        for observation in observations:
            row = observation.as_row()
            row["label"] = label
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")
    return path


def read_results(path: Path) -> list[Sample]:
    samples: list[Sample] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        samples.append(
            Sample(
                run_id=row["run_id"],
                turn_no=row["turn_no"],
                output_ready_at=row["output_ready_at"],
                assessment_ready_at=row["assessment_ready_at"],
                gap_ms=row["gap_ms"],
            )
        )
    return samples


def render_report(summary: Summary, observations: Sequence[Observation]) -> str:
    verdict = (
        "표본 없음"
        if summary.count == 0
        else (
            f"p50 {summary.p50_ms / 1000:.1f}s / p95 {summary.p95_ms / 1000:.1f}s / "
            f"max {summary.max_ms / 1000:.1f}s, 칩 없음 {summary.missing}턴"
        )
    )
    late = sum(1 for item in observations if item.closed_before_chip)
    total = summary.count + summary.missing
    lines = [
        f"# 공략도 칩 도착 지연 — {summary.label}",
        "",
        f"**{verdict}**",
        "",
        f"- 표본 {total}턴 (칩 도착 {summary.count}, 미도착 {summary.missing})",
        f"- p50 {summary.p50_ms}ms / p95 {summary.p95_ms}ms / max {summary.max_ms}ms",
        f"- 유예 창 {GRACE_SECONDS:.0f}s 안에 같은 연결로 받지 못한 턴 {late}개",
        "",
        "| character | run | turn | output_ready→chip (ms) | 재접속 | 유예 내 도착 |",
        "|---|---|---:|---:|---:|---|",
    ]
    for item in observations:
        gap = "—" if item.sample.gap_ms is None else str(item.sample.gap_ms)
        arrived = "아니오" if item.closed_before_chip else "예"
        lines.append(
            f"| {item.character} | {item.sample.run_id[:12]} | {item.sample.turn_no} | "
            f"{gap} | {item.reconnects} | {arrived} |"
        )
    return "\n".join(lines) + "\n"


def compare(out_dir: Path) -> str:
    baseline = summarize(read_results(results_path(out_dir, "baseline")), label="baseline")
    parallel = summarize(read_results(results_path(out_dir, "parallel")), label="parallel")
    delta = baseline.p50_ms - parallel.p50_ms
    return (
        f"baseline p50 {baseline.p50_ms}ms / p95 {baseline.p95_ms}ms (n={baseline.count})\n"
        f"parallel p50 {parallel.p50_ms}ms / p95 {parallel.p95_ms}ms (n={parallel.count})\n"
        f"p50 차이 {delta}ms\n"
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="공략도 칩 도착 지연 프로브")
    parser.add_argument("--base-url", default="http://127.0.0.1:8080")
    parser.add_argument("--characters", type=int, default=5)
    parser.add_argument("--turns", type=int, default=8)
    parser.add_argument("--label", default="baseline")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--user-id", default=None, help="X-User-Id (기본: 실행마다 새 UUID)")
    parser.add_argument("--token", default="local-chat-token", help="X-RQC-Internal-Token")
    parser.add_argument(
        "--wait-seconds",
        type=float,
        default=90.0,
        help="한 턴에서 output_ready와 칩을 기다리는 상한",
    )
    parser.add_argument("--compare", action="store_true", help="--out의 두 결과 파일을 견준다")
    parser.add_argument(
        "--transport",
        choices=("stream", "accept"),
        default="stream",
        help="stream=POST /messages:stream(인라인), accept=POST /messages(생성 워커 토폴로지)",
    )
    args = parser.parse_args(argv)

    if args.compare:
        print(compare(args.out), end="")
        return 0

    user_id = args.user_id or f"chip-probe-{uuid.uuid4().hex[:12]}"
    client = Client(args.base_url, user_id=user_id, token=args.token)
    observations: list[Observation] = []
    try:
        for slug, character_uid, chapter_uid in ACTIVE_CHARACTERS[: args.characters]:
            observations.extend(
                collect_run(
                    client,
                    slug=slug,
                    character_uid=character_uid,
                    chapter_uid=chapter_uid,
                    turns=args.turns,
                    wait_seconds=args.wait_seconds,
                    transport=args.transport,
                )
            )
    finally:
        client.close()

    summary = summarize([item.sample for item in observations], label=args.label)
    path = write_results(args.out, args.label, observations)
    report = render_report(summary, observations)
    report_name = "report.md" if args.label == "baseline" else f"report-{args.label}.md"
    (args.out / report_name).write_text(report, encoding="utf-8")
    print(report)
    print(f"results: {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
