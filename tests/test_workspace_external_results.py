"""External result links preserve exact-file and session authorization."""
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from local_app.bridge import ClaudeSession
from local_app.server import ExternalResultAccessRequired, LocalApp, Server


class ExternalResultTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.work = self.root / 'work'
        self.work.mkdir()
        self.outputs = self.root / 'skill outputs'
        self.outputs.mkdir()
        self.state = self.root / 'state'
        self.app = LocalApp(self.state, command=['fixture-cli'], info={'version': 'fixture'},
                            managed_workspace_root=self.root / 'managed')
        self.addCleanup(self.app.close)
        self.server = None

    def task(self, *, running=False):
        sid = self.app.create(str(self.work), True)['id']
        if not running:
            return sid
        bridge = ClaudeSession(['fixture-cli'], {}, self.work,
            lambda kind, data: self.app._emit_bridge(sid, bridge, kind, data))
        self.app.get(sid)['bridge'] = bridge
        self.start(sid, bridge)
        return sid, bridge

    def start(self, sid, bridge):
        with patch.object(bridge, '_send_when_ready'):
            self.app.send(sid, 'fixture request', [])
        bridge._turn_submitted = True
        return self.app.get(sid)['lastRunId']

    def tool(self, bridge, identifier, name, inputs, *, parent=None):
        bridge.handle({'type': 'assistant', 'parent_tool_use_id': parent,
            'message': {'content': [{'type': 'tool_use', 'id': identifier,
                                    'name': name, 'input': inputs}]}})

    def result(self, bridge, identifier, native=None, *, error=False, parent=None, **frame):
        bridge.handle({'type': 'user', 'parent_tool_use_id': parent, 'tool_use_result': native,
            **frame, 'message': {'content': [{'type': 'tool_result', 'tool_use_id': identifier,
                'is_error': error, 'content': 'fixture response'}]}})

    def file(self, name='report.md', text='result'):
        path = self.outputs / name
        path.write_text(text, encoding='utf-8')
        return path

    def link(self, sid, path, *, role='assistant', text=None):
        self.app.get(sid)['messages'].append({'role': role,
            'text': text if text is not None else '[결과](<' + path.as_posix() + '>)',
            'runId': 'fixture-run'})

    def proposal(self, sid, path):
        with self.assertRaises(ExternalResultAccessRequired) as caught:
            self.app.allowed_file(sid, path)
        self.assertEqual('external_result_confirmation_required', caught.exception.code)
        value = caught.exception.result_file
        self.assertEqual({'token', 'path', 'name'}, set(value))
        self.assertEqual(str(path), value['path'])
        self.assertEqual(path.name, value['name'])
        self.assertTrue(value['token'])
        return value

    def denied(self, sid, path, **kwargs):
        with self.assertRaises((OSError, ValueError)) as caught:
            self.app.allowed_file(sid, path, **kwargs)
        self.assertNotIsInstance(caught.exception, ExternalResultAccessRequired)

    def native_write(self, sid, bridge, path, *, name='Write', identifier='write'):
        self.tool(bridge, identifier, name, {'file_path': str(path)})
        path.write_text('native result ' + identifier, encoding='utf-8')
        self.result(bridge, identifier, {'type': 'create' if name == 'Write' else 'update',
                                         'filePath': str(path)})

    def request(self, method, route, data=None, *, auth=True, origin=None):
        if self.server is None:
            self.server = Server(self.app)
            thread = threading.Thread(target=self.server.serve_forever, daemon=True)
            thread.start()

            def stop():
                self.server.shutdown()
                self.server.server_close()
                thread.join(timeout=5)

            self.addCleanup(stop)
        headers = {'Authorization': 'Bearer ' + self.app.token} if auth else {}
        if origin is not None:
            headers['Origin'] = origin
        if data is not None:
            headers['Content-Type'] = 'application/json'
            data = json.dumps(data).encode('utf-8')
        request = Request(self.server.origin + route, data=data, headers=headers, method=method)
        try:
            with urlopen(request, timeout=5) as response:
                return response.status, json.load(response)
        except HTTPError as exc:
            return exc.code, json.load(exc)

    def test_successful_native_write_and_edit_allow_exact_file_without_confirmation(self):
        sid, bridge = self.task(running=True)
        path = self.outputs / '스킬 결과.md'
        self.native_write(sid, bridge, path)
        self.assertEqual(path, self.app.allowed_file(sid, path))
        self.native_write(sid, bridge, path, name='Edit', identifier='edit')
        self.assertEqual(path, self.app.allowed_file(sid, path))
        bridge.handle({'type': 'result'})
        self.assertEqual(path, self.app.allowed_file(sid, path))
        self.assertEqual([], self.app.results(sid)['artifacts'])
        self.denied(self.task(), path)
        self.denied(sid, self.file('sibling.md'))
        self.denied(sid, path.parent, allow_directory=True)

    def test_failed_staged_cancelled_or_read_results_never_grant_access(self):
        sid, bridge = self.task(running=True)
        cases = [
            ('failed', 'Write', True, {}, {}),
            ('staged', 'Write', False, {'staged': True}, {}),
            ('read', 'Read', False, {}, {}),
            ('cancelled', 'Write', False, {},
             {'tool_result_meta': [{'id': 'cancelled', 'non_execution_kind': 'cancelled'}]}),
            ('review', 'Write', False, {},
             {'tool_result_meta': [{'id': 'review', 'remedy': {'kind': 'staged_for_review'}}]}),
        ]
        for identifier, name, error, extra, frame in cases:
            with self.subTest(identifier=identifier):
                path = self.file(identifier + '.md')
                self.tool(bridge, identifier, name, {'file_path': str(path)})
                self.result(bridge, identifier, {'filePath': str(path), 'type': 'create', **extra},
                            error=error, **frame)
                self.denied(sid, path)

    def test_stale_and_foreign_bridge_receipts_never_grant_access(self):
        sid, bridge = self.task(running=True)
        old_run = self.app.get(sid)['lastRunId']
        bridge.handle({'type': 'result'})
        run = self.start(sid, bridge)
        self.assertNotEqual(old_run, run)
        stale = self.file('stale.md')
        self.app._emit_bridge(sid, bridge, 'file_write',
                             {'path': str(stale), 'runId': old_run, 'change': 'created'})
        self.denied(sid, stale)
        _, other_bridge = self.task(running=True)
        other_bridge._tool_activity_run_id = run
        foreign = self.file('foreign.md')
        self.app._emit_bridge(sid, other_bridge, 'file_write',
                             {'path': str(foreign), 'runId': run, 'change': 'created'})
        self.denied(sid, foreign)

    def test_shell_stdout_is_not_automatic_write_evidence(self):
        sid, bridge = self.task(running=True)
        for index, name in enumerate(('Bash', 'PowerShell')):
            with self.subTest(tool=name):
                path = self.file(name + '.md')
                identifier = 'shell-' + str(index)
                self.tool(bridge, identifier, name, {'command': 'python render.py'})
                self.result(bridge, identifier, {'interrupted': False, 'stdout': str(path)})
                self.denied(sid, path)
                self.link(sid, path)
                proposal = self.proposal(sid, path)
                self.assertEqual({'ok': True, 'path': str(path)},
                                 self.app.authorize_result_file(sid, proposal['token']))
                self.assertEqual(path, self.app.allowed_file(sid, path))

    def test_confirmation_only_authorizes_one_file_in_one_work(self):
        sid = self.task()
        other = self.task()
        path = self.file('자료 (최종).md')
        self.link(sid, path)
        proposal = self.proposal(sid, path)
        self.assertEqual(proposal, self.proposal(sid, path))
        with self.assertRaises(ValueError):
            self.app.authorize_result_file(other, proposal['token'])
        self.app.authorize_result_file(sid, proposal['token'])
        self.assertEqual(path, self.app.allowed_file(sid, path))
        self.denied(other, path)
        self.denied(sid, self.file('neighbor.md'))
        self.denied(sid, self.outputs, allow_directory=True)
        with self.assertRaises(ValueError):
            self.app.authorize_result_file(sid, proposal['token'])

    def test_user_code_url_and_unlinked_paths_do_not_offer_confirmation(self):
        path = self.file()
        markdown = '[보고서](<' + path.as_posix() + '>)'
        candidates = [
            ('user', markdown),
            ('assistant', '```markdown\n' + markdown + '\n```'),
            ('assistant', '~~~\n' + markdown + '\n~~~'),
            ('assistant', '`' + markdown + '`'),
            ('assistant', '``' + markdown + '``'),
            ('assistant', str(path)),
            ('assistant', '[remote](https://example.invalid/' + path.name + ')'),
            ('assistant', '[file URI](' + path.as_uri() + ')'),
            ('assistant', '[' * 20_000 + markdown),
        ]
        for role, text in candidates:
            with self.subTest(role=role, text=text):
                sid = self.task()
                self.link(sid, path, role=role, text=text)
                self.denied(sid, path)

    def test_changes_between_proposal_and_confirmation_require_new_review(self):
        sid = self.task()
        path = self.file()
        self.link(sid, path)
        token = self.proposal(sid, path)['token']
        path.write_text('changed result with a different length', encoding='utf-8')
        with self.assertRaises(ValueError):
            self.app.authorize_result_file(sid, token)
        replacement = self.proposal(sid, path)['token']
        self.assertNotEqual(token, replacement)
        self.app.authorize_result_file(sid, replacement)
        self.assertEqual(path, self.app.allowed_file(sid, path))
        path.unlink()
        self.denied(sid, path)

    def test_changed_confirmed_file_does_not_reuse_old_permission(self):
        sid = self.task()
        path = self.file()
        self.link(sid, path)
        self.app.authorize_result_file(sid, self.proposal(sid, path)['token'])
        path.write_text('unrelated replacement body', encoding='utf-8')
        self.proposal(sid, path)

    def test_confirmation_survives_app_restart_without_adding_attachment(self):
        sid = self.task()
        path = self.file()
        self.link(sid, path)
        self.app.authorize_result_file(sid, self.proposal(sid, path)['token'])
        self.app.save(sid)
        self.app.close()
        reopened = LocalApp(self.state, command=['fixture-cli'], info={'version': 'fixture'},
                            managed_workspace_root=self.root / 'managed')
        self.addCleanup(reopened.close)
        self.assertEqual(path, reopened.allowed_file(sid, path))
        self.assertNotIn(str(path), reopened.get(sid).get('attachments', []))

    def test_external_html_never_grants_project_preview_or_sibling_resources(self):
        sid = self.task()
        path = self.file('result.html', '<!doctype html><p>result</p>')
        self.link(sid, path)
        self.app.authorize_result_file(sid, self.proposal(sid, path)['token'])
        self.assertEqual(path, self.app.allowed_file(sid, path))
        self.assertFalse(self.app.project_preview_availability(sid, path)[0])
        with self.assertRaises(ValueError):
            self.app.open_project_preview(sid, path, 'http://127.0.0.1')
        self.denied(sid, self.file('private.md'))

    def test_general_chat_remains_attachment_only(self):
        sid = self.app.create(kind='chat')['id']
        path = self.file()
        self.link(sid, path)
        self.denied(sid, path)
        work = self.task()
        self.link(work, path)
        token = self.proposal(work, path)['token']
        with self.assertRaises(ValueError):
            self.app.authorize_result_file(sid, token)

    def test_existing_workspace_and_selected_attachment_access_are_preserved(self):
        sid = self.task()
        local = self.work / 'local.md'
        local.write_text('workspace result')
        self.assertEqual(local, self.app.allowed_file(sid, local))
        selected = self.file()
        self.app.get(sid)['attachments'].append(str(selected))
        self.assertEqual(selected, self.app.allowed_file(sid, selected))
        self.denied(sid, self.file('not-selected.md'))

    def test_preview_route_requires_authenticated_exact_file_confirmation(self):
        sid = self.task()
        path = self.file()
        self.link(sid, path)
        route = '/api/preview?' + urlencode({'id': sid, 'path': str(path)})
        status, payload = self.request('GET', route, auth=False)
        self.assertEqual(403, status)
        self.assertNotIn('resultFile', payload)
        status, payload = self.request('GET', route)
        self.assertEqual(403, status)
        self.assertEqual('external_result_confirmation_required', payload['code'])
        proposal = payload['resultFile']
        self.assertEqual(str(path), proposal['path'])
        data = {'id': sid, 'token': proposal['token']}
        status, _ = self.request('POST', '/api/result-file-access', data, auth=False)
        self.assertEqual(403, status)
        status, _ = self.request('POST', '/api/result-file-access', data,
                                 origin='https://unrelated.invalid')
        self.assertEqual(403, status)
        status, payload = self.request('POST', '/api/result-file-access', data)
        self.assertEqual(200, status)
        self.assertEqual({'ok': True, 'path': str(path)}, payload)
        status, payload = self.request('GET', route)
        self.assertEqual(200, status)
        self.assertNotIn('code', payload)

    def test_open_route_has_same_gate_and_does_not_open_before_confirmation(self):
        sid = self.task()
        path = self.file()
        self.link(sid, path)
        with patch('local_app.external_apps.open_document', return_value={'ok': True}) as opened:
            status, payload = self.request('POST', '/api/open', {'id': sid, 'path': str(path)})
            self.assertEqual(403, status)
            self.assertEqual('external_result_confirmation_required', payload['code'])
            opened.assert_not_called()
            token = payload['resultFile']['token']
            status, _ = self.request('POST', '/api/result-file-access',
                                    {'id': sid, 'token': token, 'path': str(path)})
            self.assertEqual(400, status)
            opened.assert_not_called()
            status, _ = self.request('POST', '/api/result-file-access', {'id': sid, 'token': token})
            self.assertEqual(200, status)
            status, _ = self.request('POST', '/api/open', {'id': sid, 'path': str(path)})
            self.assertEqual(200, status)
            opened.assert_called_once_with(path, 'open')


if __name__ == '__main__':
    unittest.main()
