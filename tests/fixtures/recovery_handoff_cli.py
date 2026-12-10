"""Local protocol fixture: fresh summaries and missing native transcript resumes."""
import json
import os
from pathlib import Path
import sys
import uuid

root = Path(os.environ['CLAUDE_CONFIG_DIR'])
root.mkdir(parents=True, exist_ok=True)
arg = lambda prefix: next((value[len(prefix):] for value in sys.argv if value.startswith(prefix)), None)
resume = arg('--resume=')
if sys.argv[sys.argv.index('--output-format') + 1] == 'json':
    request = sys.stdin.buffer.read().decode('utf-8')
    with (root / 'summary-calls.jsonl').open('a', encoding='utf-8') as stream:
        stream.write(json.dumps({'args': sys.argv[1:], 'input': request, 'cwd': str(Path.cwd())}) + '\n')
    if resume:
        raise SystemExit('Summary must not resume missing history')
    note = {'progress': ['앱에 저장된 보고서 초안이 있습니다.'], 'decisions': ['사용자가 정한 지난달 기준을 유지합니다.'],
            'remaining': ['새 폴더의 파일을 확인한 뒤 합계를 검증합니다.']}
    print(json.dumps({'type': 'result', 'subtype': 'success', 'is_error': False, 'num_turns': 1,
                      'session_id': arg('--session-id='), 'result': json.dumps(note)}), flush=True)
    raise SystemExit(0)

native = resume or str(uuid.uuid4())
wire = root / (native + '.jsonl')
def emit(**data):
    print(json.dumps({'session_id': native, **data}), flush=True)
if resume and not wire.exists():
    emit(type='result', subtype='error_during_execution', is_error=True,
         errors=['No conversation found with session ID: ' + resume])
    raise SystemExit(1)
for line in sys.stdin.buffer:
    frame = json.loads(line)
    if frame['type'] == 'control_request':
        emit(type='control_response', response={'subtype': 'success', 'request_id': frame['request_id'], 'response': {}})
    elif frame['type'] == 'user':
        with wire.open('a', encoding='utf-8') as stream:
            stream.write(json.dumps({'prompt': frame['message']['content'], 'cwd': str(Path.cwd())}) + '\n')
        emit(type='system', subtype='init', cwd=str(Path.cwd()), model='fixture-model', permissionMode='default')
        emit(type='assistant', message={'id': str(uuid.uuid4()), 'role': 'assistant', 'model': 'fixture-model',
                                       'content': [{'type': 'text', 'text': '기록을 이어받았습니다.'}]})
        emit(type='result', subtype='success', is_error=False, result='기록을 이어받았습니다.')
