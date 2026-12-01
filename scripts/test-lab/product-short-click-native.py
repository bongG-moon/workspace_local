"""Isolated real LocalApp/API fixture for native product input tests. No Claude."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from local_app.server import LocalApp, Server


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--per-interval', type=int, default=2)
    parser.add_argument('--hold-ms', type=int, nargs='+', default=[20, 30, 40, 50, 60, 70, 80])
    parser.add_argument('--admin-api-bridge', action='store_true')
    parser.add_argument('--host-input-processing', action='store_true')
    parser.add_argument('--regression-checks', action='store_true')
    args = parser.parse_args()
    out = args.output.resolve()
    if (not 1 <= args.per_interval <= 20 or not args.hold_ms
            or len(set(args.hold_ms)) != len(args.hold_ms)
            or any(n not in {10, 15, 20, 30, 40, 50, 60, 70, 80} for n in args.hold_ms)
            or args.per_interval * len(args.hold_ms) * 5 > 150):
        raise ValueError('Use distinct 10/15/20..80 ms intervals, 1..20 rounds, at most 150 total clicks.')
    exe = out / 'Product.ShortClick.Native.exe'
    if not exe.is_file():
        raise ValueError('Build the native harness first.')
    state = out / 'state'
    state.mkdir(exist_ok=False)
    # The child and all package discovery inherit isolated test locations.
    os.environ['CLAUDE_CONFIG_DIR'] = str(state / 'claude-config')
    os.environ['LLMOPS_DEMO'] = '1'
    app = LocalApp(state, demo=True)
    server = Server(app, 0)
    serving = threading.Thread(target=server.serve_forever, daemon=True)
    serving.start()
    stopped = threading.Event()
    emitted = {'ticks': 0, 'deltas': 0, 'error': None}
    child = None
    ids = []
    try:
        for i in range(3):
            row = app.create(trusted=True, managed=True, title='Native input fixture ' + str(i + 1))
            ids.append(row['id'])
            with app.lock:
                item = app.sessions[row['id']]
                item['lastRunId'] = 'native-fixture-' + str(i)
                item['messages'] = [{'role': 'assistant', 'text': 'Synthetic product input fixture. No AI or personal data.'}]
            app.emit(row['id'], 'status', {'state': 'running'})
        config = {'output': str(out), 'url': server.origin + '/#token=' + app.token,
                  'profile': str(state / 'webview2'), 'ids': ids, 'perInterval': args.per_interval,
                  'holdMs': args.hold_ms, 'adminApiBridge': args.admin_api_bridge,
                  'hostInputProcessing': args.host_input_processing,
                  'regressionChecks': args.regression_checks}
        (out / 'product-run.json').write_text(json.dumps(config), encoding='utf-8')

        def stream():
            try:
                while not stopped.wait(.1):
                    # Bounded synthetic chunks pass through the real event API/rendering.
                    # A/B are actual displayed tasks; C exercises background status.
                    for i, sid in enumerate(ids):
                        app.emit(sid, 'assistant_delta', {'messageId': 'native-fixture-stream-' + str(i), 'index': 0, 'text': 'x '})
                        emitted['deltas'] += 1
                    emitted['ticks'] += 1
                    if emitted['ticks'] % 20 == 0:
                        app.emit(ids[2], 'status', {'state': 'running'})
            except Exception as exc:
                emitted['error'] = repr(exc)
        producer = threading.Thread(target=stream, daemon=True)
        producer.start()
        startup = subprocess.STARTUPINFO()
        startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        startup.wShowWindow = 0
        child = subprocess.Popen([str(exe)], cwd=out, startupinfo=startup)
        (out / 'runner-ready.json').write_text(json.dumps({'hostPid': child.pid, 'state': str(state), 'claudeStarted': False}), encoding='utf-8')
        child.wait(timeout=420)
    finally:
        stopped.set()
        if 'producer' in locals():
            producer.join(3)
        if child is not None and child.poll() is None:
            # C# requests all releases in finally. Allow its close deadline first.
            (out / 'cancel.signal').write_text('cancel', encoding='ascii')
            try:
                child.wait(timeout=8)
            except subprocess.TimeoutExpired:
                child.terminate()
                child.wait(timeout=5)
        (out / 'server-result.json').write_text(json.dumps({'syntheticEvents': emitted, 'sessionCount': len(ids), 'claudeStarted': False, 'hostExitCode': child.returncode if child else None}), encoding='utf-8')
        app.close()
        server.shutdown()
        server.server_close()
        serving.join(3)


if __name__ == '__main__':
    main()
