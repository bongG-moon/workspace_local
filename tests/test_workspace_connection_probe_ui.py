"""Exercise the shipped settings and recovery guidance with a fake API and no live account."""
import unittest

from tests import test_workspace_error_help as help_ui


@unittest.skipUnless(help_ui.NODE, 'Node.js is required')
class ConnectionProbeUITests(unittest.TestCase):
    run_case = help_ui.WorkspaceErrorHelpTests.run_case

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
