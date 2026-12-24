"""Per-call tool evidence stays visible without changing or executing work."""
import unittest

from tests.test_workspace_frontend_state import NODE
from tests.test_workspace_unified_tool_cards import run_unified_case


@unittest.skipUnless(NODE, "Node required")
class ToolActivityViewTests(unittest.TestCase):
    def run_case(self, body):
        run_unified_case(self, r"""
          const conversation=$('conversation');
          WorkspaceToolActivity.restore([]);setStatus('running');
          const record={id:'read-a',runId:'run-a',tool:'Read',action:'자료 읽기',target:'report.csv',state:'requested',startedAt:100};
        """ + body)

    def test_unrecognized_tool_labels_and_markup_remain_literal_general_tools(self):
        self.run_case(r"""
          const label=el('span');
          for(const name of ['skill','SkillRunner','MCP Tool','mcp__server','mcp__server__','mcp____query','prefix_mcp__server__query','<img src=x onerror=alert(1)>']){
            WorkspaceToolActivity.setToolLabel(label,name);
            assert.equal(label.dataset.toolKind,'tool');
            assert.equal(label.querySelector('.tool-category-label').textContent,'도구');
            assert.equal(label.querySelector('.tool-name').textContent,name);
            assert.equal(label.querySelector('img'),null);
          }
          WorkspaceToolActivity.setToolLabel(label,'Skill');label.replaceChildren();
          WorkspaceToolActivity.setToolLabel(label,'Skill');
          assert.equal(label.querySelector('.tool-name').textContent,'Skill');
          assert.equal(label.querySelector('.tool-category-label').textContent,'스킬');
        """)

    def test_agent_indicator_follows_only_the_selected_request_and_defers_to_input(self):
        self.run_case(r"""
          const strip=$('agent-progress'),tasks=WorkspaceToolActivity;
          const groups=new Map([
            ['prior',{runId:'prior',rows:[{state:'running'}]}],
            ['now',{runId:'run-a',rows:[{state:'running',mode:'foreground'},{state:'running',mode:'background'},
              {state:'completed'},{state:'error'},{state:'cancelled'},{state:'unknown'}]}]
          ]);
          tasks.syncAgentGroups(groups);
          assert.equal(strip.hidden,false);
          assert.equal($('agent-progress-running').textContent,'2개 실행 중');
          assert.equal($('agent-progress-done').textContent,'1개 완료');
          active.choice={id:'pick'};tasks.sync();assert.ok(strip.hidden);
          active.choice=null;tasks.sync();assert.equal(strip.hidden,false);
          $('requests').append(el('div'));tasks.sync();assert.ok(strip.hidden);
          $('requests').replaceChildren();tasks.sync();assert.equal(strip.hidden,false);
          assert.ok(tasks.runActivity({phase:'compacting',runId:'run-a',label:'대화를 압축하고 있어요',updatedAt:5}));
          assert.ok(strip.hidden);
          assert.ok(tasks.runActivity({phase:'answering',runId:'run-a',label:'답변 작성 중',updatedAt:6}));
          assert.equal(strip.hidden,false);
          for(const state of ['question','approval','stopping','stopped','error','starting']){
            setStatus(state);assert.ok(strip.hidden,state);
          }
          active.lastRunId='new';setStatus('running',null,'new');tasks.syncAgentGroups(groups);
          assert.ok(strip.hidden);
          tasks.reset('B');assert.ok(strip.hidden);
        """)

    def test_agent_indicator_remains_for_background_work_but_never_owns_receipts(self):
        self.run_case(r"""
          const strip=$('agent-progress'),tasks=WorkspaceToolActivity;
          let opened=0;
          const row={state:'running',mode:'background',completionReceipt:{id:'a'.repeat(64),seen:false}};
          const groups=new Map([['request',{runId:'run-a',rows:[row]}]]);
          setStatus('done');tasks.syncAgentGroups(groups);
          assert.equal(strip.hidden,false);assert.ok($('agent-progress-done').hidden);
          globalThis.WorkspaceBackgroundTasks={openOverview(){opened++}};
          strip.onclick();assert.equal(opened,1);assert.equal(row.completionReceipt.seen,false);
          for(const state of ['error','completed','cancelled','unknown']){
            row.state=state;tasks.syncAgentGroups(groups);assert.ok(strip.hidden);
            assert.equal(row.completionReceipt.seen,false);
            assert.equal($('status-text').textContent,statusLabels.done);
          }
          row.state='running';tasks.syncAgentGroups(groups);
          active.backgroundTasksMetadataOnly=true;tasks.sync();assert.ok(strip.hidden);
          active.backgroundTasksMetadataOnly=false;tasks.sync();assert.equal(strip.hidden,false);
          tasks.syncAgentGroups(new Map());assert.ok(strip.hidden);
        """)

    def test_explicit_cli_status_survives_ui_refresh_until_next_tool_evidence(self):
        self.run_case(r"""
          WorkspaceToolActivity.render({...record,state:'running'});
          setStatus('running','대화 내용을 정리하고 있어요');
          assert.equal($('status-text').textContent,'대화 내용을 정리하고 있어요');
          setStatus('running');assert.equal($('status-text').textContent,'대화 내용을 정리하고 있어요');
          assert.ok($('tool-activity-badge').hidden);
          WorkspaceToolActivity.render({...record,state:'completed'});
          assert.equal($('status-text').textContent,'최근 응답: 자료 읽기 · report.csv');
        """)

    def test_new_request_cannot_reuse_old_running_or_replay_old_history(self):
        self.run_case(r"""
          WorkspaceToolActivity.render(record);setStatus('done');
          setStatus('running');assert.equal($('status-text').textContent,statusLabels.running);
          assert.ok($('tool-activity-open').hidden);
          WorkspaceToolActivity.render({...record,id:'old-late',state:'running'});
          assert.equal($('status-text').textContent,statusLabels.running);
          handleEvent({type:'status',data:{state:'running',runId:'run-b'}});
          assert.equal(active.lastRunId,'run-b');
          handleEvent({type:'tool_activity',data:{...record,id:'new',runId:'run-b',target:'new.csv'}});
          assert.equal($('status-text').textContent,'자료 읽기 요청 · new.csv');
          assert.equal(conversation.children.length,2);
          setStatus('idle');modelChanging=true;setStatus('idle');
          assert.equal($('status-text').textContent,statusLabels.idle);assert.ok($('tool-activity-badge').hidden);
        """)

    def test_terminal_event_snapshot_applies_results_before_marking_unresolved(self):
        self.run_case(r"""
          WorkspaceToolActivity.render(record);
          handleEvent({type:'status',data:{state:'stopped',toolActivity:[{...record,state:'completed',finishedAt:101}]}});
          assert.equal(active.toolActivity[0].state,'completed');
          assert.equal($('status-text').textContent,statusLabels.stopped);
        """)

    def test_history_restores_by_run_and_session_switch_clears_live_view(self):
        self.run_case(r"""
          active.state='done';WorkspaceToolActivity.reset('A');
          for(const run of ['run-a','run-b']){
            renderMessage({role:'user',text:'question',runId:run});
            renderMessage({role:'assistant',text:'answer',runId:run});
          }
          WorkspaceToolActivity.restore(['run-a','run-b'].map(run=>({...record,id:run,runId:run,state:'completed'})));
          const order=conversation.children.filter(node=>!node.classList.contains('request-record-slot')).map(node=>`${node.dataset.runId}:${node.classList.contains('tool-activity-card')?'activity':node.classList.contains('user')?'user':'assistant'}`);
          assert.equal(order.join('|'),'run-a:user|run-a:activity|run-a:assistant|run-b:user|run-b:activity|run-b:assistant');
          active={id:'B',state:'running'};WorkspaceToolActivity.render({...record,id:'wrong'});
          assert.equal(conversation.children.filter(node=>!node.classList.contains('request-record-slot')).length,6);
          WorkspaceToolActivity.reset('B');setStatus('running');
          assert.equal($('status-text').textContent,statusLabels.running);assert.ok($('tool-activity-open').hidden);
        """)

    def test_stopped_request_without_reply_keeps_tools_before_the_next_request(self):
        self.run_case(r"""
          active.state='done';WorkspaceToolActivity.reset('A');
          renderMessage({role:'user',text:'stopped question',runId:'run-a'});
          renderMessage({role:'user',text:'next question',runId:'run-b'});
          renderMessage({role:'assistant',text:'answer',runId:'run-b'});
          WorkspaceToolActivity.restore([{...record,state:'interrupted'},{...record,id:'b',runId:'run-b',state:'completed'}]);
          const order=conversation.children.filter(node=>!node.classList.contains('request-record-slot')).map(node=>`${node.dataset.runId}:${node.classList.contains('tool-activity-card')?'activity':node.classList.contains('user')?'user':'assistant'}`);
          assert.equal(order.join('|'),'run-a:user|run-a:activity|run-b:user|run-b:activity|run-b:assistant');
        """)

    def test_tool_event_preserves_scroll_when_user_reads_previous_messages(self):
        self.run_case(r"""
          const area=$('work-area');area.scrollTop=3;area.scrollHeight=200;area.clientHeight=100;
          handleEvent({type:'tool_activity',data:record});
          assert.equal(area.scrollTop,3);
        """)

    def test_actual_status_updates_without_rerendering_cards_focus_or_scrolling(self):
        self.run_case(r"""
          WorkspaceToolActivity.render(record);const row=conversation.children[0].querySelector('ol').children[0];
          const area=$('work-area');area.scrollTop=3;area.scrollHeight=200;area.clientHeight=100;$('prompt').focus();
          const activity={runId:'run-a',phase:'tool_preparing',label:'자료 읽기 준비 중',tool:'Read',updatedAt:1};
          handleEvent({type:'run_activity',data:activity});
          assert.equal($('status-text').textContent,'자료 읽기 준비 중');assert.equal(active.state,'running');
          assert.equal(row.dataset.state,'requested');assert.equal(area.scrollTop,3);assert.equal(document.activeElement,$('prompt'));
          const status=$('status-text');let writes=0,label=status.textContent;
          Object.defineProperty(status,'textContent',{get:()=>label,set:value=>{writes++;label=value;}});
          for(let n=2;n<102;n++)handleEvent({type:'run_activity',data:{...activity,updatedAt:n}});
          assert.equal(writes,0);assert.equal(conversation.children[0].querySelector('ol').children[0],row);
          handleEvent({type:'run_activity',data:{...activity,phase:'answering',label:'답변 작성 중',tool:'',updatedAt:102}});
          assert.equal(label,'답변 작성 중');assert.ok($('tool-activity-badge').hidden);
          handleEvent({type:'assistant',data:{runId:'run-a',text:'자료 확인을 마쳤고 다음 항목을 확인합니다.'}});
          assert.equal(conversation.children[1].querySelector('.message-body').querySelector('p').firstChild.textContent,'자료 확인을 마쳤고 다음 항목을 확인합니다.');
        """)

    def test_actual_status_respects_human_requests_and_rejects_stale_or_terminal_runs(self):
        self.run_case(r"""
          const activity={runId:'run-a',phase:'tool_running',label:'자료 읽기 진행 중',tool:'Read',updatedAt:10};
          assert.equal(WorkspaceToolActivity.runActivity(activity),true);
          setStatus('approval');WorkspaceToolActivity.runActivity({...activity,updatedAt:11});
          assert.equal($('status-text').textContent,statusLabels.approval);
          setStatus('question');assert.equal($('status-text').textContent,statusLabels.question);
          setStatus('running');assert.equal($('status-text').textContent,activity.label);
          active.choice={id:'choose'};WorkspaceToolActivity.sync();
          WorkspaceToolActivity.runActivity({...activity,updatedAt:12});assert.equal($('status-text').textContent,'다음 단계 선택을 기다려요');
          active.choice=null;WorkspaceToolActivity.sync();
          assert.equal(WorkspaceToolActivity.runActivity({...activity,updatedAt:9,label:'old'}),false);
          assert.equal(WorkspaceToolActivity.runActivity({...activity,runId:'run-old',updatedAt:99}),false);
          assert.equal(WorkspaceToolActivity.runActivity({...activity,phase:'imagined'}),false);
          setStatus('done');assert.equal(active.runActivity,null);
          assert.equal(WorkspaceToolActivity.runActivity({...activity,updatedAt:99}),false);
          setStatus('running');assert.equal(WorkspaceToolActivity.runActivity({...activity,updatedAt:100}),false);
          handleEvent({type:'status',data:{state:'running',runId:'run-b'}});
          assert.equal(WorkspaceToolActivity.runActivity({...activity,runId:'run-b',updatedAt:101}),true);
          assert.equal(WorkspaceToolActivity.runActivity({...activity,updatedAt:102}),false);
        """)

    def test_restored_actual_status_is_only_live_for_the_running_request(self):
        self.run_case(r"""
          const activity={runId:'run-a',phase:'answering',label:'답변 작성 중',updatedAt:10};
          WorkspaceToolActivity.reset('A');WorkspaceToolActivity.restore([{...record,state:'completed'}],activity);setStatus('running');
          assert.equal($('status-text').textContent,activity.label);
          active.state='done';WorkspaceToolActivity.reset('A');WorkspaceToolActivity.restore([record],activity);setStatus('done');
          assert.equal($('status-text').textContent,statusLabels.done);assert.equal(active.runActivity,null);
          assert.equal(active.toolActivity[0].state,'interrupted');
        """)

    def test_each_call_has_its_own_native_disclosure_and_no_duplicate_group_heading(self):
        self.run_case(r"""
          active.state='done';WorkspaceToolActivity.reset('A');
          WorkspaceToolActivity.restore(Array.from({length:5},(_,n)=>({...record,id:'tool-'+n,state:n<3?'error':'completed'})));
          assert.equal(toolCards().length,5);assert.equal(conversation.querySelector('.tool-activity-toggle'),null);
          assert.equal(toolCards().filter(card=>card.dataset.state==='error').length,3);
          for(const card of toolCards()){
            const detail=card.querySelector('details'),summary=detail.querySelector('summary');
            assert.equal(detail.open,false);assert.equal(summary.querySelector('button'),null);
            assert.equal(summary.querySelector('.tool-name').textContent,'Read');
            assert.ok(summary.querySelector('.tool-call-marker').title);
          }
          assert.equal(active.toolActivity.length,5);
        """)

    def test_recorded_names_keep_distinct_kinds_without_guessing_from_descriptions(self):
        self.run_case(r"""
          const evidence=[{...record,id:'skill',tool:'Skill',target:'company:report'},
            {...record,id:'mcp',tool:'mcp__research_server__search-docs',target:''},
            {...record,id:'builtin'}, {...record,id:'unknown',tool:'SkillRunner',target:'mcp__server__query'}];
          for(const item of evidence)WorkspaceToolActivity.render(item);
          assert.equal(toolCards().length,4);
          assert.deepEqual(toolCards().map(card=>card.querySelector('.tool-identity').dataset.toolKind),['skill','mcp','tool','tool']);
          assert.deepEqual(toolCards().map(card=>card.querySelector('.tool-identity').dataset.toolName),evidence.map(item=>item.tool));
          assert.ok(allText(toolCard('skill')).includes('company:report'));
          const first=toolCard('skill');WorkspaceToolActivity.render({...evidence[0],state:'running'});
          assert.equal(toolCard('skill'),first);assert.equal(active.state,'running');
        """)

    def test_requested_and_running_icons_are_distinct_without_starting_work(self):
        self.run_case(r"""
          let calls=0;api=async()=>{calls++;};WorkspaceToolActivity.render(record);
          assert.equal($('status-text').textContent,'자료 읽기 요청 · report.csv');
          assert.equal($('tool-activity-badge').textContent,'Read');
          const card=toolCard('read-a'),marker=card.querySelector('.tool-call-marker'),symbol=marker.querySelector('use');
          assert.equal(symbol.attributes.href,'#i-clock');assert.equal(card.querySelector('details').open,false);
          WorkspaceToolActivity.render({...record,state:'running'});
          assert.equal($('status-text').textContent,'자료 읽기 중 · report.csv');
          assert.equal(toolCard('read-a'),card);assert.equal(marker.querySelector('use'),symbol);
          assert.equal(symbol.attributes.href,'#i-activity-running');
          WorkspaceToolActivity.render({...record,id:'skill-a',tool:'Skill',target:'plugin:report',action:'스킬 사용'});
          assert.equal(toolCards().length,2);assert.equal(calls,0);assert.ok(!card.scrolledIntoView);
        """)

    def test_human_waits_override_live_status_without_removing_cards(self):
        self.run_case(r"""
          WorkspaceToolActivity.render({...record,state:'running'});setStatus('approval');
          const card=toolCard('read-a'),detail=card.querySelector('details');
          WorkspaceToolActivity.render({...record,state:'running'});
          assert.equal($('status-text').textContent,statusLabels.approval);assert.equal($('tool-activity-badge').hidden,true);
          setStatus('question');assert.equal($('status-text').textContent,statusLabels.question);
          setStatus('running');active.choice={id:'choice-a'};WorkspaceToolActivity.sync();
          assert.equal($('status-text').textContent,'다음 단계 선택을 기다려요');
          active.choice=null;WorkspaceToolActivity.sync();
          let opened;globalThis.WorkspaceProgressView={open:run=>{opened=run;return true;}};
          $('tool-activity-open').onclick();assert.equal(opened,'run-a');
          assert.equal(toolCard('read-a'),card);assert.equal(card.querySelector('details'),detail);
        """)

    def test_terminal_results_and_unknown_results_keep_separate_per_call_icons(self):
        self.run_case(r"""
          WorkspaceToolActivity.render(record);WorkspaceToolActivity.render({...record,state:'completed',finishedAt:101});
          WorkspaceToolActivity.render({...record,state:'requested'});
          assert.equal(active.toolActivity[0].state,'completed');assert.equal(active.state,'running');
          assert.equal(toolCard('read-a').querySelector('use').attributes.href,'#i-check');
          WorkspaceToolActivity.render({...record,id:'unresolved'});setStatus('stopped');
          assert.equal(toolCard('unresolved').dataset.state,'interrupted');
          assert.equal(toolCard('unresolved').querySelector('use').attributes.href,'#i-activity-interrupted');
          assert.equal(toolCard('read-a').dataset.state,'completed');assert.equal($('status-text').textContent,statusLabels.stopped);
        """)

    def test_bounded_cards_keep_literal_targets_and_link_to_older_request_history(self):
        self.run_case(r"""
          const danger='<img src=x onerror=alert(1)>';
          for(let n=0;n<100;n++)WorkspaceToolActivity.render({...record,id:'tool-'+n,state:'completed',target:danger,parentToolUseId:'parent'});
          assert.equal(active.toolActivity.length,80);assert.equal(toolCards().length,80);
          assert.equal(conversation.querySelector('img'),null);assert.ok(allText(toolCards()[0]).includes(danger));
          const more=conversation.querySelector('.tool-call-records-open');assert.ok(more);
          let opened;globalThis.WorkspaceProgressView={open:run=>{opened=run;return true;}};more.onclick();assert.equal(opened,'run-a');
          WorkspaceToolActivity.reset();assert.ok($('tool-activity-badge').hidden);assert.ok($('tool-activity-open').hidden);
        """)

    def test_pending_and_open_cards_survive_completed_eviction(self):
        self.run_case(r"""
          WorkspaceToolActivity.render({...record,state:'running'});const pending=toolCard('read-a');
          WorkspaceToolActivity.render({...record,id:'reading',state:'completed'});
          const reading=toolCard('reading'),detail=reading.querySelector('details');detail.open=true;detail.ontoggle();
          for(let n=0;n<100;n++)WorkspaceToolActivity.render({...record,id:'done-'+n,state:'completed'});
          assert.equal(toolCards().length,80);assert.equal(active.toolActivity.length,80);
          assert.equal(toolCard('read-a'),pending);assert.equal(toolCard('reading'),reading);assert.equal(detail.open,true);
          assert.ok(toolCard('done-99'));assert.equal(toolCard('done-0'),undefined);
        """)

    def test_live_assistant_boundaries_keep_late_results_in_the_original_segment(self):
        self.run_case(r"""
          renderMessage({role:'user',text:'question',runId:'run-a',createdAt:90});
          renderMessage({role:'assistant',text:'자료를 확인합니다',runId:'run-a',createdAt:95});
          WorkspaceToolActivity.render(record);WorkspaceToolActivity.render({...record,id:'bash',tool:'Bash',startedAt:101});
          const first=toolCard('read-a'),summary=first.querySelector('summary');
          renderMessage({role:'assistant',text:'다음 자료를 확인합니다',runId:'run-a',createdAt:102});
          WorkspaceToolActivity.render({...record,id:'skill',tool:'Skill',target:'company:report',startedAt:103});
          renderMessage({role:'assistant',text:'완료했습니다',runId:'run-a',createdAt:104});
          WorkspaceToolActivity.render({...record,state:'completed',finishedAt:105});
          assert.equal(toolCard('read-a'),first);assert.equal(first.querySelector('summary'),summary);assert.equal(toolCards().length,3);
          const order=conversation.children.filter(node=>!node.classList.contains('request-record-slot')).map(node=>node.classList.contains('tool-call-segment')?'tools':node.classList.contains('user')?'user':'assistant');
          assert.equal(order.join(','),'user,assistant,tools,assistant,tools,assistant');
        """)

    def test_timestamped_history_interleaves_cards_without_moving_request_footer(self):
        self.run_case(r"""
          active.state='done';WorkspaceToolActivity.reset('A');
          renderMessage({role:'user',text:'question',runId:'run-a',createdAt:90});
          const slot=el('section',null,'request-record-slot');slot.dataset.runId='run-a';conversation.append(slot);
          renderMessage({role:'assistant',text:'준비',runId:'run-a',createdAt:95});
          renderMessage({role:'assistant',text:'중간 설명',runId:'run-a',createdAt:102});
          renderMessage({role:'assistant',text:'결과',runId:'run-a',createdAt:106});
          WorkspaceToolActivity.restore([{...record,id:'third',tool:'mcp__docs__search',startedAt:104,state:'completed'},
            {...record,id:'first',startedAt:94,state:'completed'},{...record,id:'second',tool:'Bash',startedAt:100,state:'completed'}]);
          const order=conversation.children.map(node=>node.classList.contains('tool-call-segment')?node.querySelector('li').dataset.activityId:node===slot?'reader':node.classList.contains('user')?'user':'assistant');
          assert.equal(order.join(','),'user,first,assistant,second,assistant,third,assistant,reader');
          assert.ok(toolCards().every(card=>card.querySelector('details').open===false));
        """)

    def test_legacy_history_does_not_invent_order_and_missing_run_cannot_open_other_records(self):
        self.run_case(r"""(async()=>{
          active.state='done';WorkspaceToolActivity.reset('A');
          renderMessage({role:'user',text:'old question',runId:'run-a'});renderMessage({role:'assistant',text:'old answer',runId:'run-a'});
          WorkspaceToolActivity.restore([{...record,state:'completed'},{...record,id:'later',startedAt:110,state:'completed'}]);
          assert.equal(toolCards().length,2);assert.ok(allText(conversation).includes('정확한 순서'));
          assert.ok(active.toolActivity.every(row=>!Object.hasOwn(row,'createdAt')));
          WorkspaceToolActivity.render({...record,id:'no-run',runId:'',state:'completed'});
          let opens=0,calls=0;globalThis.WorkspaceProgressView={open:()=>{opens++;return true;}};api=async()=>{calls++;};
          const card=toolCard('no-run'),detail=card.querySelector('details');detail.open=true;detail.ontoggle();await flushTools();
          const history=card.querySelector('.tool-call-history');if(history&&!history.disabled)history.onclick();
          assert.equal(opens,0);assert.equal(calls,0);assert.equal(card.dataset.runId,'');
        })()""")
