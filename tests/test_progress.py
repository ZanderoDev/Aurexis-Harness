"""Progress signals are heuristics, never grader results or engineering proof."""
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch
import runtime


class ProgressTests(unittest.TestCase):
    def test_reworded_repeated_actions_do_not_count_as_progress(self):
        tracker = runtime.ProgressTracker(warn_after=2, stop_after=4)
        status = None
        for index in range(5):
            status = tracker.observe(
                {'phase_summary': f'Different narration {index}'},
                [{'kind': 'exec', 'purpose': f'Different purpose {index}',
                  'exit_code': 0, 'output': 'same unreadable raster'}],
                {'facts': {}, 'constraints': {}, 'checklist': []}, [])
        self.assertTrue(status['stop'])
        self.assertIn('view_image', status['warning'])

    def test_new_evidence_and_actual_output_changes_reset_stall(self):
        tracker = runtime.ProgressTracker(warn_after=2, stop_after=4)
        empty = {'facts': {}, 'constraints': {}, 'checklist': []}
        tracker.observe({}, [], empty, [])
        tracker.observe({}, [], empty, [])
        status = tracker.observe({}, [], {'facts': {'dimension_m': 4.5}}, [])
        self.assertEqual(status['stagnant_turns'], 0)
        tracker.observe({}, [], {'facts': {'dimension_m': 4.5}}, [])
        status = tracker.observe({}, [], {'facts': {'dimension_m': 4.5}}, [
            {'path': '/task/result.ifc', 'size': 100, 'sha256': 'hash-v1', 'regular': True}])
        self.assertEqual(status['stagnant_turns'], 0)
        self.assertFalse(status['stop'])

    def test_a_new_image_crop_counts_as_bounded_observation(self):
        tracker = runtime.ProgressTracker(warn_after=2, stop_after=4, max_visual_resets=2, max_soft_resets=2)
        tracker.observe({}, [], {}, [])
        tracker.observe({}, [], {}, [])
        result = {'kind': 'view_image', 'visual_input': {
            'source_sha256': 'fixture', 'page': 1, 'crop': [0, 0, 10, 10], 'queued': True}}
        status = tracker.observe({}, [result], {}, [])
        self.assertEqual(status['stagnant_turns'], 0)

    def test_pola_a_crop_drift_and_disjoint_crop_spam_stop(self):
        # 1px crop drift (>85% IoU) must not reset stall at all
        drift = runtime.ProgressTracker(warn_after=6, stop_after=12, max_repeated=20)
        stopped_at = None
        for i in range(34):
            res = [{'kind': 'view_image', 'output': f'crop-{i}', 'visual_input': {
                'source': '/task/plan.pdf', 'source_sha256': 'abc', 'page': 1,
                'crop': [i, 0, i + 100, 100]}}]
            st = drift.observe({}, res, {'facts': {}, 'constraints': {}, 'checklist': []}, [])
            if st['stop']:
                stopped_at = i
                break
        self.assertIsNotNone(stopped_at)
        self.assertLessEqual(stopped_at, 16)

        # Even completely disjoint crops must stop once soft/visual reset budget is exhausted
        disjoint = runtime.ProgressTracker(warn_after=6, stop_after=12, max_repeated=20,
                                           max_soft_resets=4, max_visual_resets=4)
        stopped_disjoint = None
        for i in range(34):
            res = [{'kind': 'view_image', 'output': f'tile-{i}', 'visual_input': {
                'source': '/task/plan.pdf', 'source_sha256': 'abc', 'page': 1,
                'crop': [i * 100, 0, (i + 1) * 100, 100]}}]
            st = disjoint.observe({}, res, {'facts': {}, 'constraints': {}, 'checklist': []}, [])
            if st['stop']:
                stopped_disjoint = i
                break
        self.assertIsNotNone(stopped_disjoint)
        self.assertLessEqual(stopped_disjoint, 18)

    def test_pola_b_fact_oscillation_and_churn_stop(self):
        # 2-state oscillation A <-> B must be caught by seen_soft_signatures
        osc = runtime.ProgressTracker(warn_after=6, stop_after=12, max_repeated=20)
        stopped_osc = None
        for i in range(34):
            st = osc.observe({}, [{'kind': 'exec', 'exit_code': 0, 'output': f'out-{i}'}],
                             {'facts': {'k': i % 2}, 'constraints': {}, 'checklist': []}, [])
            if st['stop']:
                stopped_osc = i
                break
        self.assertIsNotNone(stopped_osc)
        self.assertLessEqual(stopped_osc, 14)

        # Continuous new fact churn without hard progress must also stop
        churn = runtime.ProgressTracker(warn_after=6, stop_after=12, max_repeated=20, max_soft_resets=4)
        stopped_churn = None
        for i in range(34):
            st = churn.observe({}, [{'kind': 'exec', 'exit_code': 0, 'output': f'out-{i}'}],
                               {'facts': {f'note_{i}': i}, 'constraints': {}, 'checklist': []}, [])
            if st['stop']:
                stopped_churn = i
                break
        self.assertIsNotNone(stopped_churn)
        self.assertLessEqual(stopped_churn, 18)

    def test_pola_c_mtime_touch_without_content_change_does_not_reset_stall(self):
        tracker = runtime.ProgressTracker(warn_after=6, stop_after=12, max_repeated=20)
        stopped_at = None
        for i in range(34):
            outputs = [{'path': '/task/out.txt', 'size': 42, 'sha256': 'same-digest',
                        'mtime_ns': 1_700_000_000_000 + i, 'regular': True}]
            st = tracker.observe({}, [{'kind': 'exec', 'exit_code': 0, 'output': f'touch-{i}'}],
                                 {'facts': {}, 'constraints': {}, 'checklist': []}, outputs)
            if st['stop']:
                stopped_at = i
                break
        self.assertIsNotNone(stopped_at)
        self.assertLessEqual(stopped_at, 13)

        # Genuine content hash change DOES reset stall
        fresh = runtime.ProgressTracker(warn_after=2, stop_after=4, max_repeated=10)
        fresh.observe({}, [], {}, [{'path': '/task/out.txt', 'size': 42, 'sha256': 'v1', 'regular': True}])
        fresh.observe({}, [], {}, [{'path': '/task/out.txt', 'size': 42, 'sha256': 'v1', 'regular': True}])
        st = fresh.observe({}, [], {}, [{'path': '/task/out.txt', 'size': 45, 'sha256': 'v2', 'regular': True}])
        self.assertEqual(st['stagnant_turns'], 0)
        self.assertFalse(st['stop'])

    def test_scenario_h_prime_multipage_pdf_reading_does_not_stop_early(self):
        tracker = runtime.ProgressTracker(warn_after=6, stop_after=12, max_repeated=4)
        for page in range(1, 31):
            res = [{
                'kind': 'view_image',
                'path': '/task/spec.pdf',
                'output': 'Image pixels queued for the next model call; not yet interpreted.',
                'visual_input': {
                    'source': '/task/spec.pdf',
                    'source_sha256': 'pdfhash123',
                    'page': page,
                    'crop': [0, 0, 1200, 1600],
                },
            }]
            st = tracker.observe({}, res, {'facts': {f'p{page}': f'val_{page}'}, 'constraints': {}, 'checklist': []}, [])
            self.assertFalse(st['stop'], f'Premature stop while reading PDF page {page}: {st}')
            self.assertEqual(st['repeated_observation_turns'], 0)

    def test_repeated_identical_observations_trigger_stop(self):
        tracker = runtime.ProgressTracker(warn_after=6, stop_after=12, max_repeated=4)
        status = None
        for _ in range(5):
            status = tracker.observe(
                {}, [{'kind': 'exec', 'exit_code': 0, 'output': 'identical'}],
                {'facts': {}, 'constraints': {}, 'checklist': []}, [])
        self.assertTrue(status['stop'])
        self.assertEqual(status['repeated_observation_turns'], 4)

    def test_typo_deliverable_path_can_be_corrected_when_missing(self):
        resolver = lambda wd, p: p if p.startswith('/') else wd + '/' + p
        existing = ['/task/real.txt', '/task/typo.txt']
        last_outputs = [
            {'path': '/task/real.txt', 'size': 10, 'sha256': 'abc', 'regular': True},
            {'path': '/task/typo.txt', 'missing': True},
        ]
        merged = runtime._merge_deliverable_paths(existing, ['/task/real.txt'], last_outputs, '/task', resolver)
        self.assertEqual(merged, ['/task/real.txt'])

    def test_audit_diagnostics_explain_missing_ids_without_passing_them(self):
        audit = {'ok': False, 'report': {'checks': [
            {'id': 'a', 'status': 'pass', 'evidence': 'controlled saved-file check'}]}}
        diagnostics = runtime.audit_diagnostics(audit, ['a', 'b'])
        self.assertEqual(diagnostics['missing_ids'], ['b'])
        self.assertFalse(audit['ok'])
        self.assertFalse(runtime.audit_passes(audit['report'], ['a', 'b']))
        malformed = runtime.audit_diagnostics({'report': {'checks': None}}, ['a'])
        self.assertEqual(malformed['missing_ids'], ['a'])

    def test_incomplete_status_cannot_reuse_a_success_claim_unchanged(self):
        class Session:
            final_message = 'Everything completed and verified.'
        message = runtime.incomplete_final(Session(), 'stagnant work; completion audit not passed')
        self.assertTrue(message.startswith('INCOMPLETE:'))
        self.assertIn('completion audit not passed', message)


class RuntimeIntegrationTests(unittest.IsolatedAsyncioTestCase):
    async def test_solve_stops_reworded_stall_before_full_turn_budget(self):
        import serve

        class Session:
            instruction = 'Controlled offline progress fixture.'
            workdir = '/task'
            mcp_servers = []
            final_message = ''
            def time_left(self):
                return 600
            async def log(self, message):
                pass

        session = Session()
        with tempfile.TemporaryDirectory() as directory:
            ledger = serve.PersistentStateLedger(str(Path(directory) / 'ledger.json'))
            calls = []
            async def phase(executor, prefix, name, context, **kwargs):
                calls.append(context)
                session.final_message = 'Model is still repeating discovery.'
                return {'phase_summary': f'Different narrative {len(calls)}',
                        'actions': [{'kind': 'exec', 'command': f'probe-{len(calls)}'}],
                        'ready_to_commit': False}
            api = SimpleNamespace(
                build_manifest=AsyncMock(return_value={}),
                discover_mcp=AsyncMock(return_value=([], {})),
                StreamExecutor=serve.StreamExecutor,
                PersistentStateLedger=lambda path: ledger,
                make_prefix=lambda *args, **kwargs: [],
                phase_call=phase,
                run_actions=AsyncMock(return_value=[{'kind': 'exec', 'exit_code': 0,
                                                    'output': 'same unreadable output'}]),
                resolve_container_path=serve.resolve_container_path,
                taskbridge=serve.taskbridge)
            with patch.dict(os.environ, {'MAX_AGENT_TURNS': '20', 'STALL_WARN_TURNS': '2',
                                         'STALL_STOP_TURNS': '4', 'STALL_REPEAT_STOP_TURNS': '4'}):
                final = await runtime.solve(session, api)
            self.assertTrue(final.startswith('INCOMPLETE:'))
            self.assertEqual(len(calls), 5)
            self.assertTrue(calls[-1]['progress_guard']['warning'])
            state = json.loads((Path(directory) / 'ledger.json').read_text())
            self.assertTrue(state['progress_guard']['stop'])

    async def test_solve_stops_repeated_failed_audits_before_turn_budget(self):
        import serve

        class Session:
            instruction = 'Controlled offline audit-cap fixture.'
            workdir = '/task'
            mcp_servers = []
            final_message = ''
            def time_left(self):
                return 600
            async def log(self, message):
                pass

        session = Session()
        with tempfile.TemporaryDirectory() as directory:
            ledger = serve.PersistentStateLedger(str(Path(directory) / 'ledger.json'))
            calls = []
            async def phase(executor, prefix, name, context, **kwargs):
                calls.append(context)
                return {
                    'phase_summary': f'Audit attempt {len(calls)}',
                    'deliverable_paths': ['/task/out.txt'],
                    'required_check_ids': ['c1'],
                    'ready_to_commit': True,
                    'audit_command': 'echo bad',
                    'actions': [{'kind': 'exec', 'command': f'step-{len(calls)}'}],
                }
            api = SimpleNamespace(
                build_manifest=AsyncMock(return_value={}),
                discover_mcp=AsyncMock(return_value=([], {})),
                StreamExecutor=serve.StreamExecutor,
                PersistentStateLedger=lambda path: ledger,
                make_prefix=lambda *args, **kwargs: [],
                phase_call=phase,
                run_actions=AsyncMock(side_effect=lambda *a, **kw: [
                    {'kind': 'exec', 'exit_code': 0, 'output': f'step-{len(calls)}'}
                ]),
                resolve_container_path=serve.resolve_container_path,
                taskbridge=serve.taskbridge)
            fake_audit = AsyncMock(return_value={'ok': False, 'error': 'check c1 failed', 'report': {'checks': []}})
            with patch.object(runtime, 'run_audit', fake_audit), \
                 patch.dict(os.environ, {'MAX_AGENT_TURNS': '30', 'MAX_FAILED_AUDITS': '6',
                                         'MAX_IDENTICAL_AUDIT_FAILURES': '3'}):
                final = await runtime.solve(session, api)
            self.assertTrue(final.startswith('INCOMPLETE:'))
            self.assertIn('Repeated audit failures', final)
            self.assertEqual(len(calls), 3)


    async def test_unbounded_turns_passes_turn_50_with_awareness_signal_without_stopping(self):
        import serve

        class Session:
            instruction = 'Controlled unbounded-turn fixture.'
            workdir = '/task'
            mcp_servers = []
            final_message = ''
            def time_left(self):
                return 3600
            async def log(self, message):
                pass

        session = Session()
        with tempfile.TemporaryDirectory() as directory:
            out_file = Path(directory) / 'result.txt'
            ledger = serve.PersistentStateLedger(str(Path(directory) / 'ledger.json'))
            calls = []
            async def phase(executor, prefix, name, context, **kwargs):
                t = context['turn']
                calls.append(context)
                # Simulate steady real checklist progress across 55 turns (no deliverable until turn 55)
                if t == 55:
                    out_file.write_text('verified baseline', encoding='utf-8')
                    session.final_message = 'Completed cleanly at turn 55.'
                    return {
                        'phase_summary': 'Turn 55: deliverable written and auditing',
                        'state_patch': {'checklist': [{'id': f'step_{k}', 'completed': True} for k in range(t + 1)]},
                        'deliverable_paths': [str(out_file)],
                        'required_check_ids': ['c1'],
                        'ready_to_commit': True,
                        'audit_command': 'echo ok',
                        'final_message': 'Completed cleanly at turn 55.',
                        'actions': [{'kind': 'exec', 'command': 'echo done'}],
                    }
                return {
                    'phase_summary': f'Turn {t}: extracting evidence',
                    'state_patch': {'checklist': [{'id': f'step_{k}', 'completed': True} for k in range(t + 1)]},
                    'actions': [{'kind': 'exec', 'command': f'step-{t}'}],
                    'ready_to_commit': False,
                }
            api = SimpleNamespace(
                build_manifest=AsyncMock(return_value={}),
                discover_mcp=AsyncMock(return_value=([], {})),
                StreamExecutor=serve.StreamExecutor,
                PersistentStateLedger=lambda path: ledger,
                make_prefix=lambda *args, **kwargs: [],
                phase_call=phase,
                run_actions=AsyncMock(side_effect=lambda *a, **kw: [
                    {'kind': 'exec', 'exit_code': 0, 'output': f'step-ok-{len(calls)}'}
                ]),
                resolve_container_path=serve.resolve_container_path,
                taskbridge=serve.taskbridge)
            fake_audit = AsyncMock(return_value={'ok': True, 'report': {'checks': [{'id': 'c1', 'status': 'pass', 'evidence': 'ok'}]}})
            with patch.object(runtime, 'run_audit', fake_audit),                  patch.dict(os.environ, {'MAX_AGENT_TURNS': '0'}):
                final = await runtime.solve(session, api)
            self.assertEqual(final, 'Completed cleanly at turn 55.')
            self.assertEqual(len(calls), 56)
            # At turn 50 with no deliverable yet, awareness_signal must nudge without stopping
            sig50 = calls[50]['awareness_signal']
            self.assertEqual(sig50['mode'], 'milestone_reflection')
            self.assertTrue(any('turn 50' in n for n in sig50['notes']))


    async def test_no_limit_mode_never_hard_stops_on_stall_or_crops(self):
        import vision
        from PIL import Image
        import io
        # 1. Vision with MAX_CROPS_PER_PAGE=0 allows >8 disjoint crops on same page
        buf = io.BytesIO()
        Image.new('RGB', (1000, 1000), 'white').save(buf, 'PNG')
        raw = buf.getvalue()
        class DummyS:
            pass
        s = DummyS()
        with patch.dict(os.environ, {'MAX_CROPS_PER_PAGE': '0'}):
            for i in range(12):
                x0 = (i % 5) * 150
                y0 = (i // 5) * 150
                prep = vision.prepare(raw, '/task/big.png', {'crop': [x0, y0, x0 + 100, y0 + 100]})
                vision.enqueue(s, prep)
                s._pending_visual_inputs = []
        # 2. ProgressTracker with stop_after=0 warns but NEVER sets stop=True
        tr = runtime.ProgressTracker(warn_after=2, stop_after=0)
        for _ in range(30):
            st = tr.observe({}, [{'kind': 'exec', 'exit_code': 0, 'output': 'same'}], {}, [])
        self.assertTrue(st['warning'])
        self.assertFalse(st['stop'])


if __name__ == '__main__':
    unittest.main()
