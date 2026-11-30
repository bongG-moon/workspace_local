"""Tool evidence stays visible without changing the work or executing code."""
import subprocess
import unittest

from test_workspace_frontend_state import HARNESS, NODE, ROOT


@unittest.skipUnless(NODE, "Node required")
class ToolActivityViewTests(unittest.TestCase):
    def run_case(self, body):
        harness = HARNESS.replace(
            "const nodes=new Map();",
            "Element.prototype.insertBefore=function(node,next){node.remove();const index=next?this.children.indexOf(next):this.children.length;node.parent=this;node.isConnected=true;this.children.splice(index,0,node);};\nconst nodes=new Map();",
        ).replace(
            "const scenario=process.argv[3];",
            "vm.runInContext(fs.readFileSync(process.argv[4],'utf8'),context);\nconst scenario=process.argv[3];",
        )
        setup = r"""
          active={id:'A',state:'running',workspace:'C:/task',messages:[],lastRunId:'run-a'};
          const conversation=$('conversation');
          WorkspaceToolActivity.reset('A');
          WorkspaceToolActivity.restore([]);setStatus('running');
          const record={id:'read-a',runId:'run-a',tool:'Read',action:'자료 읽기',target:'report.csv',state:'requested',startedAt:100};
        """
        result = subprocess.run(
            [NODE, "-", str(ROOT / "local_app/web/app.js"), setup + body,
             str(ROOT / "local_app/web/tool-activity.js")],
            input=harness, text=True, encoding="utf-8", capture_output=True, timeout=10,
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_summary_copy_separates_total_activity_and_errors(self):
        self.run_case(r"""
          active.state='done';WorkspaceToolActivity.reset('A');
          WorkspaceToolActivity.restore(Array.from({length:5},(_,index)=>({...record,id:'tool-'+index,state:index<3?'error':'completed'})));
          const summary=conversation.children[0].querySelector('.tool-activity-toggle');
          // The DOM double does not aggregate textContent; concatenate with no added spacing.
          const copied=summary.children.filter(node=>!node.hidden).map(node=>node.textContent).join('');
          assert.equal(copied,'도구/스킬 활동 · 5건 · 오류 3건');
          assert.equal(summary.querySelector('.tool-activity-symbol').attributes['aria-hidden'],'true');
          assert.equal(summary.querySelector('.tool-activity-symbol').querySelector('use').attributes.href,'#i-activity');
          assert.equal(conversation.children[0].dataset.activityState,'error');
          assert.equal(active.toolActivity.length,5);
          assert.equal(active.toolActivity.filter(item=>item.state==='error').length,3);
        """)

    def test_summary_copy_keeps_counts_clear_through_activity_updates(self):
        self.run_case(r"""
          WorkspaceToolActivity.render(record);
          const summary=conversation.children[0].querySelector('.tool-activity-toggle');
          const copied=()=>summary.children.filter(node=>!node.hidden).map(node=>node.textContent).join('');
          assert.equal(copied(),'도구/스킬 활동 · 1건 · 요청 1건');
          WorkspaceToolActivity.render({...record,state:'running'});
          WorkspaceToolActivity.render({...record,id:'second'});
          assert.equal(copied(),'도구/스킬 활동 · 2건 · 진행·대기 2건');
          WorkspaceToolActivity.render({...record,state:'completed'});
          WorkspaceToolActivity.render({...record,id:'second',state:'completed'});
          assert.equal(copied(),'도구/스킬 활동 · 2건 · 결과 수신');
          WorkspaceToolActivity.render({...record,id:'unresolved'});setStatus('stopped');
          assert.equal(copied(),'도구/스킬 활동 · 3건 · 일부 결과 미확인');
        """)

    def test_recorded_tool_names_keep_distinct_kinds_without_guessing_from_description(self):
        self.run_case(r"""
          let calls=0;api=async()=>{calls++;};
          const evidence=[
            {...record,id:'skill',tool:'Skill',target:'company:report',action:'스킬 사용'},
            {...record,id:'mcp',tool:'mcp__research_server__search-docs',target:'',action:'연결 도구 호출'},
            {...record,id:'builtin',tool:'Read',target:'report.csv'},
            {...record,id:'unknown',tool:'SkillRunner',target:'mcp__server__query',action:'스킬 사용'}];
          for(const item of evidence)WorkspaceToolActivity.render(item);
          const rows=conversation.children[0].querySelector('ol').children;
          const expected=[['skill','스킬'],['mcp','MCP'],['tool','도구'],['tool','도구']];
          rows.forEach((row,index)=>{
            const label=row.querySelector('.tool-activity-tool');
            assert.equal(label.dataset.toolKind,expected[index][0]);
            assert.equal(label.querySelector('.tool-category-label').textContent,expected[index][1]);
            assert.equal(label.querySelector('.tool-name').textContent,evidence[index].tool);
            assert.equal(row.querySelector('.tool-activity-target').textContent,evidence[index].target);
            assert.equal(row.querySelector('.tool-activity-target').dataset.toolKind,index===0?'skill':'');
          });
          WorkspaceToolActivity.render({...evidence[0],state:'running'});
          assert.equal(conversation.children[0].querySelector('ol').children[0],rows[0]);
          assert.equal(rows[0].querySelector('.tool-name').textContent,'Skill');
          assert.equal(active.state,'running');assert.equal(calls,0);
        """)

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

    def test_requested_and_running_are_distinct_and_do_not_start_work(self):
        self.run_case(r"""
          let calls=0;api=async()=>{calls++;};
          WorkspaceToolActivity.render(record);
          assert.equal($('status-text').textContent,'자료 읽기 요청 · report.csv');
          assert.equal($('tool-activity-badge').textContent,'Read');
          assert.equal(conversation.children.length,1);
          const list=conversation.children[0].querySelector('ol');
          assert.equal(list.children.length,1);assert.equal(conversation.children[0].querySelector('details'),null);
          const first=list.children[0];
          const marker=first.querySelector('.tool-activity-marker'),symbol=marker.querySelector('use');
          assert.equal(symbol.attributes.href,'#i-clock');
          WorkspaceToolActivity.render({...record,state:'running'});
          assert.equal($('status-text').textContent,'자료 읽기 중 · report.csv');
          assert.equal(list.children[0],first);assert.equal(first.querySelector('.tool-activity-state').textContent,'실행 중');
          assert.equal(marker.querySelector('use'),symbol);assert.equal(symbol.attributes.href,'#i-activity-running');
          WorkspaceToolActivity.render({...record,id:'skill-a',tool:'Skill',target:'plugin:report',action:'스킬 사용'});
          assert.ok($('status-text').textContent.includes('다른 도구 1개'));
          assert.equal(calls,0);assert.equal(conversation.children.length,1);
          assert.equal(list.children.length,2);
          assert.ok(!conversation.children[0].scrolledIntoView);
        """)

    def test_approval_question_and_choice_override_activity_without_losing_history(self):
        self.run_case(r"""
          WorkspaceToolActivity.render({...record,state:'running'});setStatus('approval');
          WorkspaceToolActivity.render({...record,target:'new.csv',state:'running'});
          assert.equal($('status-text').textContent,statusLabels.approval);
          assert.equal($('tool-activity-badge').hidden,true);assert.equal(active.state,'approval');
          setStatus('question');assert.equal($('status-text').textContent,statusLabels.question);
          setStatus('running');assert.ok($('status-text').textContent.includes('new.csv'));
          active.choice={id:'choice-a'};WorkspaceToolActivity.sync();
          assert.equal($('status-text').textContent,'다음 단계 선택을 기다려요');
          assert.equal($('tool-activity-badge').hidden,true);
          active.choice=null;WorkspaceToolActivity.sync();
          let opened;globalThis.WorkspaceProgressView={open:run=>{opened=run;return true;}};
          $('tool-activity-open').onclick();
          assert.equal(opened,'run-a');
          assert.equal(conversation.children[0].querySelector('ol').children.length,1);
        """)

    def test_terminal_results_never_claim_whole_task_success_and_do_not_regress(self):
        self.run_case(r"""
          WorkspaceToolActivity.render({...record,tool:'Agent',target:'자료 확인'});
          WorkspaceToolActivity.render({...record,tool:'Agent',target:'자료 확인',state:'completed',finishedAt:101});
          WorkspaceToolActivity.render({...record,state:'requested'});
          assert.equal(active.toolActivity[0].state,'completed');
          assert.equal($('status-text').textContent,'최근 응답: 자료 읽기 · 자료 확인');
          assert.equal(conversation.children[0].querySelector('.tool-activity-group-state').textContent,'결과 수신');
          WorkspaceToolActivity.render({...record,id:'unresolved'});setStatus('stopped');
          assert.equal(active.toolActivity[1].state,'interrupted');
          assert.equal($('status-text').textContent,statusLabels.stopped);
          assert.ok($('tool-activity-badge').hidden);
          assert.equal(conversation.children[0].querySelector('.tool-activity-group-state').textContent,'일부 결과 미확인');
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

    def test_record_and_visible_preview_limits_keep_literal_text_and_name_older_history(self):
        self.run_case(r"""
          const danger='<img src=x onerror=alert(1)>';
          for(let n=0;n<100;n++)WorkspaceToolActivity.render({...record,id:'tool-'+n,state:'completed',target:danger,parentToolUseId:'parent'});
          assert.equal(active.toolActivity.length,80);assert.equal(conversation.children.length,1);
          const detail=conversation.children[0].querySelector('.tool-activity-detail');
          assert.equal(detail.querySelector('ol').children.length,6);
          assert.equal(detail.querySelector('.tool-activity-target').textContent,danger);
          assert.equal(detail.querySelector('img'),null);
          assert.equal(detail.querySelector('.tool-activity-child').textContent,'추가 작업자');
          assert.equal(detail.querySelector('.tool-activity-note').hidden,false);
          assert.match(detail.querySelector('.tool-activity-note').textContent,/이전 활동/);
          assert.equal(detail.querySelector('.tool-activity-count').textContent,'80건 이상');
          WorkspaceToolActivity.reset();assert.ok($('tool-activity-badge').hidden);assert.ok($('tool-activity-open').hidden);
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

    def test_pending_rows_survive_completed_eviction_and_preview_reuses_nodes(self):
        self.run_case(r"""
          WorkspaceToolActivity.render({...record,state:'running'});
          const list=conversation.children[0].querySelector('ol'),first=list.children[0];
          for(let n=0;n<100;n++)WorkspaceToolActivity.render({...record,id:'done-'+n,state:'completed'});
          assert.equal(active.toolActivity.length,80);assert.equal(list.children.length,6);
          assert.equal(list.children[0],first);assert.equal(first.dataset.activityId,'read-a');
          assert.equal(active.toolActivity[0].id,'read-a');
          assert.equal(list.children.at(-1).dataset.activityId,'done-99');
          for(let n=0;n<8;n++)WorkspaceToolActivity.render({...record,id:'pending-'+n});
          assert.equal(list.children.length,6);assert.ok(list.children.every(node=>node.dataset.state==='requested'));
          assert.match(conversation.children[0].querySelector('.tool-activity-note').textContent,/진행·대기 9개 중 6개/);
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

    def test_user_disclosure_survives_completion_and_opens_only_its_request_reader(self):
        self.run_case(r"""
          const opened=[];globalThis.WorkspaceProgressView={supportsExecutionDetails:true,currentRun(){},open:run=>{opened.push(run);return true;}};
          let requests=0;api=async()=>{requests++;};
          WorkspaceToolActivity.render({...record,state:'completed'});
          const card=conversation.children[0],list=card.querySelector('.tool-activity-list'),toggle=card.querySelector('.tool-activity-toggle');
          assert.equal(list.hidden,false);assert.equal(toggle.getAttribute('aria-expanded'),'true');
          const request=el('section','approval');$('requests').append(request);$('prompt').focus();
          setStatus('approval');assert.equal(list.hidden,false);assert.equal($('requests').children[0],request);
          setStatus('question');assert.equal(list.hidden,false);assert.equal(document.activeElement,$('prompt'));
          toggle.onclick();assert.equal(list.hidden,true);assert.equal(toggle.getAttribute('aria-expanded'),'false');
          $('requests').replaceChildren();setStatus('done');
          assert.equal(list.hidden,true);assert.equal(card.querySelector('.tool-activity-title').textContent,'도구/스킬 활동');
          assert.equal(card.querySelector('.tool-activity-group-state').textContent,'결과 수신');
          toggle.onclick();assert.equal(list.hidden,false);assert.equal(list.children.length,1);
          card.querySelector('.tool-activity-details-open').onclick();assert.deepEqual(opened,['run-a']);
          assert.equal(requests,0);assert.equal(active.toolActivity.length,1);
        """)

    def test_terminal_activity_keeps_errors_unknown_results_and_user_state_across_next_run(self):
        self.run_case(r"""
          globalThis.WorkspaceProgressView={supportsExecutionDetails:true,currentRun(){},open:()=>true};
          WorkspaceToolActivity.render({...record,state:'error'});
          WorkspaceToolActivity.render({...record,id:'unresolved',state:'running'});setStatus('stopped');
          const old=conversation.children[0];
          assert.equal(old.dataset.activityState,'error');assert.match(old.querySelector('.tool-activity-group-state').textContent,/오류/);
          assert.equal(old.querySelector('.tool-activity-list').hidden,false);
          assert.equal(active.toolActivity.find(row=>row.id==='unresolved').state,'interrupted');
          old.querySelector('.tool-activity-toggle').onclick();
          handleEvent({type:'status',data:{state:'running',runId:'run-b'}});
          WorkspaceToolActivity.render({...record,id:'new',runId:'run-b',state:'running'});
          assert.equal(old.querySelector('.tool-activity-list').hidden,true);
          assert.equal(conversation.children[1].querySelector('.tool-activity-list').hidden,false);
          WorkspaceToolActivity.render({...record,id:'late-old',state:'running'});
          assert.equal(old.querySelector('.tool-activity-list').hidden,true);
          assert.equal(old.querySelector('.tool-activity-title').textContent,'도구/스킬 활동');
          assert.equal(active.lastRunId,'run-b');assert.equal($('status-text').textContent,'자료 읽기 중 · report.csv');
        """)

    def test_restored_past_activity_is_expandable_with_tool_identity_in_summary(self):
        self.run_case(r"""
          globalThis.WorkspaceProgressView={supportsExecutionDetails:true,currentRun(){},open:()=>true};
          active.lastRunId='run-b';WorkspaceToolActivity.reset('A');
          WorkspaceToolActivity.restore([{...record,state:'interrupted'},{...record,id:'new',runId:'run-b',state:'completed'}]);
          const old=conversation.children[0],current=conversation.children[1];
          assert.equal(old.querySelector('.tool-activity-list').hidden,true);
          assert.equal(old.querySelector('.tool-activity-title').textContent,'도구/스킬 활동');
          assert.equal(old.querySelector('.tool-activity-summary-tools').querySelector('.tool-name').textContent,'Read');
          assert.equal(old.querySelector('.tool-activity-group-state').textContent,'일부 결과 미확인');
          assert.equal(current.querySelector('.tool-activity-list').hidden,false);
          old.querySelector('.tool-activity-toggle').onclick();assert.equal(old.querySelector('.tool-activity-list').hidden,false);
          assert.equal(WorkspaceToolActivity.hasCompactRun('run-a'),false);
        """)

    def test_live_assistant_boundaries_make_small_groups_and_late_results_stay_in_original_group(self):
        self.run_case(r"""
          renderMessage({role:'user',text:'question',runId:'run-a',createdAt:90});
          renderMessage({role:'assistant',text:'먼저 확인합니다',runId:'run-a',createdAt:95});
          WorkspaceToolActivity.render(record);
          WorkspaceToolActivity.render({...record,id:'bash',tool:'Bash',startedAt:101});
          const first=conversation.children.find(node=>node.classList.contains('tool-activity-card'));
          const firstRow=first.querySelector('ol').children[0];
          renderMessage({role:'assistant',text:'다음 자료를 확인합니다',runId:'run-a',createdAt:102});
          WorkspaceToolActivity.render({...record,id:'skill',tool:'Skill',target:'company:report',startedAt:103});
          renderMessage({role:'assistant',text:'완료했습니다',runId:'run-a',createdAt:104});
          WorkspaceToolActivity.render({...record,state:'completed',finishedAt:105});
          const cards=conversation.children.filter(node=>node.classList.contains('tool-activity-card'));
          assert.equal(cards.length,2);assert.equal(cards[0],first);assert.equal(first.querySelector('ol').children[0],firstRow);
          assert.equal(first.querySelector('ol').children.length,2);assert.equal(cards[1].querySelector('ol').children.length,1);
          const order=conversation.children.filter(node=>!node.classList.contains('request-record-slot')).map(node=>node.classList.contains('tool-activity-card')?'tools':node.classList.contains('user')?'user':'assistant');
          assert.equal(order.join(','),'user,assistant,tools,assistant,tools,assistant');
          setStatus('done');assert.equal(first.querySelector('ol').hidden,false);
          assert.equal(cards[1].querySelector('.tool-activity-summary-skill').textContent,'company:report');
        """)

    def test_timestamped_history_reconstructs_interleaving_and_preserves_request_reader_slot(self):
        self.run_case(r"""
          active.state='done';WorkspaceToolActivity.reset('A');
          const user=renderMessage({role:'user',text:'question',runId:'run-a',createdAt:90});
          let slot=conversation.children.find(node=>node.classList.contains('request-record-slot'));
          if(!slot){slot=el('section',null,'request-record-slot');slot.dataset.runId='run-a';conversation.append(slot);}
          renderMessage({role:'assistant',text:'준비',runId:'run-a',createdAt:95});
          renderMessage({role:'assistant',text:'중간 설명',runId:'run-a',createdAt:102});
          renderMessage({role:'assistant',text:'결과',runId:'run-a',createdAt:106});
          WorkspaceToolActivity.restore([
            {...record,id:'third',tool:'mcp__docs__search',startedAt:104,state:'completed'},
            {...record,id:'first',startedAt:94,state:'completed'},
            {...record,id:'second',tool:'Bash',startedAt:100,state:'completed'}]);
          const order=conversation.children.map(node=>node.classList.contains('tool-activity-card')?node.querySelector('li').dataset.activityId:node===slot?'reader':node.classList.contains('user')?'user':'assistant');
          assert.equal(order.join(','),'user,first,assistant,second,assistant,third,assistant,reader');
          const cards=conversation.children.filter(node=>node.classList.contains('tool-activity-card'));
          assert.ok(cards.every(card=>card.querySelector('.tool-activity-list').hidden));
          assert.equal(cards[2].querySelector('.tool-activity-summary-tool').dataset.toolKind,'mcp');
          const opened=[];globalThis.WorkspaceProgressView={open:run=>{opened.push(run);return true;}};
          cards.forEach(card=>card.querySelector('.tool-activity-details-open').onclick());assert.deepEqual(opened,['run-a','run-a','run-a']);
        """)

    def test_legacy_history_explains_unknown_interleaving_without_fabricating_message_times(self):
        self.run_case(r"""
          active.state='done';WorkspaceToolActivity.reset('A');
          renderMessage({role:'user',text:'old question',runId:'run-a'});
          renderMessage({role:'assistant',text:'old note',runId:'run-a'});
          renderMessage({role:'assistant',text:'old answer',runId:'run-a'});
          WorkspaceToolActivity.restore([{...record,state:'completed'},{...record,id:'later',startedAt:110,state:'completed'}]);
          const cards=conversation.children.filter(node=>node.classList.contains('tool-activity-card'));
          assert.equal(cards.length,1);assert.match(cards[0].querySelector('.tool-activity-note').textContent,/정확한 순서/);
          cards[0].querySelector('.tool-activity-toggle').onclick();assert.equal(cards[0].querySelector('ol').children.length,2);
          assert.ok(active.toolActivity.every(row=>!Object.hasOwn(row,'createdAt')));
        """)

    def test_summary_keeps_distinct_english_names_and_color_kinds_when_collapsed(self):
        self.run_case(r"""
          for(const [index,tool]of ['Read','Skill','mcp__docs__search','Bash'].entries())
            WorkspaceToolActivity.render({...record,id:'tool-'+index,tool,target:tool==='Skill'?'company:summary':'',startedAt:100+index});
          const card=conversation.children[0];card.querySelector('.tool-activity-toggle').onclick();
          const tags=card.querySelector('.tool-activity-summary-tools').children;
          assert.equal(tags.slice(0,3).map(node=>node.querySelector('.tool-name').textContent).join(','),'Read,Skill,mcp__docs__search');
          assert.equal(tags.slice(0,3).map(node=>node.dataset.toolKind).join(','),'tool,skill,mcp');
          assert.equal(tags[1].querySelector('.tool-activity-summary-skill').textContent,'company:summary');
          assert.equal(tags[3].textContent,'+1');assert.equal(card.querySelector('ol').hidden,true);
        """)

    def test_missing_request_identity_never_opens_another_request_or_overall_reader(self):
        self.run_case(r"""
          active.state='done';WorkspaceToolActivity.reset('A');
          WorkspaceToolActivity.restore([{...record,runId:'',state:'completed'}]);
          let opens=0;globalThis.WorkspaceProgressView={open:()=>{opens++;return true;}};
          const card=conversation.children[0];assert.equal(card.querySelector('ol').hidden,true);
          card.querySelector('.tool-activity-details-open').onclick();
          assert.equal(opens,0);assert.equal(card.querySelector('ol').hidden,false);
          assert.match(card.querySelector('.tool-activity-note').textContent,/상세 기록을 찾지 못했어요/);
        """)
