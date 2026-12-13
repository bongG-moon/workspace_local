"""Preview another work answer and optionally snapshot explicitly selected result text."""
from __future__ import annotations

import hashlib
import io
from pathlib import Path
import json
import re

from . import bookmark_files, message_library
from .executions import safe_run_id
from .task_handoff import is_command


MAX_ANSWER = 12000
MAX_CONTEXT = 4000
MAX_FILES = 3
STALE = '책갈피나 원래 대화가 변경됐어요. 답변을 다시 선택해 주세요.'


def _validate(data):
    if not isinstance(data, dict) or set(data) - {'targetId', 'id', 'entryId', 'context', 'files', 'revision', 'autoFiles'}:
        raise ValueError('참고할 책갈피를 다시 선택해 주세요.')
    sid, target, entry = data.get('id'), data.get('targetId'), data.get('entryId')
    try:
        valid = (sid != target and message_library._valid_pair(sid, entry)
                 and message_library._valid_pair(target, entry))
    except ValueError:
        valid = False
    if not valid or data.get('context', 'none') not in ('none', 'question', 'previous'):
        raise ValueError('다른 업무에 저장한 책갈피와 참고할 대화 범위를 확인해 주세요.')
    if type(data.get('autoFiles', False)) is not bool or data.get('autoFiles') and 'files' in data:
        raise ValueError(STALE)
    files = data.get('files', [])
    if (not isinstance(files, list) or len(files) > MAX_FILES
            or any(not isinstance(key, str) or not re.fullmatch('[0-9a-f]{32}', key) for key in files)
            or len(set(files)) != len(files)):
        raise ValueError('목록에서 참고할 파일을 최대 3개까지 선택해 주세요.')
    if 'revision' in data and (not isinstance(data['revision'], str)
                               or not re.fullmatch('[0-9a-f]{64}', data['revision'])):
        raise ValueError(STALE)


def _access(app, target, sid, entry):
    """Check visibility without hydrating either work or changing the selected session."""
    with app.lock:
        source = app._session_entry_locked(sid)
        destination = app._session_entry_locked(target)
        if any(item.get('kind', 'work') != 'work' for item in (source, destination)):
            raise ValueError('다른 업무에 저장한 책갈피만 참고할 수 있어요.')
        library = app.message_library
        if library.warning:
            raise ValueError(library.warning)
        marked = library._marks.get((sid, entry))
        if marked is None:
            raise ValueError(STALE)
        return source['title'], marked


def _question(rows, index):
    """Never infer a question by proximity, particularly for delayed background answers."""
    answer = rows[index]
    run = safe_run_id(answer.get('runId'))
    if not run or answer.get('workspaceDetached'):
        return None
    matches = [i for i, row in enumerate(rows) if row.get('role') == 'user' and row.get('runId') == run]
    if len(matches) != 1 or matches[0] >= index:
        return None
    question = rows[matches[0]]
    if question.get('workspaceDetached') or is_command(question['text'].strip()):
        return None
    return matches[0]


def _prose(question):
    # Previously inserted quotes can contain other works and file excerpts.
    # They are not part of the user's question, even when saved as display text.
    text = re.split(r'(?m)^[ \t]*(?:〔책갈피 참고〕|〔표 인용 )', question['text'], maxsplit=1)[0]
    return dict(question, text=text.rstrip())


def _previous(rows, question):
    # Require the immediately preceding foreground exchange to be complete.
    # Do not search past a failed request, a /clear or an unpaired reply.
    end = next((i for i in range(question - 1, -1, -1) if not rows[i].get('backgroundReply')), None)
    if end is None or rows[end]['role'] != 'assistant' or not rows[end]['text'].strip():
        return []
    start = _question(rows, end)
    if start is None:
        return []
    if any(row['role'] != 'assistant' or row.get('runId') != rows[end]['runId']
           for row in rows[start + 1:end] if not row.get('backgroundReply')):
        return []
    earlier = _prose(rows[start])
    return [earlier, rows[end]] if earlier['text'] else []


def _context(mode, question, previous):
    if mode == 'none':
        return '', False
    if not question or not question['text'].strip() or mode == 'previous' and not previous:
        raise ValueError('선택한 범위의 대화를 확인하지 못했어요. 참고할 범위를 다시 선택해 주세요.')
    if mode == 'question':
        return question['text'][:MAX_CONTEXT], len(question['text']) > MAX_CONTEXT
    # Share space among long turns after retaining short turns in full.
    labels = ('[이전 질문]\n', '[이전 답변]\n', '[책갈피 답변의 질문]\n')
    texts = [row['text'] for row in previous + [question]]
    budget = MAX_CONTEXT - sum(map(len, labels)) - 2 * (len(labels) - 1)
    cut = sum(map(len, texts)) > budget
    for count, i in enumerate(sorted(range(len(texts)), key=lambda i: len(texts[i]))):
        texts[i] = texts[i][:budget // (len(texts) - count)]
        budget -= len(texts[i])
    return '\n\n'.join(label + text for label, text in zip(labels, texts)), cut


def preview(app, data, *, prepared=None):
    """Resolve a bounded display snapshot. Only selected results can be prepared."""
    _validate(data)
    target, sid, entry = data['targetId'], data['id'], data['entryId']
    title, marked = _access(app, target, sid, entry)
    try:
        # Read one detached body per request. Questions and file evidence must
        # refer to the same revision, even when several files are selected.
        with app.lock:
            cold = app._session_entry_locked(sid).get('_historyUnloaded')
        snapshot = app.history.read_body({'id': sid, 'kind': 'work', 'runtimeProfile': 'work'}) if cold else None
        rows = snapshot['messages'] if cold else message_library._body(app, sid)
    except (ValueError, OSError, KeyError, TypeError, AttributeError, RecursionError) as exc:
        raise ValueError('책갈피의 원래 대화 기록을 읽지 못했어요.') from exc
    matches = [i for i, row in enumerate(rows) if row['entryId'] == entry]
    if len(matches) != 1:
        raise ValueError(STALE)
    index = matches[0]
    answer = rows[index]
    if answer['role'] != 'assistant' or not answer['text'].strip():
        raise ValueError(STALE)
    run = safe_run_id(answer.get('runId')) if not answer.get('workspaceDetached') else None
    position = _question(rows, index)
    original = rows[position] if position is not None else None
    question = _prose(original) if original else None
    can_question = bool(question and question['text'].strip())
    previous = _previous(rows, position) if can_question else []
    context, cut = _context(data.get('context', 'none'), question, previous)

    candidates = bookmark_files.candidates(app, sid, run, original, snapshot, entry) if run else {}
    files = [{'key': key, 'name': file['name'], 'kind': file['kind'],
              'origin': file.get('origin', file['kind']), 'auto': file.get('auto', False)}
             for key, file in candidates.items()]
    # Stable while toggling context and files. Excerpts are the current contents
    # read below, never part of a listing or a persistent copy of the source work.
    related = previous + ([question] if question else []) + [answer]
    identity = [target, sid, title, marked, run, [(r['entryId'], r['text']) for r in related], files]
    revision = hashlib.sha256(json.dumps(identity, ensure_ascii=False).encode()).hexdigest()
    if data.get('revision', revision) != revision:
        raise ValueError(STALE)

    selected = data.get('files', [])
    auto = data.get('autoFiles') is True
    if auto:
        # Prefer outputs recorded by the app over plausible answer links.
        selected = [row['key'] for row in files if row['auto']][:MAX_FILES]
    if any(key not in candidates for key in selected):
        raise ValueError('선택한 파일을 찾을 수 없어요. 책갈피에서 파일을 다시 선택해 주세요.')
    excerpts = []
    for key in selected:
        if _access(app, target, sid, entry) != (title, marked):
            raise ValueError(STALE)
        try:
            part = bookmark_files.excerpt(app, sid, candidates[key], snapshot)
        except ValueError:
            if not auto:
                raise
            # An unavailable optional file must not prevent importing an answer.
            next(row for row in files if row['key'] == key)['auto'] = False
            continue
        projection = {'key': key, 'name': part['name'], 'text': part['text'], 'truncated': part['truncated']}
        if part.get('deferred'):
            projection.update(deferred=True, digest=part['digest'], text=part['text'][:bookmark_files.PREVIEW_CHARS])
            if prepared is not None:
                prepared[key] = part
        excerpts.append(projection)
    if _access(app, target, sid, entry) != (title, marked):
        raise ValueError(STALE)
    return {'id': sid, 'entryId': entry, 'title': title, 'revision': revision,
            'answer': answer['text'][:MAX_ANSWER], 'context': context, 'canQuestion': can_question,
            'canPrevious': bool(previous), 'files': files, 'excerpts': excerpts,
            'truncated': cut or len(answer['text']) > MAX_ANSWER}


def prepare_files(app, data):
    """Freeze only checked output text into the receiving work's managed storage."""
    if (not isinstance(data, dict) or set(data) != {'targetId', 'selections'}
            or not isinstance(data['selections'], list) or not 1 <= len(data['selections']) <= 5):
        raise ValueError(STALE)
    target = data['targetId']
    requests = {}
    for item in data['selections']:
        if (not isinstance(item, dict) or set(item) != {'id', 'entryId', 'revision', 'files'}
                or not isinstance(item['files'], list) or not 1 <= len(item['files']) <= MAX_FILES):
            raise ValueError(STALE)
        keys = []
        for pick in item['files']:
            if (not isinstance(pick, dict) or set(pick) != {'key', 'digest'}
                    or not isinstance(pick['digest'], str) or not re.fullmatch('[0-9a-f]{64}', pick['digest'])):
                raise ValueError(STALE)
            keys.append(pick['key'])
        request = {**item, 'targetId': target, 'files': keys}
        _validate(request)
        pair = item['id'], item['entryId']
        if pair in requests:
            raise ValueError(STALE)
        requests[pair] = request, item['files']

    # No writes before every source has passed identity, trust and digest checks.
    pending = []
    with app.chat_io(target):
        for (sid, entry), (request, picks) in requests.items():
            parts = {}
            preview(app, request, prepared=parts)
            for pick in picks:
                key = pick['key']
                part = parts.get(key)
                if not part or part['digest'] != pick['digest']:
                    raise ValueError('결과 파일이 바뀌었어요. 파일을 다시 선택해 내용을 확인해 주세요.')
                pending.append((sid, entry, key, part))
        copies = []
        for sid, entry, key, part in pending:
            _access(app, target, sid, entry)
            payload = part['text'].encode('utf-8')
            # Keep the physical file name short even with deep Windows state paths.
            name = 'AX-ref-' + part['digest'][:16] + '.txt'
            saved = app.attachment_store.save(target, name, io.BytesIO(payload), len(payload))
            copies.append({'id': sid, 'entryId': entry, 'key': key, 'path': saved['path']})
        for pair in requests:
            _access(app, target, *pair)
    return {'copies': copies}


_QUOTE = '〔책갈피 참고〕\n'
_DRAFT = '〔AX 책갈피 초안〕\n'
_MISSING = '책갈피의 텍스트 사본이 없거나 변경됐어요. 해당 책갈피를 빼고 다시 가져와 주세요.'


def copy_paths(text, *, strict=False):
    """Find only the final structured reference block, even if the user quoted a previous one."""
    if not isinstance(text, str):
        return []
    draft, quote = text.rfind(_DRAFT), text.rfind(_QUOTE)
    if max(draft, quote) < 0:
        return []
    is_draft = draft > quote
    if is_draft:
        payload = text[draft + len(_DRAFT):]
    else:
        # A line containing only the marker is still valid ordinary prose.
        payload = text[quote + len(_QUOTE):].partition('\n')[2]
        if not payload.lstrip().startswith('['):
            return []
    try:
        block = json.loads(payload)
        refs = block['refs'] if is_draft else block
        if not isinstance(refs, list) or len(refs) > 5:
            raise ValueError
        paths = []
        for ref in refs:
            if not isinstance(ref, dict):
                raise ValueError
            files = ref.get('excerpts' if is_draft else '관련파일', [])
            if not isinstance(files, list) or len(files) > MAX_FILES:
                raise ValueError
            for item in files:
                if not isinstance(item, dict):
                    raise ValueError
                if is_draft and not item.get('deferred') and 'path' not in item:
                    continue
                path = item['path' if is_draft else '텍스트사본']
                if (not isinstance(path, str) or not Path(path).is_absolute()
                        or not re.fullmatch(r'AX-ref-[0-9a-f]{16}\.txt', Path(path).name)):
                    raise ValueError
                paths.append(path)
        return paths
    except (ValueError, RecursionError, TypeError, KeyError):
        if strict:
            raise ValueError(_MISSING) from None
        return []


def checked_copies(app, sid, text):
    paths = copy_paths(text, strict=True)
    if paths:
        try:
            owned = app.attachment_store.owned_paths(sid, paths)
            if set(owned) != set(paths):
                raise ValueError(STALE)
        except (OSError, ValueError, RuntimeError):
            raise ValueError(_MISSING) from None
    return paths
