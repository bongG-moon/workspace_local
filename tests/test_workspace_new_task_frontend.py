"""Folder trust follows the confirmed location; creating a task preserves its caller."""
import unittest
from tests import test_workspace_frontend_state as frontend


@unittest.skipUnless(frontend.NODE, "Node.js is required")
class NewTaskFrontendTests(unittest.TestCase):
    def run_case(self, script):
        setup = r"""
          boot={defaultWorkspace:'C:/default',managedWorkspaceRoot:'C:/managed'};
          const approve=()=>{$('trust').checked=true;$('trust').onchange();};
          const confirm=()=>$('folder-form').onsubmit({submitter:Object.assign($('confirm-folder'),{value:'ok'}),preventDefault(){}});
          const existing=()=>{
            active={id:'A',title:'Original work',kind:'work',state:'running',trusted:true,workspace:'C:/original',messages:[],requests:[]};
            sessions=[active];$('prompt').value='ORIGINAL DRAFT';attachments=['C:/original/input.csv'];
            $('conversation').hidden=false;$('welcome').hidden=true;$('conversation').append(el('article','Original reply'));
            $('work-area').scrollTop=347;
            return active;
          };
        """
        frontend.WorkspaceFrontendStateTests.run_case(self, setup + script)

    def test_location_and_mode_changes_clear_trust_but_title_changes_keep_it(self):
        self.run_case(r"""
          chooseFolder();approve();$('task-name').value='New title';$('task-name').oninput?.({});
          assert.equal($('trust').checked,true);
          $('folder-mode-new').checked=false;$('folder-mode-existing').checked=true;$('folder-mode-existing').onchange();
          assert.equal($('trust').checked,false);
          $('folder-input').value='D:/reviewed';$('folder-input').oninput();approve();
          $('folder-input').value='D:/changed';$('folder-input').oninput();assert.equal($('trust').checked,false);
          approve();$('folder-mode-new').checked=true;$('folder-mode-existing').checked=false;$('folder-mode-new').onchange();
          assert.equal($('trust').checked,false);
        """)

    def test_submit_rechecks_location_even_when_no_input_event_was_delivered(self):
        self.run_case(r"""(async()=>{
          chooseFolder();$('folder-mode-new').checked=false;$('folder-mode-existing').checked=true;$('folder-mode-existing').onchange();
          $('folder-input').value='C:/reviewed';$('folder-input').oninput();approve();
          $('folder-input').value='D:/changed-without-event';
          const calls=[],notices=[];api=async(path,body)=>{calls.push({path,body});$('folder-dialog').close();return {id:'new'};};toast=text=>notices.push(text);
          await confirm();assert.equal(calls.length,0);assert.equal($('trust').checked,false);assert.match(notices[0],/위치가 바뀌었/);
          assert.equal(document.activeElement,$('trust'));approve();$('task-name').value='Only title changed';
          await confirm();assert.equal(calls.length,1);assert.equal(calls[0].body.workspace,'D:/changed-without-event');
          assert.equal(calls[0].body.trusted,true);assert.equal(calls[0].body.title,'Only title changed');
        })()""")

    def test_changed_default_managed_root_is_rechecked_at_submission(self):
        self.run_case(r"""(async()=>{
          chooseFolder();approve();boot.managedWorkspaceRoot='D:/new-default';
          let calls=0;api=async()=>{calls++;};await confirm();
          assert.equal(calls,0);assert.equal($('trust').checked,false);
        })()""")

    def test_cancel_and_escape_close_preserve_the_original_work_and_reading_position(self):
        self.run_case(r"""
          const owner=existing(),message=$('conversation').firstChild,requests=$('requests');requests.append(el('section','Approval'));
          const generation=selectionGeneration;let calls=0,aborts=0;api=async()=>{calls++;};pollController={abort(){aborts++;}};
          for(const closeBy of ['cancel','escape']){
            $('new-chat').onclick();assert.equal($('folder-input').value,'C:/default');
            $('folder-mode-new').checked=false;$('folder-mode-existing').checked=true;$('folder-mode-existing').onchange();
            // Both the cancel form button and native Escape close this dialog.
            $('folder-dialog').close(closeBy==='cancel'?'cancel':'');
            assert.equal(active,owner);assert.equal(active.state,'running');assert.equal(selectionGeneration,generation);
            assert.equal($('conversation').firstChild,message);assert.equal($('conversation').hidden,false);
            assert.equal($('work-area').scrollTop,347);assert.equal($('prompt').value,'ORIGINAL DRAFT');
            assert.equal(attachments[0],'C:/original/input.csv');assert.equal(requests.children.length,1);
          }
          assert.equal(calls,0);assert.equal(aborts,0);
        """)

    def test_create_failure_preserves_background_draft_and_allows_a_retry(self):
        self.run_case(r"""(async()=>{
          const owner=existing(),message=$('conversation').firstChild;let calls=0;
          api=async()=>{calls++;throw Error('CREATE FAILED');};$('new-chat').onclick();approve();await confirm();
          assert.equal(calls,1);assert.equal(active,owner);assert.equal($('conversation').firstChild,message);
          assert.equal($('prompt').value,'ORIGINAL DRAFT');assert.equal(attachments[0],'C:/original/input.csv');
          assert.equal($('work-area').scrollTop,347);assert.equal($('folder-dialog').open,true);
          assert.equal($('confirm-folder').disabled,false);assert.equal($('trust').checked,true);
          assert.equal($('toast').textContent,'CREATE FAILED');await confirm();assert.equal(calls,2);
        })()""")

    def test_new_task_success_is_blank_and_saves_the_original_work_draft(self):
        self.run_case(r"""(async()=>{
          const owner=existing(),calls=[];const created={id:'NEW',kind:'work',title:'New',workspace:'C:/managed/new',trusted:true,state:'idle',messages:[],requests:[]};
          api=async(path,body)=>{calls.push({path,body});if(path==='/api/create'||path==='/api/session?id=NEW')return {...created};throw Error('Unexpected '+path);};
          poll=()=>{};refreshInspector=()=>{};$('new-chat').onclick();approve();await confirm();
          assert.equal(active.id,'NEW');assert.equal($('prompt').value,'');assert.deepEqual(attachments,[]);
          assert.equal(drafts.get('A').text,'ORIGINAL DRAFT');assert.equal(drafts.get('A').attachments[0],'C:/original/input.csv');
          assert.equal(owner.state,'running');assert.equal($('folder-dialog').open,false);
          assert.deepEqual(calls.map(call=>call.path),['/api/create','/api/session?id=NEW']);
        })()""")

    def test_home_prompt_creation_keeps_its_draft_for_the_existing_send_flow(self):
        self.run_case(r"""(async()=>{
          active=null;$('prompt').value='HOME REQUEST';attachments=['C:/home.csv'];
          const created={id:'NEW',kind:'work',title:'New',workspace:'C:/managed/new',trusted:true,state:'idle',messages:[],requests:[]},calls=[],sent=[];
          api=async(path,body)=>{calls.push({path,body});return {...created};};poll=()=>{};refreshInspector=()=>{};
          submit=async()=>{sent.push({id:active.id,text:$('prompt').value,files:[...attachments]});};
          chooseFolder();approve();await confirm();
          assert.deepEqual(sent,[{id:'NEW',text:'HOME REQUEST',files:['C:/home.csv']}]);
          assert.equal(active.id,'NEW');assert.equal($('folder-dialog').open,false);
          assert.deepEqual(calls.map(call=>call.path),['/api/create','/api/session?id=NEW']);
        })()""")

    def test_home_new_button_cancel_keeps_home_draft_and_success_starts_blank(self):
        self.run_case(r"""(async()=>{
          active=null;$('prompt').value='HOME DRAFT';attachments=['C:/home.csv'];$('work-area').scrollTop=83;
          $('new-chat').onclick();$('folder-dialog').close();assert.equal($('prompt').value,'HOME DRAFT');
          assert.equal(attachments[0],'C:/home.csv');assert.equal($('work-area').scrollTop,83);
          const created={id:'NEW',kind:'work',title:'New',workspace:'C:/managed/new',trusted:true,state:'idle',messages:[],requests:[]};
          let sent=0;submit=async()=>{sent++;};api=async()=>({...created});poll=()=>{};refreshInspector=()=>{};
          $('new-chat').onclick();approve();await confirm();assert.equal(active.id,'NEW');
          assert.equal($('prompt').value,'');assert.deepEqual(attachments,[]);assert.equal(sent,0);
        })()""")

    def test_cancel_during_creation_keeps_original_work_when_the_reply_arrives(self):
        self.run_case(r"""(async()=>{
          const owner=existing(),calls=[];let reply;api=(path,body)=>{calls.push({path,body});return new Promise(resolve=>reply=resolve);};
          $('new-chat').onclick();approve();const pending=confirm();$('folder-dialog').close();
          reply({id:'NEW',title:'Created',workspace:'C:/managed/new'});await pending;
          assert.equal(active,owner);assert.equal($('prompt').value,'ORIGINAL DRAFT');assert.equal($('work-area').scrollTop,347);
          assert.equal(attachments[0],'C:/original/input.csv');assert.equal(calls.length,1);
          assert.equal(sessions[0].id,'NEW');assert.equal(drafts.get('NEW').text,'');
        })()""")

    def test_foreign_task_cannot_submit_an_old_folder_confirmation(self):
        self.run_case(r"""(async()=>{
          existing();chooseFolder(true);approve();active={...active,id:'B',workspace:'D:/other'};selectionGeneration++;
          let calls=0;api=async()=>{calls++;};await confirm();assert.equal(calls,0);assert.equal(active.id,'B');
        })()""")

    def test_created_task_load_failure_preserves_original_and_explains_existing_task(self):
        self.run_case(r"""(async()=>{
          const owner=existing(),message=$('conversation').firstChild,calls=[];
          api=async(path,body)=>{calls.push({path,body});if(path==='/api/create')return {id:'NEW',title:'Created',workspace:'C:/managed/new'};throw Error('READ FAILED');};
          poll=()=>{};refreshInspector=()=>{};$('new-chat').onclick();approve();await confirm();
          assert.equal(active,owner);assert.equal($('conversation').firstChild,message);assert.equal($('work-area').scrollTop,347);
          assert.equal($('prompt').value,'ORIGINAL DRAFT');assert.equal(attachments[0],'C:/original/input.csv');
          assert.equal($('folder-dialog').open,false);assert.equal(sessions[0].id,'NEW');
          assert.match($('toast').textContent,/업무는 만들어졌지만 열지 못했/);assert.match($('toast').textContent,/READ FAILED/);
          await confirm();assert.equal(calls.length,2);
        })()""")

    def test_new_task_cancels_slow_navigation_and_resumes_current_poll_after_dialog_cancel(self):
        self.run_case(r"""(async()=>{
          const owner=existing(),message=$('conversation').firstChild;active.seq=17;
          const calls=[],polls=[],resumed=[],receipt={runId:'run-a'};
          globalThis.WorkspaceResultReceipts={reset:()=>receipt,resume:value=>resumed.push(value),unread:()=>false,changed(){},viewReady(){},mergeSession:value=>value};
          pollController=new AbortController();const originalSignal=pollController.signal;
          poll=(id,seq,signal)=>polls.push({id,seq,signal});let reply;
          api=(path,body,signal)=>{calls.push({path,body,signal});return new Promise(resolve=>reply=resolve);};
          const selecting=selectSession('B');assert.equal(originalSignal.aborted,true);assert.equal($('task-view').inert,true);
          $('new-chat').onclick();assert.equal(calls[0].signal.aborted,true);assert.equal(pendingSelection,null);
          assert.equal($('task-view').inert,false);assert.equal($('selection-status').hidden,true);
          assert.equal($('folder-dialog').open,true);assert.equal(active,owner);assert.deepEqual(resumed,[receipt]);
          assert.equal(polls.length,1);assert.equal(polls[0].id,'A');assert.equal(polls[0].seq,17);
          reply({id:'B',title:'Late B',workspace:'C:/B',messages:[],requests:[],state:'idle'});
          assert.equal(await selecting,false);assert.equal(active,owner);assert.equal($('folder-dialog').open,true);
          $('folder-dialog').close();
          assert.equal(polls[0].signal.aborted,false);assert.equal(polls.length,1);assert.equal(active.state,'running');
          assert.equal($('conversation').firstChild,message);assert.equal($('work-area').scrollTop,347);
          assert.equal($('prompt').value,'ORIGINAL DRAFT');assert.equal(attachments[0],'C:/original/input.csv');
          assert.equal(calls.length,1);assert.equal(calls[0].body,undefined);
        })()""")

    def test_late_navigation_failure_cannot_block_new_task_creation_or_restart_poll_twice(self):
        self.run_case(r"""(async()=>{
          const owner=existing(),calls=[],polls=[],notices=[],resumed=[],receipt={runId:'run-a'};
          globalThis.WorkspaceResultReceipts={reset:()=>receipt,resume:value=>resumed.push(value),unread:()=>false,changed(){},viewReady(){},mergeSession:value=>value};
          poll=(id,seq,signal)=>polls.push({id,seq,signal});refreshInspector=()=>{};toast=text=>notices.push(text);
          const created={id:'NEW',kind:'work',title:'New',workspace:'C:/managed/new',trusted:true,state:'idle',messages:[],requests:[]};let fail;
          api=(path,body,signal)=>{calls.push({path,body,signal});return path==='/api/session?id=B'?new Promise((resolve,reject)=>fail=reject):Promise.resolve({...created});};
          const selecting=selectSession('B');$('new-chat').onclick();const resumedSignal=pollController.signal;
          fail(Error('STALE B ERROR'));assert.equal(await selecting,false);assert.deepEqual(notices,[]);
          assert.equal(polls.length,1);assert.equal(polls[0].id,'A');assert.equal(active,owner);
          approve();await confirm();
          assert.equal(active.id,'NEW');assert.equal($('folder-dialog').open,false);assert.equal($('prompt').value,'');assert.deepEqual(attachments,[]);
          assert.equal(drafts.get('A').text,'ORIGINAL DRAFT');assert.equal(drafts.get('A').attachments[0],'C:/original/input.csv');
          assert.equal(owner.state,'running');assert.equal(resumedSignal.aborted,true);
          assert.deepEqual(polls.map(row=>row.id),['A','NEW']);assert.deepEqual(resumed,[receipt]);
          assert.deepEqual(calls.map(row=>row.path),['/api/session?id=B','/api/create','/api/session?id=NEW']);
        })()""")

    def test_ignored_navigation_success_cannot_replace_a_created_task(self):
        self.run_case(r"""(async()=>{
          const owner=existing(),calls=[],polls=[];let reply;
          poll=(id,seq,signal)=>polls.push({id,seq,signal});refreshInspector=()=>{};
          const created={id:'NEW',kind:'work',title:'New',workspace:'C:/managed/new',trusted:true,state:'idle',messages:[],requests:[]};
          api=(path,body,signal)=>{calls.push({path,body,signal});return path==='/api/session?id=B'?new Promise(resolve=>reply=resolve):Promise.resolve({...created});};
          const selecting=selectSession('B');$('new-chat').onclick();approve();await confirm();
          assert.equal(active.id,'NEW');const signal=pollController.signal;
          reply({id:'B',title:'Late B',workspace:'C:/B',messages:[],requests:[],state:'idle'});
          assert.equal(await selecting,false);assert.equal(active.id,'NEW');assert.equal(pendingSelection,null);
          assert.equal(pollController.signal,signal);assert.equal(signal.aborted,false);
          assert.deepEqual(polls.map(row=>row.id),['A','NEW']);assert.equal(owner.state,'running');
          assert.equal(drafts.get('A').text,'ORIGINAL DRAFT');assert.equal(calls.length,3);
        })()""")

    def test_new_task_cancels_home_navigation_without_starting_a_task_poll(self):
        self.run_case(r"""(async()=>{
          active=null;$('prompt').value='HOME DRAFT';attachments=['C:/home.csv'];
          let reply;const polls=[],calls=[];poll=(...args)=>polls.push(args);
          api=(path,body,signal)=>{calls.push({path,body,signal});return new Promise(resolve=>reply=resolve);};
          const selecting=selectSession('B');$('new-chat').onclick();
          assert.equal(calls[0].signal.aborted,true);assert.equal($('folder-dialog').open,true);assert.equal(active,null);
          reply({id:'B',title:'Late B',workspace:'C:/B',messages:[],requests:[],state:'idle'});
          assert.equal(await selecting,false);$('folder-dialog').close();
          assert.equal(active,null);assert.equal($('prompt').value,'HOME DRAFT');assert.equal(attachments[0],'C:/home.csv');
          assert.equal(pendingSelection,null);assert.equal(polls.length,0);assert.equal(calls.length,1);
        })()""")
