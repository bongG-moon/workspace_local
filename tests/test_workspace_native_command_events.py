"""Native slash command events update the app without replacing its history."""
import os
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
from types import SimpleNamespace
import uuid

from local_app.server import LocalApp
from local_app.bridge import ClaudeSession
from tests.test_workspace_frontend_state import HARNESS, NODE

ROOT = Path(__file__).resolve().parents[1]


class NativeCommandEventTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='workspace-native-commands-')
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        env = patch.dict(os.environ, {'CLAUDE_CONFIG_DIR': str(self.root/'profile')})
        env.start()
        self.addCleanup(env.stop)
        self.app = LocalApp(self.root/'state', demo=True)
        self.addCleanup(self.app.close)
        self.sid = self.app.create(str(self.root), True, title='Command fixture')['id']
        self.item = self.app.get(self.sid)
        self.native = str(uuid.uuid4())
        self.item.update(sessionId=self.native, state='running', lastRunId=str(uuid.uuid4()),
                         contextUsage={'percent': 80, 'usedTokens': 800, 'windowTokens': 1000},
                         messages=[{'role': 'user', 'text': '/clear', 'runId': 'old-turn'}],
                         connection={'sessionId': self.native, 'slashCommands': [{'name':'old'}],
                                     'reported': {'skills': True}, 'model': 'kept-model'})

    def test_commands_replace_full_list_without_clearing_context_or_model(self):
        reading = dict(self.item['contextUsage'])
        self.app.emit(self.sid, 'commands_changed', {'sessionId': self.native, 'slashCommands': []})
        self.assertEqual([], self.item['connection']['slashCommands'])
        self.assertEqual({'skills': True, 'commands': True}, self.item['connection']['reported'])
        self.assertEqual('kept-model', self.item['connection']['model'])
        self.assertEqual(reading, self.item['contextUsage'])
        self.assertEqual('running', self.item['state'])

    def test_unrelated_session_or_invalid_command_list_is_ignored(self):
        for data in ({'sessionId': str(uuid.uuid4()), 'slashCommands': []},
                     {'sessionId': self.native, 'slashCommands': None}):
            self.app.emit(self.sid, 'commands_changed', data)
        self.assertEqual([{'name':'old'}], self.item['connection']['slashCommands'])

    def test_clear_keeps_records_and_waits_for_real_init_identity_once(self):
        reset = {'sessionId': self.native, 'conversationId': str(uuid.uuid4()), 'trigger':'clear'}
        self.app.emit(self.sid, 'conversation_reset', reset)
        self.app.emit(self.sid, 'conversation_reset', reset)
        self.assertNotIn('contextUsage', self.item)
        self.assertEqual(2, len(self.item['messages']))
        self.assertEqual('/clear', self.item['messages'][0]['text'])
        self.assertIn('이전 기록은 앱에 남습니다', self.item['messages'][1]['text'])
        self.assertEqual(self.item['lastRunId'], self.item['messages'][1]['runId'])
        self.assertEqual('running', self.item['state'])
        self.assertIsNone(self.item['sessionId'])
        self.assertIsNone(self.item['connection']['sessionId'])
        self.assertEqual(1, sum(row['type']=='conversation_reset' for row in self.item['events']))
        next_native = str(uuid.uuid4())
        self.app.emit(self.sid, 'connected', {'sessionId': next_native})
        self.assertEqual(next_native, self.item['sessionId'])
        self.assertNotEqual(reset['conversationId'], self.item['sessionId'])

    def test_clear_retires_handoff_and_fork_before_new_init_preserving_profile(self):
        for existing_root in (None, str(self.root/'existing-profile')):
            with self.subTest(existing_root=existing_root):
                self.item['sessionId'] = self.native
                self.item['branch'] = {'childSessionId': self.native}
                self.item['handoff'] = {'configRoot': str(self.root/'handoff-profile'), 'summary': 'do not seed again'}
                self.item['_handoffSeedRun'] = self.item['lastRunId']
                self.item['messages'][0]['_handoffPromptDigest'] = 'a' * 64
                self.item.pop('importedConfigRoot', None)
                if existing_root:
                    self.item['importedConfigRoot'] = existing_root
                self.app.emit(self.sid, 'conversation_reset', {
                    'sessionId': self.native, 'conversationId': str(uuid.uuid4()), 'trigger': 'clear'})
                self.assertIsNone(self.item['sessionId'])
                for key in ('branch', 'handoff', '_handoffSeedRun'):
                    self.assertNotIn(key, self.item)
                expected_root = existing_root or str(self.root/'handoff-profile')
                self.assertEqual(expected_root, self.item['importedConfigRoot'])
                # The old identity must already be gone on disk if native init
                # never arrives (process crash or interrupted clear).
                index = json.loads((self.root/'state'/'history-index.json').read_text('utf-8'))
                saved = next(row for row in index['sessions'] if row['id'] == self.sid)
                self.assertIsNone(saved['sessionId'])
                self.assertNotIn('branch', saved)
                self.assertEqual(expected_root, saved['importedConfigRoot'])
                self.assertNotIn('_handoffPromptDigest', self.app.public(self.item)['messages'][0])

    def test_clear_followed_by_native_close_and_stop_cannot_restore_old_resume_id(self):
        bridge = ClaudeSession(['must-not-start'], {}, self.root,
                              lambda kind, data: self.app._emit_bridge(self.sid, bridge, kind, data))
        self.addCleanup(bridge.close)
        self.item['bridge'] = bridge
        bridge.session_id = bridge.resume_id = self.native
        bridge.busy = bridge._turn_submitted = True
        bridge.handle({'type': 'conversation_reset', 'session_id': self.native, 'trigger': 'clear',
                       'new_conversation_id': str(uuid.uuid4()), 'uuid': str(uuid.uuid4())})
        self.assertIsNone(self.item['sessionId'])
        bridge.close()
        bridge._emit_stopped({'runId': self.item['lastRunId']}, preserved=False)
        self.assertIsNone(self.item['sessionId'])
        self.assertIsNone(self.app.public(self.item)['connection']['sessionId'])
        self.assertEqual({'resume': None}, self.app._resume_options(self.item))

    def test_retired_child_clear_cannot_reuse_handoff_when_callbacks_were_detached(self):
        for pending in (True, False):
            with self.subTest(pending=pending):
                self.item['sessionId'] = self.native
                self.item['handoff'] = {'configRoot': str(self.root/'profile'), 'summary': 'old context'}
                self.item['branch'] = {'childSessionId': self.native}
                actual = str(uuid.uuid4())
                old = SimpleNamespace(_conversation_resets={'reset': True},
                    _conversation_reset_pending=(1, self.native) if pending else None,
                    session_id=self.native if pending else actual)
                # restart_connection captures after old.close(), while its event
                # callback is deliberately detached from the replacement.
                self.app._capture_native_identity(self.item, old)
                self.assertNotIn('handoff', self.item)
                self.assertNotIn('branch', self.item)
                self.assertEqual(str(self.root/'profile'), self.item['importedConfigRoot'])
                self.assertEqual(None if pending else actual, self.app._resume_options(self.item)['resume'])

    def test_live_clear_while_stopping_still_retires_previous_context(self):
        self.item['state'] = 'stopping'
        self.app.emit(self.sid, 'conversation_reset', {'sessionId': self.native,
            'conversationId': str(uuid.uuid4()), 'trigger': 'clear'})
        self.assertIsNone(self.item['sessionId'])
        self.assertEqual('stopping', self.item['state'])
        self.assertEqual('/clear', self.item['messages'][0]['text'])

    def test_late_or_invalid_clear_does_not_clear_history_context(self):
        for data in ({'sessionId': self.native, 'conversationId':'not-uuid', 'trigger':'clear'},
                     {'sessionId': str(uuid.uuid4()), 'conversationId':str(uuid.uuid4()), 'trigger':'clear'},
                     {'sessionId': self.native, 'conversationId':str(uuid.uuid4()), 'trigger':'compact'}):
            self.app.emit(self.sid, 'conversation_reset', data)
        self.item['state'] = 'done'
        self.app.emit(self.sid, 'conversation_reset', {'sessionId':self.native,'conversationId':str(uuid.uuid4()),'trigger':'clear'})
        self.assertEqual(1,len(self.item['messages']))
        self.assertEqual(80,self.item['contextUsage']['percent'])


@unittest.skipUnless(NODE, 'Node required')
class NativeCommandEventFrontendTests(unittest.TestCase):
    def run_case(self, case):
        result = subprocess.run([NODE, '-', str(ROOT/'local_app/web/app.js'), case],
                                input=HARNESS, capture_output=True, text=True, encoding='utf-8', timeout=10)
        self.assertEqual(0, result.returncode, result.stderr or result.stdout)

    def test_command_list_refresh_preserves_context_and_filters_stale_identity(self):
        self.run_case(r'''active={id:'A',sessionId:'native',state:'running',messages:[],contextUsage:{percent:80},
          connection:{sessionId:'native',model:'keep',reported:{skills:true},slashCommands:['old']}};
          let refreshes=0;globalThis.WorkspaceComposer={connectionChanged:()=>refreshes++};
          handleEvent({type:'commands_changed',data:{sessionId:'native',slashCommands:['fresh']}});
          assert.deepEqual(active.connection.slashCommands,['fresh']);assert.equal(active.contextUsage.percent,80);
          assert.equal(active.connection.model,'keep');assert.equal(active.connection.reported.skills,true);
          assert.equal(refreshes,1);
          handleEvent({type:'commands_changed',data:{sessionId:'other',slashCommands:[]}});
          assert.deepEqual(active.connection.slashCommands,['fresh']);assert.equal(refreshes,1);''')

    def test_pending_usage_accepts_first_reading_only_for_the_live_work_result(self):
        self.run_case(r'''active={id:'A',kind:'work',sessionId:'native',state:'running',messages:[],
          lastRunId:'run',connection:{sessionId:'native'}};
          refreshInspector=refreshSessionMeta=async()=>{};
          const finish=(fields={})=>handleEvent({type:'result',data:{
            lastRunId:'run',sessionId:'native',contextPending:true,...fields}});
          const update=(fields={})=>handleEvent({type:'context_usage',data:{
            runId:'run',sessionId:'native',contextUsage:{usedTokens:16700,windowTokens:220000,percent:8},...fields}});
          finish();
          update({runId:'other'});update({sessionId:'other'});update({contextUsage:null});
          assert.equal(active.contextUsage,null);assert.equal(active.contextPending,true);
          update();assert.equal(active.contextUsage.percent,8);assert.equal(active.contextPending,false);
          finish();handleEvent({type:'model_changed',data:{model:'another'}});update();
          assert.equal(active.contextUsage,null);assert.equal(active.contextPending,false);
          finish();handleEvent({type:'status',data:{state:'running',runId:'next'}});
          assert.equal(active.contextPending,false);
          finish({contextAutoCompacted:true});
          assert.equal(active.contextAutoCompacted,false);
          finish({contextCompacted:true,contextAutoCompacted:true});
          assert.equal(active.contextAutoCompacted,true);
          finish({contextCompacted:true});update();
          assert.equal(active.contextAutoCompacted,false);
          assert.equal(active.contextUsage,null);assert.equal(active.contextPending,false);''')

    def test_session_totals_refine_only_the_original_estimate(self):
        self.run_case(r'''active={id:'A',kind:'work',sessionId:'native',state:'done',lastRunId:'run',
          contextUsage:{usedTokens:16323,windowTokens:1000000,percent:2}};
          const refine=previousUsedTokens=>handleEvent({type:'context_usage',data:{
            runId:'run',sessionId:'native',previousUsedTokens,
            contextUsage:{usedTokens:16353,windowTokens:220000,modelWindowTokens:1000000,percent:2}}});
          refine(11000);assert.equal(active.contextUsage.percent,2);
          refine(16323);assert.equal(active.contextUsage.percent,2);
          assert.equal(active.contextUsage.usedTokens,16353);''')

    def test_clear_resets_context_only_and_does_not_invent_new_session(self):
        self.run_case(r'''active={id:'A',sessionId:'native',state:'running',messages:[{role:'user',text:'keep'}],contextUsage:{percent:80},connection:{sessionId:'native'},branch:{},handoff:{}};
          let refreshes=0;globalThis.WorkspaceProductivityActions={contextChanged:()=>refreshes++};
          handleEvent({type:'conversation_reset',data:{sessionId:'other',conversationId:'not-the-resume-id'}});
          assert.equal(active.contextUsage.percent,80);
          handleEvent({type:'conversation_reset',data:{sessionId:'native',conversationId:'not-the-resume-id'}});
          assert.equal(active.contextUsage,null);assert.equal(active.sessionId,null);assert.equal(active.state,'running');
          assert.equal(active.connection.sessionId,null);assert.equal(active.branch,undefined);assert.equal(active.handoff,undefined);
          assert.equal(refreshes,1);assert.equal(active.messages[0].text,'keep');''')
