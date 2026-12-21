"""Plan native Claude forks without editing a transcript. Selected answers
require a verified native boundary, or a separately reviewed AX text excerpt.
"""
from __future__ import annotations

import hashlib
import math
import os
from pathlib import Path
import re
import time
import unicodedata
import uuid

from .history import normalize_run_timing, safe
from .session_import import MAX_FILE_BYTES, SessionImporter, SessionImportError, session_uuid
from .windows_paths import workspace_path


class ConversationForkError(ValueError):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def fork_capability(info):
    """Advertise only the native flags verified in this installation's help."""
    help_text = info.get('help', '') if isinstance(info, dict) else ''
    help_text = help_text if isinstance(help_text, str) else ''
    available = all(re.search(r'(?<![\w-])' + re.escape(flag) + r'(?=[\s=<\[]|$)', help_text)
                    for flag in ('--resume', '--fork-session', '--session-id'))
    return {'available': available, 'scope': 'latest', 'atMessage': False,
            'reason': ('완료된 대화의 마지막 기록에서 독립된 Claude 세션으로 나눕니다. 파일은 같은 폴더를 사용합니다.'
                       if available else '현재 Claude Code에서 독립 대화 분기 옵션을 확인하지 못했습니다.')}


def prepare_answer(parent, entry_id, config_root):
    """Require positive completion evidence and bind the exact reviewed snapshot."""
    from . import recovery_handoff, task_handoff
    from .workspace_preferences import identity
    if not isinstance(entry_id, str) or not re.fullmatch('[0-9a-f]{32}', entry_id):
        raise ValueError('가져올 답변을 다시 선택해 주세요.')
    messages = parent['messages']
    matches = [i for i, row in enumerate(messages) if row.get('entryId') == entry_id]
    if len(matches) != 1:
        raise ValueError('선택한 답변을 찾을 수 없어요. 대화를 다시 확인해 주세요.')
    index = matches[0]
    answer = messages[index]
    run = answer.get('runId')
    turn = [row for row in messages if row.get('runId') == run and not row.get('backgroundReply')]
    if (not run or not turn or answer is not turn[-1] or answer['role'] != 'assistant'
            or answer.get('interrupted') or answer.get('pending') or not answer['text'].strip()
            or parent.get('pendingRunId') == run
            or run == parent.get('lastRunId') and parent.get('state') in ('starting', 'running', 'question', 'approval')
            or not any((normalize_run_timing(m.get('runTiming'), run) or {}).get('status') == 'done' for m in turn)):
        raise ValueError('완료된 요청의 마지막 답변을 선택해 주세요.')
    # Respect the most recent /clear and folder boundary even when the user
    # clicks an older answer still displayed above it. Never seed later rows.
    current = recovery_handoff.current_conversation(parent)
    start = len(messages) - len(current)
    prefix = messages[start:index + 1]
    question = next((i for i, row in enumerate(prefix) if row['role'] == 'user' and row.get('runId') == run), None)
    if question is None or task_handoff.is_command(prefix[question]['text'].strip()):
        raise ValueError('현재 대화에 요청과 답변이 함께 남아 있는 항목을 선택해 주세요.')
    # Only the server holds this identity. No transcript or later message text
    # is cached with the confirmation token, returned to the UI or sent to AI.
    snapshot = (parent.get('sessionId'), parent.get('lastRunId'), parent['title'], config_root,
                identity(parent['workspace']), recovery_handoff._message_digest(messages),
                recovery_handoff._ordinary_controls(parent), bool(parent.get('_inheritPermissionMode')))
    # Immutable text strings are shared for this read only. The confirmation
    # cache retains the small signature and boundary, never these message rows.
    return [dict(row) for row in messages[start:]], question, len(prefix), snapshot


def plan_answer(command, info, config, source, workspace, rows, entry_id, *, recovered=False,
                prompt_digests=None):
    """Read the active chain outside the app lock. No prompt or AI request."""
    from .answer_boundary import resolve_answer
    from .bridge import supports_answer_fork
    if recovered:
        return None, '폴더를 다시 연결한 업무는 이전 위치의 대화 기록을 복제하지 않아요.'
    if fork_capability(info)['available']:
        try:
            point = resolve_answer(SessionImporter(_root(config)), source, workspace, rows, entry_id,
                                   with_fingerprint=True, prompt_digests=prompt_digests)
        except (OSError, ValueError):
            return None, '원래 Claude 기록에서 선택한 답변의 위치를 정확히 확인하지 못했어요.'
        if supports_answer_fork(command, info):
            return point, ''
    return None, '이 Claude Code에서 특정 답변까지 분기하는 기능을 확인하지 못했어요.'


def answer_seed(parent, entry_id, config, point, prefix, question, prompt_digests):
    """The two confirmation paths are disjoint. A native fork has no handoff."""
    if point is None:
        from . import task_handoff
        note = task_handoff.normalize_handoff(dict(
            sourceTaskId=parent['id'], sourceTitle=parent['title'], sourceEntryId=entry_id,
            summaryMethod='answer-excerpt', configRoot=config,
            summary=task_handoff.answer_excerpt(prefix, question)))
        return {'handoff': note}
    native_id, fingerprint = point
    branch = normalize_branch(dict(scope='answer', sourceTaskId=parent['id'],
        sourceSessionId=parent['sessionId'], sourceTitle=parent['title'], sourceEntryId=entry_id,
        sourceMessageId=native_id, sourceFingerprint=fingerprint, childSessionId=str(uuid.uuid4()),
        configRoot=config, status='pending', createdAt=time.time()))
    # This is the bounded UI mirror only. Don't copy the original task's
    # attachment access, approval receipts, bookmarks, queues or run identities.
    mirror = []
    for row in prefix:
        message = dict(role=row['role'], text=row['text'], entryId=uuid.uuid4().hex)
        digest = prompt_digests.get(row.get('entryId'))
        if digest:
            message['_handoffPromptDigest'] = digest
        mirror.append(message)
    return {'branch': branch, 'importedConfigRoot': config, 'messages': mirror}


def public_branch(branch):
    if branch and branch.get('scope') == 'answer':
        return {key: branch[key] for key in ('sourceTaskId', 'sourceTitle', 'scope', 'status',
                'sourceEntryId', 'number', 'createdAt') if key in branch}
    return dict(branch) if branch else None


def _root(value):
    path = safe(Path(value).expanduser().absolute())
    return path


def _same_path(left, right):
    return os.path.normcase(str(Path(left).absolute())) == os.path.normcase(str(Path(right).absolute()))


def normalize_branch(value):
    """A strict history-safe projection; corrupt metadata must never resume a parent."""
    if not isinstance(value, dict) or value.get('scope') not in ('latest', 'answer') or value.get('status') not in {'pending', 'active'}:
        raise ConversationForkError('invalid_branch', '대화 분기 정보를 확인하지 못했습니다. 원본 업무에서 다시 분기해 주세요.')
    result = {key: session_uuid(value.get(key)) for key in ('sourceTaskId', 'sourceSessionId', 'childSessionId')}
    if result['sourceSessionId'] == result['childSessionId']:
        raise ConversationForkError('invalid_branch', '대화 분기의 원본과 새 세션 ID가 같습니다.')
    fingerprint = value.get('sourceFingerprint')
    if not isinstance(fingerprint, str) or not re.fullmatch(r'[0-9a-f]{64}', fingerprint):
        raise ConversationForkError('invalid_branch', '대화 분기의 원본 확인 정보가 없습니다.')
    config = value.get('configRoot')
    if (not isinstance(config, str) or not 0 < len(config) <= 8192 or not Path(config).is_absolute()
            or any(ord(char) < 32 for char in config)):
        raise ConversationForkError('invalid_branch', '대화 분기의 Claude 설정 위치를 확인하지 못했습니다.')
    title, stamp = value.get('sourceTitle'), value.get('createdAt')
    if not isinstance(title, str) or len(title) > 200 or type(stamp) not in (int, float) or not math.isfinite(stamp):
        raise ConversationForkError('invalid_branch', '대화 분기의 이름과 시각을 확인하지 못했습니다.')
    if value['scope'] == 'answer':
        entry = value.get('sourceEntryId')
        if not isinstance(entry, str) or not re.fullmatch('[0-9a-f]{32}', entry):
            raise ConversationForkError('invalid_branch', '분기할 원본 답변을 확인하지 못했어요.')
        result.update(sourceEntryId=entry, sourceMessageId=session_uuid(value.get('sourceMessageId')))
    elif 'sourceMessageId' in value or 'sourceEntryId' in value:
        raise ConversationForkError('invalid_branch', '분기할 답변의 범위를 확인하지 못했어요.')
    result.update(scope=value['scope'], status=value['status'], sourceFingerprint=fingerprint,
                  configRoot=config, sourceTitle=title, createdAt=stamp)
    number = value.get('number')
    if type(number) is int and 0 < number <= 9007199254740991:
        result['number'] = number
    return result


def _fork_title(base, number):
    suffix = f' · 분기{number}'
    return base.strip()[:100-len(suffix)].rstrip() + suffix


def assign_fork_title(child, tasks):
    """Use saved task metadata, including archived siblings and manually renamed forks."""
    branch = child['branch']
    count = highest = 0
    used = set()
    for task in tasks:
        used.add(unicodedata.normalize('NFC', task['title']).casefold())
        sibling = task.get('branch')
        if not sibling or sibling['sourceTaskId'] != branch['sourceTaskId']:
            continue
        count += 1
        number = sibling.get('number', 0)
        if not number and task.get('titleSource') != 'manual':
            # Older versions saved the number only in titles such as "보고서 · 분기 (3)".
            legacy = re.search(r' · 분기 \(([1-9][0-9]{0,8})\)$', task['title'])
            if legacy:
                number = int(legacy[1])
        highest = max(highest, number)
    number = max(count, highest) + 1
    title = _fork_title(branch['sourceTitle'], number)
    while unicodedata.normalize('NFC', title).casefold() in used:
        number += 1
        title = _fork_title(branch['sourceTitle'], number)
    child['title'] = title
    branch['number'] = number


def _source_fingerprint(reader, session_id):
    # Exact-ID lookup reuses the importer's bounded, non-link project search.
    # Hash in 64 KiB chunks rather than retaining another transcript in memory.
    deadline = time.monotonic() + reader.seconds
    paths, truncated = reader._paths(deadline, session_id)
    if truncated or len(paths) != 1:
        raise ConversationForkError('source_unavailable', '분기할 Claude 원본 기록 하나를 확인하지 못했습니다. 기록을 다시 확인해 주세요.')
    path, _ = paths[0]
    before = safe(path).stat()
    if before.st_size > MAX_FILE_BYTES:
        raise ConversationForkError('source_limit', '대화 기록이 32 MiB 확인 범위를 넘습니다. 원본 Claude Code에서 분기해 주세요.')
    digest, total = hashlib.sha256(), 0
    with safe(path).open('rb') as stream:
        opened = os.fstat(stream.fileno())
        if (opened.st_dev, opened.st_ino) != (before.st_dev, before.st_ino):
            raise ConversationForkError('source_changed', '원본 기록이 변경됐습니다. 작업이 끝난 뒤 다시 분기해 주세요.')
        while chunk := stream.read(65536):
            total += len(chunk)
            if total > MAX_FILE_BYTES or time.monotonic() > deadline:
                raise ConversationForkError('source_limit', '대화 분기 확인 범위를 넘었습니다. 원본 Claude Code에서 분기해 주세요.')
            digest.update(chunk)
    after = safe(path).stat()
    if (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns) != (
            after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns):
        raise ConversationForkError('source_changed', '원본 기록이 변경됐습니다. 작업이 끝난 뒤 다시 분기해 주세요.')
    return digest.hexdigest()


def prepare_fork(parent, info, config_root):
    """Return a fresh untrusted child seed, without starting Claude or writing files.

    Caller holds its session lock and prevents source dispatch until this returns.
    Only completed/idle sessions are eligible; stopped partial turns are excluded.
    The UI mirror is bounded by SessionImporter (150 messages / 500k characters).
    """
    if not fork_capability(info)['available']:
        raise ConversationForkError('fork_unavailable', fork_capability(info)['reason'])
    if (parent.get('state') not in {'idle', 'done'} or parent.get('requests') or parent.get('choice')
            or any(parent.get(key) for key in ('_connecting', '_modelUpdating', '_dispatchClaim', '_choiceAnswerClaim'))):
        raise ConversationForkError('source_busy', '현재 요청과 승인·선택을 마친 뒤 대화를 분기해 주세요.')
    bridge = parent.get('bridge')
    if bridge and (bridge.busy or bridge.pending or bridge.tasks or bridge._control_active):
        raise ConversationForkError('source_busy', '현재 Claude 작업을 마친 뒤 대화를 분기해 주세요.')
    root = _root(config_root)
    if parent.get('importedConfigRoot') and not _same_path(root, parent['importedConfigRoot']):
        raise ConversationForkError('config_changed', '원본 대화를 사용한 Claude 설정 위치가 현재 환경과 다릅니다.')
    if parent.get('sessionId') is None:
        raise ConversationForkError('source_unavailable', '아직 저장된 Claude 대화가 없습니다. 첫 요청을 마친 뒤 분기해 주세요.')
    source_id = session_uuid(parent.get('sessionId'))
    source_task = session_uuid(parent.get('id'))
    reader = SessionImporter(root)
    before = _source_fingerprint(reader, source_id)
    record = reader.load(source_id)
    after = _source_fingerprint(reader, source_id)
    if before != after:
        raise ConversationForkError('source_changed', '원본 기록이 변경됐습니다. 작업이 끝난 뒤 다시 분기해 주세요.')
    if not record['workspaceAvailable'] or not _same_path(record['workspace'], parent.get('workspace', '')):
        raise ConversationForkError('workspace_changed', '원본 Claude 대화와 업무 폴더가 다릅니다. 원래 업무 폴더를 확인해 주세요.')
    workspace_path(Path(record['workspace']))
    created = time.time()
    title = re.sub(r'[\x00-\x1f\x7f\ud800-\udfff]', '', str(parent.get('title') or record['title']))[:180]
    target_id = str(uuid.uuid4())
    while target_id == source_id:
        target_id = str(uuid.uuid4())
    return {'id': str(uuid.uuid4()), 'sessionId': None, 'title': _fork_title(title, 1),
            'workspace': record['workspace'], 'created': created, 'updated': created,
            'pinned': False, 'trusted': False, 'importedConfigRoot': str(root),
            'messages': [{'role': message['role'], 'text': message['text'],
                          **({'workspaceDetached': True} if ('workspaceRecovery' in parent
                              or any(row.get('workspaceDetached') is True for row in parent.get('messages', []))) else {})}
                         for message in record['messages']],
            'branch': {'sourceTaskId': source_task, 'sourceSessionId': source_id, 'childSessionId': target_id,
                       'sourceTitle': title, 'sourceFingerprint': after, 'configRoot': str(root),
                       'createdAt': created, 'scope': 'latest', 'status': 'pending'}}


def validate_fork_source(branch, config_root, workspace):
    branch = normalize_branch(branch)
    root = _root(config_root)
    if not _same_path(root, branch['configRoot']):
        raise ConversationForkError('config_changed', '이 대화를 분기한 Claude 설정 위치가 현재 연결과 다릅니다.')
    reader = SessionImporter(root)
    if branch['scope'] == 'answer':
        from .answer_boundary import verify_boundary
        fingerprint = verify_boundary(reader, branch['sourceSessionId'], workspace, branch['sourceMessageId'])
        if fingerprint != branch['sourceFingerprint']:
            raise ConversationForkError('source_changed', '분기 지점까지의 기록이 변경됐어요. 원래 업무에서 다시 분기해 주세요.')
        return branch
    if _source_fingerprint(reader, branch['sourceSessionId']) != branch['sourceFingerprint']:
        raise ConversationForkError('source_changed', '분기를 만든 뒤 원본 대화가 변경됐습니다. 원본 업무에서 새 분기를 만들어 주세요.')
    record = reader.load(branch['sourceSessionId'])
    if not record['workspaceAvailable'] or not _same_path(record['workspace'], workspace):
        raise ConversationForkError('workspace_changed', '분기의 원래 업무 폴더를 확인해 주세요.')
    if _source_fingerprint(reader, branch['sourceSessionId']) != branch['sourceFingerprint']:
        raise ConversationForkError('source_changed', '원본 기록이 변경 중입니다. 작업이 끝난 뒤 다시 분기해 주세요.')
    return branch


def branch_connection(item, info, config_root):
    """Return validated ClaudeSession kwargs, including its ``resume`` argument.

    Pending branches survive restart without pretending a not-yet-written child
    transcript exists. Once Claude has written that child, resume only it; never
    replace a damaged/missing active child with a new fork of the source.
    """
    if 'branch' not in item:
        return {'resume': item.get('sessionId')}
    branch = normalize_branch(item['branch'])
    root = _root(config_root)
    if not _same_path(root, branch['configRoot']):
        raise ConversationForkError('config_changed', '이 대화를 분기한 Claude 설정 위치가 현재 연결과 다릅니다.')
    if item.get('sessionId') not in (None, branch['childSessionId']):
        raise ConversationForkError('identity_changed', '분기 대화의 세션 ID가 다릅니다. 원본 대화로 대신 연결하지 않습니다.')
    try:
        child = SessionImporter(root).load(branch['childSessionId'])
    except SessionImportError as exc:
        if exc.code != 'not_found':
            raise
        child = None
    if child is not None:
        if not child['workspaceAvailable'] or not _same_path(child['workspace'], item['workspace']):
            raise ConversationForkError('workspace_changed', '분기 대화의 원래 업무 폴더를 확인해 주세요.')
        return {'resume': branch['childSessionId'],
                **({'require_resume_identity': True} if branch['scope'] == 'answer' else {})}
    if branch['status'] == 'active':
        raise ConversationForkError('child_missing', '분기된 Claude 기록을 찾지 못했습니다. 원본 대화로 대신 연결하지 않습니다.')
    if not fork_capability(info)['available']:
        raise ConversationForkError('fork_unavailable', fork_capability(info)['reason'])
    options = {'resume': branch['sourceSessionId'], 'fork_session': True, 'new_session_id': branch['childSessionId']}
    if branch['scope'] == 'answer':
        # The bridge verifies the prefix at launch, outside the global app lock.
        options['answer_fork'] = branch
    else:
        validate_fork_source(branch, root, item['workspace'])
    return options
