"""Verified native answer forks and separately confirmed AX excerpt handoffs."""
from copy import deepcopy
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import uuid

from local_app import bridge, conversation_fork, task_handoff
from local_app.session_reconcile import new_messages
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

    def native(self):
        self.app.info['help'] += ' --resume-session-at <uuid>'
        path = self.fixture.config / 'projects' / 'work' / (self.parent['sessionId'] + '.jsonl')
        path.parent.mkdir(parents=True)
        rows = []
        for m in self.messages:
            role, text = m['role'], m['text']
            if m.get('files'):
                text += '\n\n사용자가 선택한 원본 파일 경로(JSON):\n' + json.dumps(m['files'], ensure_ascii=False)
            rows.append(dict(type=role, message=dict(role=role, content=text), cwd=self.parent['workspace'],
                             uuid=str(uuid.uuid4()), parentUuid=rows[-1]['uuid'] if rows else None,
                             sessionId=self.parent['sessionId']))
        path.write_text(''.join(json.dumps(row) + '\n' for row in rows), encoding='utf-8')
        return rows, path

    def test_bound_child_has_no_handoff_permissions_or_unrelated_history(self):
        self.messages[0]['text'] = '기준' * 4000
        self.parent['_sessionControls'] = dict(permissionMode='bypassPermissions', effort='high')
        self.parent['_allowBypass'] = True
        rows, path = self.native()
        before = path.read_bytes()
        self.messages[1]['_nativeUuid'] = rows[1]['uuid']
        self.assertNotIn('_nativeUuid', str(self.app.public(self.parent)['messages']))
        with patch('subprocess.Popen', side_effect=AssertionError('unexpected CLI launch')):
            preview = self.preview()
            self.assertEqual('native-branch', preview['summaryMethod'])
            self.assertEqual(2, preview['messageCount'])
            self.assertNotIn('summary', preview)
            self.assertNotIn('제외', str(preview))
            child = self.create(preview)
        self.assertNotIn('handoff', child)
        self.assertNotIn('sourceMessageId', child['branch'])
        self.assertEqual(self.entry, child['branch']['sourceEntryId'])
        self.assertEqual([m['text'] for m in self.messages[:2]], [m['text'] for m in child['messages']])
        self.assertNotEqual(self.entry, child['messages'][1]['entryId'])
        item = self.app.get(child['id'])
        self.assertEqual({'permissionMode':'default', 'effort':'high'}, item['_sessionControls'])
        self.assertNotIn('_allowBypass', item)
        options = self.app._resume_options(item)
        self.assertEqual(rows[1]['uuid'], options['answer_fork']['sourceMessageId'])
        self.assertNotEqual(options['new_session_id'], options['resume'])
        self.assertEqual(before, path.read_bytes())
        with self.assertRaises(ValueError):
            self.create(preview)

    def test_wrapped_prompt_reconciles_without_copying_an_attachment_grant(self):
        self.messages[0]['files'] = ['private-source.txt']
        rows, _ = self.native()
        child = self.create(self.preview())
        self.assertNotIn('private-source', str(child))
        mirror = self.app.get(child['id'])['messages']
        self.assertNotIn('files', mirror[0])
        self.assertNotIn('_handoffPromptDigest', child['messages'][0])
        external = [dict(role=row['type'], text=row['message']['content']) for row in rows]
        self.assertEqual(2, len(new_messages(mirror, external)))

    def test_native_preview_never_silently_switches_to_excerpt(self):
        _, path = self.native()
        preview = self.preview()
        self.assertEqual('native-branch', preview['summaryMethod'])
        path.write_text('{}\n', encoding='utf-8')
        with self.assertRaises(ValueError):
            self.create(preview)
        self.assertEqual([self.sid], list(self.app.sessions))
        fallback = self.preview()
        self.assertTrue(fallback['fallbackReason'])
        self.assertEqual('answer-excerpt', fallback['summaryMethod'])
        self.assertEqual(fallback['summary'], self.create(fallback)['handoff']['summary'])

    def test_point_revalidated_before_launch_and_only_later_appends_accepted(self):
        rows, path = self.native()
        child = self.create(self.preview())
        branch = self.app.get(child['id'])['branch']
        with path.open('a', encoding='utf-8') as f:
            f.write(json.dumps(dict(rows[2], uuid=str(uuid.uuid4()), parentUuid=rows[-1]['uuid'])) + '\n')
        conversation_fork.validate_fork_source(branch, self.fixture.config, self.parent['workspace'])
        rows[0]['message']['content'] = 'changed earlier'
        path.write_text(''.join(json.dumps(row) + '\n' for row in rows), encoding='utf-8')
        with patch('subprocess.Popen', side_effect=AssertionError('must not launch')), self.assertRaises(bridge.BridgeError):
            self.app.send(child['id'], '분기 확인이 실패하면 보내지 않음', [])
        self.assertEqual(2, len(self.app.get(child['id'])['messages']))

    def test_hidden_flag_requires_positive_parser_evidence_and_fork_pair(self):
        rows, _ = self.native()
        self.app.info['help'] = self.app.info['help'].split(' --resume-session-at')[0]
        result = SimpleNamespace(returncode=1, stderr="error: unknown option '--resume-session-at'")
        with patch.object(bridge, 'run_owned', return_value=result) as probe:
            self.assertEqual('answer-excerpt', self.preview()['summaryMethod'])
            result.stderr = "error: option '--resume-session-at <message id>' argument missing"
            self.assertEqual('native-branch', self.preview()['summaryMethod'])
            self.assertEqual(['--help', '--resume-session-at'], probe.call_args.args[0][-2:])
        args = self.app.command, self.app.info, self.parent['sessionId']
        options = dict(fork_session=True, new_session_id=str(uuid.uuid4()))
        with self.assertRaises(ValueError):
            bridge.cli_arguments(*args, resume_session_at=rows[1]['uuid'])
        with self.assertRaises(ValueError):
            bridge.cli_arguments(*args, **options, resume_session_at='--bad')
        argv = bridge.cli_arguments(*args, **options, resume_session_at=rows[1]['uuid'])
        self.assertIn('--fork-session', argv)
        self.assertIn('--resume-session-at=' + rows[1]['uuid'], argv)
        self.assertNotIn('--resume-session-at=' + rows[1]['uuid'], bridge.cli_arguments(*args, **options))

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
