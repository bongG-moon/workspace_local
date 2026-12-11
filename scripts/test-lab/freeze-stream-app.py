"""Isolated product UI for manual/Computer Use selection tests.

No input injection, Claude process, personal profile, or user project access.
Synthetic events use the unchanged LocalApp event and SSE/rendering paths.
Create command.json in the owned output directory to start a bounded cycle.
"""
from __future__ import annotations
import argparse
import hashlib
import json
import os
from pathlib import Path
import sys
import subprocess
import threading
import time
import uuid

ROOT = Path(__file__).resolve().parents[2]
SOURCE_FILES = ('local_app/web/app.js', 'local_app/web/rendering.js',
                'local_app/web/attachments.js', 'local_app/web/workflow.js',
                'local_app/server.py', 'local_app/native_window.py', 'local_app/tray.py',
                'deploy/Workspace.Desktop.cs')
_SAVE_LOCK = threading.Lock()
_SAVE_STATUS = {'retries': 0, 'failures': 0, 'lastError': None}


def product_root(value=ROOT, baseline=False):
    root = Path(value).resolve(strict=True)
    if baseline and root != ROOT:
        raise ValueError('--baseline is supported only with the default repository product root.')
    for name in ('local_app/__init__.py', *SOURCE_FILES):
        if not (root / name).is_file():
            raise ValueError('Product root is missing ' + name)
    return root


def activate_product_root(root):
    """Select one whole package before imports; never mix already loaded versions."""
    root = product_root(root)
    for name, module in list(sys.modules.items()):
        if name == 'local_app' or name.startswith('local_app.'):
            path = getattr(module, '__file__', None)
            if not path or not Path(path).resolve().is_relative_to(root / 'local_app'):
                raise ValueError('A different local_app package is already loaded: ' + name)
    sys.dont_write_bytecode = True  # Even lazy imports must not write into an installed root.
    sys.path.insert(0, str(root))
    return root


def imported_product_modules(root):
    result = {}
    for name, module in list(sys.modules.items()):
        if name == 'local_app' or name.startswith('local_app.'):
            path = Path(module.__file__).resolve()
            if not path.is_relative_to(root / 'local_app'):
                raise ValueError('Mixed product module detected: ' + name)
            result[name] = str(path)
    return result


def verify_build(out, root):
    """An alternate Python package must use a host built from that same root."""
    evidence = json.loads((out / 'build-evidence.json').read_text(encoding='utf-8-sig'))
    built_root = evidence.get('productRoot')
    if built_root is None and root != ROOT:
        raise ValueError('Rebuild with -ProductRoot before using --product-root.')
    if built_root is not None and Path(built_root).resolve() != root:
        raise ValueError('Build -ProductRoot and runtime --product-root do not match.')
    actual = hashlib.sha256((root / 'deploy/Workspace.Desktop.cs').read_bytes()).hexdigest()
    if evidence['sources']['deploy/Workspace.Desktop.cs'].lower() != actual:
        raise ValueError('Production host source changed after building the fixture.')


def add_case_mark(status, request):
    case = request.get('caseId')
    if not isinstance(case, str) or not case.strip() or len(case) > 120:
        raise ValueError('mark requires a caseId of 1 to 120 characters.')
    status['marks'] = (status.get('marks', []) + [{
        'caseId': case, 'commandId': request['id'], 'at': time.time(),
        'phase': status['phase'], 'ticks': status['ticks'],
        'target': status.get('target'),
    }])[-200:]


def save(path, value):
    """Best-effort observation output; a locked report must not close the app.

    Both the cycle worker and main observer can snapshot. Serialize them and
    use a unique temporary file. Windows readers may deny replacement briefly;
    bounded retries apply only to these fixture diagnostics, never product I/O.
    """
    raw = json.dumps(value, ensure_ascii=False, indent=2)
    with _SAVE_LOCK:
        temporary = path.with_name(path.name + '.' + uuid.uuid4().hex + '.tmp')
        try:
            temporary.write_text(raw, encoding='utf-8')
            for attempt in range(6):
                try:
                    temporary.replace(path)
                    return True
                except PermissionError:
                    if attempt == 5:
                        raise
                    _SAVE_STATUS['retries'] += 1
                    time.sleep(.02 * (attempt + 1))
        except OSError as error:
            _SAVE_STATUS['failures'] += 1
            _SAVE_STATUS['lastError'] = {'file':path.name,'type':type(error).__name__,
                                         'winerror':getattr(error,'winerror',None)}
            # Preserve the last complete report and the running app. This is
            # not a product-input failure; the next successful snapshot reports it.
            if _SAVE_STATUS['failures'] <= 3:
                print('Fixture report write deferred: ' + path.name + ' (' + type(error).__name__ + ')',
                      file=sys.stderr, flush=True)
            return False
        finally:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass  # Diagnostic cleanup may be locked by the same reader.


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--theme', choices=('light', 'dark'), default='light')
    parser.add_argument('--product-root', type=Path, default=ROOT,
                        help='Read all product Python modules, web assets and host source from this root.')
    parser.add_argument('--baseline', action='store_true', help='Serve only rendering.js from HEAD; leave every production file unchanged.')
    args = parser.parse_args()
    try:
        selected_root = product_root(args.product_root, args.baseline)
    except (ValueError, OSError) as error:
        parser.error(str(error))
    out = args.output.resolve(strict=True)
    executable = out / 'Freeze.Stream.Host.exe'
    if not executable.is_file():
        raise ValueError('Build the isolated host before launching this fixture.')
    verify_build(out, selected_root)
    activate_product_root(selected_root)
    state = out / 'state'
    state.mkdir(exist_ok=False)
    os.environ['CLAUDE_CONFIG_DIR'] = str(state / 'claude-config')
    os.environ['LLMOPS_DEMO'] = '1'
    os.environ['AX_WORKSPACE_INPUT_COMPATIBILITY'] = '1'
    from local_app.attention import AttentionNotifier
    from local_app import native_window
    from local_app.server import LocalApp, Server, Handler, quit_from_native_tray
    from local_app.tray import WorkspaceTray
    # Dependency override chooses only our freshly compiled unchanged host source.
    native_window.desktop_executable = lambda: executable
    app = LocalApp(state, demo=True)
    app.notifier = AttentionNotifier(enabled=True)
    app.appearance.configure(args.theme)
    server = Server(app, 0)
    baseline = None
    served_assets = {}
    if args.baseline:
        baseline = subprocess.check_output(['git','-C',str(ROOT),'show','HEAD:local_app/web/rendering.js'])
    class FixtureHandler(Handler):
        def reply(self, body, *a, **kw):
            route = self.path.split('?',1)[0]
            if route == '/rendering.js' and baseline is not None and isinstance(body, bytes):
                body = baseline
            if route in {'/rendering.js','/app.js','/attachments.js','/workflow.js'} and isinstance(body, bytes):
                served_assets[route] = {'sha256':hashlib.sha256(body).hexdigest(),
                    'bytes':len(body),'baseline':route == '/rendering.js' and baseline is not None,
                    'servedAt':time.time()}
            return super().reply(body, *a, **kw)
    server.RequestHandlerClass = FixtureHandler
    serving, done = threading.Event(), threading.Event()
    cycle_cancel = threading.Event()
    cycle_thread = None
    status = {'synthetic': True, 'baselineRendering': args.baseline, 'productRoot': str(selected_root),
              'claudeStarted': False, 'phase': 'ready', 'ticks': 0, 'marks': [],
              'deltas': 0, 'cycles': 0, 'pid': os.getpid(), 'root': str(out), 'errors': []}
    ids = {}
    base_texts = [
        '이 화면은 입력 검증용 합성 대화입니다. 실제 Claude 요청이나 사용자 자료를 사용하지 않습니다.\n\n'
        '여러 문단에 걸쳐 글자를 선택하고, 이미 선택한 글자를 다시 끌어 보세요. '
        '응답을 기다리는 동안에도 이전 메시지를 읽고 복사할 수 있어야 합니다.\n\n'
        '**문서 검토 요약**\n\n첫 번째 항목은 화면 선택 상태를 유지하는 것입니다. '
        '두 번째 항목은 선택을 해제한 뒤 이어서 입력할 수 있는지 확인하는 것입니다.',
        '코드와 링크가 포함된 합성 응답입니다. [예시 링크](https://example.com)는 이동하지 않고 끌기만 확인합니다.\n\n'
        '```python\nfor step in range(3):\n    print("synthetic selection test", step)\n```\n\n'
        '> 이 인용문과 위 코드, 이전 답변까지 여러 영역을 함께 선택할 수 있습니다.\n\n'
        '완료된 답변의 글자를 쓸어서 선택하는 동안 새 응답이 도착해도 키보드와 마우스가 반응해야 합니다.'
    ]
    for key, kind, title in [('work', 'work', '드래그 검증 업무 (합성)'),
                             ('other', 'work', '전환 확인 업무 (합성)'),
                             ('chat', 'chat', '일반 대화 선택 검증 (합성)'),
                             ('chat_other', 'chat', '일반 대화 전환 확인 (합성)')]:
        row = app.create(trusted=True, managed=kind == 'work', kind=kind, title=title)
        sid = ids[key] = row['id']
        with app.lock:
            item = app.sessions[sid]
            run = uuid.uuid4().hex
            item['lastRunId'] = run
            item['messages'] = [
                {'role':'user','text':'이전 답변을 읽고 선택하는 상황을 확인하겠습니다.','runId':run,'createdAt':time.time()-8},
                {'role':'assistant','text':base_texts[0],'runId':run,'createdAt':time.time()-7},
                {'role':'user','text':'표현 방식과 코드 예시도 함께 보여 주세요.','runId':run,'createdAt':time.time()-6},
                {'role':'assistant','text':base_texts[1],'runId':run,'createdAt':time.time()-5},
            ]
            item['state']='done'
            item['toolActivity']=[{'id':'fixture-read-'+key,'tool':'Read','state':'completed',
                'target':'합성 검토 기록','startedAt':time.time()-9,'finishedAt':time.time()-8,'runId':run}]
            app.save(sid)

    def quit_callback():
        return quit_from_native_tray(app, window, server, serving)

    window = native_window.DesktopHost(app.notifier, server.origin + '/#token=' + app.token,
        state, on_close=quit_callback, on_event=app.ui_health.native,
        host_input_processing=True, background=True, appearance=args.theme)
    tray = WorkspaceTray(str(state), window.open, quit_callback)
    app.tray = tray
    app._desktop_window = window
    app._open_window_callback = window.open

    def serve():
        serving.set()
        try:
            server.serve_forever(poll_interval=.1)
        finally:
            done.set()

    def snapshot():
        with app.lock:
            result = dict(status, productModules=imported_product_modules(selected_root),
                observationStorage=dict(_SAVE_STATUS), servedAssets=dict(served_assets), sessions={key:{'id':sid,'state':app.sessions[sid]['state'],
                'messages':len(app.sessions[sid]['messages']),'seq':app.sessions[sid]['seq']}
                for key,sid in ids.items()}, hostPid=window.process.pid if window.process else None,
                hwnd=window.window_handle, input=window.input_compatibility_state())
        save(out / 'fixture-status.json', result)

    def cycle(key, waiting, duration):
        sid=ids[key]
        run=uuid.uuid4().hex
        message='fixture-stream-'+run
        with app.lock:
            item=app.sessions[sid]
            item['lastRunId']=run
            item['runStartedAt']=time.time()
            item['_runTimer']={'runId':run,'startedAt':item['runStartedAt'],'monotonic':time.monotonic()}
            item['messages'].append({'role':'user','text':'합성 응답을 기다리는 동안 이전 글자를 선택합니다.',
                                     'runId':run,'createdAt':time.time()})
        status.update(phase='waiting', target=key, cycleStarted=time.time(), ticks=0)
        status['cycles']+=1
        app.emit(sid,'queued_user',{'text':'합성 응답을 기다리는 동안 이전 글자를 선택합니다. 새 응답은 실제 이벤트 경로로 도착합니다.','files':[]})
        app.emit(sid,'status',{'state':'running'})
        app.emit(sid,'run_activity',{'runId':run,'phase':'receiving','updatedAt':time.time()})
        if cycle_cancel.wait(waiting):
            app.emit(sid,'status',{'state':'stopped'});status['phase']='cancelled';return
        status['phase']='streaming'
        app.emit(sid,'run_activity',{'runId':run,'phase':'answering','updatedAt':time.time()})
        text='## 스트리밍 중 선택 검증\n\n'
        app.emit(sid,'assistant_delta',{'messageId':message,'index':0,'text':text})
        tick=0
        deadline=time.monotonic()+duration
        while time.monotonic()<deadline and not cycle_cancel.wait(.15):
            tick+=1
            if tick%16==0:
                chunk='\n\n**검토 항목 %d**\n\n' % (tick//16)
            elif tick%10==0:
                chunk=' `code_example` 과 [예시 링크](https://example.com)를 포함합니다. '
            else:
                chunk='선택 중에도 새 응답이 안전하게 이어집니다. '
            text+=chunk
            app.emit(sid,'assistant_delta',{'messageId':message,'index':0,'text':chunk})
            status['deltas']+=1
            status['ticks']=tick
        app.emit(sid,'assistant',{'messageId':message,'index':0,'text':text})
        if cycle_cancel.is_set():
            app.emit(sid,'status',{'state':'stopped'});status['phase']='cancelled'
        else:
            app.emit(sid,'result',{'sessionId':str(uuid.uuid4()),'cost':0,'durationMs':int((waiting+duration)*1000)})
            status['phase']='done'
        snapshot()

    thread=threading.Thread(target=serve,name='freeze-fixture-server',daemon=True)
    thread.start()
    try:
        tray.start()
        host=window.open()
        status['hostReady']=host
        status['sources']={name:hashlib.sha256((selected_root/name).read_bytes()).hexdigest()
                           for name in SOURCE_FILES}
        if baseline is not None:
            status['sources']['local_app/web/rendering.js']=hashlib.sha256(baseline).hexdigest()
        snapshot()
        print(json.dumps({'ready':True,'statusFile':str(out/'fixture-status.json'),'hostPid':window.process.pid,
                          'hwnd':window.window_handle,'synthetic':True,'sessions':ids},ensure_ascii=False),flush=True)
        seen=None
        deadline=time.monotonic()+1800
        while not done.wait(.25) and time.monotonic()<deadline:
            command=out/'command.json'
            if command.exists():
                try:
                    request=json.loads(command.read_text(encoding='utf-8-sig'))
                    identifier=request.get('id')
                    if identifier and identifier != seen:
                        seen=identifier
                        action=request.get('action')
                        if action=='start':
                            if cycle_thread and cycle_thread.is_alive():
                                raise ValueError('A synthetic cycle is already running; cancel or wait before starting again.')
                            key=request.get('target','chat')
                            waiting=float(request.get('waitingSeconds',65))
                            duration=float(request.get('streamSeconds',90))
                            if key not in ids or not 0<=waiting<=180 or not 1<=duration<=180:
                                raise ValueError('Invalid owned fixture cycle bounds.')
                            cycle_cancel.clear()
                            cycle_thread=threading.Thread(target=cycle,args=(key,waiting,duration),daemon=True)
                            cycle_thread.start()
                        elif action=='mark':
                            add_case_mark(status, request)
                        elif action=='cancel':
                            cycle_cancel.set()
                        elif action=='show_exit':
                            tray._dispatch('exit')
                        elif action=='close_fixture':
                            cycle_cancel.set();server.shutdown();break
                        else:
                            raise ValueError('Unknown fixture command.')
                except (ValueError,OSError) as error:
                    status['errors']=(status['errors']+[str(error)])[-12:]
            snapshot()
    finally:
        cycle_cancel.set()
        if cycle_thread:cycle_thread.join(4)
        if not done.is_set():server.shutdown()
        thread.join(5)
        app.close();window.close();tray.stop();server.server_close()
        status.update(phase='closed',hostExitCode=window.process.returncode if window.process else None)
        snapshot()


if __name__=='__main__':
    main()
