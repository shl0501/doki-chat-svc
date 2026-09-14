"""Private, bounded loopback HTTP/1.1 probe primitives; never writes response bodies."""

from __future__ import annotations

import asyncio
import json
import os
import socket
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit


@dataclass
class Target:
    process: str
    url: str
    method: str = "GET"
    headers: dict = field(default_factory=dict)
    body: str = ""


def validate_target(target):
    parsed = urlsplit(target.url)
    if parsed.scheme != "http" or parsed.hostname not in {"127.0.0.1", "::1", "localhost"}:
        raise ValueError("only disposable loopback HTTP targets are supported")
    if parsed.username or parsed.password or parsed.fragment:
        raise ValueError("target credentials/fragments must not be in URL")
    if target.method not in {"GET", "POST"}:
        raise ValueError("only GET/POST synthetic observer requests are supported")
    if (
        not target.process
        or len(target.process) > 64
        or not all(c.isalnum() or c in "_-" for c in target.process)
    ):
        raise ValueError("process must be an anonymous alphanumeric label")
    for key, value in target.headers.items():
        if any(c in str(key) + str(value) for c in "\r\n"):
            raise ValueError("invalid header")
    return parsed


def load_targets(path):
    data = json.loads(Path(path).read_text())
    if data.get("synthetic_only") is not True:
        raise ValueError("target file must attest synthetic_only=true")
    targets = [Target(**item) for item in data["targets"]]
    if not targets or len(targets) > 1000:
        raise ValueError("require 1..1000 bounded targets")
    for target in targets:
        validate_target(target)
    return targets


def private_report(path, report):
    # Exclusive creation preserves old FAILs and avoids replacing existing evidence.
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as handle:
        json.dump(report, handle, indent=2, allow_nan=False)
        handle.write("\n")


async def connect_sse(target, timeout=10, *, accept_frame=None, receive_buffer=4096):
    """Return a socket only after 200 + SSE MIME + first SSE frame/comment.

    Raw nonblocking socket deliberately avoids StreamReader/kernel-prefetch confusion
    in no-read tests. Chunk framing is decoded before SSE validation; byte totals
    still count wire bytes, including consumed HTTP framing.
    """
    if type(receive_buffer) is not int or not 1024 <= receive_buffer <= 65536:
        raise ValueError("receive buffer must be 1024..65536")
    parsed = validate_target(target)
    loop = asyncio.get_running_loop()
    sock = socket.socket(socket.AF_INET6 if parsed.hostname == "::1" else socket.AF_INET)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, receive_buffer)
    sock.setblocking(False)
    try:
        async with asyncio.timeout(timeout):
            host = "127.0.0.1" if parsed.hostname == "localhost" else parsed.hostname
            await loop.sock_connect(sock, (host, parsed.port or 80))
            body = target.body.encode()
            route = parsed.path or "/"
            if parsed.query:
                route += "?" + parsed.query
            headers = {
                "Host": parsed.netloc,
                "Accept": "text/event-stream",
                "Connection": "close",
                "Content-Length": str(len(body)),
                **target.headers,
            }
            request = (
                f"{target.method} {route} HTTP/1.1\r\n"
                + "".join(f"{key}: {value}\r\n" for key, value in headers.items())
                + "\r\n"
            ).encode() + body
            await loop.sock_sendall(sock, request)
            raw = bytearray()
            while not raw.endswith(b"\r\n\r\n"):
                part = await loop.sock_recv(sock, 1)
                if not part or len(raw) >= 65536:
                    raise ValueError("incomplete_or_oversized_headers")
                raw += part
            lines = bytes(raw).decode("latin1").split("\r\n")
            status = int(lines[0].split()[1])
            if status != 200:
                raise ValueError(f"http_{status}")
            fields = dict(line.lower().split(":", 1) for line in lines[1:] if ":" in line)
            if fields.get("content-type", "").strip().split(";")[0] != "text/event-stream":
                raise ValueError("not_sse")
            transfer = fields.get("transfer-encoding", "").strip()
            if transfer not in {"", "chunked"}:
                raise ValueError("unsupported_transfer_encoding")
            wire_bytes = len(raw)
            chunk_remaining = 0
            chunk_terminator_due = False

            async def wire_read(size):
                nonlocal wire_bytes
                received = bytearray()
                while len(received) < size:
                    part = await loop.sock_recv(sock, size - len(received))
                    if not part:
                        break
                    received += part
                    wire_bytes += len(part)
                    if wire_bytes > 1048576:
                        raise ValueError("oversized_first_frame_wire_framing")
                return bytes(received)

            async def body_byte():
                nonlocal chunk_remaining, chunk_terminator_due
                if transfer != "chunked":
                    return await wire_read(1)
                if chunk_remaining == 0:
                    if chunk_terminator_due and await wire_read(2) != b"\r\n":
                        raise ValueError("invalid_chunk_terminator")
                    line = bytearray()
                    while not line.endswith(b"\r\n"):
                        part = await wire_read(1)
                        if not part or len(line) >= 1024:
                            raise ValueError("invalid_chunk_size_line")
                        line += part
                    size = bytes(line[:-2]).split(b";", 1)[0]
                    if not size or any(c not in b"0123456789abcdefABCDEF" for c in size):
                        raise ValueError("invalid_chunk_size")
                    chunk_remaining = int(size, 16)
                    if chunk_remaining == 0:
                        # Trailers and the terminal chunk cannot terminate an SSE frame.
                        return b""
                    chunk_terminator_due = True
                part = await wire_read(1)
                chunk_remaining -= len(part)
                return part

            # Optional identity handoff: comments may precede accepted. Read no
            # byte beyond the selected frame, even inside an HTTP chunk.
            for _ in range(64):
                frame = bytearray()
                while not (frame.endswith(b"\n\n") or frame.endswith(b"\r\n\r\n")):
                    part = await body_byte()
                    if not part or len(frame) >= 65536:
                        raise ValueError("missing_or_oversized_first_sse_frame")
                    frame += part
                if not any(
                    line.startswith((b":", b"data:", b"event:"))
                    for line in bytes(frame).splitlines()
                ):
                    raise ValueError("invalid_first_sse_frame")
                if accept_frame is None or accept_frame(bytes(frame)):
                    break
            else:
                raise ValueError("accepted_frame_limit_exceeded")
            return sock, wire_bytes
    except BaseException:
        sock.close()
        raise
