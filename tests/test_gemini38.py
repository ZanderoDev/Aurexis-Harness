"""Offline unit tests for official Gemini 3.8 Flash prompt format, API rules, and anti-hallucination hooks."""
import os
import unittest
from unittest.mock import patch

import prompt
import runtime
import serve


class DummySession:
    workdir = '/app'
    instruction = 'Verify beam shear and write /app/output/report.md.'
    mcp_servers = []
    final_message = ''

    def time_left(self):
        return 3600

    async def log(self, text):
        pass

    async def usage(self, *args, **kwargs):
        pass

    async def exec(self, cmd, timeout_sec=120):
        return {'exit_code': 2, 'output': 'SyntaxError: invalid syntax', 'timed_out': False, 'truncated': False}


class Gemini38OfficialRulesTests(unittest.IsolatedAsyncioTestCase):
    def test_xml_system_instruction_sections_present(self):
        sys_text = prompt.render_system_instruction()
        for tag in (
            '<role>', '<instructions>', '<anti_hallucination_and_grounding>',
            '<visual_and_multimodal_rules>', '<tool_usage>',
            '<verification_and_convergence>', '<output_format>', '<example>',
        ):
            self.assertIn(tag, sys_text)

    def test_thinking_level_normalization_and_forbidden_params(self):
        with patch.dict(os.environ, {'MODEL_NAME': 'agy/gemini-3.8-flash', 'REASONING_EFFORT': 'minimal'}, clear=False):
            ex = serve.StreamExecutor(DummySession())
            self.assertTrue(ex.is_gemini)
            self.assertFalse(ex.cache_mark)
            self.assertEqual(ex.effort, 'low')
            self.assertEqual(ex._normalize_effort('max'), 'high')
            self.assertEqual(ex._normalize_effort('xhigh'), 'high')
            self.assertEqual(ex._normalize_effort('medium'), 'medium')
            self.assertEqual(ex.max_output, 65536)

            payload = ex._build_payload([
                {'role': 'system', 'content': 'sys'},
                {'role': 'user', 'content': ''},
                {'role': 'user', 'content': 'hello'},
                {'role': 'assistant', 'content': 'prefilled'},
            ])
            for forbidden in serve.FORBIDDEN_MODEL_PARAMS:
                self.assertNotIn(forbidden, payload)
            self.assertEqual([m['role'] for m in payload['messages']], ['system', 'user'])

    def test_400_adaptation_degrades_reasoning_effort_on_gemini(self):
        with patch.dict(os.environ, {'MODEL_NAME': 'agy/gemini-3.8-flash', 'REASONING_EFFORT': 'high', 'ALLOW_DROP_EFFORT': '0'}, clear=False):
            ex = serve.StreamExecutor(DummySession())
            self.assertEqual(ex.effort, 'high')
            self.assertTrue(ex._adapt_on_400('HTTP 400: unsupported parameter reasoning_effort'))
            self.assertEqual(ex.effort, 'medium')
            self.assertFalse(ex._adapt_on_400('HTTP 400: unsupported parameter reasoning_effort'))
        with patch.dict(os.environ, {'MODEL_NAME': 'agy/gemini-3.8-flash', 'REASONING_EFFORT': 'medium', 'ALLOW_DROP_EFFORT': '1'}, clear=False):
            ex2 = serve.StreamExecutor(DummySession())
            self.assertTrue(ex2._adapt_on_400('HTTP 400: unsupported parameter reasoning_effort'))
            self.assertIsNone(ex2.effort)

    def test_extract_content_delta_filters_thoughts(self):
        obj = {
            'choices': [{
                'finish_reason': 'stop',
                'delta': {
                    'content': [
                        {'type': 'thinking', 'text': 'internal reasoning'},
                        {'type': 'text', 'thought': True, 'text': 'hidden thought'},
                        {'type': 'text', 'text': '{"actions":[]}'},
                    ]
                },
            }]
        }
        text, finish = serve.StreamExecutor._extract_content_delta(obj)
        self.assertEqual(text, '{"actions":[]}')
        self.assertEqual(finish, 'stop')

    def test_long_context_xml_ordering_context_first_instruction_last(self):
        sess = DummySession()
        prefix = serve.make_prefix(sess, {'files': []}, [], cache_mark=False)
        self.assertEqual(prefix[0]['role'], 'system')
        self.assertIn('<anti_hallucination_and_grounding>', prefix[0]['content'])
        self.assertIn('<task_context>', prefix[1]['content'])
        self.assertIn('<corpus_manifest>', prefix[1]['content'])

        turn_xml = serve._build_turn_xml(
            phase_name='observe_act_verify',
            left=1200,
            started_ts=0.0,
            state_ledger=None,
            context={'turn': 2, 'recent_rounds': [{'turn': 1}], 'deliverable_paths': ['/app/out.md'], 'instruction': 'Check loads.'},
            visual_inputs=[],
        )
        self.assertLess(turn_xml.index('<state_ledger>'), turn_xml.index('<task>'))
        self.assertLess(turn_xml.index('<recent_rounds>'), turn_xml.index('<task>'))
        self.assertLess(turn_xml.index('<task>'), turn_xml.index('<final_instruction>'))
        self.assertIn('Based on the task context', turn_xml)

    async def test_run_actions_structured_error_feedback(self):
        res = await serve.run_actions(DummySession(), {}, [{'kind': 'exec', 'command': 'false', 'purpose': 'test'}], 't0')
        self.assertEqual(res[0]['status'], 'ERROR')
        self.assertEqual(res[0]['error_code'], 'EXEC_NONZERO_EXIT')
        self.assertIn('remediation_hint', res[0])

    def test_adaptive_thinking_selection(self):
        with patch.dict(os.environ, {'ADAPTIVE_THINKING': '0'}, clear=False):
            self.assertIsNone(runtime._select_thinking_effort(0, {'mode': 'normal'}, False, False, False))
        with patch.dict(os.environ, {'ADAPTIVE_THINKING': '1'}, clear=False):
            self.assertEqual(runtime._select_thinking_effort(0, {'mode': 'normal'}, False, False, False), 'high')
            self.assertEqual(runtime._select_thinking_effort(3, {'mode': 'normal'}, False, False, False), 'medium')
            self.assertEqual(runtime._select_thinking_effort(3, {'mode': 'normal'}, True, False, False), 'high')
            self.assertEqual(runtime._select_thinking_effort(3, {'mode': 'normal'}, False, True, False), 'high')
            self.assertEqual(runtime._select_thinking_effort(3, {'mode': 'convergence_priority'}, False, False, False), 'high')


if __name__ == '__main__':
    unittest.main()
