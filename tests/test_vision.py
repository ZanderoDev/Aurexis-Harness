"""Controlled offline multimodal fixtures; no benchmark tasks or graders."""
import base64
import io
import json
import unittest
from typing import Any, cast
from PIL import Image
import serve

# Protocol-compatible test doubles intentionally replace concrete transport classes.
run_actions = cast(Any, serve.run_actions)
phase_call = cast(Any, serve.phase_call)


def png_bytes(size=(320, 160), color: Any = 'red'):
    output = io.BytesIO()
    Image.new('RGB', size, color).save(output, 'PNG')
    return output.getvalue()


class MemorySession:
    workdir = '/task'
    instruction = 'Inspect the supplied controlled fixture.'
    final_message = ''
    mcp_servers = []

    def __init__(self, files):
        self.files = files
        self.reads = []
        self.logs = []

    def time_left(self):
        return 600

    async def read_file(self, path):
        self.reads.append(path)
        if path not in self.files:
            raise serve.taskbridge.TaskError('missing fixture')
        return self.files[path]

    async def log(self, message):
        self.logs.append(message)


class Recorder:
    def __init__(self, session):
        self.session = session
        self.calls = []

    async def complete(self, messages, reserve_sec=45):
        self.calls.append(messages)
        return json.dumps({'phase_summary': 'Controlled offline image received.',
                           'ready_to_commit': False, 'actions': []})


class VisionTests(unittest.IsolatedAsyncioTestCase):
    async def test_crop_and_resize_preserve_coordinates_and_source(self):
        original = Image.new('RGB', (320, 160), 'red')
        original.paste('blue', (160, 0, 320, 160))
        buffer = io.BytesIO()
        original.save(buffer, 'PNG')
        session = MemorySession({'/task/colors.png': buffer.getvalue()})
        result = await run_actions(session, {}, [
            {'kind': 'view_image', 'path': 'colors.png', 'crop': [160, 0, 320, 160],
             'max_side': 80}], 'crop')
        self.assertNotIn('error', result[0])
        visual = result[0]['visual_input']
        self.assertEqual(visual['source_size'], [320, 160])
        self.assertEqual(visual['crop'], [160, 0, 320, 160])
        self.assertEqual(visual['sent_size'], [80, 80])
        executor = Recorder(session)
        await phase_call(executor, [], 'crop', {})
        url = executor.calls[0][-1]['content'][1]['image_url']['url']
        with Image.open(io.BytesIO(base64.b64decode(url.split(',', 1)[1]))) as cropped:
            self.assertEqual(cropped.getpixel((40, 40)), (0, 0, 255))
        self.assertEqual(session.files['/task/colors.png'], buffer.getvalue())

    async def test_pdf_page_is_rendered_as_pixels(self):
        first = Image.new('RGB', (120, 80), 'red')
        second = Image.new('RGB', (120, 80), 'blue')
        buffer = io.BytesIO()
        first.save(buffer, 'PDF', save_all=True, append_images=[second])
        session = MemorySession({'/task/drawing.pdf': buffer.getvalue()})
        result = await run_actions(session, {}, [
            {'kind': 'view_image', 'path': 'drawing.pdf', 'page': 2}], 'pdf')
        self.assertNotIn('error', result[0])
        self.assertEqual(result[0]['visual_input']['page'], 2)
        executor = Recorder(session)
        await phase_call(executor, [], 'pdf', {})
        url = executor.calls[0][-1]['content'][1]['image_url']['url']
        with Image.open(io.BytesIO(base64.b64decode(url.split(',', 1)[1]))) as page:
            r, g, b = cast(tuple[int, int, int], page.convert('RGB').getpixel((20, 20)))
            self.assertGreater(b, 200)
            self.assertLess(r, 30)

    async def test_read_file_image_attaches_pixels_automatically(self):
        session = MemorySession({'/task/diagram.png': png_bytes()})
        result = await run_actions(session, {}, [
            {'kind': 'read_file', 'path': 'diagram.png'}], 'read')
        self.assertIn('visual_input', result[0])
        executor = Recorder(session)
        await phase_call(executor, [], 'read', {'results': result})
        self.assertEqual(executor.calls[0][-1]['content'][1]['type'], 'image_url')

    async def test_mcp_image_is_preserved_without_leaking_base64_into_text(self):
        class Client:
            async def call_tool(self, name, arguments):
                return {'content': [{'type': 'text', 'text': 'Controlled rendered drawing.'},
                                    {'type': 'image', 'mimeType': 'image/png',
                                     'data': base64.b64encode(png_bytes()).decode()}]}
        session = MemorySession({})
        result = await run_actions(session, {'apps': Client()}, [
            {'kind': 'mcp', 'server': 'apps', 'tool': 'render', 'arguments': {}}], 'mcp')
        self.assertIn('visual_inputs', result[0])
        self.assertNotIn(base64.b64encode(png_bytes()).decode()[:80], json.dumps(result))
        executor = Recorder(session)
        await phase_call(executor, [], 'mcp', {'results': result})
        self.assertEqual(executor.calls[0][-1]['content'][1]['type'], 'image_url')

    async def test_invalid_crop_and_oversized_queue_return_errors(self):
        session = MemorySession({'/task/diagram.png': png_bytes()})
        for crop in ([100, 0, 50, 30], [-1, 0, 20, 20], [0, 0, 999, 20], [0, 0, 1.5, 20]):
            result = await run_actions(session, {}, [
                {'kind': 'view_image', 'path': 'diagram.png', 'crop': crop}], 'bad-crop')
            self.assertIn('error', result[0])
        files = {'/task/' + str(i) + '.png': png_bytes(color=(i * 20, 0, 0)) for i in range(5)}
        limited = MemorySession(files)
        results = await run_actions(limited, {}, [
            {'kind': 'view_image', 'path': str(i) + '.png'} for i in range(5)], 'limit')
        self.assertTrue(all('error' not in r for r in results[:4]))
        self.assertIn('error', results[4])
        self.assertEqual(len(limited.reads), 4)

    async def test_failed_model_call_preserves_pending_images_for_retry(self):
        from unittest.mock import AsyncMock
        session = MemorySession({'/task/diagram.png': png_bytes()})
        await run_actions(session, {}, [{'kind': 'view_image', 'path': 'diagram.png'}], 'fixture')
        executor = Recorder(session)
        executor.complete = AsyncMock(side_effect=RuntimeError('controlled offline failure'))
        with self.assertRaisesRegex(RuntimeError, 'controlled offline failure'):
            await phase_call(executor, [], 'fixture', {})
        recovered = Recorder(session)
        await phase_call(recovered, [], 'retry', {})
        self.assertEqual(recovered.calls[0][-1]['content'][1]['type'], 'image_url')

    async def test_view_image_sends_pixels_not_base64_text_and_releases_queue(self):
        session = MemorySession({'/task/diagram.png': png_bytes()})
        results = await run_actions(session, {}, [
            {'kind': 'view_image', 'path': 'diagram.png'}], 'fixture')
        self.assertNotIn('error', results[0])
        self.assertEqual(session.reads, ['/task/diagram.png'])
        self.assertNotIn('base64,', json.dumps(results))
        executor = Recorder(session)
        await phase_call(executor, [], 'fixture', {'results': results})
        content = executor.calls[0][-1]['content']
        self.assertIsInstance(content, list)
        pictures = [item for item in content if item['type'] == 'image_url']
        self.assertEqual(len(pictures), 1)
        decoded = base64.b64decode(pictures[0]['image_url']['url'].split(',', 1)[1])
        with Image.open(io.BytesIO(decoded)) as image:
            self.assertEqual(image.size, (320, 160))
            self.assertEqual(image.convert('RGB').getpixel((100, 80)), (255, 0, 0))
        self.assertNotIn('base64,', content[0]['text'])
        await phase_call(executor, [], 'fixture2', {})
        self.assertIsInstance(executor.calls[1][-1]['content'], str)


    async def test_per_page_crop_cap_and_high_iou_overlap_rejected(self):
        session = MemorySession({'/task/plan.png': png_bytes(size=(400, 200))})
        # First crop succeeds
        r1 = await run_actions(session, {}, [
            {'kind': 'view_image', 'path': 'plan.png', 'crop': [0, 0, 100, 100]}], 'c1')
        self.assertNotIn('error', r1[0])
        # Acknowledge delivery so queue is empty, then try 1px shifted crop (>85% IoU)
        await phase_call(Recorder(session), [], 'c1', {})
        r2 = await run_actions(session, {}, [
            {'kind': 'view_image', 'path': 'plan.png', 'crop': [1, 0, 101, 100]}], 'c2')
        self.assertIn('error', r2[0])
        self.assertIn('85%', r2[0]['error'])

        # Disjoint crops succeed up to MAX_CROPS_PER_PAGE (8 total including r1), then fail
        for i in range(1, 8):
            x0 = (i % 4) * 100
            y0 = (i // 4) * 100
            ri = await run_actions(session, {}, [
                {'kind': 'view_image', 'path': 'plan.png', 'crop': [x0, y0, x0 + 100, y0 + 100]}], f'd{i}')
            self.assertNotIn('error', ri[0], f'crop {i} unexpectedly failed: {ri[0]}')
            await phase_call(Recorder(session), [], f'd{i}', {})

        # 9th crop on same page must be rejected by MAX_CROPS_PER_PAGE
        r9 = await run_actions(session, {}, [
            {'kind': 'view_image', 'path': 'plan.png', 'crop': [0, 0, 50, 50]}], 'd9')
        self.assertIn('error', r9[0])
        self.assertIn('limit', r9[0]['error'].lower())

    async def test_null_optional_fields_default_cleanly(self):
        session = MemorySession({'/task/diagram.png': png_bytes()})
        results = await run_actions(session, {}, [{
            'kind': 'view_image', 'path': 'diagram.png',
            'page': None, 'crop': None, 'max_side': None, 'detail': None,
        }], 'null-opts')
        self.assertNotIn('error', results[0])
        self.assertEqual(results[0]['visual_input']['source_size'], [320, 160])


if __name__ == '__main__':
    unittest.main()

    def test_same_crop_allowed_at_higher_resolution(self):
        img = Image.new('RGB', (2000, 2000), 'white')
        buf = io.BytesIO()
        img.save(buf, 'PNG')
        raw = buf.getvalue()
        session = types.SimpleNamespace()
        p1 = vision.prepare(raw, 'plan.png', {'crop': [100, 100, 1500, 1500], 'max_side': 600})
        vision.enqueue(session, p1)
        vision.acknowledge(session, vision.pending(session))
        # Same crop at same resolution must still be rejected
        p2 = vision.prepare(raw, 'plan.png', {'crop': [100, 100, 1500, 1500], 'max_side': 600})
        with self.assertRaises(ValueError):
            vision.enqueue(session, p2)
        # Same crop at significantly higher resolution (>1.25x) must be allowed
        p3 = vision.prepare(raw, 'plan.png', {'crop': [100, 100, 1500, 1500], 'max_side': 1200})
        res = vision.enqueue(session, p3)
        self.assertTrue(res['queued'])
