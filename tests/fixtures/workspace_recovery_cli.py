"""Recovery protocol fixture; no Claude, network or tool execution."""
import json
from pathlib import Path
import sys
import uuid

root = Path.cwd()
config_path = root / 'recovery-fixture.json'
config = json.loads(config_path.read_text()) if config_path.exists() else {}
native = next((arg.split('=', 1)[1] for arg in sys.argv if arg.startswith('--resume=')), str(uuid.uuid4()))
if config.get('wrongId'):
    native = str(uuid.uuid4())


def emit(value):
    print(json.dumps(value), flush=True)


def init():
    data = {'type': 'system', 'subtype': 'init', 'session_id': native,
            'model': 'fixture', 'permissionMode': 'manual', 'tools': [], 'cwd': str(root)}
    if 'cwd' in config:
        data['cwd'] = config['cwd']
    if config.get('omitCwd'):
        data.pop('cwd')
    emit(data)


for raw in sys.stdin.buffer:
    data = json.loads(raw)
    with (root / 'recovery-wire.jsonl').open('a') as stream:
        stream.write(json.dumps(data) + '\n')
    if data['type'] == 'user':
        if config.get('lateInit'):
            init()
        emit({'type': 'result', 'session_id': native, 'is_error': False, 'result': 'fixture complete'})
    elif data['type'] == 'control_request':
        request = data['request']['subtype']
        body = {}
        if request == 'initialize':
            if not config.get('lateInit'):
                init()
            body = {'models': [], 'commands': [], 'current_permission_mode': 'manual'}
        elif request == 'mcp_status':
            body = {'mcpServers': []}
        emit({'type': 'control_response', 'response': {'subtype': 'success',
              'request_id': data['request_id'], 'response': body}})
