"""Exercise the shipped composer controls with delayed synthetic CLI responses.

No browser, installed Claude configuration, or actual AI requests are used.
"""
from pathlib import Path
import subprocess
import unittest

from tests.test_workspace_frontend_state import HARNESS as BASE_HARNESS, NODE


ROOT = Path(__file__).resolve().parents[1]
HARNESS = BASE_HARNESS.replace("const scenario=process.argv[3];", r"""
Element.prototype.setSelectionRange=function(start,end){this.selectionStart=start;this.selectionEnd=end;};
for(const id of ['composer-model','composer-effort','composer-permission'])get(id).append(new Element('strong'));
get('composer-controls-panel').hidden=true;
context.flatText=function flatText(node){return [node.textContent||'',...(node.children||[]).map(flatText)].join(' ');};
vm.runInContext(fs.readFileSync(process.argv[5],'utf8'),context,{filename:'composer.js'});
vm.runInContext(fs.readFileSync(process.argv[4],'utf8'),context,{filename:'inline-controls.js'});
const scenario=process.argv[3];
""")
SETUP = r"""
const connection = () => ({connected:true,model:'original',modelOverride:null,
  availableModels:[{value:'original',displayName:'기존 모델'},{value:'company-next',displayName:'회사 모델',description:'회사에서 제공'}],
  permissionMode:'default',permissionModeOverride:null,permissionModeSupport:'confirmed',
  availablePermissionModes:[{value:'default',displayName:'직접 승인',description:'실행 전에 확인'},
    {value:'auto',displayName:'자동 판단',description:'CLI가 실행 위험을 판단'},
    {value:'bypassPermissions',displayName:'모든 승인 생략'}],
  effort:'medium',effortOverride:null,effortSupport:'confirmed',
  availableEfforts:[{value:'medium',displayName:'중간'},{value:'high',displayName:'높음'}],
  capabilities:{setModel:true,setPermissionMode:true,setEffort:true}});
active={id:'A',title:'업무 A',workspace:'C:/fixture/A',trusted:true,state:'done',messages:[],modelOverride:null,connection:connection()};
sessions=[{...active}];$('prompt').value='작성 중 요청';attachments=['C:/fixture/A/report.csv'];
refreshFiles=async()=>{};refreshResults=async()=>{};refreshSessionMeta=async()=>{};
WorkspaceInlineControls.render();
const textFor = id => $(id).querySelector('strong').textContent;
const choose = label => [...$('runtime-panel-options').children].find(node=>flatText(node).includes(label));
const assertDraft = () => {assert.equal($('prompt').value,'작성 중 요청');assert.equal(attachments[0],'C:/fixture/A/report.csv');};
function positionFixture() {
  const panel=$('composer-controls-panel'), composer=$('composer');
  const pane={left:200,top:20,right:1000,bottom:800};
  const origin={left:240,top:650};
  const anchors={model:{left:300,top:730,width:100,bottom:764},effort:{left:500,top:730,width:100,bottom:764},permission:{left:700,top:730,width:150,bottom:764}};
  const frames=new Map(),listeners=new Map(),observers=[];let sequence=0,contentHeight=200;
  globalThis.requestAnimationFrame=fn=>{frames.set(++sequence,fn);return sequence;};
  globalThis.cancelAnimationFrame=id=>frames.delete(id);
  globalThis.addEventListener=(type,fn)=>listeners.set(type,fn);
  globalThis.removeEventListener=(type,fn)=>{if(listeners.get(type)===fn)listeners.delete(type);};
  globalThis.ResizeObserver=class {constructor(fn){this.callback=fn;this.nodes=[];observers.push(this);}observe(node){this.nodes.push(node);}disconnect(){this.nodes=[];this.disconnected=true;}};
  document.documentElement={clientWidth:1200,clientHeight:800};
  const main={getBoundingClientRect:()=>pane};
  Object.assign(composer,{clientLeft:1,clientTop:2,scrollLeft:3,scrollTop:4,getBoundingClientRect:()=>origin});
  Object.assign(panel,{style:{},offsetParent:composer,closest:()=>main,contains:node=>node===panel,
    getBoundingClientRect:()=>({height:Math.min(contentHeight,parseFloat(panel.style.maxHeight)||contentHeight)})});
  for(const [kind,rect] of Object.entries(anchors))$('composer-'+kind).getBoundingClientRect=()=>rect;
  const flush=()=>{let count=0;while(frames.size){assert.ok(count++<10,'positioning must settle');const work=[...frames.values()];frames.clear();for(const fn of work)fn();}};
  const bounds=()=>({left:parseFloat(panel.style.left)+origin.left+composer.clientLeft-composer.scrollLeft,
    top:parseFloat(panel.style.top)+origin.top+composer.clientTop-composer.scrollTop,
    width:parseFloat(panel.style.width),height:panel.getBoundingClientRect().height});
  return {panel,pane,anchors,frames,listeners,observers,flush,bounds,setHeight:value=>contentHeight=value};
}
"""


@unittest.skipUnless(NODE, "Node.js is required for inline-control UI checks")
class WorkspaceInlineControlsFrontendTests(unittest.TestCase):
    def test_auto_fallback_and_preference_save_notices_preserve_actual_mode(self):
        self.run_case(r"""
          applyConnectionState({session:{connection:connection(),permissionDefaultNotice:'Auto를 적용하지 못해 직접 승인을 사용합니다.',permissionPreferenceNotice:''}});
          renderConnection(active.connection);
          assert.equal(textFor('composer-permission'),'직접 승인');
          assert.match($('composer-control-status').textContent,/Auto를 적용하지 못해/);
          assert.match($('permission-mode-message').textContent,/Auto를 적용하지 못해/);
          assert.equal($('composer-control-status').dataset.error,'true');
          applyConnectionState({session:{connection:{...connection(),permissionMode:'auto'},permissionDefaultNotice:'',permissionPreferenceNotice:'현재 연결에는 적용했지만 선택을 저장하지 못했습니다.'}});
          renderConnection(active.connection);
          assert.equal(textFor('composer-permission'),'자동 판단');
          assert.match($('composer-control-status').textContent,/선택을 저장하지 못했습니다/);
          applyConnectionState({session:{connection:{...connection(),permissionMode:'auto'},permissionDefaultNotice:'',permissionPreferenceNotice:''}});
          renderConnection(active.connection);
          assert.equal($('composer-control-status').hidden,true);assertDraft();
          handleEvent({type:'permission_mode_changed',data:{permissionMode:'default',permissionDefaultNotice:'Auto 대신 직접 승인을 사용합니다.',permissionPreferenceNotice:''}});
          assert.equal(textFor('composer-permission'),'직접 승인');assert.match($('composer-control-status').textContent,/Auto 대신 직접 승인/);
        """)

    def test_model_command_uses_existing_control_endpoint_not_send(self):
        self.run_case(r"""(async()=>{
          const calls=[];api=async(path,body)=>{calls.push({path,body});return {ok:true,model:body.model,modelOverride:body.model,connection:{...connection(),model:body.model}};};
          $('prompt').value='/model company-next';await submit();
          assert.equal(calls.length,1);assert.equal(calls[0].path,'/api/model');
          assert.equal(calls[0].body.model,'company-next');assert.equal($('prompt').value,'');
          assert.equal(attachments[0],'C:/fixture/A/report.csv');
        })()""")

    def test_company_model_suffix_and_mixed_case_controls_stay_local(self):
        self.run_case(r"""(async()=>{
          const calls=[];api=async(path,body)=>{calls.push({path,body});return {ok:true,model:body.model,modelOverride:body.model,connection:{...connection(),model:body.model}};};
          $('prompt').value='/MODEL HCP-Big-Latest[1m]';await submit();
          assert.deepEqual(calls.map(c=>c.path),['/api/model']);
          assert.equal(calls[0].body.model,'HCP-Big-Latest[1m]');
          for(const command of ['/Effort','/PERMISSIONS','/model bad[x]','/model '+'x'.repeat(161)]){
            $('prompt').value=command;await submit();
            assert.equal(calls.length,1);
          }
        })()""")

    def test_setting_commands_do_not_enqueue_while_running(self):
        self.run_case(r"""(async()=>{
          active.state='running';active.connection.capabilities.setPermissionModeWhileRunning=true;
          let enqueued=0;globalThis.WorkspaceWorkflow={isSubmitting:()=>false,send:()=>enqueued++};
          $('prompt').value='/model';await submit();assert.equal(enqueued,0);assert.equal($('prompt').value,'/model');
          $('prompt').value='/permissions';await submit();assert.equal(enqueued,0);
          assert.equal($('composer-controls-panel').hidden,false);assert.equal($('runtime-panel-title').textContent,'승인 모드');
        })()""")

    def run_case(self, script):
        result = subprocess.run(
            [NODE, '-', str(ROOT / 'local_app/web/app.js'), SETUP + script,
             str(ROOT / 'local_app/web/inline-controls.js'), str(ROOT / 'local_app/web/composer.js')],
            input=HARNESS, text=True, encoding='utf-8', capture_output=True, timeout=10,
        )
        self.assertEqual(0, result.returncode, result.stderr or result.stdout)

    def test_menu_tracks_each_button_and_clamps_to_chat_pane(self):
        self.run_case(r"""(async()=>{
          const p=positionFixture();let calls=0;api=async()=>{calls++;};
          for(const kind of ['model','effort','permission']){
            await WorkspaceInlineControls.open(kind);p.flush();const b=p.bounds();
            assert.equal(b.top+b.height,p.anchors[kind].top-8);
            assert.equal(b.left,Math.min(p.anchors[kind].left,p.pane.right-10-b.width));
            assert.ok(b.left>=p.pane.left+10);assert.ok(b.left+b.width<=p.pane.right-10);
            assert.equal($('composer-'+kind).attributes['aria-expanded'],'true');
          }
          assert.equal(calls,0);assertDraft();
        })()""")

    def test_menu_resizes_and_falls_below_button_when_top_space_is_too_short(self):
        self.run_case(r"""(async()=>{
          const p=positionFixture();p.pane.left=600;p.pane.right=900;
          p.anchors.permission.left=800;p.anchors.permission.top=50;p.anchors.permission.bottom=84;
          await WorkspaceInlineControls.open('permission');p.flush();let b=p.bounds();
          assert.equal(b.width,280);assert.equal(b.left,610);assert.equal(b.top,92);
          p.anchors.permission.top=700;p.anchors.permission.bottom=734;p.setHeight(900);
          p.listeners.get('resize')();p.flush();b=p.bounds();
          assert.equal(b.height,430);assert.equal(b.top+b.height,692);
          globalThis.visualViewport={offsetLeft:0,offsetTop:400,width:1200,height:350};
          p.listeners.get('resize')();p.flush();b=p.bounds();
          assert.equal(b.top,410);assert.equal(b.top+b.height,692);assert.ok(b.height<430);
        })()""")

    def test_open_menu_reflows_on_async_content_without_idle_observers(self):
        self.run_case(r"""(async()=>{
          const p=positionFixture();await WorkspaceInlineControls.open('model');p.flush();
          assert.equal(p.observers.length,1);assert.ok(p.observers[0].nodes.includes(p.panel));
          p.setHeight(320);p.anchors.model.left=350;p.observers[0].callback();p.observers[0].callback();
          assert.equal(p.frames.size,1);p.flush();let b=p.bounds();
          assert.equal(b.left,350);assert.equal(b.top+b.height,722);
          p.listeners.get('scroll')({target:p.panel});assert.equal(p.frames.size,0);
          p.listeners.get('resize')();assert.equal(p.frames.size,1);
          WorkspaceInlineControls.close();assert.equal(p.frames.size,0);assert.equal(p.listeners.size,0);
          assert.equal(p.observers[0].disconnected,true);p.observers[0].callback();assert.equal(p.frames.size,0);
          await WorkspaceInlineControls.open('effort');p.flush();assert.equal(p.observers.length,2);
          assert.equal(p.bounds().top+p.bounds().height,722);assertDraft();
        })()""")

    def test_chips_show_connection_values_and_open_nonmodal_without_api_or_settings(self):
        self.run_case(r"""(async()=>{
          let calls=0;api=async()=>{calls++;};
          assert.equal(textFor('composer-model'),'기존 모델');assert.equal(textFor('composer-effort'),'medium');
          assert.equal(textFor('composer-permission'),'직접 승인');
          await $('composer-model').onclick();assert.equal($('composer-controls-panel').hidden,false);
          assert.equal($('runtime-panel-title').textContent,'모델 선택');assert.ok(choose('회사 모델'));
          assert.notEqual($('settings-dialog').open,true);assert.notEqual($('composer-controls-panel').open,true);
          assert.equal(calls,0);assertDraft();
        })()""")

    def test_stopping_and_cleanup_failure_lock_all_chips_and_close_existing_panel(self):
        self.run_case(r"""(async()=>{
          let calls=0;api=async()=>{calls++;throw new Error('must not call while stopping');};
          const ids=['composer-model','composer-effort','composer-permission'];
          for(const state of ['stopping','failed']){
            applyStopState({stopState:null});setStatus('done');
            await $('composer-model').onclick();const previousChoice=choose('회사 모델');
            assert.equal($('composer-controls-panel').hidden,false);
            handleEvent({type:'status',data:{state:state==='stopping'?'stopping':'error',stopState:state,cleanupRetryable:state==='failed'}});
            for(const id of ids)assert.equal($(id).disabled,true,id+' must remain disabled');
            assert.equal($('composer-controls-panel').hidden,true);
            assert.match($('composer-control-status').textContent,/중지 상태/);
            for(const id of ids)await $(id).onclick();await previousChoice.onclick();
            $('prompt').focus();let prevented=false;
            assert.equal(WorkspaceInlineControls.keydown({key:'Tab',shiftKey:true,preventDefault(){prevented=true;}}),false);
            assert.equal(prevented,false);assert.equal(calls,0);assertDraft();
            handleEvent({type:'status',data:{state:'stopped',stopState:'stopped',connectionStopped:false,cleanupRetryable:false}});
            for(const id of ids)assert.equal($(id).disabled,false,id+' must unlock after confirmed stop');
            assert.equal(active.connection.connected,true);assertDraft();
          }
        })()""")

    def test_blocked_restore_keeps_actual_catalog_available_without_repeated_connect_or_send(self):
        self.run_case(r"""(async()=>{
          active.connection=null;active.modelOverride='stale-model';const calls=[];
          const models=[{value:'endpoint-z',displayName:'운영 Z',description:'첫 번째'},
            {value:'endpoint-a',displayName:'운영 A',description:'두 번째'}];
          const restore={status:'needs_input',canSend:false,issues:[{control:'effort',code:'effort_invalid',message:'이전 Effort를 다시 선택해 주세요.'}]};
          api=async(path)=>{calls.push(path);assert.equal(path,'/api/connect');return {connection:{...connection(),model:'endpoint-z',availableModels:models,controlRestore:restore,effortResetAvailable:true}};};
          await $('composer-model').onclick();
          assert.equal(active.modelOverride,null);assert.equal(textFor('composer-model'),'운영 Z');
          assert.equal(JSON.stringify([...$('runtime-panel-options').children].map(row=>row.dataset.runtimeValue)),JSON.stringify(['','endpoint-z','endpoint-a']));
          assert.match(flatText(choose('운영 Z')),/첫 번째/);assert.match(flatText($('runtime-panel-extra')),/직접 입력/);
          await $('composer-model').onclick();await $('composer-effort').onclick();
          assert.equal(choose('high').disabled,false);assert.equal(choose('auto').disabled,false);
          assert.match($('runtime-panel-note').textContent,/이전 Effort/);
          await submit();await submit();
          assert.equal(calls.join(','),'/api/connect');assert.equal($('composer-controls-panel').hidden,false);
          assert.equal($('conversation').children.length,0);assert.equal(active.messages.length,0);assertDraft();
          assert.equal(drafts.get('A').text,'작성 중 요청');assert.equal($('composer-effort').disabled,false);
          assert.match($('composer-control-status').textContent,/이전 Effort/);
        })()""")

    def test_pending_effort_auto_reset_reaches_server_even_without_current_override(self):
        self.run_case(r"""(async()=>{
          active.connection.controlRestore={status:'needs_input',canSend:false,issues:[{control:'effort',message:'이전 Effort 복원 필요'}]};
          active.connection.effortResetAvailable=true;$('prompt').value='/effort auto';saveDraft();const calls=[];
          api=async(path,body)=>{calls.push({path,body});return {session:{connection:{...connection(),controlRestore:null}}};};
          await submit();
          assert.equal(calls.length,1);assert.equal(calls[0].path,'/api/effort');assert.equal(calls[0].body.effort,null);
          assert.equal(active.connection.controlRestore,null);assert.equal($('composer-control-status').dataset.error,'false');
          assert.doesNotMatch($('composer-control-status').textContent,/복원 필요|이미 상속/);
          assert.equal($('prompt').value,'');assert.equal(attachments.length,1);assert.equal(active.messages.length,0);
        })()""")

    def test_valid_effort_choice_resolves_restore_once_and_requires_manual_prompt_send(self):
        self.run_case(r"""(async()=>{
          active.connection.controlRestore={status:'needs_input',canSend:false,issues:[{control:'effort',message:'이전 Effort 복원 필요'}]};
          let finish;const calls=[];api=(path,body)=>{calls.push({path,body});return path==='/api/effort'?new Promise(resolve=>finish=resolve):Promise.resolve({ok:true});};
          await submit();const choice=choose('high'),first=choice.onclick();await choice.onclick();await submit();
          assert.equal(calls.length,1);assert.equal(calls[0].path,'/api/effort');assertDraft();
          finish({session:{connection:{...connection(),effort:'high',effortOverride:'high',controlRestore:null}}});await first;
          assert.equal(calls.length,1);assert.equal(active.connection.controlRestore,null);assertDraft();
          assert.equal($('composer-control-status').dataset.error,'false');assert.equal($('conversation').children.length,0);
          await submit();assert.equal(calls.map(row=>row.path).join(','),'/api/effort,/api/send');
          assert.equal(calls[1].body.text,'작성 중 요청');assert.equal($('prompt').value,'');
        })()""")

    def test_rejected_restore_choice_preserves_error_and_event_resolution_clears_only_restore_notice(self):
        self.run_case(r"""(async()=>{
          const restore={status:'needs_input',canSend:false,issues:[{control:'effort',message:'이전 Effort 복원 필요'}]};
          handleEvent({type:'control_restore_changed',data:{...connection(),controlRestore:restore}});
          await WorkspaceInlineControls.recover();api=async()=>{throw Error('회사 연결이 변경을 거절했어요.');};
          await choose('high').onclick();
          assert.equal(active.connection.controlRestore,restore);assert.match($('runtime-panel-error').textContent,/변경을 거절/);
          assert.match($('composer-control-status').textContent,/변경을 거절/);assert.equal(choose('high').disabled,false);assertDraft();
          error('별도의 파일 오류');
          handleEvent({type:'control_restore_changed',data:{...connection(),controlRestore:null}});
          assert.equal(active.connection.controlRestore,null);assert.equal($('composer-control-status').dataset.error,'false');
          assert.doesNotMatch($('composer-control-status').textContent,/변경을 거절|복원 필요/);
          assert.equal($('runtime-panel-error').hidden,true);assert.doesNotMatch($('runtime-panel-note').textContent,/복원 필요/);
          assert.equal($('error-message').textContent,'별도의 파일 오류');assertDraft();
        })()""")

    def test_partial_restore_keeps_next_issue_actionable_without_changing_permission(self):
        self.run_case(r"""(async()=>{
          const effortIssue={control:'effort',message:'새 모델에서 Effort를 선택해 주세요.'};
          active.connection.controlRestore={status:'needs_input',canSend:false,issues:[{control:'model',message:'모델을 선택해 주세요.'},effortIssue]};
          const calls=[];api=async(path,body)=>{calls.push({path,body});return {session:{connection:{...connection(),model:'company-next',modelOverride:'company-next',controlRestore:{status:'needs_input',canSend:false,issues:[effortIssue]}}}};};
          await submit();await choose('회사 모델').onclick();
          assert.equal(calls.map(row=>row.path).join(','),'/api/model');assert.match($('composer-control-status').textContent,/새 모델에서 Effort/);
          const action=$('composer-control-status').children[0];assert.equal(action.tagName,'BUTTON');await action.onclick();
          assert.equal($('runtime-panel-title').textContent,'Effort · 사고 수준');assert.equal(choose('high').disabled,false);
          assert.equal(active.connection.permissionMode,'default');assert.equal(active.messages.length,0);assertDraft();
        })()""")

    def test_late_typed_send_block_keeps_draft_and_uses_recovery_instead_of_reconnect(self):
        self.run_case(r"""(async()=>{
          const restore={status:'needs_input',canSend:false,issues:[{control:'effort',message:'Effort를 선택해 주세요.'}]};
          let sends=0;fetch=async(path)=>{assert.equal(path,'/api/send');sends++;return {ok:false,json:async()=>({error:'이전 선택을 확인해 주세요.',code:'control_restore_required',connection:{...connection(),controlRestore:restore}})};};
          await submit();await submit();
          assert.equal(sends,1);assert.equal(active.connection.controlRestore.status,'needs_input');
          assert.equal($('conversation').children.length,0);assert.equal($('error-banner').hidden,true);
          assert.match($('composer-control-status').textContent,/이전 선택|Effort/);assert.equal($('recovery-actions').hidden,true);assertDraft();
        })()""")

    def test_late_send_block_after_task_roundtrip_cannot_replace_fresh_connection(self):
        self.run_case(r"""(async()=>{
          let reject;api=()=>new Promise((resolve,fail)=>reject=fail);const request=submit();
          selectionGeneration++;active={...active,id:'B'};selectionGeneration++;
          active={...active,id:'A',connection:{...connection(),model:'fresh-model',controlRestore:null}};
          $('prompt').value='새로운 A 요청';attachments=['fresh.csv'];error('유지할 오류');
          reject(Object.assign(Error('오래된 복원 오류'),{code:'control_restore_required',connection:{...connection(),controlRestore:{status:'needs_input',canSend:false,issues:[{control:'effort',message:'오래된 복원 오류'}]}}}));
          await request;assert.equal(active.connection.model,'fresh-model');assert.equal(active.connection.controlRestore,null);
          assert.equal($('prompt').value,'새로운 A 요청');assert.equal(attachments[0],'fresh.csv');
          assert.equal($('error-message').textContent,'유지할 오류');assert.doesNotMatch($('composer-control-status').textContent,/오래된 복원 오류/);
        })()""")

    def test_restore_reset_unavailable_stays_blocked_and_preserves_command(self):
        self.run_case(r"""(async()=>{
          active.connection.controlRestore={status:'needs_input',canSend:false,issues:[{control:'effort',message:'Effort 선택 필요'}]};
          active.connection.effortResetAvailable=false;let calls=0;api=async()=>{calls++;};
          await $('composer-effort').onclick();assert.equal(choose('auto').disabled,true);assert.equal(choose('high').disabled,false);
          $('prompt').value='/effort auto';await submit();assert.equal(calls,0);assert.equal($('prompt').value,'/effort auto');
          assert.match($('composer-control-status').textContent,/복원할 수 없어요/);assert.equal(attachments.length,1);
        })()""")

    def test_restore_metadata_replaces_stale_effort_choices_without_reconnecting(self):
        self.run_case(r"""(async()=>{
          let calls=0;api=async()=>{calls++;};await $('composer-effort').onclick();choose('medium').focus();
          handleEvent({type:'control_restore_changed',data:{...connection(),availableEfforts:[{value:'high'}],
            controlRestore:{status:'needs_input',canSend:false,issues:[{control:'effort',message:'현재 모델에서 high를 선택해 주세요.'}]}}});
          assert.equal(choose('medium'),undefined);assert.equal(choose('high').disabled,false);
          assert.match($('runtime-panel-note').textContent,/현재 모델에서 high/);assert.equal(calls,0);assertDraft();
          await $('composer-model').onclick();const input=$('runtime-panel-extra').querySelector('input');input.value='typed-company-model';input.focus();
          handleEvent({type:'control_restore_changed',data:{...connection(),controlRestore:null}});
          const current=$('runtime-panel-extra').querySelector('input');assert.equal(current.value,'typed-company-model');assert.equal(document.activeElement,current);
          assert.equal(calls,0);assertDraft();
        })()""")

    def test_unsupported_effort_can_explicitly_accept_current_cli_value_without_resend(self):
        self.run_case(r"""(async()=>{
          active.connection.capabilities.setEffort=false;active.connection.effortResetAvailable=false;
          active.connection.controlRestore={status:'needs_input',canSend:false,issues:[{control:'effort',message:'Effort 변경을 지원하지 않아요.',canUseCurrent:true,currentValue:'medium'}]};
          let finish;const calls=[];api=(path,body)=>{calls.push({path,body});return new Promise(resolve=>finish=resolve);};
          await submit();assert.equal(calls.length,0);assert.equal(choose('auto').disabled,true);assert.equal(choose('high').disabled,true);
          const useCurrent=$('runtime-panel-extra').children.find(node=>node.textContent.startsWith('현재 CLI 값 사용'));
          assert.match(useCurrent.textContent,/medium/);const first=useCurrent.onclick();await useCurrent.onclick();await submit();
          assert.equal(calls.length,1);assert.equal(calls[0].path,'/api/control-restore');
          assert.equal(JSON.stringify(calls[0].body),JSON.stringify({id:'A',control:'effort',action:'use_current'}));assertDraft();
          finish({connection:{...connection(),capabilities:{...connection().capabilities,setEffort:false},controlRestore:null}});await first;
          assert.equal(active.connection.controlRestore,null);assert.equal(active.connection.effort,'medium');assertDraft();
          assert.equal(calls.length,1);assert.equal($('composer-controls-panel').hidden,true);
          assert.equal($('composer-control-status').dataset.error,'false');assert.match($('composer-control-status').textContent,/전송하지 않았어요/);
        })()""")

    def test_accept_current_rejection_keeps_recovery_and_draft_until_acknowledged(self):
        self.run_case(r"""(async()=>{
          active.connection.capabilities.setModel=false;
          active.connection.controlRestore={status:'needs_input',canSend:false,issues:[{control:'model',message:'모델 변경 미지원',canUseCurrent:true,currentValue:'original'}]};
          api=async()=>{throw Error('현재 값을 다시 확인해 주세요.');};await submit();
          await $('runtime-panel-extra').children.find(node=>node.textContent.startsWith('현재 CLI 값 사용')).onclick();
          assert.equal(active.connection.controlRestore.status,'needs_input');assert.equal($('composer-controls-panel').hidden,false);
          assert.match($('runtime-panel-error').textContent,/다시 확인/);assert.match($('composer-control-status').textContent,/다시 확인/);assertDraft();
        })()""")

    def test_current_permission_acceptance_is_not_offered_without_server_authorization(self):
        self.run_case(r"""(async()=>{
          active.connection.controlRestore={status:'needs_input',canSend:false,issues:[{control:'permissionMode',message:'승인 모드 확인 필요',canUseCurrent:false,currentValue:'bypassPermissions'}]};
          let calls=0;api=async()=>{calls++;};await submit();
          assert.equal($('runtime-panel-title').textContent,'승인 모드');
          assert.doesNotMatch(flatText($('runtime-panel-extra')),/현재 CLI 값 사용/);
          assert.equal(await useCurrentControl('permissionMode'),null);assert.equal(calls,0);
          assert.equal(active.connection.permissionMode,'default');assertDraft();
        })()""")

    def test_stale_current_value_ack_cannot_clear_another_tasks_restore_or_draft(self):
        self.run_case(r"""(async()=>{
          const restore={status:'needs_input',canSend:false,issues:[{control:'model',message:'모델 확인 필요',canUseCurrent:true,currentValue:'original'}]};
          active.connection.controlRestore=restore;let finish;api=()=>new Promise(resolve=>finish=resolve);await submit();
          const request=$('runtime-panel-extra').children.find(node=>node.textContent.startsWith('현재 CLI 값 사용')).onclick();
          selectionGeneration++;active={...active,id:'B',connection:{...connection(),controlRestore:restore}};$('prompt').value='B 요청';attachments=['B.csv'];
          finish({connection:{...connection(),controlRestore:null}});await request;
          assert.equal(active.id,'B');assert.equal(active.connection.controlRestore,restore);
          assert.equal($('prompt').value,'B 요청');assert.equal(attachments[0],'B.csv');assert.equal($('composer-controls-panel').hidden,true);
          assert.doesNotMatch($('composer-control-status').textContent,/현재 CLI 값을 사용합니다/);
        })()""")

    def test_effort_command_uses_session_control_before_send_and_preserves_files(self):
        self.run_case(r"""(async()=>{
          $('prompt').value='/effort high';saveDraft();let reply,call;
          api=(path,body)=>{call={path,body};return new Promise(resolve=>reply=resolve);};
          const pending=submit();for(let i=0;i<6;i++)await Promise.resolve();
          assert.equal(call.path,'/api/effort');assert.equal(JSON.stringify(call.body),JSON.stringify({id:'A',effort:'high'}));
          assert.equal($('prompt').value,'/effort high');assert.equal(active.state,'done');assert.equal(active.messages.length,0);
          assert.equal($('conversation').children.filter(node=>node.classList.contains('user')).length,0);
          reply({effort:'medium',effortOverride:'high',effortSupport:'confirmed'});await pending;
          assert.equal($('prompt').value,'');assert.equal(attachments[0],'C:/fixture/A/report.csv');
          assert.equal(drafts.get('A').text,'');assert.equal(drafts.get('A').attachments.length,1);
          assert.equal(textFor('composer-effort'),'medium');assert.equal(active.state,'done');
          assert.match($('composer-control-status').textContent,/요청 high · 실제 적용 medium/);
        })()""")

    def test_effort_without_argument_opens_picker_and_only_selection_consumes_command(self):
        self.run_case(r"""(async()=>{
          $('prompt').value='/effort';const calls=[];api=async(path,body)=>{calls.push({path,body});return {effort:'high',effortOverride:'high',effortSupport:'confirmed'};};
          await submit();assert.equal(calls.length,0);assert.equal($('composer-controls-panel').hidden,false);
          assert.equal($('prompt').value,'/effort');assert.ok(choose('high'));
          await choose('high').onclick();assert.equal(calls.length,1);assert.equal(calls[0].path,'/api/effort');
          assert.equal($('prompt').value,'');assert.equal(attachments.length,1);assert.equal(active.messages.length,0);
        })()""")

    def test_invalid_and_unsupported_effort_commands_never_fall_through_to_ai(self):
        self.run_case(r"""(async()=>{
          let calls=0;api=async()=>{calls++;throw Error('No request expected');};
          for(const command of ['/effort ultracode','/effort default','/effort high extra','/effort high\n이어서 작업','/effort max']){
            $('prompt').value=command;await submit();assert.equal($('prompt').value,command);assert.equal(calls,0);
            assert.equal(active.messages.length,0);assert.equal(attachments.length,1);assert.equal(active.state,'done');
            assert.equal($('composer-control-status').dataset.error,'true');
          }
        })()""")

    def test_effort_rejection_and_newly_edited_draft_are_preserved(self):
        self.run_case(r"""(async()=>{
          $('prompt').value='/effort high';api=async()=>{throw Error('변경 거절');};await submit();
          assert.equal($('prompt').value,'/effort high');assert.equal(active.connection.effort,'medium');
          assert.equal(active.state,'done');assert.match($('composer-control-status').textContent,/변경 거절/);
          let reply;api=()=>new Promise(resolve=>reply=resolve);const pending=submit();
          for(let i=0;i<6;i++)await Promise.resolve();$('prompt').value='새로 작성한 요청';saveDraft();
          reply({effort:'high',effortOverride:'high',effortSupport:'confirmed'});await pending;
          assert.equal($('prompt').value,'새로 작성한 요청');assert.equal(drafts.get('A').text,'새로 작성한 요청');
          assert.equal(attachments.length,1);assert.equal(active.state,'done');
        })()""")

    def test_late_effort_command_ack_does_not_clear_or_change_another_task(self):
        self.run_case(r"""(async()=>{
          $('prompt').value='/effort high';saveDraft();let reply;api=()=>new Promise(resolve=>reply=resolve);
          const pending=submit();for(let i=0;i<6;i++)await Promise.resolve();
          active={...active,id:'B',connection:connection()};selectionGeneration++;$('prompt').value='B 초안';attachments=['B.csv'];
          reply({effort:'high',effortOverride:'high',effortSupport:'confirmed'});await pending;
          assert.equal(active.id,'B');assert.equal(active.connection.effort,'medium');assert.equal($('prompt').value,'B 초안');
          assert.equal(attachments[0],'B.csv');assert.equal(drafts.get('A').text,'/effort high');
        })()""")

    def test_effort_command_prepares_connection_without_starting_a_task(self):
        self.run_case(r"""(async()=>{
          active.connection=null;$('prompt').value='/effort high';const paths=[];
          api=async(path)=>{paths.push(path);return path==='/api/connect'?{connection:connection()}:{effort:'high',effortOverride:'high',effortSupport:'confirmed'};};
          await submit();assert.equal(paths.join(','),'/api/connect,/api/effort');
          assert.equal(active.state,'done');assert.equal(active.messages.length,0);assert.equal($('prompt').value,'');
        })()""")

    def test_effort_command_home_and_untrusted_task_never_send_without_folder_confirmation(self):
        self.run_case(r"""(async()=>{
          const selected=active;active=null;$('prompt').value='/effort high';let calls=[];
          api=async(path)=>{calls.push(path);return path==='/api/connect'?{connection:connection()}:path==='/api/effort'?{effort:'high',effortOverride:'high',effortSupport:'confirmed'}:{};};
          await submit();assert.equal(calls.length,0);assert.equal($('prompt').value,'/effort high');
          assert.equal($('composer-controls-panel').hidden,false);assert.notEqual($('folder-dialog').open,true);
          WorkspaceInlineControls.close();active=selected;active.trusted=false;active.connection=null;await submit();
          assert.equal(calls.length,0);assert.equal($('folder-dialog').open,true);assert.equal($('folder-form').dataset.afterTrust,'controls');
          $('trust').checked=true;$('trust').onchange();await $('folder-form').onsubmit({submitter:Object.assign($('confirm-folder'),{value:'ok'}),preventDefault(){}});
          assert.equal(calls.join(','),'/api/trust,/api/connect,/api/effort');assert.equal(active.state,'done');
          assert.equal($('prompt').value,'');assert.equal(active.messages.length,0);
        })()""")

    def test_effort_auto_restores_only_effort_and_unavailable_restore_keeps_draft(self):
        self.run_case(r"""(async()=>{
          active.connection.effort='high';active.connection.effortOverride='high';active.connection.effortResetAvailable=false;
          $('prompt').value='/effort auto';let calls=0;api=async()=>{calls++;throw Error('Unavailable reset must not run');};
          await submit();assert.equal(calls,0);assert.equal($('prompt').value,'/effort auto');
          active.connection.effortResetAvailable=true;active.connection.model='chosen-model';active.connection.permissionMode='auto';
          api=async(path,body)=>{calls++;assert.equal(path,'/api/effort');assert.equal(body.effort,null);return {effort:'medium',effortOverride:null,effortSupport:'confirmed',reconnectRequired:false};};
          await submit();assert.equal(calls,1);assert.equal($('prompt').value,'');assert.equal(active.connection.model,'chosen-model');
          assert.equal(active.connection.permissionMode,'auto');assert.equal(active.connection.connected,true);assert.equal(active.state,'done');
          assert.doesNotMatch($('composer-control-status').textContent,/다음 요청/);
          $('prompt').value='/effort auto';await submit();assert.equal(calls,1);assert.equal($('prompt').value,'');
        })()""")

    def test_cli_mode_label_and_actual_effort_selection_are_not_request_aliases(self):
        self.run_case(r"""(async()=>{
          active.connection.permissionModeLabel='auto mode on';active.connection.permissionMode='auto';active.connection.permissionModeOverride='default';
          active.connection.effort='medium';active.connection.effortOverride='high';WorkspaceInlineControls.render();
          assert.equal(textFor('composer-permission'),'auto mode on');assert.equal(textFor('composer-effort'),'medium');
          await $('composer-effort').onclick();assert.equal(choose('medium').attributes['aria-pressed'],'true');
          assert.equal(choose('high').attributes['aria-pressed'],'false');assert.doesNotMatch(flatText($('runtime-panel-options')),/높음|중간/);
          active.connection.effort=null;active.connection.effortOverride=null;WorkspaceInlineControls.render();
          assert.equal(textFor('composer-effort'),'미확인');
        })()""")

    def test_shift_tab_cycles_only_current_cli_choices_without_sending_or_work_state_change(self):
        self.run_case(r"""(async()=>{
          active.connection.availablePermissionModes=['default','acceptEdits','plan','auto','manual','bypassPermissions'].map(value=>({value,displayName:value}));
          active.connection.permissionModeCycle=['default','acceptEdits','plan','auto','bypassPermissions','manual'];
          const modes=[];api=async(path,body)=>{assert.equal(path,'/api/permission-mode');modes.push(body.mode);return {permissionMode:body.mode,permissionModeOverride:body.mode};};
          $('prompt').focus();
          for(const expected of ['acceptEdits','plan','auto','default']){
            const event={key:'Tab',shiftKey:true,preventDefault(){this.prevented=true;}};$('prompt').onkeydown(event);
            for(let i=0;i<12;i++)await Promise.resolve();assert.equal(event.prevented,true);assert.equal(modes.at(-1),expected);
            assert.equal(active.state,'done');assert.equal(active.messages.length,0);assertDraft();
          }
          assert.equal(modes.length,4);assert.equal($('prompt'),document.activeElement);
        })()""")

    def test_permission_success_uses_centered_transient_notice_without_duplicate_status(self):
        self.run_case(r"""(async()=>{
          active.connection.availablePermissionModes=['default','auto'].map(value=>({value,displayName:value}));
          active.connection.permissionModeCycle=['default','auto'];
          api=async(path,body)=>{assert.equal(path,'/api/permission-mode');return {permissionMode:body.mode,permissionModeOverride:body.mode};};
          $('toast').textContent='기존 알림';$('prompt').focus();
          await WorkspaceInlineControls.cyclePermission();
          assert.equal(active.connection.permissionMode,'auto');
          assert.doesNotMatch($('composer-control-status').textContent,/승인 모드 변경을 확인/);
          assert.match($('toast').textContent,/이 연결의 승인 모드를 변경했어요/);assertDraft();
        })()""")

    def test_shift_tab_joins_completion_connection_preparation_instead_of_rejecting_duplicate_connect(self):
        self.run_case(r"""(async()=>{
          active.connection=null;let finishConnect;const paths=[];
          const ready={...connection(),permissionModeCycle:['default','auto']};
          api=(path,body)=>{
            paths.push(path);
            if(path==='/api/connect'){
              if(paths.filter(p=>p===path).length>1)return Promise.reject(Error('이미 연결 준비 중입니다'));
              return new Promise(resolve=>finishConnect=resolve);
            }
            if(path==='/api/permission-mode')return Promise.resolve({permissionMode:'auto',permissionModeOverride:'auto'});
            return Promise.resolve(active.connection ? {items:[]} : {items:[],connectRequired:true});
          };
          $('prompt').focus();$('prompt').value='/sk';$('prompt').setSelectionRange(3,3);
          const autocomplete=WorkspaceComposer.refresh();for(let i=0;i<12;i++)await Promise.resolve();
          assert.equal(typeof finishConnect,'function');
          const key={key:'Tab',shiftKey:true,preventDefault(){this.prevented=true;}};$('prompt').onkeydown(key);
          for(let i=0;i<12;i++)await Promise.resolve();assert.equal(key.prevented,true);
          assert.equal(paths.filter(path=>path==='/api/connect').length,1);
          finishConnect({connection:ready});await autocomplete;for(let i=0;i<24;i++)await Promise.resolve();
          assert.equal(paths.filter(path=>path==='/api/permission-mode').length,1);
          assert.equal(active.connection.permissionMode,'auto');assert.equal(active.messages.length,0);
          assert.equal($('prompt').value,'/sk');assert.equal(attachments.length,1);assert.equal(document.activeElement,$('prompt'));
        })()""")

    def test_manual_default_aliases_select_actual_choice_and_cycle_using_supported_protocol_name(self):
        self.run_case(r"""(async()=>{
          for(const [offered,actual] of [['manual','default'],['default','manual']]){
            WorkspaceInlineControls.close();active.connection=connection();
            active.connection.availablePermissionModes=[{value:offered,displayName:'Manual'},
              {value:'acceptEdits',displayName:'Accept edits'},{value:'plan',displayName:'Plan'},{value:'auto',displayName:'Auto'}];
            active.connection.permissionModeCycle=[offered,'acceptEdits','plan','auto'];
            active.connection.permissionMode='auto';active.connection.permissionModeOverride='auto';
            const modes=[];api=async(path,body)=>{assert.equal(path,'/api/permission-mode');modes.push(body.mode);
              return {permissionMode:body.mode===offered?actual:body.mode,permissionModeOverride:body.mode,
                permissionModeLabel:body.mode===offered?'manual mode on':body.mode+' on'};};
            $('prompt').focus();await WorkspaceInlineControls.cyclePermission();
            assert.equal(modes[0],offered);assert.equal(active.connection.permissionMode,actual);
            assert.equal(textFor('composer-permission'),'manual mode on');await $('composer-permission').onclick();
            assert.equal(choose('Manual').attributes['aria-pressed'],'true');assert.match(flatText(choose('Manual')),/✓/);
            assert.equal(choose('Auto').attributes['aria-pressed'],'false');
            updatePermissionControls();assert.match($('permission-mode-message').textContent,/현재: Manual/);
            $('prompt').focus();await WorkspaceInlineControls.cyclePermission();assert.equal(modes[1],'acceptEdits');
            assert.equal(active.state,'done');assertDraft();
          }
        })()""")

    def test_completion_joins_shortcut_connection_without_a_second_initialization(self):
        self.run_case(r"""(async()=>{
          active.connection=null;let finish;const calls=[];
          api=(path,body)=>{
            calls.push(path);
            if(path==='/api/connect')return new Promise(resolve=>finish=resolve);
            if(path==='/api/permission-mode')return Promise.resolve({permissionMode:'auto',permissionModeOverride:'auto'});
            return Promise.resolve(active.connection?{items:[]}:{items:[],connectRequired:true});
          };
          $('prompt').focus();const mode=WorkspaceInlineControls.cyclePermission();
          $('prompt').value='/sk';$('prompt').setSelectionRange(3,3);
          const complete=WorkspaceComposer.refresh();for(let i=0;i<12;i++)await Promise.resolve();
          assert.equal(calls.filter(path=>path==='/api/connect').length,1);
          finish({connection:{...connection(),permissionModeCycle:['default','auto']}});await Promise.all([mode,complete]);
          assert.equal(calls.filter(path=>path==='/api/permission-mode').length,1);
          assert.equal(active.connection.permissionMode,'auto');assert.equal(active.messages.length,0);assert.equal($('prompt').value,'/sk');
        })()""")

    def test_escape_from_prompt_cancels_preparing_mode_intent_but_preserves_connection_and_draft(self):
        self.run_case(r"""(async()=>{
          active.connection=null;let finish;const calls=[];
          api=(path)=>{calls.push(path);return new Promise(resolve=>finish=resolve);};$('prompt').focus();
          const mode=WorkspaceInlineControls.cyclePermission();assert.equal($('composer-controls-panel').hidden,false);
          const escape={key:'Escape',preventDefault(){this.prevented=true;}};$('prompt').onkeydown(escape);
          assert.equal(escape.prevented,true);assert.equal($('composer-controls-panel').hidden,true);
          finish({connection:{...connection(),permissionModeCycle:['default','auto']}});await mode;
          assert.equal(calls.join(','),'/api/connect');assert.equal(active.connection.permissionMode,'default');
          assert.equal(connectionPreparing,false);assert.equal($('composer-controls-panel').hidden,true);
          assert.equal(document.activeElement,$('prompt'));assert.equal(active.messages.length,0);assertDraft();
        })()""")

    def test_shared_initialization_failure_does_not_retry_or_apply_a_mode(self):
        self.run_case(r"""(async()=>{
          active.connection=null;let fail;const calls=[];
          api=(path)=>{calls.push(path);return path==='/api/connect'?new Promise((resolve,reject)=>fail=reject):Promise.resolve({items:[],connectRequired:true});};
          $('prompt').focus();$('prompt').value='/sk';$('prompt').setSelectionRange(3,3);
          const complete=WorkspaceComposer.refresh();for(let i=0;i<12;i++)await Promise.resolve();
          const mode=WorkspaceInlineControls.cyclePermission();fail(Error('연결 준비 실패'));await Promise.all([complete,mode]);
          assert.equal(calls.filter(path=>path==='/api/connect').length,1);assert.equal(calls.includes('/api/permission-mode'),false);
          assert.equal(connectionPreparing,false);assert.equal(active.connection,null);assert.equal(active.messages.length,0);
          assert.equal($('prompt').value,'/sk');assert.match($('runtime-panel-error').textContent,/연결 준비 실패/);
        })()""")

    def test_shortcut_does_not_join_a_different_tasks_pending_completion_connection(self):
        self.run_case(r"""(async()=>{
          active.connection=null;const replies={},calls=[];
          api=(path,body)=>{
            calls.push({path,...body});
            if(path==='/api/connect')return new Promise(resolve=>replies[body.id]=resolve);
            if(path==='/api/permission-mode')return Promise.resolve({permissionMode:'auto',permissionModeOverride:'auto'});
            return Promise.resolve({items:[],connectRequired:true});
          };
          $('prompt').focus();$('prompt').value='/sk';$('prompt').setSelectionRange(3,3);
          const completion=WorkspaceComposer.refresh();for(let i=0;i<12;i++)await Promise.resolve();
          active={...active,id:'B',workspace:'C:/fixture/B'};selectionGeneration++;WorkspaceComposer.contextChanged();
          const shortcut=WorkspaceInlineControls.cyclePermission();
          assert.equal(calls.filter(row=>row.path==='/api/connect').map(row=>row.id).join(','),'A,B');
          replies.A({connection:{...connection(),permissionModeCycle:['default','auto'],model:'A-model'}});await completion;
          assert.equal(active.connection,null);
          replies.B({connection:{...connection(),permissionModeCycle:['default','auto'],model:'B-model'}});await shortcut;
          assert.equal(active.connection.model,'B-model');assert.equal(active.connection.permissionMode,'auto');
          assert.equal(calls.filter(row=>row.path==='/api/permission-mode').map(row=>row.id).join(','),'B');
          assert.equal(active.messages.length,0);assert.equal($('prompt').value,'/sk');
        })()""")

    def test_escape_after_folder_confirmation_cancels_waiting_cycle_intent(self):
        self.run_case(r"""(async()=>{
          active.trusted=false;active.connection=null;let finish;const calls=[];
          api=(path)=>{calls.push(path);return path==='/api/connect'?new Promise(resolve=>finish=resolve):Promise.resolve({ok:true});};
          $('prompt').focus();await WorkspaceInlineControls.cyclePermission();$('trust').checked=true;$('trust').onchange();
          const trust=$('folder-form').onsubmit({submitter:Object.assign($('confirm-folder'),{value:'ok'}),preventDefault(){}});
          for(let i=0;i<12;i++)await Promise.resolve();assert.equal(typeof finish,'function');
          $('prompt').focus();const escape={key:'Escape',preventDefault(){this.prevented=true;}};$('prompt').onkeydown(escape);
          assert.equal(escape.prevented,true);
          finish({connection:{...connection(),permissionModeCycle:['default','auto']}});await trust;
          assert.equal(calls.join(','),'/api/trust,/api/connect');assert.equal(active.connection.permissionMode,'default');
          assert.equal($('composer-controls-panel').hidden,true);assert.equal(active.messages.length,0);assertDraft();
        })()""")

    def test_shift_tab_after_folder_confirmation_preserves_draft_and_returns_input_focus(self):
        self.run_case(r"""(async()=>{
          active.connection=null;active.trusted=false;const calls=[];
          api=async(path,body)=>{calls.push(path);return path==='/api/connect'?{connection:{...connection(),permissionModeCycle:['default','auto']}}
            :path==='/api/permission-mode'?{permissionMode:'auto',permissionModeOverride:'auto'}:{ok:true};};
          $('prompt').focus();await WorkspaceInlineControls.cyclePermission();assert.equal(calls.length,0);
          assert.equal($('folder-dialog').open,true);$('trust').focus();$('trust').checked=true;$('trust').onchange();
          await $('folder-form').onsubmit({submitter:Object.assign($('confirm-folder'),{value:'ok'}),preventDefault(){}});
          assert.equal(calls.join(','),'/api/trust,/api/connect,/api/permission-mode');
          assert.equal(document.activeElement,$('prompt'));assert.equal(active.connection.permissionMode,'auto');
          assert.equal(active.messages.length,0);assert.equal(active.state,'done');assertDraft();
        })()""")

    def test_shift_tab_with_suggestions_waits_for_actual_mode_and_ignores_key_repeat(self):
        self.run_case(r"""(async()=>{
          active.connection.permissionModeCycle=['default','auto'];let finish;const calls=[];
          api=(path,body)=>{calls.push({path,body});return path==='/api/permission-mode'?new Promise(resolve=>finish=resolve)
            :Promise.resolve({items:[{id:'s',invocation:'/skills',label:'/skills',supported:true}]});};
          $('prompt').focus();$('prompt').value='/sk';$('prompt').setSelectionRange(3,3);await WorkspaceComposer.refresh();
          const key=()=>({key:'Tab',shiftKey:true,preventDefault(){this.prevented=true;}});
          $('prompt').onkeydown(key());$('prompt').onkeydown({...key(),repeat:true});$('prompt').onkeydown(key());
          assert.equal(calls.filter(row=>row.path==='/api/permission-mode').length,1);
          assert.equal(active.connection.permissionMode,'default');assert.equal($('prompt').value,'/sk');
          finish({permissionMode:'default',permissionModeOverride:'auto',permissionModeLabel:'manual mode on'});
          for(let i=0;i<16;i++)await Promise.resolve();
          assert.equal(active.connection.permissionMode,'default');assert.equal(textFor('composer-permission'),'manual mode on');
          assert.equal(active.messages.length,0);assert.equal(active.state,'done');assert.equal(attachments.length,1);
        })()""")

    def test_ime_model_enter_and_modified_escape_do_not_apply_or_close_picker(self):
        self.run_case(r"""(async()=>{
          await $('composer-model').onclick();const input=$('runtime-panel-extra').children[0].querySelector('input');input.value='한글 모델';
          let calls=0;api=async()=>{calls++;};input.focus();
          for(const flags of [{isComposing:true},{keyCode:229},{defaultPrevented:true}]){
            const event={key:'Enter',...flags,preventDefault(){this.prevented=true;}};input.onkeydown(event);assert.notEqual(event.prevented,true);
          }
          for(const flags of [{isComposing:true},{keyCode:229},{ctrlKey:true},{altKey:true},{shiftKey:true},{metaKey:true}]){
            const event={key:'Escape',...flags,preventDefault(){this.prevented=true;}};$('composer-controls-panel').onkeydown(event);
            assert.notEqual(event.prevented,true);assert.equal($('composer-controls-panel').hidden,false);
          }
          assert.equal(calls,0);assert.equal(document.activeElement,input);assertDraft();
        })()""")

    def test_open_permission_menu_tracks_control_events_without_rebuilding_or_losing_focus(self):
        self.run_case(r"""(async()=>{
          active.connection.availablePermissionModes=[{value:'manual',displayName:'Manual'},{value:'auto',displayName:'Auto'}];
          active.connection.permissionMode='auto';active.connection.permissionModeOverride='auto';
          await $('composer-permission').onclick();const manual=choose('Manual'),auto=choose('Auto');manual.focus();
          assert.equal(auto.attributes['aria-pressed'],'true');
          handleEvent({type:'permission_mode_changed',data:{permissionMode:'default',permissionModeOverride:'manual',permissionModeLabel:'manual mode on'}});
          assert.equal(choose('Manual'),manual);assert.equal(document.activeElement,manual);
          assert.equal(manual.attributes['aria-pressed'],'true');assert.match(flatText(manual),/✓/);
          assert.equal(auto.attributes['aria-pressed'],'false');assert.doesNotMatch(flatText(auto),/✓/);
          assert.equal(textFor('composer-permission'),'manual mode on');assert.equal(active.state,'done');assertDraft();
        })()""")

    def test_permission_event_before_http_ack_keeps_actual_manual_alias_selected_after_reopen(self):
        self.run_case(r"""(async()=>{
          active.connection.availablePermissionModes=[{value:'manual',displayName:'Manual'},{value:'auto',displayName:'Auto'}];
          active.connection.permissionMode='auto';active.connection.permissionModeOverride='auto';
          await $('composer-permission').onclick();let reply;api=()=>new Promise(resolve=>reply=resolve);
          const pending=choose('Manual').onclick();
          const state={permissionMode:'default',permissionModeOverride:'manual',permissionModeLabel:'manual mode on'};
          handleEvent({type:'permission_mode_changed',data:state});assert.equal(choose('Manual').attributes['aria-pressed'],'true');
          reply({...state});await pending;await $('composer-permission').onclick();
          assert.equal(choose('Manual').attributes['aria-pressed'],'true');assert.equal(choose('Auto').attributes['aria-pressed'],'false');
          assert.equal(active.state,'done');assertDraft();
        })()""")

    def test_shift_tab_respects_ime_other_inputs_modifiers_and_auto_rejection(self):
        self.run_case(r"""(async()=>{
          active.connection.permissionModeCycle=['default','auto'];let calls=0;api=async()=>{calls++;throw Error('회사 정책 거절');};
          const event=extra=>({key:'Tab',shiftKey:true,preventDefault(){this.prevented=true;},...extra});
          $('model-input').focus();assert.equal(WorkspaceInlineControls.keydown(event()),false);
          $('prompt').focus();
          for(const extra of [{isComposing:true},{keyCode:229},{ctrlKey:true},{altKey:true},{metaKey:true},{key:'Enter'}]){
            const e=event(extra);$('prompt').onkeydown(e);assert.notEqual(e.prevented,true);
          }
          $('prompt').oncompositionstart();const ime=event();$('prompt').onkeydown(ime);assert.notEqual(ime.prevented,true);$('prompt').oncompositionend();
          assert.equal(calls,0);const key=event();$('prompt').onkeydown(key);for(let i=0;i<12;i++)await Promise.resolve();
          assert.equal(calls,1);assert.equal(active.connection.permissionMode,'default');assert.equal(active.state,'done');
          assert.match($('composer-control-status').textContent,/회사 정책 거절/);assertDraft();
        })()""")

    def test_tab_completion_and_shift_enter_remain_available_with_mode_shortcut(self):
        self.run_case(r"""(async()=>{
          const paths=[];api=async(path)=>{paths.push(path);return {items:[{id:'s',invocation:'/company:skill',label:'/company:skill',supported:true}]};};
          $('prompt').focus();$('prompt').value='/ski';$('prompt').setSelectionRange(4,4);await WorkspaceComposer.refresh();
          const newline={key:'Enter',shiftKey:true,preventDefault(){this.prevented=true;}};$('prompt').onkeydown(newline);assert.notEqual(newline.prevented,true);
          const tab={key:'Tab',preventDefault(){this.prevented=true;}};$('prompt').onkeydown(tab);
          assert.equal(tab.prevented,true);assert.equal($('prompt').value,'/company:skill ');assert.equal(paths.join(','),'/api/completions');
        })()""")

    def test_rejected_model_notice_clears_on_next_request_with_original_model(self):
        self.run_case(r"""(async()=>{
          active.lastRunId='first';
          await $('composer-model').onclick();
          api=async()=>{throw Error('회사 모델 변경 거절');};
          await choose('회사 모델').onclick();WorkspaceInlineControls.close();
          const note=$('composer-control-status');
          assert.match(note.textContent,/회사 모델 변경 거절/);assert.equal(note.hidden,false);
          handleEvent({type:'status',data:{state:'running',runId:'second'}});
          assert.doesNotMatch(note.textContent,/회사 모델 변경 거절/);
          assert.match(note.textContent,/요청이 끝나면/);assert.equal(note.dataset.error,'false');assertDraft();
          handleEvent({type:'result',data:{lastRunId:'second'}});
          assert.equal(note.hidden,true);assertDraft();
        })()""")

    def test_model_selection_changes_only_after_ack_and_keeps_draft_and_attachment(self):
        self.run_case(r"""(async()=>{
          await $('composer-model').onclick();let reply,body;
          api=(path,data)=>{assert.equal(path,'/api/model');body=data;return new Promise(resolve=>reply=resolve);};
          const pending=choose('회사 모델').onclick();assert.equal(body.id,'A');assert.equal(body.model,'company-next');
          assert.equal(textFor('composer-model'),'기존 모델');assert.equal($('send').disabled,true);
          assert.equal([...$('runtime-panel-options').children].every(node=>node.disabled),true);
          reply({modelOverride:'company-next',session:{connection:{model:'company-next',modelOverride:'company-next'}}});
          await pending;assert.equal(textFor('composer-model'),'회사 모델');assert.equal($('send').disabled,false);
          assert.equal($('composer-controls-panel').hidden,true);assert.match($('composer-control-status').textContent,/변경을 확인/);
          assertDraft();
        })()""")

    def test_custom_model_uses_same_setter_and_empty_value_is_not_sent(self):
        self.run_case(r"""(async()=>{
          await $('composer-model').onclick();const box=$('runtime-panel-extra').children[0],input=box.querySelector('input'),button=box.querySelector('button');
          let calls=[];api=async(path,body)=>{calls.push({path,body});return {modelOverride:body.model,model:body.model};};
          await button.onclick();assert.equal(calls.length,0);assert.match($('runtime-panel-error').textContent,/모델 이름/);
          input.value='  company/custom  ';await button.onclick();assert.equal(calls.length,1);
          assert.equal(calls[0].path,'/api/model');assert.equal(calls[0].body.model,'company/custom');
          assert.equal(textFor('composer-model'),'company/custom');assertDraft();
        })()""")

    def test_permission_list_excludes_unsafe_mode_and_preserves_cli_values(self):
        self.run_case(r"""(async()=>{
          await $('composer-permission').onclick();assert.doesNotMatch(flatText($('runtime-panel-options')),/모든 승인 생략/);
          assert.equal($('runtime-panel-options').children.length,3);let call;
          api=async(path,body)=>{call={path,body};return {permissionMode:'auto',permissionModeOverride:'auto'};};
          await choose('자동 판단').onclick();assert.equal(call.path,'/api/permission-mode');
          assert.equal(call.body.mode,'auto');assert.equal(Object.keys(call.body).sort().join(','),'id,mode');
          assert.equal(textFor('composer-permission'),'자동 판단');assertDraft();
        })()""")

    def test_rejection_stays_inline_and_retains_current_connection_value(self):
        self.run_case(r"""(async()=>{
          await $('composer-permission').onclick();api=async()=>{throw new Error('회사 정책에서 변경을 거절했어요.');};
          await choose('자동 판단').onclick();assert.equal(textFor('composer-permission'),'직접 승인');
          assert.equal($('composer-controls-panel').hidden,false);assert.equal($('runtime-panel-error').hidden,false);
          assert.match($('runtime-panel-error').textContent,/회사 정책/);assert.equal($('composer-control-status').dataset.error,'true');
          assert.equal(choose('자동 판단').disabled,false);assert.notEqual($('settings-dialog').open,true);assertDraft();
        })()""")

    def test_effort_distinguishes_requested_from_actual_and_waits_for_response(self):
        self.run_case(r"""(async()=>{
          await $('composer-effort').onclick();let reply,body;
          api=(path,data)=>{assert.equal(path,'/api/effort');body=data;return new Promise(resolve=>reply=resolve);};
          const pending=choose('high').onclick();assert.equal(body.effort,'high');assert.equal(textFor('composer-effort'),'medium');
          assert.equal($('send').disabled,true);
          reply({effort:null,effortOverride:'high',effortSupport:'requested',reconnectRequired:true});await pending;
          assert.equal(textFor('composer-effort'),'요청 high');assert.match($('composer-control-status').textContent,/실제 적용 수준은 확인하지 못/);
          assert.doesNotMatch($('composer-control-status').textContent,/실제 high/);assert.equal(effortChanging,false);
          active.connection.effort='medium';active.connection.effortSupport='confirmed';WorkspaceInlineControls.render();
          assert.equal(textFor('composer-effort'),'medium');assertDraft();
        })()""")

    def test_effort_auto_picker_preserves_model_permission_and_live_connection(self):
        self.run_case(r"""(async()=>{
          await $('composer-effort').onclick();assert.equal(choose('auto').disabled,true);
          WorkspaceInlineControls.close();active.modelOverride='company-next';active.connection.modelOverride='company-next';
          active.connection.effortOverride='high';active.connection.permissionModeOverride='auto';
          await $('composer-effort').onclick();const reset=choose('auto');
          assert.equal(reset.disabled,false);assert.match(flatText(reset),/변경 전 확인한 Effort/);
          let body;api=async(path,data)=>{assert.equal(path,'/api/effort');body=data;return {
            effort:'medium',effortOverride:null,effortSupport:'confirmed',reconnectRequired:false};};
          await reset.onclick();assert.equal(body.effort,null);assert.equal(Object.keys(body).sort().join(','),'effort,id');
          assert.equal(active.modelOverride,'company-next');assert.equal(active.connection.modelOverride,'company-next');
          assert.equal(active.connection.permissionModeOverride,'auto');assert.equal(active.connection.effortOverride,null);
          assert.equal(active.connection.connected,true);assert.match($('composer-control-status').textContent,/변경 전 확인한 수준으로 복원/);
          assertDraft();
        })()""")

    def test_effort_clamp_displays_confirmed_actual_level_and_reports_requested_level(self):
        self.run_case(r"""(async()=>{
          await $('composer-effort').onclick();api=async(path,body)=>({effort:'medium',effortOverride:body.effort,
            effortSupport:'confirmed',availableEfforts:connection().availableEfforts});
          await choose('high').onclick();assert.equal(textFor('composer-effort'),'medium');
          assert.match($('composer-control-status').textContent,/요청 high · 실제 적용 medium/);
          assert.match($('composer-control-status').textContent,/모델·회사 정책 제한/);
          assert.equal($('composer-controls-panel').hidden,true);assertDraft();
        })()""")

    def test_effort_rejection_applies_capability_event_and_preserves_draft(self):
        self.run_case(r"""(async()=>{
          await $('composer-effort').onclick();let calls=0;
          api=async()=>{calls++;handleEvent({type:'effort_changed',data:{...connection(),effortSupport:'unavailable',
            capabilities:{setModel:true,setPermissionMode:true,setEffort:false}}});throw new Error('회사 정책으로 추론 수준 변경이 거절되었습니다.');};
          await choose('high').onclick();assert.equal(calls,1);assert.equal(textFor('composer-effort'),'medium');
          assert.equal(active.connection.effortSupport,'unavailable');assert.equal(choose('high').disabled,true);
          assert.equal($('composer-controls-panel').hidden,false);assert.match($('runtime-panel-error').textContent,/변경이 거절/);
          assert.equal($('composer-control-status').dataset.error,'true');assert.equal(effortChanging,false);assertDraft();
        })()""")

    def test_initial_connection_loads_without_user_message_and_survives_early_connected_event(self):
        self.run_case(r"""(async()=>{
          active.connection=null;let reply,calls=[];
          api=(path,body)=>{calls.push({path,body});return new Promise(resolve=>reply=resolve);};
          const pending=$('composer-model').onclick();assert.equal(calls.length,1);assert.equal(calls[0].path,'/api/connect');
          assert.equal(Object.keys(calls[0].body).join(','),'id');assert.equal(connectionPreparing,true);
          assert.equal($('send').disabled,true);assert.match($('composer-control-status').textContent,/불러오는 중/);
          handleEvent({type:'connected',data:connection()});assert.equal($('composer-controls-panel').hidden,false);
          reply({connection:connection()});await pending;assert.ok(choose('회사 모델'));
          assert.equal(connectionPreparing,false);assert.equal($('send').disabled,false);assert.equal(active.messages.length,0);
          assert.equal(calls.length,1);assertDraft();
        })()""")

    def test_connection_failure_offers_explicit_retry_without_automatic_resend(self):
        self.run_case(r"""(async()=>{
          active.connection=null;let calls=0;api=async()=>{calls++;throw new Error('초기화 연결 실패');};
          await $('composer-model').onclick();assert.equal(calls,1);assert.equal(connectionPreparing,false);
          assert.match($('runtime-panel-error').textContent,/초기화 연결 실패/);
          assert.equal($('runtime-panel-extra').children[0].textContent,'다시 불러오기');
          api=async path=>{calls++;assert.equal(path,'/api/connect');return {connection:connection()};};
          await $('runtime-panel-extra').children[0].onclick();assert.equal(calls,2);assert.ok(choose('회사 모델'));
          assert.equal($('runtime-panel-error').hidden,true);assertDraft();
        })()""")

    def test_home_explains_task_requirement_and_starts_only_when_clicked(self):
        self.run_case(r"""(async()=>{
          active=null;let calls=0,started=0;api=async()=>{calls++;};$('new-chat').onclick=()=>started++;
          WorkspaceInlineControls.render();await $('composer-effort').onclick();assert.equal(calls,0);assert.equal(started,0);
          assert.match($('runtime-panel-note').textContent,/업무를 선택/);
          assert.equal($('runtime-panel-extra').children[0].textContent,'새 업무 시작');
          $('runtime-panel-extra').children[0].onclick();assert.equal(started,1);assert.equal($('composer-controls-panel').hidden,true);
          assertDraft();
        })()""")

    def test_untrusted_task_confirms_folder_then_loads_controls_without_sending_draft(self):
        self.run_case(r"""(async()=>{
          active.trusted=false;active.connection=null;const calls=[];
          api=async(path,body)=>{calls.push({path,body});return path==='/api/connect'?{connection:connection()}:{ok:true};};
          await $('composer-permission').onclick();assert.equal(calls.length,0);assert.equal($('folder-dialog').open,true);
          assert.equal($('folder-form').dataset.afterTrust,'controls');assert.equal($('composer-controls-panel').hidden,true);
          $('trust').checked=true;$('trust').onchange();await $('folder-form').onsubmit({submitter:Object.assign($('confirm-folder'),{value:'ok'}),preventDefault(){}});
          assert.equal(calls.map(call=>call.path).join(','),'/api/trust,/api/connect');
          assert.equal($('composer-controls-panel').hidden,false);assert.ok(choose('자동 판단'));assertDraft();
        })()""")

    def test_stale_model_response_after_task_roundtrip_never_changes_current_view(self):
        self.run_case(r"""(async()=>{
          await $('composer-model').onclick();let reply;api=()=>new Promise(resolve=>reply=resolve);
          const pending=choose('회사 모델').onclick();selectionGeneration++;active={id:'B',state:'done'};
          selectionGeneration++;active={id:'A',state:'done',trusted:true,connection:connection(),modelOverride:null};
          active.connection.model='fresh-current';WorkspaceInlineControls.render();
          reply({model:'company-next',modelOverride:'company-next'});await pending;
          assert.equal(textFor('composer-model'),'fresh-current');assert.equal($('composer-controls-panel').hidden,true);
          assert.doesNotMatch($('composer-control-status').textContent,/변경을 확인/);assertDraft();
        })()""")

    def test_stale_connection_reply_never_replaces_another_tasks_options(self):
        self.run_case(r"""(async()=>{
          active.connection=null;let reply;api=()=>new Promise(resolve=>reply=resolve);
          const pending=$('composer-model').onclick();selectionGeneration++;
          active={id:'B',title:'업무 B',state:'done',trusted:true,connection:connection(),modelOverride:null};active.connection.model='B-model';
          WorkspaceInlineControls.render();reply({connection:connection()});await pending;
          assert.equal(active.id,'B');assert.equal(active.connection.model,'B-model');assert.equal(textFor('composer-model'),'B-model');
          assert.equal($('composer-controls-panel').hidden,true);assert.equal(connectionPreparing,false);assertDraft();
        })()""")

    def test_busy_state_closes_picker_and_escape_restores_chip_focus(self):
        self.run_case(r"""(async()=>{
          await $('composer-model').onclick();const event={key:'Escape',preventDefault(){this.prevented=true;}};
          $('composer-controls-panel').onkeydown(event);assert.equal(event.prevented,true);
          assert.equal($('composer-controls-panel').hidden,true);assert.equal(document.activeElement,$('composer-model'));
          await $('composer-permission').onclick();setStatus('running');
          assert.equal($('composer-controls-panel').hidden,true);
          for(const id of ['composer-model','composer-effort','composer-permission'])assert.equal($(id).disabled,true);
          let calls=0;api=async()=>{calls++;};await $('composer-effort').onclick();assert.equal(calls,0);
          assert.match($('composer-control-status').textContent,/요청이 끝나면/);assertDraft();
        })()""")

    def test_real_connected_event_keeps_live_permission_click_and_shift_tab_enabled(self):
        self.run_case(r"""(async()=>{
          // CLI system/init originally omitted `connected`, unlike the manually
          // prepared connection fixture. Exercise the actual event -> running
          // path and the prompt handler, not just the inline handler in isolation.
          for(const connectedFlag of [undefined,true]){
            const initialized={...connection(),permissionModeCycle:['default','auto'],
              capabilities:{...connection().capabilities,setPermissionModeWhileRunning:true}};
            delete initialized.connected;
            if(connectedFlag!==undefined)initialized.connected=connectedFlag;
            handleEvent({type:'connected',data:initialized});
            handleEvent({type:'status',data:{state:'running',runId:'wire-run'}});
            assert.equal(active.connection.connected,true);
            assert.equal($('composer-permission').disabled,false);
            assert.equal($('composer-model').disabled,true);assert.equal($('composer-effort').disabled,true);
            const calls=[];api=async(path,body)=>{
              calls.push({path,body});
              return {permissionMode:body.mode,permissionModeOverride:body.mode,permissionModeChangePending:false};
            };
            await $('composer-permission').onclick();
            await choose('자동 판단').onclick();
            assert.equal(active.connection.permissionMode,'auto');
            $('prompt').focus();
            const event={key:'Tab',shiftKey:true,preventDefault(){this.defaultPrevented=true;}};
            $('prompt').onkeydown(event);
            for(let i=0;i<16;i++)await Promise.resolve();
            assert.equal(event.defaultPrevented,true);
            assert.deepEqual(calls.map(call=>[call.path,call.body.mode]),
              [['/api/permission-mode','auto'],['/api/permission-mode','default']]);
            assert.equal(active.connection.permissionMode,'default');
            assert.equal(active.state,'running');assert.equal(active.lastRunId,'wire-run');assertDraft();
          }
        })()""")

    def test_connected_event_explicit_closed_marker_does_not_enable_live_permission(self):
        self.run_case(r"""(async()=>{
          handleEvent({type:'connected',data:{...connection(),connected:false,
            capabilities:{...connection().capabilities,setPermissionModeWhileRunning:true}}});
          handleEvent({type:'status',data:{state:'running'}});
          assert.equal(active.connection.connected,false);assert.equal($('composer-permission').disabled,true);
          let calls=0;api=async()=>{calls++;};
          await $('composer-permission').onclick();
          $('prompt').focus();const event={key:'Tab',shiftKey:true,preventDefault(){this.defaultPrevented=true;}};
          $('prompt').onkeydown(event);
          assert.equal(event.defaultPrevented,undefined);assert.equal(calls,0);assertDraft();
        })()""")

    def test_live_permission_click_keeps_active_run_and_human_request_cards(self):
        self.run_case(r"""(async()=>{
          active.connection.capabilities.setPermissionModeWhileRunning=true;
          for(const state of ['starting','running','approval','question']){
            active.connection.permissionMode='default';active.connection.permissionModeOverride=null;
            active.state=state;active.lastRunId='current-run';setStatus(state,'현재 파일을 확인하고 있어요','current-run');
            const card=el('section','직접 확인할 승인 요청');$('requests').replaceChildren(card);
            const messages=active.messages,run=active.lastRunId,choice={id:'human-choice'};active.pendingRequests=[choice];
            let finish;const calls=[];api=(path,body)=>{calls.push({path,body});return new Promise(resolve=>finish=resolve);};
            assert.equal($('composer-model').disabled,true);assert.equal($('composer-effort').disabled,true);
            assert.equal($('composer-permission').disabled,false);
            await $('composer-permission').onclick();const option=choose('자동 판단');
            assert.equal($('composer-controls-panel').hidden,false);const change=option.onclick();await option.onclick();
            assert.equal(calls.length,1);assert.equal(calls[0].path,'/api/permission-mode');
            assert.equal(active.connection.permissionMode,'default');assert.equal(active.state,state);
            assert.equal($('status-text').textContent,'현재 파일을 확인하고 있어요');
            assert.equal($('requests').children[0],card);assert.equal(card.inert,false);assertDraft();
            finish({permissionMode:'auto',permissionModeOverride:'auto',permissionModeChangePending:false});await change;
            assert.equal(active.connection.permissionMode,'auto');assert.equal(active.state,state);
            assert.equal(active.lastRunId,run);assert.equal(active.messages,messages);
            assert.equal(active.pendingRequests[0],choice);assert.equal($('requests').children[0],card);
            assert.equal($('status-text').textContent,'현재 파일을 확인하고 있어요');assertDraft();
          }
        })()""")

    def test_shift_tab_live_permission_requires_capability_and_keeps_model_effort_idle_only(self):
        self.run_case(r"""(async()=>{
          active.connection.permissionModeCycle=['default','auto'];active.state='running';$('prompt').focus();
          let finish;const calls=[];api=(path,body)=>{calls.push({path,body});return new Promise(resolve=>finish=resolve);};
          const key=()=>({key:'Tab',shiftKey:true,preventDefault(){this.prevented=true;}});
          assert.equal(WorkspaceInlineControls.keydown(key()),false);assert.equal(calls.length,0);
          active.connection.capabilities.setPermissionModeWhileRunning=true;setStatus('running');
          assert.equal(WorkspaceInlineControls.keydown(key()),true);
          WorkspaceInlineControls.keydown({...key(),repeat:true});WorkspaceInlineControls.keydown(key());
          assert.equal(calls.length,1);assert.equal(calls[0].body.mode,'auto');assertDraft();
          assert.equal(await setModel('company-next'),null);assert.equal(await setEffort('high'),null);
          finish({permissionMode:'auto',permissionModeOverride:'auto'});for(let i=0;i<16;i++)await Promise.resolve();
          assert.equal(active.state,'running');assert.equal(textFor('composer-permission'),'자동 판단');assertDraft();
          active.connection.capabilities.setPermissionModeWhileRunning=false;setStatus('running');
          assert.equal($('composer-permission').disabled,true);
          await $('composer-permission').onclick();assert.equal($('composer-controls-panel').hidden,true);
        })()""")

    def test_uncertain_live_permission_ack_blocks_repeats_until_late_actual_event(self):
        self.run_case(r"""(async()=>{
          active.connection.capabilities.setPermissionModeWhileRunning=true;active.state='approval';
          active.connection.permissionModeCycle=['default','auto'];setStatus('approval');
          const card=el('section','승인 대기');$('requests').append(card);let calls=0;
          api=async()=>{calls++;const failure=Error('변경 응답 대기 중');failure.connection={...connection(),
            capabilities:{...connection().capabilities,setPermissionModeWhileRunning:true},
            permissionMode:'',permissionModeSource:'unreported',permissionModeChangePending:true};throw failure;};
          const result=await setPermissionMode('auto');assert.equal(result.ok,false);
          assert.equal(active.connection.permissionMode,'');assert.equal(active.connection.permissionModeChangePending,true);
          assert.equal($('composer-permission').disabled,true);assert.equal(await setPermissionMode('auto'),null);
          $('prompt').focus();assert.equal(WorkspaceInlineControls.keydown({key:'Tab',shiftKey:true,preventDefault(){}}),false);
          assert.equal(calls,1);assert.equal(active.state,'approval');assert.equal($('requests').children[0],card);assertDraft();
          handleEvent({type:'permission_mode_changed',data:{permissionMode:'auto',permissionModeOverride:'auto',permissionModeChangePending:false}});
          assert.equal($('composer-permission').disabled,false);assert.equal(textFor('composer-permission'),'자동 판단');
          assert.equal(active.state,'approval');assert.equal($('requests').children[0],card);assertDraft();
        })()""")

    def test_live_permission_ack_does_not_restore_run_after_result_arrives(self):
        self.run_case(r"""(async()=>{
          active.connection.capabilities.setPermissionModeWhileRunning=true;active.state='running';active.lastRunId='run-a';setStatus('running');
          let finish;api=()=>new Promise(resolve=>finish=resolve);const change=setPermissionMode('auto');
          handleEvent({type:'result',data:{runId:'run-a'}});
          assert.equal(active.state,'done');const resultText=$('status-text').textContent;
          finish({permissionMode:'auto',permissionModeOverride:'auto',permissionModeChangePending:false});await change;
          assert.equal(active.state,'done');assert.equal(active.lastRunId,'run-a');
          assert.equal($('status-text').textContent,resultText);assert.equal($('status').classList.contains('busy'),false);
          assertDraft();
        })()""")

    def test_reconnect_only_permission_reset_never_closes_active_question(self):
        self.run_case(r"""(async()=>{
          active.connection.capabilities.setPermissionModeWhileRunning=true;
          active.connection.permissionModeOverride='auto';active.connection.permissionMode='auto';
          active.connection.permissionModeResetRequiresReconnect=true;active.state='question';setStatus('question');
          let calls=0;api=async()=>{calls++;};await $('composer-permission').onclick();
          assert.equal(choose('기존 설정 사용').disabled,true);assert.equal($('permission-mode-reset').disabled,true);
          const result=await setPermissionMode(null);assert.equal(result.ok,false);assert.match(result.error,/현재 요청이 끝난 뒤/);
          assert.equal(calls,0);assert.equal(active.state,'question');assert.equal(active.connection.permissionMode,'auto');assertDraft();
        })()""")


if __name__ == '__main__':
    unittest.main()
