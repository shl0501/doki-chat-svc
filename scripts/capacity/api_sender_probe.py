"""Opt-in synthetic harness instrumentation; no product application modifications."""
from __future__ import annotations

import asyncio
import hmac
import socket
import time


def install_api_transport_probe(app, *, probe_id, token, write_high_water=1024, write_low_water=256):
    """Return (ASGI wrapper, H11Protocol class) for one owned synthetic request.

    Runtime must pass returned protocol as uvicorn's http= and use loopback only.
    All server sockets get declared small buffers; do not install in production.
    No response body, business identity, credentials or arbitrary labels retained.
    """
    from fastapi import Header, HTTPException
    from uvicorn.protocols.http.h11_impl import H11Protocol

    if not isinstance(probe_id, str) or not 1 <= len(probe_id) <= 64 or not probe_id.isalnum():
        raise ValueError('bounded alphanumeric probe identity required')
    if not isinstance(token, str) or not token:
        raise ValueError('internal probe token required')
    if not 0 < write_low_water < write_high_water <= 16384:
        raise ValueError("bounded test-only write watermarks required")
    identity = probe_id.encode()
    metrics = dict(pause_writing=0, resume_writing=0, max_write_buffer_bytes=0,
                   max_send_wait_ms=0.0, blocked_send_count=0, max_blocked_send_wait_ms=0.0,
                   cancelled_sends=0, active_requests=0,
                   request_started=False, request_finished=False,
                   transport_is_closing=False, connection_lost=False,
                   socket_send_buffer_requested=4096, socket_send_buffer_effective=None,
                   write_high_water=write_high_water, write_low_water=write_low_water)

    def selected(scope):
        return (scope is not None and scope.get('type') == 'http'
                and (b'x-capacity-probe-id', identity) in scope.get('headers', ()))

    class Protocol(H11Protocol):
        def connection_made(self, transport):
            super().connection_made(transport)
            transport.set_write_buffer_limits(high=write_high_water, low=write_low_water)
            transport.get_extra_info('socket').setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 4096)
            metrics['socket_send_buffer_effective'] = transport.get_extra_info('socket').getsockopt(
                socket.SOL_SOCKET, socket.SO_SNDBUF)

        def handle_events(self):
            super().handle_events()
            if selected(self.scope):
                self.scope['_capacity_probe_transport'] = self.transport

        def pause_writing(self):
            if selected(getattr(self, 'scope', {})):
                self.scope['_capacity_probe_flow'] = self.flow
                metrics['pause_writing'] += 1
                metrics['max_write_buffer_bytes'] = max(
                    metrics['max_write_buffer_bytes'], self.transport.get_write_buffer_size())
            super().pause_writing()

        def resume_writing(self):
            if selected(getattr(self, 'scope', {})):
                metrics['resume_writing'] += 1
            super().resume_writing()

        def connection_lost(self, exc):
            if selected(getattr(self, 'scope', {})):
                metrics['transport_is_closing'] = self.transport.is_closing()
                metrics['connection_lost'] = True
            super().connection_lost(exc)

    @app.get('/internal/probe-sender', include_in_schema=False)
    async def snapshot(x_rqc_internal_token: str | None = Header(default=None)):
        if not x_rqc_internal_token or not hmac.compare_digest(x_rqc_internal_token, token):
            raise HTTPException(401)
        return dict(metrics)

    async def measured(scope, receive, send):
        if not selected(scope):
            return await app(scope, receive, send)
        # One lifetime request per instrumentation instance, including retries.
        if metrics['request_started']:
            await send({'type': 'http.response.start', 'status': 409, 'headers': []})
            await send({'type': 'http.response.body', 'body': b''})
            return
        metrics['request_started'] = True
        metrics['active_requests'] = 1

        async def measured_send(message):
            started = time.monotonic()
            transport = scope.get('_capacity_probe_transport')
            if transport is not None:
                metrics['max_write_buffer_bytes'] = max(
                    metrics['max_write_buffer_bytes'], transport.get_write_buffer_size())
            flow = scope.get('_capacity_probe_flow')
            blocked = flow is not None and flow.write_paused
            if blocked:
                metrics['blocked_send_count'] += 1
            try:
                await send(message)
            except asyncio.CancelledError:
                metrics['cancelled_sends'] += 1
                raise
            finally:
                if transport is not None:
                    metrics['max_write_buffer_bytes'] = max(
                        metrics['max_write_buffer_bytes'], transport.get_write_buffer_size())
                elapsed_ms = (time.monotonic() - started) * 1000
                metrics['max_send_wait_ms'] = max(metrics['max_send_wait_ms'], elapsed_ms)
                if blocked:
                    metrics['max_blocked_send_wait_ms'] = max(
                        metrics['max_blocked_send_wait_ms'], elapsed_ms)
        try:
            await app(scope, receive, measured_send)
        finally:
            metrics['active_requests'] = 0
            metrics['request_finished'] = True
    return measured, Protocol
