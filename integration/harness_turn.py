"""Native teaching is a tool provider; Harness owns the conversation loop.

The registry is request scoped, authenticated and bound to the original user's
ContextVars. Historical messages are read-only context, never replayed actions.
"""
from __future__ import annotations
import asyncio
import contextvars
import hashlib
import json
import os
import re
import time
import uuid
from pathlib import Path
from fastapi import Request, HTTPException

_contexts = {}
_record_locks = {}
_health = (0.0, False)


def _unstreamed_suffix(final, streamed):
    """Return the tail that the final task result has but the UI stream missed.

    A completion can be observed in the same poll that settles the task, so the
    final assistant text is present in ``task.result`` but its last streamed
    delta was never delivered to ``on_event``. Emitting only the missing suffix
    preserves the already-rendered text and avoids duplicating the response.
    """
    if not final or not streamed or len(final) <= len(streamed):
        return ''
    return final[len(streamed):] if final.startswith(streamed) else ''


_READ_LIKE_TOOLS = frozenset({
    'read', 'grep', 'glob', 'workspace_read', 'workspace_search',
    'workspace_list', 'workspace_document_read', 'workspace_document_prepare',
})

_COMPACTION_MARKERS = (
    'Primary Request and Intent',
    'Key Technical Concepts',
    'Files and Code',
    'Errors and Fixes',
    'Pending Jobs',
    'Current Work',
    'Next Step',
    'Critical Context',
)


def _is_compaction_summary(text):
    """True for the Harness context-compaction checkpoint, never user content.

    Compaction summaries are internal working state. Streaming one as an
    assistant reply exposes the agent's own notes and overwrites the teaching
    turn, so the adapter filters them before they reach the transcript.
    """
    value = str(text or '')
    if 'Primary Request and Intent' not in value[:800]:
        return False
    return sum(marker in value for marker in _COMPACTION_MARKERS) >= 4


def _strip_compaction_prefix(text, summary):
    """Remove an echoed compaction summary from the front of visible text.

    Harness injects the summary as a user message. The model sometimes echoes
    it verbatim and then continues teaching. Return None while the stream is
    still only the summary prefix, otherwise return the remainder.
    """
    value = str(text or '')
    source = str(summary or '')
    if not source:
        return value
    left, right = value.lstrip(), source.lstrip()
    if right.startswith(left):
        return None
    if left.startswith(right):
        return left[len(right):].lstrip('\n')
    return value


_PLANNING_FULL_LINE = re.compile(
    r'^(?:due_reviews\b|Next:\s*m|Ask a discriminating card\b|Good item:|'
    r'Mastery\b.*\bneed\b|One more\b)',
    re.IGNORECASE,
)
_PLANNING_ASK = re.compile(r'^Ask:\s*[「"\']', re.IGNORECASE)
_PLANNING_POSE = re.compile(r'^Pose\.\s*', re.IGNORECASE)


def _sanitize_planning_line(line):
    """Return (clean_line, hit) for one learner-visible line.

    ``Pose.`` is a one-word label before real teaching, so only the label is
    stripped. The other markers introduce planning notes and their remainder
    is not learner-facing, so the whole line is removed.
    """
    body = line[:-1] if line.endswith('\n') else line
    newline = '\n' if line.endswith('\n') else ''
    stripped = body.lstrip()
    if not stripped:
        return line, False
    if _PLANNING_POSE.match(stripped):
        rest = _PLANNING_POSE.sub('', stripped, count=1).strip()
        return ((rest + newline) if rest else ''), True
    if _PLANNING_ASK.match(stripped) and re.search(r'\bCorrect\b', stripped, re.IGNORECASE):
        return '', True
    if _PLANNING_FULL_LINE.match(stripped):
        return '', True
    return line, False


def _sanitize_planning_text(text):
    out = []
    hit = False
    for line in str(text or '').splitlines(keepends=True):
        clean, removed = _sanitize_planning_line(line)
        hit = hit or removed
        out.append(clean)
    return ''.join(out), hit


def _planning_lead_in(language):
    if str(language or '').lower().startswith('zh'):
        return '先复习这一项。'
    return "Let's review this one."


def _planning_continue(language):
    if str(language or '').lower().startswith('zh'):
        return '我们继续。'
    return "Let's continue."


def _needs_visible_finish(entry):
    """True when a read-only tool ended the turn without visible text.

    The model occasionally emits a short lead-in, reads a source, then stops
    with a reasoning-only assistant message. The task result still contains the
    lead-in, so the empty-final fallback cannot see it. Detect that exact shape
    and let the caller ask for one visible continuation.
    """
    if not entry.get('tool_result_pending'):
        return False
    if entry.get('last_tool_name') not in _READ_LIKE_TOOLS:
        return False
    return (not entry.get('assistant_after_tool')) or bool(entry.get('last_assistant_empty'))


def _structured_card_posted(entry):
    """True when a mastery turn produced a structured card instead of prose.

    Both card kinds are the whole visible artefact of their turn. The free text
    the model streamed around the call is protocol scaffolding — planning,
    answer keys, the question written out a second time — and never
    learner-facing copy, so it is discarded rather than published. Keying this
    on the card payloads instead of one tool name is what lets a new card kind
    be suppressed by posting it, without editing the flush and final paths
    again.
    """
    return bool(entry.get('mastery_quiz_posted') or entry.get('mastery_explain_posted'))


def _continuation_prompt(language):
    if str(language or '').lower().startswith('zh'):
        return ('你刚才已经读取了资料，但还没有把答案写出来。请现在直接、完整地回答'
                '学习者的问题；不要再只输出推理或开场白。')
    return ('You have already read the source but have not written the answer. '
            'Now answer the learner’s question fully; do not output only reasoning '
            'or a preamble.')


def _incomplete_finish_note(language):
    if str(language or '').lower().startswith('zh'):
        return '（本轮模型读取了资料，但回答生成中断。请再发一次问题，我会直接讲解。）'
    return ('(The model read the source, but answer generation was interrupted. '
            'Please ask again and I will answer directly.)')


def _empty_final_prompt(language):
    if str(language or '').lower().startswith('zh'):
        return ('你刚才没有输出任何可见回答。请现在直接回答学习者上一条消息；'
                '如果那是对题目的作答，先调用合适的评分工具，再继续教学。')
    return ('You produced no visible answer. Now answer the learner’s previous message '
            'directly; if it answers a question, grade it first and then continue teaching.')


def _empty_final_note(language):
    if str(language or '').lower().startswith('zh'):
        return '（本轮没有生成可见回答，回答生成中断。请再发一次，我会直接回答。）'
    return ('(No visible answer was generated this turn. Please send again and I will '
            'answer directly.)')


def _mastery_grade_fallback(payload, language):
    """A short visible reply when the model ends a graded turn with no text.

    The mastery card already shows the verdict and explanation, so this only
    has to say what happened and where the learner goes next. Returning None
    when there is no grade payload keeps non-mastery turns unchanged.
    """
    if not isinstance(payload, dict):
        return None
    result = payload.get('result') if isinstance(payload.get('result'), dict) else {}
    next_item = payload.get('next') if isinstance(payload.get('next'), dict) else {}
    correct = bool(result.get('is_correct'))
    mastered = bool(payload.get('mastered'))
    next_name = str(next_item.get('knowledge_point_name') or '').strip()
    if str(language or '').lower().startswith('zh'):
        if correct and mastered:
            text = '这道题答对了，当前目标已通过。'
        elif correct:
            text = '这道题答对了，继续巩固这个目标。'
        else:
            text = '这道题还没答对，答题卡上已显示正确答案和解析。'
        text += f' 接下来继续「{next_name}」。' if next_name else ' 继续按当前的复习计划推进。'
        return text
    if correct and mastered:
        text = 'Correct — this objective is now complete.'
    elif correct:
        text = 'Correct — keep consolidating this objective.'
    else:
        text = 'Not correct yet; the card shows the correct answer and explanation.'
    text += f' Next: {next_name}.' if next_name else ' Continue with the current review plan.'
    return text



def _source_snapshot(context, owner):
    """Freeze authoritative source versions, not the current viewport or prompt."""
    from integration.execution_workspace_binding import owner_workspace_binding
    workspace_id = context.runtime.workspace.workspace_id
    grant = owner_workspace_binding(owner, workspace_id)
    metadata = context.metadata
    digest = lambda value: hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
        separators=(',', ':')).encode('utf-8')).hexdigest()
    rows = [{'owner':owner, 'scope':workspace_id, 'source_id':'workspace-grant', 'version':digest(grant)}]
    for name in ('source_index', 'mastery_topic_source_index'):
        for source_id, content in sorted((metadata.get(name) or {}).items()):
            rows.append({'owner':owner, 'scope':workspace_id, 'source_id':name+':'+source_id,
                'version':digest(content), 'sha256':digest(content)})
    material_ids = {metadata.get('reading_material_id')} - {None, ''}
    for name in ('reading_references', 'source_references'):
        for reference in metadata.get(name) or []:
            if isinstance(reference, dict) and reference.get('material_id'):
                material_ids.add(reference['material_id'])
    if material_ids:
        from deeptutor.reading.store import ReadingStore
        store = ReadingStore()
        for material_id in sorted(material_ids):
            manifest = store.manifest(material_id)
            requested = metadata.get('reading_material_revision') if material_id == metadata.get('reading_material_id') else None
            if requested and requested != manifest.revision:
                from deeptutor.reading.source_revision import ReadingRevisionConflict
                raise ReadingRevisionConflict(getattr(context, 'language', 'en'))
            rows.append({'owner':owner, 'scope':workspace_id, 'source_id':'reading:'+material_id,
                'version':manifest.revision, 'sha256':manifest.source_hash})
    return rows


async def _release_context_when_settled(ref, entry):
    from integration.harness_execution import ExecutionClient
    from urllib.parse import urlencode
    task = entry.get('harness_task')
    if not task:
        _contexts.pop(ref, None)
        return
    while _contexts.get(ref) is entry:
        await asyncio.sleep(20)
        try:
            value = await ExecutionClient().request('GET', '/' + task['id'] + '?' + urlencode({'owner': entry['owner']}))
            if value['task']['status'] in {'completed', 'failed', 'cancelled', 'interrupted'}:
                _contexts.pop(ref, None)
                return
        except Exception:
            continue


def enabled():
    return os.environ.get('DEEPSTEAM_HARNESS_CORE') == '1'


def execution_available(kind='shell'):
    global _health
    if not enabled() or kind not in {'shell', 'python', 'node'}:
        return False
    if time.monotonic() - _health[0] > 3:
        import urllib.request
        try:
            url = os.environ.get('DEEPSTEAM_HARNESS_ORIGIN', 'http://127.0.0.1:3796') + '/health'
            with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(url, timeout=1) as response:
                okay = bool(json.load(response).get('healthy'))
        except Exception:
            okay = False
        _health = (time.monotonic(), okay)
    return _health[1]


def validate_file(path):
    """Validate bytes before native presentation; no empty-directory success."""
    path = Path(path)
    if os.name == 'nt' and path.is_absolute() and not str(path).startswith('\\\\?\\'):
        path = Path('\\\\?\\' + str(path))
    if not path.is_file() or not path.stat().st_size:
        raise ValueError('Output file is missing or empty: ' + path.name)
    ext = path.suffix.lower()
    if ext == '.json':
        json.loads(path.read_text(encoding='utf-8-sig'))
    elif ext in {'.md', '.txt', '.csv'}:
        path.read_text(encoding='utf-8-sig')
    elif ext == '.docx':
        from docx import Document
        Document(path)
    elif ext == '.pdf':
        from pypdf import PdfReader
        if not PdfReader(path).pages:
            raise ValueError('PDF has no pages')
    elif ext == '.xlsx':
        from openpyxl import load_workbook
        book = load_workbook(path, read_only=True); book.close()
    elif ext == '.pptx':
        from pptx import Presentation
        Presentation(path)
    with path.open('rb') as file:
        digest = hashlib.file_digest(file, 'sha256').hexdigest()
    return {'filename': path.name, 'format': ext.lstrip('.'), 'size_bytes': path.stat().st_size, 'sha256': digest, 'verified': True}


def install_routes(app, authenticate):
    from fastapi import Request, HTTPException

    @app.post('/api/contest/internal/harness-surface-binding')
    async def surface_binding(request: Request):
        authenticate(request)
        body = await request.json()
        from integration.execution_workspace_binding import native_execution_owner
        from deeptutor.multi_user.models import LOCAL_ADMIN_ID
        from deeptutor.services.auth import AUTH_ENABLED
        from deeptutor.multi_user.paths import user_context
        from deeptutor.services.workspace import get_content_workspace_service
        from deeptutor.services.model_selection.runtime import resolve_model_selection
        surface = body.get('surface')
        if surface not in {'openmaic-workbench', 'openmaic-classroom'}:
            raise HTTPException(422, {'code': 'surface_invalid', 'message': 'Unknown interaction surface.'})
        if AUTH_ENABLED:
            raise HTTPException(403, {'code':'classroom_owner_binding_required',
                'message':'This classroom bridge requires an authenticated account binding in multi-user mode.'})
        user = native_execution_owner(LOCAL_ADMIN_ID)
        with user_context(user):
            try:
                _, concrete, snapshot = resolve_model_selection()
            except Exception as exc:
                from deeptutor.services.llm.request_compat import logged_error_text
                raise HTTPException(409, {'code':'model_selection_unavailable', 'phase':'model_binding',
                    'message':logged_error_text(exc)[:1200], 'trace_id':uuid.uuid4().hex, 'retryable':False}) from None
            try:
                runtime = get_content_workspace_service().create_runtime_context(capability=surface,
                    session_id=str(body.get('conversation_id') or 'classroom'),
                    turn_id=str(body.get('turn_id') or uuid.uuid4().hex))
            except OSError as exc:
                raise HTTPException(500, {'code':'workspace_output_unavailable','phase':'workspace_binding',
                    'message':str(exc)[:1200],'trace_id':uuid.uuid4().hex,'retryable':False}) from None
            return {'owner': user.id, 'native_workspace_id': runtime.workspace_id,
                'output_dir': str(runtime.output_dir), 'llm_selection': concrete,
                'resolved_model': snapshot}

    @app.post('/api/contest/internal/surface-tools/invoke')
    async def invoke(request: Request):
        authenticate(request)
        body = await request.json()
        if body.get('surface') == 'learning-records':
            return await _learning_record(body)
        entry = _contexts.get(body.get('context_ref'))
        if not entry or body.get('owner') != entry['owner'] or body.get('surface') != entry['surface']:
            raise HTTPException(409, {'code': 'surface_context_expired', 'message': 'The teaching context is no longer active. Continue in the original conversation to reconnect it.'})
        name = body.get('name')
        args = body.get('arguments')
        if name not in entry['names'] or not isinstance(args, dict) or any(k.startswith('_') for k in args):
            raise HTTPException(422, {'code': 'surface_tool_invalid', 'message': 'Use a registered tool and its public arguments.'})
        call_id = body.get('call_id') or uuid.uuid4().hex
        # Repeated HTTP delivery observes the same operation, never writes twice.
        if call_id not in entry['calls']:
            entry['calls'][call_id] = entry['vars'].run(asyncio.create_task, _invoke(entry, name, args, call_id))
        try:
            return await asyncio.shield(entry['calls'][call_id])
        except Exception as exc:
            from deeptutor.services.llm.request_compat import logged_error_text
            raise HTTPException(500, {'code': 'surface_tool_failed', 'phase': 'teaching_tool',
                'message': logged_error_text(exc)[:1600], 'trace_id': call_id, 'retryable': False}) from None


async def _learning_record(body):
    args = body.get('arguments') or {}
    key = (body.get('owner'), args.get('workspace_id'))
    lock = _record_locks.setdefault(key, asyncio.Lock())
    async with lock:
        return await _save_learning_record(body)


def _record_operation(body):
    args = body.get('arguments') or {}
    operation = body.get('operation')
    if operation is not None:
        if not isinstance(operation, dict) or not all(isinstance(operation.get(key), str) and operation[key]
                for key in ('task_id', 'agent_id', 'call_id')) or operation['call_id'] != body.get('call_id'):
            raise HTTPException(422, {'code':'record_operation_invalid'})
        identity = ['harness-v1', body['owner'], args['workspace_id'], operation['task_id'], operation['agent_id'], operation['call_id']]
    else:
        # Compatibility requests are conversation-scoped. Old bare harness_calls
        # remain audit metadata and are never treated as global write receipts.
        if not args.get('conversation_id') or not body.get('call_id'):
            raise HTTPException(422, {'code':'record_operation_required'})
        identity = ['legacy-v2', body['owner'], args['workspace_id'], args['conversation_id'], args.get('source'), body['call_id']]
    encode = lambda value: json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
    return {'operation_id':hashlib.sha256(encode(identity)).hexdigest(),
        'fingerprint':hashlib.sha256(encode(args)).hexdigest(), **(operation or {})}


async def _save_learning_record(body):
    from integration.execution_workspace_binding import owner_workspace_binding, native_execution_owner
    from deeptutor.multi_user.paths import user_context
    from deeptutor.services.notebook import get_notebook_manager
    from deeptutor.services.workspace.context import workspace_context
    args = body.get('arguments') or {}
    owner_workspace_binding(body['owner'], args.get('workspace_id'))
    user = native_execution_owner(body['owner'])
    # Service-to-service requests do not inherit the original renderer header.
    # Resolve both stores under the admitted workspace, after binding its owner.
    with user_context(user), workspace_context(args['workspace_id']):
        manager = get_notebook_manager()
        notebook = manager.get_or_create_notebook('Learning records · ' + args['workspace_id'],
            description='Conversation archives and learning summaries. These records do not assert mastery.')
        records = manager.get_records(notebook['id'])
        if args.get('action') == 'list':
            return {'notebook_id': notebook['id'], 'records': records}
        operation = _record_operation(body)
        for record in records:
            for previous in (record.get('metadata') or {}).get('harness_operations', []):
                if previous.get('operation_id') == operation['operation_id']:
                    if previous.get('fingerprint') != operation['fingerprint']:
                        raise HTTPException(409, {'code':'record_operation_conflict', 'message':'This operation already saved different content.'})
                    return {'notebook_id': notebook['id'], 'record': record, 'reused': True}
        content = str(args.get('content') or '')
        archive_snapshot = None
        if args.get('action') == 'archive_chat':
            if str(args.get('conversation_id') or '').startswith('unified_'):
                from deeptutor.services.session import get_session_store
                history = await get_session_store().get_messages(args['conversation_id'])
            else:
                history = json.loads(args.get('history') or '[]')
            if not isinstance(history, list) or not history:
                raise HTTPException(409, {'code':'chat_history_unavailable',
                    'message':'No original messages were found in this conversation workspace. No archive was saved.'})
            # Preserve the returned message objects alongside the readable text
            # projection, including their parts/attachments/tool fields. This is
            # a snapshot of the message service response, not all UI/runtime events.
            from deeptutor.services.workspace import get_content_workspace_service
            from scripts.repair_bundle import atomic
            from scripts.transactional_upgrade import longpath
            archive_data = json.dumps({'schema':1,'conversation_id':args.get('conversation_id'),
                'scope':'message_service_response' if str(args.get('conversation_id') or '').startswith('unified_') else 'supplied_classroom_messages',
                'messages':history},ensure_ascii=False,separators=(',',':')).encode('utf-8')
            archive_hash = hashlib.sha256(archive_data).hexdigest()
            relative = Path('outputs/chat-archives')/(archive_hash+'.json')
            binding = get_content_workspace_service().binding_by_id(args['workspace_id'])
            target = longpath(binding.root/relative)
            if not target.exists():
                atomic(target,archive_data)
            if hashlib.sha256(target.read_bytes()).hexdigest()!=archive_hash:
                raise ValueError('CHAT_ARCHIVE_SNAPSHOT_CHANGED')
            archive_snapshot = {'path':relative.as_posix(),'sha256':archive_hash,'bytes':len(archive_data),
                'display_kind':'text_projection','scope':'message_objects_only','message_count':len(history)}
            chunks = []
            for row in history:
                if row.get('role') not in {'user', 'assistant'}:
                    continue
                value = row.get('content', row.get('parts', ''))
                if isinstance(value, list):
                    value = '\n'.join(p.get('text', '') for p in value if p.get('type') == 'text')
                chunks.append('## ' + row['role'] + '\n\n' + str(value))
            content = '\n\n'.join(chunks)
            if not content.strip():
                content = 'Conversation message snapshot: ' + str(len(history)) + ' messages. See the linked JSON snapshot for non-text content.'
        if not content.strip():
            raise HTTPException(422, {'code':'record_empty','message':'No content was supplied for this record.'})
        if args.get('action') == 'append':
            record = next((r for r in records if r['id'] == args.get('record_id')), None)
            if not record:
                raise HTTPException(404, {'code':'record_missing','message':'The original record was not found.'})
            if (record.get('metadata') or {}).get('record_kind') == 'chat_archive':
                raise HTTPException(422, {'code':'archive_is_source_snapshot','message':'Conversation archives contain actual messages only. Save an added summary as a separate learning_summary record.'})
            metadata = {**(record.get('metadata') or {})}
            metadata['harness_calls'] = [*metadata.get('harness_calls', []), body['call_id']]
            metadata['harness_operations'] = [*metadata.get('harness_operations', []), operation]
            manager.update_record(notebook['id'],record['id'],output=record.get('output','')+'\n\n'+content,metadata=metadata)
            return {'notebook_id':notebook['id'],'record_id':record['id'],'updated':True}
        if args.get('action') not in {'save_summary','archive_chat'}:
            raise HTTPException(422, {'code':'record_action_invalid','message':'Unknown record action.'})
        result = manager.add_record([notebook['id']], 'chat', str(args.get('title') or 'Learning record'), '', content,
            metadata={'record_kind':'chat_archive' if args['action']=='archive_chat' else 'learning_summary',
                'workspace_id':args['workspace_id'],'conversation_id':args.get('conversation_id'),
                'source':args.get('source'),'source_references':args.get('source_references',[]),
                'harness_calls':[body['call_id']], 'harness_operations':[operation], 'captured_at':time.time(), 'mastery_asserted':False,
                **({'archive_snapshot':archive_snapshot} if archive_snapshot else {})})
        return {'notebook_id':notebook['id'],**result,**({'archive_snapshot':archive_snapshot} if archive_snapshot else {})}


async def _invoke(entry, name, args, call_id):
    pipeline, context, stream = entry['pipeline'], entry['context'], entry['stream']
    policy = context.metadata.get('mastery_policy')
    if policy is not None and name not in set(getattr(policy, 'allowed_tools', ()) or ()):
        return {
            'content': (
                f"Tool {name!r} is not allowed in mastery state "
                f"{getattr(policy, 'state_id', '')}; use mastery_status."
            ),
            'sources': [],
            'model_messages': [],
            'metadata': {},
            'terminate': False,
        }
    if 'source_snapshot' in entry and _source_snapshot(context, entry['owner']) != entry['source_snapshot']:
        from deeptutor.reading.source_revision import ReadingRevisionConflict
        raise ReadingRevisionConflict(getattr(context, 'language', 'en'), during_execution=True)
    if name in entry.get('deferred', set()):
        await pipeline._execute_tool_call('load_tools', pipeline._augment_tool_kwargs('load_tools', {'names':[name]}, context), stream=stream)
        entry['deferred'].discard(name)
    if name == 'workspace_present':
        from deeptutor.services.workspace import get_content_workspace_service
        service = get_content_workspace_service()
        binding = service.binding_by_id(context.runtime.workspace.workspace_id)
        for item in args.get('items', []):
            path = (Path(binding.root) / item['path']).resolve()
            if not path.is_relative_to(Path(binding.root).resolve()):
                raise ValueError('Presentation path must be in the current workspace')
            await asyncio.to_thread(validate_file, path)
    dispatch = await pipeline._dispatch_tool_calls(tool_calls=[{'id': call_id, 'name': name,
        'arguments': json.dumps(args, ensure_ascii=False)}], context=context, stream=stream,
        iteration_index=len(entry['calls']), stage='executing')
    # Keep the structured grade result so an empty final model response can
    # still produce a short visible sentence instead of a blank turn.
    for value in (dispatch.tool_metadata_by_id or {}).values():
        if not isinstance(value, dict):
            continue
        if isinstance(value.get('mastery_grade'), dict):
            entry['last_mastery_grade'] = value['mastery_grade']
        if isinstance(value.get('mastery_quiz'), dict):
            entry['mastery_quiz_posted'] = True
        if isinstance(value.get('mastery_explain'), dict):
            entry['mastery_explain_posted'] = True
    if dispatch.pause:
        await pipeline._await_user_reply_and_resolve(context=context, stream=stream, dispatch=dispatch)
    # A successfully posted assessment card is this turn's final artefact.
    # Honour the same post-tool hook as AgentLoop before asking the model for
    # another round. The hook may consume its marker, so retain its decision.
    final_override = pipeline._capability_final_text_override(context, '')
    if final_override is not None:
        entry['terminal_override'] = final_override
    if name == 'workspace_present' and not any(
        value.get('workspace_items') for value in dispatch.tool_metadata_by_id.values()
        if isinstance(value, dict)
    ):
        detail = '\n'.join(str(m.get('content') or '') for m in dispatch.tool_messages)
        raise RuntimeError('FILE_DELIVERY_FAILED: ' + detail[:1500])
    sources = []
    for reference in dispatch.sources or []:
        reference = dict(reference)
        if reference.get('type') == 'reading' and reference.get('material_id'):
            from deeptutor.reading.store import ReadingStore
            store = ReadingStore()
            manifest = store.manifest(reference['material_id'])
            if manifest.revision == reference.get('material_revision'):
                aliases = store.registered_source_aliases(manifest.material_id)
                raw = store.raw_path(manifest.material_id)
                if raw:
                    aliases.append(str(raw.resolve()))
                material_key = f'reading:{manifest.material_id}@{manifest.revision}'
                reference['_source_binding'] = {'owner': entry['owner'], 'scope': context.runtime.workspace.workspace_id,
                    'source_id': aliases[0] if aliases else material_key, 'version': manifest.revision,
                    'sha256': manifest.source_hash, 'aliases': [*aliases, material_key]}
        sources.append(reference)
    return {'content': '\n'.join(str(m.get('content') or '') for m in dispatch.tool_messages),
        'sources': sources, 'model_messages': dispatch.model_messages,
        'metadata': dispatch.tool_metadata_by_id,
        'terminate': dispatch.terminate or final_override is not None}


async def run_pipeline(pipeline, context, stream):
    from deeptutor.agents.loop.agent_loop import LoopOutcome
    from deeptutor.multi_user.context import get_current_user
    from deeptutor.core.stream import StreamEvent, StreamEventType
    from integration.harness_execution import ExecutionClient, selection_for_config, stable_task_key
    from deeptutor.services.model_selection.runtime import resolved_model_snapshot
    if not execution_available():
        raise RuntimeError('HARNESS_UNAVAILABLE: The shared execution service is not running. Start the DeepSteam runtime and retry this turn.')
    path_id = str(context.metadata.get('mastery_path_id') or '')
    if path_id:
        # Harness is an execution engine, not a second mastery router. The
        # policy resolved by the mastery capability must survive into this
        # path, otherwise the schema falls back to the full chat surface.
        context.metadata['mastery_mode'] = True
        if context.metadata.get('mastery_policy') is None:
            import asyncio
            from deeptutor.learning.mastery_policy import resolve_mastery_policy
            from deeptutor.learning.storage import LearningStore
            progress = await asyncio.to_thread(LearningStore().load, path_id)
            if progress is not None:
                context.metadata['mastery_policy'] = resolve_mastery_policy(
                    progress,
                    mode=str(context.metadata.get('mastery_session_mode') or 'study'),
                )
    await pipeline._prepare_deferred_tools(context)
    await pipeline._prepare_kb_manifests(context)
    pipeline._exec_enabled = True
    names = [n for n in pipeline._compose_enabled_tools(context) if n not in {'exec', 'execute_workspace_task', 'workspace_export'}]
    schemas = pipeline._build_llm_tool_schemas(names, context)
    if pipeline._tool_view is not None:
        pipeline._tool_view.attach(schemas)
    # Advertise scoped external tools without eagerly connecting every provider.
    deferred = set()
    for tool in pipeline._deferred_pool:
        definition = tool.get_definition()
        if definition.name in {'exec', 'execute_workspace_task', 'workspace_export'}:
            continue
        if definition.name not in names:
            names.append(definition.name)
            schemas.append(definition.to_openai_schema())
            deferred.add(definition.name)
    reading = context.active_capability in {'reading', 'watching'} or context.metadata.get('reading_material_id') or context.metadata.get('immersive_reading_mode')
    learning = context.metadata.get('mastery_path_id') or context.metadata.get('mastery_mode') or context.active_capability in {'mastery', 'mastery_path', 'course'}
    surface = 'reading' if reading else 'learning' if learning else 'chat'
    seed = pipeline._capability_pre_loop_seed(context)
    # These hooks fetch existing state only. The optional explore_context hook
    # starts another agent loop, so discovery now belongs to Harness itself.
    for capability in pipeline._active_loop_capabilities(context):
        hook = getattr(capability, 'pre_loop', None)
        if callable(hook) and capability.__class__.__module__.split('.')[-2] != 'explore_context':
            block = await hook(context, stream, usage=pipeline._usage)
            if block and getattr(block, 'content', ''):
                seed += '\n\n' + block.content
    messages = pipeline._build_loop_messages(context=context, enabled_tools=names, kb_seed=seed)
    images = []
    def textual(message, *, current=False):
        value = message.get('content', '')
        if not isinstance(value, list):
            return value
        text = []
        for part in value:
            if part.get('type') == 'text':
                text.append(part.get('text', ''))
            elif part.get('type') == 'image_url':
                if current:
                    images.append(part['image_url']['url'])
                text.append('[Source image attached to this turn]' if current else '[Historical image; retrieve original if needed]')
        return '\n'.join(text)
    system = '\n\n'.join(str(m.get('content', '')) for m in messages if m.get('role') == 'system')
    history = [{'role': m['role'], 'content': textual(m)} for m in messages[1:-1] if m.get('role') in {'user', 'assistant'}]
    current_messages = [{**m, 'content': textual(m, current=True)} for m in messages[-1:]]
    owner = get_current_user().id
    ref = uuid.uuid4().hex
    snapshot = _source_snapshot(context, owner)
    entry = {'pipeline': pipeline, 'context': context, 'stream': stream, 'owner': owner, 'source_snapshot': snapshot,
        'surface': surface, 'names': set(names), 'deferred': deferred, 'vars': contextvars.copy_context(), 'calls': {},
        'tool_result_pending': False, 'assistant_after_tool': False,
        'last_assistant_empty': False, 'last_tool_name': '', 'compaction_seen': False,
        'compaction_summary_text': '', 'planning_seen': False, 'mastery_quiz_posted': False,
        'mastery_explain_posted': False}
    # A card answer is graded by the executor before the tutor's first token.
    # That ruling never passes through _dispatch_tool_calls, so seed it here;
    # otherwise an empty final response leaves the card's grade as the whole
    # turn and the learner sees no sentence at all.
    card_grade = context.metadata.get('mastery_card_grade')
    if isinstance(card_grade, dict) and card_grade:
        nested = card_grade.get('mastery_grade')
        entry['last_mastery_grade'] = nested if isinstance(nested, dict) else card_grade
    _contexts[ref] = entry
    interaction = {'surface': surface, 'context_ref': ref, 'source_snapshot': snapshot, 'tools': [s['function'] for s in schemas],
        'binding_identity':{'owner':owner,'workspace':context.runtime.workspace.workspace_id,'conversation':context.session_id,
            'reading_material':context.metadata.get('reading_material_id'),'mastery_path':context.metadata.get('mastery_path_id')},
        'system_prompt': system, 'history': json.dumps(history, ensure_ascii=False),
        'context': json.dumps({'messages': current_messages, 'source_references': context.metadata.get('source_references', [])}, ensure_ascii=False),
        'images': images,
        'language': context.language or 'en', 'output_dir': str(context.runtime.workspace.output_dir)}
    started = time.monotonic()
    events = []
    visible = {}
    planning_mode = bool(context.metadata.get('mastery_mode'))
    planning_raw = {}
    planning_buffers = {}
    planning_seen = False
    # A finish guard is not a request to hide normal teaching. Mastery streams
    # its explanation before posting a question; only private protocol surfaces
    # explicitly declare buffers_visible_output.
    buffer_answer = pipeline._capability_buffers_visible_output(context)

    async def emit_clean(stream_id, delta):
        if not delta:
            return
        if not visible.get(stream_id) and not delta.strip():
            return
        await stream.content(delta, source=pipeline.event_source, stage='responding',
            metadata={'call_id': stream_id, 'call_kind': 'agent_loop_round',
                'trace_role': 'response', 'trace_kind': 'llm_chunk', 'execution_engine': 'harness'})
        visible[stream_id] = visible.get(stream_id, '') + delta
        entry['last_stream_id'] = stream_id

    async def emit_text(stream_id, text):
        nonlocal planning_seen
        if buffer_answer:
            return
        if entry.get('compaction_summary_text'):
            text = _strip_compaction_prefix(text, entry['compaction_summary_text'])
            if text is None:
                return
        if _is_compaction_summary(text):
            entry['compaction_seen'] = True
            return
        if planning_mode:
            previous_raw = planning_raw.get(stream_id, '')
            if not text.startswith(previous_raw):
                return
            chunk = text[len(previous_raw):]
            planning_raw[stream_id] = text
            planning_buffers[stream_id] = planning_buffers.get(stream_id, '') + chunk
            return
        previous = visible.get(stream_id, '')
        if text.startswith(previous) and len(text) > len(previous):
            await emit_clean(stream_id, text[len(previous):])

    async def flush_planning():
        nonlocal planning_seen
        if not planning_mode:
            return
        if _structured_card_posted(entry):
            # A structured card replaces all free prose for this turn. Planning
            # is never allowed to reach the transcript.
            planning_buffers.clear()
            entry['mastery_text_discarded'] = True
            return
        raw = ''.join(planning_buffers.values())
        planning_buffers.clear()
        if not raw:
            return
        clean, hit = _sanitize_planning_text(raw)
        planning_seen = planning_seen or hit
        if planning_seen:
            entry['planning_seen'] = True
        await emit_clean(entry.get('last_stream_id') or 'mastery-buffered', clean)

    async def on_live(response):
        await emit_text(response['id'], response.get('text', ''))

    async def on_question(record):
        from deeptutor.agents.loop.pipeline import _normalise_user_reply
        replies = []
        questions = record.get('questions', [])
        for start in range(0, len(questions), 4):
            batch = questions[start:start+4]
            captured = []
            waiter = context.runtime.wait_for_user_reply
            if not callable(waiter):
                raise RuntimeError('USER_INPUT_UNAVAILABLE: Reopen this conversation to answer the pending question.')
            async def capture_reply():
                reply = await waiter()
                captured.append(reply)
                return reply
            context.runtime.wait_for_user_reply = capture_reply
            try:
                await _invoke(entry, 'ask_user', {'questions':[
                    {'id':q['id'], 'prompt':q.get('question') or q.get('prompt'),
                     'header':q.get('header'), 'options':q.get('options', []),
                     'multi_select':bool(q.get('multiSelect')), 'allow_free_text':True} for q in batch]},
                    record['id'] + ':' + str(start))
            finally:
                context.runtime.wait_for_user_reply = waiter
            if not captured or captured[0] is None:
                return {'cancel': True}
            text, answers = _normalise_user_reply(captured[0])
            by_id = {a['questionId']:a['text'] for a in answers or []}
            for q in batch:
                answer = by_id.get(q['id'], text if len(batch) == 1 else '')
                exact = any(o.get('label') == answer for o in q.get('options', []))
                replies.append({'id':q['id'], 'selected':[answer] if exact else [],
                    **({} if exact else {'custom':answer})})
        return {'answers':replies}

    async def on_event(event):
        events.append(event)
        typ = event.get('type', '')
        if typ.startswith('compaction/'):
            # Compaction is internal bookkeeping; its summary is injected into
            # the next round as a user message and is sometimes echoed back.
            entry['compaction_seen'] = True
            if typ == 'compaction/summary':
                summary = event.get('summary') or event.get('text') or event.get('content') or ''
                if isinstance(summary, list):
                    summary = ''.join(
                        str(item.get('text') or '') if isinstance(item, dict) else str(item)
                        for item in summary
                    )
                entry['compaction_summary_text'] = str(summary)
            return
        # Domain operations already emit native tool cards; core operations use
        # the same event protocol so each entry retains live execution progress.
        if typ == 'tool/call' and event.get('tool_name') != 'invoke_surface_tool':
            await stream.tool_call(event.get('tool_name', 'Harness'), event.get('arguments') or {}, source=pipeline.event_source, stage='executing')
        elif typ == 'tool/result' and event.get('tool_name') != 'invoke_surface_tool':
            entry['tool_result_pending'] = True
            entry['assistant_after_tool'] = False
            entry['last_assistant_empty'] = False
            entry['last_tool_name'] = str(event.get('tool_name') or '')
            await stream.emit(StreamEvent(type=StreamEventType.TOOL_RESULT, source=pipeline.event_source,
                stage='executing', content=str(event.get('text') or event.get('result') or ''), metadata={'harness_event': event}))
        elif typ == 'assistant/message':
            text = event.get('text') or ''
            if entry.get('tool_result_pending'):
                entry['assistant_after_tool'] = True
                entry['last_assistant_empty'] = not bool(text.strip())
            await emit_text(event.get('stream_id') or str(event.get('seq')), text)
        elif typ == 'deliverables/presented':
            from deeptutor.services.workspace import get_content_workspace_service
            service = get_content_workspace_service()
            binding = service.binding_by_id(context.runtime.workspace.workspace_id)
            items = []
            for item in event.get('files', []):
                # Host validates a private immutable snapshot. Copy that exact
                # revision into this turn's authorized delivery folder, including
                # when the user requested an output outside the workspace.
                path = Path(item.get('snapshot_path') or '').resolve()
                if not item.get('delivery_id') or not item.get('snapshot_path'):
                    raise ValueError('DELIVERY_SNAPSHOT_REQUIRED: Present this file again to create a verified attachment.')
                metadata = await asyncio.to_thread(validate_file, path)
                if metadata['sha256'] != item.get('sha256') or metadata['size_bytes'] != item.get('size_bytes'):
                    raise ValueError('DELIVERY_SNAPSHOT_CHANGED: The verified output bytes do not match.')
                # A compact workspace-local staging location avoids stacking a
                # full turn path, hash and UUID temporary suffix on Windows.
                # The authored output stays in the user's requested directory.
                target = Path(binding.root) / 'outputs' / '.harness-deliveries' / metadata['sha256'] / Path(item['filename']).name
                if not target.resolve().is_relative_to(Path(binding.root).resolve()):
                    raise ValueError('DELIVERY_SCOPE_CHANGED: The current output directory is unavailable.')
                def stage_snapshot():
                    from scripts.repair_bundle import atomic
                    data = path.read_bytes()
                    if hashlib.sha256(data).hexdigest() != metadata['sha256']:
                        raise ValueError('DELIVERY_SNAPSHOT_CHANGED')
                    atomic(target, data)
                await asyncio.to_thread(stage_snapshot)
                items.append({'path': target.relative_to(binding.root).as_posix()})
            if items:
                # Dispatch owns native tool_result metadata and attachment cards.
                # Calling the low-level executor alone silently drops that UI
                # contract even though the Host has validated the actual file.
                await _invoke(entry, 'workspace_present', {'items':items}, 'harness-delivery-' + str(event['seq']))

    task = None
    cancelled = False
    try:
        selection = selection_for_config(pipeline.llm_config)
        task = None
        for correction in range(2):
            if correction == 0:
                text = current_messages[-1].get('content') or context.user_message
            else:
                text = pipeline._capability_finish_instruction(context, task.get('result', ''))
                if not text and _needs_visible_finish(entry):
                    text = _continuation_prompt(getattr(context, 'language', 'en'))
                if (not text and not (task.get('result') or '').strip()
                        and not entry.get('last_mastery_grade')):
                    text = _empty_final_prompt(getattr(context, 'language', 'en'))
                if text:
                    entry['tool_result_pending'] = False
                    entry['assistant_after_tool'] = False
                    entry['last_assistant_empty'] = False
                    entry['last_tool_name'] = ''
            if not text:
                break
            task = await ExecutionClient().execute(text=text, workspace_id=context.runtime.workspace.workspace_id,
                source=surface, task_key=stable_task_key(context.session_id, context.runtime.turn_id, text),
                llm_selection=selection, owner=owner, on_event=on_event, conversation_id=context.session_id,
                surface=surface, interaction=interaction, on_live=on_live, on_question=on_question,
                on_task=lambda value: entry.update(harness_task=value),
                source_references=context.metadata.get('source_references', []),
                expected_model=resolved_model_snapshot(pipeline.llm_config))
            if task['status'] != 'completed':
                error = task.get('error') or {'code': task.get('error_code') or task['status'], 'message': task.get('recovery') or 'Execution stopped.'}
                await stream.emit(StreamEvent(type=StreamEventType.ERROR, source=pipeline.event_source,
                    content=error.get('message', 'Execution failed'), metadata={'execution_error': error, 'task_id': task['id'],
                        'turn_terminal': True, 'status': 'cancelled' if task['status'] == 'cancelled' else 'failed',
                        'error_code': error.get('code', 'HARNESS_FAILED'), 'retryable': bool(error.get('retryable', False))}))
                return LoopOutcome(final_text=error.get('message', ''), completed=False)
            finish_instruction = pipeline._capability_finish_instruction(context, task.get('result', ''))
            if 'terminal_override' in entry or (not finish_instruction and not _needs_visible_finish(entry)):
                break
        await flush_planning()
        final = (task.get('result', '') if task else '') or ''
        if entry.get('compaction_summary_text'):
            final = _strip_compaction_prefix(final, entry['compaction_summary_text']) or ''
        if planning_mode:
            final, planning_hit = _sanitize_planning_text(final)
            if planning_hit:
                entry['planning_seen'] = True
        card_posted = _structured_card_posted(entry)
        if card_posted:
            final = ''
        if _is_compaction_summary(final):
            entry['compaction_seen'] = True
            final = ''
        if not final.strip() and not entry.get('mastery_explain_posted'):
            # The grade fallback speaks for a graded turn whose card already
            # shows the verdict. An explanation card carries no grade of its
            # own, and nothing may be written underneath it, so it is exempt.
            fallback = _mastery_grade_fallback(entry.get('last_mastery_grade'), getattr(context, 'language', 'en'))
            if fallback:
                final = fallback
        if 'terminal_override' not in entry and pipeline._capability_finish_instruction(context, final):
            raise RuntimeError('CAPABILITY_FINISH_REJECTED: Required teaching or reading steps have not completed.')
        override = entry['terminal_override'] if 'terminal_override' in entry else pipeline._capability_final_text_override(context, final)
        if override is not None:
            final = override
        if (planning_mode and not final.strip() and not visible
                and entry.get('planning_seen') and not card_posted):
            final = (_planning_lead_in if entry.get('mastery_quiz_posted') else _planning_continue)(
                getattr(context, 'language', 'en'))
        read_incomplete = _needs_visible_finish(entry)
        if ((read_incomplete or not final.strip()) and 'terminal_override' not in entry
                and not entry.get('compaction_seen') and not card_posted):
            note = (_incomplete_finish_note if read_incomplete else _empty_final_note)(
                getattr(context, 'language', 'en'))
            final = (final.rstrip() + '\n\n' + note).strip() if final.strip() else note
        last_stream_id = entry.get('last_stream_id')
        streamed = visible.get(last_stream_id, '') if last_stream_id else ''
        suffix = _unstreamed_suffix(final, streamed)
        if suffix:
            await stream.content(suffix, source=pipeline.event_source, stage='responding',
                metadata={'call_id': last_stream_id, 'call_kind': 'agent_loop_round',
                    'trace_role': 'response', 'trace_kind': 'llm_chunk', 'execution_engine': 'harness'})
            visible[last_stream_id] = final
        if buffer_answer or not visible:
            await stream.content(final, source=pipeline.event_source, stage='responding',
                metadata={'call_id': 'harness-final-' + task['id'], 'call_kind': 'llm_final_response',
                    'trace_role': 'response', 'trace_kind': 'llm_output', 'execution_engine': 'harness'})
        context.capability_output.answer_published = True
        await stream.progress('', source=pipeline.event_source, stage='responding', metadata={
            'harness_task_id': task['id'], 'harness_session_id': task.get('session_id'),
            'execution_engine': 'harness', 'total_seconds': round(time.monotonic() - started, 3)})
        usage = (task or {}).get('usage') if isinstance(task, dict) else None
        if isinstance(usage, dict):
            summary = {
                'prompt_tokens': usage.get('inputTokens', 0),
                'completion_tokens': usage.get('outputTokens', 0),
                'total_tokens': usage.get('totalTokens', 0),
            }
            context.metadata['usage_summary'] = summary
            try:
                context.runtime.usage_summary = summary
            except Exception:
                pass
            if pipeline._usage is not None:
                pipeline._usage.add_from_response({
                    'prompt_tokens': usage.get('inputTokens', 0),
                    'completion_tokens': usage.get('outputTokens', 0),
                    'total_tokens': usage.get('totalTokens', 0),
                })
        return LoopOutcome(final_text=final, completed=True)
    except asyncio.CancelledError:
        cancelled = True
        raise
    finally:
        # Polling transport failure is not task completion. Retain its tool
        # binding until an authenticated reconnect replaces it or the Host has
        # a confirmed terminal status; otherwise a live tool would see 409.
        if cancelled or task is not None and task.get('status') in {'completed', 'failed', 'cancelled', 'interrupted'}:
            _contexts.pop(ref, None)
            for operation in entry['calls'].values():
                if not operation.done():
                    operation.cancel()
        else:
            entry['cleanup'] = asyncio.create_task(_release_context_when_settled(ref, entry))
