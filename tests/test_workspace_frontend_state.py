"""Execute the shipped UI state machine with deterministic, delayed HTTP replies.

No browser, network, installed Claude configuration, or model calls are needed.
The small DOM double exercises interaction state, not visual layout.
"""
from pathlib import Path
import shutil
import subprocess
import unittest


ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")
HARNESS = r"""
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
class Element {
  constructor(tag='div') {
    this.tagName=tag.toUpperCase(); this.children=[]; this.dataset={};
    this.value=''; this.textContent=''; this.hidden=false; this.disabled=false;
    this.readOnly=false; this.checked=false; this.attributes={}; this.parent=null;this.isConnected=true;
    this.scrollHeight=100; this.scrollTop=0; this.clientHeight=100;
    const classes=new Set();
    this.classList={add:(...names)=>names.forEach(n=>classes.add(n)),
      remove:(...names)=>names.forEach(n=>classes.delete(n)),contains:n=>classes.has(n),
      toggle:(name,force)=>{const add=force===undefined?!classes.has(name):force;add?classes.add(name):classes.delete(name);return add;}};
    Object.defineProperty(this,'className',{set:value=>{classes.clear();String(value).split(/\s+/).forEach(n=>classes.add(n));},get:()=>[...classes].join(' ')});
  }
  append(...nodes){for(const n of nodes){if(n&&typeof n==='object'){if(n.parent)n.parent.children=n.parent.children.filter(c=>c!==n);n.parent=this;n.isConnected=true;}this.children.push(n);}}
  prepend(...nodes){for(const n of [...nodes].reverse()){if(n&&typeof n==='object'){if(n.parent)n.parent.children=n.parent.children.filter(c=>c!==n);n.parent=this;n.isConnected=true;}this.children.unshift(n);}}
  insertBefore(node,next){node.remove();const index=this.children.indexOf(next);if(index<0)throw Error('missing sibling');node.parent=this;node.isConnected=true;this.children.splice(index,0,node);}
  replaceChildren(...nodes){for(const n of this.children)if(n&&typeof n==='object')n.parent=null;this.children=[];this.append(...nodes);}
  remove(){if(this.parent){this.parent.children=this.parent.children.filter(n=>n!==this);this.parent=null;this.isConnected=false;}}
  setAttribute(name,value){this.attributes[name]=String(value);}
  getAttribute(name){return this.attributes[name]??null;}
  addEventListener(name,fn){this.listeners??={};(this.listeners[name]??=[]).push(fn);}
  querySelector(selector){const matches=n=>selector.startsWith('.')?n.classList?.contains(selector.slice(1)):n.tagName===selector.toUpperCase();for(const child of this.children){if(matches(child))return child;const nested=child.querySelector?.(selector);if(nested)return nested;}return null;}
  focus(){context.document.activeElement=this;} showModal(){this.open=true;} close(value=''){this.returnValue=value;this.open=false;this.onclose?.();}
  closest(selector){for(let n=this;n;n=n.parent)if(n.tagName===selector.toUpperCase())return n;return null;}
  scrollIntoView(){this.scrolledIntoView=true;}
  get firstChild(){return this.children[0];}
}
const nodes=new Map();
const get=id=>{if(!nodes.has(id))nodes.set(id,new Element());return nodes.get(id);};
const context={assert,console,URLSearchParams,AbortController,Date,Map,Set,
  location:{hash:''},history:{replaceState(){}},
  sessionStorage:{getItem(){return 'test';},setItem(){}},
  document:{body:new Element('body'),activeElement:null,getElementById:get,createElement:tag=>new Element(tag),createTextNode:text=>({textContent:text}),
    createElementNS:(_namespace,tag)=>new Element(tag),
    querySelector:selector=>get(selector),querySelectorAll:()=>[],addEventListener(){}},
  setInterval(){},setTimeout(){return 1;},clearTimeout(){},requestAnimationFrame:fn=>fn(),
  fetch:async()=>({ok:true,json:async()=>({sessions:[],demo:false})}),
  confirm:()=>false};
vm.createContext(context);
vm.runInContext(fs.readFileSync(process.argv[2],'utf8'),context,{filename:'app.js'});
const scenario=process.argv[3];
setImmediate(async()=>{
  try {await vm.runInContext(scenario,context,{filename:'scenario.js'});}
  catch(error){console.error(error.stack||error);process.exitCode=1;}
});
"""


@unittest.skipUnless(NODE, "Node.js is required for the shipped UI state regression checks")
class WorkspaceFrontendStateTests(unittest.TestCase):
    def run_case(self, javascript):
        result = subprocess.run(
            [NODE, "-", str(ROOT / "local_app/web/app.js"), javascript],
            input=HARNESS, text=True, encoding="utf-8", capture_output=True, timeout=10,
        )
        self.assertEqual(result.returncode, 0, result.stderr or result.stdout)

    def test_materials_folder_opens_the_selected_workspace_without_changing_the_draft(self):
        self.run_case(r"""(async()=>{
          const calls=[],messages=[];
          api=async(path,body)=>{calls.push({path,body});};
          toast=text=>messages.push(text);
          const open=$('open-workspace-folder');
          active=null;taskHeader();assert.equal(open.hidden,true);
          await open.onclick();assert.equal(calls.length,0);

          active={id:'A',workspace:'C:/업무 자료',kind:'work',messages:[]};
          $('prompt').value='작성 중인 요청';taskHeader();
          assert.equal(open.hidden,false);assert.equal(open.disabled,false);
          await open.onclick();
          assert.deepEqual(calls,[{path:'/api/open-workspace-folder',body:{id:'A'}}]);
          assert.equal($('folder-dialog').open,undefined);assert.equal($('prompt').value,'작성 중인 요청');
          setPendingSelection({id:'B'});await open.onclick();setPendingSelection(null);
          boot.demo=true;taskHeader();assert.equal(open.disabled,true);await open.onclick();
          boot.demo=false;active.kind='chat';taskHeader();assert.equal(open.hidden,true);await open.onclick();
          assert.equal(calls.length,1);

          active.kind='work';taskHeader();
          let fail;api=()=>new Promise((resolve,reject)=>{fail=reject;});
          const pending=open.onclick();selectionGeneration++;active={...active,id:'B'};
          fail(Error('이전 업무 오류'));await pending;assert.deepEqual(messages,[]);
          api=async()=>{throw Error('업무 폴더를 찾을 수 없습니다.');};
          await open.onclick();assert.deepEqual(messages,['업무 폴더를 찾을 수 없습니다.']);
        })()""")

    def test_managed_location_button_selects_parent_without_resetting_draft(self):
        self.run_case(r"""(async()=>{
          boot={defaultWorkspace:'C:/Desktop',managedWorkspaceRoot:'C:/Desktop/Company Workspace'};
          $('prompt').value='작성 중 요청';chooseFolder();$('task-name').value='보고서';$('trust').checked=true;$('trust').onchange();
          let call;api=async(path,data)=>{call={path,data};return {status:'success',paths:['D:/업무 자료']};};
          await $('choose-managed').onclick();
          assert.equal(call.path,'/api/pick');assert.equal(call.data.initialDirectory,'C:/Desktop');
          assert.equal(managedRootChoice,'D:/업무 자료');assert.equal($('new-workspace-location').textContent,'D:/업무 자료');
          assert.equal($('task-name').value,'보고서');assert.equal($('prompt').value,'작성 중 요청');
          assert.equal($('trust').checked,false);
        })()""")

    def test_cancelled_and_stale_folder_choice_cannot_change_new_dialog(self):
        self.run_case(r"""(async()=>{
          boot={defaultWorkspace:'C:/Desktop',managedWorkspaceRoot:'C:/Desktop/Company Workspace'};
          chooseFolder();managedRootChoice='D:/keep';api=async()=>({status:'cancel',paths:[]});
          await $('choose-managed').onclick();assert.equal(managedRootChoice,'D:/keep');
          let reply;api=()=>new Promise(resolve=>reply=resolve);
          const pending=$('choose-managed').onclick();chooseFolder();
          reply({status:'success',paths:['D:/stale']});await pending;
          assert.equal(managedRootChoice,null);assert.equal($('new-workspace-location').textContent,boot.managedWorkspaceRoot);
        })()""")

    def test_managed_creation_requires_resolved_or_selected_location(self):
        self.run_case(r"""(async()=>{
          boot={managedWorkspaceRoot:null,workspaceLocationError:'위치 확인 필요'};chooseFolder();$('trust').checked=true;$('trust').onchange();
          let calls=0;api=async()=>{calls++;};let message;toast=text=>message=text;
          const button=$('confirm-folder');button.value='ok';
          await $('folder-form').onsubmit({submitter:button,preventDefault(){}});
          assert.equal(calls,0);assert.match(message,/저장할 위치/);assert.equal(button.disabled,false);
        })()""")

    def test_switch_aborts_previous_read_and_cannot_submit_from_the_old_task(self):
        self.run_case(r"""(async()=>{
          active={id:'A',title:'A',state:'idle',trusted:true,workspace:'C:/A',messages:[]};
          sessions=['A','B','C'].map(id=>({...active,id,title:id}));$('prompt').value='보존할 초안';
          const reads=[];api=(path,body,signal)=>new Promise((resolve,reject)=>reads.push({path,body,signal,resolve,reject}));
          const b=selectSession('B'),c=selectSession('C');assert.equal(reads[0].signal.aborted,true);
          assert.match($('selection-status').textContent,/C/);assert.equal($('task-view').inert,true);
          await submit();assert.equal(reads.length,2);assert.equal(drafts.get('A').text,'보존할 초안');
          reads[0].reject(Error('늦은 오류'));assert.equal(await b,false);
          assert.equal($('selection-status').hidden,false);assert.match($('selection-status').textContent,/C/);
          poll=()=>{};reads[1].reject(Error('읽기 실패'));await assert.rejects(c,/읽기 실패/);
          assert.equal(active.id,'A');assert.equal($('selection-status').hidden,true);assert.equal($('task-view').inert,false);
          const home=selectSession('B');showHome();assert.equal(reads[2].signal.aborted,true);
          reads[2].resolve({...active,id:'B'});assert.equal(await home,false);assert.equal(active,null);
        })()""")

    def test_opening_a_saved_conversation_checks_total_size_once_within_limits(self):
        self.run_case(r"""(async()=>{
          const row={id:'B',title:'B',state:'done',kind:'work',trusted:true,workspace:'C:/B',requests:[]};
          sessions=[row];const messages=Array.from({length:150},(_,i)=>({role:'assistant',text:'답변 '+i,requestId:'queued-'+i}));
          api=async()=>({...row,messages});poll=refreshInspector=()=>{};
          const bound=boundConversation;let scans=0;
          boundConversation=(...args)=>{scans++;return bound(...args);};
          assert.equal(await selectSession(row.id),true);
          assert.equal(scans,1);assert.equal($('conversation').children.length,150);
          assert.equal(active.messages.length,150);assert.equal(renderedQueuedRequests.size,150);
          const large=Array.from({length:151},(_,i)=>({role:'assistant',text:i+':'+ 'x'.repeat(i>143?100000:10)}));
          api=async()=>({...row,messages:large});await selectSession(row.id);
          const shown=$('conversation').children.filter(node=>node.classList.contains('message'));
          assert.ok(shown.length<=150);assert.ok(shown.reduce((sum,node)=>sum+Number(node.dataset.messageSize),0)<=500000);
          assert.ok($('conversation').querySelector('.conversation-limit'));
          assert.ok(active.messages.at(-1).text.startsWith('150:'));assert.ok(active.messages.at(-1).uiTruncated);
        })()""")

    def test_create_busy_feedback_and_cancellation_do_not_open_an_old_form(self):
        self.run_case(r"""(async()=>{
          boot={managedWorkspaceRoot:'C:/managed'};chooseFolder();$('trust').checked=true;$('trust').onchange();
          const button=$('confirm-folder');button.value='ok';const event={submitter:button,preventDefault(){}};
          const reads=[];api=(path,body)=>new Promise(resolve=>reads.push({path,body,resolve}));
          const first=$('folder-form').onsubmit(event);await $('folder-form').onsubmit(event);
          assert.equal(reads.length,1);assert.equal(button.attributes['aria-busy'],'true');
          assert.match($('confirm-folder-label').textContent,/생성 중/);
          $('folder-dialog').close();chooseFolder();reads[0].resolve({id:'old',title:'Old',workspace:'C:/old'});
          await first;assert.equal(reads.length,1);assert.equal(active,null);assert.equal(sessions[0].id,'old');
          assert.equal($('folder-dialog').open,true);assert.equal($('confirm-folder-label').textContent,'업무 시작');
        })()""")

    def test_delayed_pin_response_never_changes_selected_workspace(self):
        self.run_case(r"""(async()=>{
          active={id:'A',title:'A',state:'running',pinned:false};
          sessions=[{...active},{id:'B',title:'B',state:'idle'}];
          let resolveReply; api=()=>new Promise(resolve=>resolveReply=resolve);
          const pending=updateSession('A',{pinned:true});
          active={id:'B',title:'B',state:'idle',messages:[{text:'B conversation'}]};
          resolveReply({session:{id:'A',title:'A pinned',pinned:true,updated:10,state:'running'}});
          await pending;
          assert.equal(active.id,'B');assert.equal(active.messages[0].text,'B conversation');
          assert.equal(sessions.find(row=>row.id==='A').pinned,true);
        })()""")

    def test_delayed_metadata_reply_preserves_newer_completed_state_and_text(self):
        self.run_case(r"""(async()=>{
          active={id:'A',title:'A',state:'running',messages:[]};sessions=[{...active}];
          let resolveReply;api=()=>new Promise(resolve=>resolveReply=resolve);
          const pending=updateSession('A',{title:'renamed'});
          active.state='done';active.messages.push({text:'completed reply'});sessions[0].state='done';
          resolveReply({session:{id:'A',title:'renamed',pinned:false,updated:10,state:'running',messages:[]}});
          await pending;
          assert.equal(active.state,'done');assert.equal(active.title,'renamed');
          assert.equal(active.messages[0].text,'completed reply');assert.equal(sessions[0].state,'done');
        })()""")

    def test_submit_locks_composer_and_preserves_stream_until_acknowledgement(self):
        self.run_case(r"""(async()=>{
          active={id:'A',title:'A',state:'idle',trusted:true};sessions=[{...active}];
          $('prompt').value='request';attachments=['input.csv'];drafts.set('A',{text:'request'});
          let resolveReply;api=()=>new Promise(resolve=>resolveReply=resolve);
          refreshSessionMeta=async()=>{};
          const pending=submit();
          assert.equal($('prompt').readOnly,true);assert.equal($('attach').disabled,true);
          assert.equal($('send').disabled,true);
          renderDelta({messageId:'answer',index:2,text:'already streamed prefix'});
          const bubble=streaming.get('answer:2');
          resolveReply({ok:true});await pending;
          assert.equal(streaming.get('answer:2'),bubble);
          assert.equal(bubble.querySelector('.message-body').textContent,'already streamed prefix');
          assert.equal($('prompt').value,'');assert.equal(attachments.length,0);
          assert.equal($('prompt').readOnly,false);assert.equal($('attach').disabled,false);
          assert.equal($('conversation').children.filter(n=>n.classList.contains('user')).length,1);
        })()""")

    def test_failed_submit_preserves_input_and_attachments_without_retry(self):
        self.run_case(r"""(async()=>{
          active={id:'A',state:'idle',trusted:true};sessions=[{...active}];
          $('prompt').value='keep this draft';attachments=['keep.csv'];let calls=0;
          api=async()=>{calls++;throw new Error('connection failed');};
          await submit();
          assert.equal(calls,1);assert.equal($('prompt').value,'keep this draft');
          assert.equal(attachments[0],'keep.csv');assert.equal($('prompt').readOnly,false);
          assert.equal($('conversation').children.filter(n=>n.classList.contains('user')).length,0);
        })()""")

    def test_input_history_and_stash_hook_are_updated_only_after_send_acknowledgement(self):
        self.run_case(r"""(async()=>{
          active={id:'A',state:'idle',trusted:true,messages:[{role:'user',text:'earlier'}]};sessions=[{...active}];
          $('prompt').value='  current request  ';attachments=['source.csv'];
          const hooks=[];globalThis.WorkspaceShortcuts={afterSend(id){
            hooks.push(id);assert.equal(active.messages.at(-1).text,'current request');
            assert.equal($('prompt').value,'');assert.equal(attachments.length,0);
          }};
          refreshSessionMeta=async()=>{};let acknowledge;
          api=()=>new Promise(resolve=>acknowledge=resolve);
          const pending=submit();assert.equal(active.messages.length,1);assert.equal(hooks.length,0);
          acknowledge({ok:true});await pending;
          assert.equal(active.messages.length,2);assert.equal(active.messages[1].role,'user');
          assert.deepEqual(active.messages[1].files,['source.csv']);assert.deepEqual(hooks,['A']);
          attachments.push('later.csv');assert.deepEqual(active.messages[1].files,['source.csv']);
        })()""")

    def test_failed_send_does_not_create_input_history_or_restore_a_stash(self):
        self.run_case(r"""(async()=>{
          active={id:'A',state:'idle',trusted:true,messages:[{role:'user',text:'already sent'}]};sessions=[{...active}];
          $('prompt').value='not sent';attachments=['keep.csv'];let restored=0;
          globalThis.WorkspaceShortcuts={afterSend(){restored++;}};
          api=async()=>{throw Error('send rejected');};await submit();
          assert.deepEqual(active.messages,[{role:'user',text:'already sent'}]);assert.equal(restored,0);
          assert.equal($('prompt').value,'not sent');assert.deepEqual(attachments,['keep.csv']);
        })()""")

    def test_send_ack_updates_its_original_task_history_and_stash_owner_after_switch(self):
        self.run_case(r"""(async()=>{
          const original={id:'A',state:'idle',trusted:true,messages:[]};active=original;sessions=[{...active}];
          $('prompt').value='A request';attachments=['A.csv'];const restored=[];
          globalThis.WorkspaceShortcuts={afterSend(id){restored.push(id);}};
          let acknowledge;api=()=>new Promise(resolve=>acknowledge=resolve);const pending=submit();
          active={id:'B',state:'idle',trusted:true,messages:[{role:'user',text:'B earlier'}]};selectionGeneration++;
          $('prompt').value='B draft';attachments=['B.csv'];acknowledge({ok:true});await pending;
          assert.deepEqual(original.messages,[{role:'user',text:'A request',files:['A.csv']}]);
          assert.deepEqual(active.messages,[{role:'user',text:'B earlier'}]);assert.deepEqual(restored,['A']);
          assert.equal($('prompt').value,'B draft');assert.deepEqual(attachments,['B.csv']);
        })()""")

    def test_recovery_refuses_stashes_when_the_restoring_module_is_unavailable(self):
        self.run_case(r"""(async()=>{
          active=null;sessions=[];$('prompt').value='new draft';attachments=['new.csv'];
          const snapshot={sessionId:null,drafts:[{id:'home',text:'old draft',attachments:['old.csv']}],
            stashes:[{id:'home',text:'stashed request',attachments:['stash.csv'],selectionStart:2,selectionEnd:4}]};
          for(const module of [undefined,{}]){
            globalThis.WorkspaceShortcuts=module;
            await assert.rejects(restoreScreenRecovery(snapshot),/임시 보관.*복원/);
            assert.equal($('prompt').value,'new draft');assert.deepEqual(attachments,['new.csv']);
            assert.equal(drafts.size,0);
          }
          globalThis.WorkspaceShortcuts={restoreStashes(rows){assert.deepEqual(rows,snapshot.stashes);return ['home'];}};
          const outcome=await restoreScreenRecovery(snapshot);
          assert.ok(outcome.conflicts.includes('home'));assert.equal($('prompt').value,'new draft');
        })()""")

    def test_delayed_submit_ack_does_not_clear_other_workspaces_draft(self):
        self.run_case(r"""(async()=>{
          active={id:'A',state:'idle',trusted:true};sessions=[{...active}];
          $('prompt').value='A request';attachments=['A.csv'];
          let resolveReply;api=()=>new Promise(resolve=>resolveReply=resolve);
          const pending=submit();
          active={id:'B',state:'idle',trusted:true};$('prompt').value='B draft';attachments=['B.csv'];
          resolveReply({ok:true});await pending;
          assert.equal(active.id,'B');assert.equal($('prompt').value,'B draft');assert.equal(attachments[0],'B.csv');
        })()""")

    def test_stopped_event_removes_expired_approvals_and_keeps_partial_text(self):
        self.run_case(r"""(()=>{
          active={id:'A',state:'approval'};sessions=[{...active}];
          $('requests').append(el('section','stale permission'));
          renderDelta({messageId:'answer',index:2,text:'received partial answer'});
          const bubble=streaming.get('answer:2');
          handleEvent({type:'status',data:{state:'stopped',label:'stopped'}});
          assert.equal(active.state,'stopped');assert.equal($('requests').children.length,0);
          assert.equal(streaming.size,0);assert.equal(bubble.classList.contains('streaming'),false);
          assert.equal(bubble.querySelector('.message-body').textContent,'received partial answer');
          assert.equal(bubble.querySelector('.message-interrupted').textContent,'중지 전까지 받은 내용');
        })()""")

    def test_delayed_model_reply_only_updates_model_not_current_running_state(self):
        self.run_case(r"""(async()=>{
          active={id:'A',state:'done',modelOverride:null,connection:{model:'original',capabilities:{setModel:true}}};
          let resolveReply;api=()=>new Promise(resolve=>resolveReply=resolve);
          const pending=setModel('chosen');active.state='running';active.messages=[{text:'new turn'}];
          resolveReply({modelOverride:'chosen',session:{id:'A',state:'done',messages:[],connection:{model:'chosen'}}});
          await pending;
          assert.equal(active.state,'running');assert.equal(active.messages[0].text,'new turn');
          assert.equal(active.modelOverride,'chosen');assert.equal(active.connection.model,'chosen');
          assert.equal($('model-apply').disabled,true);
        })()""")


if __name__ == "__main__":
    unittest.main()
