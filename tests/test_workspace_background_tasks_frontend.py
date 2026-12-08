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


if __name__ == "__main__":
    unittest.main()
