"""Small index + bounded per-conversation UI mirror; the CLI owns its transcript.

Legacy history is retained, and migrated only on the next normal save. No auth,
permissions, requests, events or trust decision is persisted here.
"""
import hashlib
import json
import math
import os
from pathlib import Path
import time
import uuid
import threading

from .context_usage import normalize_snapshot
from .executions import normalize_executions, safe_run_id
from .tool_activity import normalize_activities
from .background_tasks import normalize_snapshot as normalize_background_tasks
from .background_tasks import completion_unread, normalize_unread_counts

KEYS = ('id','title','workspace','created','updated','pinned','sessionId','kind','runtimeProfile')
MAX_SESSIONS = 500
MAX_ARCHIVED_SESSIONS = 10000
MAX_STORED_SESSIONS = MAX_SESSIONS + MAX_ARCHIVED_SESSIONS
MAX_ARTIFACTS = 100
INDEX_METADATA = ('lastRunId', 'pendingRunId', 'artifactObservation', 'branch', 'importedConfigRoot', 'choice', 'verification', 'resultReceipt', 'titleSource', 'titleRevision', 'lastActivityAt', 'backgroundUnread', 'workspaceRecovery')


def last_activity_at(item):
    """A bounded display timestamp; old indexes need no transcript scan."""
    for key in ('lastActivityAt', 'updated', 'created'):
        value = item.get(key)
        if type(value) in (int, float) and math.isfinite(value) and 0 <= value < 1e12:
            return value
    return 0


def normalize_artifact_observation(value):
    """Persist scan coverage only, never its paths or private folder inventory."""
    if not isinstance(value, dict) or type(value.get('limited')) is not bool:
        return None
    if value.get('scope') not in {'workspace-bounded-depth', 'workspace-top-two-levels'}:
        return None
    result = {'limited': value['limited'], 'scope': value['scope']}
    if value.get('attribution') == 'tool':
        result['attribution'] = 'tool'
    for key, maximum in (('errors', 10000), ('scanned', 2000), ('maxDepth', 8), ('retainedLimit', MAX_ARTIFACTS)):
        number = value.get(key)
        if number is not None:
            if type(number) is not int or not 0 <= number <= maximum:
                return None
            result[key] = number
    return result


def normalize_result_receipt(value):
    """Small, durable display cursor; legacy history does not imply unread work."""
    if not isinstance(value, dict):
        return None
    revision, seen = value.get('revision'), value.get('seenRevision')
    run_id = safe_run_id(value.get('runId'))
    if (type(revision) is not int or not 0 < revision <= 9007199254740991
            or type(seen) is not int or not 0 <= seen <= revision or run_id is None):
        return None
    return {'revision': revision, 'seenRevision': seen, 'runId': run_id}


def safe(path):
    for part in (path, *path.parents):
        if part.is_symlink() or (part.exists() and getattr(part.lstat(), 'st_file_attributes', 0) & 0x400):
            raise ValueError('연결된 기록 경로는 사용하지 않습니다.')
    return path


def read(path, limit):
    with safe(path).open('rb') as stream:
        before = os.fstat(stream.fileno())
        if before.st_size < 0 or before.st_size > limit:
            raise ValueError('기록의 확인 범위를 초과했습니다.')
        # BufferedReader can allocate the whole requested bound up front. A
        # tiny index must not reserve 16 MiB just because that is its limit.
        raw = stream.read(min(before.st_size + 1, limit + 1))
        after = os.fstat(stream.fileno())
        if (len(raw) != before.st_size or after.st_size != before.st_size
                or after.st_mtime_ns != before.st_mtime_ns):
            raise ValueError('읽는 동안 기록이 변경되어 원본을 보존했습니다. 다시 시도해 주세요.')
    return json.loads(raw.decode('utf-8-sig'))


def normalize_run_timing(value, run_id):
    """Optional completed-request evidence, never inferred from old messages."""
    if (not isinstance(value, dict) or safe_run_id(run_id) is None
            or value.get('runId') != run_id or not isinstance(value.get('status'), str)
            or value['status'] not in {'done', 'stopped', 'error'}):
        return None
    for key in ('startedAt', 'finishedAt'):
        stamp = value.get(key)
        if type(stamp) not in (int, float) or not math.isfinite(stamp) or not 0 < stamp < 1e12:
            return None
    elapsed = value.get('durationMs')
    if type(elapsed) is not int or not 0 <= elapsed < 1e12:
        return None
    # Wall clocks may change during a request. The duration is measured by the
    # live monotonic clock, so do not derive or validate it by subtracting dates.
    return {key: value[key] for key in ('runId', 'startedAt', 'finishedAt', 'durationMs', 'status')}


def retain_run_timings(messages, removed):
    """Keep one timing while any part of that bounded request is still visible."""
    for old in removed:
        if not isinstance(old, dict):
            continue
        timing = normalize_run_timing(old.get('runTiming'), old.get('runId'))
        if timing is None:
            continue
        same_run = [message for message in messages if message.get('runId') == timing['runId']]
        if same_run and not any(normalize_run_timing(message.get('runTiming'), timing['runId']) for message in same_run):
            same_run[-1]['runTiming'] = timing


def entry_id(sid, index, message):
    """Keep old UI mirrors addressable without migrating every file on startup.

    For legacy rows only, the session, original position and displayed content
    identify the entry until the next normal save persists its ID. Never use
    the CLI's stream ID: several final responses can share that ID.
    """
    identifier = message.get('entryId')
    if (isinstance(identifier, str) and len(identifier) == 32
            and all(c in '0123456789abcdef' for c in identifier)):
        return identifier
    digest = hashlib.sha256(f"{sid}/{index}/{message['role']}/".encode())
    digest.update(message['text'][:100000].encode('utf-8'))
    return digest.hexdigest()[:32]


def current_compaction(item, marker=None):
    """Display evidence belongs to one completed run of one native work session."""
    if marker is None:
        marker = item.get('contextCompaction')
    if not isinstance(marker, dict) or item.get('kind', 'work') != 'work':
        return None
    session = item.get('sessionId')
    run = safe_run_id(item.get('lastRunId'))
    if (not run or not isinstance(session, str) or not 0 < len(session) <= 160
            or item.get('state') not in {None, 'idle', 'done'} or item.get('pendingRunId')
            or marker.get('runId') != run or marker.get('sessionId') != session):
        return None
    return {'runId': run, 'sessionId': session, **({'auto': True} if marker.get('auto') is True else {})}


def row(item):
    sid = str(uuid.UUID(item['id']))
    if sid != item['id']:
        raise ValueError('대화 ID를 확인하지 못했습니다.')
    result = {key:item.get(key) for key in KEYS}
    result['kind'] = item.get('kind', 'work')
    result['runtimeProfile'] = item.get('runtimeProfile', 'chat-v1' if result['kind'] == 'chat' else 'work')
    if result['kind'] not in {'chat', 'work'} or result['runtimeProfile'] != ('chat-v1' if result['kind'] == 'chat' else 'work'):
        raise ValueError('대화 종류와 실행 범위를 확인하지 못했습니다.')
    if result['kind'] == 'work':
        # Legacy names, even "새 업무", have no evidence of how they were chosen.
        # They stay protected. Only creation explicitly grants automatic naming.
        if item.get('titleSource') in ('default', 'manual', 'generated', 'imported', 'branch'):
            result['titleSource'] = item['titleSource']
        revision = item.get('titleRevision')
        if type(revision) is int and 0 <= revision <= 9007199254740991:
            result['titleRevision'] = revision
    for key, maximum in (('title',200),('workspace',8192)):
        if not isinstance(result[key], str) or len(result[key]) > maximum:
            raise ValueError('대화 정보의 형식을 확인해 주세요.')
    if type(result['created']) not in (float,int) or not math.isfinite(result['created']):
        raise ValueError('대화 시각을 확인하지 못했습니다.')
    result['updated'] = item.get('updated', result['created'])
    if type(result['updated']) not in (float, int) or not math.isfinite(result['updated']):
        result['updated'] = result['created']
    result['lastActivityAt'] = last_activity_at(item)
    result['pinned'] = item.get('pinned') is True
    if result['sessionId'] is not None:
        # Opaque CLI metadata, never a filename or executable argument here.
        # The bridge separately validates an ID before attempting --resume.
        if not isinstance(result['sessionId'], str) or len(result['sessionId']) > 160:
            result['sessionId'] = None
    if not isinstance(item.get('messages'), list):
        raise ValueError('대화 기록 형식을 확인하지 못했습니다.')
    messages = []
    identities = set()
    for index, message in enumerate(item['messages'][-150:], max(0, len(item['messages']) - 150)):
        if not isinstance(message, dict) or message.get('role') not in {'user','assistant'} or not isinstance(message.get('text'),str):
            raise ValueError('대화 메시지를 확인하지 못했습니다.')
        identifier = entry_id(sid, index, message)
        if identifier in identities:
            raise ValueError('대화 메시지 위치를 확인하지 못했습니다.')
        identities.add(identifier)
        clean = {'role':message['role'], 'text':message['text'][:100000], 'entryId':identifier}
        if message.get('workspaceDetached') is True:
            clean['workspaceDetached'] = True
        if message['role'] == 'assistant' and message.get('backgroundReply') is True:
            clean['backgroundReply'] = True
        elif message['role'] == 'assistant' and '_nativeUuid' in message:
            from .session_import import session_uuid
            try:
                clean['_nativeUuid'] = session_uuid(message['_nativeUuid'])
            except ValueError:
                pass
        created_at = message.get('createdAt')
        if type(created_at) in (int, float) and math.isfinite(created_at) and 0 < created_at < 1e12:
            clean['createdAt'] = created_at
        if message.get('source') == 'claude':
            clean['source'] = 'claude'
        if '_handoffPromptDigest' in message and message['role'] == 'user':
            digest = message['_handoffPromptDigest']
            if isinstance(digest, str) and len(digest) == 64 and all(c in '0123456789abcdef' for c in digest):
                clean['_handoffPromptDigest'] = digest
        fingerprint = message.get('_syncContentHash')
        if (message['role'] == 'user' and isinstance(fingerprint, str) and fingerprint.startswith('v2:')
                and len(fingerprint) == 67 and all(c in '0123456789abcdef' for c in fingerprint[3:])):
            clean['_syncContentHash'] = fingerprint
        run_id = safe_run_id(message.get('runId'))
        if run_id is not None:
            clean['runId'] = run_id
            timing = normalize_run_timing(message.get('runTiming'), run_id)
            if timing is not None:
                clean['runTiming'] = timing
        if message.get('role') == 'user' and isinstance(message.get('files'),list):
            clean['files'] = [value[:4096] for value in message['files'][:12] if isinstance(value,str)]
        if message.get('role') == 'user' and isinstance(message.get('attachmentReads'), list):
            clean['attachmentReads'] = [{key: str(value.get(key, ''))[:1000] for key in ('name', 'status', 'message')}
                                       for value in message['attachmentReads'][:12] if isinstance(value, dict)]
        if (message.get('role') == 'user' and isinstance(message.get('requestId'), str)
                and len(message['requestId']) == 32 and all(c in '0123456789abcdef' for c in message['requestId'])):
            clean['requestId'] = message['requestId']
        messages.append(clean)
    def size(message):
        return len(message['text']) + sum(len(value) for value in message.get('files', []))
    total = sum(size(m) for m in messages)
    removed = item['messages'][:-150]
    while len(messages) > 1 and total > 500000:
        previous = messages.pop(0)
        total -= size(previous)
        removed.append(previous)
    retain_run_timings(messages, removed)
    result['messages'] = messages
    if 'handoff' in item and result['kind'] == 'work':
        from .task_handoff import normalize_handoff
        result['handoff'] = normalize_handoff(item['handoff'])
    if result['kind'] == 'work':
        if item.get('contextCriticalNoticeShown') is True:
            result['contextCriticalNoticeShown'] = result['contextNoticeShown'] = True
        elif item.get('contextNoticeShown') is True:
            result['contextNoticeShown'] = True
    artifacts = []
    for artifact in (item.get('artifacts') or [])[-MAX_ARTIFACTS:]:
        if (not isinstance(artifact, dict) or artifact.get('change') not in {'created', 'modified', 'deleted'}
                or artifact.get('attribution') == 'observed'):
            continue
        if any(not isinstance(artifact.get(key), str) or len(artifact[key]) > maximum
               for key, maximum in (('path', 4096), ('name', 1024), ('runId', 64))):
            continue
        observed = artifact.get('observedAt')
        if type(observed) not in (int, float) or not math.isfinite(observed):
            continue
        artifacts.append({key: artifact[key] for key in ('path', 'name', 'change', 'runId', 'observedAt')} |
                         ({'attribution': artifact['attribution']} if artifact.get('attribution') in {'tool', 'confirmed'} else {}) |
                         {'size': artifact.get('size') if type(artifact.get('size')) is int and artifact['size'] >= 0 else None})
        counts = artifact.get('lineCounts')
        if (isinstance(counts, dict) and set(counts) == {'added', 'removed'}
                and all(type(n) is int and 0 <= n <= 128 for n in counts.values())):
            artifacts[-1]['lineCounts'] = dict(counts)
    result['artifacts'] = artifacts
    observation = normalize_artifact_observation(item.get('artifactObservation'))
    if observation is not None:
        result['artifactObservation'] = observation
    result['executions'] = normalize_executions(item.get('executions'))
    result['toolActivity'] = normalize_activities(item.get('toolActivity'))
    background = normalize_background_tasks(item.get('backgroundTaskState'))
    if background['tasks'] or background.get('agents') or background['limited']:
        result['backgroundTaskState'] = background
    # Sidebar counts remain available in the lazy index. Per-task identities,
    # descriptions and read flags stay solely in the authoritative body.
    if item.get('_historyUnloaded') and item.get('_historyIndexOnly'):
        result['backgroundUnread'] = normalize_unread_counts(item.get('backgroundUnread'))
    elif 'backgroundTaskState' in item:
        result['backgroundUnread'] = completion_unread(background)
    elif 'backgroundUnread' in item:
        result['backgroundUnread'] = normalize_unread_counts(item['backgroundUnread'])
    last_run = item.get('lastRunId')
    result['lastRunId'] = last_run if isinstance(last_run, str) and len(last_run) <= 64 else None
    # Persist only a display marker, never an instruction to retry a request.
    # Completion/stop/error clears it, including snapshots written on shutdown.
    state = item.get('state')
    timer = item.get('_runTimer')
    live_request = isinstance(timer, dict) and timer.get('runId') == last_run and safe_run_id(last_run)
    pending_run = (last_run if live_request and state in {'starting', 'running', 'stopping', 'approval', 'question'}
                   else item.get('pendingRunId') if state not in {'done', 'error', 'stopped'} else None)
    if safe_run_id(pending_run) and pending_run == last_run:
        result['pendingRunId'] = pending_run
    receipt = normalize_result_receipt(item.get('resultReceipt'))
    if receipt is not None:
        result['resultReceipt'] = receipt
    context = normalize_snapshot(item.get('contextUsage'))
    if context is not None and result['kind'] == 'work' and result['sessionId']:
        result['contextUsage'] = context
    elif item.get('_contextInvalidated') is True and result['kind'] == 'work' and result['sessionId']:
        # A model change can leave the last assistant row in the transcript unchanged.
        result['_contextInvalidated'] = True
    compaction = current_compaction(item)
    if compaction:
        result['contextCompaction'] = compaction
    if 'branch' in item:
        from .conversation_fork import normalize_branch
        result['branch'] = normalize_branch(item['branch'])
    if 'workspaceRecovery' in item:
        from .workspace_recovery import normalize as normalize_recovery
        result['workspaceRecovery'] = normalize_recovery(item['workspaceRecovery'], item['workspace'])
    imported = item.get('importedConfigRoot')
    if isinstance(imported, str) and 0 < len(imported) <= 8192 and Path(imported).is_absolute():
        result['importedConfigRoot'] = imported
    # A display-only business question may survive a restart. It never restores
    # trust, pending tool permission, or permission-mode overrides.
    if isinstance(item.get('choice'), dict):
        from .choices import normalize
        try:
            result['choice'] = normalize(item['choice'])
        except (ValueError, TypeError):
            pass
    verification = item.get('verification')
    if isinstance(verification, dict) and verification.get('state') in {'checking', 'needs-review', 'unverified'}:
        state = verification['state'] if verification['state'] != 'checking' else 'unverified'
        result['verification'] = {'state': state, 'message': '이전 요청의 결과 확인 상태입니다. 연결 종료 후 추가 확인은 수행되지 않았습니다.'}
    return result


class HistoryStore:
    def __init__(self, root: Path):
        self.root = root
        self.warning = None
        self.migrate = False
        self.index_bytes = None
        self.index_entries = {}
        self.write_lock = threading.RLock()

    @staticmethod
    def compact(item):
        """Keep navigation/attention metadata, release dormant conversation bodies."""
        item['_artifactCount'] = len(item.get('artifacts', []))
        item.pop('messages', None)
        item.pop('handoff', None)
        item.pop('artifacts', None)
        item.pop('executions', None)
        item.pop('toolActivity', None)
        item['_historyUnloaded'] = True
        return item

    def read_body(self, item):
        """Validate one detached body. No cache insert, warning or LRU mutation."""
        sid = str(uuid.UUID(item['id']))
        value = row(read(self.root/'history-sessions'/(sid+'.json'), 8*1024*1024))
        if value['id'] != sid:
            raise ValueError('대화 파일과 목록이 다릅니다.')
        if (value['kind'] != item.get('kind', 'work')
                or value['runtimeProfile'] != item.get('runtimeProfile', 'work')):
            raise ValueError('대화 종류가 저장 목록과 달라 연결하지 않았습니다.')
        return value

    def hydrate(self, item):
        if not item.get('_historyUnloaded'):
            return
        try:
            value = self.read_body(item)
            if item.pop('_historyIndexOnly', False):
                # Bodies are authoritative if a crash happened between the body
                # and index atomic writes. Do not override live metadata on LRU
                # reloads, which never carry this startup-only marker.
                item.update({key: value[key] for key in KEYS})
                for key in ('contextUsage', 'contextCompaction', '_contextInvalidated'):
                    if key in value:
                        item[key] = value[key]
                for key in INDEX_METADATA:
                    if key in value:
                        item[key] = value[key]
                    else:
                        item.pop(key, None)
            item.pop('_historyMetadataPending', None)
            for key in ('contextNoticeShown', 'contextCriticalNoticeShown'):
                if value.get(key):
                    item[key] = True
            item['messages'] = value['messages']
            if 'handoff' in value:
                item['handoff'] = value['handoff']
            item['artifacts'] = value['artifacts']
            item['executions'] = normalize_executions(value['executions'], interrupted=True)
            item['toolActivity'] = normalize_activities(value['toolActivity'], interrupted=True)
            # A restored transcript is evidence of past activity, not a live child.
            item['backgroundTaskState'] = normalize_background_tasks(value.get('backgroundTaskState'), disconnected=True)
            item.pop('_historyUnloaded', None)
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
            self.warning = '대화 기록을 다시 읽지 못해 원본을 보존했습니다. 앱을 다시 열어 기록 위치를 확인해 주세요.'
            raise ValueError(self.warning) from exc

    def complete_folder_metadata(self, items, workspace):
        """Older indexes omitted fork ancestry. Read each affected body once, on demand."""
        folder = os.path.normcase(os.path.normpath(workspace))
        for item in items:
            if (item.get('_historyMetadataPending') and item.get('kind') == 'work'
                    and os.path.normcase(os.path.normpath(item['workspace'])) == folder):
                self.hydrate(item)
                self.compact(item)
                # Include the recovered metadata when the new task's index is saved.
                self.index_entries.pop(item['id'], None)

    def load(self, *, lazy=False):
        index = self.root/'history-index.json'
        legacy = self.root/'history.json'
        result = []
        try:
            if safe(index).exists():
                obj = read(index, 16*1024*1024)
                if not isinstance(obj, dict) or obj.get('schemaVersion') not in (1, 2) or not isinstance(obj.get('sessions'),list) or len(obj['sessions']) > MAX_STORED_SESSIONS:
                    raise ValueError('기록 목록을 확인하지 못했습니다.')
                seen = set()
                cached_entries = {}
                for entry in obj['sessions']:
                    sid = str(uuid.UUID(entry['id']))
                    if sid in seen or sid != entry['id']:
                        raise ValueError('중복된 대화 식별자입니다.')
                    seen.add(sid)
                    if lazy:
                        # Validate bounded navigation metadata, not whole bodies.
                        # The original per-session file is validated on access.
                        item = row(dict(entry, messages=[]))
                        item['_artifactCount'] = entry.get('artifactCount', 0)
                        if type(item['_artifactCount']) is not int or not 0 <= item['_artifactCount'] <= MAX_ARTIFACTS:
                            raise ValueError('결과물 수를 확인하지 못했습니다.')
                        if obj['schemaVersion'] == 1 or entry.get('metadataComplete') is not True:
                            item['_historyMetadataPending'] = True
                        item.pop('messages', None)
                        item.pop('artifacts', None)
                        item.pop('executions', None)
                        item.pop('toolActivity', None)
                        item['_historyUnloaded'] = item['_historySaved'] = True
                        item['_historyIndexOnly'] = True
                        cached_entries[sid] = {key: item[key] for key in (*KEYS, *INDEX_METADATA) if key in item} | {
                            'artifactCount': item['_artifactCount'],
                            'metadataComplete': not item.get('_historyMetadataPending', False)}
                        result.append(item)
                        continue
                    item = row(read(self.root/'history-sessions'/(sid+'.json'), 8*1024*1024))
                    if item['id'] != sid:
                        raise ValueError('대화 파일과 목록이 다릅니다.')
                    item['executions'] = normalize_executions(item['executions'], interrupted=True)
                    item['toolActivity'] = normalize_activities(item['toolActivity'], interrupted=True)
                    result.append(item)
                if lazy and obj['schemaVersion'] == 2:
                    self.index_entries = cached_entries
                    # A loaded index does not need to be reserialized on the
                    # first streamed body event unless metadata actually changed.
                    self.index_bytes = b''
            elif safe(legacy).exists():
                old = read(legacy, 80*1024*1024)
                if not isinstance(old, list) or len(old) > MAX_SESSIONS:
                    raise ValueError('기존 기록 형식을 확인하지 못했습니다.')
                result = [row(item) for item in old]
                for item in result:
                    item['executions'] = normalize_executions(item['executions'], interrupted=True)
                    item['toolActivity'] = normalize_activities(item['toolActivity'], interrupted=True)
                self.migrate = True
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            # Do not overwrite a damaged index or silently destroy its entries.
            self.warning = '일부 대화 기록을 확인하지 못해 원본을 보존했습니다. 현재 앱의 새 대화 기록 저장은 중지되어 있습니다. Claude 원본 기록은 별개입니다.'
        return result

    def _write(self, target, data):
        safe(target)
        safe(target.parent).mkdir(parents=True, exist_ok=True)
        temp = safe(target.with_name(target.name+'.'+uuid.uuid4().hex+'.tmp'))
        try:
            with temp.open('xb') as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            # Windows scanners can briefly open a freshly written JSON file
            # without delete sharing. Retry only the same atomic replacement,
            # never the write or a user action. Normal saves do not wait.
            for delay in (.01, .025, .05, None):
                safe(target)
                try:
                    temp.replace(target)
                    break
                except OSError as exc:
                    if delay is None or getattr(exc, 'winerror', None) not in {5, 32, 33}:
                        raise
                    time.sleep(delay)
        finally:
            temp.unlink(missing_ok=True)

    def save(self, items, changed_id=None):
        with self.write_lock:
            self._save(items, changed_id)

    def save_progress(self, value, current):
        """Write an immutable display snapshot, without changing index metadata."""
        payload = json.dumps(value, ensure_ascii=False, allow_nan=False).encode('utf-8')
        with self.write_lock:
            if self.warning or not current():
                return False
            self._write(self.root/'history-sessions'/(value['id']+'.json'), payload)
            return True

    def _save(self, items, changed_id=None):
        if self.warning:
            return
        items = list(items)
        if len(items) > MAX_STORED_SESSIONS:
            raise ValueError('보관 기록의 안전한 처리 한도에 도달했습니다. 기존 기록은 삭제하지 않았습니다.')
        # Only the changed conversation is normalized/serialized on each event.
        for item in items:
            if item.get('_historyUnloaded'):
                # Its validated body remains on disk. Metadata is unchanged until
                # LocalApp.get hydrates it before a user mutation.
                continue
            if self.migrate or changed_id is None or item['id'] == changed_id:
                value = row(item)
                payload = json.dumps(value, ensure_ascii=False, allow_nan=False).encode('utf-8')
                self._write(self.root/'history-sessions'/(value['id']+'.json'), payload)
        entries = {}
        for item in items:
            if (changed_id is not None and item['id'] != changed_id
                    and item['id'] in self.index_entries and not self.migrate):
                entries[item['id']] = self.index_entries[item['id']]
                continue
            # row() strips runtime trust, credentials and live permission state.
            summary = row(dict(item, messages=[], artifacts=[], executions=[], toolActivity=[]))
            entry = {key: summary[key] for key in (*KEYS, *INDEX_METADATA) if key in summary}
            entry['artifactCount'] = item.get('_artifactCount', 0) if item.get('_historyUnloaded') else len(item.get('artifacts', []))
            entry['metadataComplete'] = not item.get('_historyMetadataPending', False)
            entries[item['id']] = entry
        if entries != self.index_entries or self.index_bytes is None:
            index = {'schemaVersion': 2, 'sessions': list(entries.values())}
            payload = json.dumps(index, ensure_ascii=False, allow_nan=False).encode('utf-8')
            if len(payload) > 16 * 1024 * 1024:
                raise ValueError('목록 정보의 안전한 보관 범위를 초과했습니다. 기존 목록은 보존했습니다.')
            if payload != self.index_bytes:
                self._write(self.root/'history-index.json', payload)
                self.index_bytes = payload
            self.index_entries = entries
        self.migrate = False
