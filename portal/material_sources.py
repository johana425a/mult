"""Selected document windows, shared local extraction, and classroom snapshots."""
from __future__ import annotations

import json
import asyncio
import os
import re
from pathlib import Path

SUPPORTED_SUFFIXES = {'.pdf', '.docx', '.pptx', '.md', '.txt', '.xlsx', '.png', '.jpg', '.jpeg', '.webp', '.gif', '.bmp'}
try:
    MAX_DOCUMENT_BYTES = max(1024 * 1024, int(os.environ.get('EDUAGENT_DOCUMENT_MAX_BYTES', 2 * 1024 * 1024 * 1024)))
except ValueError:
    MAX_DOCUMENT_BYTES = 2 * 1024 * 1024 * 1024
READ_OPTIONS = {'max_chars': 24000, 'max_units': 40}


def decode(value, default=None):
    return json.loads(value) if isinstance(value, str) and value else (value or default)


def same_window(saved, current):
    """Reference identity includes derived text and separately versioned images."""
    previous = decode(saved, {})
    def identity(value):
        return {'text': value.get('text'), 'next_cursor': value.get('next_cursor'),
                'visual_pending': value.get('visual_pending'), 'vision_pending': value.get('vision_pending'),
                'units': [{'text': unit.get('text'), 'locator': unit.get('locator'),
                           'assets': [{'id': asset.get('id'), 'locator': asset.get('locator')}
                                      for asset in unit.get('assets') or []]}
                          for unit in value.get('units') or []]}
    return identity(previous) == identity(current)


def check_result(result):
    if not isinstance(result, dict) or not result.get('ok') or result.get('status') == 'error':
        error = result.get('error') if isinstance(result, dict) else None
        message = error.get('message') if isinstance(error, dict) else error
        raise ValueError(message or 'Material reading failed. Check the format and workspace access.')
    return result


async def workspace_request(workspace_id, action, **payload):
    from integration.workspace_documents import document_request
    return check_result(await document_request(workspace_id, action, **payload))


async def managed_request(root, path, action='read', **payload):
    from integration.workspace_documents import read_managed_document
    return check_result(await read_managed_document(Path(root), path, action=action, **payload))


async def read_source(source, uploads, *, cursor=None, verify=True):
    kwargs = {**READ_OPTIONS, 'cursor': cursor, 'max_units': int(source.get('source_max_units') or READ_OPTIONS['max_units'])}
    if verify and source.get('document_sha256'):
        kwargs['document_sha256'] = source['document_sha256']
    if source.get('source_kind') == 'workspace':
        return await workspace_request(source['workspace_id'], 'read', path=source['relative_path'], **kwargs)
    path = Path(source['path'])
    root = Path(uploads).resolve()
    owned = path.name == source['id'] + path.suffix.lower()
    ranged = source.get('source_kind') == 'upload_range' and re.fullmatch(r'material_[a-f0-9]{32}', path.stem)
    if path.is_symlink() or path.resolve().parent != root or not (owned or ranged):
        raise ValueError('This material is not an application-managed imported copy.')
    saved = decode(source.get('source_snapshot'), {})
    if path.suffix.lower() == '.pdf' and (saved.get('long_pdf') or path.stat().st_size > 200 * 1024 * 1024):
        from portal import long_pdf
        if saved.get('prepared_pdf_part') and cursor == source.get('source_cursor'):
            return await asyncio.to_thread(long_pdf.part_snapshot, source, root, saved['prepared_pdf_part']['id'])
        return await asyncio.to_thread(long_pdf.read_window, source, root, cursor=cursor,
                                       max_units=kwargs['max_units'], max_chars=kwargs['max_chars'])
    return await managed_request(root, path.name, **kwargs)


def window_fields(result, cursor=None):
    document = result.get('document') or {}
    if not document.get('sha256'):
        raise ValueError('The reader did not return a material version. Try again.')
    return {'text': result.get('text') or '', 'char_count': len(result.get('text') or ''),
            'page_count': document.get('unit_count'), 'preview_truncated': int(bool(result.get('truncated'))),
            'document_sha256': document['sha256'], 'source_cursor': cursor,
            'source_snapshot': json.dumps(result, ensure_ascii=False)}


_SCOPE_WORDS = {
    # locator field: (Chinese, English)
    'page': ('第 {} 页', 'page {}'), 'slide': ('第 {} 张幻灯片', 'slide {}'),
    'paragraph': ('第 {} 段', 'paragraph {}'), 'table': ('第 {} 个表格', 'table {}'),
    'line_start': ('第 {} 行', 'line {}'),
}


def scope_words(locators, chinese):
    """The selected places in words: "第 1–3, 7 页". Neighbours are joined."""
    spans, sheets = {}, []
    for locator in locators:
        field = next((name for name in _SCOPE_WORDS if isinstance((locator or {}).get(name), int)), None)
        if field:
            end = locator.get('line_end') if field == 'line_start' else None
            spans.setdefault(field, []).append((locator[field], max(locator[field], end or 0)))
        elif (locator or {}).get('sheet') and str(locator['sheet']) not in sheets:
            sheets.append(str(locator['sheet']))
    words = []
    for field, found in spans.items():
        joined = []
        for start, end in sorted(found):
            if joined and start <= joined[-1][1] + 1:
                joined[-1][1] = max(joined[-1][1], end)
            else:
                joined.append([start, end])
        numbers = ', '.join(str(a) if a == b else f'{a}–{b}' for a, b in joined)
        words.append(_SCOPE_WORDS[field][0 if chinese else 1].format(numbers))
    if sheets:
        words.append(('工作表 ' if chinese else 'sheet ') + ', '.join(sheets))
    return ('，' if chinese else ', ').join(words)


def reader_copy(source):
    """File name and text of the copy that the learner opens in the reader.

    The learner reads this file, so it holds the selected text under the name of
    the material. Only a part of a document needs a line that says so; the exact
    version and positions stay in the portal's own record.
    """
    snapshot = decode(source.get('source_snapshot'), {})
    title = re.sub(r'[\\/:*?"<>|\s\x00-\x1f]+', ' ', str(source.get('title') or '')).strip(' .')
    name = (title or Path(str(source.get('filename') or '')).stem or 'material')[:80].rstrip(' .')
    if re.fullmatch(r'con|prn|aux|nul|(?:com|lpt)\d', name, re.IGNORECASE):
        name += '_'  # Windows keeps these names for devices.
    name += '.md'
    text = source.get('text') or ''
    partial = snapshot.get('truncated') or source.get('source_cursor') or snapshot.get('prepared_pdf_part')
    if not partial:
        return name, text
    chinese = bool(re.search(r'[\u4e00-\u9fff]', name + text[:4000]))
    scope = scope_words([unit.get('locator') for unit in snapshot.get('units') or []], chinese)
    note = (f"节选自《{source['filename']}》{scope}，不是整份文件。" if chinese
            else f"Excerpt from {source['filename']}{', ' + scope if scope else ''}. This is not the whole document.")
    return name, f'> {note}\n\n{text}'


# How a document is read, said to a model that has yet to look at its pictures.
# A lesson is written from the pictures, so its learner needs none of this.
_READING_REMARKS = ('Original images are retained for every read', 'Image content is pending.',
                    'OCR text may contain recognition errors.', 'Native Word formulas were converted',
                    'PPTX returns text, tables', 'Worksheet reading returns cell values')
UNREAD_SCAN = 'OCR text may contain recognition errors. Check the corresponding physical page image.'


def _picture_role(unit, asset):
    """Whether a picture is a whole page or a figure of its own; a page of text alone is only for reading."""
    identifier = str(asset.get('id') or '')
    if identifier.startswith('pdf-page:'):
        return {'role': 'page', **({'has_figure': False} if unit.get('visual_review_required') is False else {})}
    # A photo or scan of a page comes as a picture file with its text recognised.
    page = identifier.startswith('image:') and len((unit.get('text') or '').strip()) >= 120
    return {'role': 'page' if page else 'figure'}


def _lesson_picture(data):
    """A scanned page as PNG is so large that a few of them fill a lesson. Others stay as they are."""
    from integration.lesson_figures import LARGE_PICTURE, data_url, open_picture
    return data if len(data) < LARGE_PICTURE * 4 / 3 else data_url(open_picture(data))


async def classroom_snapshot(source, uploads):
    """Verify the selected version and freeze bounded text plus rendered pictures."""
    verified = await read_source(source, uploads, cursor=source.get('source_cursor'))
    result = decode(source.get('source_snapshot')) or verified
    if result.get('document', {}).get('sha256') != verified.get('document', {}).get('sha256'):
        raise ValueError('The material version changed. Select the reading scope again.')
    images, image_sources, locators = [], [], []
    warnings = [note for note in result.get('warnings') or [] if not str(note).startswith(_READING_REMARKS)]
    image_bytes = 0
    assets = []
    for unit in result.get('units') or []:
        locators.append(unit.get('locator') or {})
        assets.extend({**asset, 'locator': asset.get('locator') or unit.get('locator') or {}, **_picture_role(unit, asset)}
                      for asset in unit.get('assets') or [])
    unique = list({asset['id']: asset for asset in assets if asset.get('id')}.values())
    if len(unique) > 20:
        raise ValueError('This scope contains more than 20 images. Use the whole-PDF planner to select an automatically bounded part; no images were omitted.')
    if not (result.get('text') or '').strip() and not unique:
        raise ValueError('This selected scope has neither extracted text nor retained source images. Select a readable scope or check the source format.')
    for asset in unique:
        payload = {'path': source.get('relative_path') or Path(source['path']).name,
                   'asset_id': asset['id'], 'document_sha256': result['document']['sha256']}
        if result.get('long_pdf'):
            from portal import long_pdf
            picture = await asyncio.to_thread(long_pdf.read_asset, source, uploads,
                                              asset['id'], result['document']['sha256'])
        elif source.get('source_kind') == 'workspace':
            picture = await workspace_request(source['workspace_id'], 'asset', **payload)
        else:
            picture = await managed_request(uploads, payload.pop('path'), action='asset', **payload)
        data = (picture.get('asset') or {}).get('base64')
        if not isinstance(data, str) or not data:
            raise ValueError('Material images could not be read. The classroom was not submitted.')
        data = await asyncio.to_thread(_lesson_picture, 'data:image/png;base64,' + data)
        image_bytes += len(data)
        if image_bytes > 12 * 1024 * 1024:
            raise ValueError('Images in this scope are large. Reduce the reading scope before generating the classroom.')
        images.append(data)
        image_sources.append({'image_index': len(images), 'asset_id': asset['id'], 'role': asset['role'],
                              **({'has_figure': False} if asset.get('has_figure') is False else {}),
                              'locator': asset['locator'], 'document_sha256': result['document']['sha256'],
                              'source_document_name': str(source.get('filename') or '')[:160]})
    return {'text': result.get('text') or '', 'images': images, 'image_sources': image_sources, 'locators': locators,
            'document': result['document'], 'source_kind': source.get('source_kind') or 'upload',
            'workspace_id': source.get('workspace_id'), 'relative_path': source.get('relative_path'),
            'cursor': source.get('source_cursor'), 'partial': bool(result.get('truncated')),
            'warning': '; '.join(str(item) for item in warnings), 'status': result.get('status'),
            'recognised_text': any(unit.get('ocr_applied') for unit in result.get('units') or []),
            'requires_image_reading': bool(result.get('requires_image_reading') or result.get('visual_pending')),
            'visual_pending': bool(result.get('visual_pending')), 'vision_pending': result.get('vision_pending') or [],
            'image_reading': result.get('image_reading'), 'next_tool': result.get('next_tool'),
            'coverage': result.get('coverage') or {}}
