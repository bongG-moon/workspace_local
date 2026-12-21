"""Historical answer handoffs use only the reviewed AX prefix, never native resume."""
from copy import deepcopy
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import uuid

from local_app import task_handoff
from local_app.server import Handler
from tests import test_workspace_task_handoff as fixture


def turn(key, question, answer):
    timing = dict(runId=key, startedAt=5, finishedAt=6, durationMs=1000, status='done')
    return [dict(entryId=uuid.uuid4().hex, role='user', text=question, runId=key, runTiming=timing),
            dict(entryId=uuid.uuid4().hex, role='assistant', text=answer, runId=key)]


class AnswerBranchTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixture.TaskHandoffTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.app = self.fixture.app
        self.sid = self.app.create(str(self.fixture.work), True, title='출고 정산')['id']
        self.parent = self.app.get(self.sid)
        self.messages = turn('one', '정산 기준은?', '선택한 답변') + turn('two', '제외할 요청', '제외할 답변')
        self.parent.update(messages=self.messages, sessionId=str(uuid.uuid4()), lastRunId='two', state='done')
        self.entry = self.messages[1]['entryId']

    def preview(self):
        return self.app.answer_branch(self.sid, self.entry, preview=True)

    def create(self, preview):
        return self.app.answer_branch(self.sid, self.entry, confirmation_token=preview['confirmationToken'])['session']

    def test_only_reviewed_prefix_delivered_once_across_restart_using_local_fixture(self):
        self.app.send(self.sid, '이후 대화도 제외', [])
        fixture.until(lambda: self.parent['state'] == 'done')
        folder = self.fixture.config / 'projects' / 'sample-work'
        original = folder / (self.parent['sessionId'] + '.jsonl')
        before = original.read_bytes()
        with patch.object(task_handoff, 'summarize', side_effect=AssertionError('no model call')):
            preview = self.preview()
            self.assertNotIn('제외', str(preview))
            self.assertIn('정산 기준은?', preview['summary'])
            self.assertIn('선택한 답변', preview['summary'])
            child = self.create(preview)
            with self.assertRaises(ValueError):
                self.create(preview)
        self.assertEqual(child['handoff']['sourceEntryId'], self.entry)
        self.assertEqual(child['handoff']['summary'], preview['summary'])
        self.assertEqual(child['handoff']['summaryMethod'], 'answer-excerpt')
        self.assertEqual(child['workspace'], self.parent['workspace'])
        self.assertIsNone(child['sessionId'])
        self.assertEqual(child['messages'], [])
        self.assertIsNone(child['branch'])
        self.assertEqual([original], list(folder.glob('*.jsonl')))
        self.app.close()
        self.app = self.fixture.open_app()
        saved = self.app.get(child['id'])
        self.assertEqual(saved['handoff']['sourceEntryId'], self.entry)
        for prompt in ('다른 안을 작성해 줘.', '첫 요청 이후'):
            self.app.send(child['id'], prompt, [])
            fixture.until(lambda: saved['state'] == 'done')
        self.assertNotEqual(saved['sessionId'], self.parent['sessionId'])
        received = [json.loads(line)['message']['content'] for line in
                    (folder / (saved['sessionId'] + '.jsonl')).read_bytes().splitlines()]
        self.assertIn(preview['summary'], received[0])
        self.assertNotIn('제외', received[0])
        self.assertEqual(received[1], '첫 요청 이후')
        self.assertEqual(original.read_bytes(), before)

    def test_preserves_ordinary_controls_but_never_inherits_bypass_permission(self):
        self.parent['_sessionControls'] = {'permissionMode': 'plan', 'effort': 'high'}
        first = self.app.get(self.create(self.preview())['id'])
        self.assertEqual(first['_sessionControls'], self.parent['_sessionControls'])
        self.parent.update(_allowBypass=True, _sessionControls={'permissionMode': 'bypassPermissions'})
        second = self.app.get(self.create(self.preview())['id'])
        self.assertEqual(second['_sessionControls']['permissionMode'], 'default')
        self.assertNotIn('_allowBypass', second)

    def test_valid_old_answer_while_later_request_is_pending(self):
        self.messages.pop()
        self.messages[-1].pop('runTiming')
        self.parent.update(state='running', pendingRunId='two')
        before = deepcopy(self.messages)
        child = self.create(self.preview())
        self.assertNotIn('제외', str(child['handoff']))
        self.assertEqual(self.parent['state'], 'running')
        self.assertEqual(self.messages, before)

    def test_reject_stale_history_settings_wrong_entry_and_missing_confirmation(self):
        token = self.preview()['confirmationToken']
        with self.assertRaises(ValueError):
            self.app.answer_branch(self.sid, self.messages[3]['entryId'], confirmation_token=token)
        with self.assertRaises(ValueError):
            self.app.answer_branch(self.sid, self.entry)
        self.messages[-1]['text'] = '검토 이후 변경'
        with self.assertRaises(ValueError):
            self.create({'confirmationToken':token})
        preview = self.preview()
        self.messages[1]['text'] += ' 교체'
        with self.assertRaises(ValueError):
            self.create(preview)
        preview = self.preview()
        self.parent['_sessionControls'] = {'permissionMode': 'manual'}
        with self.assertRaises(ValueError):
            self.create(preview)
        preview = self.preview()
        self.parent['trusted'] = False
        with self.assertRaises(ValueError):
            self.create(preview)
        self.assertEqual(list(self.app.sessions), [self.sid])

    def test_reject_incomplete_unrelated_background_and_pre_clear_answers(self):
        for field, value in [('entryId', '0' * 32), ('role', 'user'), ('backgroundReply', True),
                             ('pending', True), ('interrupted', True), ('workspaceDetached', True)]:
            with self.subTest(field=field), patch.dict(self.messages[1], {field:value}), self.assertRaises(ValueError):
                self.preview()
        for status in ('stopped', 'error', 'unknown'):
            with patch.dict(self.messages[0]['runTiming'], status=status), self.assertRaises(ValueError):
                self.preview()
        with patch.dict(self.messages[2], text='/clear'), self.assertRaises(ValueError):
            self.preview()
        with patch.dict(self.messages[0], runTiming=None), self.assertRaises(ValueError):
            self.preview()
        with patch.dict(self.messages[-1], runId='one'), self.assertRaises(ValueError):
            self.preview()
        with patch.dict(self.messages[-1], entryId=self.entry), self.assertRaises(ValueError):
            self.preview()
        with patch.dict(self.parent, kind='chat'), self.assertRaises(ValueError):
            self.preview()

    def test_excerpt_omits_older_context_after_clear_redacts_and_bounds_long_answer(self):
        self.messages[:0] = turn('older', '지운 요청', '지운 답변') + turn('reset', '/clear', '초기화')
        self.messages[4]['text'] = '선택한 요청 password=EXAMPLE_SECRET'
        self.messages[5]['text'] = '답변 시작 ' + '오래된 문장 ' * 10000
        excerpt = self.preview()['summary']
        self.assertLessEqual(len(excerpt), task_handoff.MAX_NOTE)
        self.assertIn('선택한 요청', excerpt)
        self.assertIn('답변 시작', excerpt)
        self.assertIn('일부 생략', excerpt)
        self.assertNotIn('EXAMPLE_SECRET', excerpt)
        self.assertNotIn('지운', excerpt)
        self.assertNotIn('제외', excerpt)

    def test_route_accepts_server_bound_fields_only_and_rolls_back_failed_save(self):
        handler = SimpleNamespace(server=SimpleNamespace(app=self.app), reply=lambda value:value)
        route = '/api/session/answer-branch'
        fields = dict(id=self.sid, entryId=self.entry)
        preview = Handler.dispatch_post(handler, route + '-preview', fields)
        for data in (fields, dict(fields, summary='forged', confirmationToken=preview['confirmationToken'])):
            with self.assertRaises(ValueError):
                Handler.dispatch_post(handler, route, data)
        with patch.object(self.app, 'save', side_effect=OSError('fixture')), self.assertRaises(OSError):
            Handler.dispatch_post(handler, route, dict(fields, confirmationToken=preview['confirmationToken']))
        self.assertEqual(list(self.app.sessions), [self.sid])
        self.assertFalse((Path(self.fixture.work)/'summary-call.json').exists())
