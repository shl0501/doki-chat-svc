"""Disposable bounded synthetic SSE wire fixture; no product/DB/model implementation.

Prints its OS-assigned loopback port, runs until SIGTERM. Paths: /idle,
/heartbeat, /stream, /flood. Flood is capped at 64 MiB per connection.
"""

from __future__ import annotations

import asyncio
import json
import signal


async def main():
    stop = asyncio.Event()
    asyncio.get_running_loop().add_signal_handler(signal.SIGTERM, stop.set)
    tasks = set()

    async def serve(reader, writer):
        task = asyncio.current_task()
        tasks.add(task)
        try:
            if len(tasks) > 1000:
                writer.write(b"HTTP/1.1 503 Unavailable\r\nContent-Length: 0\r\n\r\n")
                await writer.drain()
                return
            request = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 5)
            path = request.split(b" ")[1]
            writer.write(
                b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\n\r\n"
                b"event: accepted\ndata: synthetic\n\n"
            )
            await writer.drain()
            if path == b"/flood":
                frame = b"data: " + b"x" * 16376 + b"\n\n"
                for _ in range(4096):
                    writer.write(frame)
                    await writer.drain()
            elif path in {b"/heartbeat", b"/stream"}:
                for _ in range(36000):
                    writer.write(
                        b": heartbeat\n\n" if path == b"/heartbeat" else b"data: synthetic\n\n"
                    )
                    await writer.drain()
                    await asyncio.sleep(0.1)
            await reader.read()
        except (OSError, asyncio.IncompleteReadError, TimeoutError):
            pass
        finally:
            writer.close()
            tasks.discard(task)

    server = await asyncio.start_server(serve, "127.0.0.1", 0, limit=65536)
    print(json.dumps({"port": server.sockets[0].getsockname()[1]}), flush=True)
    async with server:
        await stop.wait()
    remaining = list(tasks)
    for task in remaining:
        task.cancel()
    await asyncio.gather(*remaining, return_exceptions=True)


if __name__ == "__main__":
    asyncio.run(main())
