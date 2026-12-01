"""One tool call remains one stable, read-only disclosure across evidence sources.

These deterministic DOM checks exercise data and interaction contracts, not
browser layout. Only synthetic tool records are used.
"""
import subprocess
import unittest

from tests.test_workspace_frontend_state import HARNESS, NODE, ROOT


DOM_SUPPORT = r"""
Element.prototype.insertBefore=function(node,next){node.remove();const index=next?this.children.indexOf(next):this.children.length;node.parent=this;node.isConnected=true;this.children.splice(index,0,node);};
Element.prototype.contains=function(other){for(let node=other;node;node=node.parent)if(node===this)return true;return false;};
Element.prototype.removeAttribute=function(name){delete this.attributes[name];};
Element.prototype.querySelectorAll=function(selector){const found=[];const visit=node=>{for(const child of node.children||[]){if(selector.startsWith('.')?child.classList?.contains(selector.slice(1)):child.tagName===selector.toUpperCase())found.push(child);visit(child);}};visit(this);return found;};
Object.defineProperty(Element.prototype,'nextSibling',{configurable:true,get(){return this.parent?.children[this.parent.children.indexOf(this)+1]||null;}});
Object.defineProperty(Element.prototype,'parentElement',{configurable:true,get(){return this.parent;}});
"""

SETUP = r"""
active={id:'A',state:'running',workspace:'C:/task',messages:[],executions:[],lastRunId:'run-a'};
WorkspaceToolActivity.reset('A');WorkspaceExecutionView.reset('A');
const toolCards=()=>Array.from($('conversation').querySelectorAll('.tool-call-card'));
const toolCard=id=>toolCards().find(node=>node.dataset.activityId===id);
const allText=node=>[node?.textContent||'',...(node?.children||[]).map(allText)].join(' ');
const flushTools=async()=>{for(let n=0;n<20;n++)await Promise.resolve();};
api=async()=>({records:[],available:false,truncated:false});
"""


def run_unified_case(test, body, *, with_progress=False):
    harness = HARNESS.replace("const nodes=new Map();", DOM_SUPPORT + "\nconst nodes=new Map();")
    harness = harness.replace("this.tagName=tag.toUpperCase();", "this.tagName=tag.toUpperCase(); if(this.tagName==='DETAILS')this.open=false;")
    modules = ["tool-activity.js", "execution-view.js"]
    if with_progress:
        harness = harness.replace(
            "vm.runInContext(fs.readFileSync(process.argv[2],'utf8'),context,{filename:'app.js'});",
            "vm.runInContext(fs.readFileSync(process.argv[4],'utf8'),context,{filename:'progress-view.js'});"
            "vm.runInContext(fs.readFileSync(process.argv[2],'utf8'),context,{filename:'app.js'});",
        )
        modules.insert(0, "progress-view.js")
    harness = harness.replace(
        "const scenario=process.argv[3];",
        "for(const path of process.argv.slice(" + ("5" if with_progress else "4") + "))vm.runInContext(fs.readFileSync(path,'utf8'),context,{filename:path});\nconst scenario=process.argv[3];",
    )
    result = subprocess.run(
        [NODE, "-", str(ROOT / "local_app/web/app.js"), SETUP + body,
         *(str(ROOT / "local_app/web" / name) for name in modules)],
        input=harness, text=True, encoding="utf-8", capture_output=True, timeout=15,
    )
    test.assertEqual(result.returncode, 0, result.stderr or result.stdout)


@unittest.skipUnless(NODE, "Node required")
class UnifiedToolCardTests(unittest.TestCase):
    def run_case(self, body, **kwargs):
        run_unified_case(self, r"""
          const activity={id:'call-a',runId:'run-a',tool:'PowerShell',action:'명령 실행',target:'자료 확인',state:'requested',startedAt:100};
          const execution={...activity,description:'자료 확인',command:'Get-ChildItem',output:''};
          const logRow=(kind,tool='PowerShell',id='call-a',extra={})=>({seq:kind==='tool_input'?1:2,runId:'run-a',tool,toolUseId:id,parentToolUseId:'',kind,title:tool+' 기록',time:100,text:kind==='tool_input'?JSON.stringify({command:'Get-ChildItem',description:'자료 확인'}):'파일 목록',...extra});
        """ + body, **kwargs)

    def test_activity_and_execution_arrival_orders_share_one_shell_card(self):
        self.run_case(r"""
          for(const executionFirst of [false,true]){
            WorkspaceToolActivity.reset('A');WorkspaceExecutionView.reset('A');$('conversation').replaceChildren();
            let calls=0;api=async()=>{calls++;return {records:[],available:false};};
            if(executionFirst){WorkspaceExecutionView.render(execution);WorkspaceToolActivity.render(activity);}
            else {WorkspaceToolActivity.render(activity);WorkspaceExecutionView.render(execution);}
            const card=toolCard('call-a'),detail=card.querySelector('details'),summary=detail.querySelector('summary');
            WorkspaceToolActivity.render({...activity,state:'running'});
            WorkspaceExecutionView.render({...execution,state:'completed',output:'done',finishedAt:102});
            WorkspaceToolActivity.render({...activity,state:'completed',finishedAt:102});
            assert.equal(toolCards().length,1);assert.equal(toolCards()[0],card);assert.equal(card.dataset.state,'completed');
            assert.equal(card.querySelector('details'),detail);assert.equal(detail.querySelector('summary'),summary);
            assert.equal($('conversation').querySelector('.execution-card'),null);
            assert.equal($('conversation').querySelector('.tool-activity-toggle'),null);
            assert.equal(card.querySelector('.tool-name').textContent,'PowerShell');
            assert.equal(card.querySelector('.tool-call-title').textContent,'자료 확인');
            assert.equal(calls,0);
          }
        """)

    def test_non_shell_tools_and_exact_run_parent_id_tool_identity_are_preserved(self):
        self.run_case(r"""
          const variants=[activity,{...activity,runId:'run-b'},{...activity,parentToolUseId:'parent-a'},
            {...activity,tool:'Bash'},...['Read','Skill','mcp__docs__search'].map((tool,n)=>({...activity,id:'other-'+n,tool,target:tool==='Skill'?'company:report':'report.csv'}))];
          for(const row of variants)WorkspaceToolActivity.render(row);
          assert.equal(toolCards().length,variants.length);
          WorkspaceExecutionView.render({...execution,state:'completed',output:'ROOT ONLY',finishedAt:102});
          assert.equal(toolCards().length,variants.length);
          assert.equal(toolCards().filter(card=>card.dataset.state==='completed').length,1);
          const nonShell=[0,1,2].map(n=>toolCard('other-'+n));
          assert.deepEqual(nonShell.map(card=>card.querySelector('.tool-identity').dataset.toolName),['Read','Skill','mcp__docs__search']);
          assert.deepEqual(nonShell.map(card=>card.querySelector('.tool-identity').dataset.toolKind),['tool','skill','mcp']);
        """)

    def test_late_requested_does_not_regress_running_or_terminal_and_real_result_resolves_unknown(self):
        self.run_case(r"""
          WorkspaceToolActivity.render(activity);WorkspaceToolActivity.render({...activity,state:'running'});
          WorkspaceExecutionView.render(execution);WorkspaceToolActivity.render(activity);
          assert.equal(toolCard('call-a').dataset.state,'running');
          WorkspaceToolActivity.render({...activity,state:'interrupted'});
          WorkspaceToolActivity.render({...activity,state:'running'});
          assert.equal(toolCard('call-a').dataset.state,'interrupted');
          WorkspaceToolActivity.render({...activity,state:'completed',finishedAt:110});
          assert.equal(toolCard('call-a').dataset.state,'completed');
          WorkspaceExecutionView.render({...execution,state:'requested'});
          WorkspaceToolActivity.render({...activity,state:'running'});
          assert.equal(toolCard('call-a').dataset.state,'completed');
          WorkspaceToolActivity.render({...activity,id:'failure',state:'error',finishedAt:111});
          WorkspaceToolActivity.render({...activity,id:'failure',state:'requested'});
          assert.equal(toolCard('failure').dataset.state,'error');
        """)

    def test_saved_shell_records_keep_tool_and_run_identity_and_reject_child_shell_enrichment(self):
        self.run_case(r"""(async()=>{
          const roots=[{...execution,state:'completed',output:'PowerShell root'},
            {...execution,tool:'Bash',command:'pwd',state:'completed',output:'Bash root'},
            {...execution,runId:'run-b',state:'error',output:'other run error'}];
          for(const row of roots)WorkspaceExecutionView.render(row);
          WorkspaceExecutionView.render({...execution,parentToolUseId:'child-parent',state:'error',output:'incorrect child payload'});
          assert.equal(WorkspaceExecutionView.records().length,3);assert.equal(toolCards().length,3);
          for(const row of roots){
            const card=toolCards().find(node=>node.dataset.runId===row.runId&&node.querySelector('.tool-identity').dataset.toolName===row.tool);
            assert.ok(card);assert.equal(card.dataset.state,row.state);
            const detail=card.querySelector('details');detail.open=true;detail.ontoggle();await flushTools();
            assert.equal(card.querySelector('.tool-call-output').textContent,row.output);
          }
          assert.ok(!allText($('conversation')).includes('incorrect child payload'));
        })()""")

    def test_rejected_state_regression_cannot_replace_the_original_description_or_target(self):
        self.run_case(r"""
          const original={...activity,tool:'Read',action:'자료 읽기',target:'original-report.csv'};
          for(const [state,late]of [['running','requested'],['completed','requested'],['completed','running'],['error','requested']]){
            WorkspaceToolActivity.reset('A');$('conversation').replaceChildren();
            WorkspaceToolActivity.render({...original,state,...(['completed','error'].includes(state)?{finishedAt:102}:{})});
            const card=toolCard('call-a'),summary=card.querySelector('summary'),title=card.querySelector('.tool-call-title').textContent;
            WorkspaceToolActivity.render({...original,state:late,action:'늦은 요청 설명',target:'late-request.csv',startedAt:999});
            assert.equal(card.dataset.state,state);assert.equal(card.querySelector('summary'),summary);
            assert.equal(card.querySelector('.tool-call-title').textContent,title);
            assert.equal(active.toolActivity[0].target,'original-report.csv');assert.equal(active.toolActivity[0].action,'자료 읽기');
            assert.equal(active.toolActivity[0].startedAt,100);
          }
        """)

    def test_restored_terminal_without_finish_time_hides_duration_but_live_interruption_keeps_observed_time(self):
        self.run_case(r"""
          const realNow=Date.now;Date.now=()=>105000;
          try{
            for(const state of ['completed','error','interrupted']){
              active.state='done';WorkspaceToolActivity.reset('A');WorkspaceExecutionView.reset('A');$('conversation').replaceChildren();
              WorkspaceExecutionView.restore([{...execution,state,startedAt:1}],[]);
              WorkspaceToolActivity.restore([{...activity,id:'read',tool:'Read',state,startedAt:1}]);
              assert.equal(toolCards().length,2);
              assert.ok(toolCards().every(card=>card.querySelector('.tool-call-time').hidden));
              assert.equal(WorkspaceExecutionView.records()[0].finishedAt,undefined);
              assert.ok(active.toolActivity[0].finishedAt==null);
            }
            active.state='running';WorkspaceToolActivity.reset('A');WorkspaceExecutionView.reset('A');$('conversation').replaceChildren();
            WorkspaceToolActivity.restore([]);WorkspaceToolActivity.render(activity);setStatus('stopped');
            const card=toolCard('call-a'),time=card.querySelector('.tool-call-time');
            assert.equal(card.dataset.state,'interrupted');assert.equal(time.hidden,false);assert.equal(time.textContent,'5.0초');
          }finally{Date.now=realNow;}
        """)

    def test_native_disclosure_summary_output_focus_and_scroll_survive_live_enrichment(self):
        self.run_case(r"""(async()=>{
          api=async()=>({records:[],available:false,truncated:false});
          WorkspaceToolActivity.render(activity);WorkspaceExecutionView.render(execution);
          const card=toolCard('call-a'),detail=card.querySelector('details'),summary=detail.querySelector('summary');
          assert.equal(summary.querySelector('button'),null);detail.open=true;detail.ontoggle();await flushTools();
          const content=card.querySelector('.tool-call-content'),output=card.querySelector('.tool-call-output');
          assert.ok(output);output.scrollTop=37;output.focus();
          WorkspaceToolActivity.render({...activity,state:'running'});
          WorkspaceExecutionView.render({...execution,state:'completed',output:'updated result',finishedAt:104});
          await flushTools();
          assert.equal(card.querySelector('details'),detail);assert.equal(detail.querySelector('summary'),summary);
          assert.equal(card.querySelector('.tool-call-content'),content);assert.equal(card.querySelector('.tool-call-output'),output);
          assert.equal(detail.open,true);assert.equal(document.activeElement,output);assert.equal(output.scrollTop,37);
          assert.equal(output.textContent,'updated result');
          detail.open=false;detail.ontoggle();WorkspaceToolActivity.render({...activity,state:'completed',finishedAt:104});
          assert.equal(card.querySelector('details'),detail);assert.equal(detail.open,false);
        })()""")

    def test_detail_lookup_is_lazy_and_exact_for_a_child_mcp_call(self):
        self.run_case(r"""(async()=>{
          const child={...activity,id:'mcp-call',tool:'mcp__docs__search',parentToolUseId:'parent-call'};
          const calls=[];api=async(path,data,signal)=>{calls.push({path,data,signal});return {records:[logRow('tool_input',child.tool,child.id,{parentToolUseId:'parent-call',text:'{"query":"report"}'}),logRow('tool_result',child.tool,child.id,{parentToolUseId:'parent-call',text:'matched report',isError:false})],available:true,truncated:false};};
          WorkspaceToolActivity.render(child);assert.equal(calls.length,0);
          const card=toolCard('mcp-call'),detail=card.querySelector('details');detail.open=true;detail.ontoggle();await flushTools();
          assert.equal(calls.length,1);const [path,query]=calls[0].path.split('?'),params=new URLSearchParams(query);
          assert.equal(path,'/api/progress/tool');assert.deepEqual(Object.fromEntries(params),{id:'A',runId:'run-a',toolUseId:'mcp-call',tool:'mcp__docs__search',parentToolUseId:'parent-call'});
          assert.equal(calls[0].data,undefined);assert.equal(card.querySelector('.tool-call-output').textContent,'matched report');
          detail.open=false;detail.ontoggle();detail.open=true;detail.ontoggle();await flushTools();assert.equal(calls.length,1);
        })()""")

    def test_navigation_ignores_late_detail_response_even_when_tool_id_is_reused(self):
        self.run_case(r"""(async()=>{
          let answer;api=()=>new Promise(resolve=>{answer=resolve;});
          WorkspaceToolActivity.render(activity);const old=toolCard('call-a'),detail=old.querySelector('details');detail.open=true;detail.ontoggle();
          active={id:'B',state:'running',workspace:'C:/other',messages:[],lastRunId:'run-b'};selectionGeneration++;
          WorkspaceToolActivity.reset('B');WorkspaceExecutionView.reset('B');$('conversation').replaceChildren();
          WorkspaceToolActivity.render({...activity,runId:'run-b'});
          // Returning to the same session and identity must not revive a read
          // started by a previously detached view.
          active={id:'A',state:'running',workspace:'C:/task',messages:[],lastRunId:'run-a'};selectionGeneration++;
          WorkspaceToolActivity.reset('A');WorkspaceExecutionView.reset('A');$('conversation').replaceChildren();
          WorkspaceToolActivity.render(activity);const fresh=toolCard('call-a');
          answer({records:[logRow('tool_result','PowerShell','call-a',{text:'PRIVATE OLD RESPONSE',isError:false})],available:true,truncated:false});await flushTools();
          assert.equal(toolCards().length,1);assert.equal(toolCards()[0],fresh);
          assert.ok(!allText(fresh).includes('PRIVATE OLD RESPONSE'));assert.equal(fresh.querySelector('details').open,false);
          assert.equal(active.id,'A');assert.equal(active.lastRunId,'run-a');
        })()""")

    def test_foreign_detail_identity_is_never_projected_into_the_visible_card(self):
        self.run_case(r"""(async()=>{
          for(const foreign of [{runId:'other'},{parentToolUseId:'other'},{tool:'Bash'},{toolUseId:'other'}]){
            WorkspaceToolActivity.reset('A');$('conversation').replaceChildren();
            api=async()=>({records:[logRow('tool_result','PowerShell','call-a',{...foreign,text:'FOREIGN PAYLOAD',isError:false})],available:true,truncated:false});
            WorkspaceToolActivity.render(activity);const card=toolCard('call-a'),detail=card.querySelector('details');detail.open=true;detail.ontoggle();await flushTools();
            assert.ok(!allText(card).includes('FOREIGN PAYLOAD'));assert.equal(card.dataset.state,'requested');
          }
        })()""")

    def test_original_text_read_failure_and_retry_never_change_execution_state(self):
        self.run_case(r"""(async()=>{
          const calls=[];api=async(path,data)=>{calls.push({path,data});if(calls.length===1)throw Error('read unavailable');return {records:[logRow('tool_result','PowerShell','call-a',{text:'recovered text',isError:false})],available:true,truncated:false};};
          WorkspaceToolActivity.render({...activity,state:'running'});const card=toolCard('call-a'),detail=card.querySelector('details'),summary=detail.querySelector('summary');
          detail.open=true;summary.focus();detail.ontoggle();await flushTools();
          assert.equal(card.dataset.state,'running');assert.equal(active.state,'running');assert.equal(document.activeElement,summary);
          const retry=card.querySelector('.tool-call-retry');assert.equal(retry.hidden,false);
          assert.ok(card.querySelector('.tool-call-note').textContent.includes('불러오지 못했어요'));
          await retry.onclick();await flushTools();assert.equal(calls.length,2);
          assert.ok(calls.every(call=>call.path.startsWith('/api/progress/tool?')&&call.data===undefined));
          assert.equal(card.querySelector('.tool-call-output').textContent,'recovered text');assert.equal(retry.hidden,true);
          assert.equal(card.dataset.state,'running');assert.equal(detail.open,true);assert.equal(card.querySelector('summary'),summary);
        })()""")

    def test_same_terminal_payload_can_enrich_but_empty_replays_cannot_erase_evidence(self):
        self.run_case(r"""(async()=>{
          for(const state of ['completed','error']){
            WorkspaceToolActivity.reset('A');WorkspaceExecutionView.reset('A');$('conversation').replaceChildren();
            WorkspaceExecutionView.render({...execution,state,finishedAt:102});
            const card=toolCard('call-a'),detail=card.querySelector('details');detail.open=true;detail.ontoggle();await flushTools();
            WorkspaceExecutionView.render({...execution,state,output:'late terminal detail',finishedAt:102});
            WorkspaceExecutionView.render({...execution,state,command:'',description:'',output:'',finishedAt:102});
            await flushTools();
            assert.equal(toolCard('call-a'),card);assert.equal(card.dataset.state,state);assert.equal(detail.open,true);
            assert.equal(card.querySelector('.tool-call-output').textContent,'late terminal detail');
            const saved=WorkspaceExecutionView.records('run-a')[0];assert.equal(saved.command,'Get-ChildItem');assert.equal(saved.output,'late terminal detail');
          }
        })()""")

    def test_session_selection_snapshot_recovery_and_restart_restore_all_tools_before_enrichment(self):
        self.run_case(r"""(async()=>{
          refreshInspector=()=>{};poll=()=>{};
          const tools=['PowerShell','Bash','Read','Skill','mcp__docs__search','Glob','Grep','Write','Edit'];
          const snapshot=seq=>({id:'A',title:'Synthetic task',kind:'work',trusted:true,state:'done',workspace:'C:/task',lastRunId:'run-a',seq,requests:[],artifacts:[],observedChanges:[],
            progress:{available:true,count:18,lastSeq:18,revision:seq},
            messages:[{role:'user',text:'inspect the synthetic fixture',runId:'run-a',createdAt:90},{role:'assistant',text:'fixture inspected',runId:'run-a',createdAt:120}],
            toolActivity:tools.map((tool,n)=>({id:'saved-'+n,runId:'run-a',tool,action:'자료 확인',target:tool==='Skill'?'company:report':'fixture.txt',state:'completed',startedAt:100+n,finishedAt:110+n})),
            executions:tools.slice(0,2).map((tool,n)=>({id:'saved-'+n,runId:'run-a',tool,command:'echo fixture',description:'명령 확인',output:'fixture',state:'completed',startedAt:100+n,finishedAt:110+n}))});
          const assertRestored=()=>{
            assert.equal(toolCards().length,9);assert.equal(active.toolActivity.length,9);
            assert.deepEqual(toolCards().map(card=>card.querySelector('.tool-identity').dataset.toolName),tools);
            assert.equal($('conversation').querySelectorAll('.request-record-slot').length,1);
            assert.equal($('progress-view').hidden,false);
            assert.equal($('conversation').querySelector('.execution-card'),null);
          };
          const selected=snapshot(20);api=async path=>{assert.ok(path.startsWith('/api/session?'));return selected;};
          assert.equal(await selectSession('A'),true);assertRestored();
          restoreEventSnapshot(snapshot(21),'A');assertRestored();
          applyRestartSession(snapshot(22));assertRestored();
        })()""", with_progress=True)

    def test_legacy_shell_only_history_restores_same_card_without_fabricated_identity(self):
        self.run_case(r"""(async()=>{
          active.state='done';let calls=0;api=async()=>{calls++;return {records:[],available:false};};
          WorkspaceExecutionView.restore([{...execution,runId:'',state:'completed',output:'legacy output'}],[]);
          const card=toolCard('call-a');assert.ok(card);assert.equal(toolCards().length,1);assert.equal(card.querySelector('.tool-name').textContent,'PowerShell');
          const detail=card.querySelector('details');detail.open=true;detail.ontoggle();await flushTools();
          assert.equal(card.querySelector('.tool-call-output').textContent,'legacy output');assert.equal(calls,0);
          assert.equal(card.dataset.runId,'');assert.equal(active.lastRunId,'run-a');
        })()""")

    def test_all_records_footer_survives_terminal_and_bounded_card_history(self):
        self.run_case(r"""
          WorkspaceProgressView.reset('A',{available:true,count:300,lastSeq:300,revision:300},'run-a');
          renderMessage({role:'user',text:'request',runId:'run-a',createdAt:90});
          for(let n=0;n<90;n++)WorkspaceToolActivity.render({...activity,id:'tool-'+n,state:'completed',startedAt:100+n});
          renderMessage({role:'assistant',text:'answer',runId:'run-a',createdAt:200});setStatus('done');
          const allHost=$('progress-view');assert.equal(allHost.hidden,false);assert.ok(allHost.querySelector('details'));
          assert.ok(toolCards().length<=80);assert.ok($('conversation').querySelector('.tool-call-records-open'));
          assert.equal($('conversation').querySelector('.tool-activity-toggle'),null);
        """, with_progress=True)
