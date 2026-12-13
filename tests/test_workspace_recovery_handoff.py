"""App-history recovery never requires or changes a native transcript."""
from concurrent.futures import ThreadPoolExecutor
import copy
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
import uuid

from local_app import recovery_handoff as recovery
from local_app import task_handoff
from local_app.owned_process import CancelledError
from local_app.server import LocalApp

FIXTURE = Path(__file__).parent / 'fixtures' / 'recovery_handoff_cli.py'
# Claude Code 2.1.330's public help omits the supported --max-turns option.
# Keep that omission here instead of manufacturing help from every launch arg.
INFO = {'help': ' '.join((*task_handoff.REQUIRED_FLAGS, '--session-id', '--resume',
                         '--permission-mode <mode> (choices: "default", "manual")')),
        'version': '2.1.330 (Claude Code)'}


class RecoveryHandoffTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='ax-recovery-handoff-')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.old = self.root / 'old'; self.old.mkdir()
        self.target = self.root / 'target'; self.target.mkdir()
        (self.target / '.claude').mkdir()
        (self.target / '.claude' / 'CLAUDE.md').write_text('Existing project rules', encoding='utf-8')
        self.config = self.root / 'config'
        environment = patch.dict(os.environ, {'CLAUDE_CONFIG_DIR': str(self.config)})
        environment.start(); self.addCleanup(environment.stop)
        self.app = self.open_app()
        self.sid = self.app.create(str(self.old), True, title='보고서 검토')['id']
        self.native = str(uuid.uuid4())
        self.item = self.app.get(self.sid)
        self.item.update(sessionId=self.native, state='done',
                         messages=[{'role': 'user', 'text': '보고서의 목표는 지난달 합계를 검증하는 것입니다.'},
                                   {'role': 'assistant', 'text': '초안을 작성했고 합계 검증은 남아 있습니다.'}])
        self.app.save(self.sid)
        self.old.rename(self.root / 'moved-old')
        check = self.app.check_workspace_recovery(self.sid, str(self.old), 'connect', str(self.target))
        self.app.recover_workspace(self.sid, str(self.old), 'connect', str(self.target),
                                   check['confirmationToken'], trusted=True)

    def open_app(self):
        app = LocalApp(self.root / 'state', command=[sys.executable, '-B', str(FIXTURE.resolve())],
                       info=INFO, managed_workspace_root=self.root / 'managed')
        self.addCleanup(app.close)
        return app

    def wait(self, condition):
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            if condition():
                return
            time.sleep(.02)
        self.fail('Fixture did not settle')

    def preview(self):
        return recovery.preview(self.app, self.sid)

    def test_missing_native_history_preview_is_fresh_bounded_and_tool_free(self):
        self.assertNotIn('--max-turns', self.app.info['help'])
        self.assertFalse(self.config.exists())
        before = copy.deepcopy(self.item)
        result = self.preview()
        self.assertTrue(result['historyLimited'])
        self.assertEqual(str(self.target), result['workspace'])
        self.assertIn('합계를 검증', result['summary'])
        call = json.loads((self.config / 'summary-calls.jsonl').read_text().splitlines()[0])
        self.assertFalse(any(s.startswith('--resume') or s == '--fork-session' for s in call['args']))
        for flag in ('--safe-mode', '--no-session-persistence', '--strict-mcp-config', '--tools=',
                     '--disallowedTools=*', '--disable-slash-commands', '--no-chrome'):
            self.assertIn(flag, call['args'])
        self.assertEqual('1', call['args'][call['args'].index('--max-turns') + 1])
        self.assertIn('지난달 합계', call['input'])
        self.assertLessEqual(len(call['input'].encode('utf-8')), recovery.MAX_INPUT_BYTES)
        self.assertEqual(before, self.item)
        self.assertEqual(list(self.app.sessions), [self.sid])
        self.assertEqual('Existing project rules', (self.target / '.claude' / 'CLAUDE.md').read_text())

    def test_hidden_safety_option_is_still_passed_and_never_removed_on_rejection(self):
        self.item['modelOverride'] = 'sonnet'
        before = copy.deepcopy(self.item)
        for flag in (*task_handoff.REQUIRED_FLAGS, '--session-id'):
            with self.subTest(flag=flag):
                self.app.info = {**INFO, 'help': INFO['help'].replace(flag, '')}
                rejected = subprocess.CompletedProcess([], 1, b'', b'unknown option')
                with patch.object(task_handoff, 'run_owned', return_value=rejected) as run:
                    result = self.preview()
                run.assert_called_once()
                self.assertTrue(any(arg == flag or arg.startswith(flag + '=') for arg in run.call_args.args[0]))
                self.assertEqual('app-excerpt', result['summaryMethod'])
                self.assertEqual({}, self.app._handoff_jobs)
                self.assertEqual([self.sid], list(self.app.sessions))
                self.assertEqual(before, self.item)

    def test_cli_rejection_keeps_original_without_retry_or_weaker_flags(self):
        before = copy.deepcopy(self.item)
        rejected = subprocess.CompletedProcess([], 1, b'', b"error: unknown option '--max-turns'")
        with patch.object(task_handoff, 'run_owned', return_value=rejected) as run:
            result = self.preview()
        run.assert_called_once()
        args = run.call_args.args[0]
        self.assertEqual('1', args[args.index('--max-turns') + 1])
        self.assertIn('--tools=', args)
        self.assertEqual('app-excerpt', result['summaryMethod'])
        self.assertEqual({}, self.app._handoff_jobs)
        self.assertEqual([self.sid], list(self.app.sessions))
        self.assertEqual(before, self.item)

    def test_more_than_one_summary_turn_is_rejected(self):
        before = copy.deepcopy(self.item)
        def multiple_turns(args, **kwargs):
            session = next(value.split('=', 1)[1] for value in args if value.startswith('--session-id='))
            note = dict(progress=['초안 완료'], decisions=[], remaining=[])
            result = dict(type='result', subtype='success', is_error=False, num_turns=2,
                          session_id=session, result=json.dumps(note))
            return subprocess.CompletedProcess(args, 0, json.dumps(result).encode(), b'')
        with patch.object(task_handoff, 'run_owned', side_effect=multiple_turns):
            result = self.preview()
        self.assertEqual('app-excerpt', result['summaryMethod'])
        self.assertNotIn('초안 완료', result['summary'])
        self.assertEqual({}, self.app._handoff_jobs)
        self.assertEqual([self.sid], list(self.app.sessions))
        self.assertEqual(before, self.item)

    def test_cancelled_summary_releases_reservation_and_keeps_original(self):
        before = copy.deepcopy(self.item)
        def cancelled(args, **kwargs):
            kwargs['cancel_event'].set()
            raise CancelledError()
        with patch.object(task_handoff, 'run_owned', side_effect=cancelled) as run:
            with self.assertRaisesRegex(ValueError, '취소'):
                self.preview()
        run.assert_called_once()
        self.assertEqual({}, self.app._handoff_jobs)
        self.assertEqual({}, self.app._recovery_handoff_previews)
        self.assertEqual([self.sid], list(self.app.sessions))
        self.assertEqual(before, self.item)

    def test_confirm_creates_fresh_child_and_keeps_source_and_authority_separate(self):
        self.item.update(_allowBypass=True, modelOverride='sonnet')
        before = copy.deepcopy(self.item)
        note = self.preview()
        with patch('local_app.bridge.subprocess.Popen') as launch:
            child = recovery.commit(self.app, self.sid, note['confirmationToken'])['session']
        launch.assert_not_called()
        self.assertEqual(before, self.item)
        self.assertNotEqual(self.sid, child['id'])
        self.assertIsNone(child['sessionId'])
        self.assertEqual([], child['messages'])
        self.assertEqual([], child['artifacts'])
        row = self.app.get(child['id'])
        self.assertNotIn('_allowBypass', row)
        self.assertEqual({'permissionMode': 'default'}, row['_sessionControls'])
        self.assertEqual({'resume': None, 'require_workspace_identity': True}, self.app._resume_options(row))
        self.assertEqual('app-history', row['handoff']['source'])
        self.assertEqual(self.native, self.item['sessionId'])
        self.assertEqual(child['id'], recovery.commit(self.app, self.sid, note['confirmationToken'])['session']['id'])

    def test_first_request_inherits_once_and_restart_resumes_only_new_native_id(self):
        draft = self.preview()
        child = recovery.commit(self.app, self.sid, draft['confirmationToken'])['session']
        sid = child['id']
        self.app.send(sid, '계속 검증해 주세요.', [])
        self.wait(lambda: self.app.get(sid)['state'] == 'done')
        native = self.app.get(sid)['sessionId']
        self.assertNotEqual(self.native, native)
        self.app.send(sid, '다음 질문입니다.', [])
        self.wait(lambda: self.app.get(sid)['state'] == 'done')
        self.app.close()
        self.app = self.open_app()
        self.app.send(sid, '다시 이어갑니다.', [])
        self.wait(lambda: self.app.get(sid)['state'] == 'done')
        self.assertEqual(native, self.app.get(sid)['sessionId'])
        rows = [json.loads(s) for s in (self.config / (native + '.jsonl')).read_text().splitlines()]
        self.assertEqual(3, len(rows))
        self.assertIn('앱에 보관된 이전 업무 기록', rows[0]['prompt'])
        self.assertIn('합계를 검증', rows[0]['prompt'])
        self.assertEqual('다음 질문입니다.', rows[1]['prompt'])
        self.assertEqual('다시 이어갑니다.', rows[2]['prompt'])
        self.assertTrue(all(row['cwd'] == str(self.target) for row in rows))
        self.assertEqual(self.native, self.app.get(self.sid)['sessionId'])

    def test_cancel_stops_owned_summary_process_and_frees_the_next_preview(self):
        sleeper = self.root / 'slow-summary.py'
        sleeper.write_text("from pathlib import Path\nimport time\nPath('busy').touch()\ntime.sleep(10)\n")
        request = 'e' * 32
        with patch.object(self.app, 'command', [sys.executable, '-B', str(sleeper)]), ThreadPoolExecutor(1) as pool:
            pending = pool.submit(self.app.preview_recovery_handoff, self.sid, request_id=request)
            self.wait(lambda: (self.target / 'busy').exists())
            self.assertTrue(self.app.cancel_recovery_handoff(self.sid, request)['cancelled'])
            with self.assertRaisesRegex(ValueError, '취소'):
                pending.result(2)
        self.assertEqual({}, self.app._handoff_jobs)
        self.assertEqual({}, self.app._recovery_handoff_previews)
        self.assertEqual('claude', self.app.preview_recovery_handoff(self.sid, request_id='f' * 32)['summaryMethod'])
        self.assertEqual([self.sid], list(self.app.sessions))

    def test_explicit_retry_refreshes_excerpt_once_and_preserves_confirmed_child(self):
        first_id, retry_id = 'a' * 32, 'b' * 32
        results = [task_handoff.HistorySummaryUnavailable(), '다시 정리한 요약']
        with patch.object(task_handoff, 'summarize_history', side_effect=results) as summary:
            first = recovery.preview(self.app, self.sid, request_id=first_id)
            self.assertEqual('app-excerpt', first['summaryMethod'])
            self.assertEqual(first, self.preview())
            retry = recovery.preview(self.app, self.sid, refresh=True, request_id=retry_id)
            self.assertEqual('claude', retry['summaryMethod'])
            self.assertEqual('다시 정리한 요약', retry['summary'])
            self.assertNotEqual(first['confirmationToken'], retry['confirmationToken'])
            self.assertEqual(retry, recovery.preview(self.app, self.sid, refresh=True, request_id=retry_id))
            with self.assertRaisesRegex(ValueError, '다시 정리'):
                recovery.commit(self.app, self.sid, first['confirmationToken'])
            child = recovery.commit(self.app, self.sid, retry['confirmationToken'])['session']
            again = recovery.preview(self.app, self.sid, refresh=True, request_id='c' * 32)
            self.assertTrue(again['reused'])
            self.assertEqual(retry['summary'], again['summary'])
            existing = recovery.commit(self.app, self.sid, again['confirmationToken'])
            self.assertTrue(existing['reused'])
            self.assertEqual(child['id'], existing['session']['id'])
            self.assertEqual(2, summary.call_count)

    def test_cancel_before_request_only_rejects_that_preview_and_never_stops_regular_handoff(self):
        request = 'a' * 32
        normal = self.app._handoff_jobs[self.sid] = threading.Event()
        self.assertFalse(recovery.cancel_preview(self.app, self.sid, request)['cancelled'])
        self.assertFalse(normal.is_set())
        self.app._handoff_jobs.pop(self.sid)
        with patch.object(task_handoff, 'summarize_history', return_value='정상 요청') as summary:
            with self.assertRaisesRegex(ValueError, '취소'):
                recovery.preview(self.app, self.sid, request_id=request)
            self.assertEqual('정상 요청', recovery.preview(self.app, self.sid, request_id='b' * 32)['summary'])
            summary.assert_called_once()
        for n in range(24):
            recovery.cancel_preview(self.app, self.sid, f'{n:032x}')
        self.assertLessEqual(len(self.app._recovery_handoff_cancelled), 16)

    def test_existing_preview_is_reused_without_duplicate_summary(self):
        first = self.preview()
        with patch.object(task_handoff, 'summarize_history', side_effect=AssertionError('duplicate summary')):
            self.assertEqual(first, self.preview())

    def test_error_source_retry_after_restart_reuses_child_and_exact_summary(self):
        self.item['state'] = 'error'
        self.app.save(self.sid)
        first = self.preview()
        child = recovery.commit(self.app, self.sid, first['confirmationToken'])['session']
        self.app.close()
        self.app = self.open_app()
        self.item = self.app.get(self.sid)
        self.assertEqual('idle', self.item['state'])
        with patch.object(task_handoff, 'summarize_history', side_effect=AssertionError('duplicate summary')):
            retry = self.preview()
        self.assertEqual(first['summary'], retry['summary'])
        self.assertEqual(child['id'], recovery.commit(self.app, self.sid, retry['confirmationToken'])['session']['id'])
        self.assertEqual(2, len(self.app.sessions))

    def test_runtime_model_reset_after_restart_reuses_confirmed_child(self):
        self.item['modelOverride'] = 'sonnet'
        first = self.preview()
        child = recovery.commit(self.app, self.sid, first['confirmationToken'])['session']
        self.app.close()
        self.app = self.open_app()
        self.item = self.app.get(self.sid)
        self.assertIsNone(self.item.get('modelOverride'))
        with patch.object(task_handoff, 'summarize_history', side_effect=AssertionError('duplicate summary')):
            retry = self.preview()
        self.assertEqual(first['summary'], retry['summary'])
        self.assertEqual(child['id'], recovery.commit(self.app, self.sid, retry['confirmationToken'])['session']['id'])
        self.assertEqual(2, len(self.app.sessions))

    def test_persisted_long_history_and_metadata_normalization_reuses_confirmed_child(self):
        self.item['messages'] = [
            {'role': 'user' if i % 2 == 0 else 'assistant',
             'text': f'요청 {i} ' + '계속 확인할 내용 ' * 12000,
             'runtimeOnly': {'temporary': i}, 'createdAt': -1}
            for i in range(6)]
        self.app.save(self.sid)
        original = copy.deepcopy(self.item['messages'])
        first = self.preview()
        child = recovery.commit(self.app, self.sid, first['confirmationToken'])['session']
        self.assertEqual(original, self.item['messages'])
        self.app.close()
        self.app = self.open_app()
        self.item = self.app.get(self.sid)
        self.assertEqual(5, len(self.item['messages']))
        self.assertTrue(all(len(m['text']) == 100000 for m in self.item['messages']))
        self.assertTrue(all('runtimeOnly' not in m and 'createdAt' not in m for m in self.item['messages']))
        with patch.object(task_handoff, 'summarize_history', side_effect=AssertionError('duplicate summary')):
            retry = self.preview()
        self.assertEqual(first['summary'], retry['summary'])
        self.assertEqual(child['id'], recovery.commit(self.app, self.sid, retry['confirmationToken'])['session']['id'])
        self.assertEqual(2, len(self.app.sessions))

    def test_ordinary_task_status_does_not_hash_history(self):
        self.item.pop('workspaceRecovery')
        with patch.object(recovery, '_messages', side_effect=AssertionError('unneeded history scan')):
            status = recovery.availability(self.app, self.item)
        self.assertEqual({'canHandoff': False, 'hasHandoffHistory': False, 'handoffReason': ''}, status)

    def test_expired_preview_for_existing_child_reuses_reviewed_summary(self):
        first = self.preview()
        child = recovery.commit(self.app, self.sid, first['confirmationToken'])['session']
        self.app._recovery_handoff_previews[first['confirmationToken']]['expires'] = time.monotonic() - 1
        with patch.object(task_handoff, 'summarize_history', side_effect=AssertionError('duplicate summary')):
            retry = self.preview()
        self.assertEqual(first['summary'], retry['summary'])
        self.assertEqual(child['id'], recovery.commit(self.app, self.sid, retry['confirmationToken'])['session']['id'])

    def test_empty_or_corrupt_app_history_is_rejected_without_model(self):
        for messages in ([], [{'role': 'tool', 'text': 'not app history'}], [{'role': 'user', 'text': ''}],
                         [{'role': 'user', 'text': 1}]):
            with self.subTest(messages=messages):
                self.item['messages'] = messages
                with patch.object(task_handoff, 'summarize_history') as summarize:
                    with self.assertRaises(ValueError):
                        self.preview()
                summarize.assert_not_called()

    def test_preview_redacts_before_truncation_and_cache_does_not_keep_history(self):
        secret = 'sk-ant-' + 'X' * 40
        self.item['messages'] = [{'role': 'user', 'text': '목표 확인\npassword="secret-value"\n' + secret + '\n' + '본문 ' * 20000}]
        result = self.preview()
        call = json.loads((self.config / 'summary-calls.jsonl').read_text().splitlines()[0])
        self.assertNotIn(secret, call['input'])
        self.assertNotIn('secret-value', call['input'])
        self.assertIn('인증 정보 숨김', call['input'])
        entry = self.app._recovery_handoff_previews[result['confirmationToken']]
        self.assertNotIn('messages', entry)
        self.assertNotIn('input', entry)
        self.assertLess(len(json.dumps(entry)), 15000)

    def test_large_live_message_is_bounded_but_omitted_tail_change_invalidates_preview(self):
        self.item['messages'] = [{'role': 'user', 'text': '보고서 검토 ' * 30000}]
        token = self.preview()['confirmationToken']
        call = json.loads((self.config / 'summary-calls.jsonl').read_text().splitlines()[0])
        self.assertLessEqual(len(call['input'].encode('utf-8')), recovery.MAX_INPUT_BYTES)
        self.item['messages'][0]['text'] += '추가 결정'
        with self.assertRaisesRegex(ValueError, '바뀌었어요'):
            recovery.commit(self.app, self.sid, token)

    def test_many_messages_use_linear_byte_budget_and_keep_recent_chronology(self):
        self.item['messages'] = [{'role': 'user', 'text': f'요청 {i:03d} ' + '내용 ' * 3000}
                                 for i in range(150)]
        text, _, count = recovery._messages(self.item)
        payload = json.loads(text)
        self.assertLessEqual(len(text.encode('utf-8')), recovery.MAX_INPUT_BYTES)
        self.assertGreater(count, 1)
        self.assertLess(count, 150)
        self.assertTrue(payload['messages'][-1]['text'].startswith('요청 149'))
        indexes = [int(row['text'].split()[1]) for row in payload['messages']]
        self.assertEqual(sorted(indexes), indexes)

    def test_history_digest_cannot_confuse_text_with_a_message_boundary(self):
        one = {'messages': [{'role': 'user', 'text': 'one\n{"role": "assistant"}two'}]}
        two = {'messages': [{'role': 'user', 'text': 'one'}, {'role': 'assistant', 'text': 'two'}]}
        first, first_digest, _ = recovery._messages(one)
        second, second_digest, _ = recovery._messages(two)
        self.assertNotEqual(first, second)
        self.assertNotEqual(first_digest, second_digest)
        self.item['messages'] = one['messages']
        token = self.preview()['confirmationToken']
        self.item['messages'] = two['messages']
        with self.assertRaisesRegex(ValueError, '바뀌었어요'):
            recovery.commit(self.app, self.sid, token)

    def test_source_change_during_summary_aborts_without_child(self):
        def summary(*args):
            self.item['messages'].append({'role': 'user', 'text': '추가 결정'})
            return '유효한 요약'
        with patch.object(task_handoff, 'summarize_history', side_effect=summary):
            with self.assertRaisesRegex(ValueError, '바뀌었어요'):
                self.preview()
        self.assertEqual({}, self.app._handoff_jobs)
        self.assertEqual({}, self.app._recovery_handoff_previews)
        self.assertEqual([self.sid], list(self.app.sessions))

    def test_preview_model_change_during_summary_invalidates_confirmation(self):
        def summary(*args):
            self.item['modelOverride'] = 'sonnet'
            return '유효한 요약'
        with patch.object(task_handoff, 'summarize_history', side_effect=summary):
            with self.assertRaisesRegex(ValueError, '바뀌었어요'):
                self.preview()
        self.assertEqual({}, self.app._recovery_handoff_previews)

    def test_preview_is_invalidated_by_live_model_command_help_or_title_changes(self):
        original_command, original_info = list(self.app.command), dict(self.app.info)
        original = copy.deepcopy(self.item)
        for mutation in ('model', 'command', 'info', 'title'):
            with self.subTest(mutation=mutation):
                self.item.clear(); self.item.update(copy.deepcopy(original))
                self.app.command = list(original_command)
                self.app.info = dict(original_info)
                token = self.preview()['confirmationToken']
                if mutation == 'model': self.item['modelOverride'] = 'sonnet'
                elif mutation == 'command': self.app.command.append('--different-wrapper')
                elif mutation == 'info': self.app.info['version'] = '2.1.331 (Claude Code)'
                else: self.item['title'] = '새 제목'
                with self.assertRaisesRegex(ValueError, '바뀌었어요'):
                    recovery.commit(self.app, self.sid, token)
        self.assertEqual([self.sid], list(self.app.sessions))

    def test_stale_token_after_history_config_or_trust_change_is_rejected(self):
        original = copy.deepcopy(self.item)
        for mutation in ('history', 'config', 'trust'):
            with self.subTest(mutation=mutation):
                self.item.clear(); self.item.update(copy.deepcopy(original))
                token = self.preview()['confirmationToken']
                if mutation == 'history':
                    self.item['messages'].append({'role': 'assistant', 'text': '새 결과'})
                    with self.assertRaises(ValueError):
                        recovery.commit(self.app, self.sid, token)
                elif mutation == 'config':
                    with patch.dict(os.environ, {'CLAUDE_CONFIG_DIR': str(self.root / 'other-config')}):
                        with self.assertRaises(ValueError):
                            recovery.commit(self.app, self.sid, token)
                else:
                    self.item['trusted'] = False
                    with self.assertRaises(ValueError):
                        recovery.commit(self.app, self.sid, token)
        self.assertEqual([self.sid], list(self.app.sessions))

    def test_expired_and_cross_source_tokens_are_rejected(self):
        token = self.preview()['confirmationToken']
        self.app._recovery_handoff_previews[token]['expires'] = time.monotonic() - 1
        with self.assertRaises(ValueError):
            recovery.commit(self.app, self.sid, token)
        self.assertEqual({}, self.app._recovery_handoff_previews)
        token = self.preview()['confirmationToken']
        with self.assertRaises(ValueError):
            recovery.commit(self.app, str(uuid.uuid4()), token)

    def test_busy_source_and_peer_are_rechecked(self):
        token = self.preview()['confirmationToken']
        self.item['state'] = 'running'
        with self.assertRaises(ValueError):
            recovery.commit(self.app, self.sid, token)
        self.item['state'] = 'idle'
        peer = self.app.create(str(self.target), True)['id']
        self.app.get(peer)['state'] = 'running'
        with self.assertRaises(ValueError):
            recovery.commit(self.app, self.sid, token)

    def test_summary_failure_and_concurrent_preview_release_reservation(self):
        entered, release = threading.Event(), threading.Event()
        errors = []
        def summarize(*_):
            entered.set(); release.wait(3)
            raise ValueError('synthetic summary failure')
        def worker():
            try: self.preview()
            except ValueError as exc: errors.append(str(exc))
        with patch.object(task_handoff, 'summarize_history', side_effect=summarize):
            thread = threading.Thread(target=worker); thread.start()
            self.assertTrue(entered.wait(2))
            with self.assertRaises(ValueError): self.preview()
            release.set(); thread.join(4)
        self.assertFalse(thread.is_alive())
        self.assertEqual(1, len(errors))
        self.assertEqual({}, self.app._handoff_jobs)
        self.assertEqual({}, self.app._recovery_handoff_previews)

    def test_untrusted_and_missing_folder_are_unavailable(self):
        self.assertTrue(recovery.availability(self.app, self.item)['canHandoff'])
        self.item['trusted'] = False
        self.assertFalse(recovery.availability(self.app, self.item)['canHandoff'])
        self.item['trusted'] = True
        self.target.rename(self.root / 'moved-target')
        self.assertFalse(recovery.availability(self.app, self.item)['canHandoff'])

    def test_queue_schedule_and_uncertain_background_block_preview_and_commit(self):
        token = self.preview()['confirmationToken']
        for pending in ({'queue': [{'status': 'queued'}], 'schedules': []},
                        {'queue': [{'status': 'needs_review'}], 'schedules': []},
                        {'queue': [], 'schedules': [{'enabled': True}]}):
            with self.subTest(pending=pending), patch.object(self.app.dispatch.queue, 'snapshot', return_value=pending):
                with self.assertRaises(ValueError): self.preview()
                with self.assertRaises(ValueError): recovery.commit(self.app, self.sid, token)
        for state, limited in (('running', False), ('unknown', False), ('completed', True)):
            self.item['backgroundTaskState'] = {'revision': 1, 'connectionGeneration': 'original',
                'tasks': [{'taskId': 'job', 'state': state, 'startedAt': 1, 'updatedAt': 2}], 'limited': limited}
            with self.subTest(state=state):
                with self.assertRaises(ValueError): self.preview()
                with self.assertRaises(ValueError): recovery.commit(self.app, self.sid, token)

    def test_preview_cache_has_fixed_size_and_expiry(self):
        with patch.object(recovery, 'MAX_PREVIEWS', 2):
            for i in range(3):
                self.app._recovery_handoff_previews[str(i)] = {'sourceTaskId': 'other',
                    'key': str(i), 'expires': time.monotonic() + 30}
            token = self.preview()['confirmationToken']
        self.assertEqual(2, len(self.app._recovery_handoff_previews))
        self.assertIn(token, self.app._recovery_handoff_previews)
        for entry in self.app._recovery_handoff_previews.values():
            entry['expires'] = time.monotonic() - 1
        recovery.availability(self.app, self.item)
        self.assertEqual({}, self.app._recovery_handoff_previews)

    def test_persisted_handoff_source_metadata_is_strict_and_old_notes_still_valid(self):
        token = self.preview()['confirmationToken']
        child = recovery.commit(self.app, self.sid, token)['session']
        note = dict(self.app.get(child['id'])['handoff'])
        self.assertEqual(note, task_handoff.normalize_handoff(note))
        for key, value in [('source', 'native'), ('recoveryKey', 'bad'), ('summaryMethod', 'unknown')]:
            with self.assertRaises(ValueError):
                task_handoff.normalize_handoff({**note, key: value})
        old = {k: v for k, v in note.items() if k not in ('source', 'recoveryKey', 'summaryMethod')}
        self.assertEqual(old, task_handoff.normalize_handoff(old))


if __name__ == '__main__':
    unittest.main()
