"""A missing Claude transcript never requires changing or reconnecting the folder."""
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
import uuid

from local_app import task_handoff
from local_app.bridge import BridgeError
from local_app.server import LocalApp
from tests.test_workspace_recovery_handoff import FIXTURE, INFO


class MissingSessionHandoffTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='ax-missing-session-')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.folder = self.root / 'work'
        self.folder.mkdir()
        self.config = self.root / 'config'
        env = patch.dict(os.environ, {'CLAUDE_CONFIG_DIR': str(self.config)})
        env.start()
        self.addCleanup(env.stop)
        self.open_app()
        self.sid = self.app.create(str(self.folder), True, title='월별 검증')['id']
        self.native = str(uuid.uuid4())
        self.item = self.app.get(self.sid)
        self.item.update(sessionId=self.native, _missingResumeId=self.native, state='error', messages=[
            {'role': 'user', 'text': '월별 합계를 검토해 주세요.'},
            {'role': 'assistant', 'text': '합계표를 만들었습니다.'},
        ])
        self.app.save(self.sid)

    def open_app(self):
        self.app = LocalApp(self.root / 'state', command=[sys.executable, '-B', str(FIXTURE.resolve())],
                            info=INFO, managed_workspace_root=self.root / 'managed')
        self.addCleanup(self.app.close)

    def preview(self):
        return self.app.preview_recovery_handoff(self.sid)

    def commit(self, note):
        return self.app.commit_recovery_handoff(self.sid, note['confirmationToken'])['session']

    def test_recovery_is_bound_to_server_confirmed_native_identity(self):
        with patch.object(task_handoff, 'summarize_history') as summarize:
            for native, failure in ((self.native, None), (self.native, str(uuid.uuid4())),
                                    (None, None), ('not-an-id', 'not-an-id'), ('A' * 32, 'A' * 32)):
                with self.subTest(native=native, failure=failure):
                    self.item.update(sessionId=native, _missingResumeId=failure)
                    self.assertFalse(self.app.workspace_status(self.sid)['canHandoff'])
                    with self.assertRaises(ValueError):
                        self.preview()
            summarize.assert_not_called()

    def test_same_folder_preview_reuses_current_visible_conversation_only(self):
        for boundary in ({'role': 'user', 'text': '/clear'},
                         {'role': 'assistant', 'text': 'old path', 'workspaceDetached': True}):
            with self.subTest(boundary=boundary):
                self.item['messages'] = [{'role': 'user', 'text': 'PRIVATE-OTHER-WORK'}, boundary,
                                         {'role': 'user', 'text': '월별 합계를 검토해 주세요.'}]
                with patch.object(task_handoff, 'summarize_history', wraps=task_handoff.summarize_history) as summary:
                    note = self.app.preview_recovery_handoff(self.sid, refresh=True)
                self.assertTrue(summary.call_args.kwargs['same_folder'])
                self.assertEqual(1, note['messageCount'])
                call = json.loads((self.config / 'summary-calls.jsonl').read_text(encoding='utf-8').splitlines()[-1])
                self.assertFalse(any(arg.startswith('--resume') or arg == '--fork-session' for arg in call['args']))
                self.assertIn('--tools=', call['args'])
                self.assertIn('--no-session-persistence', call['args'])
                self.assertNotIn('PRIVATE-OTHER-WORK', call['input'])
                self.assertNotIn('old path', call['input'])
                self.assertIn('월별 합계', call['input'])
                self.assertEqual([self.sid], list(self.app.sessions))
                self.item['messages'][-1]['text'] = '/compact'
                self.assertFalse(self.app.workspace_status(self.sid)['canHandoff'])
                with self.assertRaises(ValueError):
                    self.preview()

    def test_excerpts_require_review_and_do_not_hide_auth_or_timeout_failures(self):
        for reason in ('auth', 'timeout', 'limit', 'cancelled'):
            with self.subTest(reason=reason), patch.object(task_handoff, 'summarize_history',
                    side_effect=task_handoff.SummaryError(reason, '진단 안내')):
                with self.assertRaises(task_handoff.SummaryError) as caught:
                    self.preview()
                self.assertEqual(reason, caught.exception.reason)
                self.assertFalse(self.app._recovery_handoff_previews)
        with patch.object(task_handoff, 'summarize_history',
                          side_effect=task_handoff.SummaryError('format', '형식 오류')):
            draft = self.preview()
        self.assertEqual('app-excerpt', draft['summaryMethod'])
        self.assertIn('월별 합계', draft['summary'])
        self.assertEqual([self.sid], list(self.app.sessions))

    def test_previously_confirmed_summary_cannot_reintroduce_detached_history(self):
        self.item['messages'].insert(0, {'role': 'user', 'text': 'EXCLUDED'})
        with patch.object(task_handoff, 'summarize_history', return_value='EXCLUDED'):
            original = self.commit(self.preview())
        self.item['messages'][0]['workspaceDetached'] = True
        with patch.object(task_handoff, 'summarize_history', return_value='새 요약'):
            draft = self.preview()
        self.assertEqual('새 요약', draft['summary'])
        self.assertNotEqual(original['id'], self.commit(draft)['id'])

    def test_rechecks_failed_resume_folder_usage_and_control_changes(self):
        self.assertTrue(self.app.workspace_status(self.sid)['canHandoff'])
        with patch.object(task_handoff, 'summarize_history', return_value='검토한 결과'):
            draft = self.preview()
            self.item.pop('_missingResumeId')
            with self.assertRaises(ValueError):
                self.commit(draft)
            self.item['_missingResumeId'] = self.native
            self.item['_sessionControls'] = {'permissionMode': 'plan'}
            with self.assertRaises(ValueError):
                self.commit(draft)
            self.item.pop('_sessionControls')
            other = self.app.get(self.app.create(str(self.folder), True)['id'])
            other['state'] = 'running'
            status = self.app.workspace_status(self.sid)
            self.assertFalse(status['canHandoff'])
            self.assertIn('다른 업무', status['handoffReason'])
            with self.assertRaises(ValueError):
                self.commit(draft)
            self.app._recovery_handoff_previews.clear()
            with self.assertRaises(ValueError):
                self.preview()
            other['state'] = 'idle'
            self.item['trusted'] = False
            with self.assertRaises(ValueError):
                self.preview()

    def test_trusted_idle_peer_is_not_modified_and_no_elevated_permission_transfers(self):
        peer = self.app.create(str(self.folder), True)['id']
        self.item.update(_allowBypass=True, _sessionControls={'model': 'sonnet', 'effort': 'high',
                         'permissionMode': 'bypassPermissions', 'anythingElse': 'secret'})
        with patch.object(task_handoff, 'summarize_history', return_value='검토한 결과'):
            recovered = self.app.get(self.commit(self.preview())['id'])
        self.assertNotIn('_allowBypass', recovered)
        self.assertEqual({'model': 'sonnet', 'effort': 'high', 'permissionMode': 'default'},
                         recovered['_sessionControls'])
        self.assertEqual([], self.app.get(peer)['messages'])
        self.assertTrue(self.item['_allowBypass'])
        self.assertEqual('bypassPermissions', self.item['_sessionControls']['permissionMode'])

    def test_normal_permission_survives_restart_preview_does_not_grant_recovery_again(self):
        self.item['_sessionControls'] = {'permissionMode': 'plan'}
        draft = self.preview()
        child = self.commit(draft)
        self.assertEqual(child['id'], self.commit(draft)['id'])
        self.assertEqual(str(self.folder), child['workspace'])
        self.assertIsNone(child['sessionId'])
        self.assertEqual([], child['messages'])
        self.assertEqual([], child['artifacts'])
        self.assertNotIn('workspaceRecovery', self.app.get(child['id']))
        self.assertEqual({'resume': None}, self.app._resume_options(self.app.get(child['id'])))
        self.app.close()
        self.open_app()
        self.item = self.app.get(self.sid)
        self.assertNotIn('_missingResumeId', self.item)
        self.assertFalse(self.app.workspace_status(self.sid)['canHandoff'])
        recovered = self.app.get(child['id'])
        self.assertEqual('plan', recovered['_sessionControls']['permissionMode'])
        self.assertEqual('app-history', recovered['handoff']['source'])
        self.assertEqual(self.native, self.item['sessionId'])
        self.item['_missingResumeId'] = self.native
        with patch.object(task_handoff, 'summarize_history', side_effect=AssertionError('duplicate summary')):
            self.assertEqual(child['id'], self.commit(self.preview())['id'])

    def test_first_user_request_starts_fresh_without_resending_the_original_request(self):
        self.item.pop('_missingResumeId')
        self.item['state'] = 'idle'
        with self.assertRaises(BridgeError) as missing:
            self.app.connect(self.sid)
        self.assertEqual('resume_session_not_found', missing.exception.code)
        self.assertTrue(self.app.workspace_status(self.sid)['canHandoff'])
        draft = self.preview()
        sid = self.commit(draft)['id']
        self.assertFalse((self.config / (self.native + '.jsonl')).exists())
        self.assertIsNone(self.app.get(sid)['sessionId'])
        for prompt in ('검증을 이어가 주세요.', '다음 질문입니다.'):
            self.app.send(sid, prompt, [])
            end = time.monotonic() + 8
            while self.app.get(sid)['state'] != 'done' and time.monotonic() < end:
                time.sleep(.02)
            self.assertEqual('done', self.app.get(sid)['state'])
        new_id = self.app.get(sid)['sessionId']
        self.assertNotEqual(self.native, new_id)
        wire = (self.config / (new_id + '.jsonl')).read_text(encoding='utf-8').splitlines()
        first, second = map(json.loads, wire)
        self.assertIn(draft['summary'], first['prompt'])
        self.assertEqual('다음 질문입니다.', second['prompt'])
        self.assertEqual(str(self.folder), first['cwd'])
        self.assertFalse((self.config / (self.native + '.jsonl')).exists())
