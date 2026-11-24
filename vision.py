"""Bounded, per-session image transport. Pixels never enter text logs or ledgers."""
from __future__ import annotations
import asyncio
import base64
import hashlib
import io
import math
import os
import threading
import warnings

from PIL import Image, ImageOps

MAX_INPUT_BYTES = 10_000_000
MAX_PIXELS = 40_000_000
MAX_IMAGE_BYTES = 3_000_000
MAX_IMAGES = 4
MAX_QUEUE_BYTES = 8_000_000  # Encoded data URL characters, not decoded file bytes.
MAX_CROPS_PER_PAGE = max(0, int(os.getenv('MAX_CROPS_PER_PAGE', '8')))
MAX_CROP_IOU = 0.85


_PDF_LOCK = threading.Lock()  # PDFium is not safe to call concurrently, even for different PDFs.


def _crop_iou(a: list[int], b: list[int]) -> float:
    inter_w = max(0, min(a[2], b[2]) - max(a[0], b[0]))
    inter_h = max(0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = inter_w * inter_h
    if inter <= 0:
        return 0.0
    area_a = max(0, a[2] - a[0]) * max(0, a[3] - a[1])
    area_b = max(0, b[2] - b[0]) * max(0, b[3] - b[1])
    union = area_a + area_b - inter
    return inter / union if union > 0 else 0.0


def _pdf_image(raw, page_number):
    import pypdfium2 as pdfium
    with _PDF_LOCK:
        document = pdfium.PdfDocument(raw)
        try:
            count = len(document)
            if not isinstance(page_number, int) or isinstance(page_number, bool) or not 1 <= page_number <= count:
                raise ValueError(f'PDF page must be an integer from 1 to {count}.')
            page = document[page_number - 1]
            try:
                width, height = page.get_size()
                if not all(math.isfinite(v) and v > 0 for v in (width, height)):
                    raise ValueError('Invalid PDF page dimensions.')
                scale = min(2.0, 6000 / max(width, height), math.sqrt(MAX_PIXELS / (width * height)))
                bitmap = page.render(scale=scale)
                try:
                    image = bitmap.to_pil().copy()
                finally:
                    bitmap.close()
            finally:
                page.close()
            return image, {'page': page_number, 'page_count': count, 'pdf_raster_dpi': round(scale * 72, 3)}
        finally:
            document.close()


def prepare(raw: bytes, source: str, options: dict) -> dict:
    if not raw or len(raw) > MAX_INPUT_BYTES:
        raise ValueError('Image input is empty or over the 10 MB protocol limit; render/crop a smaller input.')
    raw_max_side = options.get('max_side')
    max_side = 2400 if raw_max_side is None else raw_max_side
    if not isinstance(max_side, int) or isinstance(max_side, bool) or not 64 <= max_side <= 4096:
        raise ValueError('max_side must be an integer from 64 to 4096.')
    raw_detail = options.get('detail')
    detail = 'high' if raw_detail is None else raw_detail
    if detail not in ('auto', 'high', 'low'):
        raise ValueError('detail must be auto, high, or low.')
    raw_page = options.get('page')
    page_num = 1 if raw_page is None else raw_page
    extra = {}
    try:
        if raw.lstrip().startswith(b'%PDF-'):
            image, extra = _pdf_image(raw, page_num)
        else:
            if page_num != 1:
                raise ValueError('Page selection is only supported for PDFs.')
            with warnings.catch_warnings():
                warnings.simplefilter('error', Image.DecompressionBombWarning)
                with Image.open(io.BytesIO(raw), formats=('PNG', 'JPEG', 'WEBP', 'GIF', 'TIFF', 'BMP')) as opened:
                    if opened.width * opened.height > MAX_PIXELS:
                        raise ValueError('Image exceeds the decoded pixel limit; crop/render a smaller input.')
                    extra['frame'] = 0  # Animated images are explicitly inspected one frame at a time.
                    image = ImageOps.exif_transpose(opened).convert('RGBA')
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError('Unsupported or corrupt image/PDF: ' + str(exc)) from exc
    source_size = list(image.size)  # Pixel coordinates after EXIF normalization / PDF rasterization.
    raw_crop = options.get('crop')
    crop = [0, 0, image.width, image.height] if raw_crop is None else raw_crop
    if (not isinstance(crop, (list, tuple)) or len(crop) != 4
            or any(not isinstance(v, int) or isinstance(v, bool) for v in crop)
            or not (0 <= crop[0] < crop[2] <= image.width and 0 <= crop[1] < crop[3] <= image.height)):
        raise ValueError(f'crop must be [left, top, right, bottom] integer pixels within {source_size}.')
    image = image.crop(tuple(crop)).convert('RGBA')
    image.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
    background = Image.new('RGBA', image.size, 'white')
    background.alpha_composite(image)
    image = background.convert('RGB')
    output = io.BytesIO()
    image.save(output, 'PNG')
    encoded = output.getvalue()
    mime = 'image/png'
    if len(encoded) > MAX_IMAGE_BYTES:
        for quality, subsampling in ((90, 0), (80, 1), (68, 2)):
            output = io.BytesIO()
            image.save(output, 'JPEG', quality=quality, subsampling=subsampling, optimize=True)
            encoded, mime = output.getvalue(), 'image/jpeg'
            if len(encoded) <= MAX_IMAGE_BYTES:
                break
    if len(encoded) > MAX_IMAGE_BYTES:
        raise ValueError('Rendered image exceeds 3 MB; request a smaller crop or max_side.')
    metadata = {'source': source, 'source_size': source_size, 'crop': list(crop),
                'sent_size': list(image.size), 'source_sha256': hashlib.sha256(raw).hexdigest(),
                'mime_type': mime, **extra}
    return {'metadata': metadata, 'image_url': {
        'url': 'data:' + mime + ';base64,' + base64.b64encode(encoded).decode('ascii'),
        'detail': detail}}


def pending(session) -> list[dict]:
    return list(getattr(session, '_pending_visual_inputs', []))


def enqueue(session, prepared: dict) -> dict:
    queue = pending(session)
    meta = prepared['metadata']
    if any(item['metadata'] == meta for item in queue):
        return {**meta, 'queued': True, 'already_queued': True}
    if len(queue) >= MAX_IMAGES or sum(len(x['image_url']['url']) for x in queue) + len(
            prepared['image_url']['url']) > MAX_QUEUE_BYTES:
        raise ValueError('Visual input queue full; inspect the queued images before requesting more.')
    seen_crops = getattr(session, '_seen_visual_crops', None)
    if not isinstance(seen_crops, dict):
        seen_crops = {}
        session._seen_visual_crops = seen_crops
    page_key = (meta.get('source_sha256'), meta.get('page', 1))
    history = seen_crops.get(page_key, [])
    crop = meta.get('crop')
    source_size = meta.get('source_size') or [0, 0]
    full_box = [0, 0, source_size[0], source_size[1]]
    env_cap = os.getenv('MAX_CROPS_PER_PAGE')
    crop_cap = int(env_cap) if env_cap is not None and env_cap.strip() != '' else MAX_CROPS_PER_PAGE
    if crop_cap > 0 and crop != full_box and len(history) >= crop_cap:
        raise ValueError(
            f'Visual inspection limit ({crop_cap}) reached for this source/page; '
            'use recorded observations in state_patch instead of re-cropping.'
        )
    seen_res = getattr(session, '_seen_visual_crop_res', None)
    if not isinstance(seen_res, dict):
        seen_res = {}
        session._seen_visual_crop_res = seen_res
    res_history = seen_res.get(page_key, [])
    sent_max = max(meta.get('sent_size') or [0, 0])
    if isinstance(crop, list) and len(crop) == 4 and crop != full_box:
        for idx_prev, prev in enumerate(history):
            if _crop_iou(crop, prev) > MAX_CROP_IOU:
                prev_res = res_history[idx_prev] if idx_prev < len(res_history) else sent_max
                if sent_max <= int(prev_res * 1.25):
                    raise ValueError(
                        'Requested crop overlaps >85% with a previously inspected region on this page; '
                        'select a distinct region or request a higher max_side resolution.'
                    )
    queue.append(prepared)
    session._pending_visual_inputs = queue
    if isinstance(crop, list) and len(crop) == 4 and crop != full_box:
        seen_crops[page_key] = history + [list(crop)]
        seen_res[page_key] = res_history + [sent_max]
    return {**meta, 'queued': True}


def is_visual(raw: bytes) -> bool:
    return (raw.startswith((b'\x89PNG\r\n\x1a\n', b'\xff\xd8\xff', b'GIF87a', b'GIF89a',
                            b'BM', b'II*\x00', b'MM\x00*'))
            or raw.lstrip().startswith(b'%PDF-')
            or (raw.startswith(b'RIFF') and raw[8:12] == b'WEBP'))


async def queue_bytes(session, raw: bytes, source: str, options: dict) -> dict:
    if len(pending(session)) >= MAX_IMAGES:
        raise ValueError('At most four images may be queued per model call.')
    prepared = await asyncio.to_thread(prepare, raw, source, options)
    return enqueue(session, prepared)


async def queue_file(session, path: str, options: dict) -> dict:
    if len(pending(session)) >= MAX_IMAGES:
        raise ValueError('At most four images may be queued per model call.')
    raw = await session.read_file(path)  # Always the task protocol, never the serve/host filesystem.
    return await queue_bytes(session, raw, path, options)


async def queue_mcp(session, result: dict, source: str) -> list[dict]:
    original = pending(session)
    original_seen = {k: list(v) for k, v in (getattr(session, '_seen_visual_crops', {}) or {}).items()}
    visuals = []
    if result.get('isError'):
        return visuals
    try:
        for index, item in enumerate(result.get('content') or []):
            if not isinstance(item, dict):
                continue
            payload = item if item.get('type') == 'image' else item.get('resource')
            if not isinstance(payload, dict):
                continue
            encoded = payload.get('data', payload.get('blob'))
            mime = str(payload.get('mimeType') or '')
            if not isinstance(encoded, str) or not mime.startswith('image/'):
                continue
            if len(encoded) > (MAX_INPUT_BYTES * 4 // 3 + 4):
                raise ValueError('MCP image exceeds the input byte budget.')
            raw = base64.b64decode(encoded, validate=True)
            visuals.append(await queue_bytes(session, raw, f'{source}:image{index + 1}', {}))
    except Exception:
        session._pending_visual_inputs = original
        session._seen_visual_crops = original_seen
        raise
    return visuals


def acknowledge(session, delivered: list[dict]) -> None:
    queue = pending(session)
    session._pending_visual_inputs = [item for item in queue if not any(item is sent for sent in delivered)]
