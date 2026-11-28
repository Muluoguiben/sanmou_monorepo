"""Bounded gateway resilience probes use a real gateway with a fake HTTP upstream."""
import asyncio
import hashlib
import json
import importlib.util
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import httpx
from pioneer_agent.adapters.policy_http import SGLangChatBackend, assistant_message
from sanmou_common.policy_contracts import PolicyRequest, SealedJson, canonical_json
from test_policy_http import manifest, native_fixtures, request

ROOT=Path(__file__).resolve().parents[3]
spec=importlib.util.spec_from_file_location('gateway_resilience_probe',ROOT/'scripts/model-serving/gateway_resilience_probe.py')
probe=importlib.util.module_from_spec(spec);spec.loader.exec_module(probe)

class BlockingNative(httpx.AsyncBaseTransport):
    def __init__(self):
        self.running=False;self.release=asyncio.Event();self.calls=0;self.received=[]
    async def handle_async_request(self, req):
        self.calls+=1;self.running=True
        self.received.append((req.content, req.headers.get('content-length')))
        try:
            trace=req.extensions.get('trace')
            if trace: await trace('http11.send_request_body.complete',{})
            await self.release.wait()
            return httpx.Response(200,json=native_fixtures()[0],headers={'content-type':'application/json'})
        finally:self.running=False

class ResilienceProbeTests(unittest.IsolatedAsyncioTestCase):
    async def case(self, mode):
        fake=BlockingNative(); rec=probe.Recorder()
        async def observe():return (int(fake.running),0)
        async with httpx.AsyncClient(transport=probe.TraceTransport(rec,fake)) as client:
            backend=probe.TrackedBackend(SGLangChatBackend(base_url='http://127.0.0.1:1',manifest=manifest(),
                api_key='native-key',client=client,timeout_seconds=20),rec)
            if mode=='concurrency':
                async def release():
                    while fake.calls==0: await asyncio.sleep(.001)
                    await asyncio.sleep(1.0); fake.release.set()
                releaser=asyncio.create_task(release())
            out=await probe.one_probe(mode,manifest(),request(),'gateway-key',backend,rec,observe,
                gateway_timeout=1.0 if mode=='timeout' else 4,native_observation_timeout=.8,idle_timeout=2)
            if mode=='concurrency': await releaser
        self.assertEqual(fake.calls,1)
        self.assertTrue(out['backend_idle_and_native_load_zero'])
        self.assertFalse(out['engine_abort_verified'])
        self.assertEqual(len([e for e in rec.events if e['kind']=='native_http_body_sent']),1)
        self.assertEqual(len([e for e in rec.events if e['kind']=='native_running_observed']),1)
        prepared=[e for e in rec.events if e['kind']=='native_rid_prepared']
        self.assertEqual(len(prepared),1)
        wire, length=fake.received[0]
        payload=json.loads(wire)
        self.assertRegex(payload['rid'],r'^[0-9a-f]{32}$')
        self.assertEqual(payload['rid'],prepared[0]['rid'])
        self.assertEqual(prepared[0]['native_wire_sha256'],hashlib.sha256(wire).hexdigest())
        expected=request().model_copy(update={'invocation_id':f'probe-{mode}-a'})
        self.assertEqual(prepared[0]['policy_request_sha256'],expected.sha256)
        self.assertEqual(prepared[0]['manifest_sha256'],expected.manifest.sha256)
        self.assertEqual(int(length),len(wire))
        self.assertFalse(any('native-key' in json.dumps(e) or 'gateway-key' in json.dumps(e) for e in rec.events))
        return out
    async def test_concurrency_only_dispatches_one(self):
        out=await self.case('concurrency');self.assertEqual(out['status'],503)
        self.assertEqual(out['gateway_counts']['accepted'],1)
    async def test_gateway_timeout_and_backend_cancel(self):
        out=await self.case('timeout');self.assertEqual(out['status'],504)
        self.assertEqual(out['gateway_counts']['timeout'],1)
    async def test_disconnect_cancels_backend_after_native_running(self):
        out=await self.case('disconnect');self.assertEqual(out['gateway_counts']['cancelled'],1)

    async def test_concurrent_calls_have_distinct_rids_and_exact_request_bindings(self):
        fake=BlockingNative();rec=probe.Recorder();first=request(1);second=request(2)
        async with httpx.AsyncClient(transport=probe.TraceTransport(rec,fake)) as client:
            native=SGLangChatBackend(base_url='http://127.0.0.1:1',manifest=manifest(),
                api_key='native-key',client=client,timeout_seconds=20)
            backend=probe.TrackedBackend(native,rec)
            tasks=[asyncio.create_task(backend.generate(r)) for r in (first,second)]
            async with asyncio.timeout(3):
                while fake.calls<2: await asyncio.sleep(.001)
            fake.release.set()
            results=await asyncio.gather(*tasks)
        self.assertEqual(len(results),2)
        events=[e for e in rec.events if e['kind']=='native_rid_prepared']
        self.assertEqual({e['invocation'] for e in events},{first.invocation_id,second.invocation_id})
        self.assertEqual(len({e['rid'] for e in events}),2)
        expected={r.sha256:native.request_payload(r) for r in (first,second)}
        for event in events:
            self.assertEqual(event['manifest_sha256'],manifest().sha256)
            payload=next(raw for raw,_ in fake.received if json.loads(raw)['rid']==event['rid'])
            body=json.loads(payload);body.pop('rid')
            original=expected[event['policy_request_sha256']]
            self.assertEqual(canonical_json(body),original)
            self.assertEqual(event['native_original_sha256'],hashlib.sha256(original).hexdigest())
            self.assertEqual(event['native_wire_sha256'],hashlib.sha256(payload).hexdigest())
        self.assertEqual(len([e for e in rec.events if e['kind']=='native_response_headers' and e['http_status']==200]),2)
        text=json.dumps(rec.events,ensure_ascii=False)
        self.assertNotIn('native-key',text)
        self.assertNotIn('查建筑规则',text)

    async def test_duplicate_invocation_and_rid_collision_do_not_dispatch(self):
        fake=BlockingNative();fake.release.set();rec=probe.Recorder()
        async with httpx.AsyncClient(transport=probe.TraceTransport(rec,fake)) as client:
            native=SGLangChatBackend(base_url='http://127.0.0.1:1',manifest=manifest(),client=client)
            backend=probe.TrackedBackend(native,rec)
            with patch.object(probe.secrets,'token_hex',return_value='a'*32):
                await backend.generate(request(1))
                with self.assertRaisesRegex(RuntimeError,'duplicate_probe_invocation'):
                    await backend.generate(request(1))
                with self.assertRaisesRegex(RuntimeError,'invalid_or_reused_native_rid'):
                    await backend.generate(request(2))
        self.assertEqual(fake.calls,1)

    async def test_malformed_or_unbound_native_request_never_dispatched(self):
        fake=BlockingNative();rec=probe.Recorder();transport=probe.TraceTransport(rec,fake)
        req=httpx.Request('POST','http://127.0.0.1:1/v1/chat/completions',content=b'{}')
        with self.assertRaisesRegex(RuntimeError,'unbound_native_dispatch'):
            await transport.handle_async_request(req)
        rec.bind('id','1'*64,'2'*64,hashlib.sha256(b'{"model":"x"}').hexdigest())
        token=probe._CURRENT.set('id')
        try:
            with self.assertRaisesRegex(RuntimeError,'native_payload_mismatch'):
                await transport.handle_async_request(req)
        finally:
            probe._CURRENT.reset(token)
        self.assertEqual(fake.calls,0)

    async def test_hidden_retry_is_blocked_and_exception_details_not_recorded(self):
        class Broken(httpx.AsyncBaseTransport):
            calls=0
            async def handle_async_request(self,req):
                self.calls+=1
                raise httpx.ConnectError('native-key private-prompt')
        class RetryingBackend(SGLangChatBackend):
            async def generate(self,req):
                try:return await super().generate(req)
                except Exception:return await super().generate(req)
        fake=Broken();rec=probe.Recorder()
        async with httpx.AsyncClient(transport=probe.TraceTransport(rec,fake)) as client:
            backend=probe.TrackedBackend(RetryingBackend(base_url='http://127.0.0.1:1',
                manifest=manifest(),api_key='native-key',client=client),rec)
            with self.assertRaisesRegex(RuntimeError,'repeated_native_dispatch'):
                await backend.generate(request())
        self.assertEqual(fake.calls,1)
        recorded=json.dumps(rec.events)
        self.assertNotIn('native-key',recorded)
        self.assertNotIn('private-prompt',recorded)
        self.assertEqual(len([x for x in rec.events if x['kind']=='native_http_error']),1)

    async def test_rid_and_length_reach_a_real_loopback_http_server(self):
        received=[];server_closed=asyncio.Event()
        async def handle(reader,writer):
            try:
                header=await reader.readuntil(b'\r\n\r\n')
                lines=header.decode('ascii').split('\r\n')
                fields=dict(line.split(':',1) for line in lines[1:] if ':' in line)
                length=int(next(value for name,value in fields.items() if name.lower()=='content-length'))
                body=await reader.readexactly(length)
                received.append((lines[0],body,length))
                payload=json.dumps(native_fixtures()[0]).encode()
                writer.write(b'HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: '
                    +str(len(payload)).encode()+b'\r\nConnection: close\r\n\r\n'+payload)
                await writer.drain()
            finally:
                writer.close();await writer.wait_closed();server_closed.set()
        server=await asyncio.start_server(handle,'127.0.0.1',0)
        port=server.sockets[0].getsockname()[1];rec=probe.Recorder();policy_request=request()
        try:
            async with httpx.AsyncClient(transport=probe.TraceTransport(rec),trust_env=False) as client:
                native=SGLangChatBackend(base_url=f'http://127.0.0.1:{port}',manifest=manifest(),
                    api_key='native-key',client=client)
                await probe.TrackedBackend(native,rec).generate(policy_request)
                await asyncio.wait_for(server_closed.wait(),3)
        finally:
            server.close();await server.wait_closed()
        self.assertEqual(len(received),1)
        method,wire,length=received[0];self.assertEqual(method,'POST /v1/chat/completions HTTP/1.1')
        self.assertEqual(length,len(wire))
        data=json.loads(wire);rid=data.pop('rid')
        self.assertEqual(canonical_json(data),native.request_payload(policy_request))
        prepared=next(e for e in rec.events if e['kind']=='native_rid_prepared')
        self.assertEqual(prepared['rid'],rid)
        self.assertEqual(prepared['native_wire_sha256'],hashlib.sha256(wire).hexdigest())
        self.assertTrue(any(e['kind']=='native_http_body_sent' and e['rid']==rid for e in rec.events))
        self.assertTrue(any(e['kind']=='native_response_headers' and e['http_status']==200 for e in rec.events))

    async def test_cancel_closes_real_http_connection_without_claiming_engine_abort(self):
        received=asyncio.Event();closed=asyncio.Event();wire=[]
        async def handle(reader,writer):
            try:
                header=await reader.readuntil(b'\r\n\r\n')
                lines=header.decode('ascii').split('\r\n')
                fields=dict(line.split(':',1) for line in lines[1:] if ':' in line)
                length=int(next(value for name,value in fields.items() if name.lower()=='content-length'))
                wire.append(await reader.readexactly(length));received.set()
                if await reader.read()==b'': closed.set()
            finally:
                writer.close();await writer.wait_closed()
        server=await asyncio.start_server(handle,'127.0.0.1',0)
        port=server.sockets[0].getsockname()[1];rec=probe.Recorder()
        try:
            async with httpx.AsyncClient(transport=probe.TraceTransport(rec),trust_env=False) as client:
                native=SGLangChatBackend(base_url=f'http://127.0.0.1:{port}',manifest=manifest(),client=client)
                task=asyncio.create_task(probe.TrackedBackend(native,rec).generate(request()))
                await asyncio.wait_for(received.wait(),3)
                task.cancel()
                with self.assertRaises(asyncio.CancelledError):await task
                await asyncio.wait_for(closed.wait(),3)
        finally:
            server.close();await server.wait_closed()
        rid=json.loads(wire[0])['rid']
        kinds=[e['kind'] for e in rec.events if e.get('rid')==rid]
        self.assertIn('native_http_cancelled',kinds)
        self.assertIn('backend_cancelled',kinds)
        self.assertIn('backend_exit',kinds)
        self.assertFalse(any(e.get('engine_abort_verified') is True for e in rec.events))
    async def test_barrier_fails_closed_if_request_finishes_first(self):
        rec=probe.Recorder();task=asyncio.create_task(asyncio.sleep(0));await task
        async def observe():return (1,0)
        with self.assertRaisesRegex(RuntimeError,'finished_before_native'):
            await probe.wait_barrier(task,rec,'id',observe,.1)
    async def test_prompt_and_native_sampling_bind_before_network(self):
        base=request()
        prompt={'messages':base.messages.value(),'tools':base.tools.value()}
        digest=hashlib.sha256(canonical_json(prompt)).hexdigest()
        pinned=manifest().model_copy(update={'prompt_revision':'sha256:'+digest})
        bound=request(selected_manifest=pinned)
        calls=[]
        async def forbidden(req):
            calls.append(req);raise AssertionError('unexpected_network')
        async with httpx.AsyncClient(transport=httpx.MockTransport(forbidden)) as client:
            backend=SGLangChatBackend(base_url='http://127.0.0.1:1',manifest=pinned,client=client)
            self.assertEqual(probe.verify_request_binding(pinned,bound,backend,prompt),digest)
            assistant=assistant_message(native_fixtures()[0])
            second_messages=prompt['messages']+[assistant,{'role':'tool','tool_call_id':'http-call-1','content':'synthetic reply'}]
            second=PolicyRequest.from_wire(bound.model_copy(update={'messages':SealedJson.from_value(second_messages)}).to_wire())
            self.assertEqual(probe.verify_request_binding(pinned,second,backend,prompt),digest)
            bad_history=second.model_copy(update={'messages':SealedJson.from_value(
                second_messages[:-1]+[{'role':'tool','tool_call_id':'wrong','content':'synthetic reply'}])})
            with self.assertRaises(ValueError):
                probe.verify_request_binding(pinned,bad_history,backend,prompt)
            with self.assertRaisesRegex(ValueError,'prompt_binding_mismatch'):
                probe.verify_request_binding(pinned,bound,backend,{'messages':[{'role':'user','content':'different'}],'tools':prompt['tools']})
            changed=bound.model_copy(update={'messages':SealedJson.from_value([{'role':'user','content':'different'}])})
            with self.assertRaisesRegex(ValueError,'prompt_prefix_or_tools_mismatch'):
                probe.verify_request_binding(pinned,changed,backend,prompt)
            changed=bound.model_copy(update={'tools':SealedJson.from_value([])})
            with self.assertRaisesRegex(ValueError,'prompt_prefix_or_tools_mismatch'):
                probe.verify_request_binding(pinned,changed,backend,prompt)
            class WrongSampling:
                def request_payload(self, req):
                    payload=json.loads(backend.request_payload(req))
                    payload['temperature']=0.5
                    return canonical_json(payload)
            with self.assertRaisesRegex(ValueError,'sampling_binding_mismatch'):
                probe.verify_request_binding(pinned,bound,WrongSampling(),prompt)
        self.assertEqual(calls,[])

    def test_native_receipt_binding_and_mismatches(self):
        evidence=ROOT/'docs/test-reports/2026-10-29/mac-colab-gateway'
        receipt_bytes=(evidence/'runtime-receipt.json').read_bytes()
        pinned=probe.PolicyManifest.model_validate_json((evidence/'policy-manifest.json').read_bytes())
        negatives=json.loads((evidence/'negative-probes.json').read_bytes())
        bound=PolicyRequest.from_wire(negatives['probes'][0]['request_payload'])
        digest=hashlib.sha256(receipt_bytes).hexdigest()
        port=json.loads(receipt_bytes)['public_config']['port']
        upstream=f'http://127.0.0.1:{port}'
        self.assertEqual(probe.verify_native_binding(pinned,bound,receipt_bytes,upstream),digest)
        self.assertEqual(probe.verify_native_binding(pinned,bound,receipt_bytes,f'http://localhost:{port}'),digest)
        for bad in (f'http://127.0.0.1:{port+1}',f'http://127.0.0.2:{port}',f'http://127.0.0.1:{port}/wrong',f'http://user@127.0.0.1:{port}'):
            with self.assertRaisesRegex(ValueError,'native_endpoint_binding_mismatch'):
                probe.verify_native_binding(pinned,bound,receipt_bytes,bad)
        with self.assertRaisesRegex(ValueError,'native_receipt_hash_mismatch'):
            probe.verify_native_binding(pinned,bound,receipt_bytes+b' ',upstream)
        receipt=json.loads(receipt_bytes);receipt['sampling']['temperature']=0.5
        changed=canonical_json(receipt)
        rebound=bound.model_copy(update={'binding_ref':hashlib.sha256(changed).hexdigest()})
        with self.assertRaisesRegex(ValueError,'native_manifest_mismatch'):
            probe.verify_native_binding(pinned,rebound,changed,upstream)
        broken=json.loads(receipt_bytes);broken.pop('checks')
        changed=canonical_json(broken)
        rebound=bound.model_copy(update={'binding_ref':hashlib.sha256(changed).hexdigest()})
        with self.assertRaises(ValueError):
            probe.verify_native_binding(pinned,rebound,changed,upstream)

    async def test_waiting_request_fails_closed_before_dispatch(self):
        rec=probe.Recorder()
        async def observe():return (0,1)
        with self.assertRaisesRegex(RuntimeError,'server_not_idle'):
            await probe.one_probe('concurrency',manifest(),request(),'gateway-key',object(),rec,observe)
        self.assertEqual(rec.events,[])
    def test_cancellation_order_requires_both_events_after_running(self):
        rec=probe.Recorder()
        for kind in ('native_running_observed','backend_exit'):
            rec.record(kind,'id')
        with self.assertRaisesRegex(RuntimeError,'backend_cancel_order_not_observed'):
            probe.require_cancellation_order(rec,'id')
        rec.events=[]
        for kind in ('backend_cancelled','native_running_observed','backend_exit'):
            rec.record(kind,'id')
        with self.assertRaisesRegex(RuntimeError,'backend_cancel_order_not_observed'):
            probe.require_cancellation_order(rec,'id')
        rec.events=[]
        for kind in ('native_running_observed','backend_cancelled','backend_exit'):
            rec.record(kind,'id')
        self.assertTrue(probe.require_cancellation_order(rec,'id'))
    @unittest.skipUnless(hasattr(os, 'getuid'), 'POSIX private-directory permissions required')
    def test_output_path_rejects_existing_or_shared_parent(self):
        with tempfile.TemporaryDirectory() as name:
            parent=Path(name).resolve(); out=parent/'result.json'
            self.assertEqual(probe.output_path(str(out)),out)
            out.write_text('existing')
            with self.assertRaisesRegex(ValueError,'output_already_exists'):
                probe.output_path(str(out))
            shared=parent/'shared';shared.mkdir(mode=0o755)
            with self.assertRaisesRegex(ValueError,'output_requires_private_directory'):
                probe.output_path(str(shared/'result.json'))

    def test_load_gauges_reject_missing_and_ambiguous(self):
        self.assertEqual(probe.load_counts({'loads':[{'num_running_reqs':1,'num_waiting_reqs':0}]}),(1,0))
        for value in ({},{'num_running_reqs':True,'num_waiting_reqs':0},
                      [{'num_running_reqs':1,'num_waiting_reqs':0},{'num_running_reqs':0,'num_waiting_reqs':0}]):
            with self.assertRaises(ValueError):probe.load_counts(value)

if __name__=='__main__':unittest.main()
