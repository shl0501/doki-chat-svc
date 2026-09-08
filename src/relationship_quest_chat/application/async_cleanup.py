"""Join a retained cleanup owner without letting request cancellation stop it."""

from __future__ import annotations

import asyncio

import anyio


async def wait_for_cleanup(task: asyncio.Task, *, timeout_seconds: float = 5.0) -> bool:
    if task.done():
        task.result()
        return True
    deadline = asyncio.get_running_loop().time() + timeout_seconds
    cancelled = False
    completed = False
    # Starlette ASGI 2.3 uses level cancellation. asyncio.shield alone protects
    # the child but leaves this waiter repeatedly cancelled by the AnyIO scope.
    with anyio.CancelScope(shield=True):
        while True:
            remaining = deadline - asyncio.get_running_loop().time()
            if remaining <= 0:
                break
            try:
                await asyncio.wait_for(asyncio.shield(task), timeout=remaining)
                completed = True
                break
            except asyncio.CancelledError:
                if task.cancelled():
                    raise
                cancelled = True
            except TimeoutError:
                break
    if cancelled:
        raise asyncio.CancelledError
    return completed
