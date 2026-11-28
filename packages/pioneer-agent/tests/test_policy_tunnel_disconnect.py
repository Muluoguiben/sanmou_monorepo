"""Local TCP interruption of the real policy client and gateway.

The relay stands in for a network hop; it is not SSH, a remote machine,
SGLang, or evidence that a model engine has stopped decoding.
"""
from __future__ import annotations

import asyncio
import json
import unittest
from urllib.parse import urlsplit

from sanmou_common.policy_contracts import PolicyTransportResponse, PolicyUsage, SealedJson
from pioneer_agent.adapters.policy_http import HttpPolicyTransport
from pioneer_agent.adapters.policy_service import PolicyServiceAdapter
from pioneer_agent.agent_harness.run_budget import BudgetLimits, RunBudgetLedger
from pioneer_agent.app.policy_gateway import create_app
from test_policy_gateway import loopback
from test_policy_http import manifest, native_fixtures, registry, request


class _SwitchableRelay:
    """Forward bytes over loopback, then close both sides of owned connections.

    Only byte counts and lifecycle events are retained, never payloads or
    authentication headers. The bound listening socket remains reserved while
    the relay is down; new connections are immediately closed until restored.
    """

    def __init__(self, upstream):
        origin = urlsplit(upstream)
        if origin.scheme != "http" or origin.hostname != "127.0.0.1" or not origin.port:
            raise ValueError("test_upstream_must_be_loopback")
        self._upstream_port = origin.port
        self._server = None
        self._handlers = set()
        self._connections = set()
        self._up = True
        self.events = []
        self.errors = []
        self.bytes_forwarded = 0

    async def __aenter__(self):
        self._server = await asyncio.start_server(self._accept, "127.0.0.1", 0)
        self.port = self._server.sockets[0].getsockname()[1]
        return self

    async def __aexit__(self, exc_type, exc, traceback):
        self._server.close()
        cleanup_errors = []
        try:
            try:
                await self.cut(require_connection=False)
            except Exception as cleanup_error:
                cleanup_errors.append(cleanup_error)
        finally:
            try:
                await self._server.wait_closed()
            except Exception as cleanup_error:
                cleanup_errors.append(cleanup_error)
        if cleanup_errors:
            if exc is not None:
                for cleanup_error in cleanup_errors:
                    exc.add_note("relay_cleanup_failed:" + type(cleanup_error).__name__)
            else:
                for cleanup_error in cleanup_errors[1:]:
                    cleanup_errors[0].add_note("additional_cleanup_failure:" + type(cleanup_error).__name__)
                raise cleanup_errors[0]
        return False

    def _accept(self, reader, writer):
        task = asyncio.create_task(self._forward(reader, writer))
        self._handlers.add(task)
        task.add_done_callback(self._handlers.discard)

    async def _forward(self, client_reader, client_writer):
        upstream_writer = None
        try:
            if not self._up:
                self.events.append("rejected_while_down")
                return
            upstream_reader, upstream_writer = await asyncio.open_connection("127.0.0.1", self._upstream_port)
            # A cut while connect was pending must not let a stale connection through.
            if not self._up:
                self.events.append("connect_abandoned")
                return
            pair = (client_writer, upstream_writer)
            self._connections.add(pair)
            self.events.append("connected")

            async def pipe(reader, writer):
                while data := await reader.read(65536):
                    self.bytes_forwarded += len(data)
                    writer.write(data)
                    await writer.drain()

            directions = [asyncio.create_task(pipe(client_reader, upstream_writer)),
                          asyncio.create_task(pipe(upstream_reader, client_writer))]
            try:
                done, pending = await asyncio.wait(directions, return_when=asyncio.FIRST_COMPLETED)
                for task in pending:
                    task.cancel()
                outcomes = await asyncio.gather(*done, *pending, return_exceptions=True)
                self.errors.extend(type(outcome).__name__ for outcome in outcomes
                                   if isinstance(outcome, BaseException)
                                   and not isinstance(outcome, (asyncio.CancelledError, ConnectionError, OSError)))
            finally:
                for task in directions:
                    if not task.done():
                        task.cancel()
                await asyncio.gather(*directions, return_exceptions=True)
        except (ConnectionError, OSError):
            self.events.append("connection_closed")
        except Exception as exc:
            self.errors.append(type(exc).__name__)
        finally:
            if upstream_writer is not None:
                self._connections.discard((client_writer, upstream_writer))
                upstream_writer.transport.abort()
            client_writer.transport.abort()
            self.events.append("connection_finished")

    async def cut(self, *, require_connection=True):
        if require_connection and (not self._up or len(self._connections) != 1 or self.bytes_forwarded == 0):
            raise RuntimeError("relay_cut_before_single_active_connection")
        self._up = False
        self.events.append("cut")
        for client, upstream in tuple(self._connections):
            client.transport.abort()
            upstream.transport.abort()
        if self._handlers:
            await asyncio.wait_for(asyncio.gather(*tuple(self._handlers), return_exceptions=True), 5)
        if self._connections or self.errors:
            raise RuntimeError("relay_connections_not_closed")

    def restore(self):
        if self._up or self._connections or self._handlers or self.errors:
            raise RuntimeError("relay_not_quiescent")
        self._up = True
        self.events.append("restored")


class _SyntheticBackend:
    def __init__(self):
        self.entered = asyncio.Event()
        self.cancelled = asyncio.Event()
        self.calls = []
        self.events = []

    async def generate(self, req):
        self.calls.append({"invocation": req.invocation_id, "request_sha256": req.sha256})
        self.events.append(("entered", req.invocation_id, req.sha256))
        if len(self.calls) == 1:
            self.entered.set()
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                self.events.append(("cancelled", req.invocation_id, req.sha256))
                self.cancelled.set()
                raise
        self.events.append(("returned", req.invocation_id, req.sha256))
        return PolicyTransportResponse(
            invocation_id=req.invocation_id,
            request_sha256=req.sha256,
            manifest_sha256=req.manifest.sha256,
            provider_response_id="synthetic-recovery-response",
            raw_response=SealedJson.from_value(native_fixtures()[0]),
            usage=PolicyUsage(input_tokens=2, output_tokens=2),
        )


class PolicyTunnelDisconnectTests(unittest.IsolatedAsyncioTestCase):
    async def test_cut_after_admission_settles_and_new_invocation_recovers(self):
        backend = _SyntheticBackend()
        app = create_app(manifest=manifest(), api_key="synthetic-gateway-key", backend=backend,
                         timeout_seconds=10, max_inflight=1)
        budget = RunBudgetLedger(BudgetLimits(max_tokens=1000, max_model_attempts=3))
        first_request, second_request = request(1), request(2)

        async with loopback(app) as gateway_url, _SwitchableRelay(gateway_url) as relay:
            transport = HttpPolicyTransport(base_url=f"http://127.0.0.1:{relay.port}",
                                            api_key="synthetic-gateway-key", timeout_seconds=8)
            first = None
            try:
                adapter = PolicyServiceAdapter(transport=transport, manifest=manifest(),
                                               registry=registry(), budget=budget,
                                               timeout_seconds=9)
                first = asyncio.create_task(adapter.decide(first_request))
                await asyncio.wait_for(backend.entered.wait(), 5)
                self.assertEqual(backend.calls, [{"invocation": first_request.invocation_id,
                                                  "request_sha256": first_request.sha256}])
                self.assertGreater(relay.bytes_forwarded, 0)
                await relay.cut()
                first_result = await asyncio.wait_for(first, 5)
                await asyncio.wait_for(backend.cancelled.wait(), 5)

                self.assertEqual((first_result.status, first_result.error_code),
                                 ("failed", "transport_error"))
                self.assertEqual(first_result.proposed_calls, ())
                self.assertEqual(app.state.gateway_counters["cancelled"], 1)
                self.assertEqual(backend.events, [("entered", first_request.invocation_id, first_request.sha256),
                                                   ("cancelled", first_request.invocation_id, first_request.sha256)])
                self.assertEqual(relay.events.count("connected"), 1)
                totals = budget.summary()
                self.assertEqual(totals["pending"], 0)
                self.assertEqual(totals["counts"]["model"], 1)
                self.assertEqual(totals["charged_tokens"], 150)
                self.assertIsNone(totals["measured_tokens"])
                self.assertEqual(totals["unknown_token_attempts"], 1)

                duplicate = await adapter.decide(first_request)
                self.assertEqual((duplicate.status, duplicate.error_code),
                                 ("blocked", "duplicate_invocation"))
                self.assertEqual(len(backend.calls), 1)

                relay.restore()
                recovered = await asyncio.wait_for(adapter.decide(second_request), 5)
                self.assertEqual(recovered.status, "ok")
                self.assertEqual(recovered.invocation_id, second_request.invocation_id)
                self.assertEqual(recovered.request_sha256, second_request.sha256)
                self.assertEqual(len(recovered.proposed_calls), 1)
                self.assertEqual(backend.calls[-1], {"invocation": second_request.invocation_id,
                                                     "request_sha256": second_request.sha256})
                self.assertEqual(len(backend.calls), 2)
                self.assertEqual(backend.events[-2:], [("entered", second_request.invocation_id, second_request.sha256),
                                                       ("returned", second_request.invocation_id, second_request.sha256)])
                self.assertEqual(relay.events.count("connected"), 2)
                totals = budget.summary()
                self.assertEqual((totals["counts"]["model"], totals["pending"]), (2, 0))
                self.assertEqual(totals["charged_tokens"], 154)
                self.assertEqual(totals["unknown_token_attempts"], 1)
                self.assertIsNone(totals["measured_tokens"])
                self.assertEqual(app.state.gateway_counters["accepted"], 2)
                self.assertEqual(app.state.gateway_counters["succeeded"], 1)
                self.assertEqual(relay.errors, [])
                entries = list(budget.snapshot()["reservations"].values())
                self.assertEqual([entry["outcome"] for entry in entries], ["transport_error", "ok"])
                self.assertNotIn("synthetic-gateway-key", json.dumps(relay.events))
                self.assertNotIn("查建筑规则", json.dumps(relay.events, ensure_ascii=False))
            finally:
                if first is not None:
                    if not first.done():
                        first.cancel()
                    await asyncio.gather(first, return_exceptions=True)
                await transport.aclose()

    async def test_relay_refuses_cut_before_any_request_and_early_restore(self):
        backend = _SyntheticBackend()
        app = create_app(manifest=manifest(), api_key="synthetic-gateway-key", backend=backend)
        async with loopback(app) as gateway_url, _SwitchableRelay(gateway_url) as relay:
            with self.assertRaisesRegex(RuntimeError, "relay_cut_before_single_active_connection"):
                await relay.cut()
            with self.assertRaisesRegex(RuntimeError, "relay_not_quiescent"):
                relay.restore()
            self.assertEqual(backend.calls, [])

    async def test_relay_closes_listener_when_cut_reports_an_error(self):
        backend = _SyntheticBackend()
        app = create_app(manifest=manifest(), api_key="synthetic-gateway-key", backend=backend)
        async with loopback(app) as gateway_url:
            relay = await _SwitchableRelay(gateway_url).__aenter__()
            relay.errors.append("SyntheticError")
            with self.assertRaisesRegex(RuntimeError, "relay_connections_not_closed"):
                await relay.__aexit__(None, None, None)
            self.assertFalse(relay._server.is_serving())

    async def test_cleanup_error_is_recorded_without_masking_body_error(self):
        backend = _SyntheticBackend()
        app = create_app(manifest=manifest(), api_key="synthetic-gateway-key", backend=backend)
        async with loopback(app) as gateway_url:
            relay = _SwitchableRelay(gateway_url)
            with self.assertRaisesRegex(ValueError, "original_body_error") as caught:
                async with relay:
                    relay.errors.append("SyntheticError")
                    raise ValueError("original_body_error")
            self.assertFalse(relay._server.is_serving())
            self.assertIn("relay_cleanup_failed:RuntimeError", caught.exception.__notes__)

    async def test_cleanup_error_does_not_hide_cancellation(self):
        backend = _SyntheticBackend()
        app = create_app(manifest=manifest(), api_key="synthetic-gateway-key", backend=backend)
        async with loopback(app) as gateway_url:
            relay = _SwitchableRelay(gateway_url)
            with self.assertRaises(asyncio.CancelledError) as caught:
                async with relay:
                    relay.errors.append("SyntheticError")
                    raise asyncio.CancelledError()
            self.assertFalse(relay._server.is_serving())
            self.assertIn("relay_cleanup_failed:RuntimeError", caught.exception.__notes__)


if __name__ == "__main__":
    unittest.main()
