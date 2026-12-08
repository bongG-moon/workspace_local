"""Opt-in real Claude QA through an already launched, isolated app's HTTP API.

The caller supplies a new state folder and keeps the native app open for UI
inspection. Only this test's own task directories are used. No tokens or raw
native conversations are printed. This is a real model request, not a fixture.
"""
import argparse
import json
from pathlib import Path
from urllib.parse import urlsplit, parse_qs
from urllib.request import Request, urlopen


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['prepare', 'start', 'second', 'other', 'status', 'approve', 'finish'])
    parser.add_argument('--state', required=True, type=Path)
    args = parser.parse_args()
    state = args.state.resolve()
    runtime = json.loads((state / 'runtime.json').read_text('utf-8'))
    address = urlsplit(runtime['url'])
    headers = {'Authorization': 'Bearer ' + parse_qs(address.fragment)['token'][0], 'Content-Type':'application/json'}
    def api(route, value=None):
        req = Request(address.scheme + '://' + address.netloc + route, headers=headers,
            data=json.dumps(value).encode() if value is not None else None)
        with urlopen(req, timeout=90) as response:
            return json.load(response)
    fixture_file = state.parent / 'live-tasks.json'
    if args.action == 'prepare':
        if fixture_file.exists():
            raise ValueError('Use a new isolated state directory for each live test.')
        tasks = []
        for label in ('백그라운드 문서 처리와 추가 대화 동시 실행 확인을 위한 긴 업무 이름', '별도 업무 대화 확인'):
            folder = state.parent / ('task-' + str(len(tasks) + 1))
            folder.mkdir(exist_ok=False)
            (folder / 'bg_probe.py').write_text(
                'import json,time\nfrom pathlib import Path\n'
                'for tick in range(180):\n'
                ' Path("heartbeat.json").write_text(json.dumps({"tick":tick,"done":False}))\n'
                ' time.sleep(1)\n'
                'Path("heartbeat.json").write_text(json.dumps({"tick":180,"done":True}))\n'
                'print("BACKGROUND_PROBE_DONE")\n', encoding='utf-8')
            tasks.append(api('/api/create', {'workspace':str(folder), 'trusted':True, 'title':label})['id'])
        fixture_file.write_text(json.dumps(tasks), encoding='utf-8')
        api('/api/connect', {'id': tasks[0]})
        print(json.dumps({'prepared':True, 'tasks':tasks}))
        return
    tasks = json.loads(fixture_file.read_text('utf-8'))
    if args.action in {'start','second','other'}:
        sid = tasks[1] if args.action == 'other' else tasks[0]
        prompts = {
            'start': '이 검증 업무 폴더의 bg_probe.py만 실행하세요. Bash 도구의 run_in_background=true로 python bg_probe.py를 정확히 한 번 시작하세요. description은 백그라운드 문서 처리 검증으로 지정하세요. 실행을 넘긴 뒤 TaskOutput으로 기다리지 말고 바로 짧게 시작했다고 답변하세요. 다른 파일이나 외부 서비스를 사용하지 마세요.',
            'second': '별도의 추가 대화 검증입니다. 백그라운드 작업을 중단하거나 조회하지 마세요. 도구를 사용하지 말고 SAME_TASK_CHAT_OK 한 줄만 답하세요.',
            'other': '다른 업무의 독립 대화 검증입니다. 도구나 파일을 사용하지 말고 OTHER_TASK_CHAT_OK 한 줄만 답하세요.'}
        result = api('/api/send', {'id':sid, 'trusted':True, 'text':prompts[args.action], 'attachments':[]})
        print(json.dumps({'submitted':True, 'action':args.action, 'id':sid, 'ok':result.get('ok')}))
    elif args.action == 'status':
        rows = []
        for index, sid in enumerate(tasks):
            item = api('/api/session?id=' + sid)
            heartbeat = state.parent / ('task-' + str(index+1)) / 'heartbeat.json'
            rows.append({'id':sid,'state':item['state'],'lastRunId':item.get('lastRunId'),
                'backgroundTasks':item.get('backgroundTasks',[]), 'backgroundTasksRevision':item.get('backgroundTasksRevision'),
                'heartbeat':json.loads(heartbeat.read_text()) if heartbeat.exists() else None,
                'pendingTools':[{'id':r['id'],'tool':r.get('tool')} for r in item.get('requests',[])],
                'assistantMarkers':[marker for marker in ('SAME_TASK_CHAT_OK','OTHER_TASK_CHAT_OK','BACKGROUND_PROBE_DONE')
                    if any(marker in m.get('text','') for m in item['messages'] if m['role']=='assistant')],
                'messages':[{'role':m['role'],'runId':m.get('runId'),'backgroundReply':m.get('backgroundReply',False)} for m in item['messages']]})
        (state.parent / 'live-status.json').write_text(json.dumps(rows,ensure_ascii=False,indent=2),encoding='utf-8')
        print(json.dumps(rows,ensure_ascii=False))
    elif args.action == 'approve':
        raise ValueError('Review any test tool approval in the isolated app before allowing it.')
    else:
        for sid in tasks:
            api('/api/stop', {'id':sid,'disconnect':True})
        print(json.dumps(api('/api/quit', {'confirmed':True})))


if __name__ == '__main__':
    main()
