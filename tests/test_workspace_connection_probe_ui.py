"""Exercise the shipped settings and recovery guidance with a fake API and no live account."""
import unittest

from tests import test_workspace_error_help as help_ui


@unittest.skipUnless(help_ui.NODE, 'Node.js is required')
class ConnectionProbeUITests(unittest.TestCase):
    run_case = help_ui.WorkspaceErrorHelpTests.run_case

    def test_response_discovery_is_one_shot_shows_success_first_and_pins_explicit_apply(self):
        self.run_case(r'''(async()=>{
          const calls=[], key1='a'.repeat(64), key2='b'.repeat(64);
          const saved={choice:'pwsh',configDir:'D:/Manual',available:{default:true,windows:true,pwsh:true}};
          let applied=0;
          WorkspaceErrorHelp.bindShell({context:()=>({taskId:'private-work',taskKind:'work',trusted:true}),
            applied:async()=>applied++,api:async(path,body)=>{
              assert.equal(path,'/api/claude-shell');
              if(!body)return saved;
              calls.push(body);
              if(!body.testResponse)return {...saved,choice:body.choice};
              const responseCheck=body.choice==='default'?{state:'failed',key:key1,message:'인증 확인이 필요해요.'}
                :{state:'verified',key:key2,message:'기본 모델 응답 확인됨'};
              return {checkedRuntime:{entry:'claude.cmd',configRoot:'C:/settings'},responseCheck};
            }});
          const panel=$('claude-shell-panel'), find=$('claude-shell-discover'), option=$('claude-shell-test-response');
          $('claude-shell-choice').options=[];panel.open=$('settings-dialog').open=true;await panel.ontoggle();
          assert.equal(option.checked,false);option.checked=true;assert.equal(calls.length,0);
          await find.onclick();
          const check={checkOnly:true,configDir:'',executable:''};
          assert.deepEqual(calls,[{...check,choice:'default',testResponse:true,skipRuntimes:[]},
            {...check,choice:'windows',testResponse:true,skipRuntimes:[key1]}]);
          assert.equal(option.checked,false);assert.equal(applied,0);assert.equal($('claude-config-dir').value,'D:/Manual');
          const cards=$('claude-shell-candidates').children;
          assert.equal(cards.length,2);assert.equal(cards[0].getAttribute('data-verified'),'');
          assert.equal(cards[0].querySelector('strong').textContent,'Windows PowerShell 5.1');
          assert.match(cards[0].querySelector('p').textContent,/응답 확인됨/);
          assert.equal(cards[1].getAttribute('data-verified'),null);
          assert.equal(cards[1].querySelector('button'),null);
          assert.match(cards[1].querySelector('p').textContent,/인증/);
          assert.match($('claude-shell-discover-status').textContent,/Windows PowerShell.*이 환경 사용/);
          await cards[0].querySelector('button').onclick();
          assert.equal(applied,1);
          assert.equal($('claude-shell-discover-status').textContent,'');
          assert.deepEqual(calls[2],{...check,checkOnly:false,choice:'windows',verifiedRuntime:key2});
          await find.onclick();
          assert.deepEqual(calls.slice(3),['default','windows','pwsh'].map(choice=>({...check,choice})));
        })()''')

    def test_model_errors_are_selectable_but_never_stop_or_outrank_a_verified_reply(self):
        script = r'''(async()=>{
          const calls=[], key='a'.repeat(64);
          const state='%s', message=state==='model_permission'?'기본 모델 권한이 없어요.':'기본 모델을 찾지 못했어요.';
          let applied=0;
          WorkspaceErrorHelp.bindShell({context:()=>({}),applied:async()=>applied++,api:async(path,body)=>{
            assert.equal(path,'/api/claude-shell');
            if(!body)return {choice:'pwsh',available:{default:true,windows:true,pwsh:true}};
            calls.push(body);
            if(!body.testResponse)return {choice:body.choice};
            return {responseCheck:body.choice==='default'?{state,key,message}
              :{state:'verified',key:'b'.repeat(64),message:'응답 확인됨'}};
          }});
          $('claude-shell-choice').options=[];$('claude-shell-panel').open=$('settings-dialog').open=true;
          await $('claude-shell-panel').ontoggle();$('claude-shell-test-response').checked=true;
          await $('claude-shell-discover').onclick();
          assert.deepEqual(calls.map(c=>c.choice),['default','windows']);
          assert.deepEqual(calls[1].skipRuntimes,[key]);assert.equal(applied,0);
          const cards=$('claude-shell-candidates').children;
          assert.equal(cards[0].getAttribute('data-verified'),'');
          assert.equal(cards[1].getAttribute('data-verified'),null);
          assert.equal(cards[1].getAttribute('data-needs-model'),'');
          assert.equal(cards[1].querySelector('p').textContent,message);
          assert.match($('claude-shell-discover-status').textContent,/Windows PowerShell.*응답/);
          const choose=cards[1].querySelector('button');
          assert.equal(choose.textContent,'이 환경 사용');assert.equal(choose.disabled,false);
          await choose.onclick();
          assert.equal(applied,1);assert.equal(calls.length,3);
          assert.deepEqual(calls[2],{choice:'default',checkOnly:false,configDir:'',executable:'',verifiedRuntime:key});
          assert.match($('claude-shell-status').textContent,/새 연결.*입력창 아래.*사용 권한이 있는 모델/);
        })()'''
        for state in ('model_permission', 'model_not_found'):
            with self.subTest(state=state):
                self.run_case(script % state)

    def test_no_reply_offers_model_choice_but_rejects_auth_and_stale_runtime(self):
        script = r'''(async()=>{
          const calls=[], states={
            default:{state:'failed',key:'a'.repeat(64),message:'모델 권한과 로그인을 확인해 주세요.'},
            windows:{state:'failed',key:'b'.repeat(64),message:'기본 모델을 찾지 못했어요.'},
            pwsh:{state:'%s',key:'c'.repeat(64),message:'기본 모델을 사용할 수 없어요.'}
          };
          WorkspaceErrorHelp.bindShell({context:()=>({}),api:async(_,body)=>{
            if(!body)return {choice:'default',available:{default:true,windows:true,pwsh:true}};
            calls.push(body);
            if(!body.testResponse)throw Error('실행 환경이 바뀌었어요.');
            return {responseCheck:states[body.choice]};
          }});
          $('claude-shell-choice').options=[];$('claude-shell-panel').open=$('settings-dialog').open=true;
          await $('claude-shell-panel').ontoggle();$('claude-shell-test-response').checked=true;
          await $('claude-shell-discover').onclick();
          assert.deepEqual(calls.map(c=>c.choice),['default','windows','pwsh']);
          assert.match($('claude-shell-discover-status').textContent,/이 환경 사용.*다른 모델/);
          const cards=$('claude-shell-candidates').children;
          for(const card of cards)assert.equal(card.getAttribute('data-verified'),null);
          // A matching error message alone must never qualify a failed candidate.
          for(const card of [cards[0],cards[1]]){
            assert.equal(card.querySelector('button'),null);
            assert.equal(card.getAttribute('data-needs-model'),null);
          }
          assert.equal(cards[2].getAttribute('data-needs-model'),'');
          assert.equal(cards[2].querySelector('button').disabled,false);
          await cards[2].querySelector('button').onclick();
          assert.deepEqual(calls[3],{choice:'pwsh',checkOnly:false,configDir:'',executable:'',verifiedRuntime:states.pwsh.key});
          assert.equal(calls.length,4);assert.equal($('claude-shell-choice').value,'default');
          assert.match($('claude-shell-status').textContent,/실행 환경이 바뀌/);
        })()'''
        for state in ('model_permission', 'model_not_found'):
            with self.subTest(state=state):
                self.run_case(script % state)

    def test_unknown_result_transport_error_and_stop_do_not_send_more_questions(self):
        self.run_case(r'''(async()=>{
          let calls=0, reply;
          WorkspaceErrorHelp.bindShell({context:()=>({}),api:async(_,body)=>{
            if(!body)return {choice:'default',available:{default:true,windows:true,pwsh:true}};
            calls++;return new Promise((resolve,reject)=>reply=value=>value instanceof Error?reject(value):resolve(value));
          }});
          const panel=$('claude-shell-panel'), dialog=$('settings-dialog'), find=$('claude-shell-discover');
          const option=$('claude-shell-test-response'), status=$('claude-shell-discover-status');
          $('claude-shell-choice').options=[];panel.open=dialog.open=true;await panel.ontoggle();
          let expected=0;
          for(const result of [{responseCheck:{state:'uncertain',key:'a'.repeat(64),message:'시간 초과'}},
            {responseCheck:{state:'verified',message:'INVALID'}},{responseCheck:{state:'model_permission',message:'INVALID'}},
            {},Object.assign(Error('PRIVATE'),{transportFailure:true}),
            Object.assign(Error('PRIVATE'),{httpStatus:500,diagnostic:{category:'cli_start'}})]){
            option.checked=true;const pending=find.onclick();await find.onclick();
            assert.equal(option.disabled,true);reply(result);await pending;
            assert.equal(calls,++expected);assert.match(status.textContent,/추가 요청을 멈췄어요/);
            assert.equal($('claude-shell-candidates').querySelector('button'),null);
            assert.doesNotMatch(status.textContent,/PRIVATE|INVALID/);assert.equal(option.checked,false);
          }
          for(const stop of [()=>$('claude-shell-discover-stop').onclick(),
            ()=>{dialog.open=false;for(const fn of dialog.listeners.close)fn();}]){
            option.checked=true;const pending=find.onclick();stop();
            reply({responseCheck:{state:'failed',key:'a'.repeat(64),message:'실패'}});await pending;
            assert.equal(calls,++expected);assert.equal(option.checked,false);assert.equal($('claude-shell-candidates').children.length,0);
          }
        })()''')

    def test_reply_discovery_skips_launch_failure_and_preserves_legacy_selection(self):
        self.run_case(r'''(async()=>{
          const calls=[],key='a'.repeat(64);
          WorkspaceErrorHelp.bindShell({context:()=>({}),applied:async()=>{},api:async(_,body)=>{
            if(!body)return {choice:'default',available:{default:true,windows:true,pwsh:true}};
            calls.push(body);if(!body.testResponse)return {choice:body.choice};
            if(body.choice==='default')throw Object.assign(Error('PRIVATE'),{httpStatus:400,diagnostic:{category:'cli_options'}});
            return {responseCheck:body.choice==='windows'?{state:'unsupported',key,message:'실행만 확인했어요.'}
              :{state:'skipped',key,message:'앞서 확인한 환경이에요.'}};
          }});
          $('claude-shell-choice').options=[];$('claude-shell-panel').open=$('settings-dialog').open=true;
          await $('claude-shell-panel').ontoggle();$('claude-shell-test-response').checked=true;
          await $('claude-shell-discover').onclick();
          assert.deepEqual(calls.map(c=>c.skipRuntimes),[[],[],[key]]);
          assert.match($('claude-shell-discover-status').textContent,/응답을 확인한 환경이 없어요/);
          const rows=$('claude-shell-candidates').children;
          assert.equal(rows[0].querySelector('button'),null);
          assert.match(rows[1].querySelector('p').textContent,/실행만 확인/);
          assert.match(rows[2].querySelector('p').textContent,/앞서 확인/);
          assert.equal(rows[2].querySelector('button'),null);
          await rows[1].querySelector('button').onclick();
          assert.deepEqual(calls.at(-1),{choice:'windows',checkOnly:false,configDir:'',executable:''});
        })()''')

    def test_probe_only_runs_for_explicit_trusted_work_with_saved_preferences(self):
        self.run_case(r'''(async()=>{
          const requests=[], success=[];
          const ctx={taskId:'w1',taskKind:'work',trusted:true,selectionGeneration:4};
          let alreadyConnected=false;
          WorkspaceErrorHelp.bindShell({context:()=>({...ctx}),probeSuccess:c=>success.push(c.taskId),
            api:async(path,body)=>{
              requests.push({path,body});
              if(path==='/api/claude-shell')return {choice:'default',available:{default:true}};
              return {ok:true,alreadyConnected};
            }});
          const p=$('claude-shell-panel'), test=$('claude-shell-test-connection'), select=$('claude-shell-choice');
          const status=$('claude-shell-test-status');
          select.options=[];p.open=$('settings-dialog').open=true;await p.ontoggle();
          await $('claude-shell-discover').onclick();await $('claude-shell-check').onclick();
          assert.equal(requests.length,3);assert.ok(requests.every(r=>r.path==='/api/claude-shell'));
          assert.match($('claude-shell-test-hint').textContent,/후크.*MCP/);
          select.value='pwsh';select.onchange();assert.equal(test.disabled,true);await test.onclick();
          select.value='default';select.onchange();
          for(const [key,value] of [['taskKind','chat'],['trusted',false],['taskId',null],['demo',true]]){
            const old=ctx[key];ctx[key]=value;select.onchange();assert.equal(test.disabled,true);
            await test.onclick();ctx[key]=old;
          }
          select.onchange();assert.equal(test.disabled,false);assert.equal(requests.length,3);
          await test.onclick();assert.deepEqual(requests.at(-1),{path:'/api/claude-shell/test-connection',body:{id:'w1'}});
          assert.match(status.textContent,/점검용 연결을 닫았어요/);assert.match(status.textContent,/권한은 질문할 때/);
          alreadyConnected=true;await test.onclick();assert.match(status.textContent,/이미 연결/);
          assert.deepEqual(success,['w1']);
        })()''')

    def test_repeated_click_and_late_responses_cannot_affect_another_view(self):
        self.run_case(r'''(async()=>{
          const ctx={taskId:'w1',taskKind:'work',trusted:true,selectionGeneration:4};
          let reply, reject, requests=0, callbacks=0;
          WorkspaceErrorHelp.bindShell({context:()=>({...ctx}),probeFailure:()=>callbacks++,probeSuccess:()=>callbacks++,
            api:(path,body)=>{
              if(!body)return {choice:'default'};
              requests++;return new Promise((r,j)=>{reply=r;reject=j;});
            }});
          const p=$('claude-shell-panel'), dialog=$('settings-dialog'), test=$('claude-shell-test-connection');
          $('claude-shell-choice').options=[];p.open=dialog.open=true;await p.ontoggle();
          const failure=Object.assign(Error('PRIVATE'),{code:'resume_session_not_found'});
          let pending=test.onclick();await test.onclick();assert.equal(requests,1);assert.equal(test.disabled,true);
          ctx.selectionGeneration++;reject(failure);await pending;
          pending=test.onclick();ctx.taskId='w2';reply({ok:true,alreadyConnected:false});await pending;
          pending=test.onclick();dialog.open=false;for(const fn of dialog.listeners.close)fn();
          dialog.open=p.open=true;await p.ontoggle();reject(failure);await pending;
          assert.equal(callbacks,0);assert.equal(requests,3);
          assert.equal($('claude-shell-test-status').textContent,'');
        })()''')

    def test_connection_diagnostics_do_not_override_specific_failure_guidance(self):
        self.run_case(r'''(async()=>{
          let code;
          const ctx={taskId:'w1',taskKind:'work',trusted:true,selectionGeneration:4}, failures=[];
          const diagnostic={stage:'initialize',category:'cli_initialize',token:'PRIVATE'};
          WorkspaceErrorHelp.bindShell({context:()=>({...ctx}),probeFailure:(e,c)=>failures.push([e.code,c.taskId]),
            api:async(path,body)=>{
              if(!body)return {choice:'default'};
              throw Object.assign(Error('PRIVATE'),{code,diagnostic});
            }});
          const p=$('claude-shell-panel'), test=$('claude-shell-test-connection');
          $('claude-shell-choice').options=[];p.open=$('settings-dialog').open=true;await p.ontoggle();
          for(const [value,action,title] of [['resume_session_not_found',/기록으로 새 대화/,/대화 기록/],
              ['cli_authentication',/인증 실패/,/인증/],
              ['model_permission',/모델을 사용할 권한/,/모델 사용 권한/],
              ['model_not_found',/모델을 찾을 수/,/모델을 다시 선택/]]){
            code=value;await test.onclick();
            assert.deepEqual(failures.at(-1),[code,ctx.taskId]);
            const data=$('claude-shell-diagnostic').textContent;
            assert.ok(data.includes(value));assert.match(data,/initialize/);
            const status=$('claude-shell-test-status').textContent;
            assert.match(status,action);assert.doesNotMatch(status+data,/PRIVATE|cli_initialize/);
            WorkspaceErrorHelp.update('PRIVATE',code,ctx.taskId,diagnostic);
            WorkspaceErrorHelp.open(()=>$('error-help-dialog').open=true);
            assert.match($('error-help-title').textContent,title);
            const text=$('error-help-actions').children.map(n=>n.textContent).join(' ');
            assert.doesNotMatch(text+$('error-launch-summary').textContent,/PRIVATE/);
            if(code==='resume_session_not_found')assert.match(text,action);else assert.doesNotMatch(text,/기록으로 새 대화/);
          }
          code='cli_authentication';diagnostic.authAmbiguous=true;await test.onclick();
          assert.match($('claude-shell-test-status').textContent,/모델의 사용 권한과 로그인/);
          assert.doesNotMatch($('claude-shell-test-status').textContent,/인증 실패|PRIVATE/);
          delete diagnostic.authAmbiguous;
          ctx.taskKind='chat';
          WorkspaceErrorHelp.update('PRIVATE','resume_session_not_found',ctx.taskId,diagnostic);
          WorkspaceErrorHelp.open(()=>$('error-help-dialog').open=true);
          const chatActions=$('error-help-actions').children.map(n=>n.textContent).join(' ');
          assert.match(chatActions,/새 대화/);
          assert.doesNotMatch(chatActions,/기록으로 새 대화|PRIVATE/);
        })()''')
