"""Isolated real-app background protocol metadata; never saves prompts or output.

Run: python -X utf8 -B scripts/test-lab/trace-workspace-background.py --state <new-test-state>
Launches the original server/main and only wraps the native bridge read/write
boundaries. Creates background-protocol.jsonl in that state folder, max 2 MiB.
"""
import json
from pathlib import Path
import re
import sys
import threading
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from local_app.bridge import ClaudeSession
from local_app.server import main


def install(state):
    state = state.resolve()
    if state.exists():
        raise ValueError('The trace wrapper requires a new isolated --state directory.')
    state.mkdir(parents=True)
    path = state / 'background-protocol.jsonl'
    lock, size = threading.Lock(), 0
    original_handle, original_write = ClaudeSession.handle, ClaudeSession._write

    def record(bridge, direction, data):
        nonlocal size
        if not isinstance(data, dict) or data.get('type') not in {'user','assistant','result','system','stream_event'}:
            return
        if data.get('type') == 'stream_event' and (data.get('event') or {}).get('type') != 'message_start':
            return
        row = {'time':time.time(), 'direction':direction, 'type':data.get('type'),
               'keys':sorted(data)[:80], 'appRunId':getattr(bridge,'_tool_activity_run_id',None),
               'currentUserUuid':getattr(bridge,'_turn_message_uuid',None),
               'busy':bridge.busy, 'backgroundLatch':bridge._native_reply_background}
        for key in ('subtype','uuid','session_id','parent_tool_use_id','user_message_uuid',
                    'task_id','run_id','tool_use_id','task_type','is_backgrounded','isReplay','isSynthetic'):
            value = data.get(key)
            if type(value) in (str,bool) and (type(value) is bool or len(value) <= 160):
                row[key] = value
        if isinstance(data.get('user_message_uuids'), list):
            row['user_message_uuids'] = [x for x in data['user_message_uuids'][:32] if isinstance(x,str) and len(x)<=160]
        if isinstance(data.get('origin'),dict):
            row['origin'] = {key:value for key,value in data['origin'].items()
                if key in {'kind','subkind','runId','taskId','fireReason'} and isinstance(value,str) and len(value)<=160}
        message = data.get('message')
        if isinstance(message,dict):
            row['messageKeys'] = sorted(message)[:80]
            row['messageId'] = message.get('id')
            blocks = message.get('content')
            row['contentKinds'] = ([block.get('type') for block in blocks[:40] if isinstance(block,dict)]
                if isinstance(blocks,list) else type(blocks).__name__)
            texts = ([block.get('text','') for block in blocks[:40] if isinstance(block,dict) and block.get('type')=='text']
                if isinstance(blocks,list) else [blocks] if isinstance(blocks,str) else [])
            # Retain only IDs from the native injected notification envelope,
            # never its summary, output file, command, prompt or result body.
            row['taskNotificationEnvelope'] = any('<task-notification>' in text for text in texts if isinstance(text,str))
            if row['taskNotificationEnvelope']:
                row['envelopeTaskIds'] = [m for text in texts if isinstance(text,str)
                    for m in re.findall(r'<task-id>([A-Za-z0-9_.:-]{1,160})</task-id>', text[:8192])][:8]
        native = data.get('tool_use_result')
        if isinstance(native,dict):
            row['nativeResultKeys'] = sorted(native)[:60]
        raw = (json.dumps(row,ensure_ascii=False,separators=(',',':'))+'\n').encode('utf-8')
        with lock:
            if size + len(raw) > 2*1024*1024:
                return
            with path.open('ab') as out:
                out.write(raw)
            size += len(raw)

    def handle(bridge, data):
        record(bridge,'in',data)
        return original_handle(bridge,data)
    def write(bridge, data):
        record(bridge,'out',data)
        return original_write(bridge,data)
    ClaudeSession.handle, ClaudeSession._write = handle, write


if __name__ == '__main__':
    if '--state' not in sys.argv or sys.argv.index('--state') + 1 >= len(sys.argv):
        raise ValueError('Specify --state with a new test-only directory.')
    install(Path(sys.argv[sys.argv.index('--state')+1]))
    main()
