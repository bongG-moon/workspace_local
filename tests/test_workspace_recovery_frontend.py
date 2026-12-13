"""Behavior checks for the shipped, selected-task folder recovery UI."""
from pathlib import Path
import shutil
import subprocess
import unittest
import runpy

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which('node')
HARNESS = r'''
const fs=require('fs'),vm=require('vm'),assert=require('assert');
class Element {
  constructor(){this.hidden=false;this.open=false;this.disabled=false;this.checked=false;this.value='';this.textContent='';this.attrs={};}
  setAttribute(k,v){this.attrs[k]=String(v);} focus(){this.focused=true;}
  close(){this.open=false;this.onclose?.();}
}
const nodes=new Map(),get=id=>{if(!nodes.has(id))nodes.set(id,new Element());return nodes.get(id);};
const context={console,assert,URLSearchParams,encodeURIComponent,AbortController,crypto:require('node:crypto').webcrypto,document:{getElementById:get}};
vm.createContext(context);vm.runInContext(fs.readFileSync(process.argv[2],'utf8'),context);
const setup=`
let active={id:'A',kind:'work',workspace:'C:/old',title:'이전 업무',generation:1};
let closed=false,blocked=false,saved=0,original=0,trust=0,applied=[],handed=[],requests=[],messages=[];
const missing={workspace:'C:/old',status:'missing',canRecover:true,canRecreate:true,reason:''};
let handler=async()=>({...missing}),picker=async()=>({paths:['C:/new']});
const checked=body=>({workspace:body.workspace||body.expectedWorkspace,action:body.action,canRecover:true,
  requiresConfirmation:false,confirmationToken:'checked-token',hasExistingFiles:false,relatedSessions:[],reason:''});
let inspect=async body=>checked(body);
const $=id=>document.getElementById('workspace-recovery-'+id);
const ui=WorkspaceRecovery;
let navigateHandoff=async item=>{handed.push(item);active={...item,generation:active.generation+1};ui.reset();};
ui.mount({context:()=>active,isClosed:()=>closed,isBlocked:()=>blocked,
  api:(path,body,signal)=>{requests.push({path,body,signal});return path==='/api/session/workspace-recovery-check'?inspect(body,signal):handler(path,body,signal);},
  toast:m=>messages.push(m),showDialog:id=>document.getElementById(id).open=true,
  saveDraft:()=>saved++,originalFolder:()=>original++,confirmTrust:()=>trust++,
  pick:options=>picker(options),apply:item=>{applied.push(item);active={...active,...item};},
  applyHandoff:item=>navigateHandoff(item)});
const settle=()=>new Promise(resolve=>setTimeout(resolve,0));
const submit=()=> $('form').onsubmit({preventDefault(){}});
const acceptTrust=()=>{$('trust').checked=true;$('trust').onchange();};
const confirm=async()=>{await submit();acceptTrust();await submit();};
`;
context.setTimeout=setTimeout;
Promise.resolve(vm.runInContext('(async()=>{'+setup+process.argv[3]+'})()',context)).catch(e=>{console.error(e.stack||e);process.exitCode=1;});
'''


@unittest.skipUnless(NODE, 'Node.js is required')
class WorkspaceRecoveryFrontendTests(unittest.TestCase):
    def run_case(self, script):
        result = subprocess.run([NODE, '-', str(ROOT/'local_app/web/workspace-recovery.js'), script],
                                input=HARNESS, text=True, encoding='utf-8', capture_output=True, timeout=10)
        self.assertEqual(0, result.returncode, result.stderr or result.stdout)

    def test_selected_view_checks_once_and_home_clears_notice(self):
        self.run_case(r'''
          ui.selected();await settle();assert.equal(requests.length,1);
          assert.equal(requests[0].path,'/api/session/workspace-status?id=A');
          assert.equal($('notice').hidden,false);assert.match($('text').textContent,/대화 기록/);
          active=null;ui.reset();await settle();assert.equal($('notice').hidden,true);assert.equal(requests.length,1);
        ''')

    def test_old_selection_response_cannot_offer_recovery_on_another_task(self):
        self.run_case(r'''
          let resolve;handler=()=>new Promise(r=>resolve=r);ui.selected();
          active={id:'B',kind:'work',workspace:'C:/B',generation:2};ui.reset();
          resolve({...missing});await settle();assert.equal($('notice').hidden,true);assert.equal(ui.needsRecovery(),false);
        ''')

    def test_connect_confirms_trust_inline_and_keeps_draft_without_sending(self):
        self.run_case(r'''
          await ui.open();assert.equal($('dialog').open,true);assert.equal($('old-path').textContent,'C:/old');
          $('path').value='C:/new';$('path').oninput();
          assert.equal($('trust').checked,false);assert.equal($('trust').required,false);
          handler=async(path,body)=>({ok:true,session:{id:'A',kind:'work',workspace:body.workspace,trusted:true,messages:[{text:'old reply'}]}});
          await confirm();const write=requests.find(r=>r.path==='/api/session/workspace-recover');
          assert.equal(write.path,'/api/session/workspace-recover');assert.deepEqual(write.body,{id:'A',expectedWorkspace:'C:/old',action:'connect',workspace:'C:/new',trusted:true,confirmationToken:'checked-token'});
          assert.equal(saved,1);assert.equal(applied.length,1);assert.equal(trust,0);
          assert.equal($('dialog').open,false);assert.equal($('notice').hidden,true);assert.equal(ui.awaitingTrust(),false);
          handler=async()=>({workspace:'C:/new',status:'available',canRecover:false,canRecreate:false});
          ui.selected();await settle();assert.equal($('notice').hidden,true);assert.equal(active.trusted,true);
          assert.equal(requests.filter(r=>['/api/send','/api/trust','/api/connect'].includes(r.path)).length,0);
        ''')

    def test_recreate_trust_is_explicit_and_bound_to_exact_old_path(self):
        self.run_case(r'''
          await ui.open();$('connect').checked=false;$('recreate').checked=true;$('recreate').onchange();
          assert.equal($('new-fields').hidden,true);assert.equal($('path').required,false);
          handler=async()=>({ok:true,session:{...active,trusted:true}});await confirm();
          assert.deepEqual(requests.find(r=>r.path==='/api/session/workspace-recover').body,{id:'A',expectedWorkspace:'C:/old',action:'recreate',trusted:true,confirmationToken:'checked-token'});
          assert.equal(active.trusted,true);assert.equal($('notice').hidden,true);assert.equal(trust,0);
        ''')

    def test_inspection_does_not_require_consent_but_final_submit_does(self):
        self.run_case(r'''
          await ui.open();$('path').value='C:/new';$('path').oninput();
          assert.equal($('trust').checked,false);assert.equal($('apply').disabled,false);
          await submit();assert.equal($('trust').required,true);assert.equal($('apply').disabled,true);
          await submit();assert.equal(requests.filter(r=>r.path==='/api/session/workspace-recover').length,0);
          acceptTrust();assert.equal($('apply').disabled,false);
          $('trust').checked=false;$('trust').onchange();assert.equal($('apply').disabled,true);
          // Even a stale enabled button cannot substitute for consent.
          $('apply').disabled=false;await submit();assert.equal(saved,0);
          assert.equal(requests.filter(r=>r.path==='/api/session/workspace-recover').length,0);
        ''')

    def test_path_action_picker_refresh_and_reopening_clear_consent(self):
        self.run_case(r'''
          await ui.open();$('path').value='C:/one';$('path').oninput();acceptTrust();
          $('path').value='C:/two';$('path').oninput();assert.equal($('trust').checked,false);
          acceptTrust();$('connect').checked=false;$('recreate').checked=true;$('recreate').onchange();
          assert.equal($('trust').checked,false);acceptTrust();
          $('connect').checked=true;$('recreate').checked=false;$('connect').onchange();
          assert.equal($('trust').checked,false);acceptTrust();$('browse').onclick();await settle();
          assert.equal($('path').value,'C:/new');assert.equal($('trust').checked,false);
          acceptTrust();$('refresh').onclick();await settle();assert.equal($('trust').checked,false);
          acceptTrust();$('dialog').close();await ui.open();assert.equal($('trust').checked,false);
          $('path').value='C:/new';$('path').oninput();acceptTrust();ui.reset();
          assert.equal($('trust').checked,false);
        ''')

    def test_silent_destination_change_cannot_reuse_previous_consent(self):
        self.run_case(r'''
          await ui.open();$('path').value='C:/one';$('path').oninput();await submit();acceptTrust();
          $('path').value='C:/two';ui.changed();assert.equal($('trust').checked,false);
          assert.equal($('apply').textContent,'폴더 사용 상태 확인');await submit();
          assert.equal($('review-path').textContent,'C:/two');assert.equal($('apply').disabled,true);
          await submit();assert.equal(requests.filter(r=>r.path==='/api/session/workspace-recover').length,0);
        ''')

    def test_untrusted_or_wrong_destination_response_cannot_report_success(self):
        for response in ("{id:'A',workspace:'C:/new',trusted:false}",
                         "{id:'A',workspace:'C:/other',trusted:true}"):
            with self.subTest(response=response):
                self.run_case(r'''
                  await ui.open();$('path').value='C:/new';$('path').oninput();
                  handler=async()=>({ok:true,session:''' + response + r'''});await confirm();
                  assert.equal(applied.length,0);assert.equal($('dialog').open,true);
                  assert.equal($('trust').checked,false);assert.match($('message').textContent,/확인하지 못/);
                  assert.equal(messages.length,0);assert.equal(trust,0);
                ''')

    def test_legacy_untrusted_recovery_can_still_open_existing_trust_screen(self):
        self.run_case(r'''
          active={...active,workspace:'C:/new',trusted:false};
          handler=async()=>({workspace:'C:/new',status:'available',canRecover:true,canRecreate:false,pendingTrust:true});
          ui.selected();await settle();assert.equal($('notice').hidden,false);assert.equal(ui.awaitingTrust(),true);
          $('open').onclick();assert.equal(trust,1);assert.equal(requests.filter(r=>r.path==='/api/send').length,0);
        ''')

    def test_recovery_response_cannot_replace_new_selected_task(self):
        self.run_case(r'''
          await ui.open();$('path').value='C:/new';$('path').oninput();await submit();let resolve;
          handler=()=>new Promise(r=>resolve=r);acceptTrust();const pending=submit();
          active={id:'B',kind:'work',workspace:'C:/B',generation:2};ui.reset();
          resolve({ok:true,session:{id:'A',workspace:'C:/new',trusted:true}});await pending;
          assert.equal(applied.length,0);assert.equal(active.id,'B');assert.equal($('notice').hidden,true);
        ''')

    def test_blocked_server_state_disables_mutation_and_can_be_rechecked(self):
        self.run_case(r'''
          handler=async()=>({...missing,canRecover:false,reason:'업무 연결을 종료한 뒤 다시 시도해 주세요.'});
          await ui.open();$('path').value='C:/new';$('path').oninput();
          assert.equal($('apply').disabled,true);await submit();assert.equal(requests.filter(r=>r.body).length,0);
          assert.match($('reason').textContent,/연결/);handler=async()=>({...missing});$('refresh').onclick();await settle();
          assert.equal($('apply').disabled,false);
        ''')

    def test_unavailable_is_not_missing_and_never_opens_creation_dialog(self):
        self.run_case(r'''
          handler=async()=>({...missing,status:'unavailable',canRecover:false,canRecreate:false,reason:'접근 권한을 확인해 주세요.'});
          await ui.open({fallback:true});assert.equal($('dialog').open,false);assert.equal(original,0);
          assert.match($('text').textContent,/접근 권한/);assert.equal($('open').textContent,'다시 확인');
        ''')

    def test_normal_workspace_keeps_existing_folder_flow(self):
        self.run_case(r'''
          handler=async()=>({...missing,status:'available',canRecover:false,canRecreate:false});
          await ui.open({fallback:true});assert.equal(original,1);assert.equal($('dialog').open,false);assert.equal($('notice').hidden,true);
        ''')

    def test_late_folder_picker_cannot_change_reopened_dialog(self):
        self.run_case(r'''
          await ui.open();let resolve;picker=()=>new Promise(r=>resolve=r);$('browse').onclick();
          $('dialog').close();await ui.open();resolve({paths:['C:/stale']});await settle();assert.equal($('path').value,'');
        ''')

    def test_duplicate_submit_and_escape_do_not_interrupt_accepted_mutation(self):
        self.run_case(r'''
          await ui.open();$('path').value='C:/new';$('path').oninput();await submit();let resolve;handler=()=>new Promise(r=>resolve=r);
          acceptTrust();const pending=submit();await submit();assert.equal(requests.filter(r=>r.path==='/api/session/workspace-recover').length,1);
          assert.equal($('trust').disabled,true);
          let prevented=0;$('dialog').oncancel({preventDefault(){prevented++;}});assert.equal(prevented,1);
          $('cancel').onclick();assert.equal($('dialog').open,true);
          resolve({ok:true,session:{id:'A',workspace:'C:/new',trusted:true}});await pending;
          assert.equal(applied.length,1);
        ''')

    def test_structured_missing_failure_checks_only_current_task(self):
        self.run_case(r'''
          ui.failure({code:'workspace_missing'},'B');ui.failure({code:'unrelated'},'A');await settle();assert.equal(requests.length,0);
          ui.failure({code:'workspace_missing'},'A');await settle();assert.equal(requests.length,1);assert.equal(ui.needsRecovery(),true);
        ''')

    def test_even_empty_destination_is_reviewed_before_mutation(self):
        self.run_case(r'''
          await ui.open();$('path').value='C:/empty';$('path').oninput();
          assert.equal($('apply').textContent,'폴더 사용 상태 확인');await submit();
          assert.equal(requests.filter(r=>r.path==='/api/session/workspace-recovery-check').length,1);
          assert.equal(requests.filter(r=>r.path==='/api/session/workspace-recover').length,0);
          assert.equal($('review').hidden,false);assert.equal($('review-path').textContent,'C:/empty');
          assert.equal($('apply').textContent,'확인하고 연결');assert.equal(saved,0);assert.equal(trust,0);
        ''')

    def test_used_destination_displays_related_tasks_and_preserves_files_notice(self):
        self.run_case(r'''
          await ui.open();$('path').value='C:/used';$('path').oninput();
          inspect=async body=>({...checked(body),hasExistingFiles:true,requiresConfirmation:true,
            relatedSessions:[{id:'B',title:'<업무 B>',state:'done',relation:'same',busy:false,reason:''}]});
          await submit();assert.match($('review-summary').textContent,/기존 파일은 그대로/);
          assert.match($('review-owners').textContent,/<업무 B>/);assert.match($('review-owners').textContent,/같은 폴더/);
          assert.equal($('apply').disabled,true);assert.equal(applied.length,0);acceptTrust();assert.equal($('apply').disabled,false);
          handler=async(path,body)=>({ok:true,session:{id:'A',workspace:body.workspace,trusted:true}});
          await submit();assert.equal(applied.length,1);assert.equal(trust,0);
          const mutation=requests.find(r=>r.path==='/api/session/workspace-recover');
          assert.equal(mutation.body.confirmationToken,'checked-token');
        ''')

    def test_running_or_reserved_related_task_blocks_confirmation(self):
        self.run_case(r'''
          await ui.open();$('path').value='C:/busy';$('path').oninput();
          inspect=async body=>({...checked(body),canRecover:false,confirmationToken:undefined,
            reason:'다른 업무의 예약을 끈 뒤 다시 확인해 주세요.',relatedSessions:[{id:'B',title:'업무 B',state:'idle',relation:'parent',busy:true,reason:'예약 있음'}]});
          await submit();assert.equal($('apply').disabled,true);assert.match($('review-summary').textContent,/예약/);
          assert.match($('review-owners').textContent,/상위 폴더/);await submit();
          assert.equal(requests.filter(r=>r.path==='/api/session/workspace-recover').length,0);
          $('refresh').onclick();await settle();assert.equal($('review').hidden,true);assert.equal($('apply').disabled,false);
        ''')

    def test_path_and_action_changes_invalidate_confirmation_token(self):
        self.run_case(r'''
          await ui.open();$('path').value='C:/first';$('path').oninput();await submit();
          $('path').value='C:/second';$('path').oninput();assert.equal($('review').hidden,true);
          assert.equal($('apply').textContent,'폴더 사용 상태 확인');await submit();
          assert.equal(requests.filter(r=>r.path==='/api/session/workspace-recovery-check').length,2);
          assert.equal(requests.filter(r=>r.path==='/api/session/workspace-recover').length,0);
          $('connect').checked=false;$('recreate').checked=true;$('recreate').onchange();await submit();
          assert.equal(requests.filter(r=>r.path==='/api/session/workspace-recovery-check').length,3);
          assert.equal($('apply').textContent,'확인하고 빈 폴더 만들기');
        ''')

    def test_editing_destination_ignores_inflight_check_and_does_not_poll(self):
        self.run_case(r'''
          await ui.open();$('path').value='C:/old-target';$('path').oninput();
          let resolve,seenSignal;inspect=(body,signal)=>{seenSignal=signal;return new Promise(r=>resolve=()=>r(checked(body)));};
          const pending=submit();$('path').value='C:/new-target';$('path').oninput();
          assert.equal(seenSignal.aborted,true);resolve();await pending;
          assert.equal($('review').hidden,true);assert.equal($('apply').textContent,'폴더 사용 상태 확인');
          assert.equal(requests.filter(r=>r.path==='/api/session/workspace-recovery-check').length,1);
          assert.equal(requests.filter(r=>r.path==='/api/session/workspace-recover').length,0);
        ''')

    def test_late_destination_review_cannot_follow_a_different_task(self):
        self.run_case(r'''
          await ui.open();$('path').value='C:/new';$('path').oninput();let resolve;
          inspect=body=>new Promise(r=>resolve=()=>r(checked(body)));const pending=submit();
          active={id:'B',kind:'work',workspace:'C:/B',generation:2};ui.reset();resolve();await pending;
          assert.equal($('dialog').open,false);assert.equal($('notice').hidden,true);assert.equal(applied.length,0);
        ''')

    def test_invalid_review_and_expired_confirmation_require_check_again(self):
        self.run_case(r'''
          await ui.open();$('path').value='C:/new';$('path').oninput();
          inspect=async body=>({...checked(body),confirmationToken:null});await submit();
          assert.equal($('review').hidden,true);assert.match($('message').textContent,/다시 확인/);
          inspect=async body=>checked(body);await submit();handler=async()=>{throw Error('폴더가 바뀌었습니다. 다시 확인해 주세요.');};
          acceptTrust();await submit();assert.equal($('review').hidden,true);assert.equal($('apply').textContent,'폴더 사용 상태 확인');
          assert.equal($('trust').checked,false);
          assert.equal(applied.length,0);assert.match($('message').textContent,/폴더가 바뀌/);
        ''')

    def test_invalid_or_failed_status_does_not_authorize_recovery(self):
        self.run_case(r'''
          handler=async()=>({workspace:'C:/other',status:'missing',canRecover:true,canRecreate:true});
          await ui.open();assert.equal($('dialog').open,false);assert.equal(ui.needsRecovery(),false);
          handler=async()=>{throw Error('connection gone');};await ui.open();assert.equal($('dialog').open,false);assert.equal(requests.filter(r=>r.body).length,0);
        ''')

    def test_original_trust_form_does_not_send_a_recovered_folder_draft(self):
        harness = runpy.run_path(str(ROOT/'tests/test_workspace_frontend_state.py'))['HARNESS']
        script = r'''(async()=>{
          active={id:'A',kind:'work',title:'A',workspace:'C:/new',state:'idle',trusted:false,messages:[{role:'assistant',text:'old'}]};sessions=[active];
          $('prompt').value='이전 폴더에서 작성하던 요청';attachments=['C:/old/input.csv'];
          globalThis.WorkspaceRecovery={needsRecovery:()=>false,awaitingTrust:()=>true,selected(){}};
          chooseFolder(true);assert.equal($('folder-form').dataset.afterTrust,'recovery');$('trust').checked=true;$('trust').onchange();
          let sent=0,calls=[];submit=async()=>sent++;api=async(path,body)=>{calls.push({path,body});return {};};
          const button=$('confirm-folder');button.value='ok';await $('folder-form').onsubmit({submitter:button,preventDefault(){}});
          assert.equal(sent,0);assert.equal(calls.length,1);assert.equal(calls[0].path,'/api/trust');
          assert.equal(active.trusted,true);assert.equal($('prompt').value,'이전 폴더에서 작성하던 요청');
          assert.deepEqual(attachments,['C:/old/input.csv']);assert.equal(active.messages.length,1);
        })()'''
        result = subprocess.run([NODE, '-', str(ROOT/'local_app/web/app.js'), script],
                                input=harness, text=True, encoding='utf-8', capture_output=True, timeout=10)
        self.assertEqual(0, result.returncode, result.stderr or result.stdout)

    def test_history_recovery_marker_reaches_shipped_message_text_and_file_renderers(self):
        harness = runpy.run_path(str(ROOT/'tests/test_workspace_frontend_state.py'))['HARNESS']
        script = r'''(()=>{
          active={id:'A',kind:'work',workspace:'C:/new',messages:[]};
          const calls=[];
          globalThis.WorkspaceRichContent={
            render:(node,text,options)=>{calls.push({kind:'text',text,options});return true;},
            files:(node,paths,options)=>calls.push({kind:'files',paths,options})
          };
          for(const properties of [{},{backgroundReply:true},{source:'claude'}]){
            mountMessage({role:'assistant',text:'[이전 결과](report.md)',files:['chart.png'],workspaceDetached:true,...properties});
            const pair=calls.splice(0);assert.equal(pair.length,2);
            assert.ok(pair.every(row=>row.options.workspaceDetached===true));
            assert.ok(pair.every(row=>row.options.workspace==='C:/new'));
          }
          // A same-path recreate must use the persisted marker, not path inequality.
          active.workspace='C:/old';mountMessage({role:'assistant',text:'old',workspaceDetached:true});
          assert.equal(calls.pop().options.workspaceDetached,true);
          mountMessage({role:'assistant',text:'new',files:['new.csv']});
          assert.equal(calls.length,2);assert.ok(calls.every(row=>row.options.workspaceDetached===false));calls.length=0;
          const article=mountMessage({role:'assistant',text:'draft'});calls.length=0;
          streaming.set('history:0',article);
          mountMessage({role:'assistant',messageId:'history',text:'[old](report.md)',workspaceDetached:true});
          assert.equal(calls.length,1);assert.equal(calls[0].options.workspaceDetached,true);
        })()'''
        result = subprocess.run([NODE, '-', str(ROOT/'local_app/web/app.js'), script],
                                input=harness, text=True, encoding='utf-8', capture_output=True, timeout=10)
        self.assertEqual(0, result.returncode, result.stderr or result.stdout)


if __name__ == '__main__':
    unittest.main()
