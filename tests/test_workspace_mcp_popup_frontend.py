"""MCP popup state regressions using the shipped JS and a Node DOM double.

These checks exercise local command interception and delayed HTTP replies.
They do not launch Claude, connect an MCP server, or verify browser layout.
"""
import unittest

from tests import test_workspace_customizations_frontend as customizations


MCP_SETUP = r'''
boot={demo:false};active.state='done';active.kind='work';active.requests=[];active.messages=[];
const targets=new Map([['A',active]]),renderedConnections=[],messages=[];
renderConnection=info=>renderedConnections.push(info);toast=text=>messages.push(text);
const mcpCatalog=(options={})=>({status:options.state||'live',runtime:{state:options.state||'live',groups:{
  mcp:{reported:options.reported!==false,limited:options.limited===true,
    items:options.rows??[{name:'fixture-server',status:'connected',description:'Fixture connection'}]},
  tools:{reported:options.toolsReported!==false,limited:options.toolsLimited===true,
    items:options.tools??[{name:'mcp__fixture-server__read',server:'fixture-server',kind:'mcp',description:'Read fixture'}]}
}}});
let inventory=mcpCatalog();
api=async(path,body,signal)=>{
  calls.push({path,body,signal});
  if(path.startsWith('/api/capabilities?'))return inventory;
  if(path.startsWith('/api/customizations?'))return catalog();
  if(path.startsWith('/api/session?'))return targets.get(new URLSearchParams(path.split('?')[1]).get('id'));
  if(path==='/api/connect')return {connection:{connected:true,fixture:true}};
  throw Error('Unexpected request: '+path);
};
const descendants=node=>[node,...(node.children||[]).flatMap(descendants)];
const cards=()=>$('customizations-list').children.filter(node=>node.tagName==='ARTICLE');
const assertReadOnly=()=>assert.equal(calls.filter(call=>call.body!==undefined).length,0);
const assertReleased=()=>{
  assert.equal(taskOperations.size,0);
  assert.equal($('customizations-connect').disabled,false);
  for(const kind of ['skills','plugins','mcp'])assert.equal($('customizations-'+kind).disabled,false);
};
'''


@unittest.skipUnless(customizations.NODE, 'Node.js required')
class McpPopupFrontendTests(unittest.TestCase):
    def run_case(self, case):
        customizations.CustomizationsFrontendTests.run_case(self, MCP_SETUP + case)

    def test_local_commands_open_correct_tab_without_send_or_enqueue(self):
        for command, kind, endpoint in (
            ('mcp', 'mcp', '/api/capabilities?'),
            ('skill', 'skills', '/api/customizations?'),
            ('skills', 'skills', '/api/customizations?'),
            ('plugin', 'plugins', '/api/customizations?'),
        ):
            with self.subTest(command=command):
                self.run_case(r'''(async()=>{
                  active.state='running';let enqueued=0;
                  globalThis.WorkspaceWorkflow={isSubmitting:()=>false,send:()=>enqueued++};
                  $('prompt').value='/COMMAND';attachments=['C:/fixture/A/input.csv'];
                  drafts.set('other',{text:'다른 업무 초안',attachments:['other.csv']});
                  await submit();assert.equal(enqueued,0);assert.equal(calls.length,1);
                  assert.ok(calls[0].path.startsWith('ENDPOINT'));assertReadOnly();
                  assert.equal($('customizations-dialog').open,true);
                  assert.equal($('customizations-KIND').getAttribute('aria-pressed'),'true');
                  assert.equal($('prompt').value,'');assert.equal(active.state,'running');
                  assert.deepEqual(attachments,['C:/fixture/A/input.csv']);
                  assert.equal(drafts.get('A').text,'');
                  assert.deepEqual(drafts.get('A').attachments,attachments);
                  assert.equal(drafts.get('other').text,'다른 업무 초안');
                })()'''.replace('COMMAND', command).replace('ENDPOINT', endpoint).replace('KIND', kind))

    def test_arguments_do_not_send_or_consume_draft_and_attachments(self):
        for command in ('mcp', 'skill', 'skills', 'plugin'):
            with self.subTest(command=command):
                self.run_case(r'''(async()=>{
                  $('prompt').value='/COMMAND keep these arguments';attachments=['input.csv'];saveDraft();
                  await submit();assert.equal(calls.length,0);
                  assert.equal($('prompt').value,'/COMMAND keep these arguments');
                  assert.equal(drafts.get('A').text,$('prompt').value);
                  assert.deepEqual(attachments,['input.csv']);
                  assert.match(messages.at(-1),/전송하지 않았/);
                  assert.notEqual($('customizations-dialog').open,true);
                })()'''.replace('COMMAND', command))

    def test_opening_popup_preserves_regular_draft_and_later_typed_text(self):
        self.run_case(r'''(async()=>{
          $('prompt').value='작성 중 요청';attachments=['input.csv'];saveDraft();
          await WorkspaceCustomizations.open('mcp');
          assert.equal($('prompt').value,'작성 중 요청');assert.equal(drafts.get('A').text,'작성 중 요청');
          $('customizations-close').onclick();
          let finish;api=()=>new Promise(resolve=>finish=resolve);
          $('prompt').value='/mcp';const pending=submit();
          $('prompt').value='새로 작성한 요청';saveDraft();finish(inventory);await pending;
          assert.equal($('prompt').value,'새로 작성한 요청');assert.equal(drafts.get('A').text,'새로 작성한 요청');
          assert.deepEqual(attachments,['input.csv']);
        })()''')

    def test_unreported_empty_and_search_empty_are_distinct(self):
        self.run_case(r'''(async()=>{
          inventory=mcpCatalog({reported:false,rows:[]});await WorkspaceCustomizations.open('mcp');
          assert.match(flatText($('customizations-list')),/0개라는 뜻은 아닙니다/);
          inventory=mcpCatalog({rows:[]});await $('customizations-refresh').onclick();
          assert.match(flatText($('customizations-list')),/보고한 MCP 서버가 없/);
          assert.doesNotMatch(flatText($('customizations-list')),/제공되지 않았/);
          inventory=mcpCatalog();await $('customizations-refresh').onclick();
          $('customizations-search').value='no-match';$('customizations-search').oninput();
          assert.match(flatText($('customizations-list')),/검색 조건/);assertReadOnly();
        })()''')

    def test_last_seen_status_and_read_only_controls_are_explicit(self):
        self.run_case(r'''(async()=>{
          inventory=mcpCatalog({state:'last-seen'});await WorkspaceCustomizations.open('mcp');
          assert.match($('customizations-status').textContent,/연결이 종료/);
          assert.match(flatText(cards()[0]),/마지막 확인: 연결됨/);
          for(const id of ['customizations-scope-label','customizations-scope-hint',
            'customizations-help','customizations-settings-path','customizations-apply'])assert.equal($(id).hidden,true);
          assert.equal($('customizations-mcp-help').hidden,false);
          assert.equal($('customizations-connect').hidden,false);
          assert.equal(descendants($('customizations-list')).some(node=>node.tagName==='SELECT'),false);
          $('customizations-skills').onclick();await flush();
          assert.equal($('customizations-scope-label').hidden,false);
          assert.equal($('customizations-connect').hidden,true);
          assert.equal($('customizations-mcp-help').hidden,true);assertReadOnly();
        })()''')

    def test_demo_notice_precedes_live_and_last_seen_runtime_state(self):
        for state in ('live', 'last-seen'):
            with self.subTest(state=state):
                self.run_case(r'''(async()=>{
                  inventory={...mcpCatalog({state:'STATE'}),status:'demo'};
                  await WorkspaceCustomizations.open('mcp');
                  assert.match($('customizations-status').textContent,/체험용 목록/);
                  assert.match($('customizations-status').textContent,/실제 MCP 연결 상태가 아닙니다/);
                  assert.doesNotMatch($('customizations-status').textContent,/현재 업무의 연결에서 보고한|연결이 종료/);
                  assertReadOnly();
                })()'''.replace('STATE', state))

    def test_server_states_and_unknown_values_are_presented_as_text(self):
        self.run_case(r'''(async()=>{
          const states=['connected','pending','failed','disabled','needs-auth','needs_auth','not-known','constructor'];
          inventory=mcpCatalog({rows:states.map((status,index)=>({name:'server-'+index,status})),tools:[]});
          await WorkspaceCustomizations.open('mcp');
          const expected=['연결됨','연결 중','연결 실패','사용 안 함','인증 필요','인증 필요','상태 미확인','상태 미확인'];
          expected.forEach((label,index)=>assert.ok(flatText(cards()[index]).includes(label)));
          cards().forEach((card,i)=>assert.equal(flatText(card).includes('Claude Code 터미널을 열고 /mcp'),i===4||i===5));
          for(const state of ['last-seen','demo']) {
            inventory={...mcpCatalog({state:state==='demo'?'live':state,rows:[{name:'test',status:'needs-auth'}]}),status:state};
            await $('customizations-refresh').onclick();
            assert.doesNotMatch(flatText(cards()[0]),/Claude Code 터미널/);
          }
          inventory=mcpCatalog({rows:[{name:'<img src=x onerror=alert(1)>',status:'connected'}]});
          await $('customizations-refresh').onclick();
          assert.match(flatText(cards()[0]),/<img src=x onerror=alert\(1\)>/);
          assert.equal(descendants(cards()[0]).some(node=>node.tagName==='IMG'),false);assertReadOnly();
        })()''')

    def test_server_list_is_bounded_and_search_reuses_payload(self):
        self.run_case(r'''(async()=>{
          inventory=mcpCatalog({limited:true,rows:Array.from({length:350},(_,i)=>({name:'server-'+i,status:'connected'})),tools:[]});
          await WorkspaceCustomizations.open('mcp');assert.equal(cards().length,100);
          assert.equal($('customizations-list').children.length,101);
          assert.match($('customizations-status').textContent,/일부 서버/);
          $('customizations-list').children.at(-1).onclick();assert.equal(cards().length,200);
          $('customizations-search').value='server-349';$('customizations-search').oninput();
          assert.equal(cards().length,1);assert.match(flatText(cards()[0]),/server-349/);
          assert.equal(calls.length,1);assertReadOnly();
        })()''')

    def test_tools_render_lazily_in_bounded_batches_for_exact_server(self):
        self.run_case(r'''(async()=>{
          const matching=Array.from({length:95},(_,i)=>({name:'tool-'+i,kind:'mcp',server:'fixture-server',description:'Detail '+i}));
          inventory=mcpCatalog({toolsLimited:true,tools:[...matching,
            {name:'foreign-tool',kind:'mcp',server:'other'},{name:'builtin-tool',kind:'builtin',server:'fixture-server'}]});
          await WorkspaceCustomizations.open('mcp');
          const details=cards()[0].querySelector('details');assert.equal(details.children.length,1);
          assert.match(flatText(details),/95개.*일부 목록/);
          details.open=true;details.ontoggle();
          assert.equal(details.children.filter(node=>node.tagName==='P').length,30);
          assert.match(flatText(details),/Detail 29/);assert.doesNotMatch(flatText(details),/foreign-tool|builtin-tool|tool-30 /);
          details.ontoggle();assert.equal(details.children.filter(node=>node.tagName==='P').length,30);
          details.children.at(-1).onclick();assert.equal(details.children.filter(node=>node.tagName==='P').length,60);
          details.children.at(-1).onclick();details.children.at(-1).onclick();
          assert.equal(details.children.filter(node=>node.tagName==='P').length,95);
          assert.equal(details.children.some(node=>node.tagName==='BUTTON'),false);
          assert.equal(calls.length,1);assertReadOnly();
        })()''')

    def test_unreported_tools_do_not_claim_zero_tools(self):
        self.run_case(r'''(async()=>{
          inventory=mcpCatalog({toolsReported:false,tools:[]});await WorkspaceCustomizations.open('mcp');
          assert.match(flatText(cards()[0]),/도구 목록은 아직 확인하지 못/);
          assert.equal(cards()[0].querySelector('details'),null);
          inventory=mcpCatalog({tools:[]});await $('customizations-refresh').onclick();
          assert.match(flatText(cards()[0]),/확인된 도구 0개/);assertReadOnly();
        })()''')

    def test_tab_switch_ignores_late_mcp_response_and_aborts_old_read(self):
        self.run_case(r'''(async()=>{
          const original=api;let finish,oldSignal;
          api=(path,body,signal)=>path.startsWith('/api/capabilities?')
            ?new Promise(resolve=>{finish=resolve;oldSignal=signal;}):original(path,body,signal);
          const pending=WorkspaceCustomizations.open('mcp');$('customizations-skills').onclick();await flush();
          assert.equal(oldSignal.aborted,true);assert.match(flatText($('customizations-list')),/report/);
          finish(mcpCatalog({rows:[{name:'stale-server',status:'failed'}]}));await pending;
          assert.equal($('customizations-skills').getAttribute('aria-pressed'),'true');
          assert.doesNotMatch(flatText($('customizations-list')),/stale-server/);
          assert.equal($('customizations-status').textContent,'설정 상태');assertReadOnly();
        })()''')

    def test_close_and_reopen_ignores_late_response_and_error(self):
        for fail in (False, True):
            with self.subTest(fail=fail):
                self.run_case(r'''(async()=>{
                  let finish,rejectOld,oldSignal;const original=api;
                  api=(path,body,signal)=>new Promise((resolve,reject)=>{finish=resolve;rejectOld=reject;oldSignal=signal;});
                  const pending=WorkspaceCustomizations.open('mcp');$('customizations-close').onclick();
                  assert.equal(oldSignal.aborted,true);api=original;
                  await WorkspaceCustomizations.open('plugins');
                  if(FAIL)rejectOld(Error('stale-error'));else finish(mcpCatalog({rows:[{name:'stale-server',status:'failed'}]}));
                  await pending;assert.equal($('customizations-dialog').open,true);
                  assert.equal($('customizations-plugins').getAttribute('aria-pressed'),'true');
                  assert.match(flatText($('customizations-list')),/format@test/);
                  assert.doesNotMatch($('customizations-status').textContent,/stale-error/);
                  assert.doesNotMatch(flatText($('customizations-list')),/stale-server/);
                })()'''.replace('FAIL', str(fail).lower()))

    def test_explicit_connect_targets_displayed_task_not_active_task(self):
        self.run_case(r'''(async()=>{
          const other={...active,id:'B',title:'B',workspace:'C:/fixture/B'};sessions.push(other);targets.set('B',other);
          await WorkspaceCustomizations.open('mcp','B');await $('customizations-connect').onclick();
          assert.deepEqual(calls.map(call=>call.path),[
            '/api/capabilities?id=B','/api/session?id=B','/api/connect','/api/capabilities?id=B']);
          assert.deepEqual(calls[2].body,{id:'B',catalog:true});
          assert.equal(active.id,'A');assert.equal(renderedConnections.length,0);
          assertReleased();
        })()''')

    def test_untrusted_and_busy_tasks_never_auto_trust_or_reconnect(self):
        for state, trusted in (('done', False), ('starting', True), ('running', True), ('approval', True), ('question', True)):
            with self.subTest(state=state, trusted=trusted):
                self.run_case(r'''(async()=>{
                  active.state='STATE';active.trusted=TRUSTED;
                  await WorkspaceCustomizations.open('mcp');await $('customizations-connect').onclick();
                  assert.deepEqual(calls.map(call=>call.path),[
                    '/api/capabilities?id=A','/api/session?id=A','/api/capabilities?id=A']);
                  assertReadOnly();assert.equal(active.trusted,TRUSTED);assert.equal(active.state,'STATE');
                  assert.match($('customizations-status').textContent,TRUSTED?/업무가 진행 중/:/폴더 확인/);
                  assertReleased();
                })()'''.replace('STATE', state).replace('TRUSTED', str(trusted).lower()))

    def test_connect_is_single_flight_and_releases_operation_after_failure(self):
        self.run_case(r'''(async()=>{
          await WorkspaceCustomizations.open('mcp');const original=api;let rejectConnect;
          api=(path,body,signal)=>{
            if(path==='/api/connect'){calls.push({path,body});return new Promise((resolve,reject)=>rejectConnect=reject);}
            return original(path,body,signal);
          };
          const pending=$('customizations-connect').onclick();await flush();
          await $('customizations-connect').onclick();$('customizations-skills').onclick();
          assert.equal(calls.filter(call=>call.path==='/api/connect').length,1);
          assert.equal(taskOperations.get('A').has('completion'),true);
          assert.equal($('customizations-mcp').getAttribute('aria-pressed'),'true');
          assert.equal($('customizations-skills').disabled,true);
          rejectConnect(Error('MCP 확인 실패'));await pending;
          assert.match($('customizations-status').textContent,/MCP 확인 실패/);assertReleased();
          api=original;await $('customizations-connect').onclick();
          assert.equal(renderedConnections.length,1);assertReleased();
        })()''')

    def test_closing_before_session_check_prevents_connection_and_cleans_operation(self):
        self.run_case(r'''(async()=>{
          await WorkspaceCustomizations.open('mcp');const original=api;let finish;
          api=(path,body,signal)=>path.startsWith('/api/session?')
            ?new Promise(resolve=>{calls.push({path,body});finish=resolve;}):original(path,body,signal);
          const pending=$('customizations-connect').onclick();$('customizations-close').onclick();
          finish(active);await pending;
          assert.equal(calls.some(call=>call.path==='/api/connect'),false);
          assert.equal(taskOperations.size,0);assert.equal($('customizations-dialog').open,false);
          api=original;await WorkspaceCustomizations.open('mcp');assertReleased();
        })()''')

    def test_closed_connect_response_cannot_refresh_reopen_or_change_current_connection(self):
        self.run_case(r'''(async()=>{
          await WorkspaceCustomizations.open('mcp');const original=api;let finish;
          api=(path,body,signal)=>path==='/api/connect'
            ?new Promise(resolve=>{calls.push({path,body});finish=resolve;}):original(path,body,signal);
          const pending=$('customizations-connect').onclick();await flush();
          $('customizations-close').onclick();finish({connection:{connected:true}});await pending;
          assert.equal($('customizations-dialog').open,false);assert.equal(renderedConnections.length,0);
          assert.equal(calls.filter(call=>call.path.startsWith('/api/capabilities?')).length,1);
          assert.equal(taskOperations.size,0);api=original;await WorkspaceCustomizations.open('mcp');assertReleased();
        })()''')

    def test_failed_catalog_refresh_clears_old_rows_and_allows_retry(self):
        self.run_case(r'''(async()=>{
          await WorkspaceCustomizations.open('mcp');assert.equal(cards().length,1);
          const original=api;api=async()=>{throw Error('목록 조회 실패');};
          await $('customizations-refresh').onclick();
          assert.equal(cards().length,0);assert.match($('customizations-status').textContent,/목록 조회 실패/);
          assertReleased();api=original;await $('customizations-refresh').onclick();
          assert.equal(cards().length,1);assert.doesNotMatch($('customizations-status').textContent,/조회 실패/);
          assertReadOnly();
        })()''')
