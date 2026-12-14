"""Exercise the shipped compact action across command, draft and event boundaries."""
import unittest

from tests import test_workspace_frontend_state as frontend


@unittest.skipUnless(frontend.NODE, 'Node.js is required for compact command checks')
class CompactSubmitTests(unittest.TestCase):
    run_case = frontend.WorkspaceFrontendStateTests.run_case

    def compact_case(self, scenario):
        self.run_case(r'''(async()=>{
          active={id:'A',sessionId:'claude-A',title:'A',workspace:'C:/A',kind:'work',state:'done',trusted:true,
            messages:[{role:'user',text:'first',runId:'old'}],requests:[],lastRunId:'old',
            contextUsage:{usedTokens:700,windowTokens:1000},connection:{connected:true}};
          sessions=[{...active}];
          const calls=[];
          refreshInspector=refreshSessionMeta=async()=>{};
          let afterSend=0;
          globalThis.WorkspaceShortcuts={afterSend(){afterSend++;}};
          api=async(path,body)=>{calls.push({path,body});return {ok:true,entryId:'entry'};};
          const enterRun=()=>handleEvent({type:'status',data:{state:'starting',runId:'new'}});
          const finish=(confirmed=true)=>handleEvent({type:'result',data:{lastRunId:'new',sessionId:'claude-A',contextCompacted:confirmed}});
        ''' + scenario + r'''})()''')

    def test_manual_context_check_runs_once_without_consuming_the_composer(self):
        self.compact_case(r'''
          document.querySelector=selector=>selector==='dialog[open]'?null:$(selector);
          active.contextUsage={usedTokens:0,windowTokens:1000000};active.contextPending=true;
          assert.equal(canCompactContext(),false);
          assert.equal(canRequestContextUsage(),true);
          $('prompt').value='/context';attachments=['C:/A/unsent.txt'];saveDraft();
          const before=drafts.get('A');
          const sent=requestContextUsage();
          assert.equal(requestContextUsage(),false);await sent;
          assert.deepEqual(calls,[{path:'/api/send',body:{id:'A',text:'/context',attachments:[],trusted:true}}]);
          assert.equal($('prompt').value,'/context');assert.deepEqual(attachments,['C:/A/unsent.txt']);
          assert.equal(drafts.get('A'),before);assert.equal(afterSend,0);
          enterRun();
          handleEvent({type:'result',data:{lastRunId:'new',sessionId:'claude-A',
            contextUsage:{usedTokens:16700,windowTokens:220000,estimated:true}}});
          assert.equal(canRequestContextUsage(),false);assert.equal(canCompactContext(),true);
        ''')

    def test_context_check_requires_eligible_existing_work(self):
        self.compact_case(r'''
          document.querySelector=selector=>selector==='dialog[open]'?null:$(selector);
          assert.equal(requestContextUsage(),false);
          active.contextUsage=null;const source=active;
          for(const blocked of [{sessionId:null},{trusted:false},{kind:'chat'},{state:'running'},
              {pendingRunId:'restoring'},{lastRunId:null,messages:[]},{branch:{status:'pending'}}]){
            active={...source,...blocked};assert.equal(requestContextUsage(),false);
          }
          active={...source,state:'idle',connection:{connected:false}};
          pendingSelection='B';assert.equal(requestContextUsage(),false);pendingSelection=null;
          assert.equal(canRequestContextUsage(),true);
          document.querySelector=selector=>selector==='dialog[open]'?{}:null;
          assert.equal(requestContextUsage(),false);assert.deepEqual(calls,[]);
        ''')

    def test_connected_idle_work_keeps_only_matching_readings_and_pending_updates(self):
        self.compact_case(r'''
          active.state='idle';
          const previous=active.contextUsage;
          const connect=extra=>handleEvent({type:'connected',data:{sessionId:'claude-A',...extra}});
          const sample={usedTokens:16700,windowTokens:220000};
          const emit=extra=>handleEvent({type:'context_usage',data:{
            sessionId:'claude-A',runId:'old',contextUsage:sample,...extra}});
          connect({contextUsage:previous});assert.equal(active.contextUsage,previous);
          connect({contextUsage:{usedTokens:0,windowTokens:1000000},contextPending:true});
          assert.equal(active.contextUsage,null);assert.equal(active.contextPending,true);
          emit({runId:'older'});emit({sessionId:'other'});emit({contextUsage:{usedTokens:0,windowTokens:1000000}});
          assert.equal(active.contextUsage,null);assert.equal(active.contextPending,true);
          emit({});assert.equal(active.contextUsage,sample);assert.equal(active.contextPending,false);
          emit({contextUsage:previous});assert.equal(active.contextUsage,sample);
          connect({sessionId:'other',contextUsage:previous});assert.equal(active.contextUsage,null);
          assert.deepEqual(calls,[]);
        ''')

    def test_failed_usage_lookup_releases_only_matching_pending_work(self):
        self.compact_case(r"""
          let updates=0;
          globalThis.WorkspaceProductivityActions={update(){updates++;}};
          const unavailable=extra=>handleEvent({type:'context_unavailable',data:{
            sessionId:'claude-A',runId:'old',...extra}});
          const sample={usedTokens:16700,windowTokens:220000};
          unavailable();assert.equal(updates,0);assert.equal(active.contextUsage.usedTokens,700);
          for(const type of ['result','connected']){
            active.state=type==='result'?'running':'idle';
            handleEvent({type,data:{sessionId:'claude-A',lastRunId:'old',contextPending:true}});
            assert.equal(active.contextPending,true);const before=updates;
            unavailable({sessionId:'other'});unavailable({runId:'older'});
            active.pendingRunId='next';unavailable();active.pendingRunId=null;
            active.kind='chat';unavailable();active.kind='work';
            assert.equal(active.contextPending,true);assert.equal(updates,before);
            unavailable();unavailable();
            assert.equal(active.contextPending,false);assert.equal(active.contextUsage,null);
            assert.equal(updates,before+1);assert.equal(canRequestContextUsage(),true);
            handleEvent({type:'context_usage',data:{sessionId:'claude-A',runId:'old',contextUsage:sample}});
            assert.equal(active.contextUsage,null);
          }
          assert.deepEqual(calls,[]);
        """)

    def test_existing_import_probe_fills_only_missing_current_usage(self):
        self.compact_case(r'''
          active.state='idle';active.contextUsage=null;
          const sample={usedTokens:16700,windowTokens:220000};
          let resolve, count=0;
          api=(path,body)=>{
            assert.equal(path,'/api/session/import-status');assert.deepEqual(body,{id:'A'});count++;
            return new Promise(done=>resolve=done);
          };
          const probe=async(extra={},during=()=>{})=>{
            startSessionSyncProbe();during();
            resolve({available:false,contextUsage:sample,...extra});await Promise.resolve();
          };
          await probe({available:true});await probe({sessionId:'other'});await probe({lastRunId:'other'});
          await probe({deferred:true});await probe({contextUsage:{usedTokens:0,windowTokens:1000000}});
          await probe({},()=>selectionGeneration++);await probe({},()=>active.lastRunId='new');
          active.contextCompacted=true;await probe();assert.equal(active.contextUsage,null);
          active.contextCompacted=false;await probe();assert.equal(active.contextUsage,sample);
          await probe({contextUsage:{usedTokens:1111,windowTokens:200000}});
          assert.equal(active.contextUsage,sample);assert.equal(count,10);
        ''')

    def test_late_usage_only_refines_matching_completed_work(self):
        self.compact_case(r'''
          let updates=0;
          globalThis.WorkspaceProductivityActions={update(){updates++;}};
          const initial=active.contextUsage;
          const adjusted={usedTokens:700,windowTokens:750,modelWindowTokens:1000};
          const emit=(extra={})=>handleEvent({type:'context_usage',data:{
            sessionId:'claude-A',runId:'old',contextUsage:adjusted,...extra}});
          emit({sessionId:'another'});emit({runId:'other'});emit({contextUsage:null});
          active.state='running';emit();active.state='done';
          active.kind='chat';emit();active.kind='work';
          assert.equal(active.contextUsage,initial);assert.equal(updates,0);
          active.contextUsage=null;emit();
          assert.equal(active.contextUsage,null);assert.equal(updates,0);
          active.contextUsage=initial;emit();
          assert.equal(active.contextUsage,adjusted);assert.equal(updates,1);
        ''')

    def test_confirmed_auto_compaction_and_clear_rearm_both_notices(self):
        self.compact_case(r'''
          let resets=0;
          globalThis.WorkspaceProductivityActions={update(){},contextChanged(){},resetContextNotices(){resets++;}};
          active.contextNoticeShown=active.contextCriticalNoticeShown=true;
          finish(false);
          assert.equal(active.contextCriticalNoticeShown,true);assert.equal(resets,0);
          finish(true);
          assert.equal(active.contextNoticeShown,false);assert.equal(active.contextCriticalNoticeShown,false);
          assert.equal(resets,1);
          active.contextNoticeShown=active.contextCriticalNoticeShown=true;
          handleEvent({type:'conversation_reset',data:{sessionId:'other'}});
          assert.equal(active.contextCriticalNoticeShown,true);assert.equal(resets,1);
          handleEvent({type:'conversation_reset',data:{sessionId:'claude-A'}});
          assert.equal(active.contextNoticeShown,false);assert.equal(active.contextCriticalNoticeShown,false);
          assert.equal(resets,2);
        ''')

    def test_button_submits_only_literal_command_and_preserves_draft_with_attachments(self):
        self.compact_case(r'''
          $('prompt').value='! unsent';attachments=['C:/A/draft.txt'];saveDraft();
          const before=drafts.get('A');
          assert.equal(canCompactContext(),true);
          await compactContext();
          assert.deepEqual(calls,[{path:'/api/send',body:{id:'A',text:'/compact',attachments:[],trusted:true}}]);
          assert.equal(contextCompacting(),true);
          assert.equal(active.messages.at(-1).entryId,'entry');
          assert.equal($('send').disabled,true);
          enterRun();
          assert.equal(active.contextUsage,null);assert.equal(contextCompacting(),true);
          assert.match($('status-text').textContent,/압축하고 있어요/);
          assert.equal(compactContext(),false);
          globalThis.WorkspaceWorkflow={send(){throw Error('unexpected enqueue')},isSubmitting:()=>false,render(){},refresh(){}};
          await submit();
          assert.equal(calls.length,1);
          finish();
          assert.equal(contextCompacting(),false);
          assert.equal($('status-text').textContent,'대화 압축을 마쳤어요');
          assert.equal($('send').disabled,false);
          assert.equal($('prompt').value,'! unsent');assert.deepEqual(attachments,['C:/A/draft.txt']);
          assert.equal(drafts.get('A'),before);assert.equal(afterSend,0);
        ''')

    def test_terminal_before_ack_does_not_consume_identical_draft_or_claim_unconfirmed_success(self):
        self.compact_case(r'''
          $('prompt').value='/compact';saveDraft();const before=drafts.get('A');
          let ack;api=()=>new Promise(resolve=>ack=resolve);
          const pending=compactContext();assert.equal(compactContext(),false);
          enterRun();finish(false);
          ack({ok:true});await pending;
          assert.equal(contextCompacting(),false);
          assert.match($('status-text').textContent,/압축 결과를 확인/);
          assert.equal($('prompt').value,'/compact');assert.equal(drafts.get('A'),before);
          assert.equal(afterSend,0);
          assert.equal(active.messages.filter(m=>m.text==='/compact').length,1);
        ''')

    def test_selection_before_ack_does_not_move_drafts_or_compacting_to_other_work(self):
        self.compact_case(r'''
          $('prompt').value='draft A';saveDraft();const origin=active;
          let ack;api=()=>new Promise(resolve=>ack=resolve);
          const pending=compactContext();assert.equal(contextCompacting(),true);
          let closed=0;globalThis.WorkspaceProductivityActions={closeContextPanel(){closed++;},update(){}};
          setPendingSelection({id:'B'});assert.equal(closed,1);setPendingSelection(null);
          active={id:'B',state:'done',trusted:true,messages:[],requests:[]};selectionGeneration++;syncTaskOperations();
          $('prompt').value='draft B';attachments=['B.txt'];saveDraft();
          ack({ok:true});await pending;
          assert.equal(contextCompacting(),false);assert.equal(sending,false);
          assert.equal(origin.messages.at(-1).text,'/compact');
          assert.equal(drafts.get('A').text,'draft A');assert.equal($('prompt').value,'draft B');
          assert.deepEqual(attachments,['B.txt']);assert.equal(afterSend,0);
        ''')

    def test_recovered_running_command_survives_replacement_without_duplicate_bubble(self):
        self.compact_case(r'''
          let ack;api=()=>new Promise(resolve=>ack=resolve);
          $('prompt').value='keep';saveDraft();
          const pending=compactContext(),command={role:'user',text:'/compact',files:[],runId:'new'};
          restoreEventSnapshot({...active,state:'running',seq:400,lastRunId:'new',contextUsage:null,
            messages:[command],streams:[]},'A');
          ack({ok:true});await pending;
          assert.equal(active.messages.length,1);assert.equal(contextCompacting(),true);
          assert.equal($('conversation').children.filter(n=>n.classList.contains('user')).length,1);
          assert.equal($('prompt').value,'keep');finish();
          assert.equal(contextCompacting(),false);assert.equal($('status-text').textContent,'대화 압축을 마쳤어요');
          restoreEventSnapshot({...active,state:'running',seq:800,lastRunId:'later',messages:[command,
            {role:'user',text:'follow up',runId:'later'}],streams:[]},'A');
          assert.equal(contextCompacting(),false);assert.doesNotMatch($('status-text').textContent,/압축/);
        ''')

    def test_confirmed_outputless_compaction_restores_after_navigation_recovery_and_reconnect(self):
        self.compact_case(r'''
          const command={role:'user',text:'/compact',files:[],runId:'new'};
          const snapshot={...active,contextUsage:null,messages:[command],lastRunId:'new',seq:105,contextCompacted:true};
          const checkDone=()=>{
            assert.equal($('status-text').textContent,'대화 압축을 마쳤어요');
            assert.equal(contextCompacting(),false);assert.equal($('send').disabled,false);
          };
          poll=async()=>{};api=async()=>({...snapshot});
          $('prompt').value='keep';attachments=['draft.txt'];
          await selectSession('A');checkDone();
          restoreEventSnapshot({...snapshot},'A');checkDone();
          applyRestartSession({...snapshot});checkDone();
          restoreEventSnapshot({...snapshot,state:'idle'},'A');checkDone();
          assert.equal($('prompt').value,'keep');assert.deepEqual(attachments,['draft.txt']);
          handleEvent({type:'connected',data:{sessionId:'other',connected:true}});
          assert.doesNotMatch($('status-text').textContent,/압축/);
        ''')

    def test_completion_snapshot_during_ack_metadata_refresh_cannot_leave_send_locked(self):
        self.compact_case(r'''
          let release;refreshSessionMeta=()=>new Promise(resolve=>release=resolve);
          const pending=compactContext();await Promise.resolve();await Promise.resolve();
          assert.equal(typeof release,'function');assert.equal(sending,true);
          const command={role:'user',text:'/compact',files:[],runId:'new'};
          restoreEventSnapshot({...active,state:'done',seq:601,lastRunId:'new',contextUsage:null,
            contextCompacted:true,messages:[command]},'A');
          release();await pending;
          assert.equal($('status-text').textContent,'대화 압축을 마쳤어요');
          assert.equal(contextCompacting(),false);assert.equal($('send').disabled,false);
        ''')

    def test_confirmed_flag_cannot_leak_to_stale_or_non_command_snapshot(self):
        self.compact_case(r'''
          const command={role:'user',text:'/compact',files:[],runId:'new'};
          const snapshot={...active,contextUsage:null,messages:[command],lastRunId:'new',pendingRunId:null,seq:14};
          const confirmed={...snapshot,contextCompacted:true};
          for(const next of [snapshot,{...confirmed,sessionId:null},
             {...confirmed,connection:{sessionId:'different'}},{...confirmed,lastRunId:'later'},
             {...confirmed,messages:[{...command,text:'continue'}]},
             {...confirmed,messages:[{...command,files:['draft.txt']}]},
             {...confirmed,state:'idle',pendingRunId:'interrupted'},
             {...confirmed,state:'stopped'},{...confirmed,state:'error'}]){
            restoreEventSnapshot(confirmed,'A');
            assert.equal($('status-text').textContent,'대화 압축을 마쳤어요');
            restoreEventSnapshot(next,'A');
            assert.doesNotMatch($('status-text').textContent,/압축/);
            assert.equal(contextCompacting(),false);
          }
          restoreEventSnapshot({...confirmed,state:'running'},'A');
          assert.equal(contextCompacting(),true);
          assert.match($('status-text').textContent,/압축하고 있어요/);
        ''')

    def test_rejected_send_and_interruption_release_the_composer(self):
        self.compact_case(r'''
          $('prompt').value='keep';attachments=['draft.txt'];saveDraft();
          api=async()=>{throw Error('rejected')};await compactContext();
          assert.equal($('error-message').textContent,'rejected');assert.equal(contextCompacting(),false);
          assert.equal($('send').disabled,false);assert.equal(active.messages.length,1);
          api=async()=>({ok:true});await compactContext();enterRun();
          handleEvent({type:'error',data:{lastRunId:'new',message:'failed'}});
          assert.equal(contextCompacting(),false);assert.doesNotMatch($('status-text').textContent,/압축을 마쳤/);
          assert.equal($('send').disabled,false);assert.equal($('prompt').value,'keep');
          assert.deepEqual(attachments,['draft.txt']);assert.equal(afterSend,0);
        ''')

    def test_guard_rechecks_busy_untrusted_recovery_and_control_changes(self):
        self.compact_case(r'''
          const base=active;
          for(const patch of [{trusted:false},{state:'running'},{state:'starting'},{state:'error'},
             {state:'stopped'},{state:'idle',pendingRunId:'old'},{kind:'chat'},{sessionId:null},{branch:{status:'pending'}},{contextUsage:null},
             {choice:{id:'choose'}},{connection:{permissionModeChangePending:true}},
             {connection:{controlRestore:{status:'needs_input',canSend:false}}}]){
            active={...base,...patch};assert.equal(compactContext(),false);
          }
          active=base;
          for(const kind of ['send','permission','choice','model','effort','session-sync','prepare']){
            const op=beginTaskOperation(kind);assert.equal(compactContext(),false);endTaskOperation(op);
          }
          pendingSelection={id:'B'};assert.equal(compactContext(),false);pendingSelection=null;
          attachmentPicking=true;assert.equal(compactContext(),false);attachmentPicking=false;
          globalThis.WorkspaceAttachments={isUploading:()=>true};assert.equal(compactContext(),false);
          globalThis.WorkspaceAttachments=null;
          globalThis.WorkspaceProductivityActions={isContinuing:()=>true};assert.equal(compactContext(),false);
          globalThis.WorkspaceProductivityActions=null;
          appClosed=true;assert.equal(compactContext(),false);appClosed=false;
          boot.demo=true;assert.equal(compactContext(),false);boot.demo=false;
          assert.equal(canCompactContext(),true);assert.equal(calls.length,0);
        ''')

    def test_typed_command_still_consumes_its_own_input_and_stop_clears_spinner(self):
        self.compact_case(r'''
          $('prompt').value='/compact keep decisions';saveDraft();await submit();
          assert.equal(calls[0].body.text,'/compact keep decisions');assert.equal(afterSend,1);
          assert.equal($('prompt').value,'');assert.equal(drafts.has('A'),false);
          assert.equal(contextCompacting(),true);enterRun();
          handleEvent({type:'status',data:{state:'stopped',runId:'new'}});
          assert.equal(contextCompacting(),false);assert.equal($('send').disabled,false);
          assert.doesNotMatch($('status-text').textContent,/압축/);
        ''')
