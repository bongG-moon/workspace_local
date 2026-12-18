"""Exercise the bounded transcript, including retained non-message evidence."""
import json
import subprocess
import unittest

from local_app.history import row
from tests.test_workspace_frontend_state import HARNESS, NODE, ROOT
from tests.test_workspace_request_timing_frontend import DOM_SUPPORT


TRANSCRIPT = HARNESS.replace("const nodes=new Map();", DOM_SUPPORT.split("context.document.createElementNS")[0] + "\nconst nodes=new Map();").replace(
    "vm.runInContext(fs.readFileSync(process.argv[2],'utf8'),context,{filename:'app.js'});",
    """
    context.addEventListener=()=>{};
    context.clearInterval=()=>{};
    context.cancelAnimationFrame=()=>{};
    for(const file of process.argv.slice(4))vm.runInContext(fs.readFileSync(file,'utf8'),context,{filename:file});
    vm.runInContext(fs.readFileSync(process.argv[2],'utf8'),context,{filename:'app.js'});
    """,
)
SETUP = r"""
const frames=[], conversation=$('conversation');
requestAnimationFrame=fn=>frames.push(fn);
const paint=()=>{while(frames.length)frames.shift()();};
const forRun=run=>conversation.children.filter(node=>node.dataset.runId===run);
const read={id:'old-tool',tool:'Read',runId:'r0',target:'old.txt',state:'error',startedAt:6,finishedAt:7};
const shell={...read,id:'old-shell',tool:'Bash',command:'echo old'};
const file={path:'C:/fixture/old.txt',name:'old.txt',attribution:'tool',runId:'r0',change:'created',observedAt:8};
const seen={id:'old-task',runId:'r0',state:'error',completionReceipt:{id:'a'.repeat(64),seen:true}};
const fixture=messages=>({id:'A',workspace:'C:/fixture',kind:'work',trusted:true,title:'Test',state:'done',
  lastRunId:'r75',messages,seq:1,requests:[],toolActivity:[read],executions:[shell],artifacts:[file],
  observedChanges:[],backgroundTasks:[seen],backgroundTasksRevision:1});
refreshInspector=()=>{};poll=()=>{};
const open=async item=>{
  api=async()=>JSON.parse(JSON.stringify(item));
  assert.equal(await selectSession(item.id),true);paint();
};
"""


@unittest.skipUnless(NODE, "Node.js is required")
class ClippedTranscriptTests(unittest.TestCase):
    def run_case(self, script):
        web = ROOT / "local_app/web"
        modules = ["progress-view.js", "tool-activity.js", "execution-view.js",
                   "request-timing.js", "background-tasks.js"]
        result = subprocess.run(
            [NODE, "-", str(web / "app.js"), SETUP + script, *(str(web / name) for name in modules)],
            input=TRANSCRIPT, text=True, encoding="utf-8", capture_output=True, timeout=20,
        )
        self.assertEqual(result.returncode, 0, result.stderr or result.stdout)

    def test_saved_window_excludes_unanchored_cards_without_losing_history(self):
        saved = row({
            "id": "4126dbb4-811b-43cb-af32-1f72df67c476", "title": "Test", "workspace": "C:/fixture",
            "state": "done", "lastRunId": "r75", "created": 1, "updated": 1999,
            "messages": [{"role": role, "text": f"{role}{i}", "runId": f"r{i}", "createdAt": 2 + i*20 + j}
                         for i in range(76) for j, role in enumerate(("user", "assistant"))],
        })
        self.assertEqual(len(saved["messages"]), 150)
        self.run_case("const saved=" + json.dumps(saved["messages"]) + r""";
          (async()=>{
            const item=fixture(saved);
            item.observedChanges=[{...file,id:'review',attribution:'observed'}];
            const check=()=>{
              assert.equal(forRun('r0').length,0);
              assert.equal(conversation.querySelectorAll('.request-record-slot').length,75);
              assert.equal(WorkspaceProgressView.open('r0'),false);
              assert.equal(active.toolActivity[0].id,read.id);
              assert.equal(WorkspaceExecutionView.records('r0')[0].id,shell.id);
              assert.equal(active.artifacts[0].path,file.path);
              assert.equal(active.backgroundTasks[0].completionReceipt.seen,true);
            };
            await open(item);check();
            WorkspaceExecutionView.syncResults('r75',active.artifacts,active.observedChanges);
            handleEvent({type:'tool_activity',data:{...read,id:'late'}});
            syncRequestRecords();paint();check();
            restoreEventSnapshot({...item,seq:2,streams:[]},'A');paint();check();
            await open(item);check();
          })()
        """)

    def test_final_message_eviction_removes_only_inline_cards_and_keeps_unread_results(self):
        self.run_case(r"""(async()=>{
          const item=fixture([{role:'user',text:'old',runId:'r0',createdAt:2},
            {role:'assistant',text:'reply',runId:'r0',createdAt:4},
            ...Array.from({length:146},()=>({role:'assistant',text:'new',runId:'r75'}))]);
          item.backgroundTasks.push({...seen,id:'unread',completionReceipt:{id:'b'.repeat(64),seen:false}},
            {...seen,id:'runless',runId:'',completionReceipt:{id:'c'.repeat(64),seen:false}});
          await open(item);
          const old=forRun('r0');
          assert.ok(old[0].classList.contains('user')&&old[1].classList.contains('assistant'));
          assert.ok(old[2].classList.contains('tool-activity-card')&&old[3].classList.contains('run-results'));
          assert.equal(old[4].dataset.backgroundTaskId,'old-task');
          const unread=old[5];assert.equal(unread.dataset.backgroundTaskId,'unread');
          const append=()=>{renderMessage({role:'assistant',runId:'r75',text:'next'});paint();};
          append();assert.equal(forRun('r0')[0],old[1]);assert.equal(forRun('r0')[1],old[2]);
          append();assert.equal(forRun('r0').length,0);
          assert.equal(conversation.querySelector('.background-earlier-results').children[1],unread);
          assert.equal(conversation.querySelectorAll('.background-task-card').length,2);
          assert.equal(WorkspaceBackgroundTasks.unread(active).length,2);
          WorkspaceExecutionView.syncResults('r75',[{...file,observedAt:9}]);
          WorkspaceToolActivity.render({...read,id:'late'});syncRequestRecords();paint();
          assert.equal(forRun('r0').length,0);assert.equal(WorkspaceExecutionView.records('r0').length,1);
        })()""")

    def test_evidence_alone_cannot_own_a_reader_or_replay_a_seen_failure(self):
        self.run_case(r"""(async()=>{
          await open(fixture([{role:'user',runId:'r75',text:'current'}]));
          const orphan=el('article',null,'message run-results');orphan.dataset.runId='r0';conversation.append(orphan);
          syncRequestRecords();paint();assert.equal(forRun('r0').length,1);
          assert.ok(!requestRecordFor('r0'));assert.equal(WorkspaceProgressView.open('r0'),false);
          active.lastRunId='live';active.state='running';
          handleEvent({type:'tool_activity',data:{...read,runId:'live',id:'current',state:'running'}});
          assert.equal(forRun('live')[0].querySelector('li').dataset.activityId,'current');
          assert.ok(!requestRecordFor('live'));
          renderMessage({role:'assistant',runId:'live',text:'answer'});
          assert.ok(requestRecordFor('live'));assert.equal(forRun('live').length,3);
        })()""")
