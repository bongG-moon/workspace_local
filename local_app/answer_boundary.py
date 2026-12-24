"""Bind a completed AX answer to an exact Claude transcript record, read-only.

The CLI cuts at a transcript UUID, not a model message ID or an AX entry ID.
Keep only compact per-record fingerprints while tracing the active parent chain.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
from typing import NamedTuple

from .session_import import session_uuid
from .windows_paths import workspace_path

_UNCERTAIN = '선택한 답변과 일치하는 Claude 기록을 하나로 확인하지 못했어요.'
_INVALID = 'Claude 대화의 기록 순서나 업무 폴더를 확인하지 못했어요.'


def _digest(text):
    return hashlib.sha256(text.encode('utf-8')).digest()


class _Node(NamedTuple):
    uid: str
    parent: str | None
    kind: str
    parts: tuple = ()
    fingerprint: bytes | None = None


def _project(row, prefix, folder):
    role = row.get('type')
    if role == 'conversation_reset':
        raise ValueError(_INVALID)
    if role not in ('assistant', 'user') and not row.get('uuid'):
        return None
    uid = session_uuid(row.get('uuid'))
    parent = row.get('parentUuid')
    if parent is not None:
        parent = session_uuid(parent)
    if role not in ('assistant', 'user'):
        # Retain structural links (e.g. attachment metadata), never their data.
        return _Node(uid, parent, 'link')
    cwd = row.get('cwd')
    if not isinstance(cwd, str) or os.path.normcase(cwd) != folder:
        return _Node(uid, parent, 'invalid')
    if any(row.get(k) for k in ('isReplay', 'isMeta', 'isSidechain', 'isCompactSummary', 'parent_tool_use_id',
                                'parentToolUseId', 'isApiErrorMessage', 'error', 'is_error')):
        return _Node(uid, parent, 'barrier')
    message = row.get('message')
    if not isinstance(message, dict) or message.get('role', role) != role:
        return _Node(uid, parent, 'invalid')
    content = message.get('content')
    if isinstance(content, str):
        content = [{'type': 'text', 'text': content}]
    if not isinstance(content, list) or not all(isinstance(b, dict) for b in content):
        return _Node(uid, parent, 'invalid')
    blocks = [b.get('text') for b in content if b.get('type') == 'text']
    if not all(isinstance(t, str) for t in blocks):
        return _Node(uid, parent, 'invalid')
    if role == 'user':
        if content and all(b.get('type') == 'tool_result' for b in content):
            return _Node(uid, parent, 'step')
        if len(blocks) != 1 or len(content) != 1:
            return _Node(uid, parent, 'barrier')
        if re.match(r'^\s*(?:/(?:clear|reset|new)(?:\s|$)|<command-name>/(?:clear|reset|new)</command-name>)', blocks[0], re.I):
            return _Node(uid, parent, 'invalid')
        if blocks[0].lstrip().startswith(('<task-notification>', '<local-command-', '<command-name>',
                                         '<system-reminder>')):
            return _Node(uid, parent, 'barrier')
        return _Node(uid, parent, 'user', (_digest(blocks[0]),))
    parts = tuple(_digest(t) for t in blocks if t)
    if (not parts or message.get('stop_reason') not in (None, 'end_turn', 'stop_sequence')
            or any(b.get('type') in ('tool_use', 'server_tool_use') for b in content)):
        return _Node(uid, parent, 'step', parts)
    return _Node(uid, parent, 'answer', parts, prefix.digest())


def _check_detached_answers(rows, chain, legacy_exchange):
    """A repeated turn before a compaction or rewind can be the old AX turn.

    Track just the matching prompt lineage, including across tool calls. A
    matching terminal answer outside the live chain defeats uniqueness even
    when only one occurrence is still reachable from the current leaf.
    """
    prompts, answers = legacy_exchange
    active = {node.uid for node in chain}
    matching = set()
    for node in rows:
        if node.kind == 'user':
            if node.parts[0] in prompts:
                matching.add(node.uid)
        elif node.kind in ('link', 'step', 'answer') and node.parent in matching:
            if (node.kind == 'answer' and node.uid not in active
                    and answers[-len(node.parts):] == node.parts):
                raise ValueError(_UNCERTAIN)
            matching.add(node.uid)


def _turns(reader, source_id, workspace, *, legacy_exchange=None):
    folder = Path(workspace)
    if (not folder.is_absolute() or str(folder).startswith(('\\\\', '//'))
            or not workspace_path(folder).is_dir()):
        raise ValueError(_INVALID)
    name = os.path.normcase(str(folder))
    path, sid, deadline = reader._locate(source_id)
    rows, skipped, _ = reader._records(path, sid, deadline, project=lambda r, h: _project(r, h, name))
    if skipped or len({row.uid for row in rows}) != len(rows):
        raise ValueError(_INVALID)
    leaf = next((row.uid for row in reversed(rows) if row.kind != 'link'), None)
    chain = []
    # The prefix digest must cover every ancestor. Also reject a cycle, a
    # forward reference or a missing parent instead of accepting a short tail.
    for node in reversed(rows):
        if node.uid != leaf:
            continue
        if node.kind == 'invalid':
            raise ValueError(_INVALID)
        chain.append(node)
        leaf = node.parent
        if leaf is None:
            break
    if leaf:
        raise ValueError(_INVALID)
    if legacy_exchange is not None and len(chain) < len(rows):
        _check_detached_answers(rows, chain, legacy_exchange)
    # Tool results use role=user but belong to the same request. A valid
    # boundary must be the final text record, never an earlier progress update.
    question = end = None
    answers = []
    for row in reversed(chain):
        if row.kind == 'link':
            continue
        if row.kind in ('user', 'barrier'):
            if question and end:
                yield question, tuple(answers), end
            question = row.parts[0] if row.kind == 'user' else None
            answers = []
            end = None
        else:
            answers.extend(row.parts)
            end = row if row.kind == 'answer' else None
    if question and end:
        yield question, tuple(answers), end


def _prompts(row):
    if row.get('_handoffPromptDigest'):
        return (bytes.fromhex(row['_handoffPromptDigest']),)
    if row.get('files'):
        # AX sent the path list in the prompt. Do not open or stat old files.
        paths = json.dumps(row['files'], ensure_ascii=False)
        return tuple(_digest(row['text'] + '\n\n' + label + '\n' + paths) for label in (
            '사용자가 선택한 원본 파일 경로(JSON):', '사용자가 선택한 원본 파일·폴더 경로(JSON):'))
    return (_digest(row['text']),)


def _ax_turns(messages, entry_id):
    foreground = [row for row in messages if not row.get('backgroundReply')]
    matches = [i for i, row in enumerate(foreground) if row.get('entryId') == entry_id]
    if len(matches) != 1:
        raise ValueError(_UNCERTAIN)
    index = matches[0]
    selected = foreground[index]
    run = selected.get('runId')
    if (not run or selected.get('role') != 'assistant' or not selected['text'].strip()
            or selected.get('pending') or selected.get('interrupted')
            or any(row.get('runId') == run for row in foreground[index + 1:])):
        raise ValueError(_UNCERTAIN)
    questions = [i for i, row in enumerate(foreground) if row.get('role') == 'user']
    turns, position = [], None
    for start, stop in zip(questions, questions[1:] + [len(foreground)]):
        prompt, answers = foreground[start], foreground[start + 1:stop]
        if start < index < stop:
            if (index != stop - 1 or prompt.get('runId') != run
                    or any(row.get('runId') != run for row in answers)):
                raise ValueError(_UNCERTAIN)
            position = len(turns)
        turns.append((_prompts(prompt), tuple(_digest(row['text']) for row in answers)))
    if position is None:
        raise ValueError(_UNCERTAIN)
    uid = session_uuid(selected['_nativeUuid']) if '_nativeUuid' in selected else None
    return turns, position, uid


def resolve_answer(reader, source_id, workspace, messages, entry_id, *, with_fingerprint=False,
                   prompt_digests=None):
    """Resolve a persisted native UUID or an unambiguous historical exchange."""
    app, selected, uid = _ax_turns(messages, entry_id)
    native = list(_turns(reader, source_id, workspace, legacy_exchange=None if uid else app[selected]))

    def matches(i, j):
        questions, answers = app[i]
        question, reply, end = native[j]
        return question in questions and answers == reply

    choices = [j for j, (_, _, end) in enumerate(native)
               if (uid is None or end.uid == uid) and matches(selected, j)]
    if not uid and len(choices) < app.count(app[selected]):
        raise ValueError(_UNCERTAIN)
    if not uid and len(choices) > 1:
        # A repeated exchange is safe only with a distinct matching neighbour.
        # Never choose the newest occurrence or infer an offset from list sizes.
        neighbours = [d for d in (-1, 1) if 0 <= selected + d < len(app)
                      and app[selected + d] != app[selected] and app[selected + d][1]]
        choices = [j for j in choices if neighbours and all(
            0 <= j + d < len(native) and matches(selected + d, j + d) for d in neighbours)]
    if len(choices) != 1:
        raise ValueError(_UNCERTAIN)
    cut = choices[0]
    if not uid:
        # Check *all* matching exchanges across gaps such as /context or a
        # missing turn. A later duplicate cannot precede a known later answer.
        # Index only retained AX exchanges; the transcript can be much larger.
        bounds = {(q, reply): None for prompts, reply in app for q in prompts}
        for j, (q, reply, _) in enumerate(native):
            key = q, reply
            if key in bounds:
                prior = bounds[key]
                bounds[key] = (prior[0] if prior else j, j)
        for i, (prompts, reply) in enumerate(app):
            spans = [bounds[q, reply] for q in prompts if bounds[q, reply]]
            if spans and (i < selected and min(s[0] for s in spans) >= cut
                          or i > selected and max(s[1] for s in spans) <= cut):
                raise ValueError(_UNCERTAIN)
    if prompt_digests is not None:
        # Preserve reconciliation evidence for wrapped AX prompts, without
        # copying file access, paths or private handoff bodies into the child.
        retained = {native[i][0] for i in range(cut + 1)}
        for row in messages:
            if row.get('entryId') == entry_id:
                break
            if row.get('role') == 'user' and (row.get('files') or row.get('_handoffPromptDigest')):
                hits = [digest for digest in _prompts(row) if digest in retained]
                if len(hits) == 1 and row.get('entryId'):
                    prompt_digests[row['entryId']] = hits[0].hex()
    end = native[cut][2]
    return (end.uid, end.fingerprint.hex()) if with_fingerprint else end.uid


def verify_boundary(reader, source_id, workspace, native_uuid):
    """Revalidate a saved point, allowing only subsequent appended turns."""
    uid = session_uuid(native_uuid)
    for _, _, end in _turns(reader, source_id, workspace):
        if end.uid == uid:
            return end.fingerprint.hex()
    raise ValueError(_UNCERTAIN)
