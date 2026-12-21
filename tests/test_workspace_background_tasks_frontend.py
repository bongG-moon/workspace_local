"""Exercise evidence-only task snapshots without a browser or live Claude."""
from pathlib import Path
import subprocess
import unittest

from test_workspace_frontend_state import HARNESS, NODE

ROOT = Path(__file__).resolve().parents[1]
HARNESS_WITH_TASKS = HARNESS.replace(
    "const scenario=process.argv[3];",
    """
context.addEventListener=()=>{};
context.clearInterval=()=>{};
context.cancelAnimationFrame=()=>{};
context.requestAnimationFrame=()=>1;
context.document.createElementNS=(_ns,name)=>new Element(name);
vm.runInContext(fs.readFileSync(process.argv[4],'utf8'),context,{filename:'background-tasks.js'});
const scenario=process.argv[3];
""",
)


@unittest.skipUnless(NODE, "Node.js is required")
class BackgroundTasksFrontendTests(unittest.TestCase):
    def run_case(self, script):
        result = subprocess.run(
            [NODE, "-", str(ROOT / "local_app/web/app.js"), script,
             str(ROOT / "local_app/web/background-tasks.js")],
            input=HARNESS_WITH_TASKS, text=True, encoding="utf-8", capture_output=True,
            timeout=20,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_overview_counts_instances_preserves_badges_and_stops_only_selected_task(self):
        self.run_case("""(async()=>{
          const tasks=WorkspaceBackgroundTasks,callLog=[],token="a".repeat(64);
          const task=(id,runId)=>({id,runId,state:"running",connectionGeneration:"gen",stopToken:token,startedAt:1});
          const item={id:"s1",title:"one",state:"approval",backgroundTasks:[task("t1","r1"),task("t2","r2")],backgroundTasksRevision:1};
          const other={id:"s2",title:"two",backgroundTasks:[{...task("t1","r3"),stopToken:undefined}]};
          const old={id:"old",backgroundTasks:[{...task("t3","r4"),state:"unknown"}]};
          const receipt={id:"f".repeat(64),seen:false};
          sessions=[item,other,old,{id:"s4",kind:"chat",backgroundTasks:[task("unexpected","r5")]}];
          active=other;$("prompt").value="임시 작성 내용";
          const label=el("div"),add=$("task-group-create");label.append(add);add.parentElement=label;
          showDialog=id=>document.body.children.find(node=>node.id===id).showModal();
          renderSessions=()=>tasks.refreshOverview();
          api=async(path,body)=>{
            callLog.push({path,body});
            return {id:"s1",backgroundTasksRevision:2,backgroundTasks:[{...item.backgroundTasks[0],stopStatus:"pending"},item.backgroundTasks[1]]};
          };
          tasks.refreshOverview();
          const launch=label.firstChild;assert.match(launch.title,/백그라운드 작업/);assert.ok(launch.querySelector("svg"));
          assert.equal(launch.children[1].textContent,"3");
          launch.onclick();
          const dialog=document.body.children.find(node=>node.id==="background-overview"),list=dialog.children[2];
          assert.equal(list.children.length,4);assert.equal(callLog.length,0);
          const stop=list.children[0].querySelector(".bg-stop");
          assert.equal(list.children[2].querySelector(".bg-stop").hidden,true);
          assert.equal(list.children[3].querySelector(".bg-state").textContent,"상태 확인 필요");
          confirmAction=async()=>false;await stop.onclick();assert.equal(callLog.length,0);
          confirmAction=async()=>true;await stop.onclick();
          assert.equal(callLog.length,1);
          assert.equal(callLog[0].path,"/api/session/background-stop");
          assert.equal(callLog[0].body.taskId,"t1");assert.equal(callLog[0].body.id,"s1");
          assert.equal(callLog[0].body.connectionGeneration,"gen");assert.equal(callLog[0].body.stopToken,token);
          assert.equal(launch.children[1].textContent,"3");assert.match(list.children[0].querySelector(".bg-state").textContent,/중지 요청 중/);
          tasks.applySession({id:"s1",backgroundTasksRevision:3,backgroundTasks:[{...item.backgroundTasks[0],state:"cancelled",completionReceipt:receipt},item.backgroundTasks[1]]});
          assert.equal(launch.children[1].textContent,"2");assert.equal(list.children[0].dataset.state,"cancelled");
          assert.equal(tasks.unread(item).length,1);assert.equal(callLog.length,1);
          assert.equal(active,other);assert.equal(item.state,"approval");assert.equal($("prompt").value,"임시 작성 내용");
          dialog.close();launch.onclick();assert.equal(dialog.children[2].children.length,3);
          currentMode="chat";tasks.refreshOverview();assert.equal(launch.hidden,true);
        })()""")

    def test_overview_rechecks_stop_confirmation_and_jumps_to_exact_user_request(self):
        self.run_case("""(async()=>{
          const tasks=WorkspaceBackgroundTasks,row={id:"t",runId:"older",state:"running",connectionGeneration:"gen",stopToken:"a".repeat(64)};
          const item={id:"work",backgroundTasks:[row],state:"running"};
          sessions=[item];active=item;
          let requests=0;
          api=async()=>{requests++;};selectSession=async()=>{throw Error("should not switch")};
          showDialog=id=>document.body.children.find(node=>node.id===id).showModal();
          document.querySelector=()=>null;requestAnimationFrame=fn=>fn();renderSessions=()=>tasks.refreshOverview();
          const user=el("article",null,"message user"),later=el("article",null,"message user"),answer=el("article",null,"message assistant");
          user.dataset.runId=answer.dataset.runId="older";later.dataset.runId="later";
          $("conversation").append(user,answer,later);
          tasks.openOverview();
          const dialog=document.body.children.find(node=>node.id==="background-overview"),actions=dialog.children[2].firstChild.querySelector(".bg-actions");
          confirmAction=async()=>{tasks.applySession({id:"work",backgroundTasks:[{...row,state:"completed"}],backgroundTasksRevision:2});return true;};
          await actions.querySelector(".bg-stop").onclick();
          assert.equal(requests,0);
          await actions.querySelector(".bg-jump").onclick();assert.equal(dialog.open,false);
          assert.equal(document.activeElement,user);assert.equal(user.scrolledIntoView,true);
          assert.equal(later.scrolledIntoView,undefined);assert.equal(answer.scrolledIntoView,undefined);
        })()""")

    def test_only_explicit_running_receipts_count(self):
        self.run_case("""
          const item={messages:[{text:'완료되면 정리해드릴게요'}],state:'running'};
          assert.equal(WorkspaceBackgroundTasks.count(item),0);
          item.backgroundTasks=[
            {id:'one',runId:'r1',state:'running'},
            {id:'two',runId:'r1',state:'completed'},
            {id:'three',runId:'r1',state:'unknown'},
            {id:'four',runId:'r1',state:'made-up'},
            {description:'실행 중',state:'running'}];
          assert.equal(WorkspaceBackgroundTasks.count(item),1);
          assert.equal(WorkspaceBackgroundTasks.records(item)[3].state,'unknown');
        """)

    def test_bounded_records_and_same_task_receipt_replaced(self):
        self.run_case("""
          const rows=Array.from({length:900},(_,i)=>({id:'t'+i,runId:'r',state:'running',description:'x'.repeat(1500)}));
          const result=WorkspaceBackgroundTasks.records({backgroundTasks:rows});
          assert.equal(result.length,256);assert.equal(result[0].description.length,1000);
          assert.equal(WorkspaceBackgroundTasks.count({backgroundTasks:[
            {id:'same',runId:'r',state:'running'},{id:'same',runId:'r',state:'completed'}]}),0);
          assert.equal(WorkspaceBackgroundTasks.records({backgroundTasks:[
            {id:'same',runId:'r1',state:'completed'},{id:'same',runId:'r2',state:'running'}]}).length,2);
          assert.equal(WorkspaceBackgroundTasks.records({backgroundTasks:[
            {id:'same',runId:'r1',connectionGeneration:'old',state:'unknown'},
            {id:'same',runId:'r1',connectionGeneration:'new',state:'running'}]}).length,2);
        """)

    def test_snapshot_updates_background_without_foreground_transition(self):
        self.run_case("""
          active={id:'s1',state:'running',lastRunId:'new-run',backgroundTasks:[]};
          sessions=[{id:'s1',state:'running',backgroundTasks:[]}];
          $('send').disabled=false;
          const receipt={id:'task',runId:'old-run',state:'running'};
          assert.equal(WorkspaceBackgroundTasks.applySession({id:'s1',backgroundTasks:[receipt],backgroundTasksRevision:2},{render:false}),true);
          assert.equal(active.state,'running');assert.equal(active.lastRunId,'new-run');assert.equal($('send').disabled,false);
          WorkspaceBackgroundTasks.applySession({id:'s1',backgroundTasks:[{...receipt,state:'completed'}],backgroundTasksRevision:3},{render:false});
          assert.equal(WorkspaceBackgroundTasks.count(active),0);assert.equal(active.state,'running');
          assert.equal(WorkspaceBackgroundTasks.applySession({id:'s1',backgroundTasks:[receipt],backgroundTasksRevision:2},{render:false}),false);
          assert.equal(active.backgroundTasks[0].state,'completed');
        """)

    def test_old_full_session_read_cannot_restore_running_badge(self):
        self.run_case("""
          const receipt={id:'task',runId:'old-run',state:'completed'};
          active={id:'s1',backgroundTasks:[receipt],backgroundTasksRevision:9};sessions=[active];
          const old={id:'s1',backgroundTasks:[{...receipt,state:'running'}],backgroundTasksRevision:8};
          const next=sessionMetadata(old);
          assert.equal(next.backgroundTasks[0].state,'completed');assert.equal(next.backgroundTasksRevision,9);
        """)

    def test_unselected_task_update_does_not_change_current_task(self):
        self.run_case("""
          active={id:'s1',state:'done',backgroundTasks:[]};sessions=[{id:'s1'},{id:'s2'}];
          WorkspaceBackgroundTasks.applySession({id:'s2',backgroundTasks:[{id:'t',runId:'r',state:'running'}],backgroundTasksRevision:1},{render:false});
          assert.equal(WorkspaceBackgroundTasks.count(active),0);assert.equal(WorkspaceBackgroundTasks.count(sessions[1]),1);
          assert.equal(active.id,'s1');assert.equal(active.state,'done');
        """)

    def test_background_answer_retains_origin_and_ignores_duplicate(self):
        self.run_case("""
          active={id:'s1',state:'running',lastRunId:'new-run'};sessions=[];
          requestReadingAnchor=()=>null;restoreRequestReadingAnchor=()=>{};syncRequestRecordLayout=()=>{};
          const shown=[];renderMessage=message=>{shown.push(message);const n=el('article');$('conversation').append(n);return n;};
          const event={type:'background_assistant',data:{runId:'old-run',messageId:'m1',text:'결과',connectionGeneration:1}};
          handleEvent(event);handleEvent(event);
          assert.equal(shown.length,1);assert.equal(shown[0].runId,'old-run');assert.equal(shown[0].backgroundReply,true);
          assert.equal(active.state,'running');assert.equal(active.lastRunId,'new-run');
          handleEvent({type:'background_assistant',data:{runId:null,messageId:'m2',text:'별도 결과'}});
          assert.equal(shown[1].runId,null);
          handleEvent({type:'background_result',data:{state:'done'}});assert.equal(active.state,'running');
        """)

    def test_terminal_receipts_share_status_dot_and_only_running_keeps_badge(self):
        self.run_case("""
          const task=(id,state,seen)=>({id,runId:'r',state,description:id,completionReceipt:{id:id.repeat(64),seen}});
          const item={backgroundTasks:[{id:'live',state:'running'},task('a','completed',false),task('b','error',false),
            task('c','cancelled',false),task('d','completed',true),{...task('e','unknown',false)},
            {...task('f','completed',false),completionReceipt:{id:'invalid',seen:false}}]};
          assert.equal(WorkspaceBackgroundTasks.count(item),1);assert.equal(WorkspaceBackgroundTasks.unread(item).length,3);
          assert.deepEqual(WorkspaceBackgroundTasks.records(item)[1].completionReceipt,{id:'a'.repeat(64),seen:false});
          assert.equal(WorkspaceBackgroundTasks.records(item)[5].completionReceipt,undefined);
          const badge=WorkspaceBackgroundTasks.badge(item);
          assert.equal(badge.dataset.backgroundBadge,'running');assert.equal(badge.children[1].textContent,'1');
          assert.equal(WorkspaceBackgroundTasks.status(item),'error');
          assert.equal(WorkspaceBackgroundTasks.status({backgroundTasks:[task('a','completed',false)]}),'unread');
          assert.equal(WorkspaceBackgroundTasks.status({backgroundTasks:[task('c','cancelled',false)]}),'error');
          assert.equal(WorkspaceBackgroundTasks.status({backgroundTasks:[task('a','completed',true)]}),null);
          assert.equal(WorkspaceBackgroundTasks.badge({backgroundTasks:[task('a','completed',false),task('b','error',false)]}),null);
          assert.match(WorkspaceBackgroundTasks.summary(item),/백그라운드 완료 1개 미확인/);
          assert.match(WorkspaceBackgroundTasks.summary(item),/백그라운드 실패\\/중단 2개 미확인/);
          assert.match(WorkspaceBackgroundTasks.details(item),/백그라운드 완료: a/);
          assert.match(WorkspaceBackgroundTasks.details(item),/백그라운드 실패: b/);
        """)

    def test_late_receipt_acknowledgement_preserves_newer_tasks_and_never_resurrects_unread(self):
        self.run_case("""
          const one={id:'one',runId:'r',state:'completed',completionReceipt:{id:'a'.repeat(64),seen:false}};
          const two={id:'two',runId:'new',state:'error',completionReceipt:{id:'b'.repeat(64),seen:false}};
          active={id:'s1',state:'running',lastRunId:'current',backgroundTasks:[one,two],backgroundTasksRevision:8};sessions=[{...active}];
          renderSessions=()=>{};let observed=0;globalThis.WorkspaceBackgroundReceipts={changed:()=>observed++};
          WorkspaceBackgroundTasks.acknowledge('s1',['a'.repeat(64)],{id:'s1',backgroundTasks:[{...one,completionReceipt:{id:'a'.repeat(64),seen:true}}],backgroundTasksRevision:7});
          assert.equal(active.backgroundTasks.length,2);assert.equal(active.backgroundTasksRevision,8);
          assert.equal(WorkspaceBackgroundTasks.unread(active).length,1);assert.equal(WorkspaceBackgroundTasks.unread(active)[0].id,'two');
          assert.equal(active.state,'running');assert.equal(active.lastRunId,'current');
          WorkspaceBackgroundTasks.applySession({id:'s1',backgroundTasks:[one,two],backgroundTasksRevision:9},{render:false});
          assert.equal(WorkspaceBackgroundTasks.unread(active).length,1);assert.equal(WorkspaceBackgroundTasks.unread(sessions[0]).length,1);
          const incoming={id:'s1',backgroundTasks:[one,two],backgroundTasksRevision:10};WorkspaceBackgroundTasks.reconcile(incoming);
          assert.equal(WorkspaceBackgroundTasks.unread(incoming).length,1);assert.equal(incoming.backgroundTasksRevision,10);
          assert.ok(observed>0);
        """)

    def test_reset_only_resets_observation_without_marking_cards_seen(self):
        self.run_case("""
          active={id:'s1',backgroundTasks:[{id:'task',state:'completed',completionReceipt:{id:'a'.repeat(64),seen:false}}]};sessions=[active];
          let resets=0;globalThis.WorkspaceBackgroundReceipts={reset:()=>resets++};
          WorkspaceBackgroundTasks.reset('s1');WorkspaceBackgroundTasks.restore();WorkspaceBackgroundTasks.reset();
          assert.equal(resets,2);assert.equal(WorkspaceBackgroundTasks.unread(active).length,1);
        """)

    def test_seen_unassigned_failure_does_not_follow_the_next_request_or_reopen(self):
        self.run_case("""
          const receipt='a'.repeat(64),tasks=WorkspaceBackgroundTasks,conversation=$('conversation');
          const insert=conversation.insertBefore.bind(conversation);
          conversation.insertBefore=(node,next)=>next==null?conversation.append(node):insert(node,next);
          active={id:'s1',state:'done',lastRunId:'one',backgroundTasks:[
            {id:'job',runId:null,state:'error',completionReceipt:{id:receipt,seen:false}}]};
          sessions=[active];renderSessions=()=>{};
          const queue=[];requestAnimationFrame=fn=>queue.push(fn);
          const paint=()=>{tasks.sync();while(queue.length)queue.shift()();};
          const post=run=>{const message=el('article',null,'message');message.dataset.runId=run;conversation.append(message);return message;};
          const card=()=>conversation.querySelector('.background-task-card');
          post('one');tasks.reset(active.id);paint();
          const firstCard=card();assert.ok(firstCard);
          tasks.acknowledge('s1',[receipt]);paint();
          assert.equal(card(),firstCard);assert.equal(card().dataset.backgroundReceiptSeen,'true');
          const reply=post('one');paint();
          assert.ok(conversation.children.includes(firstCard));
          assert.ok(conversation.children.indexOf(firstCard)<conversation.children.indexOf(reply));
          active.lastRunId='two';active.state='running';post('two');paint();
          assert.ok(!card(),'seen failure remained under a new request');
          tasks.reset();tasks.restore();paint();
          assert.ok(!card(),'seen failure was recreated on reopen');
          assert.equal(active.backgroundTasks.length,1);
          active.backgroundTasks[0].completionReceipt={id:'b'.repeat(64),seen:false};paint();
          assert.equal(card().dataset.backgroundReceiptId,'b'.repeat(64));
          active.lastRunId='three';post('three');paint();
          assert.equal(card().dataset.backgroundReceiptSeen,'false');
          assert.equal(tasks.status(active),'error');
          tasks.acknowledge('s1',['b'.repeat(64)]);paint();
          tasks.reset();tasks.restore();paint();
          assert.ok(!card());
        """)

    def test_detached_details_stay_open_and_historical_failures_do_not_replay(self):
        self.run_case("""
          const tasks=WorkspaceBackgroundTasks,conversation=$('conversation');
          active={id:'s1',lastRunId:'one',backgroundTasks:[
            {id:'job',state:'running'},{id:'untracked',state:'error'}]};
          sessions=[active];renderSessions=()=>{};
          const queue=[];requestAnimationFrame=fn=>queue.push(fn);
          const flush=()=>{while(queue.length)queue.shift()();};
          tasks.reset(active.id);tasks.restore();flush();
          assert.equal(conversation.children.length,1);
          const card=conversation.firstChild,details=card.firstChild;
          assert.equal(card.dataset.backgroundTaskId,'job');
          active.lastRunId='two';tasks.sync();flush();
          assert.equal(card.dataset.state,'running');
          const failure={id:'job',state:'error',completionReceipt:{id:'a'.repeat(64),seen:false}};
          active.backgroundTasks=[failure];tasks.sync();flush();
          assert.equal(card.dataset.state,'error');
          details.open=true;tasks.acknowledge('s1',[failure.completionReceipt.id]);flush();
          active.lastRunId='three';tasks.sync();flush();
          assert.equal(conversation.firstChild,card);assert.equal(details.open,true);
          details.open=false;for(const fn of details.listeners.toggle)fn();flush();
          assert.equal(conversation.children.length,0);
          active.backgroundTasks=[{id:'untracked',state:'running'}];tasks.sync();flush();
          active.backgroundTasks[0].state='error';tasks.sync();flush();
          assert.equal(conversation.firstChild.dataset.state,'error');
          tasks.reset();tasks.restore();flush();
          assert.equal(conversation.children.length,0);
        """)

    def test_clipped_unread_summaries_stay_separate_and_stable_until_reopen(self):
        self.run_case("""
          const task=(id,state,seen=false)=>({id,runId:'old-'+id,state,completionReceipt:{id:id.repeat(64),seen}});
          active={id:'s1',state:'running',lastRunId:'new',backgroundTasks:[
            task('a','completed'),task('b','error'),task('c','cancelled'),task('d','completed',true),
            task('e','running'),task('f','unknown'),{id:'legacy',state:'completed',runId:'old'}]};
          sessions=[active];renderSessions=()=>{};
          const queue=[];requestAnimationFrame=fn=>queue.push(fn);
          const flush=()=>{while(queue.length)queue.shift()();};
          const tasks=WorkspaceBackgroundTasks,conversation=$('conversation'),latest=el('article',null,'message');
          latest.dataset.runId='new';conversation.append(latest);
          tasks.reset(active.id);tasks.restore();flush();
          const group=conversation.querySelector('.background-earlier-results');
          assert.equal(conversation.children.length,2);assert.equal(conversation.children[0],latest);
          assert.equal(group.dataset.runId,undefined);
          assert.equal(group.firstChild.textContent,'이전 요청의 백그라운드 결과');
          const ids=section=>section.children.slice(1).map(card=>card.dataset.backgroundTaskId).join(',');
          assert.equal(ids(group),'a,b,c');assert.equal(group.children[1].dataset.runId,'old-a');
          const original=group.children[1];original.firstChild.open=true;
          tasks.acknowledge('s1',['a'.repeat(64)]);flush();
          assert.equal(group.children[1],original);assert.equal(original.firstChild.open,true);
          assert.equal(original.dataset.backgroundReceiptSeen,'true');assert.equal(ids(group),'a,b,c');
          assert.equal(tasks.unread(active).length,2);
          tasks.reset();assert.equal(group.parent,null);tasks.restore();flush();
          const reopened=conversation.querySelector('.background-earlier-results');
          assert.equal(ids(reopened),'b,c');
          tasks.acknowledge('s1',['b'.repeat(64),'c'.repeat(64)]);flush();
          assert.equal(tasks.status(active),null);assert.equal(ids(reopened),'b,c');
          tasks.reset();tasks.restore();flush();
          assert.equal(conversation.querySelector('.background-earlier-results'),null);
          assert.equal(conversation.children.length,1);
        """)

    def test_unread_card_moves_with_its_original_anchor_and_never_claims_the_current_run(self):
        self.run_case("""
          const receipt={id:'job',runId:'earlier',state:'completed',completionReceipt:{id:'a'.repeat(64),seen:false}};
          active={id:'s1',state:'running',lastRunId:'new',backgroundTasks:[receipt]};sessions=[active];
          const queue=[];requestAnimationFrame=fn=>queue.push(fn);
          const paint=()=>{WorkspaceBackgroundTasks.sync();while(queue.length)queue.shift()();};
          const conversation=$('conversation'),latest=el('article',null,'message'),old=el('article',null,'message');
          latest.dataset.runId='new';old.dataset.runId='earlier';old.nextSibling=latest;
          conversation.append(old,latest);WorkspaceBackgroundTasks.reset(active.id);paint();
          const card=conversation.children[1];assert.equal(card.dataset.backgroundTaskId,'job');
          assert.equal(conversation.querySelector('.background-earlier-results'),null);
          old.remove();paint();
          assert.equal(conversation.children.length,2);assert.equal(conversation.firstChild,latest);
          assert.equal(conversation.children[1].children[1],card);
          conversation.prepend(old);paint();
          assert.equal(conversation.querySelector('.background-earlier-results'),null);
          assert.equal(conversation.children[1],card);assert.equal(card.dataset.runId,'earlier');
          assert.equal(conversation.children[2],latest);assert.equal(active.state,'running');
        """)

    def test_restart_metadata_counts_hydrate_at_same_revision_without_losing_receipt_identity(self):
        self.run_case("""
          const metadata={id:'s1',backgroundTasks:[],backgroundTasksRevision:7,backgroundTasksMetadataOnly:true,
            backgroundUnread:{completed:2,error:1,cancelled:1}};
          active={id:'s2'};sessions=[{...metadata}];
          assert.equal(WorkspaceBackgroundTasks.count(metadata),0);assert.equal(WorkspaceBackgroundTasks.unread(metadata).length,0);
          assert.equal(WorkspaceBackgroundTasks.badge(metadata),null);
          assert.equal(WorkspaceBackgroundTasks.status(metadata),'error');
          assert.match(WorkspaceBackgroundTasks.details(metadata),/업무를 열면/);
          const record={id:'actual',runId:'original',state:'completed',completionReceipt:{id:'a'.repeat(64),seen:false}};
          const full={...metadata,backgroundTasks:[record],backgroundTasksMetadataOnly:false,backgroundUnread:{completed:1,error:0,cancelled:0}};
          const resolved=sessionMetadata(full);assert.equal(resolved.backgroundTasksMetadataOnly,false);assert.equal(resolved.backgroundTasks[0].completionReceipt.id,'a'.repeat(64));
          WorkspaceBackgroundTasks.applySession(full,{render:false});assert.equal(sessions[0].backgroundTasksMetadataOnly,false);
          assert.equal(WorkspaceBackgroundTasks.unread(sessions[0]).length,1);
          assert.equal(WorkspaceBackgroundTasks.status(sessions[0]),'unread');
          assert.equal(WorkspaceBackgroundTasks.applySession(metadata,{render:false}),false);
          const stale={...metadata};WorkspaceBackgroundTasks.reconcile(stale);assert.equal(stale.backgroundTasksMetadataOnly,false);
          assert.equal(stale.backgroundTasks[0].completionReceipt.id,'a'.repeat(64));
          assert.equal(stale.backgroundUnread.completed,1);
        """)

    def test_sidebar_uses_one_existing_dot_with_foreground_priority_and_terminal_accessibility(self):
        self.run_case("""
          const task=(id,state,seen=false)=>({id,runId:'r',state,completionReceipt:{id:id.repeat(64),seen}});
          active={id:'other'};sessions=[];
          const item={id:'s1',title:'작업',workspace:'C:/fixture',state:'done',created:1,backgroundTasks:[task('a','completed')]};
          const draw=()=>listSessionRow(item,'sessions',null).children[1];
          const dot=button=>button.querySelector('.session-state-dot');
          let button=draw();assert.equal(dot(button).dataset.state,'unread');
          assert.equal(button.querySelector('.session-background-badge'),null);
          assert.equal(button.children.length,2);assert.match(button.getAttribute('aria-label'),/백그라운드 완료 1개 미확인/);
          item.backgroundTasks.push(task('b','error'));button=draw();assert.equal(dot(button).dataset.state,'error');
          assert.match(button.getAttribute('aria-label'),/백그라운드 실패/);
          item.state='running';assert.equal(dot(draw()).dataset.state,'running');
          item.state='done';globalThis.WorkspaceResultReceipts={unread:()=>true};
          for(const task of item.backgroundTasks)task.completionReceipt.seen=true;
          assert.equal(dot(draw()).dataset.state,'unread');
          globalThis.WorkspaceResultReceipts.unread=()=>false;assert.equal(dot(draw()),null);
        """)


if __name__ == "__main__":
    unittest.main()
