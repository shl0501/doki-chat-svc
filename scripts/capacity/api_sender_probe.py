"""Opt-in synthetic harness instrumentation; no product application modifications."""
from __future__ import annotations

import asyncio
import hmac
import socket
import time


def comment_padding(body, size, remaining):
    """Transparent wire fault only at complete SSE boundaries; never split text."""
    if (not body or len(body) > 262144 or not 3 <= size <= 4096 or remaining < size
            or not body.endswith((b"\n\n", b"\r\n\r\n"))):
        return body
    return body + b":" + b" " * (size - 3) + b"\n\n"


def install_api_transport_probe(app, *, probe_id, token, write_high_water=1024, write_low_water=256,
                                comment_padding_bytes=4096):
    """Return (ASGI wrapper, H11Protocol class) for one owned synthetic request.

    Runtime must pass returned protocol as uvicorn's http= and use loopback only.
    All server sockets get declared small buffers; do not install in production.
    No response body, business identity, credentials or arbitrary labels retained.
    """
    from importlib import import_module

    from fastapi import Header, HTTPException
    try:
        protocol_module = import_module("app.server_protocol")
    except ModuleNotFoundError as exc:
        if exc.name not in {"app", "app.server_protocol"}:
            raise
        protocol_module = None
    if protocol_module is None:
        from uvicorn.protocols.http.h11_impl import H11Protocol
    else:
        H11Protocol = protocol_module.BoundedH11Protocol

    if not isinstance(probe_id, str) or not 1 <= len(probe_id) <= 64 or not probe_id.isalnum():
        raise ValueError('bounded alphanumeric probe identity required')
    if not isinstance(token, str) or not token:
        raise ValueError('internal probe token required')
    if not 0 < write_low_water < write_high_water <= 16384:
        raise ValueError("bounded test-only write watermarks required")
    if type(comment_padding_bytes) is not int or not 0 <= comment_padding_bytes <= 4096:
        raise ValueError("bounded comment padding required")
    identity = probe_id.encode()
    metrics = dict(production_abort_capable=protocol_module is not None,
                   production_abort_calls=0, production_abort_successes=0, pause_writing=0,
                   resume_writing=0, max_write_buffer_bytes=0, max_send_wait_ms=0.0,
                   blocked_send_count=0, max_blocked_send_wait_ms=0.0,
                   cancelled_sends=0, active_requests=0,
                   request_started=False, request_finished=False,
                   transport_is_closing=False, connection_lost=False,
                   socket_send_buffer_requested=4096, socket_send_buffer_effective=None,
                   write_high_water=write_high_water, write_low_water=write_low_water,
                   padding_per_body=comment_padding_bytes, padding_total_cap=4*1024*1024,
                   padding_added_bytes=0, padding_body_count=0, padding_retained_bytes=0,
                   padding_retained_peak_bytes=0, padding_skipped_bodies=0)

    selected_transport = None

    def selected(scope):
        return (scope is not None and scope.get('type') == 'http'
                and (b'x-capacity-probe-id', identity) in scope.get('headers', ())
                and any(key == b'x-rqc-internal-token'
                        and hmac.compare_digest(value, token.encode())
                        for key, value in scope.get('headers', ())))

    class Protocol(H11Protocol):
        def connection_made(self, transport):
            super().connection_made(transport)
            transport.set_write_buffer_limits(high=write_high_water, low=write_low_water)
            transport.get_extra_info('socket').setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 4096)
            metrics['socket_send_buffer_effective'] = transport.get_extra_info('socket').getsockopt(
                socket.SOL_SOCKET, socket.SO_SNDBUF)

        def handle_events(self):
            nonlocal selected_transport
            super().handle_events()
            if selected(self.scope):
                self.scope['_capacity_probe_transport'] = self.transport
                selected_transport = self.transport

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
            nonlocal selected_transport
            if selected(getattr(self, 'scope', {})):
                metrics['transport_is_closing'] = self.transport.is_closing()
                metrics['connection_lost'] = True
                selected_transport = None
            super().connection_lost(exc)

    @app.get('/internal/probe-sender', include_in_schema=False)
    async def snapshot(x_rqc_internal_token: str | None = Header(default=None)):
        if not x_rqc_internal_token or not hmac.compare_digest(x_rqc_internal_token, token):
            raise HTTPException(401)
        if selected_transport is not None:
            metrics['transport_is_closing'] = selected_transport.is_closing()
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
        extensions = scope.get('extensions', {})
        original_extension = extensions.get('rqc.response_abort')
        observed_extension = None
        if isinstance(original_extension, dict) and callable(original_extension.get('abort')):
            delegate = original_extension['abort']
            def observed_abort():
                metrics['production_abort_calls'] = min(
                    1_000_000, metrics['production_abort_calls']+1)
                result = delegate()
                if result is True:
                    metrics['production_abort_successes'] = min(
                        1_000_000, metrics['production_abort_successes']+1)
                return result
            observed_extension = {**original_extension, 'abort':observed_abort}
            extensions['rqc.response_abort'] = observed_extension
        is_sse = False

        async def measured_send(message):
            nonlocal is_sse
            if message['type'] == 'http.response.start':
                is_sse = any(key.lower() == b'content-type'
                             and value.split(b';')[0].strip() == b'text/event-stream'
                             for key, value in message.get('headers', ()))
            original_body = message.get('body', b'')
            if is_sse and original_body:
                padded = comment_padding(original_body, comment_padding_bytes,
                                         metrics['padding_total_cap']-metrics['padding_added_bytes'])
                if padded is not original_body:
                    metrics['padding_added_bytes'] += len(padded)-len(original_body)
                    metrics['padding_body_count'] += 1
                    metrics['padding_retained_bytes'] = len(padded)
                    metrics['padding_retained_peak_bytes'] = max(
                        metrics['padding_retained_peak_bytes'], len(padded))
                    message = {**message, 'body':padded}
                else:
                    metrics['padding_skipped_bodies'] += 1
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
                metrics['padding_retained_bytes'] = 0
                elapsed_ms = (time.monotonic() - started) * 1000
                metrics['max_send_wait_ms'] = max(metrics['max_send_wait_ms'], elapsed_ms)
                if blocked:
                    metrics['max_blocked_send_wait_ms'] = max(
                        metrics['max_blocked_send_wait_ms'], elapsed_ms)
        try:
            await app(scope, receive, measured_send)
        finally:
            if (observed_extension is not None
                    and extensions.get('rqc.response_abort') is observed_extension):
                extensions['rqc.response_abort'] = original_extension
            metrics['active_requests'] = 0
            metrics['request_finished'] = True
    return measured, Protocol
