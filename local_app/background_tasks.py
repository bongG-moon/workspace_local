"""Bounded native background-task evidence, independent of foreground turns.

The registry persists no command text, output file or result body. The bounded
temporary reply spool is deleted after correlation or connection close.
Task IDs belong to a CLI connection; native run IDs distinguish resumed tasks.
"""
from collections import OrderedDict
import hashlib
import json
import math
from pathlib import Path
import re
import threading
import time
import tempfile
import uuid

from .executions import safe_run_id
from .tool_activity import _text, action_for, target_for

MAX_TASKS = 80
MAX_TOOLS = 512
MAX_AGENTS = 24
MAX_AGENT_ACTIVITIES = 3
_AGENT_ACTIVITY_INTERVAL = .5
_AGENT_TOOLS = ('Agent', 'Task')
STATES = {'running', 'completed', 'error', 'cancelled', 'unknown'}
TERMINAL_STATES = {'completed', 'error', 'cancelled'}
_ID = re.compile(r'[A-Za-z0-9_.:-]{1,160}\Z')
_RECEIPT_ID = re.compile(r'[0-9a-f]{64}\Z')
_TERMINAL = {'completed': 'completed', 'failed': 'error', 'error': 'error',
             'stopped': 'cancelled', 'killed': 'cancelled', 'cancelled': 'cancelled', 'canceled': 'cancelled'}


class PendingNativeReply:
    """Temporary, bounded final text until a native result identifies its turn."""
    def __init__(self, run_id, directory=None):
        self.run_id, self.characters, self.rows, self.truncated = run_id, 0, 0, False
        self.tool_ids = set()
        self.temporary = tempfile.TemporaryDirectory(prefix='ax-background-reply-') if directory is None else None
        folder = Path(self.temporary.name if self.temporary else directory)
        folder.mkdir(parents=True, exist_ok=True)
        self.file = tempfile.SpooledTemporaryFile(max_size=256*1024, mode='w+b', dir=folder, prefix='reply-')

    def append(self, text, message_id=None, index=0, native_uuid=None):
        if not isinstance(text, str) or not text:
            return
        available = max(0, 500000-self.characters) if self.rows < 256 else 0
        self.truncated |= len(text) > available
        text = text[:available]
        if not text:
            return
        message_id = message_id if isinstance(message_id, str) and 0 < len(message_id) <= 200 else None
        index = index if type(index) is int and 0 <= index <= 65536 else 0
        row = {'text':text,'messageId':message_id,'index':index}
        if isinstance(native_uuid, str) and len(native_uuid) == 36:
            row['_nativeUuid'] = native_uuid
        self.file.write((json.dumps(row,
            ensure_ascii=False)+'\n').encode('utf-8', errors='replace'))
        self.characters += len(text)
        self.rows += 1

    def read(self):
        self.file.seek(0)
        for line in self.file:
            yield json.loads(line)
        if self.truncated:
            yield {'text':'답변이 길어 일부 내용을 생략했습니다. 원래 Claude 세션 기록에서 전체 답변을 확인할 수 있습니다.',
                   'messageId':None,'index':0}

    def close(self):
        self.file.close()
        if self.temporary:
            self.temporary.cleanup()


def _id(value):
    return value if isinstance(value, str) and _ID.fullmatch(value) else None


def _stamp(value):
    return type(value) in (int, float) and math.isfinite(value) and 0 <= value <= 1e12


def normalize_completion_receipt(value):
    if (not isinstance(value, dict) or not isinstance(value.get('id'), str)
            or not _RECEIPT_ID.fullmatch(value['id']) or type(value.get('seen')) is not bool):
        return None
    return {'id': value['id'], 'seen': value['seen']}


def completion_identity(row):
    """One identity for a task instance, independent of the current user turn."""
    return hashlib.sha256(json.dumps([row['connectionGeneration'], row['taskId'],
        row.get('nativeRunId'), float(row['startedAt'])], ensure_ascii=True).encode('ascii')).hexdigest()


def same_task_instance(left, right):
    return (left['connectionGeneration'] == right['connectionGeneration']
            and left['taskId'] == right['taskId'] and left['startedAt'] == right['startedAt']
            and not (left.get('nativeRunId') and right.get('nativeRunId')
                     and left['nativeRunId'] != right['nativeRunId']))


def _agent_rows(source, generation, disconnected):
    """Display-only delegation evidence. No prompt, tool input, output or receipt."""
    rows, seen = [], set()
    for row in source[:MAX_AGENTS] if isinstance(source, list) else ():
        if not isinstance(row, dict):
            continue
        origin = _id(row.get('connectionGeneration')) or generation
        task, tool = _id(row.get('taskId')), _id(row.get('toolUseId'))
        identifier = tool or task
        if (not origin or not identifier or (origin, identifier) in seen
                or row.get('type') != 'local_agent' or row.get('mode') not in ('foreground', 'background')
                or not isinstance(row.get('state'), str) or row['state'] not in STATES
                or not _stamp(row.get('startedAt')) or not _stamp(row.get('updatedAt'))):
            continue
        seen.add((origin, identifier))
        state = 'unknown' if disconnected and row['state'] == 'running' else row['state']
        actions = row.get('activities')
        clean = {'id': identifier, 'taskId': task, 'toolUseId': tool, 'type': 'local_agent',
                 'connectionGeneration': origin, 'mode': row['mode'], 'state': state,
                 'runId': safe_run_id(row.get('runId')), 'nativeRunId': _id(row.get('nativeRunId')),
                 'description': _text(row.get('description')), 'agentType': _text(row.get('agentType'))[:64],
                 'startedAt': row['startedAt'], 'updatedAt': row['updatedAt'], 'activities': []}
        for action in actions[-MAX_AGENT_ACTIVITIES:] if isinstance(actions, list) else ():
            if isinstance(action, dict) and _stamp(action.get('at')):
                label = _text(action.get('label'))
                if label:
                    clean['activities'].append({'at': action['at'], 'label': label})
        if state != 'running' and _stamp(row.get('finishedAt')):
            clean['finishedAt'] = max(clean['startedAt'], row['finishedAt'])
        rows.append(clean)
    return rows


def normalize_snapshot(value, *, disconnected=False):
    if not isinstance(value, dict):
        return {'revision': 0, 'connectionGeneration': '', 'tasks': [], 'limited': False}
    generation = _id(value.get('connectionGeneration')) or ''
    revision = value.get('revision')
    revision = revision if type(revision) is int and 0 <= revision < 2 ** 53 else 0
    rows, seen = [], set()
    source = value.get('tasks')
    for row in source[:MAX_TASKS] if isinstance(source, list) else ():
        row_generation = _id(row.get('connectionGeneration')) or generation if isinstance(row, dict) else generation
        key = (row_generation, row.get('taskId')) if isinstance(row, dict) else None
        if (not isinstance(row, dict) or not _id(row.get('taskId')) or key in seen
                or row.get('state') not in STATES or not _stamp(row.get('startedAt'))
                or not _stamp(row.get('updatedAt'))):
            continue
        seen.add(key)
        state = 'unknown' if disconnected and row['state'] == 'running' else row['state']
        clean = {'id': row['taskId'], 'taskId': row['taskId'], 'runId': safe_run_id(row.get('runId')),
                 'toolUseId': _id(row.get('toolUseId')), 'nativeRunId': _id(row.get('nativeRunId')),
                 'type': _id(row.get('type')) or 'unknown', 'description': _text(row.get('description')),
                 'state': state, 'startedAt': row['startedAt'], 'updatedAt': row['updatedAt'],
                 'source': row.get('source') if row.get('source') in {'native-task', 'tool-result', 'native-snapshot'} else 'native-task',
                 'connectionGeneration': row_generation}
        if state != 'running' and _stamp(row.get('finishedAt')):
            clean['finishedAt'] = max(clean['startedAt'], row['finishedAt'])
        if state == 'running' and row.get('stopStatus') in ('pending', 'unconfirmed'):
            clean['stopStatus'] = row['stopStatus']
        receipt = normalize_completion_receipt(row.get('completionReceipt'))
        if state in TERMINAL_STATES and receipt:
            clean['completionReceipt'] = receipt
        rows.append(clean)
    result = {'revision': revision, 'connectionGeneration': generation, 'tasks': rows,
              'limited': value.get('limited') is True or isinstance(source, list) and len(source) > MAX_TASKS}
    agents = _agent_rows(value.get('agents'), generation, disconnected)
    if agents:
        result['agents'] = agents
    return result


def normalize_unread_counts(value):
    """Fixed-size index metadata; identities stay in the conversation body."""
    empty = {'completed': 0, 'error': 0, 'cancelled': 0}
    if (not isinstance(value, dict) or set(value) != set(empty)
            or any(type(value[key]) is not int or not 0 <= value[key] <= MAX_TASKS for key in empty)
            or sum(value.values()) > MAX_TASKS):
        return empty
    return {key: value[key] for key in empty}


def completion_unread(value):
    counts = {'completed': 0, 'error': 0, 'cancelled': 0}
    for row in normalize_snapshot(value)['tasks']:
        if row.get('completionReceipt', {}).get('seen') is False:
            counts[row['state']] += 1
    return counts


def preserve_completion_receipts(previous, current):
    """Native snapshots never grant or revoke the app-owned read acknowledgement."""
    before = {(row['connectionGeneration'], row['taskId']): row for row in previous['tasks']}
    for row in current['tasks']:
        row.pop('completionReceipt', None)
        old = before.get((row['connectionGeneration'], row['taskId']))
        if (old and row['state'] in TERMINAL_STATES and same_task_instance(old, row)
                and old.get('completionReceipt')):
            row['completionReceipt'] = dict(old['completionReceipt'])


def terminal_transitions(previous, current):
    """Return only observed live task endings, never restored terminal rows.

    A task ID can be reused by the CLI. The connection, start timestamp and
    native run (when known on both sides) must still identify the same task.
    Disappearance/disconnection is unknown, not evidence of completion.
    """
    generation = current['connectionGeneration']
    before = {(row['connectionGeneration'], row['taskId']): row for row in previous['tasks']}
    for row in current['tasks']:
        old = before.get((generation, row['taskId']))
        if (row['connectionGeneration'] != generation or row['state'] not in TERMINAL_STATES
                or old is None or old['state'] not in {'running', 'unknown'}
                or not same_task_instance(old, row)):
            continue
        yield row


class BackgroundTaskRegistry:
    def __init__(self, emit, *, clock=time.time, generation=None):
        self.emit, self.clock = emit, clock
        self.generation = _id(generation) or uuid.uuid4().hex
        self.lock = threading.RLock()
        self.rows, self.tools, self.foreground = OrderedDict(), OrderedDict(), OrderedDict()
        # Separate projection: waiting on Agent must never keep a bridge alive,
        # capture its next reply, enable stop_task or trigger a background alert.
        self.agents = OrderedDict()
        self._activity_sent = -math.inf
        self.revision, self.limited, self.closed = 0, False, False
        self.overflow_active = False
        self._active_cache = False
        self._snapshot_cache = normalize_snapshot({'connectionGeneration': self.generation})

    def snapshot(self):
        # The server may call this while holding app.lock. Never acquire a
        # registry lock here: the native reader publishes into that same app.
        value = self._snapshot_cache
        snapshot = {**value, 'tasks': [dict(row) for row in value['tasks']]}
        if 'agents' in value:
            snapshot['agents'] = [{**row, 'activities': [dict(action) for action in row['activities']]}
                                  for row in value['agents']]
        return snapshot

    @property
    def active(self):
        return not self.closed and self._active_cache

    def request_stop(self, generation, task_id, token, send):
        """Keep the live identity check and the single targeted write together.

        Caller owns no application lock. The reader may publish a terminal
        event before the control ACK, so never wait for that ACK in this lock.
        """
        with self.lock:
            row = self.rows.get(_id(task_id))
            if (self.closed or generation != self.generation or not row
                    or row['state'] != 'running' or row.get('stopStatus')
                    or row['type'] != 'local_bash' or completion_identity(row) != token):
                raise ValueError('선택한 작업의 실행 상태가 바뀌었습니다. 작업 목록을 확인해 주세요.')
            send()
            if self.rows.get(task_id) is row:
                row['stopStatus'] = 'pending'
                self._publish()

    def stop_unconfirmed(self, task_id, token):
        with self.lock:
            row = self.rows.get(task_id)
            if (not self.closed and row and row['state'] == 'running'
                    and row.get('stopStatus') == 'pending' and completion_identity(row) == token):
                row['stopStatus'] = 'unconfirmed'
                self._publish()

    def _publish(self):
        self.revision += 1
        self._snapshot_cache = normalize_snapshot({'revision': self.revision, 'connectionGeneration': self.generation,
            'tasks': list(self.rows.values()), 'agents': list(self.agents.values()), 'limited': self.limited})
        try:
            self.emit(self.snapshot())
        except Exception:
            pass  # Display evidence must never stop the native reader.

    def _remember(self, mapping, key, value):
        mapping[key] = value
        while len(mapping) > MAX_TOOLS:
            mapping.popitem(last=False)

    def _native_agent(self, task_id):
        return next((a for a in self.agents.values() if a['taskId'] == task_id), None) if task_id else None

    def _child_owner(self, item, snapshot_runs=None):
        """A nested task may start while a later user turn is active."""
        parent_id = _id(item.get('parent_task_id'))
        parent = self._native_agent(parent_id) or self.rows.get(parent_id)
        if (not parent or parent_id == item.get('task_id') or parent['type'] != 'local_agent'
                or parent['connectionGeneration'] != self.generation or parent['state'] != 'running'
                or not parent['runId']):
            return None, None
        # Snapshot entries are unordered. Don't inherit a previous incarnation
        # of a parent that is itself being replaced in this same snapshot.
        if snapshot_runs is not None and parent['nativeRunId'] and snapshot_runs.get(parent_id) not in (
                None, parent['nativeRunId']):
            return None, None
        tool_id = _id(item.get('tool_use_id'))
        tool = self.tools.get(tool_id)
        if tool and (not tool['parent'] or tool['parent'] != parent['toolUseId']
                     or tool['runId'] != parent['runId']):
            return None, None
        return parent['runId'], tool_id

    def _agent(self, tool_id, *, task_id=None, run_id=None, native_run=None, mode='foreground',
               description=None, agent_type=None, state='running', new_run=False):
        """Match only explicit identifiers; descriptions and event order are not identities."""
        tool_id, task_id, native_run = _id(tool_id), _id(task_id), _id(native_run)
        if self.closed or not (tool_id or task_id):
            return False
        tool = self.tools.get(tool_id)
        if tool and tool['tool'] not in _AGENT_TOOLS:
            return False
        row = self.agents.get(tool_id)
        native = self._native_agent(task_id)
        if native and native_run and native['nativeRunId'] and native_run != native['nativeRunId']:
            if not new_run or native_run < native['nativeRunId']:
                return False
            if native is row:
                row = None
            del self.agents[native['id']]
            native = None
        if native:
            if tool_id and native['toolUseId'] and native['toolUseId'] != tool_id:
                return False
            if not row:
                row = native
            elif row is not native and not native['toolUseId']:
                # A snapshot without the tool ID can precede the matching receipt.
                del self.agents[native['id']]
                row['startedAt'] = min(row['startedAt'], native['startedAt'])
        if row and (row['state'] in TERMINAL_STATES or task_id and row['taskId'] not in (None, task_id)
                    or mode == 'foreground' and row['mode'] == 'background'):
            return False
        if row is None and len(self.agents) >= MAX_AGENTS:
            key = next((key for key, item in self.agents.items() if item['state'] != 'running'), None)
            if key is None:
                return False
            self.agents.pop(key)
        now = self.clock()
        if row:
            tool_id = tool_id or row['toolUseId']
            task_id = task_id or row['taskId']
        previous = row or {}
        identifier = tool_id or task_id
        updated = {'id': identifier, 'type': 'local_agent', 'connectionGeneration': self.generation,
                   'toolUseId': tool_id, 'taskId': task_id, 'mode': mode, 'state': state,
                   'nativeRunId': native_run or previous.get('nativeRunId'),
                   'runId': previous.get('runId') or (tool['runId'] if tool else safe_run_id(run_id)),
                   'description': previous.get('description') or _text(description),
                   'agentType': previous.get('agentType') or _text(agent_type)[:64] or (tool or {}).get('agentType', ''),
                   'startedAt': previous.get('startedAt', now), 'updatedAt': previous.get('updatedAt', now),
                   'activities': previous.get('activities', [])}
        if state != 'running':
            updated['finishedAt'] = previous.get('finishedAt', now)
        if updated == row:
            return False
        if row and row['id'] != identifier:
            del self.agents[row['id']]
        updated['updatedAt'] = now
        self.agents[identifier] = updated
        return True

    def _activity(self, agent, name, inputs, *, progress=False):
        if not agent or agent['state'] != 'running' or not isinstance(name, str):
            return
        # Paths are basenames only. Never copy a shell command, shell
        # description, search pattern or the contents of a file to this log.
        target = target_for(name, inputs) if name in ('Read', 'Write', 'Edit', 'MultiEdit',
                                                      'NotebookEdit', 'Glob', 'Grep') else ''
        action = action_for(name)
        # Some runtimes end a child with a generic progress marker. It is
        # neither a new tool execution nor evidence of what the agent did.
        if action == '도구 호출' and (progress or agent['activities']):
            return
        label = _text((target + ' ' if target else '') + action)
        now = self.clock()
        actions = agent['activities']
        if not label or actions and actions[-1]['label'] == label and now - actions[-1]['at'] < 1:
            return
        # CLI may report last_tool_name just before or after the corresponding
        # child tool_use. Prefer one detailed activity to two copies of a read.
        if actions and now - actions[-1]['at'] < 1:
            if progress and actions[-1]['label'].endswith(action):
                return
            if not progress and actions[-1].get('_progress') and actions[-1]['label'] == action:
                actions.pop()
        actions.append({'at': now, 'label': label, '_progress': progress})
        del actions[:-MAX_AGENT_ACTIVITIES]
        agent['updatedAt'] = now
        # Publish the first tool per agent promptly, coalesce bursts thereafter.
        # Any terminal or lifecycle transition flushes the most recent activity.
        if len(actions) == 1 or now - self._activity_sent >= _AGENT_ACTIVITY_INTERVAL:
            self._activity_sent = now
            self._publish()

    def finish_turn(self, run_id, *, cancelled=False):
        """No terminal tool receipt means uncertain, never a fabricated success."""
        if not safe_run_id(run_id):
            return
        with self.lock:
            if self.closed:
                return
            changed = False
            for row in self.agents.values():
                if row['mode'] == 'foreground' and row['state'] == 'running' and row['runId'] == run_id:
                    row.update(state='cancelled' if cancelled else 'unknown', updatedAt=self.clock())
                    if cancelled:
                        row['finishedAt'] = row['updatedAt']
                    changed = True
            if changed:
                self._publish()

    def request(self, block, run_id, *, parent=None):
        if (self.closed or not isinstance(block, dict) or not _id(block.get('id'))
                or not isinstance(block.get('name'), str) or not 0 < len(block['name']) <= 160
                or not isinstance(block.get('input'), dict) or run_id is not None and not safe_run_id(run_id)
                or parent is not None and not _id(parent)):
            return
        with self.lock:
            identifier = block['id']
            if self.closed or identifier in self.tools:
                return
            if parent:
                agent = self.agents.get(parent)
                workflow = self.tools.get(parent)
                if agent and agent['toolUseId'] == parent and agent['state'] == 'running':
                    run_id = agent['runId']
                elif not (run_id and workflow and workflow['tool'] == 'Workflow' and not workflow['finished']
                          and workflow['runId'] == run_id):
                    return
                if parent in self.tools:
                    self.tools.move_to_end(parent)
            self._remember(self.tools, identifier, {'runId': run_id, 'tool': block.get('name'),
                'description': '' if parent and block['name'] not in _AGENT_TOOLS
                               else _text(block['input'].get('description')),
                'parent': parent,
                'background': block['input'].get('run_in_background') is True, 'finished': False})
            if block.get('name') in _AGENT_TOOLS:
                self.tools[identifier]['agentType'] = _text(block['input'].get('subagent_type'))[:64]
                if self.tools[identifier]['background']:
                    # Await a launch receipt or task_started. A command's intent
                    # alone cannot prove an asynchronous launch or its identity.
                    return
                if self._agent(identifier, description=block['input'].get('description'),
                               agent_type=block['input'].get('subagent_type')):
                    self._publish()
            elif parent:
                self._activity(agent, block['name'], block['input'])

    def attribute_tools(self, identifiers, run_id):
        if not safe_run_id(run_id):
            return
        with self.lock:
            changed = False
            for identifier in identifiers:
                tool = self.tools.get(identifier)
                if tool and tool.get('runId') is None:
                    tool['runId'] = run_id
                agent = self.agents.get(identifier)
                if agent and agent['runId'] is None:
                    agent['runId'] = run_id
                    changed = True
                for row in self.rows.values():
                    if row.get('toolUseId') == identifier and row.get('runId') is None:
                        row['runId'] = run_id
                        changed = True
            if changed:
                self._publish()

    def _upsert(self, task_id, *, run_id=None, tool_id=None, native_run=None, task_type=None, agent_type=None,
                description=None, state='running', source='native-task', new_run=False, parented=False):
        if not _id(task_id) or self.closed:
            return False
        old = self.rows.get(task_id)
        native_run = _id(native_run)
        # An abbreviated background snapshot can precede the promotion patch.
        # Preserve the original request while its foreground evidence exists.
        pending = self.foreground.get(task_id) if source == 'native-snapshot' else None
        if (pending and pending['task_type'] == 'local_agent' and task_type in (None, 'local_agent')
                and (not native_run or pending['run_id'] in (None, native_run))
                and (not tool_id or pending['tool_use_id'] in (None, tool_id))):
            task_type = 'local_agent'
            native_run = native_run or pending['run_id']
            tool_id = tool_id or pending['tool_use_id']
            run_id = pending['_runId']
            description = description or pending['description']
        if old:
            if native_run and old.get('nativeRunId') and native_run != old['nativeRunId']:
                if not new_run or native_run < old['nativeRunId']:
                    return False
                old = None
            elif old['type'] == 'local_agent' and old['toolUseId'] and _id(tool_id) and old['toolUseId'] != tool_id:
                return False
            elif old['state'] in {'completed', 'error', 'cancelled'}:
                # Late progress or duplicate starts cannot resurrect a finished run.
                return False
        if old is None and len(self.rows) >= MAX_TASKS:
            removable = next((key for key, row in self.rows.items() if row['state'] != 'running'), None)
            if removable is None:
                was_limited = self.limited
                self.limited = self.overflow_active = self._active_cache = True
                if not was_limited:
                    self._publish()
                return False
            self.rows.pop(removable)
        tool = self.tools.get(_id(tool_id), {})
        now = self.clock()
        row = dict(old or {'id': task_id, 'taskId': task_id,
            'runId': tool.get('runId') or safe_run_id(run_id), 'toolUseId': _id(tool_id),
            'nativeRunId': native_run, 'type': _id(task_type) or 'unknown',
            'description': _text(description) or tool.get('description', ''), 'state': state,
            'startedAt': now, 'updatedAt': now, 'source': source,
            'connectionGeneration': self.generation})
        # Enrich an early snapshot from its correlated native tool receipt.
        if parented and not row.get('runId') and safe_run_id(run_id):
            row['runId'] = run_id
        if not row.get('toolUseId') and _id(tool_id):
            row['toolUseId'] = tool_id
            if tool.get('runId'):
                row['runId'] = tool['runId']
        if not row.get('nativeRunId') and native_run:
            row['nativeRunId'] = native_run
        if _id(task_type) and row['type'] == 'unknown':
            row['type'] = task_type
        if _text(description):
            row['description'] = _text(description)
        row['state'] = state
        if state != 'running':
            row['finishedAt'] = now
            if state in TERMINAL_STATES:
                row.pop('stopStatus', None)
        else:
            row.pop('finishedAt', None)
        # Repeated progress doesn't grow the transcript or emit a heartbeat.
        changed = old is None or any(row.get(key) != old.get(key) for key in row if key != 'updatedAt')
        if changed:
            row['updatedAt'] = now
            self.rows[task_id] = row
            if row['type'] == 'local_agent':
                self.foreground.pop(task_id, None)
                self._agent(row['toolUseId'], task_id=task_id, run_id=row['runId'],
                            native_run=row['nativeRunId'], mode='background', agent_type=agent_type,
                            description=row['description'], state=row['state'], new_run=new_run)
            self._active_cache = self.overflow_active or any(item['state'] == 'running' for item in self.rows.values())
        return changed

    def result(self, block, native, *, parent=None, metadata=None):
        if self.closed or not isinstance(block, dict):
            return
        with self.lock:
            tool = self.tools.get(_id(block.get('tool_use_id')))
            if self.closed or not tool or tool['parent'] != parent or tool['finished']:
                return
            if not isinstance(native, dict):
                if native is not None or tool['tool'] not in _AGENT_TOOLS:
                    return
                native = {}  # Legacy synchronous tool_result without structured metadata.
            tool['finished'] = True
            skipped = (metadata is not None and (not isinstance(metadata, dict) or 'non_execution_kind' in metadata
                       or isinstance(metadata.get('remedy'), dict) and metadata['remedy'].get('kind') == 'staged_for_review'))
            failed = (block.get('is_error') is not None and block.get('is_error') is not False
                      or any(native.get(key) for key in ('error', 'is_error', 'failed')))
            cancelled = any(native.get(key) for key in ('staged', 'cancelled', 'canceled', 'interrupted'))
            if tool['tool'] in _AGENT_TOOLS:
                status = native.get('status')
                if skipped or failed or cancelled or status != 'async_launched' or not _id(native.get('agentId')):
                    state = _TERMINAL.get(status) if isinstance(status, str) else None
                    if cancelled or state == 'cancelled':
                        state = 'cancelled'
                    elif failed:
                        state = 'error'
                    elif skipped:
                        state = 'unknown'
                    elif not state:
                        state = 'unknown' if tool['background'] or status else 'completed'
                    if self._agent(block['tool_use_id'], task_id=native.get('agentId'), state=state,
                                   description=tool['description']):
                        row = self.agents[block['tool_use_id']]
                        if state in TERMINAL_STATES and row['taskId']:
                            self.foreground.pop(row['taskId'], None)
                        self._publish()
                    return
            if skipped or failed or cancelled:
                return
            identifier, kind = None, None
            if tool['tool'] in {'Bash', 'PowerShell'}:
                identifier = native.get('backgroundTaskId') or native.get('background_task_id')
                kind = 'local_bash'
            elif tool['tool'] == 'Monitor':
                identifier, kind = native.get('taskId'), 'local_bash'
            elif tool['tool'] in _AGENT_TOOLS:
                identifier, kind = native.get('agentId'), 'local_agent'
            elif tool['tool'] == 'Workflow' and native.get('status') == 'async_launched':
                identifier, kind = native.get('taskId'), 'local_workflow'
            if self._upsert(identifier, run_id=tool['runId'], tool_id=block['tool_use_id'],
                            task_type=kind, description=tool['description'], source='tool-result'):
                self.foreground.pop(identifier, None)
                self._publish()

    def handle(self, data, *, run_id=None):
        if self.closed or not isinstance(data, dict) or data.get('isReplay') or data.get('type') != 'system':
            return
        subtype, task_id = data.get('subtype'), _id(data.get('task_id'))
        with self.lock:
            if self.closed:
                return
            if subtype == 'background_tasks_changed':
                values = data.get('tasks')
                if not isinstance(values, list) or len(values) > MAX_TOOLS:
                    return
                # An invalid/incomplete snapshot cannot clear live protections.
                if any(not isinstance(row, dict) or not _id(row.get('task_id')) for row in values):
                    return
                present, changed = set(), False
                self.overflow_active = False
                snapshot_runs = {item['task_id']: _id(item.get('run_id')) for item in values}
                for item in values:
                    if item.get('ambient') is True:
                        continue
                    identifier = item['task_id']; present.add(identifier)
                    parented = item.get('parent_task_id') is not None
                    owner, tool_id = self._child_owner(item, snapshot_runs) if parented else (None, item.get('tool_use_id'))
                    changed |= self._upsert(identifier, native_run=item.get('run_id'), run_id=owner, parented=parented,
                        tool_id=tool_id if item.get('task_type') == 'local_agent' else None,
                        task_type=item.get('task_type'), description=item.get('description'),
                        source='native-snapshot', new_run=True, agent_type=item.get('subagent_type'))
                for identifier, row in list(self.rows.items()):
                    if row['state'] == 'running' and identifier not in present:
                        changed |= self._upsert(identifier, state='unknown')
                # A complete snapshot also resolves overflow protection even
                # when all retained rows were already terminal (no row edit).
                self._active_cache = self.overflow_active or any(row['state'] == 'running' for row in self.rows.values())
                if changed:
                    self._publish()
                return
            if not task_id or subtype not in {'task_started', 'task_updated', 'task_progress', 'task_notification'}:
                return
            old = self.rows.get(task_id)
            if data.get('ambient') is True:
                return
            parented = subtype == 'task_started' and data.get('parent_task_id') is not None
            if parented:
                run_id, tool_id = self._child_owner(data)
                data = {**data, 'tool_use_id': tool_id}
            patch = data.get('patch') if isinstance(data.get('patch'), dict) else {}
            pending = self.foreground.get(task_id)
            if pending:
                native, incoming = pending['run_id'], _id(data.get('run_id'))
                if native and incoming and native != incoming:
                    if subtype != 'task_started' or incoming < native:
                        return
                elif pending['tool_use_id'] and _id(data.get('tool_use_id')) and pending['tool_use_id'] != data['tool_use_id']:
                    return
            if subtype == 'task_started' and (data.get('is_backgrounded') is False
                    or data.get('task_type') in {'local_agent', 'local_workflow'} and data.get('is_backgrounded') is not True):
                agent = self._native_agent(task_id)
                if (agent and (agent['state'] in TERMINAL_STATES or agent['mode'] == 'background')
                        and not (agent['nativeRunId'] and (_id(data.get('run_id')) or '') > agent['nativeRunId'])):
                    return
                self._remember(self.foreground, task_id, {'_runId': safe_run_id(run_id),
                    'run_id': _id(data.get('run_id')), 'tool_use_id': _id(data.get('tool_use_id')),
                    'task_type': _id(data.get('task_type')), 'description': _text(data.get('description'))})
                if data.get('task_type') == 'local_agent' and self._agent(data.get('tool_use_id'),
                        task_id=task_id, run_id=run_id, native_run=data.get('run_id'),
                        description=data.get('description'), agent_type=data.get('subagent_type'), new_run=True):
                    self._publish()
                return
            status = data.get('status') if subtype == 'task_notification' else patch.get('status')
            state = _TERMINAL.get(status) if isinstance(status, str) else None
            if subtype == 'task_progress':
                name = data.get('last_tool_name')
                agent = self._native_agent(task_id)
                if (agent and name and (not agent['nativeRunId'] or data.get('run_id') in (None, agent['nativeRunId']))
                        and (not agent['toolUseId'] or data.get('tool_use_id') in (None, agent['toolUseId']))):
                    self._activity(agent, name, {}, progress=True)
            if subtype == 'task_updated' and patch.get('is_backgrounded') is True and task_id in self.foreground:
                data = {**self.foreground.pop(task_id), **data}
                run_id = data.get('_runId')  # An unowned promotion cannot belong to the current turn by default.
                old = self.rows.get(task_id)
            elif subtype != 'task_started' and old is None:
                if pending and state:
                    self.foreground.pop(task_id)
                    if pending['task_type'] == 'local_agent' and self._agent(pending['tool_use_id'],
                            task_id=task_id, run_id=pending['_runId'], native_run=pending['run_id'],
                            description=pending['description'], state=state):
                        self._publish()
                return  # Never assign a late, orphan completion to a new request.
            if subtype == 'task_notification' and state is None:
                return
            if subtype == 'task_updated' and state is None and patch.get('is_backgrounded') is not True and old is None:
                return
            if self._upsert(task_id, run_id=run_id, tool_id=data.get('tool_use_id'),
                    native_run=data.get('run_id'), task_type=data.get('task_type'),
                    description=patch.get('description') or data.get('description'), agent_type=data.get('subagent_type'),
                    state=state or 'running', new_run=subtype == 'task_started', parented=parented):
                self._publish()

    def origin_run(self, native_run):
        if not _id(native_run):
            return None
        with self.lock:
            return next((row['runId'] for row in self.rows.values() if row.get('nativeRunId') == native_run), None)

    def disconnect(self):
        with self.lock:
            changed = False
            for task_id, row in list(self.rows.items()):
                if row['state'] == 'running':
                    changed |= self._upsert(task_id, state='unknown')
            for row in self.agents.values():
                if row['state'] == 'running':
                    row.update(state='unknown', updatedAt=self.clock())
                    changed = True
            self.closed = True
            self.tools.clear(); self.foreground.clear(); self.overflow_active = False
            self._active_cache = False
            if changed:
                self._publish()
