import asyncio
import json
from pathlib import Path
from typing import cast
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import runtime
import serve


class LocalSession:
    """Offline fake evaluator for controlled test fixtures, never project tasks."""
    workdir = '/tmp'
    instruction = 'Write the requested result.'
    mcp_servers = []
    final_message = ''

    async def exec(self, cmd, timeout_sec=120):
        p = subprocess.run(cmd, shell=True, executable='/bin/bash', capture_output=True,
                           text=True, timeout=timeout_sec)
        return {'exit_code': p.returncode, 'output': p.stdout, 'timed_out': False}

    async def log(self, text):
        pass

    async def usage(self, *args, **kwargs):
        pass

    def time_left(self):
        return 3600


class GateTests(unittest.TestCase):
    def test_empty_actions_not_success(self):
        self.assertFalse(runtime.successful([]))
        self.assertFalse(runtime.successful([{'status': 'skipped_deadline_reserve'}]))
        self.assertFalse(runtime.successful([{'exit_code': 0, 'timed_out': True}]))
        self.assertTrue(runtime.successful([{'exit_code': 0}]))

    def test_audit_requires_complete_evidence(self):
        good = {'checks': [{'id': 'a', 'status': 'pass', 'evidence': 'read output'}]}
        self.assertTrue(runtime.audit_passes(good, ['a']))
        self.assertFalse(runtime.audit_passes(good, ['a', 'b']))
        self.assertFalse(runtime.audit_passes(good, []))
        self.assertFalse(runtime.audit_passes({'checks': good['checks'] * 2}, ['a']))
        for status in ['indeterminate', 'unverified', 'partial_audit', 'fail']:
            self.assertFalse(runtime.audit_passes(
                {'checks': [{'id': 'a', 'status': status, 'evidence': 'x'}]}, ['a']))

    def test_no_filename_specific_fast_path(self):
        self.assertTrue(serve.is_simple_smoke_or_mcp_task(
            'Write report.txt. Do not create any other files.'))
        self.assertFalse(serve.is_simple_smoke_or_mcp_task('hello.txt secret_word'))


    def test_exec_script_does_not_miswrap_python_heredoc(self):
        plan = serve.parse_json_response(
            """{"actions":[]}
<exec_script timeout="60">python - <<'PY'
print(123)
PY</exec_script>"""
        )
        cmd = plan['actions'][0]['command']
        self.assertTrue(cmd.startswith("python - <<'PY'"))
        self.assertNotIn("EDT_PYEOF", cmd)

    def test_context_history_preserves_turn_0_through_turn_30(self):
        hist = [{'turn': i, 'summary': f'Turn {i} fact', 'results': [{'kind': 'exec', 'exit_code': 0, 'output': f'out_{i}'}]} for i in range(30)]
        formatted = runtime._format_context_history(hist, full_recent=12, max_chars=160000)
        self.assertEqual(len(formatted), 30)
        # Turn 0 preserved in compact form, turn 29 preserved in full form with raw output
        self.assertEqual(formatted[0]['summary'], 'Turn 0 fact')
        self.assertEqual(formatted[-1]['results'][0]['output'], 'out_29')

    def test_hybrid_parser(self):
        plan = serve.parse_json_response(
            '{"actions":[]}\n<file_write path="/tmp/example.py">print("ok")</file_write>')
        self.assertEqual(plan['actions'][0]['kind'], 'write_file')
        self.assertEqual(plan['actions'][0]['content'], 'print("ok")')

    def test_indexer_excludes_grader_directories(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / 'tests').mkdir()
            (root / 'tests' / 'secret.py').write_text('DO NOT READ')
            (root / 'source.txt').write_text('project information')
            script = root / 'indexer.py'
            script.write_text(serve.INDEXER_CODE)
            out = root / 'manifest.json'
            subprocess.run(['python3', str(script), str(out), str(root)], check=True)
            self.assertNotIn('secret.py', out.read_text())


class AuditTests(unittest.IsolatedAsyncioTestCase):
    async def test_integrity_missing_empty_corrupt_symlink(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            empty = root / 'empty'; empty.touch()
            badzip = root / 'bad.zip'; badzip.write_text('not a zip')
            good = root / 'ok.txt'; good.write_text('correct')
            link = root / 'link'; link.symlink_to(good)
            for p in [root / 'missing', empty, badzip, link]:
                self.assertFalse((await runtime.integrity(LocalSession(), [str(p)]))['ok'])
            self.assertTrue((await runtime.integrity(LocalSession(), [str(good)]))['ok'])

    async def test_audit_observed_and_non_mutating(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / 'result.txt'; p.write_text('42')
            report = json.dumps({'checks': [{'id': 'value', 'status': 'pass', 'evidence': '42'}]})
            import shlex
            cmd = 'printf %s ' + shlex.quote(report)
            self.assertTrue((await runtime.run_audit(LocalSession(), cmd, ['value'], [str(p)]))['ok'])
            mutate = 'echo 43 > ' + shlex.quote(str(p)) + '; ' + cmd
            self.assertFalse((await runtime.run_audit(LocalSession(), mutate, ['value'], [str(p)]))['ok'])

    async def test_stream_without_finish_reason_rejected(self):
        import io
        class Response(io.BytesIO):
            headers = {'Content-Type': 'text/event-stream'}
        response = Response(b'data: {"choices":[{"delta":{"content":"partial"}}]}\n\ndata: [DONE]\n')
        with patch('urllib.request.urlopen', return_value=response):
            with self.assertRaisesRegex(RuntimeError, 'Incomplete stream'):
                serve.StreamExecutor(LocalSession())._request_once([], 5)

    async def test_upstream_stream_error_retries_without_partial_content(self):
        import io
        from unittest.mock import AsyncMock

        class Response(io.BytesIO):
            headers = {'Content-Type': 'text/event-stream'}

        partial = {'choices': [{'delta': {'content': 'DISCARD_PARTIAL_ACTION'}}]}
        failure = {'error': {'type': 'upstream_error',
                             'message': 'Unable to forward upstream stream'}}
        complete = {'choices': [{'delta': {'content': '{"actions":[]}'},
                                  'finish_reason': 'stop'}],
                    'usage': {'prompt_tokens': 10, 'completion_tokens': 5}}
        frame = lambda obj: ('data: ' + json.dumps(obj) + '\n\n').encode()
        broken = Response(frame(partial) + frame(failure) + b'data: [DONE]\n\n')
        recovered = Response(frame(complete) + b'data: [DONE]\n\n')
        executor = serve.StreamExecutor(cast(serve.taskbridge.Session, LocalSession()))
        messages = [{'role': 'user', 'content': 'Controlled offline retry fixture.'}]
        with patch('urllib.request.urlopen', side_effect=[broken, recovered]) as calls, \
             patch.object(serve, 'RETRY_WAITS', (0,)), \
             patch('serve.asyncio.sleep', new_callable=AsyncMock) as sleep:
            text = await executor.complete(messages)
        self.assertEqual(text, '{"actions":[]}')
        self.assertEqual(calls.call_count, 2)
        self.assertEqual(calls.call_args_list[0].args[0].data,
                         calls.call_args_list[1].args[0].data)
        self.assertEqual(executor.total_output, 5)
        sleep.assert_awaited_once_with(0)

    async def test_permanent_stream_error_does_not_retry(self):
        import io
        from unittest.mock import AsyncMock

        class Response(io.BytesIO):
            headers = {'Content-Type': 'text/event-stream'}

        failure = {'error': {'type': 'invalid_request_error',
                             'message': 'Invalid model request'}}
        response = Response(('data: ' + json.dumps(failure) + '\n\n').encode())
        executor = serve.StreamExecutor(cast(serve.taskbridge.Session, LocalSession()))
        with patch('urllib.request.urlopen', return_value=response) as calls, \
             patch('serve.asyncio.sleep', new_callable=AsyncMock) as sleep:
            with self.assertRaisesRegex(RuntimeError, 'HTTP 400: Invalid model request') as caught:
                await executor.complete([])
        cause = caught.exception.__cause__
        self.assertIsInstance(cause, serve.urllib.error.HTTPError)
        cast(serve.urllib.error.HTTPError, cause).close()
        self.assertEqual(calls.call_count, 1)
        sleep.assert_not_awaited()

    async def test_stream_retry_stops_at_existing_retry_budget(self):
        import io
        from unittest.mock import AsyncMock

        class Response(io.BytesIO):
            headers = {'Content-Type': 'text/event-stream'}

        # Some routers omit a structured code; the observed message still identifies
        # this transport failure without making arbitrary 400 errors retryable.
        failure = {'error': {'message': 'Unable to forward upstream stream'}}
        data = ('data: ' + json.dumps(failure) + '\n\n').encode()
        responses = [Response(data), Response(data)]
        executor = serve.StreamExecutor(cast(serve.taskbridge.Session, LocalSession()))
        with patch('urllib.request.urlopen', side_effect=responses) as calls, \
             patch.object(serve, 'RETRY_WAITS', (0,)), \
             patch('serve.asyncio.sleep', new_callable=AsyncMock) as sleep:
            with self.assertRaisesRegex(RuntimeError, 'Model request failed after retries'):
                await executor.complete([])
        self.assertEqual(calls.call_count, 2)
        sleep.assert_awaited_once_with(0)

    async def test_parameter_fallback_bounded_and_medium_default(self):
        with patch.dict('os.environ', {'REASONING_EFFORT': ''}):
            executor = serve.StreamExecutor(cast(serve.taskbridge.Session, LocalSession()))
            self.assertEqual(executor.effort, 'medium')
            self.assertTrue(executor._adapt_on_400('unsupported stream_options'))
            self.assertFalse(executor.use_stream_options)



    async def test_audit_tolerates_stderr_warnings_before_json(self):
        class MergedSession(LocalSession):
            async def exec(self, cmd, timeout_sec=120):
                p = subprocess.run(cmd, shell=True, executable='/bin/bash',
                                   stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                   text=True, timeout=timeout_sec)
                return {'exit_code': p.returncode, 'output': p.stdout, 'timed_out': False}

        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / 'result.txt'; p.write_text('42')
            cmd = (
                "python3 -c \"import warnings, json; warnings.warn('openpyxl deprecation'); "
                "print(json.dumps({'checks': [{'id': 'value', 'status': 'pass', 'evidence': '42'}]}))\""
            )
            res = await runtime.run_audit(MergedSession(), cmd, ['value'], [str(p)])
            self.assertTrue(res['ok'])

    async def test_phase_call_summary_updates_until_explicit_final(self):
        replies = iter([
            json.dumps({'phase_summary': 'Turn 1: reading manifest', 'final_message': '', 'actions': []}),
            json.dumps({'phase_summary': 'Turn 2: solved model', 'final_message': '', 'actions': []}),
            json.dumps({'phase_summary': 'Turn 3: done', 'final_message': 'Full engineering report: FS=1.82', 'actions': []}),
            json.dumps({'phase_summary': 'Turn 4: checking hashes', 'final_message': '', 'actions': []}),
        ])
        class DummyExec:
            session = LocalSession()
            async def complete(self, msgs, reserve_sec=45):
                return next(replies)
        ex = DummyExec()
        ex.session.final_message = 'Work started; no deliverable has yet been verified.'
        ex.session._final_is_summary = True
        await serve.phase_call(ex, [], 't1', {})
        self.assertEqual(ex.session.final_message, 'Turn 1: reading manifest')
        await serve.phase_call(ex, [], 't2', {})
        self.assertEqual(ex.session.final_message, 'Turn 2: solved model')
        await serve.phase_call(ex, [], 't3', {})
        self.assertEqual(ex.session.final_message, 'Full engineering report: FS=1.82')
        await serve.phase_call(ex, [], 't4', {})
        self.assertEqual(ex.session.final_message, 'Full engineering report: FS=1.82')

    async def test_adapt_on_400_never_drops_medium_effort_or_matches_generic_output(self):
        with patch.dict('os.environ', {'REASONING_EFFORT': 'medium'}):
            ex = serve.StreamExecutor(LocalSession())
            # Generic 400 mentioning 'output' must NOT halve max_output
            orig_max = ex.max_output
            self.assertFalse(ex._adapt_on_400('Invalid JSON in output schema'))
            self.assertEqual(ex.max_output, orig_max)
            # Rejecting reasoning_effort at medium must fail hard, NOT set effort=None
            self.assertFalse(ex._adapt_on_400('Unsupported parameter: reasoning_effort'))
            self.assertEqual(ex.effort, 'medium')
            # Explicit max_tokens limit error DOES halve max_output
            ex.token_param = 'max_tokens'
            self.assertTrue(ex._adapt_on_400('max_tokens exceeds maximum limit'))
            self.assertEqual(ex.max_output, orig_max // 2)

    async def test_indeterminate_audit_not_pass_but_converges_cleanly_on_repeat(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / 'result.txt'; p.write_text('42')
            report = json.dumps({'checks': [{'id': 'visual', 'status': 'indeterminate', 'evidence': 'no image tool'}]})
            import shlex
            cmd = 'printf %s ' + shlex.quote(report)
            res = await runtime.run_audit(LocalSession(), cmd, ['visual'], [str(p)])
            self.assertFalse(res['ok'])
            self.assertTrue(res['nonfailing_indeterminate'])


if __name__ == '__main__':
    unittest.main()


class TestIndeterminateSignature(unittest.TestCase):
    def test_indeterminate_signature_ignores_volatile_evidence(self):
        a1 = {
            'files': {'ok': True, 'files': [{'path': '/app/out.ifc', 'size': 1234, 'sha256': 'abc'}]},
            'report': {'checks': [
                {'id': 'clash', 'status': 'pass', 'evidence': '0 clashes; replay=6.67s'},
                {'id': 'ifc_contract', 'status': 'indeterminate', 'evidence': 'table absent (run 1)'},
            ]},
        }
        a2 = {
            'files': {'ok': True, 'files': [{'path': '/app/out.ifc', 'size': 1234, 'sha256': 'abc'}]},
            'report': {'checks': [
                {'id': 'ifc_contract', 'status': 'indeterminate', 'evidence': 'table absent (run 2)'},
                {'id': 'clash', 'status': 'pass', 'evidence': '0 clashes; replay=7.02s'},
            ]},
        }
        a3 = {
            'files': {'ok': True, 'files': [{'path': '/app/out.ifc', 'size': 1234, 'sha256': 'def'}]},
            'report': a2['report'],
        }
        self.assertEqual(runtime._indeterminate_signature(a1), runtime._indeterminate_signature(a2))
        self.assertNotEqual(runtime._indeterminate_signature(a1), runtime._indeterminate_signature(a3))


class TestRuntimeCornerAuditFixes(unittest.TestCase):
    def test_context_history_shrinks_full_recent_before_dropping_turn_0(self):
        big_out = 'X' * 25000
        history = [
            {'turn': i, 'summary': f'turn {i} key finding', 'results': [{'kind': 'exec', 'output': big_out}]}
            for i in range(15)
        ]
        formatted = runtime._format_context_history(history, full_recent=12, max_chars=120000)
        turns_kept = [item['turn'] for item in formatted]
        self.assertIn(0, turns_kept)
        self.assertIn(14, turns_kept)
        self.assertLessEqual(len(json.dumps(formatted)), 120000)

    def test_truncation_error_recovers_and_reuses_last_audit_command(self):
        import types
        audit_cmd = "python3 -c 'import json; print(json.dumps({\"checks\":[{\"id\":\"c1\",\"status\":\"pass\",\"evidence\":\"ok\"}]}))'"

        class FakeAPI:
            taskbridge = serve.taskbridge
            _NonRetryableModelError = serve._NonRetryableModelError
            PersistentStateLedger = serve.PersistentStateLedger
            resolve_container_path = staticmethod(serve.resolve_container_path)
            calls = 0

            async def build_manifest(self, session):
                return {'files': []}

            async def discover_mcp(self, session):
                return [], {}

            def StreamExecutor(self, session):
                return types.SimpleNamespace(cache_mark=False)

            def make_prefix(self, session, manifest, catalog, cache_mark=False):
                return []

            async def phase_call(self, *args, **kwargs):
                self.calls += 1
                if self.calls == 1:
                    raise serve._NonRetryableModelError('Model output truncated')
                if self.calls == 2:
                    return {
                        'phase_summary': 'set audit_command',
                        'ready_to_commit': False,
                        'audit_command': audit_cmd,
                        'required_check_ids': ['c1'],
                        'deliverable_paths': ['out.txt'],
                        'actions': [],
                    }
                return {
                    'phase_summary': 'commit reusing prior audit_command',
                    'ready_to_commit': True,
                    'deliverable_paths': ['out.txt'],
                    'actions': [],
                }

            async def run_actions(self, session, clients, actions, label='', reserve_sec=60):
                return []

        with tempfile.TemporaryDirectory() as td:
            (Path(td) / 'out.txt').write_text('verified', encoding='utf-8')
            session = types.SimpleNamespace(
                workdir=td,
                instruction='test',
                final_message='',
                time_left=lambda: 3600,
                log=self._async_noop,
                exec=self._make_local_exec(td),
            )
            api = FakeAPI()
            asyncio.run(runtime.solve(session, api))
            self.assertEqual(api.calls, 3)

    @staticmethod
    async def _async_noop(*args, **kwargs):
        return None

    @staticmethod
    def _make_local_exec(td):
        import subprocess
        async def _exec(cmd, timeout_sec=60):
            proc = subprocess.run(['bash', '-lc', cmd], cwd=td, capture_output=True, text=True, timeout=timeout_sec)
            return {'exit_code': proc.returncode, 'output': proc.stdout + proc.stderr, 'timed_out': False, 'truncated': False}
        return _exec
