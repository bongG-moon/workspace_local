"""Exercise AX answer forks with a trusted real CLI and synthetic loopback replies.

Run in a network-restricted test environment. No provider or user profile is needed.
Both the AX store and the CLI profile live under a disposable build directory.
"""
from __future__ import annotations

import argparse
from contextlib import closing
from http.server import ThreadingHTTPServer
import io
import json
import os
from pathlib import Path
import runpy
import sys
import tempfile
import threading
import time
from unittest.mock import patch
import uuid

HERE = Path(__file__).resolve().parent
lab = runpy.run_path(str(HERE / 'check-workspace-cli-compat.py'))


class Capture(lab['Fixture']):
    """Inspect only messages the CLI actually sends to the mock model."""
    def do_POST(self):
        size = int(self.headers.get('Content-Length', 0))
        if self.path.split('?')[0] != '/v1/messages' or not 0 < size < 4_000_000:
            return super().do_POST()
        raw = self.rfile.read(size)
        messages = json.loads(raw)['messages']
        if self.server.marker in json.dumps(messages):
            self.server.requests.append(messages)
        with patch.object(self, 'rfile', io.BytesIO(raw)):
            super().do_POST()


def ask(app, sid, server, prompt, *, deny_write=False):
    server.check_denial, server.requested = deny_write, False
    denied = None
    server.marker = prompt.split()[0]
    server.requests.clear()
    app.send(sid, prompt, [])
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        reject = None
        with app.lock:
            item = app.get(sid)
            if item['state'] == 'done':
                if deny_write:
                    assert denied and server.requested and not server.target.exists(), 'Write was not denied'
                assert item['messages'][-1]['text'] == 'AX_OK_' + server.marker
                assert server.requests, 'No synthetic model request observed'
                return item['sessionId']
            if deny_write and item['state'] == 'approval':
                request, = item['requests'].values()
                assert request['tool'] == 'Write'
                if not denied:
                    denied = request['id']
                    reject = denied
            elif item['state'] in ('error', 'approval', 'question', 'stopped'):
                raise AssertionError('Unexpected request state: ' + item['state'])
        if reject:
            app.respond(sid, reject, False)
        time.sleep(.05)
    raise TimeoutError('Timed out waiting for AX completion')


def preview_memory(app, parent, entry):
    """Additional Python allocations only, excluding CLI/native process memory."""
    import gc
    import tracemalloc

    def repeat(count):
        for _ in range(count):
            preview = app.answer_branch(parent, entry, preview=True)
            assert preview['summaryMethod'] == 'native-branch', preview.get('fallbackReason')

    count = 40
    tracemalloc.start()
    try:
        repeat(3)
        gc.collect()
        baseline = tracemalloc.get_traced_memory()[0]
        tracemalloc.reset_peak()
        repeat(count)
        gc.collect()
        after, peak = tracemalloc.get_traced_memory()
        return dict(previews=count, baselineBytes=baseline, afterGcBytes=after,
                    retainedDeltaBytes=after - baseline, peakDeltaBytes=peak - baseline)
    finally:
        tracemalloc.stop()


def run(root, executable, server, memory, source_cli=None, check_denial=False):
    from local_app.server import LocalApp
    command = lab['resolve_cli'](str(source_cli or executable))
    info = lab['probe_cli'](command)
    print(json.dumps(dict(sourceCli=info['version'], model='loopback-fixture')), flush=True)
    server.previous, server.check_denial, server.requests = '', False, []

    def open_app():
        return closing(LocalApp(root / 'state', command=command, info=info, managed_workspace_root=root / 'work'))

    def transcript(native):
        path, = (root / 'config' / 'projects').glob('*/' + str(uuid.UUID(native)) + '.jsonl')
        return path.read_bytes()

    first, second, third = [uuid.uuid4().hex for _ in range(3)]
    long_prompt = first + ' synthetic-history' * 360
    assert len(long_prompt) > 5000
    with open_app() as app:
        parent = app.create(str(root / 'work'), True, title='Answer fork fixture')['id']
        source = ask(app, parent, server, long_prompt)
        if check_denial:
            # The product may initially request Auto. Exercise explicit approval.
            app.set_permission_mode(parent, 'default')
        server.target = root / 'work' / 'must-not-be-created.txt'
        second_id = ask(app, parent, server, second, deny_write=check_denial)
        entry = app.get(parent)['messages'][-1]['entryId']
        third_id = ask(app, parent, server, third)
        assert second_id == third_id == source
    before = transcript(source)
    assert all(('AX_OK_' + marker).encode() in before for marker in (first, second, third))

    if source_cli:
        command = lab['resolve_cli'](str(executable))
        info = lab['probe_cli'](command)
    print(json.dumps(dict(branchCli=info['version'])), flush=True)
    children = set()
    for legacy in (False, True):
        if legacy:
            # Simulate AX history written before per-answer UUIDs were retained.
            with open_app() as app:
                for message in app.get(parent)['messages']:
                    message.pop('_nativeUuid', None)
                app.save(parent)
        with open_app() as app:
            selected = next(row for row in app.get(parent)['messages'] if row['entryId'] == entry)
            assert bool(selected.get('_nativeUuid')) == (not legacy), 'Unexpected saved UUID state'
            server.marker = ''  # Record any model call during preview or confirmation.
            server.requests.clear()
            metrics = preview_memory(app, parent, entry) if memory else None
            preview = app.answer_branch(parent, entry, preview=True)
            assert preview['summaryMethod'] == 'native-branch', preview.get('fallbackReason')
            child = app.answer_branch(parent, entry, confirmation_token=preview['confirmationToken'])['session']
            assert child['branch']['scope'] == 'answer' and not child.get('handoff')
            assert not server.requests, 'Preview or confirmation unexpectedly called the model'
            assert third not in json.dumps(child['messages'])
            target = child['id']

        continuation = uuid.uuid4().hex
        for resume in (False, True):
            with open_app() as app:
                native = ask(app, target, server, uuid.uuid4().hex if resume else continuation)
                if resume:
                    assert native == fork
                else:
                    assert native != source and native not in children
                    children.add(native)
                    fork = native
                for messages in server.requests:
                    users = [json.dumps(m['content']) for m in messages if m['role'] == 'user']
                    replies = [json.dumps(m['content']) for m in messages if m['role'] == 'assistant']
                    assert any(long_prompt in text for text in users)
                    assert any(second in text for text in users)
                    for marker in (first, second, continuation) if resume else (first, second):
                        assert any('AX_OK_' + marker in text for text in replies)
                    if check_denial:
                        assert any('toolu_' + second in text for text in replies)
                        assert any('toolu_' + second in text for text in users)
                        assert not server.target.exists()
                    assert third not in json.dumps(messages), 'Later turn reached model'
            assert third.encode() not in transcript(fork), 'Later turn persisted in child'
            assert transcript(source) == before, 'Parent transcript changed'
        report = dict(case='legacy' if legacy else 'saved-uuid', earlyChars=len(long_prompt),
                      selectedIncluded=True, laterExcluded=True, originalUnchanged=True,
                      independentSession=True, restart=True)
        if check_denial:
            report['deniedToolHistoryIncluded'] = True
        if metrics:
            report['pythonPreviewMemory'] = metrics
        print(json.dumps(report), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('executable', type=Path, help='Path to the trusted Claude CLI')
    parser.add_argument('--source-cli', type=Path, help='Optional older trusted CLI to generate source history')
    parser.add_argument('--memory', action='store_true', help='Measure Python memory during repeated previews.')
    parser.add_argument('--check-denial', action='store_true', help='Include a denied Write in the selected turn')
    args = parser.parse_args()
    executable = args.executable.resolve(strict=True)
    source_cli = args.source_cli.resolve(strict=True) if args.source_cli else None
    if sys.flags.optimize:
        parser.error('Run without -O so all assertions are checked.')
    build = HERE.parents[1] / 'build'
    build.mkdir(exist_ok=True)
    previous = Path.cwd()
    with tempfile.TemporaryDirectory(dir=build, prefix='ax-fork-') as tmp, \
            ThreadingHTTPServer(('127.0.0.1', 0), Capture) as server:
        root = Path(tmp).resolve()
        (root / 'work').mkdir()
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            os.chdir(root / 'work')
            env = lab['isolated_env'](root, server.server_port)
            env['CLAUDE_CODE_SAFE_MODE'] = '1'
            with patch.dict(os.environ, env, clear=True):
                run(root, executable, server, args.memory, source_cli, args.check_denial)
        finally:
            os.chdir(previous)
            server.shutdown()


if __name__ == '__main__':
    main()
