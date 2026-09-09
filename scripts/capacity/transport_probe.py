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


async def connect_sse(target, timeout=10):
    """Return a socket only after 200 + SSE MIME + first SSE frame/comment.

    Raw nonblocking socket deliberately avoids StreamReader/kernel-prefetch confusion
    in no-read tests. HTTP chunk metadata is tolerated, and byte totals are wire bytes.
    """
    parsed = validate_target(target)
    loop = asyncio.get_running_loop()
    sock = socket.socket(socket.AF_INET6 if parsed.hostname == "::1" else socket.AF_INET)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4096)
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
            frame = bytearray()
            while not (frame.endswith(b"\n\n") or frame.endswith(b"\r\n\r\n")):
                part = await loop.sock_recv(sock, 1)
                if not part or len(frame) >= 65536:
                    raise ValueError("missing_or_oversized_first_sse_frame")
                frame += part
            if not any(
                line.startswith((b":", b"data:", b"event:")) for line in bytes(frame).splitlines()
            ):
                raise ValueError("invalid_first_sse_frame")
            return sock, len(raw) + len(frame)
    except BaseException:
        sock.close()
        raise
