"""Explicit, bounded recovery from app history when native resume is unavailable.

An explicit folder recovery or a confirmed missing native session is required.
Preview produces a tool-free note. Confirmation creates a separate task.
Neither step sends a work request.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re
import secrets
import threading
import time
import uuid

from . import history, task_handoff, workspace_recovery
from .bridge import runtime_context
from .progress_log import clean_text
from .workspace_preferences import ORDINARY_MODES, identity

PREVIEW_SECONDS = 300
MAX_PREVIEWS = 8
MAX_INPUT_BYTES = 48000
MAX_MESSAGE_BYTES = 6000
MAX_MESSAGES = 150
LIMIT_NOTICE = '앱에 남은 대화만 정리한 인계문입니다. 원래 대화 전체나 삭제된 파일을 복원하지 않습니다.'


def _message_digest(messages):
    digest = hashlib.sha256()
    digest.update(len(messages).to_bytes(4, 'big'))
    for message in messages:
        if (not isinstance(message, dict) or message.get('role') not in {'user', 'assistant'}
                or not isinstance(message.get('text'), str)):
            raise ValueError('앱에 보관된 대화 기록을 확인하지 못했어요.')
        # Hash the entire retained text, including portions omitted from the
        # bounded model projection, without allocating another giant string.
        metadata = json.dumps({k: v for k, v in message.items() if k != 'text'},
                              sort_keys=True, ensure_ascii=False, allow_nan=False).encode('utf-8')
        digest.update(len(metadata).to_bytes(8, 'big'))
        digest.update(metadata)
        text_digest = hashlib.sha256()
        for start in range(0, len(message['text']), 16384):
            text_digest.update(message['text'][start:start + 16384].encode('utf-8'))
        # Fixed-size text digest plus length-delimited metadata prevents text
        # containing serialized metadata from crossing a message boundary.
        digest.update(text_digest.digest())
    return digest.hexdigest()


def current_conversation(item):
    """Copy only current-folder display text. Never reinstate an earlier /clear."""
    rows = []
    if not isinstance(item.get('messages'), list):
        raise ValueError('앱에 보관된 대화 기록을 확인하지 못했어요.')
    for message in reversed(item['messages'][-MAX_MESSAGES:]):
        if not isinstance(message, dict):
            raise ValueError('앱에 보관된 대화 기록을 확인하지 못했어요.')
        role, text = message.get('role'), message.get('text')
        if role not in ('user', 'assistant') or not isinstance(text, str):
            raise ValueError('앱에 보관된 대화 기록을 확인하지 못했어요.')
        if (message.get('workspaceDetached') or role == 'user' and re.match(r'^\s*/(?:clear|reset|new)(?:\s|$)', text, re.I)
                or role == 'assistant' and 'Claude 대화 문맥을 초기화했습니다. 이전 기록은 앱에 남습니다.' in text):
            break
        rows.append({'role': role, 'text': text})
    rows.reverse()
    return rows


def _current_messages(rows):
    text, digest, count = _messages({'messages': rows})
    if not any(m['role'] == 'user' and not task_handoff.is_command(m['text'].strip())
               for m in json.loads(text)['messages']):
        raise ValueError('현재 대화에 요약할 사용자 요청이 남아 있지 않아요. 원래 업무에서 계속해 주세요.')
    return text, digest, count


def current_summary_input(rows):
    return _current_messages(rows)[0]


def _messages(item):
    messages = item.get('messages')
    if not isinstance(messages, list):
        raise ValueError('앱에 보관된 대화 기록을 확인하지 못했어요.')
    retained = messages[-MAX_MESSAGES:]
    digest = _message_digest(retained)
    prefix = '{"scope":' + json.dumps(LIMIT_NOTICE, ensure_ascii=False) + ',"messages":['
    used = len((prefix + ']}').encode('utf-8'))
    rows = []
    for message in reversed(retained):
        original = message['text']
        if len(original) > 100000:
            # Match the app's persisted per-message bound, cutting before an
            # unfinished final token so a partial credential cannot leak.
            original = original[:100000]
            boundary = max(original.rfind(c) for c in (' ', '\n', '\r', '\t'))
            original = original[:boundary] if boundary >= 0 else ''
        text, _ = clean_text(original, MAX_MESSAGE_BYTES)
        if text.strip():
            encoded = json.dumps({'role': message['role'], 'text': text}, ensure_ascii=False)
            size = len(encoded.encode('utf-8')) + bool(rows)
            if used + size > MAX_INPUT_BYTES:
                break
            used += size
            rows.append(encoded)
    if not rows:
        raise ValueError('앱에 인계할 대화 내용이 없습니다. 새 업무에서 필요한 내용을 직접 입력해 주세요.')
    # Encode each selected row once, keeping chronological order and a fixed
    # byte budget. Only JSON data is sent, never executable transcript frames.
    text = prefix + ','.join(reversed(rows)) + ']}'
    return text, digest, len(rows)


def _missing_resume(item):
    """Only the server may mark a specific failed native resume as recoverable."""
    native = item.get('sessionId')
    if not isinstance(native, str) or item.get('_missingResumeId') != native:
        return False
    try:
        return str(uuid.UUID(native)) == native
    except ValueError:
        return False


def _projection(item):
    if 'workspaceRecovery' in item:
        return _messages(item)
    return _current_messages(current_conversation(item))


class _FolderInUse(ValueError):
    pass


def _check_related(app, item):
    if 'workspaceRecovery' in item:
        return workspace_recovery.ensure_launch_available(app, item)
    # Ordinary shared folders are allowed during normal work. For recovery,
    # check active peers as for a folder reconnect, without changing that policy.
    rows = workspace_recovery._related(app, item, Path(item['workspace']))
    if any(row['busy'] for row in rows):
        raise _FolderInUse('같거나 겹치는 폴더를 사용하는 다른 업무의 작업과 연결을 종료한 뒤 다시 확인해 주세요.')


def _ordinary_controls(item):
    controls = {**item.get('_idleRestoreControls', {}), **item.get('_sessionControls', {})}
    if controls.get('permissionMode') is not None and controls['permissionMode'] not in ORDINARY_MODES:
        controls['permissionMode'] = 'default'
    if item.get('_allowBypass'):
        controls.setdefault('permissionMode', 'default')
    return {k: v for k, v in controls.items() if k in ('model', 'effort', 'permissionMode')}


def _source(app, sid, *, job=None, related=True, projection=None):
    """Called under app.lock; only our exact reservation can be ignored."""
    app._require_running()
    item = app.require_work(sid)
    recovery = None
    if 'workspaceRecovery' in item:
        recovery = workspace_recovery.normalize(item['workspaceRecovery'], item['workspace'])
    elif not _missing_resume(item):
        raise ValueError('폴더를 다시 연결했거나 Claude가 원래 세션을 찾지 못한 업무에서 기록으로 이어갈 수 있어요.')
    own_job = job is not None and app._handoff_jobs.get(sid) is job
    if job is not None and (not own_job or job.is_set()):
        raise ValueError('인계문 정리를 취소했습니다. 기존 대화는 유지됩니다.')
    reason = workspace_recovery._blocked(app, item, ignore_handoff=own_job)
    if reason:
        raise ValueError(reason)
    folder = workspace_recovery._directory(app, item['workspace'])
    if ((recovery and recovery['requiresTrust']) or item.get('trusted') is not True
            or not app.workspace_preferences.approved(folder)):
        raise ValueError('업무 폴더의 신뢰를 확인한 뒤 이어가 주세요.')
    if not app.command:
        raise ValueError('Claude 실행 환경을 확인한 뒤 인계문을 정리해 주세요.')
    app._require_cli_ready()
    if recovery is None:
        app._check_import_context(item)
    if related:
        _check_related(app, item)
    text, message_digest, count = projection or _projection(item)
    command = list(app.command)
    config_path = Path(runtime_context(command)['configRoot'])
    if not config_path.is_absolute():
        raise ValueError('Claude 설정 폴더의 전체 경로를 확인한 뒤 이어가 주세요.')
    config = str(config_path.resolve())
    if recovery is None and 'branch' in item and Path(item['branch']['configRoot']).resolve() != Path(config):
        raise ValueError('원래 분기의 Claude 설정 위치를 확인해 주세요.')
    model = task_handoff.summary_model(item)
    # Use the same text retention as History.save, excluding transient message
    # metadata. Otherwise saving a long live response and reopening the app
    # would change the deterministic child ID without any new user request.
    stored = history.row({**{key: item.get(key) for key in history.KEYS},
                          'messages': item['messages']})['messages']
    if recovery is None:
        # A /clear or detachment boundary also changes which child can be reused.
        stored = current_conversation({'messages': stored})
    durable_messages = _message_digest([{'role': m['role'], 'text': m['text']} for m in stored])
    # Child identity describes the retained work and its approved destination,
    # not runtime-only model controls that disappear on app restart. Current
    # settings still bind every active preview and must be rechecked on commit.
    durable = dict(sourceTaskId=sid, native=item.get('sessionId'), lastRunId=item.get('lastRunId'),
                   messages=durable_messages, workspace=identity(folder), recovery=recovery, configRoot=config)
    key = hashlib.sha256(json.dumps(durable, sort_keys=True, ensure_ascii=False,
                                   allow_nan=False).encode('utf-8')).hexdigest()
    binding = dict(key=key, liveMessages=message_digest, title=item['title'], command=command, model=model, info=app.info)
    if recovery is None:
        binding.update(controls=_ordinary_controls(item), inherit=bool(item.get('_inheritPermissionMode')))
    signature = hashlib.sha256(json.dumps(binding, sort_keys=True, ensure_ascii=False,
                                         allow_nan=False).encode('utf-8')).hexdigest()
    return item, key, text, count, command, config, model, signature


def _cache(app):
    cache = app._recovery_handoff_previews
    now = time.monotonic()
    for token, entry in list(cache.items()):
        if now >= entry['expires']:
            cache.pop(token, None)
    return cache


def availability(app, item):
    """Selected-task read only; no model or native transcript discovery."""
    with app.lock:
        _cache(app)
        if 'workspaceRecovery' not in item and not _missing_resume(item):
            return {'canHandoff': False, 'hasHandoffHistory': False, 'handoffReason': ''}
        try:
            projection = _projection(item)
        except (ValueError, TypeError, OSError):
            return {'canHandoff': False, 'hasHandoffHistory': False, 'handoffReason': ''}
        try:
            _source(app, item['id'], projection=projection)
            return {'canHandoff': True, 'hasHandoffHistory': True, 'handoffReason': ''}
        except _FolderInUse as exc:
            return {'canHandoff': False, 'hasHandoffHistory': True, 'handoffReason': str(exc)}
        except (ValueError, TypeError, OSError, RuntimeError):
            # The detailed guard is returned by the explicit preview request.
            return {'canHandoff': False, 'hasHandoffHistory': True,
                    'handoffReason': '업무 폴더의 신뢰와 이전 연결, 진행 중인 작업을 확인해 주세요.'}


def _public(entry, token):
    method = entry.get('summaryMethod', 'claude')
    return {'summary': entry['summary'], 'confirmationToken': token,
            'workspace': entry['workspace'], 'sourceTitle': entry['sourceTitle'],
            'summaryMethod': method, 'historyLimited': True, 'messageCount': entry['messageCount'],
            'notice': (LIMIT_NOTICE if method == 'claude' else
                       'Claude 요약 대신 앱에 남은 기록을 발췌했습니다. 전달할 내용을 확인해 주세요.')}


def _child_id(sid, key):
    return str(uuid.uuid5(uuid.UUID(sid), 'recovery-app-history:' + key))


class _PreviewJob(threading.Event):
    """An owned summary cancellation signal, distinct from normal handoffs."""
    def __init__(self, request_id):
        super().__init__()
        self.request_id = request_id
        self.finished = threading.Event()


def _valid_request_id(value):
    return isinstance(value, str) and len(value) == 32 and all(c in '0123456789abcdef' for c in value)


def cancel_preview(app, sid, request_id):
    if not _valid_request_id(request_id):
        raise ValueError('취소할 인계문을 다시 확인해 주세요.')
    with app.lock:
        if not isinstance(sid, str) or sid not in app.sessions:
            raise ValueError('취소할 업무를 다시 확인해 주세요.')
        # A close can race the preview request or a duplicate delivery.
        # Keep only bounded, short-lived IDs. Never cancel by task alone.
        cancelled = app._recovery_handoff_cancelled
        cancelled.pop((sid, request_id), None)
        if len(cancelled) >= 16:
            cancelled.pop(next(iter(cancelled)))
        cancelled[sid, request_id] = time.monotonic() + 30
        job = app._handoff_jobs.get(sid)
        if not isinstance(job, _PreviewJob) or job.request_id != request_id:
            return {'ok': True, 'cancelled': False}
        job.set()
    # Keep the reservation until the owning CLI has actually stopped. Give a
    # quick reopen a chance to proceed, without holding the application lock.
    return {'ok': True, 'cancelled': job.finished.wait(2)}


def preview(app, sid, *, refresh=False, request_id=None):
    if (not isinstance(sid, str) or type(refresh) is not bool
            or request_id is not None and not _valid_request_id(request_id)):
        raise ValueError('인계할 업무를 다시 선택해 주세요.')
    with app.lock:
        if request_id is not None and app._recovery_handoff_cancelled.get((sid, request_id), 0) > time.monotonic():
            raise ValueError('인계문 정리를 취소했습니다. 기존 대화는 유지됩니다.')
        cache = _cache(app)
        item, key, text, count, command, config, model, signature = _source(app, sid, related=False)
        child_id = _child_id(sid, key)
        note = None
        if child_id in app.sessions:
            # A retried preview after expiry/restart must show the same summary
            # as the child it will select, not summarize again and then return
            # a child whose earlier note differs from the reviewed text.
            child = app.get(child_id)
            note = task_handoff.normalize_handoff(child.get('handoff'))
            if (note.get('recoveryKey') != key or note['sourceTaskId'] != sid
                    or child['workspace'] != item['workspace'] or note['configRoot'] != config):
                raise ValueError('이미 만든 복구 업무의 위치나 출처가 바뀌었어요. 해당 업무를 확인해 주세요.')
        for token, entry in cache.items():
            if entry['sourceTaskId'] == sid and entry['key'] == key and entry['signature'] == signature:
                if note is not None:
                    if (entry['summary'] == note['summary']
                            and entry['summaryMethod'] == note.get('summaryMethod', 'claude')):
                        return {**_public(entry, token), 'reused': True}
                elif not refresh or (request_id and entry.get('requestId') == request_id):
                    return _public(entry, token)
        if note is not None:
            token = secrets.token_hex(32)
            while len(cache) >= MAX_PREVIEWS:
                cache.pop(next(iter(cache)))
            entry = {'sourceTaskId': sid, 'sourceTitle': item['title'], 'workspace': item['workspace'],
                     'key': key, 'signature': signature, 'summary': note['summary'], 'configRoot': config, 'model': model,
                     'summaryMethod': note.get('summaryMethod', 'claude'),
                     'messageCount': count, 'expires': time.monotonic() + PREVIEW_SECONDS}
            cache[token] = entry
            return {**_public(entry, token), 'reused': True}
        _check_related(app, item)
        if len(app._handoff_jobs) >= 2:
            raise ValueError('다른 업무의 인계문을 정리하고 있어요. 잠시 뒤 다시 시도해 주세요.')
        owner = id(item)
        folder, title = Path(item['workspace']), item['title']
        same_folder = 'workspaceRecovery' not in item
        info = dict(app.info)
        cancel = app._handoff_jobs[sid] = _PreviewJob(request_id)
    try:
        method = 'claude'
        try:
            summary = task_handoff.summarize_history(command, info, folder, text, model, cancel, config,
                                                     **({'same_folder': True} if same_folder else {}))
        except (task_handoff.HistorySummaryUnavailable, task_handoff.SummaryError) as exc:
            if isinstance(exc, task_handoff.SummaryError) and (
                    not same_folder or exc.reason not in {'format', 'context', 'execution'}):
                raise
            if cancel.is_set():
                raise ValueError('인계문 정리를 취소했습니다. 기존 대화는 유지됩니다.')
            summary = task_handoff.history_excerpt(text)
            method = 'app-excerpt'
        # No raw history is retained in the confirmation cache.
        text = None
        if not isinstance(summary, str) or not 0 < len(summary) <= task_handoff.MAX_NOTE:
            raise ValueError('인계문 내용을 확인하지 못했어요.')
        summary = clean_text(summary, task_handoff.MAX_NOTE * 4)[0]
        with app.lock:
            current, current_key, *current_details = _source(app, sid, job=cancel)
            if id(current) != owner or current_key != key or current_details[-1] != signature:
                raise ValueError('정리하는 동안 업무 내용이나 실행 환경이 바뀌었어요. 다시 정리해 주세요.')
            cache = _cache(app)
            # One draft per source and at most eight bounded summaries overall.
            for token, entry in list(cache.items()):
                if entry['sourceTaskId'] == sid:
                    cache.pop(token, None)
            while len(cache) >= MAX_PREVIEWS:
                cache.pop(next(iter(cache)))
            token = secrets.token_hex(32)
            entry = {'sourceTaskId': sid, 'sourceTitle': title, 'workspace': str(folder),
                     'key': key, 'signature': signature, 'summary': summary, 'configRoot': config, 'model': model,
                     'summaryMethod': method, 'requestId': request_id,
                     'messageCount': count, 'expires': time.monotonic() + PREVIEW_SECONDS}
            cache[token] = entry
            return _public(entry, token)
    finally:
        with app.lock:
            if app._handoff_jobs.get(sid) is cancel:
                app._handoff_jobs.pop(sid, None)
            cancel.finished.set()


def commit(app, sid, confirmation_token):
    if (not isinstance(confirmation_token, str) or len(confirmation_token) != 64
            or any(c not in '0123456789abcdef' for c in confirmation_token)):
        raise ValueError('인계문을 확인한 뒤 새 대화를 시작해 주세요.')
    with app.lock, app.workspace_preferences.lock:
        entry = _cache(app).get(confirmation_token)
        if entry is None or entry['sourceTaskId'] != sid:
            raise ValueError('인계문 확인 시간이 지났어요. 다시 정리한 뒤 시작해 주세요.')
        parent, key, *current_details = _source(app, sid, related=False)
        if key != entry['key'] or current_details[-1] != entry['signature']:
            raise ValueError('업무 내용이나 실행 환경이 바뀌었어요. 인계문을 다시 확인해 주세요.')
        child_id = _child_id(sid, key)
        if child_id in app.session_visibility.pending:
            raise ValueError('이전 복구 업무의 삭제가 끝난 뒤 다시 시도해 주세요.')
        if child_id in app.sessions:
            child = app.get(child_id)
            note = task_handoff.normalize_handoff(child.get('handoff'))
            if (note.get('recoveryKey') != key or note['sourceTaskId'] != sid
                    or child['workspace'] != entry['workspace'] or note['configRoot'] != entry['configRoot']
                    or note['summary'] != entry['summary']
                    or note.get('summaryMethod', 'claude') != entry.get('summaryMethod', 'claude')):
                raise ValueError('복구한 새 대화의 출처를 확인하지 못했어요.')
            return {'ok': True, 'reused': True, 'session': app.public(child)}
        _check_related(app, parent)
        app._check_session_capacity()
        note = task_handoff.normalize_handoff(dict(sourceTaskId=sid, sourceTitle=entry['sourceTitle'],
            summary=entry['summary'], configRoot=entry['configRoot'], source='app-history', recoveryKey=key,
            summaryMethod=entry.get('summaryMethod', 'claude')))
        return save_history_child(app, parent, child_id, entry['workspace'], note, '복구')


def save_history_child(app, parent, child_id, workspace, note, suffix, *, native_seed=None):
    """Commit a reviewed handoff or native fork under app and preference locks."""
    now = time.time()
    child = dict(id=child_id, kind='work', runtimeProfile='work', workspace=workspace,
                 title=app.unique_title(parent['title'][:92] + f' ({suffix})'), titleSource='manual', titleRevision=0,
                 created=now, updated=now, lastActivityAt=now, pinned=False, trusted=parent['trusted'],
                 messages=[], sessionId=None, seq=0, state='idle', events=[], requests={}, bridge=None,
                 attachments=[], artifacts=[], lastRunId=None, modelOverride=None)
    if native_seed is None:
        child['handoff'] = note
    else:
        from .conversation_fork import assign_fork_title
        child.update(native_seed, titleSource='branch')
        assign_fork_title(child, app.sessions.values())
    if 'workspaceRecovery' in parent:
        recovery = workspace_recovery.normalize(parent['workspaceRecovery'], parent['workspace'])
        child['workspaceRecovery'] = dict(previousWorkspace=recovery['previousWorkspace'],
            workspace=workspace, requiresTrust=False, nativeSessionId=None)
        child['_sessionControls'] = {'permissionMode': 'default'}
    else:
        child['_sessionControls'] = _ordinary_controls(parent)
    previous_preferences = app.workspace_preferences.data
    app.sessions[child_id] = child
    try:
        if 'permissionMode' in child['_sessionControls']:
            app.workspace_preferences.remember_mode(child, child['_sessionControls']['permissionMode'])
        elif parent.get('_inheritPermissionMode'):
            child['_inheritPermissionMode'] = True
            app.workspace_preferences.remember_mode(child, None, inherit=True)
        app.save(child_id)
    except (OSError, ValueError):
        app.sessions.pop(child_id, None)
        if app.workspace_preferences.data != previous_preferences:
            try:
                app.workspace_preferences._save(previous_preferences)
            except (OSError, ValueError):
                app.workspace_preferences.data = previous_preferences
        # A body written before a failed index update is never imported into
        # the session index; preserve it instead of deleting uncertain data.
        raise
    return {'ok': True, 'session': app.public(child)}
